"""The tools an arm is given, as a small MCP server over stdio (no port), launched by `claude --mcp-config` for one
session and gone with it.

    tools_server.py <arm> <stage>      arm: a (explicit), b (semantic), c (alone)

Arms (a) and (b) call rrotor's real tools: the handlers of `rrotord.api.mcp.TOOLS` (`ops.duck`, `ops.programs_list`,
`ops.datasets_find`, `ops.lineage`, `ops.graph`, `ops.catalog`), over a copy of the stage's data folder that
stages.py built, as the person `analyst` (a sign-in: the guard checks every read against the access plan). Arm (a)
has the read alone (`duck_query`, `duck_tables`): its plan names the datasets. Arm (b) has discovery too. Arm (c)
has the six raw CSV exports: `file_read` and `sql` (DuckDB in memory over those six files, loaded as tables, with
external access then switched off).

Every call is written to $BENCH_LOG (one JSON line: tool, arguments, the programs whose data it read, whether it
was refused and with what code, the answer's size).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

CLIP = 20_000  # the characters of a tool's answer an arm sees, the same for every arm
GRAPH_OWNER = {
    "customer": "customer_publish",
    "source_record": "customer_publish",
    "revenue": "customer_revenue",
    "health": "customer_health",
    "renewal": "customer_renewal_risk",
    "expansion": "customer_expansion_opportunity",
}
ARM_TOOLS = {
    "a": ("duck_tables", "duck_query"),
    "b": (
        "programs_list",
        "datasets_find",
        "catalog_show",
        "lineage",
        "duck_tables",
        "duck_query",
        "graph_schema",
        "graph_search",
        "graph_node",
        "graph_nodes",
        "graph_neighbours",
    ),
}
RAW = {
    "crm_customers": "crm_ingest_customers/files/customers/2026-11-01.csv",
    "crm_opportunities": "crm_ingest_opportunities/files/opportunities/2026-11-01.csv",
    "erp_customers": "erp_ingest_invoices/files/customers/2026-11-01.csv",
    "erp_invoices": "erp_ingest_invoices/files/invoices/2026-11-01.csv",
    "support_cases": "support_ingest_cases/files/cases/2026-11-01.csv",
    "product_consumption": "product_ingest_consumption/files/consumption/2026-10.csv",
}
EXAMPLE = REPO / "examples" / "customer_intelligence"


def log(entry: dict[str, Any]) -> None:
    path = os.environ.get("BENCH_LOG")
    if path:
        with open(path, "a") as f:
            f.write(json.dumps(entry, default=str) + "\n")


def clipped(value: Any) -> str:
    text = json.dumps(value, default=str, separators=(",", ":"))
    return text if len(text) <= CLIP else text[:CLIP] + f"... [clipped: {len(text)} characters in all]"


class Rrotor:
    """rrotor's own tool handlers over a copy of a stage's data folder."""

    def __init__(self, arm: str, stage: int) -> None:
        from tests.fakes import LocalLauncher, keys, ready

        import rrotor
        from rrotord.ada import Ada
        from rrotord.api import mcp
        from rrotord.api.routes import Services
        from rrotord.config import Config
        from rrotord.deploy import Deployer, Tools
        from rrotord.duck import Duck
        from rrotord.graph import Graph
        from rrotord.guard import Guard
        from rrotord.link.credentials import Credentials
        from rrotord.parts import Parts
        from rrotord.policy import Policy
        from rrotord.programs import Programs
        from rrotord.proxy import EgressProxy
        from rrotord.runner.engine import Runner
        from rrotord.runner.record import Records

        self.tmp = Path(tempfile.mkdtemp(prefix="rrb", dir="/tmp"))
        root = self.tmp / "root"
        shutil.copytree(HERE / "work" / f"stage{stage}", root)
        data = root / "data"
        config = Config(
            data=data,
            mode="local",
            server="",
            local_port=7777,
            host_port=7777,
            local_token_sha256=hashlib.sha256(b"bench").hexdigest(),
            sdk=Path(rrotor.__file__).parent,
            run_dir=self.tmp / "run",
            link=False,
        )
        programs = Programs(data)
        graph = Graph(data)
        catalog = Policy(Graph(data / "catalog"), graph=graph)
        catalog.follow(programs)
        runner = Runner(
            programs=programs,
            records=Records(data),
            proxy=EgressProxy(self.tmp / "s"),
            launcher=LocalLauncher(),
            sdk=config.sdk,
            layers=ready(),
            graph=graph,
            ada=Ada(data),
            guard=Guard(catalog, Duck(data, programs.files, programs.data), None, graph),
        )
        deployer = Deployer(programs, self.tmp / "scratch", Tools(python=sys.executable, uv="uv", github=""))
        parts = Parts(data, keys().public, "arm64")

        class Link:
            def view(self) -> dict[str, Any]:
                return {"state": "no_token"}

        self.s = Services(config, programs, deployer, runner, Credentials(data), Link(), ready(), parts)
        wanted = ARM_TOOLS[arm]
        self.tools = {t.name: t for t in mcp.TOOLS if t.name in wanted}
        if set(self.tools) != set(wanted):
            raise RuntimeError(f"rrotor has no tool {sorted(set(wanted) - set(self.tools))}")

    def listed(self) -> list[dict[str, Any]]:
        return [{"name": t.name, "description": t.description, "inputSchema": t.schema} for t in self.tools.values()]

    async def call(self, name: str, args: dict[str, Any]) -> Any:
        from rrotord.audit import Who, acting

        tool = self.tools[name]
        with acting(Who({"type": "sign-in", "sub": "analyst", "role": "member"}, None, "mcp")):
            return await tool.handler(self.s, args)

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class Raw:
    """The six exports and nothing else: DuckDB in memory, the files loaded, then no file read any more."""

    def __init__(self) -> None:
        import duckdb

        self.db = duckdb.connect(":memory:")
        for table, rel in RAW.items():
            self.db.execute(f"create table {table} as select * from read_csv_auto('{EXAMPLE / rel}', all_varchar=true)")  # noqa: S608
        self.db.execute("set enable_external_access = false")
        self.db.execute("set lock_configuration = true")

    def listed(self) -> list[dict[str, Any]]:
        names = {"type": "string", "enum": sorted(RAW)}
        return [
            {
                "name": "file_read",
                "description": "One of the six raw CSV exports, as its text.",
                "inputSchema": {"type": "object", "properties": {"name": names}, "required": ["name"]},
            },
            {
                "name": "sql",
                "description": (
                    "One SQL query (DuckDB) over the six exports, each loaded as a table of text columns named as the "
                    "file is (crm_customers, crm_opportunities, erp_customers, erp_invoices, support_cases, "
                    "product_consumption); cast as you need. Answers {columns, rows}, 1,000 rows at most."
                ),
                "inputSchema": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]},
            },
        ]

    async def call(self, name: str, args: dict[str, Any]) -> Any:
        if name == "file_read":
            return (EXAMPLE / RAW[str(args["name"])]).read_text()
        if name == "sql":
            cur = self.db.execute(str(args["sql"]))
            columns = [d[0] for d in cur.description or []]
            return {"columns": columns, "rows": [list(r) for r in cur.fetchmany(1000)]}
        raise KeyError(name)

    def close(self) -> None:
        self.db.close()


def owners(name: str, args: dict[str, Any], answer: Any) -> list[str]:
    """The programs whose data a call read."""
    found: set[str] = set()
    if name in ("duck_query", "duck_tables"):
        found.add(str(args.get("program")))
        for ds in (args.get("use") or {}).values():
            if isinstance(ds, str) and ds.startswith("duck:"):
                found.add(ds[5:].split("/", 1)[0])
    elif name.startswith("graph_"):
        types = {args.get("type")} | set(args.get("types") or [])
        text = json.dumps(answer, default=str)
        types |= {t for t in GRAPH_OWNER if f'"type":"{t}"' in text.replace(" ", "")}
        found |= {GRAPH_OWNER[t] for t in types if t in GRAPH_OWNER}
    return sorted(found)


async def serve(arm: str, stage: int) -> None:
    backend: Rrotor | Raw = Raw() if arm == "c" else Rrotor(arm, stage)
    reader = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)

    def send(msg: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()

    try:
        while line := await reader.readline():
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            method, mid = msg.get("method"), msg.get("id")
            if method == "initialize":
                send(
                    {
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {
                            "protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "bench", "version": "1"},
                        },
                    }
                )
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": mid, "result": {"tools": backend.listed()}})
            elif method == "tools/call":
                params = msg.get("params") or {}
                name, args = params.get("name", ""), params.get("arguments") or {}
                started = time.monotonic()
                entry: dict[str, Any] = {"tool": name, "args": args}
                try:
                    answer = await backend.call(name, args)
                    text = answer if isinstance(answer, str) else clipped(answer)
                    entry.update(ok=True, programs=owners(name, args, answer), chars=len(text))
                    result = {"content": [{"type": "text", "text": text}]}
                except Exception as err:  # noqa: BLE001 - every refusal goes back to the agent as the tool's error
                    code = getattr(err, "code", None) or type(err).__name__
                    entry.update(ok=False, code=code, error=str(err)[:500], programs=owners(name, args, None))
                    result = {"content": [{"type": "text", "text": f"{code}: {err}"}], "isError": True}
                entry["ms"] = round((time.monotonic() - started) * 1000)
                log(entry)
                send({"jsonrpc": "2.0", "id": mid, "result": result})
            elif mid is not None:
                send({"jsonrpc": "2.0", "id": mid, "result": {}})
    except Exception:  # noqa: BLE001
        log({"tool": "_server", "ok": False, "error": traceback.format_exc()[-2000:]})
    finally:
        backend.close()


if __name__ == "__main__":
    asyncio.run(serve(sys.argv[1], int(sys.argv[2])))

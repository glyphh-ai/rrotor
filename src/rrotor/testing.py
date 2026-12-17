"""Run a program in its own tests, with no sandbox: the same calls, Results and waits as in rrotor.

from rrotor.testing import Harness, FakeHttp
h = Harness(program, tmp_path, approvals={"start": {"write"}}, http=FakeHttp({"https://api.x/": {"ok": 1}}))
# a program with data: data=<its data folder>, home=<its folder>, clearance=<who asks, 0 to 1>
# secrets: secrets={"API_KEY": "test"} (declared: the names glyphh.json declares, those by default)
# a SQLite database (ctx.db): database=tmp_path / "db.sqlite3"
# CLIs (ctx.cli): clis={"claude": FakeCli("sent")} (stdout, a CliResult, or a function of (args, stdin));
#   FakeCli(..., allow=[...], approvals=[...]) as the CLI's manifest has them; h.cli_calls lists what ran
# agents (ctx.agent): clis={"gemini": FakeCli(agent="its reply")} (or a function of the prompt; made={path: text}
#   for the files its session ends with); h.agent_calls lists each prompt sent
# the graph (ctx.graph): graph=FakeGraph("write") (or "read"), kept in memory; h.graph.nodes and h.graph.edges
#   hold what the program wrote; ctx.graph.reason answers what h.graph.reasoned says (no solver runs in tests)
# Ada (ctx.ada): ada=FakeAda("write", models={"tickets": spec}) (or "read"); ctx.ada.decide answers what
#   h.ada.decided says (no kernel runs in tests); h.ada.cases["tickets"] holds what the program recorded
# DuckDB (ctx.duck): duck=FakeDuck("write") (or "read"), a real DuckDB in memory where duckdb is installed (else
#   h.duck.answers says what a call answers); h.duck.shared["duck:billing/subs"] = rows is what `use` reads;
#   FakeDuck("write", keys={"customers": ["id"]}) publishes (ctx.duck.publish): h.duck.published, h.duck.watermarks
# the data catalog (ctx.catalog): catalog=FakeCatalog([{"name": "duck:billing/subs", "kind": "duck", ...}])
# the machine's folders the run is given (ctx.folders): folders=[{"path": str(tmp_path / "docs"), "access": "read"}]
# other programs' functions (ctx.call): calls={"billing.check": {"ok": True}} (data, a Result, or a function of the
#   inputs); h.call_calls lists each call made
# Ada's approved learning: h.ada.approvals lists each (op, approval) a grade or a record named
# connections (ctx.connection): connections={"crm": FakeConnection(["search"], {"search": {"content": [...]}})}
#   (an answer may be a function of the arguments); h.connections["crm"].calls lists what was called
r = h.call("start", {"day": "2026-10-14"})   # Result needs_approval
r = h.resume({"approved": True})               # Result done
"""

from __future__ import annotations

import base64
import datetime as dt
import decimal
import json
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

from rrotor.ada import Ada
from rrotor.connection import Connections
from rrotor.ctx import CliResult, Ctx, RunState, Secrets
from rrotor.duck import Catalog, Duck
from rrotor.graph import Graph
from rrotor.http import Http, Response
from rrotor.invoke import Outcome, invoke, lifecycle
from rrotor.result import Result

Answer = Response | Any | Callable[[str, str, bytes | None], Response]


class _Res:
    def __init__(self, r: Response) -> None:
        self.status, self._r = r.status, r
        self.headers = r.headers

    def read(self) -> bytes:
        return self._r.body

    def __enter__(self) -> _Res:
        return self

    def __exit__(self, *_: object) -> None:
        return None


class _Opener:
    def __init__(self, fake: FakeHttp) -> None:
        self.fake = fake

    def open(self, req: Any, data: bytes | None = None, timeout: float = 30.0) -> _Res:
        return _Res(self.fake.answer(req.get_method(), req.full_url, req.data))


class FakeHttp(Http):
    """Answers by the longest address prefix: a Response, a function of (method, url, body), or JSON."""

    def __init__(self, routes: Mapping[str, Answer], hosts: frozenset[str] | None = None) -> None:
        from urllib.parse import urlsplit

        self.routes = dict(routes)
        self.calls: list[tuple[str, str, bytes | None]] = []
        declared = hosts if hosts is not None else frozenset(urlsplit(u).hostname or "" for u in routes)
        super().__init__(declared, None, opener=_Opener(self))

    def answer(self, method: str, url: str, body: bytes | None) -> Response:
        self.calls.append((method, url, body))
        found = sorted((p for p in self.routes if url.startswith(p)), key=len, reverse=True)
        if not found:
            return Response(404, b"no route in FakeHttp")
        value = self.routes[found[0]]
        if isinstance(value, Response):
            return value
        if callable(value):
            return value(method, url, body)
        return Response(200, json.dumps(value).encode(), {"Content-Type": "application/json"})


CliAnswer = CliResult | str | Callable[[list[str], str | None], "CliResult | str"]


class FakeCli:
    """A CLI as a program's ctx.cli meets it in tests: its answer (stdout of a command that exits 0, a CliResult, or a
    function of the arguments and stdin), and the allow and approval patterns its manifest would have. With `agent`,
    it is one spoken to as an agent (ctx.agent): `agent` is what it replies to a prompt (text, or a function of the
    prompt), and `made` the files its session ends with."""

    def __init__(
        self,
        answer: CliAnswer = "",
        *,
        allow: Iterable[str] = (),
        approvals: Iterable[str] = (),
        agent: str | Callable[[str], str] | None = None,
        made: Mapping[str, str] | None = None,
    ) -> None:
        self.answer, self.allow, self.approvals = answer, list(allow), list(approvals)
        self.agent, self.made = agent, dict(made or {})

    def run(self, args: list[str], stdin: str | None) -> CliResult:
        got = self.answer(args, stdin) if callable(self.answer) else self.answer
        return got if isinstance(got, CliResult) else CliResult(0, str(got), "")


Named = tuple[str, str]  # a node: its type and key


class FakeGraph:
    """The rrotor's graph as a program's ctx.graph meets it in tests, kept in memory: `nodes` ({(type, key): node})
    and `edges` ({(from, rel, to): props}) hold what was written. Search here is plain: the nodes holding any of the
    query's words, those holding more of them first (rrotor's own ranks passages with BM25). `access` is the
    manifest's `graph`: "write", "read" or None. No solver runs here: `ctx.graph.reason` answers what `reasoned`
    says of the question asked (`{claim, facts, ruleset, vars, rules}`), `unknown` unless the test sets it."""

    def __init__(self, access: str | None = "write") -> None:
        self.access = access
        self.reasoned: Callable[[dict[str, Any]], dict[str, Any]] = lambda _: {"verdict": "unknown"}
        self.nodes: dict[Named, dict[str, Any]] = {}
        self.edges: dict[tuple[Named, str, Named], dict[str, Any]] = {}

    @staticmethod
    def _named(ref: Mapping[str, Any]) -> Named:
        return str(ref["type"]), str(ref["key"])

    def _short(self, named: Named) -> dict[str, Any]:
        node = self.nodes[named]
        return {"type": named[0], "key": named[1], "title": node["title"], "props": node["props"]}

    def _held(self, named: Named) -> dict[str, Any]:
        return self.nodes.setdefault(named, {"title": "", "props": {}, "text": ""})

    def _links(self, named: Named) -> dict[str, Any]:
        out = [{"rel": r, "edge": p, **self._short(b)} for (a, r, b), p in self.edges.items() if a == named]
        back = [{"rel": r, "edge": p, **self._short(a)} for (a, r, b), p in self.edges.items() if b == named]
        return {"out": out, "out_total": len(out), "in": back, "in_total": len(back)}

    def ask(self, ask: dict[str, Any]) -> dict[str, Any]:
        """One call of the graph, answered as rrotor answers the worker."""
        found = getattr(self, f"_{ask['graph']}")(ask)
        if found is None:
            return {"status": "failed", "data": {"code": "E_GRAPH_NODE", "reason": "There is no such node."}}
        return {"status": "done", "data": found}

    def _upsert(self, ask: dict[str, Any]) -> dict[str, Any]:
        nodes, edges = ask.get("nodes") or [], ask.get("edges") or []
        for node in nodes:
            self._held(self._named(node)).update({k: v for k, v in node.items() if k in ("title", "props", "text")})
        for edge in edges:
            ends = self._named(edge["from"]), self._named(edge["to"])
            for end in ends:
                self._held(end)
            self.edges[(ends[0], edge["rel"], ends[1])] = dict(edge.get("props") or {})
        return {"nodes": len(nodes), "edges": len(edges)}

    def _delete(self, ask: dict[str, Any]) -> dict[str, Any]:
        gone = {"nodes": 0, "edges": 0}
        for edge in ask.get("edges") or []:
            named = (self._named(edge["from"]), edge["rel"], self._named(edge["to"]))
            gone["edges"] += self.edges.pop(named, None) is not None
        for node in ask.get("nodes") or []:
            named_node = self._named(node)
            gone["nodes"] += self.nodes.pop(named_node, None) is not None
            self.edges = {e: p for e, p in self.edges.items() if named_node not in (e[0], e[2])}
        return gone

    def _search(self, ask: dict[str, Any]) -> dict[str, Any]:
        terms = [w for w in str(ask["query"]).lower().split() if w]
        hits = []
        for named, node in self.nodes.items():
            if ask.get("types") and named[0] not in ask["types"]:
                continue
            passage = "\n\n".join(p for p in (node["title"], json.dumps(node["props"]), node["text"]) if p)
            score = sum(1 for t in terms if t in passage.lower())
            if score:
                hit = {**self._short(named), "passage": passage, "snippet": passage[:200], "chunk": 0, "score": score}
                hits.append({**hit, **(self._links(named) if ask.get("expand") else {})})
        hits.sort(key=lambda h: -h["score"])
        return {"hits": hits[: int(ask.get("limit") or 10)]}

    def _node(self, ask: dict[str, Any]) -> dict[str, Any] | None:
        named = self._named(ask)
        if named not in self.nodes:
            return None
        node = self.nodes[named]
        return {**self._short(named), "text": node["text"], "source": "", "updated_at": "", **self._links(named)}

    def _nodes(self, ask: dict[str, Any]) -> dict[str, Any]:
        where = ask.get("where") or {}
        found = [
            self._short(n)
            for n, node in self.nodes.items()
            if n[0] == ask["type"] and all(node["props"].get(k) == v for k, v in where.items())
        ]
        start = int(ask.get("offset") or 0)
        return {"nodes": found[start : start + int(ask.get("limit") or 100)], "total": len(found)}

    def _neighbours(self, ask: dict[str, Any]) -> dict[str, Any] | None:
        start, rel, way = self._named(ask), ask.get("rel"), ask.get("direction") or "both"
        if start not in self.nodes:
            return None
        distance = {start: 0}
        edges = []
        for step in range(1, int(ask.get("depth") or 1) + 1):
            for a, r, b in list(self.edges):
                if rel not in (None, r):
                    continue
                for here, there in ((a, b), (b, a)):
                    if distance.get(here) == step - 1 and way in ("both", "out" if here == a else "in"):
                        distance.setdefault(there, step)
                        edges.append((a, r, b))
        named = [
            {
                "from": dict(zip(("type", "key"), a, strict=True)),
                "rel": r,
                "to": dict(zip(("type", "key"), b, strict=True)),
            }
            for a, r, b in dict.fromkeys(edges)
        ]
        return {"nodes": [{**self._short(n), "distance": d} for n, d in distance.items()], "edges": named}

    def _schema(self, _: dict[str, Any]) -> dict[str, Any]:
        types = sorted({n[0] for n in self.nodes})
        listed = [
            {
                "type": t,
                "count": sum(1 for n in self.nodes if n[0] == t),
                "props": sorted({k for n, node in self.nodes.items() if n[0] == t for k in node["props"]}),
                "sources": [],
            }
            for t in types
        ]
        counted: dict[tuple[str, str, str], int] = {}
        for a, r, b in self.edges:
            counted[(a[0], r, b[0])] = counted.get((a[0], r, b[0]), 0) + 1
        relations = [{"from": a, "rel": r, "to": b, "count": n} for (a, r, b), n in sorted(counted.items())]
        return {
            "types": listed,
            "relations": relations,
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "chunks": 0,
        }

    def _reason(self, ask: dict[str, Any]) -> dict[str, Any]:
        return self.reasoned({k: v for k, v in ask.items() if k != "graph"})


class _Refused(Exception):
    """A call a fake refuses, as rrotor would: its code and why."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code, self.reason = code, reason


class FakeAda:
    """The rrotor's Ada models as a program's ctx.ada meets them in tests. No kernel runs here (the SDK is standard
    library only), so nothing is decided: `ctx.ada.decide` answers what `decided` says of the question asked
    (`{model, data, output?, outputs?, …}`), `ask` with no outcome unless the test sets it. `models` ({name: spec})
    are the models there, and `cases` ({name: [case]}) hold what was recorded, each with the `id` it was answered
    (`p1`, `p2`, …). A model here has the one version it was made with (`ctx.ada.versions`; `activate` refuses as
    rrotor does: 1 is active already, any other was never made). Every other call (query, probabilities, facts,
    beam, settings, set_spec, learn, calibrate, backtest) answers what `said[<its operation>]` says of its
    arguments, and fails E_ADA when the test set none. `access` is the manifest's `ada`: "write", "read" or None."""

    KEPT = (
        "models",
        "model",
        "create",
        "delete",
        "history",
        "activate",
        "record",
        "record_many",
        "grade",
        "forget",
        "decide",
    )

    def __init__(self, access: str | None = "write", models: Mapping[str, Mapping[str, Any]] | None = None) -> None:
        self.access = access
        self.decided: Callable[[dict[str, Any]], dict[str, Any]] = lambda _: {
            "outcome": None,
            "expected_cost": None,
            "probabilities": {},
            "ask": True,
            "receipts": [],
        }
        self.said: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self.models: dict[str, dict[str, Any]] = {name: dict(spec) for name, spec in (models or {}).items()}
        self.cases: dict[str, list[dict[str, Any]]] = {name: [] for name in self.models}
        self.approvals: list[tuple[str, str]] = []  # each (op, approval) a grade or a record named
        self._recorded = 0

    def ask(self, ask: dict[str, Any]) -> dict[str, Any]:
        """One call of Ada, answered as rrotor answers the worker."""
        op, args = str(ask["ada"]), dict(ask["args"])
        if "approval" in args:  # the step an outcome stands on (rrotor checks it against the run): kept to look at
            self.approvals.append((op, str(args.pop("approval"))))
        try:
            if op not in ("models", "create", "beam") and args.get("model") not in self.models:
                raise _Refused("E_MODEL_MISSING", f"There is no model named {args.get('model')} here.")
            handler = getattr(self, f"_{op}") if op in self.KEPT else self.said.get(op)
            if handler is None:
                raise _Refused("E_ADA", f"FakeAda has no answer for {op}: set said[{op!r}].")
            return {"status": "done", "data": handler(args)}
        except _Refused as err:
            return {"status": "failed", "data": {"code": err.code, "reason": err.reason}}

    def _shown(self, name: str) -> dict[str, Any]:
        return {"name": name, "version": 1, "precedents": len(self.cases[name]), "ada": "fake"}

    def _models(self, _: dict[str, Any]) -> dict[str, Any]:
        return {"models": [self._shown(name) for name in sorted(self.models)]}

    def _model(self, args: dict[str, Any]) -> dict[str, Any]:
        return {**self._shown(args["model"]), "spec": self.models[args["model"]]}

    def _create(self, args: dict[str, Any]) -> dict[str, Any]:
        if args["name"] in self.models:
            raise _Refused("E_CONFLICT", f"There is a model named {args['name']} here already.")
        self.models[args["name"]], self.cases[args["name"]] = dict(args["spec"]), []
        return self._model({"model": args["name"]})

    def _delete(self, args: dict[str, Any]) -> dict[str, Any]:
        del self.models[args["model"]], self.cases[args["model"]]
        return {"name": args["model"], "deleted": True}

    def _history(self, _: dict[str, Any]) -> dict[str, Any]:
        one = {"version": 1, "active": True, "note": None, "made_by": None, "ada": "fake"}
        return {"versions": [one]}

    def _activate(self, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("version") == 1:
            raise _Refused("E_NO_CHANGE", "Version 1 is the active one already.")
        raise _Refused("E_VERSION_MISSING", f"{args['model']} has no version {args.get('version')}.")

    def _record_many(self, args: dict[str, Any]) -> dict[str, Any]:
        held, ids = self.cases[args["model"]], []
        for case in args["cases"]:
            self._recorded += 1
            ids.append(f"p{self._recorded}")
            held.append({"id": ids[-1], "outcome": None, "outcomes": {}, **case})
        return {"ids": ids, "added": len(ids), "replaced": 0, "precedents": len(held)}

    def _record(self, args: dict[str, Any]) -> dict[str, Any]:
        case = {k: v for k, v in args.items() if k != "model"}
        done = self._record_many({"model": args["model"], "cases": [case]})
        return {"id": done["ids"][0], "precedents": done["precedents"]}

    def _case(self, args: dict[str, Any]) -> dict[str, Any]:
        found = next((c for c in self.cases[args["model"]] if c["id"] == args["id"]), None)
        if found is None:
            raise _Refused("E_PRECEDENT_MISSING", f"no precedent {args['id']!r} here")
        return found

    def _grade(self, args: dict[str, Any]) -> dict[str, Any]:
        case, output, value = self._case(args), args.get("output"), args.get("value")
        if output is None:
            case["outcome"] = value
        else:
            case["outcomes"] = {**case["outcomes"], output: value}
        return {"id": case["id"], "output": output or "default", "value": value}

    def _forget(self, args: dict[str, Any]) -> dict[str, Any]:
        self.cases[args["model"]].remove(self._case(args))
        return {"id": args["id"], "forgotten": True, "precedents": len(self.cases[args["model"]])}

    def _decide(self, args: dict[str, Any]) -> dict[str, Any]:
        return {**self.decided(args), "model": args["model"], "version": 1, "ada": "fake"}


READS = frozenset({"SELECT"})  # a statement's type, as DuckDB's parser names it
CHANGES = READS | {"INSERT", "UPDATE", "DELETE", "MERGE_INTO", "CREATE", "DROP", "ALTER"}


def _duckdb() -> Any:
    """DuckDB, where a program's tests have it installed (the SDK itself is standard library only): None where not."""
    try:
        import duckdb
    except ImportError:
        return None
    return duckdb


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _shown(value: Any) -> Any:
    """A value of DuckDB's as rrotor answers it: a decimal as a number, bytes as base64, a date or a time as its
    text."""
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, bytes | bytearray):
        return base64.b64encode(value).decode()
    if isinstance(value, dict):
        return {str(k): _shown(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_shown(v) for v in value]
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    return value if value is None or isinstance(value, str | int | float | bool) else str(value)


class FakeDuck:
    """A program's DuckDB database as its ctx.duck meets it in tests: a real DuckDB, in memory, kept as long as the
    fake is (so a table one call made is there for the next), where `duckdb` is installed beside the tests. `files`
    and `data` are the folders `ctx.duck.file` and `ctx.duck.data` name (the Harness's own, unless given). `shared`
    ({dataset: rows}) is what `use` reads: each dataset under its alias for that one query, and one that is not
    there refused as ungranted (E_ACCESS_DENIED). `asked_as` lists each query made `as_agent`: (the agent, its SQL).
    The kinds of statement rrotor runs are held to here; its limits, and the access plan (an agent here still reads
    the program's own tables), are not. Where `duckdb` is not installed, each call answers what `answers` says of
    it (`{"duck": <operation>, ...}`), and fails E_DUCK when the test set none. `access` is the manifest's `duck`:
    "write", "read" or None.

    A publication (`ctx.duck.publish`) needs the table's key in `keys` ({table: [columns]}, as glyphh.json's
    `datasets` says it): its rows are merged by it (a key's last row wins), its deleted keys marked `_deleted_at`,
    its watermarks kept (`watermarks`), each one listed in `published`, and an id published again answers the same
    publication. rrotor's checks, rules, quarantine and schema comparison are not run here."""

    def __init__(
        self,
        access: str | None = "write",
        files: Path | None = None,
        data: Path | None = None,
        keys: Mapping[str, list[str]] | None = None,
    ) -> None:
        self.access, self.files, self.data = access, files, data
        self.keys: dict[str, list[str]] = {k: list(v) for k, v in (keys or {}).items()}
        self.shared: dict[str, list[dict[str, Any]]] = {}
        self.asked_as: list[tuple[str, str]] = []
        self.answers: Callable[[dict[str, Any]], Any] | None = None
        self.watermarks: dict[str, Any] = {}
        self.published: list[dict[str, Any]] = []
        self._stages: dict[str, dict[int, dict[str, list[Any]]]] = {}
        self._db: Any = None  # opened on first use

    def ask(self, ask: dict[str, Any]) -> dict[str, Any]:
        """One call of DuckDB, answered as rrotor answers the worker."""
        duckdb = _duckdb()
        try:
            if duckdb is None:
                if self.answers is None:
                    raise _Refused("E_DUCK", "duckdb is not installed here: set FakeDuck.answers")
                return {"status": "done", "data": self.answers(ask)}
            if self._db is None:
                self._db = duckdb.connect(":memory:")
            try:
                return {"status": "done", "data": getattr(self, f"_{ask['duck']}")(ask)}
            except duckdb.Error as err:
                raise _Refused("E_DUCK", " ".join(str(err).split())) from None
        except _Refused as err:
            return {"status": "failed", "data": {"code": err.code, "reason": err.reason}}

    def _statements(self, sql: str, allowed: frozenset[str]) -> list[Any]:
        found: list[Any] = self._db.extract_statements(sql)
        for one in found:
            kind = one.type.name
            if kind not in allowed:
                why = "writes: this is a read" if kind in CHANGES else "is not run here"
                raise _Refused("E_DUCK_READONLY" if kind in CHANGES else "E_DUCK_DENIED", f"A {kind} statement {why}.")
        return found

    def _param(self, value: Any) -> Any:
        mark = next(iter(value)) if isinstance(value, dict) and len(value) == 1 else None
        if mark not in ("$file", "$data"):
            return value
        root, rel = (self.files if mark == "$file" else self.data), str(value[mark])
        if root is not None and "*" in Path(rel).name:
            return sorted(str(p) for p in (root / rel).parent.glob(Path(rel).name))
        if root is None or not (root / rel).is_file():
            raise _Refused("E_DUCK_FILE", f"{rel} is not a file of this program's.")
        return str(root / rel)

    def _params(self, ask: dict[str, Any]) -> Any:
        given = ask.get("params")
        if isinstance(given, dict):
            return {k: self._param(v) for k, v in given.items()}
        return [self._param(v) for v in given or []] or None

    def _rows(self, how: str, rows: list[dict[str, Any]]) -> None:
        """Rows into a table as rrotor loads them: read by DuckDB as JSON, a line each."""
        with tempfile.TemporaryDirectory() as folder:
            arrived = Path(folder) / "rows.json"
            arrived.write_text("\n".join(json.dumps(r) for r in rows))
            source = "select * from read_json(?, format='newline_delimited')"
            self._db.execute(f"{how} {source}", [str(arrived)])

    def _query(self, ask: dict[str, Any]) -> dict[str, Any]:
        found = self._statements(ask["sql"], READS)
        if len(found) != 1:
            raise _Refused("E_DUCK", "A query is one statement.")
        if ask.get("as_agent"):
            self.asked_as.append((ask["as_agent"], ask["sql"]))
        limit, use = int(ask.get("limit") or 1000), ask.get("use") or {}
        try:
            for alias, dataset in use.items():
                if dataset not in self.shared:
                    raise _Refused("E_ACCESS_DENIED", f"Nothing grants this program {dataset}.")
                self._rows(f"create or replace temp table {_quoted(alias)} as", self.shared[dataset])
            done = self._db.execute(found[0], self._params(ask))
            columns = [{"name": c[0], "type": str(c[1])} for c in done.description or []]
            fetched = done.fetchmany(limit + 1)
        finally:
            for alias in use:
                self._db.execute(f"drop table if exists temp.main.{_quoted(alias)}")
        rows = [[_shown(v) for v in row] for row in fetched[:limit]]
        return {"columns": columns, "rows": rows, "truncated": len(fetched) > limit}

    def _execute(self, ask: dict[str, Any]) -> dict[str, Any]:
        found, changed = self._statements(ask["sql"], CHANGES), 0
        self._db.execute("begin")
        try:
            for one in found:
                row = self._db.execute(one, self._params(ask)).fetchone()
                if one.type.name in ("INSERT", "UPDATE", "DELETE"):
                    changed += int(row[0]) if row and isinstance(row[0], int) else 0
        except BaseException:
            self._db.execute("rollback")
            raise
        self._db.execute("commit")
        return {"statements": len(found), "rows": changed}

    def _load(self, ask: dict[str, Any]) -> dict[str, Any]:
        name, rows = str(ask["table"]), list(ask.get("rows") or [])
        if rows:
            held = "select 1 from information_schema.tables where table_schema = 'main' and table_name = ?"
            there = self._db.execute(held, [name]).fetchone()
            how = f"insert into {_quoted(name)} by name" if there and not ask.get("replace") else None
            self._rows(how or f"create or replace table {_quoted(name)} as", rows)
        return {"table": name, "rows": len(rows)}

    def _tables(self, _: dict[str, Any]) -> dict[str, Any]:
        found = self._db.execute(
            "select table_name, table_type from information_schema.tables where table_schema = 'main' order by 1"
        ).fetchall()
        out = []
        for name, kind in found:
            columns = self._db.execute(
                "select column_name, data_type from information_schema.columns where table_schema = 'main' "
                "and table_name = ? order by ordinal_position",
                [name],
            ).fetchall()
            count = self._db.execute(f"select count(*) from {_quoted(name)}").fetchone()  # noqa: S608
            out.append(
                {
                    "name": name,
                    "kind": "view" if kind == "VIEW" else "table",
                    "rows": count[0],
                    "columns": [{"name": c, "type": t} for c, t in columns],
                }
            )
        return {"tables": out}

    def _watermark(self, ask: dict[str, Any]) -> dict[str, Any]:
        return {"source": ask["source"], "value": self.watermarks.get(ask["source"])}

    def _publish(self, ask: dict[str, Any]) -> dict[str, Any]:
        """A publication as rrotor's is, merged by the key `keys` says: a batch staged, then, with `final`, all."""
        table, stage = str(ask["table"]), str(ask["stage"])
        key = self.keys.get(table)
        if key is None:
            raise _Refused(
                "E_PUBLISH", f"{table} is not one of this program's datasets: say its key in FakeDuck(keys=)."
            )
        if not ask.get("final"):
            batch = {"rows": list(ask.get("rows") or []), "deleted": list(ask.get("deleted") or [])}
            self._stages.setdefault(stage, {})[int(ask["batch"])] = batch
            return {"stage": stage, "batch": ask["batch"], "rows": len(batch["rows"]), "deleted": len(batch["deleted"])}
        staged = self._stages.pop(stage, {})
        seen = next((p for p in self.published if (p["id"], p["table"]) == (stage, table)), None)
        if seen is not None:
            return {**seen, "repeated": True}
        rows = {tuple(r.get(k) for k in key): r for n in sorted(staged) for r in staged[n]["rows"]}
        gone = [g for n in sorted(staged) for g in staged[n]["deleted"]]
        held = "select 1 from information_schema.tables where table_schema = 'main' and table_name = ?"
        there, quoted = self._db.execute(held, [table]).fetchone(), _quoted(table)
        if rows:
            self._rows("create or replace temp table _rrotor_staged as", list(rows.values()))
            if not there:
                made = f"create table {quoted} as select *, null::timestamptz as _deleted_at from _rrotor_staged"  # noqa: S608
                self._db.execute(made)
            else:
                matched = " and ".join(f"s.{_quoted(k)} = {quoted}.{_quoted(k)}" for k in key)
                kept = f"exists (select 1 from _rrotor_staged s where {matched})"  # noqa: S608
                self._db.execute(f"delete from {quoted} where {'true' if ask.get('replace') else kept}")  # noqa: S608
                self._db.execute(f"insert into {quoted} by name select * from _rrotor_staged")  # noqa: S608
        deleted = 0
        for one in gone if rows or there else []:
            values = (
                one if isinstance(one, dict) else dict(zip(key, one if isinstance(one, list) else [one], strict=False))
            )
            where = " and ".join(f"{_quoted(k)} = ?" for k in key)
            marked = self._db.execute(
                f"update {quoted} set _deleted_at = now() where _deleted_at is null and {where}",  # noqa: S608
                [values.get(k) for k in key],
            ).fetchone()
            deleted += int(marked[0])
        self.watermarks.update(ask.get("watermark") or {})
        version = 1 + sum(p["table"] == table for p in self.published)
        done = {
            "seq": len(self.published) + 1,
            "id": stage,
            "table": table,
            "version": version,
            "verdict": "passed",
            "rows_in": sum(len(staged[n]["rows"]) for n in staged),
            "merged": len(rows),
            "quarantined": 0,
            "deleted": deleted,
            "inputs": [{"dataset": d} for d in ask.get("uses") or []],
            "watermark": dict(ask.get("watermark") or {}),
            "repeated": False,
        }
        self.published.append(done)
        return done


ToolAnswer = Mapping[str, Any] | Callable[[dict[str, Any]], Mapping[str, Any]]


class FakeConnection:
    """A connection as a program's ctx.connection meets it in tests: `tools` its scope (the manifest's `tools`),
    `answers` what each tool answers (its result, `{"content": [...], "isError": bool}`, or a function of the
    arguments), `kind` "mcp" or "app". A tool with no answer answers an empty, successful result. `refuse` makes
    every call fail as rrotor would refuse it (E_LICENSE_REQUIRED, say); `calls` lists (tool, arguments)."""

    def __init__(
        self,
        tools: Iterable[str] = (),
        answers: Mapping[str, ToolAnswer] | None = None,
        kind: str = "mcp",
        refuse: str | None = None,
        runs: Mapping[str, Any] | None = None,
    ) -> None:
        self.tools, self.answers, self.kind, self.refuse = list(tools), dict(answers or {}), kind, refuse
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # ctx.remote: what each `<program>.<function>` of the rrotor it reaches answers (a Result, its data, or a
        # function of the inputs answering either); `remote_calls` lists (program.function, inputs)
        self.runs = dict(runs or {})
        self.rrotor = runs is not None  # a connection given runs is another rrotor's ("rrotor": true)
        self.remote_calls: list[tuple[str, dict[str, Any]]] = []

    def ask(self, ask: dict[str, Any]) -> dict[str, Any]:
        """One call of a tool, answered as rrotor answers the worker."""
        if self.refuse is not None:
            return {"status": "failed", "data": {"code": self.refuse, "reason": f"Refused: {self.refuse}."}}
        if "remote" in ask:
            return self._remote(ask["remote"])
        tool, arguments = str(ask["tool"]), dict(ask.get("arguments") or {})
        self.calls.append((tool, arguments))
        given = self.answers.get(tool, {"content": [], "isError": False})
        result = dict(given(arguments) if callable(given) else given)
        return {"status": "done", "data": {"content": [], "isError": False, **result}}

    def _remote(self, ask: dict[str, Any]) -> dict[str, Any]:
        callee, inputs = f"{ask['program']}.{ask['function']}", dict(ask["inputs"])
        if not self.rrotor:
            reason = 'This connection has no runs (on rrotor: it does not say "rrotor": true).'
            return {"status": "failed", "data": {"code": "E_CONNECTION_NOT_RROTOR", "reason": reason}}
        if "program_call" not in self.tools:
            reason = f"This connection's tools do not allow program_call: {', '.join(self.tools) or 'none'}."
            return {"status": "failed", "data": {"code": "E_CONNECTION_TOOL", "reason": reason}}
        if callee not in self.runs:
            return {"status": "failed", "data": {"code": "E_REMOTE", "reason": f"{callee} is not in this test's runs."}}
        self.remote_calls.append((callee, inputs))
        said = self.runs[callee]
        answer = said(inputs) if callable(said) else said
        found = answer if isinstance(answer, Result) else Result.done(answer)
        return {**found.to_json(), "run_id": f"remote:{callee}"}


class FakeCatalog:
    """The rrotor's data catalog as a program's ctx.catalog meets it in tests: `entries`, each a dataset as the
    catalog shows one (`{name, kind, owner, description, tags, columns: [{name, type}], …}`), listed by name.
    A search here is plain: the entries whose name, description, columns or tags hold the query."""

    def __init__(self, entries: Iterable[Mapping[str, Any]] = ()) -> None:
        self.entries: list[dict[str, Any]] = [dict(e) for e in entries]

    @staticmethod
    def _words(entry: dict[str, Any]) -> str:
        columns = [str(c["name"]) for c in entry.get("columns") or []]
        said = [str(entry["name"]), str(entry.get("description") or ""), *columns, *(entry.get("tags") or [])]
        return " ".join(said).lower()

    def ask(self, ask: dict[str, Any]) -> dict[str, Any]:
        """One read of the catalog, answered as rrotor answers the worker."""
        if ask["catalog"] == "show":
            found = next((e for e in self.entries if e["name"] == ask["dataset"]), None)
            if found is None:
                reason = f"The catalog has no dataset {ask['dataset']!r}."
                return {"status": "failed", "data": {"code": "E_DATASET_MISSING", "reason": reason}}
            return {"status": "done", "data": found}
        kind, owner, tag, query = (ask.get(k) for k in ("kind", "owner", "tag", "query"))
        if query:
            listed = [e for e in self.entries if str(query).lower() in self._words(e)]
        else:
            listed = [
                e
                for e in self.entries
                if kind in (None, e.get("kind"))
                and owner in (None, e.get("owner"))
                and (tag is None or tag in (e.get("tags") or []))
            ]
        return {"status": "done", "data": {"datasets": sorted(listed, key=lambda e: str(e["name"]))}}


class FakeHistory:
    """The runs' history as a program's ctx.history meets it in tests: `runs`, rows as rrotor shows them (`{id,
    program, function, version, status, caller, created_at, seconds, by}`), oldest first. Read as rrotor reads its
    own: the newest first, narrowed by program and function, and counted by status with the calls between them. A
    Harness without one refuses E_HISTORY_UNDECLARED, as rrotor does a manifest without `"history": "read"`."""

    def __init__(self, runs: Iterable[Mapping[str, Any]] = (), outcomes: Iterable[Mapping[str, Any]] = ()) -> None:
        self.runs: list[dict[str, Any]] = [dict(r) for r in runs]
        # ctx.history.outcomes: the rows, oldest first, answered the newest first; a test's `where` is not read here
        self.outcomes: list[dict[str, Any]] = [dict(r) for r in outcomes]

    def ask(self, ask: dict[str, Any]) -> dict[str, Any]:
        """One read of history, answered as rrotor answers the worker."""
        if ask["op"] == "outcomes":
            rows = list(reversed(self.outcomes))
            limit = int(ask.get("limit") or 100)
            return {"status": "done", "data": {"rows": rows[:limit], "truncated": len(rows) > limit}}
        if ask["op"] == "runs":
            program, function = ask.get("program"), ask.get("function")
            rows = [r for r in self.runs if program in (None, r["program"]) and function in (None, r["function"])]
            return {"status": "done", "data": {"runs": list(reversed(rows[-int(ask.get("limit") or 50) :]))}}
        since = ask.get("since")
        named = {r["id"]: f"{r['program']}.{r['function']}" for r in self.runs}
        programs: dict[str, dict[str, dict[str, int]]] = {}
        edges: dict[tuple[str, str, str], int] = {}
        for r in self.runs:
            if since is not None and r["created_at"] < since:
                continue
            held = programs.setdefault(r["program"], {}).setdefault(r["function"], {})
            held[r["status"]] = held.get(r["status"], 0) + 1
            if r.get("by") in named:
                edge = (named[r["by"]], f"{r['program']}.{r['function']}", str(r["caller"]))
                edges[edge] = edges.get(edge, 0) + 1
        calls = [{"from": a, "to": b, "via": via, "runs": n} for (a, b, via), n in sorted(edges.items())]
        return {"status": "done", "data": {"programs": programs, "calls": calls}}


class FakeProposals:
    """The rrotor's admin as a program's ctx.propose meets it in tests: each proposal kept (`proposed`: the program,
    its files, the note) and answered waiting, its version the next of that program's proposed here; with `refuse`
    (a code: E_RULES_PROPOSAL, E_BLOCKED, ...), every one refused with it. A Harness without one refuses
    E_PROPOSE_UNDECLARED, as rrotor does a manifest without `"propose": true`."""

    def __init__(self, refuse: str | None = None) -> None:
        self.refuse = refuse
        self.proposed: list[tuple[str, dict[str, str], str | None]] = []

    def ask(self, ask: dict[str, Any]) -> dict[str, Any]:
        """One proposal, answered as rrotor answers the worker."""
        if self.refuse is not None:
            return {"status": "failed", "data": {"code": self.refuse, "reason": "This test refuses it."}}
        self.proposed.append((str(ask["program"]), dict(ask["files"]), ask.get("note")))
        version = sum(name == ask["program"] for name, _, _ in self.proposed)
        screening = {"high": 0, "medium": 0, "low": 0}
        said = {"request": f"request-{len(self.proposed)}", "version": version, "state": "pending"}
        return {"status": "done", "data": {**said, "screening": screening}}


class Harness:
    """One run of a program module: `call`, then `resume` with each answer, as rrotor would."""

    def __init__(
        self,
        program: ModuleType,
        files: Path,
        *,
        approvals: Mapping[str, set[str]] | None = None,
        http: Http | None = None,
        today: Callable[[], Any] | None = None,
        data: Path | None = None,
        home: Path | None = None,
        clearance: float = 1.0,
        caller: str = "claude",
        secrets: Mapping[str, str] | None = None,
        declared: Iterable[str] | None = None,
        database: Path | None = None,
        clis: Mapping[str, FakeCli | None] | None = None,
        local_model: Callable[[str], str] | None = None,
        graph: FakeGraph | None = None,
        folders: Iterable[Mapping[str, str]] = (),
        ada: FakeAda | None = None,
        duck: FakeDuck | None = None,
        catalog: FakeCatalog | None = None,
        calls: Mapping[str, Any] | None = None,
        connections: Mapping[str, FakeConnection] | None = None,
        proposals: FakeProposals | None = None,
        history: FakeHistory | None = None,
        recurs: int | None = None,
        loop: Mapping[str, Any] | None = None,
        initiator: Mapping[str, Any] | None = None,
        contracts: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
        found: Sequence[Mapping[str, Any]] = (),
        grades: bool = False,
    ) -> None:
        # ctx.grade: each grade given, kept in `graded` ({run_id, score, objective, note}); without `grades` refused
        # E_GRADES_UNDECLARED, as a manifest without "grades": true is on rrotor
        self.grades = grades
        self.graded: list[dict[str, Any]] = []
        # ctx.find: the functions this run may call, as rrotor would list them ({program, function, contract, ...});
        # each filter keeps those whose contract says it (`feeds` is not read here: every one fits)
        self.found = [dict(f) for f in found]
        # ctx.contract_check: what each (from, to) answers ({compatible, missing, mismatched}); one not named is
        # refused E_CALL_DENIED, as a function the program may not call is on rrotor
        self.contracts = {k: dict(v) for k, v in (contracts or {}).items()}
        # ctx.recur: the loop's max iterations (none refuses E_RECUR_UNDECLARED, as a function without `recurs`
        # does); each next iteration asked is kept in `recurred` (its inputs), never run; `loop` is ctx.loop
        self.recurs, self.loop, self.initiator = recurs, loop, initiator
        self.recurred: list[dict[str, Any]] = []
        self.once: dict[str, Any] = {}  # ctx.once: each key's answer, kept across the calls of this Harness
        self.proposals = proposals  # ctx.propose: none refuses, as a manifest without "propose": true does
        self.history = history  # ctx.history: none refuses, as a manifest without "history": "read" does
        self.connections = dict(connections or {})  # ctx.connection: the connections the manifest names
        # ctx.call: what each `<program>.<function>` answers: a Result, its data (done), or a function of the inputs
        # answering either; one not named is refused E_CALL_UNDECLARED, as its absence from `calls` is on rrotor
        self.calls = dict(calls or {})
        self.call_calls: list[tuple[str, dict[str, Any]]] = []  # each call made: (program.function, inputs)
        self.call_versions: dict[str, int] = {}  # each callee a call pinned a version of: that version
        self.program, self.files, self.database = program, files, database
        self.duck = duck or FakeDuck(None)  # ctx.duck: a manifest that names none refuses, as on rrotor
        self.duck.files, self.duck.data = self.duck.files or files, self.duck.data or data  # its files: the run's own
        self.catalog = catalog or FakeCatalog()  # ctx.catalog: the datasets a test says there are
        self.ada = ada or FakeAda(None)  # ctx.ada: a manifest that names none refuses, as on rrotor
        self.folders = tuple(folders)  # ctx.folders: the machine's folders the run is given
        self.graph = graph or FakeGraph(None)  # ctx.graph: a manifest that names none refuses, as on rrotor
        self.clis = dict(clis or {})  # the CLIs the manifest names: None for one not on the rrotor
        self.cli_calls: list[tuple[str, list[str], str | None]] = []
        self.local_model = local_model
        self.local_model_requests: list[dict[str, Any]] = []
        self.agent_calls: list[tuple[str, str]] = []  # each prompt a program sent an agent: (the CLI, the prompt)
        self.secrets = Secrets(declared if declared is not None else (secrets or {}), secrets)
        self.data, self.clearance, self.caller = data, clearance, caller
        self.home = home if home is not None else Path(str(getattr(program, "__file__", "."))).parent
        self.approvals = {k: frozenset(v) for k, v in (approvals or {}).items()}
        self.http = http or FakeHttp({})
        self.today = today
        self.state = RunState()
        self.logs: list[dict[str, Any]] = []
        self.published: dict[str, Any] = {}  # what the program published (ctx.publish), by key: the last of each
        self.function = ""
        self.inputs: dict[str, Any] = {}
        self.pending: dict[str, str] | None = None
        self.ended = False

    def _ctx(self, answer: Any = None) -> Ctx:
        def sink(op: str, data: dict[str, Any]) -> None:
            if op == "log":
                self.logs.append(data)
            elif op == "publish":
                self.published[data["key"]] = data["data"]

        return Ctx(
            inputs=self.inputs,
            approvals=self.approvals.get(self.function, frozenset()),
            state=self.state,
            files=self.files,
            http=self.http,
            answer=answer,
            sink=sink,
            today=self.today,
            data=self.data,
            home=self.home,
            clearance=self.clearance,
            caller=self.caller,
            secrets=self.secrets,
            database=self.database,
            clis={
                k: {"allow": c.allow, "approvals": c.approvals, "agent": c.agent is not None} if c else None
                for k, c in self.clis.items()
            },
            request=self._cli,
            graph=Graph(self.graph.access, self.graph.ask),
            ada=Ada(self.ada.access, self.ada.ask),
            duck=Duck(self.duck.access, self.duck.ask),
            catalog=Catalog(self.catalog.ask),
            folders=self.folders,
            initiator=self.initiator,
            loop=self.loop,
            connections=Connections(
                {name: {"kind": c.kind, "tools": c.tools} for name, c in self.connections.items()},
                lambda ask: self.connections[ask["connection"]].ask(ask),
            ),
        )

    def _call(self, ask: dict[str, Any]) -> dict[str, Any]:
        """ctx.call, answered as the test says the callee answers."""
        callee, inputs = f"{ask['program']}.{ask['function']}", dict(ask["inputs"])
        if callee not in self.calls:
            reason = f"{callee} is not in this test's calls (on rrotor: not in the function's calls)."
            return {"status": "failed", "data": {"code": "E_CALL_UNDECLARED", "reason": reason}}
        self.call_calls.append((callee, inputs))
        if ask.get("version") is not None:
            self.call_versions[callee] = int(ask["version"])
        said = self.calls[callee]
        answer = said(inputs) if callable(said) else said
        found = answer if isinstance(answer, Result) else Result.done(answer)
        return {**found.to_json(), "run_id": f"call-{callee}"}

    def _recur(self, ask: dict[str, Any]) -> dict[str, Any]:
        """ctx.recur, answered as rrotor would: the next iteration kept, or refused past the loop's max."""
        if self.recurs is None:
            reason = "This test declares no loop (on rrotor: the function's glyphh.json says no recurs)."
            return {"status": "failed", "data": {"code": "E_RECUR_UNDECLARED", "reason": reason}}
        iteration = int((self.loop or {}).get("iteration") or 1) + 1
        if iteration > self.recurs:
            reason = f"This loop runs {self.recurs} iterations at most."
            return {"status": "failed", "data": {"code": "E_RECUR_LIMIT", "reason": reason}}
        self.recurred.append(dict(ask["inputs"]))
        return {"status": "done", "data": {"loop": str((self.loop or {}).get("id") or "loop"), "iteration": iteration}}

    def _once(self, ask: dict[str, Any]) -> dict[str, Any]:
        key = str(ask["key"])
        if "value" in ask:
            self.once[key] = ask["value"]
            return {"status": "done", "data": {"kept": True}}
        return {"status": "done", "data": {"held": key in self.once, "value": self.once.get(key)}}

    def _grade(self, ask: dict[str, Any]) -> dict[str, Any]:
        if not self.grades:
            reason = 'This test gives no grades (on rrotor: glyphh.json does not say "grades": true).'
            return {"status": "failed", "data": {"code": "E_GRADES_UNDECLARED", "reason": reason}}
        score = ask["score"]
        if isinstance(score, bool) or not isinstance(score, int | float) or not 0 <= score <= 1:
            return {"status": "failed", "data": {"code": "E_GRADE", "reason": "A grade's score is from 0 to 1."}}
        self.graded.append(dict(ask))
        return {"status": "done", "data": {**ask, "score": float(score), "by": "run:test", "at": "now"}}

    def _cli(self, ask: dict[str, Any]) -> dict[str, Any]:
        if "local_model" in ask:
            if self.local_model is None:
                reason = "This test provides no local model."
                return {"status": "failed", "data": {"code": "E_MODEL_UNDECLARED", "reason": reason}}
            self.local_model_requests.append(ask["local_model"])
            return {"status": "done", "data": self.local_model(ask["local_model"]["prompt"])}
        if "call" in ask:
            return self._call(ask["call"])
        if "recur" in ask:
            return self._recur(ask["recur"])
        if "once" in ask:
            return self._once(ask["once"])
        if "find" in ask:
            return {"status": "done", "data": {"functions": [f for f in self.found if _matches(f, ask["find"])]}}
        if "contract" in ask:
            pair = (ask["contract"]["from"], ask["contract"]["to"])
            if pair not in self.contracts:
                reason = f"This test says nothing of {pair[0]} → {pair[1]} (on rrotor: one it may not call)."
                return {"status": "failed", "data": {"code": "E_CALL_DENIED", "reason": reason}}
            return {"status": "done", "data": {"from": pair[0], "to": pair[1], **self.contracts[pair]}}
        if "grade" in ask:
            return self._grade(ask["grade"])
        if "history" in ask:
            if self.history is None:
                reason = 'This test has no history (on rrotor: glyphh.json does not say "history": "read").'
                return {"status": "failed", "data": {"code": "E_HISTORY_UNDECLARED", "reason": reason}}
            return self.history.ask(ask["history"])
        if "propose" in ask:
            if self.proposals is None:
                reason = 'This test has no proposals (on rrotor: glyphh.json does not say "propose": true).'
                return {"status": "failed", "data": {"code": "E_PROPOSE_UNDECLARED", "reason": reason}}
            return self.proposals.ask(ask["propose"])
        name = ask["cli"]
        fake = self.clis[name]
        assert fake is not None  # noqa: S101  (ctx.cli refuses a CLI that is not here first)
        if "agent" in ask:  # ctx.agent: a prompt of a session, or its end
            given = ask["agent"]
            if given.get("end") is True:
                return {"status": "done", "data": {"ended": True, "files": dict(fake.made)}, "run_id": given["session"]}
            self.agent_calls.append((name, given["prompt"]))
            reply = fake.agent(given["prompt"]) if callable(fake.agent) else fake.agent
            said = {"reply": str(reply), "tools": [], "stop_reason": "end_turn"}
            return {"status": "needs_input", "data": said, "run_id": given.get("session") or f"agent-{name}"}
        args, stdin = list(ask["args"]), ask.get("stdin")
        self.cli_calls.append((name, args, stdin))
        return {"status": "done", "data": fake.run(args, stdin).to_json()}

    def _run(self, answer: Any) -> Result:
        ctx = self._ctx(answer)
        failed = lifecycle("load", getattr(self.program, "load", None), ctx)
        outcome = (
            Outcome(failed) if failed else invoke(self.function, getattr(self.program, self.function), ctx, self.inputs)
        )
        self.pending = outcome.pending
        if not outcome.result.waiting:
            lifecycle("end", getattr(self.program, "end", None), ctx)
            self.ended = True
        ctx.close()
        return outcome.result

    def call(self, function: str, inputs: dict[str, Any] | None = None) -> Result:
        self.function, self.inputs = function, dict(inputs or {})
        return self._run(None)

    def resume(self, answer: Any) -> Result:
        """`continue` with `answer`: an approval's is {"approved": bool}, an input's is the value."""
        if self.pending is None:
            raise RuntimeError("This run is not waiting.")
        self.state.record(self.pending, answer)
        return self._run(answer)


def _matches(found: Mapping[str, Any], wanted: Mapping[str, Any]) -> bool:
    """Whether a function a Harness finds fits ctx.find's filters, read from its contract."""
    said = found.get("contract") or {}
    if wanted.get("classification") and wanted["classification"] not in said.get("classifications", []):
        return False
    return all(not wanted.get(k) or wanted[k] in said.get(k, []) for k in ("consumes", "produces"))

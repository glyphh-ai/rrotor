"""Network tests (docs/specs/chn-completion.md, 4): several versions of several programs run together as tests of a
version, their calls between them allowed, their connections, agents and CLIs answered from fixtures, their
graph, DuckDB and Ada forked into a throwaway folder deleted after.

A network test is the runner's (rrotord/runner/engine.py, `network_test`): this module keeps what one is, answers
its fixtures and reads its runs back as the answer. Nothing a test's runs ask reaches the network: a connection,
agent or CLI without a fixture fails `E_FIXTURE`."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rrotord import contracts
from rrotord.errors import BadRequest, NotFound
from rrotord.graph import Graph

PROGRAMS_MAX = 20  # the programs one network test runs at most
CONTRACT_CODES = ("E_OUTPUT", "E_POSTCONDITION", "E_PRECONDITION", "E_FIXTURE")  # a test with one of these fails


@dataclass
class Network:
    """One network test: its programs at their versions, its fixtures, its forked stores, and its runs."""

    id: str
    programs: dict[str, int]
    fixtures: dict[str, Any]
    folder: Path
    graph: Graph | None = None
    ada: Any = None
    guard: Any = None
    runs: list[str] = field(default_factory=list)
    tokens: int = 0
    tasks: set[Any] = field(default_factory=set)  # its loops' next iterations, being started

    def version(self, program: str) -> int:
        """The version of `program` this test runs; one not under test is refused, E_NETWORK."""
        if program not in self.programs:
            raise NotFound(f"{program} is not one of this test's programs.", code="E_NETWORK")
        return self.programs[program]

    def _fixture(self, kind: str, name: str) -> Any:
        found = (self.fixtures.get(kind) or {}).get(name)
        if found is None:
            raise NotFound(
                f"This test has no fixture for the {kind[:-1]} {name}: nothing reaches out.", code="E_FIXTURE"
            )
        if isinstance(found, dict) and isinstance(found.get("tokens"), int):
            self.tokens += int(found["tokens"])
        return found

    def connection(self, name: str, tool: Any) -> dict[str, Any]:
        """A connection's tool, answered from `connections["<conn>.<tool>"]`: `{result, tokens?}`, the result an
        MCP tool result (`{content, isError, structuredContent?}`) or any JSON, given as its structuredContent."""
        found = self._fixture("connections", f"{name}.{tool}")
        result = found.get("result") if isinstance(found, dict) and "result" in found else found
        if isinstance(result, dict) and "isError" in result:
            return result
        return {"content": [], "structuredContent": result, "isError": False}

    def cli(self, name: str) -> dict[str, Any]:
        """A CLI's command, answered from `clis["<cli>"]`: `{exit_code, stdout, stderr?, tokens?}`."""
        found = self._fixture("clis", name)
        said = found if isinstance(found, dict) else {"stdout": str(found)}
        return {
            "exit_code": int(said.get("exit_code") or 0),
            "stdout": str(said.get("stdout") or ""),
            "stderr": str(said.get("stderr") or ""),
            "truncated": False,
        }

    def agent(self, name: str, ask: dict[str, Any]) -> dict[str, Any]:
        """An agent's turn, answered from `agents["<cli>"]`: a reply, or `{reply, tools?, files?, tokens?}`; its
        end answers the fixture's files."""
        if ask.get("end") is True:
            said = (self.fixtures.get("agents") or {}).get(name)
            files = said.get("files") if isinstance(said, dict) else None
            return {"status": "done", "data": {"files": dict(files or {})}, "run_id": f"fixture:{name}"}
        found = self._fixture("agents", name)
        said = found if isinstance(found, dict) else {"reply": str(found)}
        turn = {
            "reply": str(said.get("reply") or ""),
            "tools": list(said.get("tools") or []),
            "stop_reason": "end_turn",
        }
        return {"status": "needs_input", "data": turn, "run_id": f"fixture:{name}"}

    def close(self) -> None:
        """Its forked stores closed and its folder deleted."""
        if self.graph is not None:
            self.graph.close()
        if self.ada is not None:
            self.ada.close()
        shutil.rmtree(self.folder, ignore_errors=True)


def asked(data: dict[str, Any]) -> tuple[dict[str, int], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """A network test's request read: `programs {name: version}`, `entry {program, function?, inputs?}`, `fixtures
    {connections?, agents?, clis?}`, `expect {status?, outputs?}`; refused E_NETWORK when it does not read."""
    programs, entry = data.get("programs"), data.get("entry")
    fixtures, expect = data.get("fixtures") or {}, data.get("expect") or {}
    shape = "Send {programs: {name: version}, entry: {program, function?, inputs?}, fixtures?, expect?}."
    if not isinstance(programs, dict) or not programs or len(programs) > PROGRAMS_MAX:
        raise BadRequest(shape, code="E_NETWORK")
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in programs.values()):
        raise BadRequest("Each program's version is a whole number from 1.", code="E_NETWORK")
    if not isinstance(entry, dict) or entry.get("program") not in programs:
        raise BadRequest(
            "The entry is {program, function?, inputs?}, one of the programs under test.", code="E_NETWORK"
        )
    if not isinstance(entry.get("inputs") or {}, dict) or not isinstance(entry.get("function") or "start", str):
        raise BadRequest(shape, code="E_NETWORK")
    if not isinstance(fixtures, dict) or not all(isinstance(fixtures.get(k) or {}, dict) for k in FIXTURES):
        raise BadRequest("fixtures is {connections?, agents?, clis?}, each an object.", code="E_NETWORK")
    if not isinstance(expect, dict) or (expect.get("outputs") is not None and not isinstance(expect["outputs"], dict)):
        raise BadRequest("expect is {status?, outputs?: a JSON Schema}.", code="E_NETWORK")
    return {str(k): int(v) for k, v in programs.items()}, entry, fixtures, expect


FIXTURES = ("connections", "agents", "clis")


def folder() -> Path:
    """A throwaway folder for one test's forked stores."""
    return Path(tempfile.mkdtemp(prefix="rrotor-network-"))


def fork_graph(graph: Graph | None, into: Path) -> Graph | None:
    """The graph copied into `into` (an online backup: the graph stays in use)."""
    if graph is None:
        return None
    forked = Graph(into)
    forked.path.parent.mkdir(parents=True, exist_ok=True)
    with graph._read() as db:
        target = sqlite3.connect(forked.path)
        try:
            db.backup(target)
        finally:
            target.close()
    return forked


def fork_tree(source: Path, into: Path) -> None:
    """A store's folder copied, when there is one."""
    if source.exists():
        shutil.copytree(source, into, dirs_exist_ok=True)


def answered(network: Network, runs: list[Any], entry: Any, expect: dict[str, Any]) -> dict[str, Any]:
    """What a network test answers: each run, the tree of calls, the fixtures' tokens and whether it passed (the
    entry ended as expected, its data meets `expect.outputs`, and no run broke a contract or missed a fixture)."""
    said = []
    for run in runs:
        data = (run.result or {}).get("data")
        code = data.get("code") if run.status == "failed" and isinstance(data, dict) else None
        said.append(
            {
                "run_id": run.id,
                "program": run.program,
                "function": run.function,
                "version": run.version,
                "status": run.status,
                "seconds": round(run.seconds, 3),
                "by": run.by,
                "code": code,
            }
        )
    tree = [{"from": r.by, "to": r.id} for r in runs if r.by is not None]
    wrong = contracts.output_error(expect.get("outputs"), (entry.result or {}).get("data"))
    broken = [r for r in said if r["code"] in CONTRACT_CODES]
    passed = entry.status == str(expect.get("status") or "done") and wrong is None and not broken
    return {
        "test": network.id,
        "passed": passed,
        "entry": {"run_id": entry.id, "status": entry.status, "data": (entry.result or {}).get("data")},
        "expect": {"outputs": wrong} if wrong is not None else {},
        "runs": said,
        "calls": tree,
        "tokens": network.tokens,
    }

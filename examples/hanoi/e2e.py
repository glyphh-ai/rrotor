"""hanoi end to end, as a user runs it (examples/hanoi/PROTOCOL.md): deploy the program to a running rrotor as a git
bundle, grant it the calls it makes of itself, solve the towers asked for, and hold the answers and rrotor's own
record of the runs to the pass bar. With --runaway, a program that calls itself with no end is run too, and the
chain's budget alone must stop it (--budget: the rrotor's RROTOR_CALL_RUNS). Standard library only.

    RROTOR_TOKEN=<the local token> python examples/hanoi/e2e.py [--url http://127.0.0.1:7777] [--discs 5]
    RROTOR_TOKEN=... python examples/hanoi/e2e.py --url http://127.0.0.1:7778 --discs 10 12 --runaway --budget 5000

Exits 0 when every check passes, 1 with each miss listed when one does not."""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SOURCES = ("glyphh.json", "program.py", "tower.html")
DONE = {"done", "failed", "cancelled", "expired"}
RUNAWAY = {  # a function that calls itself with no end: only the budget stops it
    "glyphh.json": json.dumps(
        {
            "name": "runaway",
            "version": 1,
            "description": "Calls itself forever: the test of the chain's budget (examples/hanoi/PROTOCOL.md, 3)",
            "python": "3.13",
            "functions": {"start": {"writes": False, "calls": ["runaway.start"]}},
            "limits": {"seconds": 60, "memory_mb": 128},
        },
        indent=2,
    ),
    "program.py": (
        "from rrotor import Result\n\n\n"
        "def start(ctx, inputs):\n"
        '    n = inputs.get("n", 0)\n'
        '    ctx.call("runaway", "start", {"n": n + 1})\n'
        '    return Result.done({"n": n})\n'
    ),
}


def grant_of(program: str) -> dict[str, Any]:
    return {
        "id": f"{program}-recurses",
        "to": f"program:{program}",
        "action": "call",
        "on": {"program": program},
        "note": f"{program} calls itself: each call is a child run (examples/hanoi)",
    }


class Rrotor:
    def __init__(self, url: str, token: str) -> None:
        self.url, self.token = url.rstrip("/"), token

    def ask(self, method: str, path: str, body: Any = None, auth: bool = True) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"{self.url}{path}", data=data, method=method)  # noqa: S310 (the rrotor named)
        if auth:
            req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=3600) as res:  # noqa: S310
                return json.loads(res.read() or b"null")
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path}: {e.code} {e.read().decode(errors='replace')[:500]}") from e

    def run(self, run_id: str) -> dict[str, Any]:
        return dict(self.ask("GET", f"/v1/runs/{run_id}"))


def bundle(name: str, files: dict[str, str]) -> dict[str, str]:
    """A program's files as one commit in a git bundle, as the README deploys hello."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / name
        repo.mkdir()
        for path, text in files.items():
            (repo / path).write_text(text)
        git = ["git", "-C", str(repo), "-c", "user.name=hanoi", "-c", "user.email=hanoi@example.com"]
        subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", name], check=True)
        commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run([*git, "bundle", "create", "-q", str(Path(tmp) / "p.bundle"), "main"], check=True)
        data = (Path(tmp) / "p.bundle").read_bytes()
    return {"bundle": base64.b64encode(data).decode(), "commit": commit}


def deploy(r: Rrotor, name: str, files: dict[str, str]) -> None:
    """The program deployed, and the one grant of call it needs added to the plan in force (every other kept)."""
    deployed = r.ask("POST", "/v1/programs/deploy", bundle(name, files))
    print(f"deployed {name}", {k: deployed.get(k) for k in ("version", "state", "status") if k in deployed})
    grant = grant_of(name)
    plan = r.ask("GET", "/v1/access")
    grants = [g for g in plan.get("grants", []) if g.get("id") != grant["id"]]
    r.ask("PUT", "/v1/access", {"grants": [*grants, grant]})


def finished(r: Rrotor, run: dict[str, Any]) -> dict[str, Any]:
    run_id = run["run_id"]
    for _ in range(3600):
        got = r.run(run_id)
        if got.get("status") in DONE:
            return got
        time.sleep(1)
    raise SystemExit(f"run {run_id} did not finish in an hour")


def data_of(run: dict[str, Any]) -> Any:
    result = run.get("result") or {}
    return result.get("data") if isinstance(result, dict) and "data" in result else run.get("data")


def replay(moves: list[list[Any]], discs: int, source: str, target: str) -> list[str]:
    """Each rule a move breaks, replayed on three pegs; none when the tower ends whole on the target."""
    pegs: dict[str, list[int]] = {"A": [], "B": [], "C": []}
    pegs[source] = list(range(discs, 0, -1))
    misses = []
    for i, (disc, frm, to) in enumerate(moves, 1):
        if not pegs[frm] or pegs[frm][-1] != disc:
            misses.append(f"move {i}: disc {disc} is not on top of {frm}")
            break
        if pegs[to] and pegs[to][-1] < disc:
            misses.append(f"move {i}: disc {disc} put on the smaller disc {pegs[to][-1]}")
            break
        pegs[to].append(pegs[frm].pop())
    if not misses and pegs[target] != list(range(discs, 0, -1)):
        misses.append(f"the tower did not end whole on {target}: {pegs}")
    return misses


def walk(r: Rrotor, run: dict[str, Any], discs: int, seen: set[str], misses: list[str]) -> list[list[Any]]:
    """rrotor's record of this run and the runs it called, checked against the bar; answers the run's moves."""
    where = f"{run['run_id']} ({discs} discs)"
    if run["run_id"] in seen:
        misses.append(f"{where}: seen twice")
    seen.add(run["run_id"])
    if run.get("function") != "solve" or run.get("status") != "done":
        misses.append(f"{where}: is {run.get('function')} {run.get('status')}, not solve done")
    moves = (data_of(run) or {}).get("moves", [])
    if len(moves) != 2**discs - 1:
        misses.append(f"{where}: {len(moves)} moves for {discs} discs")
    called = [(c.get("program"), c.get("function")) for c in run.get("called") or []]
    expected = [("hanoi", "solve")] * 2 if discs > 1 else []
    if called != expected:
        misses.append(f"{where}: called {called}, not {expected}")
        return moves
    if expected:
        first, second = (walk(r, r.run(c["run_id"]), discs - 1, seen, misses) for c in run["called"])
        k = len(first)
        if moves[:k] != first or len(moves) <= k or moves[k][0] != discs or moves[k + 1 :] != second:
            misses.append(f"{where}: its moves are not its children's around its largest disc")
    return moves


def check(r: Rrotor, discs: int) -> list[str]:
    started = time.monotonic()
    root = finished(r, r.ask("POST", "/v1/runs", {"program": "hanoi", "function": "solve", "inputs": {"discs": discs}}))
    seconds = time.monotonic() - started
    misses = []
    moves = (data_of(root) or {}).get("moves", [])
    misses += replay(moves, discs, "A", "C")
    seen: set[str] = set()
    walk(r, root, discs, seen, misses)
    children, want = len(seen) - 1, max(0, 2**discs - 2)
    if children != want:
        misses.append(f"{children} child runs, not {want}")
    print(
        f"{discs} discs: {len(moves)} moves, {children} child runs of solve (from rrotor's records), "
        f"{discs - 1} deep, root {root['run_id']}, {seconds:.1f} s, {'PASS' if not misses else 'FAIL'}"
    )
    return misses


def runaway(r: Rrotor, budget: int) -> list[str]:
    """A function that calls itself forever, stopped by the budget alone; the rrotor well afterwards."""
    deploy(r, "runaway", RUNAWAY)
    started = time.monotonic()
    root = finished(r, r.ask("POST", "/v1/runs", {"program": "runaway", "function": "start", "inputs": {}}))
    seconds = time.monotonic() - started
    misses = []
    code = (data_of(root) or {}).get("code")
    if root.get("status") != "failed" or code != "E_BUDGET":
        misses.append(f"runaway root ended {root.get('status')} {code}, not failed E_BUDGET")
    chain, at, statuses = 0, root, set()
    while at.get("called"):  # one child each, down the chain (no recursion here: it is budget-deep)
        at = r.run(at["called"][0]["run_id"])
        chain += 1
        statuses.add(at.get("status"))
    if chain != budget:
        misses.append(f"runaway chain is {chain} child runs, not the budget's {budget}")
    if statuses - DONE:
        misses.append(f"runaway runs still going: {statuses - DONE}")
    deepest = (data_of(at) or {}).get("reason", "")
    healthy = r.ask("GET", "/healthz", auth=False)
    print(
        f"runaway: stopped at {chain} child runs by the budget ({code}), {seconds:.1f} s; deepest: {deepest!r}; "
        f"healthz {healthy}; {'PASS' if not misses else 'FAIL'}"
    )
    return misses


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("RROTOR_URL", "http://127.0.0.1:7777"))
    parser.add_argument("--discs", type=int, nargs="+", default=[5])
    parser.add_argument("--runaway", action="store_true", help="run the runaway recursion too, then 5 discs again")
    parser.add_argument("--budget", type=int, default=32, help="the rrotor's RROTOR_CALL_RUNS")
    args = parser.parse_args()
    token = os.environ.get("RROTOR_TOKEN")
    if not token:
        print("RROTOR_TOKEN is not set: the rrotor's local token", file=sys.stderr)
        return 2
    r = Rrotor(args.url, token)
    print("rrotor", r.ask("GET", "/v1/health").get("version"), "at", args.url)
    deploy(r, "hanoi", {name: (HERE / name).read_text() for name in SOURCES})
    misses = [m for n in args.discs for m in check(r, n)]
    if args.runaway:
        misses += runaway(r, args.budget)
        misses += check(r, 5)  # the rrotor unhurt: a fresh solve passes the bar
    for m in misses:
        print("  MISS", m)
    return 1 if misses else 0


if __name__ == "__main__":
    sys.exit(main())

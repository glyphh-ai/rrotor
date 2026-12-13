"""hanoi end to end, as a user runs it (examples/hanoi/PROTOCOL.md): deploy the program to a running rrotor as a git
bundle, grant it the calls it makes of itself, solve 5 and 8 discs, and hold the answers and rrotor's own record of
the runs to the pass bar. Standard library only.

    RROTOR_TOKEN=<the local token> python examples/hanoi/e2e.py [--url http://127.0.0.1:7777] [--discs 5 8]

Exits 0 when every check passes, 1 with each miss listed when one does not."""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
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
GRANT = {
    "id": "hanoi-recurses",
    "to": "program:hanoi",
    "action": "call",
    "on": {"program": "hanoi"},
    "note": "hanoi calls its own levels: each half of a tower is a child run (examples/hanoi)",
}
DONE = {"done", "failed", "cancelled", "expired"}


class Rrotor:
    def __init__(self, url: str, token: str) -> None:
        self.url, self.token = url.rstrip("/"), token

    def ask(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"{self.url}{path}", data=data, method=method)  # noqa: S310 (the rrotor named)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=900) as res:  # noqa: S310
                return json.loads(res.read() or b"null")
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path}: {e.code} {e.read().decode(errors='replace')[:500]}") from e


def bundle() -> dict[str, str]:
    """The program's files as one commit in a git bundle, as the README deploys hello."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "hanoi"
        repo.mkdir()
        for name in SOURCES:
            shutil.copy(HERE / name, repo / name)
        git = ["git", "-C", str(repo), "-c", "user.name=hanoi", "-c", "user.email=hanoi@example.com"]
        subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "hanoi"], check=True)
        commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run([*git, "bundle", "create", "-q", str(Path(tmp) / "hanoi.bundle"), "main"], check=True)
        data = (Path(tmp) / "hanoi.bundle").read_bytes()
    return {"bundle": base64.b64encode(data).decode(), "commit": commit}


def grant(r: Rrotor) -> None:
    """The one grant of call the program needs, added to the plan in force (every other grant kept)."""
    plan = r.ask("GET", "/v1/access")
    grants = [g for g in plan.get("grants", []) if g.get("id") != GRANT["id"]]
    r.ask("PUT", "/v1/access", {"grants": [*grants, GRANT]})


def finished(r: Rrotor, run: dict[str, Any]) -> dict[str, Any]:
    run_id = run["run_id"]
    for _ in range(900):
        got = r.ask("GET", f"/v1/runs/{run_id}")
        if got.get("status") in DONE:
            return dict(got)
        time.sleep(1)
    raise SystemExit(f"run {run_id} did not finish in 15 minutes")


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


def walk(r: Rrotor, run: dict[str, Any], depth: int, discs: int, seen: set[str], misses: list[str]) -> list[list[Any]]:
    """rrotor's record of this run and the runs it called, checked against the bar; answers the run's moves."""
    function = run.get("function")
    want = "solve" if depth == 0 else f"level_{depth}"
    where = f"{run['run_id']} (depth {depth})"
    if run["run_id"] in seen:
        misses.append(f"{where}: seen twice")
    seen.add(run["run_id"])
    if function != want or run.get("status") != "done":
        misses.append(f"{where}: is {function} {run.get('status')}, not {want} done")
    moves = (data_of(run) or {}).get("moves", [])
    if len(moves) != 2**discs - 1:
        misses.append(f"{where}: {len(moves)} moves for {discs} discs")
    called = run.get("called") or []
    bottom = depth == 4 or discs <= 1
    expected = [] if bottom else [("hanoi", f"level_{depth + 1}")] * 2
    if [(c.get("program"), c.get("function")) for c in called] != expected:
        misses.append(f"{where}: called {[(c.get('program'), c.get('function')) for c in called]}, not {expected}")
        return moves
    if called:
        first, second = (
            walk(r, r.ask("GET", f"/v1/runs/{c['run_id']}"), depth + 1, discs - 1, seen, misses) for c in called
        )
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
    walk(r, root, 0, discs, seen, misses)
    children = len(seen) - 1
    want = sum(2**d for d in range(1, min(4, discs - 1) + 1)) if discs > 1 else 0
    if children != want:
        misses.append(f"{children} child runs, not {want}")
    print(
        f"{discs} discs: {len(moves)} moves, {children} child runs, root {root['run_id']}, {seconds:.1f} s, "
        f"{'PASS' if not misses else 'FAIL'}"
    )
    return misses


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("RROTOR_URL", "http://127.0.0.1:7777"))
    parser.add_argument("--discs", type=int, nargs="+", default=[5, 8])
    args = parser.parse_args()
    token = os.environ.get("RROTOR_TOKEN")
    if not token:
        print("RROTOR_TOKEN is not set: the rrotor's local token", file=sys.stderr)
        return 2
    r = Rrotor(args.url, token)
    print("rrotor", r.ask("GET", "/v1/health").get("version"), "at", args.url)
    deployed = r.ask("POST", "/v1/programs/deploy", bundle())
    print("deployed hanoi", {k: deployed.get(k) for k in ("version", "state", "status") if k in deployed})
    grant(r)
    misses = [m for n in args.discs for m in check(r, n)]
    for m in misses:
        print("  MISS", m)
    return 1 if misses else 0


if __name__ == "__main__":
    sys.exit(main())

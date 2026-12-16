"""Cell observations live outside program mounts and ordinary run history."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from rrotord.errors import BadRequest, Forbidden, Unavailable
from rrotord.programs import Version
from rrotord.runner.record import Run
from rrotord.store import read_json


class Trajectories:
    def __init__(self, data: Path) -> None:
        self.root = data / "research"

    def _table(self, program: str) -> sqlite3.Connection:
        folder = self.root / "trajectories"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        db = sqlite3.connect(folder / f"{program}.sqlite3")
        db.execute("CREATE TABLE IF NOT EXISTS steps (id INTEGER PRIMARY KEY, observation TEXT NOT NULL)")
        return db

    def record(
        self, run: Run, cell: Version, function: str, inputs: dict[str, Any], output: Any, mode: str, step: str
    ) -> None:
        if run.trial or not cell.manifest.trajectory:
            return
        row = {
            "run_id": run.id,
            "chain": (run.chain or {}).get("id", run.id),
            "model": run.model_access,
            "program": cell.program,
            "commit_sha": cell.commit_sha,
            "version": cell.version,
            "function": function,
            "step": step,
            "mode": mode,
            "before": inputs,
            "after": output,
        }
        try:
            with closing(self._table(cell.program)) as db, db:
                db.execute("INSERT INTO steps(observation) VALUES (?)", (json.dumps(row, separators=(",", ":")),))
        except (OSError, sqlite3.Error) as err:
            raise Unavailable("Could not retain the cell observation.", code="E_TRAJECTORY") from err

    def read(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        grant = read_json(self.root / "learner.json", {})
        program = ask.get("program")
        if (
            run.trial
            or grant.get("program") != run.program
            or grant.get("commit_sha") != run.commit_sha
            or not isinstance(grant.get("cells"), list)
            or program not in grant["cells"]
        ):
            raise Forbidden("Only the pinned learner may read this cell.", code="E_TRAJECTORY_DENIED")
        after, limit = ask.get("after", 0), ask.get("limit", 50)
        if (
            not isinstance(program, str)
            or not program.isidentifier()
            or type(after) is not int
            or not 0 <= after < 2**63
            or type(limit) is not int
            or not 1 <= limit <= 100
        ):
            raise BadRequest("Give a cell, nonnegative cursor and limit 1 to 100.", code="E_TRAJECTORY")
        with closing(self._table(program)) as db:
            rows = db.execute("SELECT id, observation FROM steps WHERE id > ? ORDER BY id LIMIT ?", (after, limit))
            return {"rows": [{"id": i, **json.loads(value)} for i, value in rows]}

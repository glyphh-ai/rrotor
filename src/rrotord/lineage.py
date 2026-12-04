"""What a piece of work's lineage keeps across its runs (docs/specs/chn-completion.md, 1), on /data so a restart
loses none of it:

- **Chains** (`/data/chains/<id>.json`): each chain's budget spent so far, its child runs and the inference tokens
  its runs spent, so a restart cannot reset a budget; dropped when the chain's first run ends.
- **Loops** (`/data/loops/<id>.json`): each declared loop (`recurs`, ctx.recur): its program and function, the
  iteration running, the tokens its iterations spent and whether it was cancelled.
- **Once** (`/data/once/<lineage>.json`): what each `ctx.once(key, ...)` answered, by its key, for the lineage it
  ran in (the loop, else the chain), so a retried, recovered or next run that reaches the same side effect gets the
  answer back instead of doing it again. Kept with its loop or chain; at most ONCE_KEYS keys a lineage."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rrotord.errors import BadRequest
from rrotord.runner.record import well_formed
from rrotord.store import read_json, write_json

ONCE_KEYS = 1000
KEY_MAX = 200


class Kept:
    """JSON files in one folder, one per id: a run's id, or a chain's or a loop's (a run's id too)."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def path(self, ident: str) -> Path | None:
        return self.folder / f"{ident}.json" if well_formed(ident) else None

    def get(self, ident: str) -> dict[str, Any]:
        path = self.path(ident)
        held = read_json(path) if path is not None else None
        return dict(held) if isinstance(held, dict) else {}

    def put(self, ident: str, value: dict[str, Any]) -> None:
        path = self.path(ident)
        if path is not None:
            write_json(path, value)

    def drop(self, ident: str) -> None:
        path = self.path(ident)
        if path is not None:
            path.unlink(missing_ok=True)


class Chains(Kept):
    def spent(self, ident: str) -> dict[str, int]:
        held = self.get(ident)
        return {"runs": int(held.get("runs") or 0), "tokens": int(held.get("tokens") or 0)}

    def add(self, ident: str, runs: int = 0, tokens: int = 0) -> dict[str, int]:
        held = self.spent(ident)
        held = {"runs": held["runs"] + runs, "tokens": held["tokens"] + tokens}
        self.put(ident, held)
        return held


class Loops(Kept):
    def add_tokens(self, ident: str, tokens: int) -> None:
        held = self.get(ident)
        if held:
            held["tokens"] = int(held.get("tokens") or 0) + tokens
            self.put(ident, held)


class Once(Kept):
    def answer(self, lineage: str, key: str) -> tuple[bool, Any]:
        """Whether `key` ran in `lineage`, and what it answered."""
        held = self.get(lineage)
        return (True, held[key]) if key in held else (False, None)

    def keep(self, lineage: str, key: str, value: Any) -> None:
        if not key or len(key) > KEY_MAX:
            raise BadRequest(f"A once key is 1 to {KEY_MAX} characters.", code="E_ONCE")
        held = self.get(lineage)
        if key not in held and len(held) >= ONCE_KEYS:
            raise BadRequest(f"A lineage keeps {ONCE_KEYS} once keys at most.", code="E_ONCE")
        held[key] = value
        self.put(lineage, held)

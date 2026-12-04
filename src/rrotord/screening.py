"""Every change a contributor proposes, screened before the admin reads it (docs/concepts/reviews.md, screening).

The screening is a program, review_guard (programs/review_guard), built in like glyphh_swarm: rrotord gathers the
version proposed (its manifest, what it widens, its files as text) and calls `review_guard.screen` as the rrotor
itself, in the sandbox, with nothing to reach. The proposal's text only ever reaches that program, which reads it
with patterns, never a model: words written to steer a reviewer are what it finds, not what it obeys.

What it answers is kept with the request (`screening`) for the admin to read, and its counts are facts the admin's
rules over proposals may bind (rules.PROPOSAL_FACTS: `screen_high`, `screened`). A rrotor without the program, or a
screening that failed, answers `screened: false` and its reason: the admin's rules may refuse that too."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from rrotord.audit import Who, acting
from rrotord.errors import RrotorError
from rrotord.programs import Version
from rrotord.runner.engine import Runner

log = logging.getLogger(__name__)

GUARD, FUNCTION = "review_guard", "screen"
FILE_MAX, TOTAL_MAX = 64 * 1024, 1024 * 1024  # what of a file, and of a version, is read: the rest is `truncated`
FINDINGS_KEPT = 200  # the findings a request keeps
SCREENING = Who({"type": "rrotor"}, None, "review")  # who a screening run is for, in the audit log
SKIPPED = frozenset({".git", "__pycache__", "node_modules"})


def gathered(version: Version, widened: dict[str, Any]) -> dict[str, Any]:
    """The inputs of a screening: the version's manifest, what it widens, and its files (text, each up to FILE_MAX,
    TOTAL_MAX in all; a file that is not UTF-8 is `binary`, read no further)."""
    files: list[dict[str, Any]] = []
    left = TOTAL_MAX
    src = version.src
    for path in sorted(src.rglob("*")) if src.is_dir() else []:
        rel = path.relative_to(src)
        if any(part in SKIPPED for part in rel.parts) or path.is_symlink() or not path.is_file():
            continue
        size, room = path.stat().st_size, min(FILE_MAX, left)
        files.append(read(path, rel.as_posix(), size, room))
        left -= min(size, room)
    return {
        "program": version.program,
        "version": version.version,
        "manifest": version.manifest.model_dump(mode="json", exclude_none=True),
        "dependencies": widened,
        "files": files,
    }


def read(path: Path, rel: str, size: int, room: int) -> dict[str, Any]:
    with path.open("rb") as f:
        raw = f.read(room)
    try:
        text: str | None = raw.decode("utf-8")
    except UnicodeDecodeError as err:
        if err.start < len(raw) - 3:  # not a character cut in two at the end: not text
            return {"path": rel, "text": None, "size": size, "binary": True, "truncated": False}
        text = raw[: err.start].decode("utf-8")
    return {"path": rel, "text": text, "size": size, "binary": False, "truncated": size > len(raw)}


async def screen(runner: Runner, version: Version, widened: dict[str, Any]) -> dict[str, Any]:
    """The screening of a proposed version: `{screened: true, counts, findings, over, run_id}`, or `{screened:
    false, reason}` when there is no guard here or it did not finish."""
    if runner.programs.active(GUARD) is None:
        return {"screened": False, "reason": "No review_guard program on this rrotor."}
    try:
        with acting(SCREENING):
            run = await runner.call(
                program=GUARD, function=FUNCTION, inputs=gathered(version, widened), caller="review"
            )
    except RrotorError as err:
        log.warning("a screening was refused", extra={"program": version.program, "reason": str(err)})
        return {"screened": False, "reason": str(err)}
    result = run.result or {}
    data = result.get("data") or {}
    if result.get("status") != "done" or not isinstance(data.get("counts"), dict):
        reason = data.get("reason") or f"The screening ended {result.get('status') or run.status}."
        return {"screened": False, "reason": str(reason), "run_id": run.id}
    counts = {k: int(data["counts"].get(k) or 0) for k in ("high", "medium", "low")}
    findings = list(data.get("findings") or [])[:FINDINGS_KEPT]
    return {"screened": True, "counts": counts, "findings": findings, "over": bool(data.get("over")), "run_id": run.id}

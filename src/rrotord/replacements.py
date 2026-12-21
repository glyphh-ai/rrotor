"""Local, opt-in delegation for source-only updates to a fixed group of cognitive cells."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rrotord.errors import Forbidden
from rrotord.store import read_json, write_json

if TYPE_CHECKING:
    from rrotord.programs import Programs, Version
    from rrotord.runner.record import Run


def policy(programs: Programs) -> dict[str, Any]:
    try:
        plan = read_json(programs.root.parent / "cognitive-replacements.json")
    except (OSError, ValueError):
        return {}
    return plan if isinstance(plan, dict) and isinstance(plan.get("cells"), dict) else {}


def eligible(plan: dict[str, Any], version: Version) -> bool:
    digest = plan.get("cells", {}).get(version.program)
    return bool(
        digest
        and version.builtin is None
        and version.manifest.kind == "program"
        and set(version.manifest.functions) == {"fire"}
        and {p.name for p in version.src.iterdir()} == {"program.py", "glyphh.json"}
        and hashlib.sha256((version.src / "glyphh.json").read_bytes()).hexdigest() == digest
    )


def allowed(programs: Programs, run: Run, name: str) -> Version | None:
    plan = policy(programs)
    if not run.trial and name in plan.get("cells", {}):
        writer = programs.active(run.program)
        target = programs.active(name)
        if (
            writer
            and writer.commit_sha == run.commit_sha
            and target
            and eligible(plan, target)
            and (eligible(plan, writer) or (run.program == "induction" and plan.get("controller") == run.commit_sha))
        ):
            return target
    return None


def authorized(programs: Programs, run: Run, name: str) -> Version:
    target = allowed(programs, run, name)
    if target:
        return target
    raise Forbidden("No active source replacement grant for this writer and cell.", code="E_REPLACE")


def history(version: Version) -> Path:
    return version.root.parent.parent / "replacements" / f"{version.commit_sha}.json"


def performance(version: Version) -> dict[str, Any]:
    data = read_json(history(version), {})
    return data if isinstance(data, dict) else {}


def activate(programs: Programs, writer: str, previous: Version, candidate: Version) -> None:
    write_json(
        history(candidate),
        {
            "previous": previous.version,
            "parent_sha": previous.commit_sha,
            "writer": writer,
            "calls": 0,
            "failures": 0,
            "seconds": 0.0,
            "rolled_back": False,
        },
    )
    programs.activate(candidate)


def record(programs: Programs, run: Run) -> dict[str, Any] | None:
    """Update metrics only for actual cell runs. A stale failure cannot change the active pointer."""
    if run.trial or run.function != "fire" or run.status not in {"done", "failed"}:
        return None
    version = programs.by_sha(run.program, run.commit_sha)
    if not version or not (stats := performance(version)):
        return None
    event = (run.result or {}).get("data")
    valid = isinstance(event, dict) and (
        (set(event) == {"answer"} and isinstance(event["answer"], str) and bool(event["answer"].strip()))
        or (
            set(event) == {"signal"}
            and isinstance(event["signal"], dict)
            and isinstance(event["signal"].get("text", ""), str)
        )
    )
    failed = run.status == "failed" or not valid
    stats["calls"] += 1
    stats["failures"] += int(failed)
    stats["seconds"] = round(stats["seconds"] + run.seconds, 6)
    parent = programs.by_sha(run.program, stats["parent_sha"]) if failed else None
    if parent and programs.active(run.program) == version and not stats["rolled_back"]:
        programs.activate(parent)
        stats.update(rolled_back=True, failed_run=run.id)
        write_json(history(version), stats)
        return {"program": run.program, "version": run.version, "restored": parent.version, "run_id": run.id}
    write_json(history(version), stats)
    return None

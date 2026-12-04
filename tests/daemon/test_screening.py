"""rrotord/screening.py: what of a proposed version review_guard reads, and what a screening answers when there is no
guard, the guard is refused, or its run does not finish."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from rrotord import screening
from rrotord.audit import current
from rrotord.errors import Forbidden
from rrotord.manifest import Manifest
from rrotord.programs import Version


def version(root: Path) -> Version:
    m = Manifest.model_validate({"name": "p", "functions": {"start": {}}})
    return Version("p", 1, "a" * 40, "2026-12-04T00:00:00+00:00", root, m)


class FakeRunner:
    def __init__(self, active: bool = True, answer: Any = None) -> None:
        self.programs = SimpleNamespace(active=lambda name: object() if active else None)
        self.answer = answer
        self.calls: list[dict[str, Any]] = []

    async def call(self, **kw: Any) -> Any:
        self.calls.append({**kw, "actor": current().actor})
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_what_of_a_version_is_read(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(screening, "FILE_MAX", 8)
    monkeypatch.setattr(screening, "TOTAL_MAX", 20)
    v = version(tmp_path)
    src = v.src
    (src / "node_modules").mkdir(parents=True)
    (src / "node_modules" / "x.js").write_text("skipped")
    (src / "a.bin").write_bytes(b"\xff\xfe\x00bin")  # not text: 14 of the whole left
    (src / "b.py").write_text("print(1)\n")  # 9 bytes: its first 8 read, 6 left
    (src / "c.txt").write_text("xééé")  # 7 bytes, 6 read: cut in a character, kept to the cut
    (src / "d.txt").write_text("late")  # nothing of the whole left
    (src / "link.py").symlink_to(src / "b.py")
    got = screening.gathered(v, {"hosts": ["x"]})
    assert (got["program"], got["version"], got["dependencies"]) == ("p", 1, {"hosts": ["x"]})
    assert got["manifest"]["name"] == "p"
    assert got["files"] == [
        {"path": "a.bin", "text": None, "size": 6, "binary": True, "truncated": False},
        {"path": "b.py", "text": "print(1)", "size": 9, "binary": False, "truncated": True},
        {"path": "c.txt", "text": "xéé", "size": 7, "binary": False, "truncated": True},
        {"path": "d.txt", "text": "", "size": 4, "binary": False, "truncated": True},
    ]
    assert screening.gathered(version(tmp_path / "none"), {})["files"] == []


async def test_no_guard_a_refused_guard_and_a_run_that_did_not_finish(tmp_path: Path):
    v = version(tmp_path)
    none = await screening.screen(FakeRunner(active=False), v, {})  # type: ignore[arg-type]
    assert none == {"screened": False, "reason": "No review_guard program on this rrotor."}
    refused = FakeRunner(answer=Forbidden("busy", code="E_BUSY"))
    assert await screening.screen(refused, v, {}) == {"screened": False, "reason": "busy"}  # type: ignore[arg-type]
    assert refused.calls[0]["actor"] == {"type": "rrotor"} and refused.calls[0]["caller"] == "review"
    failed = SimpleNamespace(id="r1", status="failed", result={"status": "failed", "data": {"reason": "timed out"}})
    answer = await screening.screen(FakeRunner(answer=failed), v, {})  # type: ignore[arg-type]
    assert answer == {"screened": False, "reason": "timed out", "run_id": "r1"}
    odd = SimpleNamespace(id="r2", status="done", result={"status": "done", "data": {"counts": "many"}})
    answer = await screening.screen(FakeRunner(answer=odd), v, {})  # type: ignore[arg-type]
    assert answer == {"screened": False, "reason": "The screening ended done.", "run_id": "r2"}
    waiting = SimpleNamespace(id="r3", status="needs_input", result=None)
    answer = await screening.screen(FakeRunner(answer=waiting), v, {})  # type: ignore[arg-type]
    assert answer == {"screened": False, "reason": "The screening ended needs_input.", "run_id": "r3"}
    data = {"counts": {"high": 1}, "findings": [{"check": "x"}] * 300, "over": True}
    done = SimpleNamespace(id="r4", status="done", result={"status": "done", "data": data})
    answer = await screening.screen(FakeRunner(answer=done), v, {})  # type: ignore[arg-type]
    assert (answer["counts"], len(answer["findings"]), answer["over"]) == (
        {"high": 1, "medium": 0, "low": 0},
        200,
        True,
    )

import json
from pathlib import Path

import pytest

from rrotor import Result
from rrotor.testing import Harness
from rrotord import state
from rrotord.errors import RrotorError
from rrotord.state import States


def test_a_published_state_is_kept_on_disk_and_read_back_after_a_restart(tmp_path: Path) -> None:
    states = States(tmp_path)
    made = states.put("board", "rows", {"rows": [1]}, 30)
    assert made.body == b'{"rows":[1]}' and made.etag.startswith('"') and made.seconds == 30
    assert states.get("board", "rows") == made
    again = States(tmp_path)  # a new daemon: read from disk, once
    assert again.get("board", "rows") == made
    (tmp_path / "state" / "board" / "rows.json").unlink()
    assert again.get("board", "rows") == made  # held in memory
    assert (
        again.get("board", "other") is None
        and again.get("Board!", "rows") is None
        and again.get("board", "../x") is None
    )
    states.forget("board")
    assert states.get("board", "rows") is None and not (tmp_path / "state" / "board").exists()


def test_what_cannot_be_published_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    states = States(tmp_path)
    for key in ("", "Rows", "a/b", 7, "x" * 65):
        with pytest.raises(RrotorError, match="key is 1 to 64"):
            states.put("board", key, {})
    for seconds in (-1, 86401, 1.5, True, "30"):
        with pytest.raises(RrotorError, match="seconds are a whole number"):
            states.put("board", "rows", {}, seconds)
    monkeypatch.setattr(state, "STATE_MAX", 10)
    with pytest.raises(RrotorError, match="at most"):
        states.put("board", "rows", {"text": "too long by far"})


def test_a_file_that_is_not_a_state_reads_as_nothing(tmp_path: Path) -> None:
    folder = tmp_path / "state" / "board"
    folder.mkdir(parents=True)
    (folder / "rows.json").write_text("not json")
    (folder / "old.json").write_text(json.dumps({"seconds": 3}))
    states = States(tmp_path)
    assert states.get("board", "rows") is None and states.get("board", "old") is None


def show(ctx, inputs):
    ctx.publish("rows", {"n": 1})
    ctx.publish("rows", {"n": 2}, seconds=10)
    return Result.done({})


def test_the_harness_keeps_what_a_program_published(tmp_path: Path) -> None:
    import sys
    import types

    program = types.ModuleType("shows")
    program.show = show  # type: ignore[attr-defined]
    sys.modules["shows"] = program
    h = Harness(program, tmp_path)
    assert h.call("show", {}).status == "done" and h.published == {"rows": {"n": 2}}

import datetime as dt
import sqlite3
from pathlib import Path

import pytest

from rrotor.ctx import Ctx, RunState, Secrets
from rrotor.errors import (
    DatabaseUndeclared,
    NotJson,
    PartMissing,
    ProgramError,
    SecretMissing,
    SecretUndeclared,
    StepUndeclared,
    Wait,
)
from rrotor.http import Http


def make(tmp_path: Path, state: RunState | None = None, sink=None, today=None, approvals=frozenset({"write"})) -> Ctx:
    return Ctx(
        inputs={"a": 1},
        approvals=approvals,
        state=state or RunState(),
        files=tmp_path,
        http=Http(frozenset(), None),
        sink=sink,
        today=today,
    )


def test_run_state_round_trips():
    state = RunState({"write": True}, {"k": 1}, {"c": [1]})
    assert RunState.from_json(state.to_json()) == state


def test_run_state_from_nothing_is_empty():
    assert RunState.from_json(None) == RunState()


def test_record_keeps_an_approval_only_when_approved_is_true():
    state = RunState()
    state.record({"kind": "approval", "key": "write"}, {"approved": True})
    state.record({"kind": "approval", "key": "send"}, {"approved": "yes"})
    state.record({"kind": "approval", "key": "drop"}, "approved")
    assert state.approvals == {"write": True, "send": False, "drop": False}


def test_record_keeps_an_input_by_its_key():
    state = RunState()
    state.record({"kind": "input", "key": "day"}, "2026-10-14")
    assert state.answers == {"day": "2026-10-14"}


def test_record_ignores_a_result_the_function_returned():
    state = RunState()
    state.record({"kind": "result", "key": ""}, "x")
    assert state == RunState()


def test_ask_approval_of_an_undeclared_step_raises(tmp_path):
    with pytest.raises(StepUndeclared):
        make(tmp_path).ask_approval("delete", "Delete?")


def test_ask_approval_waits_until_answered(tmp_path):
    with pytest.raises(Wait) as caught:
        make(tmp_path).ask_approval("write", "Write?")
    assert caught.value.pending == {"kind": "approval", "key": "write"}
    assert caught.value.result.status == "needs_approval"  # type: ignore[attr-defined]


def test_ask_approval_answers_the_decision(tmp_path):
    assert make(tmp_path, RunState(approvals={"write": False})).ask_approval("write", "Write?") is False


def test_needs_input_waits_by_its_key(tmp_path):
    with pytest.raises(Wait) as caught:
        make(tmp_path).needs_input("Which day?", key="day")
    assert caught.value.pending == {"kind": "input", "key": "day"}


def test_needs_input_tells_its_detail_beside_the_question(tmp_path):
    with pytest.raises(Wait) as caught:
        make(tmp_path).needs_input("Worth it?", options=["send"], key="leg-0", detail={"run_id": "r1"})
    assert caught.value.result.data == {"run_id": "r1", "schema": None, "options": ["send"]}  # type: ignore[attr-defined]
    with pytest.raises(NotJson):
        make(tmp_path).needs_input("Worth it?", detail={"when": dt.date(2026, 1, 1)})


def test_needs_input_answers_by_the_prompt_by_default(tmp_path):
    assert make(tmp_path, RunState(answers={"Which day?": "x"})).needs_input("Which day?") == "x"


def test_checkpoint_runs_once_and_tells_the_sink(tmp_path):
    seen = []
    ctx = make(tmp_path, sink=lambda op, data: seen.append((op, data)))
    assert ctx.checkpoint("k", lambda: 5) == 5
    assert ctx.checkpoint("k", lambda: 6) == 5
    assert seen == [("checkpoint", {"key": "k", "value": 5})]


def test_checkpoint_refuses_a_value_json_cannot_carry(tmp_path):
    with pytest.raises(NotJson):
        make(tmp_path).checkpoint("k", lambda: object())


def test_log_sends_message_and_detail(tmp_path):
    seen = []
    make(tmp_path, sink=lambda op, data: seen.append((op, data))).log("hi", n=1)
    assert seen == [("log", {"message": "hi", "detail": {"n": 1}})]


def test_log_without_a_sink_goes_nowhere(tmp_path):
    make(tmp_path).log("hi")


def test_emit_sends_a_topic_and_its_data(tmp_path):
    seen = []
    make(tmp_path, sink=lambda op, data: seen.append((op, data))).emit("mood", state="curious")
    assert seen == [("emit", {"topic": "mood", "data": {"state": "curious"}})]
    with pytest.raises(NotJson):
        make(tmp_path).emit("mood", state=object())


def test_today_and_yesterday_use_the_clock(tmp_path):
    ctx = make(tmp_path, today=lambda: dt.date(2026, 3, 1))
    assert (ctx.today(), ctx.yesterday()) == ("2026-03-01", "2026-02-28")


def test_today_defaults_to_utc(tmp_path):
    assert make(tmp_path).today() == dt.datetime.now(dt.UTC).date().isoformat()


def test_db_without_a_declared_database_is_refused(tmp_path):
    with pytest.raises(DatabaseUndeclared) as caught:
        _ = make(tmp_path).db
    assert caught.value.code == "E_DATABASE_UNDECLARED" and '"databases": ["sqlite"]' in caught.value.message
    make(tmp_path).close()  # nothing opened: nothing to close


def db_ctx(tmp_path: Path, readonly: bool = False) -> Ctx:
    return Ctx(
        inputs={},
        approvals=frozenset(),
        state=RunState(),
        files=tmp_path,
        http=Http(frozenset(), None),
        readonly=readonly,
        database=tmp_path / "db.sqlite3",
    )


def test_db_is_a_sqlite_file_opened_once_and_closed(tmp_path):
    ctx = db_ctx(tmp_path)
    assert ctx.db is ctx.db
    with ctx.db:
        ctx.db.execute("create table t (n integer)")
        ctx.db.execute("insert into t values (7)")
    ctx.db.execute("insert into t values (8)")  # never committed: rolled back when it closes
    ctx.close()
    assert ctx._db is None
    again = db_ctx(tmp_path)
    assert again.db.execute("select n from t").fetchall() == [(7,)]
    again.close()


def test_db_on_a_follower_is_read_only(tmp_path):
    writer = db_ctx(tmp_path)
    with writer.db:
        writer.db.execute("create table t (n integer)")
    writer.close()
    reader = db_ctx(tmp_path, readonly=True)
    assert reader.db.execute("select count(*) from t").fetchone() == (0,)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        reader.db.execute("insert into t values (1)")
    reader.close()


def test_part_missing_names_the_mod():
    assert PartMissing("Postgres", "rrotor").code == "E_PART_MISSING"


def test_a_ctx_without_secrets_refuses_every_name(tmp_path):
    with pytest.raises(SecretUndeclared) as caught:
        _ = make(tmp_path).secrets["API_KEY"]
    assert caught.value.code == "E_SECRET_UNDECLARED" and caught.value.name == "API_KEY"


def test_secrets_read_by_declared_name_only():
    found = Secrets(["API_KEY", "OTHER"], {"API_KEY": "s3cr3t-value"})
    assert found["API_KEY"] == "s3cr3t-value" and found.get("API_KEY") == "s3cr3t-value"
    assert found.get("OTHER") is None and found.get("OTHER", "fallback") == "fallback"
    assert "API_KEY" in found and "OTHER" not in found and "NOPE" not in found
    with pytest.raises(SecretMissing) as missing:
        _ = found["OTHER"]
    assert missing.value.code == "E_SECRET_MISSING" and missing.value.name == "OTHER"
    with pytest.raises(SecretUndeclared):
        found.get("NOPE")
    assert repr(found) == "Secrets(['API_KEY', 'OTHER'])" and "s3cr3t" not in repr(found)


def test_errors_are_program_errors():
    assert issubclass(SecretMissing, ProgramError) and issubclass(SecretUndeclared, ProgramError)

from rrotor.errors import DuckError, NotJson, PartMissing, ProgramError, StepUndeclared, Wait


def test_program_error_keeps_its_message_and_code():
    err = ProgramError("broke")
    assert (err.code, err.message, str(err)) == ("E_PROGRAM", "broke", "broke")


def test_part_missing_names_what_and_the_mod():
    err = PartMissing("The graph database", "Neo4j")
    assert (err.code, err.what, err.mod) == ("E_PART_MISSING", "The graph database", "Neo4j")
    assert "Neo4j mod's part" in err.message


def test_step_undeclared_names_the_step():
    err = StepUndeclared("write")
    assert (err.code, err.step) == ("E_STEP_UNDECLARED", "write")


def test_a_duck_error_carries_the_code_it_was_refused_with():
    assert (DuckError("took too long", "E_DUCK_TIMEOUT").code, DuckError("broke").code) == ("E_DUCK_TIMEOUT", "E_DUCK")
    undeclared, readonly = DuckError.undeclared(), DuckError.readonly()
    assert (undeclared.code, readonly.code) == ("E_DUCK_UNDECLARED", "E_DUCK_READONLY")
    assert '"duck": "read"' in undeclared.message and '"duck": "write"' in readonly.message
    assert isinstance(undeclared, ProgramError)


def test_not_json_has_its_code():
    assert NotJson("x").code == "E_NOT_JSON"


def test_wait_is_not_an_exception_a_program_catches():
    wait = Wait("result", {"kind": "input", "key": "k"})
    assert not isinstance(wait, Exception)
    assert (wait.result, wait.pending) == ("result", {"kind": "input", "key": "k"})

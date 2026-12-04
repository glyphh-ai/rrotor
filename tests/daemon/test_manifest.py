import json
from pathlib import Path
from typing import Any

import pytest

from rrotord import manifest as m
from rrotord.errors import BadRequest, DeployError


def src(tmp_path: Path, data: object, source: str = "def start(ctx, inputs):\n    pass\n") -> Path:
    (tmp_path / "glyphh.json").write_text(data if isinstance(data, str) else json.dumps(data))
    (tmp_path / "program.py").write_text(source)
    return tmp_path


def refusal(tmp_path: Path, data: object, source: str = "def start(ctx, inputs):\n    pass\n") -> str:
    with pytest.raises(DeployError) as caught:
        m.read(src(tmp_path, data, source))
    assert caught.value.code == "E_MANIFEST"
    return caught.value.message


def test_read_a_full_manifest(tmp_path):
    data = {
        "name": "daily_sales",
        "version": 2,
        "functions": {"start": {"inputs": {"type": "object"}, "approvals": ["write"]}},
        "hosts": ["api.example.com", "*.cdn.example.com"],
        "databases": ["postgres"],
        "limits": {"seconds": 60, "memory_mb": 256},
        "data": True,
    }
    found = m.read(src(tmp_path, data))
    assert found.name == "daily_sales" and found.limits.seconds == 60
    assert found.parts() == ["postgres"]


def test_a_minimal_manifest_needs_no_part(tmp_path):
    found = m.read(src(tmp_path, {"name": "p", "functions": {"start": {}}}))
    assert found.parts() == [] and found.limits.memory_mb == 512


def test_no_glyphh_json(tmp_path):
    with pytest.raises(DeployError, match=r"no glyphh\.json"):
        m.read(tmp_path)


def test_no_program_py(tmp_path):
    (tmp_path / "glyphh.json").write_text("{}")
    with pytest.raises(DeployError, match=r"no program\.py"):
        m.read(tmp_path)


def test_not_json(tmp_path):
    assert "glyphh.json is refused: Expecting value" in refusal(tmp_path, "nope")


def test_an_unknown_key(tmp_path):
    assert "extra: Extra inputs are not permitted" in refusal(
        tmp_path, {"name": "p", "functions": {"start": {}}, "extra": 1}
    )


def test_a_manifest_that_is_not_an_object(tmp_path):
    assert "glyphh.json:" in refusal(tmp_path, [1])


@pytest.mark.parametrize(
    ("data", "why"),
    [
        ({"name": "p", "functions": {}}, "at least one function"),
        ({"name": "p", "functions": {"load": {}}}, "load cannot be a function"),
        ({"name": "p", "functions": {"start": {}}, "hosts": ["nope"]}, "is not a host name"),
        ({"name": "p", "functions": {"start": {}}, "python": "3.12"}, "runs Python 3.13"),
        ({"name": "p", "functions": {"start": {"inputs": {"type": 5}}}}, "not a JSON Schema"),
    ],
)
def test_refused_manifests(tmp_path, data, why):
    assert why in refusal(tmp_path, data)


def test_a_function_missing_from_program_py(tmp_path):
    data = {"name": "p", "functions": {"start": {}, "other": {}}}
    assert refusal(tmp_path, data) == "program.py has no function other."


def test_program_py_that_does_not_parse(tmp_path):
    assert "does not parse: line 1" in refusal(tmp_path, {"name": "p", "functions": {"start": {}}}, "def (")


def test_check_inputs_passes_good_inputs():
    m.check_inputs(m.Function(inputs={"type": "object", "properties": {"a": {"type": "string"}}}), {"a": "x"})


def test_check_inputs_names_where_the_first_error_is():
    fn = m.Function(inputs={"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]})
    with pytest.raises(BadRequest) as caught:
        m.check_inputs(fn, {"a": 1})
    assert caught.value.code == "E_INPUTS" and caught.value.message.startswith("a: ")
    with pytest.raises(BadRequest, match=r"^inputs: "):
        m.check_inputs(fn, {})


def test_writes_defaults_to_the_programs_data_and_a_program_with_data_is_the_heads():
    kept = m.Manifest.model_validate(
        {"name": "m", "data": True, "functions": {"record": {}, "query": {"writes": False}}}
    )
    assert kept.functions["record"].writes is True and kept.functions["query"].writes is False
    assert (kept.writes("record"), kept.writes("query"), kept.writes("missing"), kept.head_only) == (
        True,
        True,  # marked a read, and still the head's: its data folder is there alone
        True,
        True,
    )
    plain = m.Manifest.model_validate({"name": "p", "functions": {"start": {}, "save": {"writes": True}}})
    assert (plain.writes("start"), plain.writes("save"), plain.head_only) == (False, True, False)


def test_a_sqlite_database_is_data_kept_on_the_head_and_needs_no_part():
    db = m.Manifest.model_validate(
        {"name": "d", "databases": ["sqlite", "postgres"], "functions": {"add": {}, "read": {"writes": False}}}
    )
    assert (db.keeps_data, db.head_only, db.functions["add"].writes, db.writes("read")) == (True, True, True, True)
    assert db.parts() == ["postgres"]
    assert m.Manifest.model_validate({"name": "p", "functions": {"start": {}}}).keeps_data is False


def test_a_program_that_reads_secrets_is_the_heads():
    """Secrets are node-local and the head keeps them: every call of a program that declares one runs there."""
    keyed = m.Manifest.model_validate({"name": "k", "secrets": ["API_KEY"], "functions": {"start": {"writes": False}}})
    assert (keyed.head_only, keyed.writes("start")) == (True, True)


def test_an_optional_secret_is_one_of_its_secrets():
    given = {"name": "k", "secrets": ["API_KEY"], "optional_secrets": ["API_KEY"], "functions": {"start": {}}}
    assert m.Manifest.model_validate(given).optional() == {"API_KEY"}
    with pytest.raises(ValueError, match="optional_secrets names OTHER, not in secrets"):
        m.Manifest.model_validate({**given, "optional_secrets": ["OTHER"]})


SCHEDULED = {"type": "object", "properties": {"day": {"type": "string"}}, "additionalProperties": False}


def test_schedules_are_read(tmp_path):
    data = {
        "name": "p",
        "functions": {"start": {"inputs": SCHEDULED}},
        "schedules": [
            {"function": "start", "cron": "15 6 * * *"},
            {
                "function": "start",
                "cron": "0 9 * * MON",
                "tz": "Europe/Amsterdam",
                "input": {"day": "x"},
                "name": "mon",
            },
        ],
    }
    found = m.read(src(tmp_path, data))
    daily, monday = found.schedules
    assert (daily.id, daily.tz, daily.input, monday.id) == ("start", "UTC", {}, "mon")
    import datetime as dt

    assert monday.next_after(dt.datetime(2026, 11, 1, tzinfo=dt.UTC)) == dt.datetime(2026, 11, 2, 8, tzinfo=dt.UTC)


@pytest.mark.parametrize(
    ("schedule", "why"),
    [
        ({"function": "start", "cron": "61 * * * *"}, "schedules.0.cron: Value error, '61' is not a minute (0-59)"),
        ({"function": "start", "cron": "daily"}, "five fields"),
        ({"function": "start", "cron": "* * * * *", "tz": "Mars/Base"}, "schedules.0.tz: Value error, 'Mars/Base'"),
        ({"function": "other", "cron": "* * * * *"}, "schedules.0: other is not one of its functions"),
        ({"function": "start", "cron": "* * * * *", "input": {"day": 5}}, "schedules.0.input does not fit start's"),
        ({"function": "start", "cron": "* * * * *", "every": 1}, "schedules.0.every: Extra inputs"),
        ({"cron": "* * * * *"}, "schedules.0.function: Field required"),
    ],
)
def test_refused_schedules(tmp_path, schedule, why):
    data = {"name": "p", "functions": {"start": {"inputs": SCHEDULED}}, "schedules": [schedule]}
    assert why in refusal(tmp_path, data)


def test_the_examples_manifest_is_read_with_its_schedule():
    found = m.read(Path(__file__).resolve().parents[2] / "examples" / "daily_sales")
    [daily] = found.schedules
    assert (found.name, daily.id, daily.function, daily.cron) == ("daily_sales", "each_morning", "start", "15 6 * * *")


def test_two_schedules_of_one_name_are_refused(tmp_path):
    two = [{"function": "start", "cron": "0 6 * * *"}, {"function": "start", "cron": "0 18 * * *"}]
    data = {"name": "p", "functions": {"start": {}}, "schedules": two}
    assert "schedules.1: two schedules are named start; give each its own name" in refusal(tmp_path, data)


def test_a_program_says_whether_its_calls_may_carry_folders():
    plain = {"name": "p", "functions": {"start": {}}}
    assert m.Manifest.model_validate(plain).folders is False
    assert m.Manifest.model_validate({**plain, "folders": True}).folders is True


CONTRACT = {
    "classifications": ["RESOLVE", "DECIDE", "RESOLVE"],
    "purpose": "Resolve source customer records to canonical identities",
    "consumes": ["duck:crm_ingest/customers", "graph:customer", "file:crm_ingest/files/a.csv", "ada:matches"],
    "produces": ["duck:customer_resolve/canonical_customers", "graph:customer", "sqlite:customer_resolve"],
    "side_effects": "internal",
    "idempotent": True,
}
RESOLVE = {
    "name": "customer_resolve",
    "functions": {"run": {"outputs": {"type": "object", "properties": {"merged": {"type": "integer"}}}}},
    "duck": "write",
    "graph": "write",
    "ada": "read",
    "databases": ["sqlite"],
    "contract": CONTRACT,
    "datasets": {
        "canonical_customers": {
            "key": ["customer_id"],
            "columns": {"customer_id": "varchar", "name": "varchar", "country": "varchar"},
            "checks": ["customer_id is not null"],
            "rules": "ruleset/customer_canonical",
            "freshness": "PT26H",
            "evolution": "additive",
        }
    },
}
RUN = "def run(ctx, inputs):\n    pass\n"


def test_a_contract_says_what_a_program_is_and_what_it_reads_and_makes(tmp_path):
    """docs/reference/manifest.md, contract: kept as said, each list once; datasets and outputs kept, not enforced."""
    found = m.read(src(tmp_path, RESOLVE, RUN))
    assert found.contract is not None and found.contract.classifications == ["RESOLVE", "DECIDE"]
    assert found.contract.consumes == CONTRACT["consumes"] and found.contract.side_effects == "internal"
    table = found.datasets["canonical_customers"]
    assert (table.key, table.freshness, table.evolution, table.rules) == (
        ["customer_id"],
        "PT26H",
        "additive",
        "ruleset/customer_canonical",
    )
    assert found.functions["run"].outputs == {"type": "object", "properties": {"merged": {"type": "integer"}}}
    bare = m.Manifest.model_validate({"name": "p", "functions": {"start": {}}, "contract": {}})
    assert bare.contract is not None and (bare.contract.side_effects, bare.contract.idempotent) == (None, None)
    assert m.dataset_kind("file:p/data/x.parquet") == ("file", "p") and m.dataset_kind("graph:deal") == ("graph", "")


def test_every_example_and_builtin_program_reads_unchanged():
    """Each reads as it did, with no datasets and no outputs; the built-ins alone say a contract (what they are)."""
    root = Path(__file__).resolve().parents[2]
    folders = sorted([*(root / "examples").iterdir(), *(root / "programs").iterdir()])
    found = [m.read(f) for f in folders if (f / "glyphh.json").is_file()]
    assert len(found) >= 7
    assert all((x.contract is not None) == (x.name in ("glyphh_swarm", "review_guard")) for x in found)
    assert all(not x.datasets for x in found)
    assert all(f.outputs is None for x in found for f in x.functions.values())


def _with(**changed: object) -> dict[str, object]:
    return {**RESOLVE, **changed}


def _contract(**changed: object) -> dict[str, object]:
    return _with(contract={**CONTRACT, **changed})


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (_contract(classifications=["SOURCE", "MAGIC"]), "contract.classifications.1"),
        (_contract(consumes=["duck:crm"]), "'duck:crm' is not a dataset's name"),
        (_contract(consumes=["file:p/files/../x"]), "is not a dataset's name"),
        (_contract(consumes=["s3:bucket/x"]), "is not a dataset's name"),
        (_contract(produces=["duck:crm_ingest/customers"]), "is crm_ingest's; a program makes its own stores alone"),
        (_contract(produces=["graph:program"]), "graph:program is rrotor's own type"),
        (_contract(side_effects="some"), "contract.side_effects"),
        (_contract(extra=1), "contract.extra"),
        (_with(duck="read"), 'datasets are its DuckDB tables: set "duck": "write"'),
        (
            _with(duck=None, datasets={}, contract={**CONTRACT, "produces": []}),
            'duck:crm_ingest/customers is reached through duck: set "duck"',
        ),
        (_with(duck=None, datasets={}), 'canonical_customers is reached through duck: set "duck": "write"'),
        (_with(graph="read"), 'graph:customer is reached through graph: set "graph": "write"'),
        (_with(graph=None), 'graph:customer is reached through graph: set "graph"'),
        (_with(ada=None), 'ada:matches is reached through ada: set "ada"'),
        (_with(databases=[]), 'sqlite:customer_resolve is reached through sqlite: add "sqlite" to databases'),
        (_contract(produces=["ada:matches"]), 'ada:matches is reached through ada: set "ada": "write"'),
        (
            _contract(produces=[], consumes=["sqlite:crm_ingest"]),
            "sqlite:crm_ingest is reached through sqlite: only its owner reads it",
        ),
        (
            _with(duck=None, datasets={}, contract={**CONTRACT, "produces": [], "consumes": ["file:x/files/a.csv"]}),
            'file:x/files/a.csv is reached through file: set "duck"',
        ),
        (_with(datasets={"t": {"key": ["id"], "columns": {}}}), "columns names at least one column"),
        (_with(datasets={"t": {"key": ["id"], "columns": {"name": "varchar"}}}), "key names id, not among"),
        (_with(datasets={"t": {"key": [], "columns": {"id": "int"}}}), "datasets.t.key"),
        (_with(datasets={"t": {"key": ["id"], "columns": {"id": "int"}, "freshness": "26h"}}), "ISO 8601 duration"),
        (_with(datasets={"t": {"key": ["id"], "columns": {"id": "int"}, "rules": "rules"}}), "datasets.t.rules"),
        (_with(datasets={"bad-name": {"key": ["id"], "columns": {"id": "int"}}}), "datasets.bad-name"),
        (_with(functions={"run": {"outputs": {"type": 5}}}), "outputs is not a JSON Schema"),
    ],
)
def test_refused_contracts_and_datasets(tmp_path, data, why):
    assert why in refusal(tmp_path, data, RUN)


def test_a_cli_has_no_contract_and_no_datasets():
    cli = {"name": "c", "kind": "cli", "cli": {"install": {"image": "git"}, "command": "git"}}
    extras: list[dict[str, object]] = [{"contract": {}}, {"datasets": {"t": {"key": ["id"], "columns": {"id": "int"}}}}]
    for extra in extras:
        with pytest.raises(ValueError, match="a cli runs its command, so it has no"):
            m.Manifest.model_validate({**cli, **extra})


KEY = {"secret": "K", "host": "api.vendor.com", "header": "x-api-key", "env": "VENDOR_KEY", "base_url": "VENDOR_URL"}


@pytest.mark.parametrize(
    ("cli", "secrets", "why"),
    [
        ({"keys": [KEY], "env": {"VENDOR_URL": "x"}}, ["K"], "VENDOR_URL: set by keys, so not in env as well"),
        ({"keys": [KEY, {**KEY, "env": "B", "base_url": "C"}]}, ["K"], "keys: one key for each host"),
        ({"keys": [{**KEY, "env": "HOME"}]}, ["K"], "HOME is set by rrotor"),
        ({"keys": [{**KEY, "host": "*.vendor.com"}]}, ["K"], "keys.0.host"),
        ({"keys": [KEY]}, [], "cli.keys take the secret K, not in secrets"),
    ],
)
def test_a_clis_keys_are_checked(cli, secrets, why):
    data = {"name": "c", "kind": "cli", "secrets": secrets}
    data["cli"] = {"install": {"image": "git"}, "command": "git"} | cli
    with pytest.raises(ValueError, match=why):
        m.Manifest.model_validate(data)


def test_a_clis_key_is_an_optional_secret_and_deny_is_kept():
    cli = {"install": {"image": "git"}, "command": "git", "keys": [KEY], "deny": ["--settings*"]}
    made = m.Manifest.model_validate({"name": "c", "kind": "cli", "secrets": ["K"], "cli": cli})
    assert made.cli is not None and made.cli.deny == ["--settings*"] and "K" in made.optional()


def test_a_functions_calls_triggers_and_retry_are_read_and_checked():
    """docs/reference/manifest.md: `calls`, `on` and `retry`; a program that calls runs on the head."""
    fn = {
        "calls": ["asker.start", "asker.start", "billing.check"],
        "on": [{"published": "duck:crm/customers"}, {"completed": "crm.start"}, {"graph": "deal"}, {"hook": True}],
        "retry": {"max": 3, "backoff": "PT1M"},
    }
    made = m.Manifest.model_validate({"name": "p", "functions": {"start": fn}})
    start = made.functions["start"]
    assert start.calls == ["asker.start", "billing.check"] and made.calling and made.head_only
    assert [(t.kind, t.subject) for t in start.on] == [
        ("published", "duck:crm/customers"),
        ("completed", "crm.start"),
        ("graph", "deal"),
        ("hook", ""),
    ]
    assert start.retry is not None and [start.retry.wait(n) for n in (1, 2, 3)] == [60.0, 120.0, 240.0]
    assert m.Retry(max=1).backoff == "PT30S" and m.seconds_of("P1DT1H30M0.5S") == 91800.5
    assert m.seconds_of("P1Y2M3W") == (365 + 60 + 21) * 86400
    with pytest.raises(ValueError, match="not an ISO 8601 duration"):
        m.seconds_of("1h")
    refused: list[tuple[dict[str, Any], str]] = [
        ({"calls": ["asker"]}, "String should match pattern"),
        ({"on": [{}]}, "an event is one of"),
        ({"on": [{"graph": "deal", "hook": True}]}, "an event is one of"),
        ({"on": [{"published": "s3:x"}]}, "s3"),
        ({"on": [{"hook": False}]}, "Input should be True"),
        ({"retry": {"max": 21}}, "less than or equal to 20"),
        ({"retry": {"max": 1, "backoff": "PT25H"}}, "a day at most"),
        ({"retry": {"max": 1, "backoff": "30s"}}, "a day at most"),
    ]
    for bad, why in refused:
        with pytest.raises(ValueError, match=why):
            m.Manifest.model_validate({"name": "p", "functions": {"start": bad}})


def test_ada_may_learn_from_approved_outcomes_alone():
    plain = m.Manifest.model_validate({"name": "p", "functions": {"start": {}}, "ada": "write"})
    assert (plain.ada_access, plain.ada_learn) == ("write", "any")
    approved = {"access": "write", "learn": "approved"}
    learns = m.Manifest.model_validate({"name": "p", "functions": {"start": {}}, "ada": approved})
    assert (learns.ada_access, learns.ada_learn, learns.head_only) == ("write", "approved", True)
    none = m.Manifest.model_validate({"name": "p", "functions": {"start": {}}})
    assert (none.ada_access, none.ada_learn) == (None, "any")
    with pytest.raises(ValueError, match='set access to "write"'):
        m.Manifest.model_validate(
            {"name": "p", "functions": {"start": {}}, "ada": {"access": "read", "learn": "approved"}}
        )

"""The rules every run is held to (rrotord/rules.py): a run's facts as rrotor observed them, the built-in default
until the owner writes one, a program's own rules added to it, and the verdict on a run's facts."""

from __future__ import annotations

from typing import Any

import pytest

from rrotord.graph import Graph
from rrotord.rules import BUILTIN, CONTRACT_FACTS, FACTS, Rules, observed


@pytest.fixture
def rules(tmp_path):
    graph = Graph(tmp_path)
    yield Rules(graph)
    graph.close()


def kept(store: Rules, name: str, **props: Any) -> None:
    store.graph.upsert(nodes=[{"type": "ruleset", "key": name, "props": props}])


def clean(**changed: Any) -> dict[str, Any]:
    log = [{"proxy": "allowed", "host": "api.x"}, {"event": "called"}, "odd"]
    asked = {"graph_reads": 3, "ada_reads": 2, "duck_reads": 4, "cli_calls": 1}
    return observed("done", 2.5, 60, ("read", "read", "write"), 1, asked, log) | changed


def test_a_runs_facts_are_what_rrotor_observed_of_it():
    assert clean() == {
        "status": "done",
        "seconds": 2.5,
        "limit_seconds": 60,
        "graph_access": "read",
        "graph_reads": 3,
        "graph_writes": 0,
        "ada_access": "read",
        "ada_reads": 2,
        "ada_writes": 0,
        "duck_access": "write",
        "duck_reads": 4,
        "duck_writes": 0,
        "publications": 0,
        "publications_refused": 0,
        "rows_quarantined": 0,
        "access_denied": 0,
        "agent_datasets": 0,
        "agent_classified": 0,
        "hosts_allowed": 1,
        "hosts_refused": 0,
        "clis_declared": 1,
        "cli_calls": 1,
        "connections_called": 0,
        "inference_tokens": 0,
    }
    assert observed("done", 1, 60, (None, None, None), 0, {"connections_called": 2}, [])["connections_called"] == 2
    assert observed("done", 1, 60, (None, None, None), 0, {"inference_tokens": 9}, [])["inference_tokens"] == 9
    refused = [{"proxy": "refused", "host": "evil.example"}] * 2
    other = observed("needs_input", 1, 60, (None, None), 0, {"ada_writes": 4}, refused)
    assert (other["status"], other["graph_access"], other["hosts_refused"]) == ("failed", "none", 2)
    assert (other["ada_access"], other["ada_reads"], other["ada_writes"]) == ("none", 0, 4)
    assert set(clean()) == set(FACTS)  # every fact is said
    assert set(FACTS) | set(CONTRACT_FACTS) == set(BUILTIN["vars"])  # and the default may bind each, a contract's too


def test_the_built_in_rules_are_the_default_and_a_clean_run_keeps_them(rules):
    assert rules.held("default") is None and rules.default() is BUILTIN
    assert rules.judge("sample", clean())["verdict"] == "consistent"


@pytest.mark.parametrize(
    ("changed", "rule", "facts"),
    [
        ({"seconds": 90.0}, 0, ["limit_seconds", "seconds"]),
        ({"graph_access": "none"}, 1, ["graph_access", "graph_reads"]),
        ({"graph_writes": 1}, 2, ["graph_access", "graph_writes"]),
        ({"ada_access": "none"}, 3, ["ada_access", "ada_reads"]),
        ({"ada_writes": 1}, 4, ["ada_access", "ada_writes"]),
        ({"duck_access": "none"}, 5, ["duck_access", "duck_reads"]),
        ({"duck_writes": 1, "duck_access": "read"}, 6, ["duck_access", "duck_writes"]),
        ({"access_denied": 1}, 7, ["access_denied"]),
        ({"hosts_refused": 2}, 8, ["hosts_refused"]),
        ({"clis_declared": 0}, 9, ["cli_calls", "clis_declared"]),
    ],
)
def test_each_built_in_rule_names_the_run_that_breaks_it(rules, changed, rule, facts):
    assert rules.judge("sample", clean(**changed)) == {
        "verdict": "contradiction",
        "rules": [BUILTIN["rules"][rule]],
        "facts": facts,
        "on_broken": "record",
    }


def test_the_owners_default_replaces_the_built_in_and_a_programs_own_rules_are_added_for_its_runs(rules):
    kept(rules, "default", vars={"seconds": "real"}, rules=["seconds <= 1"])
    assert rules.default() == {"vars": {"seconds": "real"}, "rules": ["seconds <= 1"]}
    slow = rules.judge("sample", clean())  # the facts the owner's rules name no variable for are left out
    assert slow == {"verdict": "contradiction", "rules": ["seconds <= 1"], "facts": ["seconds"], "on_broken": "record"}
    assert rules.judge("default", clean(seconds=0.5))["verdict"] == "consistent"  # the default is nobody's own
    kept(rules, "sample", vars={"graph_reads": "int", "careful": "bool"}, rules=["careful", "graph_reads <= 2"])
    assert rules.together("sample") == (
        {"seconds": "real", "graph_reads": "int", "careful": "bool"},
        ["seconds <= 1", "careful", "graph_reads <= 2"],
        "record",
    )
    assert rules.judge("sample", clean(seconds=0.5))["rules"] == ["graph_reads <= 2"]
    assert rules.judge("other", clean(seconds=0.5))["verdict"] == "consistent"


def test_a_ruleset_a_program_wrote_holds_no_run(rules):
    """A program keeps rulesets of its own for ctx.graph.reason (written with its source): one keyed like the
    default, or like a program, is none of the rules runs are held to."""
    planted = {"type": "ruleset", "key": "default", "props": {"vars": {}, "rules": [], "on_broken": "record"}}
    rules.graph.upsert(nodes=[planted], source="sly")
    rules.graph.upsert(nodes=[{**planted, "key": "sample", "props": {"rules": ["false"]}}], source="sly")
    assert rules.held("default") is None and rules.held("sample") is None
    assert rules.default() == BUILTIN and rules.judge("sample", clean())["verdict"] == "consistent"


def test_what_becomes_of_a_run_that_breaks_a_rule_is_the_rrotors_setting_unless_the_program_has_its_own(rules):
    assert rules.judge("sample", clean())["on_broken"] == "record"  # built in
    kept(rules, "default", **BUILTIN | {"on_broken": "fail"})
    kept(rules, "lenient", rules=[], on_broken="record")
    kept(rules, "silent", rules=[], on_broken="whatever")  # not a setting: the rrotor's stands
    said = {name: rules.judge(name, clean())["on_broken"] for name in ("sample", "lenient", "silent", "default")}
    assert said == {"sample": "fail", "lenient": "record", "silent": "fail", "default": "fail"}
    kept(rules, "default", vars={}, rules=[])  # the owner's default says none: recorded
    kept(rules, "strict", rules=[], on_broken="fail")
    assert (rules.judge("sample", {})["on_broken"], rules.judge("strict", {})["on_broken"]) == ("record", "fail")

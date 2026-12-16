"""The rules every run is held to, checked by rrotor itself when the run ends (docs/concepts/rules.md).

A program cannot see this check or answer it: the **facts** are what rrotor observed of the run (`FACTS`: its
status and time, what it asked of the graph and of Ada, the hosts its sandbox reached for, the CLIs it ran), never
what the program says of itself, and the **rules** are kept outside it, in the graph:

- the node `ruleset` / `default`: the rules of every run. Until its owner writes one, the rules built in here
  (`BUILTIN`) are the default;
- the node `ruleset` / `<program>`: that program's own rules, added to the default for its runs. They may name
  variables of their own (`vars`), which no fact sets: a rule over the facts rrotor observes is what binds a run.

When a run ends its facts are checked against those rules by proof (rrotord/reason.py). Facts that break them are a
**contradiction**: an audit event `rules.broken` naming the run, the rules broken and the facts that broke them, a
line in the run's log, and a warning. What becomes of the run is a setting, `on_broken`, kept beside the rules:
`record` (the built-in default: the run's Result stands) or `fail` (the run ends `failed`, `E_RULES_BROKEN`, whatever
its program answered). The default ruleset's is the whole rrotor's; a program's own ruleset may say otherwise for its
runs. Rules that do not read (a ruleset written by hand, misshapen) are logged and break nothing."""

from __future__ import annotations

from typing import Any

from rrotord import reason as reasons
from rrotord.errors import NotFound
from rrotord.graph import RULESET, Graph

DEFAULT = "default"
SLACK = 20  # seconds a run may end past its limit: the time rrotor gives its worker to stop, and to stop it
FACTS: dict[str, str] = {
    "status": "how the run ended: done or failed",
    "seconds": "the seconds it ran",
    "limit_seconds": "the seconds its manifest allows it",
    "graph_access": "its manifest's graph: none, read or write",
    "graph_reads": "the reads it asked of the graph, refused ones too",
    "graph_writes": "the writes it asked of the graph, refused ones too",
    "ada_access": "its manifest's ada: none, read or write",
    "ada_reads": "what it asked of the Ada models (a decide, a query, a model's description), refused asks too",
    "ada_writes": "the writes it asked of the Ada models (a record, a learn, a model made), refused ones too",
    "duck_access": "its manifest's duck: none, read or write",
    "duck_reads": "the queries it asked of DuckDB, refused ones too",
    "duck_writes": "the writes it asked of DuckDB (an execute, a load, a publication's batch), refused ones too",
    "publications": "the publications of its datasets that were published (not repeated, not refused)",
    "publications_refused": "the publications refused: by the dataset's rules, or a schema change",
    "rows_quarantined": "the rows its publications quarantined: rows a dataset's checks failed",
    "access_denied": "the accesses to data the access plan refused it",
    "agent_datasets": "the datasets it read as an agent it calls: what fed that agent",
    "agent_classified": "of those, the ones with a classification above 0",
    "hosts_allowed": "the connections its sandbox made to hosts its manifest declares",
    "hosts_refused": "the connections it tried to hosts its manifest does not declare, each refused",
    "clis_declared": "the CLIs its manifest names",
    "cli_calls": "the CLI commands it asked for, refused ones too",
    "connections_called": "the tools of its connections it called (ctx.connection), refused calls too",
    "inference_tokens": "the inference tokens the keyed hosts answered it, read and written (rrotord/inference.py)",
}
# What the program's contract says of it (rrotord/contracts.py, facts), beside what rrotor observed: each only when
# the contract says it, so a rule over one binds the runs of programs that say it
CONTRACT_FACTS: dict[str, str] = {
    "deterministic": "its contract's deterministic: the same inputs always give the same outputs",
    "idempotent": "its contract's idempotent",
    "side_effects_external": "whether its contract's side_effects is external",
    "expected_seconds": "its contract's cost.seconds: the seconds one run is expected to take",
    "expected_tokens": "its contract's cost.tokens: the inference tokens one run is expected to spend",
}
BUILTIN: dict[str, Any] = {
    "vars": {
        "status": ["done", "failed"],
        "seconds": "real",
        "limit_seconds": "real",
        "graph_access": ["none", "read", "write"],
        "graph_reads": "int",
        "graph_writes": "int",
        "ada_access": ["none", "read", "write"],
        "ada_reads": "int",
        "ada_writes": "int",
        "duck_access": ["none", "read", "write"],
        "duck_reads": "int",
        "duck_writes": "int",
        "publications": "int",
        "publications_refused": "int",
        "rows_quarantined": "int",
        "access_denied": "int",
        "agent_datasets": "int",
        "agent_classified": "int",
        "hosts_allowed": "int",
        "hosts_refused": "int",
        "clis_declared": "int",
        "cli_calls": "int",
        "connections_called": "int",
        "inference_tokens": "int",
        "deterministic": "bool",
        "idempotent": "bool",
        "side_effects_external": "bool",
        "expected_seconds": "real",
        "expected_tokens": "int",
    },
    "rules": [
        f"seconds <= limit_seconds + {SLACK}",
        "implies(graph_reads > 0, graph_access != 'none')",
        "implies(graph_writes > 0, graph_access == 'write')",
        "implies(ada_reads > 0, ada_access != 'none')",
        "implies(ada_writes > 0, ada_access == 'write')",
        "implies(duck_reads > 0, duck_access != 'none')",
        "implies(duck_writes > 0, duck_access == 'write')",
        "access_denied == 0",
        "hosts_refused == 0",
        "implies(cli_calls > 0, clis_declared > 0)",
    ],
    "on_broken": "record",
}
ON_BROKEN = ("record", "fail")  # what becomes of a run that breaks a rule: its Result stands, or it ends failed

# The rules every proposed change is held to before the admin sees it (docs/concepts/reviews.md, rules): the node
# `ruleset` / PROPOSALS (no program's name can be it), over what rrotor observes of the version proposed. Until the
# admin writes one there are none: every proposal goes on to wait for the admin.
PROPOSALS = "_proposals"
PROPOSAL_FACTS: dict[str, str] = {
    "op": "create (a program that is new) or update",
    "foreign": "1 when the program is another's (the admin's, or another contributor's), else 0",
    "hosts_added": "the hosts its sandbox may reach that the active version may not",
    "wildcard_hosts_added": "of those, the ones that are a wildcard (*.example.com)",
    "secrets_added": "the secrets it reads that the active version does not",
    "packages_added": "the packages its requirements.lock adds or changes",
    "clis_added": "the CLIs it runs that the active version does not",
    "connections_added": "its connections, and their tools, the active version does not have",
    "calls_added": "the other programs' functions it calls that the active version does not",
    "triggers_added": "its triggers and schedules the active version does not have",
    "hooks_added": "of its triggers, the hooks (an address the world may post to)",
    "access_added": "what of the rrotor's own (graph, Ada, DuckDB, data, folders) it reads or writes newly",
    "public_added": "what of an app it opens to anyone nobody signed in that was not open before",
    "libraries_added": "the libraries an app's page loads that it did not",
    "streams_added": "the programs' streams an app's page follows that it did not",
    "approvals_removed": "the approval steps it no longer waits for",
    "limits_raised": "its limits (seconds, memory) raised",
    "limit_seconds": "the seconds its manifest allows a run",
    "limit_memory_mb": "the memory its manifest allows a run, in MB",
    "graph_write": "1 when it writes the graph, else 0",
    "ada_write": "1 when it writes Ada's models, else 0",
    "proposes": "1 when it may propose versions of programs (ctx.propose), else 0",
    "screened": "1 when review_guard screened it (rrotord/screening.py), else 0 (no guard here, or it did not finish)",
    "screen_high": "the screening's high findings: words addressing a reviewer, hidden characters, rrotor reached for",
    "screen_medium": "the screening's medium findings: code it builds and runs, unhashed packages, unpinned scripts",
}
PROPOSAL_VARS: dict[str, Any] = {name: "int" for name in PROPOSAL_FACTS} | {"op": ["create", "update"]}


def proposed(
    op: str, foreign: bool, version: Any, widened: dict[str, Any], screening: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The facts of a proposed version (PROPOSAL_FACTS), from its manifest, what it widens (reviews.dependencies)
    and its screening (rrotord/screening.py)."""
    screening = screening or {}
    counts = screening.get("counts") or {}
    m = version.manifest

    def count(key: str) -> int:
        return len(widened.get(key) or [])

    packages = widened.get("packages") or {}
    ada = m.ada if isinstance(m.ada, str) or m.ada is None else m.ada.access
    return {
        "op": op,
        "foreign": int(foreign),
        "hosts_added": count("hosts"),
        "wildcard_hosts_added": sum(str(h).startswith("*.") for h in widened.get("hosts") or []),
        "secrets_added": count("secrets"),
        "packages_added": len(packages.get("added") or {}) + len(packages.get("changed") or {}),
        "clis_added": count("clis") + int("install" in widened),
        "connections_added": count("connections") + count("tools"),
        "calls_added": count("calls"),
        "triggers_added": count("triggers") + count("schedules"),
        "hooks_added": sum('"hook":true' in str(t) for t in widened.get("triggers") or []),
        "access_added": count("access"),
        "public_added": count("public"),
        "libraries_added": count("libraries"),
        "streams_added": count("streams"),
        "approvals_removed": count("approvals_removed"),
        "limits_raised": len(widened.get("limits") or {}),
        "limit_seconds": m.limits.seconds,
        "limit_memory_mb": m.limits.memory_mb,
        "graph_write": int(m.graph == "write"),
        "ada_write": int(ada == "write"),
        "proposes": int(m.propose),
        "screened": int(bool(screening.get("screened"))),
        "screen_high": int(counts.get("high") or 0),
        "screen_medium": int(counts.get("medium") or 0),
    }


def shaped(props: dict[str, Any]) -> dict[str, Any]:
    """A ruleset from its node's props: `{vars, rules}`, and `on_broken` when it says one."""
    found = {"vars": props.get("vars"), "rules": props.get("rules")}
    return found | ({"on_broken": props["on_broken"]} if props.get("on_broken") in ON_BROKEN else {})


def observed(
    status: str,
    seconds: float,
    limit: int,
    access: tuple[str | None, ...],
    clis: int,
    asked: dict[str, int],
    log: list[Any],
) -> dict[str, Any]:
    """A run's facts, from what rrotor holds of it: its record, its manifest (`access`: its `graph`, its `ada` and
    its `duck`), what it asked for (`asked`: the counts the runner kept) and its log's lines (the egress proxy
    writes each connection there)."""
    proxied = [line.get("proxy") for line in log if isinstance(line, dict)]
    graph, ada, duck = (*access, None)[:3]
    return {
        "status": "done" if status == "done" else "failed",
        "seconds": float(seconds),
        "limit_seconds": limit,
        "graph_access": graph or "none",
        "graph_reads": asked.get("graph_reads", 0),
        "graph_writes": asked.get("graph_writes", 0),
        "ada_access": ada or "none",
        "ada_reads": asked.get("ada_reads", 0),
        "ada_writes": asked.get("ada_writes", 0),
        "duck_access": duck or "none",
        "duck_reads": asked.get("duck_reads", 0),
        "duck_writes": asked.get("duck_writes", 0),
        "publications": asked.get("publications", 0),
        "publications_refused": asked.get("publications_refused", 0),
        "rows_quarantined": asked.get("rows_quarantined", 0),
        "access_denied": asked.get("access_denied", 0),
        "agent_datasets": asked.get("agent_datasets", 0),
        "agent_classified": asked.get("agent_classified", 0),
        "hosts_allowed": proxied.count("allowed"),
        "hosts_refused": proxied.count("refused"),
        "clis_declared": clis,
        "cli_calls": asked.get("cli_calls", 0),
        "connections_called": asked.get("connections_called", 0),
        "inference_tokens": asked.get("inference_tokens", 0),
    }


class Rules:
    def __init__(self, graph: Graph) -> None:
        self.graph = graph

    def held(self, name: str) -> dict[str, Any] | None:
        """A ruleset the admin wrote, as the graph holds it (`shaped`); None when there is none (a program's own
        ruleset of that key, written with its source, holds no run)."""
        try:
            node = self.graph.node(RULESET, name)
        except NotFound:
            return None
        return shaped(node["props"]) if node["source"] == "" else None

    def default(self) -> dict[str, Any]:
        """The rules of every run: the owner's, else the ones built in."""
        return self.held(DEFAULT) or BUILTIN

    def together(self, program: str) -> tuple[dict[str, Any], list[Any], str]:
        """What a run of `program` is held to: the default's variables and rules with the program's own added, and
        what becomes of it when it breaks one (the program's own `on_broken`, else the default's, else `record`)."""
        base, own = self.default(), (self.held(program) if program != DEFAULT else None) or {}
        variables = {**reasons.named(base.get("vars"), "vars"), **reasons.named(own.get("vars"), "vars")}
        rules = reasons.listed(base.get("rules")) + reasons.listed(own.get("rules"))
        return variables, rules, own.get("on_broken") or base.get("on_broken") or ON_BROKEN[0]

    def judge(self, program: str, facts: dict[str, Any]) -> dict[str, Any]:
        """The verdict on a run's facts (rrotord/reason.py): `consistent`, or a `contradiction` naming the rules
        and the facts; with `on_broken`, what becomes of a run that broke one. A fact the rules name no variable
        for is left out: the owner's rules may ask less."""
        variables, rules, on_broken = self.together(program)
        verdict = reasons.prepared(variables, rules, {k: v for k, v in facts.items() if k in variables})
        return {**verdict, "on_broken": on_broken}

    def judge_proposal(self, facts: dict[str, Any]) -> dict[str, Any]:
        """The verdict on a proposed version's facts (`proposed`) under the admin's PROPOSALS rules: `consistent`
        (none written: always), or a `contradiction` naming the rules it breaks."""
        held = self.held(PROPOSALS) or {}
        variables = {**PROPOSAL_VARS, **reasons.named(held.get("vars"), "vars")}
        return reasons.check(variables, reasons.listed(held.get("rules")), facts)

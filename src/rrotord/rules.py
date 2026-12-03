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
    }


class Rules:
    def __init__(self, graph: Graph) -> None:
        self.graph = graph

    def held(self, name: str) -> dict[str, Any] | None:
        """A ruleset as the graph holds it (`shaped`); None when there is no such node."""
        try:
            return shaped(self.graph.node(RULESET, name)["props"])
        except NotFound:
            return None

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
        verdict = reasons.check(variables, rules, {k: v for k, v in facts.items() if k in variables})
        return {**verdict, "on_broken": on_broken}

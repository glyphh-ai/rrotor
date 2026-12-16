"""The runtime's own MCP server, `POST /mcp` (Streamable HTTP, stateless, one JSON-RPC message per POST): Claude adds
the runtime as a connector with a runtime key and talks to it directly. MCP 2026-07-28 (`server/discover`, each
request's _meta naming the version) and the earlier initialize revisions are both served. The tools are the API's
operations (ops.py), so REST and MCP do the same thing. Its resources are its panels (panel.py): the secrets form,
an MCP App `secrets_form` names, where a person types a secret's value so that it never passes through the chat; and
the programs' own pages, the applets (rrotord/applets.py), each listed after rrotor's tools as a tool of its own."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from rrotord import VERSION, applets
from rrotord import manifest as manifests
from rrotord.api import ops, panel
from rrotord.api import visibility as visible
from rrotord.api.gate import viewer_roles
from rrotord.audit import current
from rrotord.errors import BadRequest, RrotorError

if TYPE_CHECKING:
    from rrotord.api.routes import Services

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
VERSION_META = "io.modelcontextprotocol/protocolVersion"
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
INSTRUCTIONS = (
    "This person's Glyphh runtime (rrotor): their programs, deployed by commit and run here. programs_list shows them; "
    "program_call runs a function and answers its Result (done, needs_input, needs_approval or failed, with data); "
    "program_continue answers a run waiting for input; run_status and run_log read a run; approvals lists the steps "
    "waiting for the person; program_deploy deploys a commit of a program's GitHub repo and program_remove removes "
    "a program (a CLI or an app too) with its files, data and secrets; audit_query reads the audit "
    "log; cluster_status shows the runtime's cluster; secrets_form shows the person a form to set a "
    "program's secrets themselves (call it whenever a program needs a secret set, and never ask for a secret's value "
    "in the chat); secrets_list, secret_set and secret_delete keep them (values are never shown back); "
    "schedules_list, schedule_pause and schedule_resume show and "
    "pause the schedules this runtime fires itself. clis_list shows the command-line tools installed here, and "
    "cli_run runs one command of one in the sandbox (args checked against its allow patterns; one that needs approval "
    "answers needs_approval, then program_continue runs it once the person approves). The vendors' agent CLIs (claude, "
    "codex, gemini, cursor, grok, copilot) and glyphh come built in; cli_login signs one in from the person's phone: "
    "it answers needs_input with an address (and a device code) to open, and program_continue brings back the code "
    "the page shows. A program runs a CLI it names in its clis with ctx.cli. app_publish puts what Claude made (a "
    "Claude Code artifact, .html or .md; or a React page, a Markdown document, a diagram, a PDF or an image) on this "
    "runtime as an app for the org's people, reviewed in Glyphh's catalogue before it is served at /apps/<name>/; "
    "apps_list shows the apps here, each one's type and its review state. The graph is this runtime's semantic "
    "layer, one knowledge graph of the org's data: nodes (a type and a key, with a title, props and text) and edges "
    'between them. A pipeline is a program on a schedule whose glyphh.json says "graph": "write": it reads a '
    "source with its secrets and writes nodes and edges with ctx.graph. graph_schema shows what the graph holds (read "
    "it before writing a pipeline or an app); graph_search finds nodes by their words and answers the passages to "
    "answer from; graph_node, graph_nodes and graph_neighbours read it; graph_upsert and graph_delete write it "
    'directly. An app whose functions read it says "graph": "read" and uses ctx.graph. reason_check checks a claim '
    "against rules and facts by proof (a solver, no model): keep a program's rules as a ruleset node (graph_upsert, "
    "type ruleset, props {vars, rules}) and ask whether what is true now still follows. The runtime itself holds "
    "every run to rules, outside the program: when a run ends, what the runtime observed of it is checked against "
    "the default ruleset and the program's own, and a run that breaks one is recorded (rules.broken). rules_show "
    "reads the rules, the facts a rule may bind and the runs that broke them; rules_set writes the default's or a "
    "program's; rules_remove removes one. Ada models run here too: a model decides from precedents (cases recorded "
    "with their outcomes, in the shape its spec gives them), with no LLM. ada_models lists them (with model, one "
    "whole, with its spec); ada_model_create makes one from a spec; ada_record records cases with their outcomes; "
    "ada_decide answers a case with the outcome, its probabilities, whether to ask a person and the precedents it "
    "stands on, and ada_query reads without deciding (the vote, the probabilities, the fact trees); ada_grade gives "
    "a recorded case its outcome and ada_forget forgets one; ada_learn has a model learn from its graded "
    "precedents; ada_spec and ada_settings change it, each change a version, which ada_versions lists and makes "
    "active again; ada_backtest scores candidates on held-out precedents before a change; ada_job reads or stops "
    "the job a learn, a backtest or a re-encode is; ada_beam chains models; ada_model_delete deletes one. A program "
    'decides with ctx.ada when its glyphh.json says "ada": "read", and records too with "ada": "write". This '
    "runtime's owner may have changes to its programs wait for its admin: a deploy, a publish or a removal is then "
    "answered state pending with its review request, and nothing changes until the admin decides. reviews shows "
    "what waits here, what this runtime reviews and whether you are its admin; the admin decides with "
    "program_approve and program_reject, takes a program out of use with program_revoke (program_restore brings it "
    "back) and pulls what a program wrote with program_purge; program_data counts what a program keeps here, "
    "removed or not. Every write to the graph is kept by the program that made it, so a program's data can be "
    "pulled when it is revoked or removed (purge). A program's page can be shown here in the conversation, as an "
    'applet: a function whose glyphh.json entry names a page ("ui": "panel.html") is listed as its own tool, '
    "<program>__<function>, and an app's page as <app>__open; calling one runs it and shows its page. In such a "
    "page, window.rrotor.call(function, inputs) runs the program's functions and window.rrotor.result is the "
    "Result the page is shown for. A program reaches outside tools through connections rrotor brokers "
    '(glyphh.json\'s connections, ctx.connection): {"mcp": "https://...", "tools": [...]} is the org\'s own MCP '
    "server (its credential the secret CONNECTION_<NAME>, set with secrets_form), free; "
    '{"app": "<app>", "tools": [...]} is Glyphh-managed and needs a licence (license_show). connections_list shows '
    "them, and connection_test asks a server which tools it offers."
)
ADA_READS = ("query", "probabilities", "facts")  # what ada_query reads
JOB_WAIT = 20.0  # seconds a tool that starts one of Ada's jobs waits for it to end before answering it as it stands
# MCP 2026-07-28: these results carry ttlMs and cacheScope (a client's SDK refuses a resources/read without them);
# never reused, since what they hold changes.
CACHEABLE = frozenset({"tools/list", "resources/list", "resources/templates/list", "resources/read"})
NO_CACHE: dict[str, Any] = {"ttlMs": 0, "cacheScope": "private"}
CAPABILITIES: dict[str, Any] = {"tools": {}, "resources": {}}


class RpcError(Exception):
    def __init__(self, code: int, message: str, status: int = 200) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[[Services, dict[str, Any]], Awaitable[dict[str, Any]]]
    read_only: bool = False
    panel: str | None = None  # the MCP App its answer is shown in (api/panel.py)


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or [], "additionalProperties": False}


async def programs_list(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.programs_list(s, args)


async def program_call(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.call(s, args)


async def program_test(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.program_test(s, ops.text_of(args, "program"), args)


async def program_continue(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.resume(s, ops.run_id_of(args), args.get("answer"))


async def program_cancel(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.cancel(s, ops.run_id_of(args))


async def run_status(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.run_status(s, ops.run_id_of(args))


async def loop_status(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return ops.loop_status(s, ops.text_of(args, "loop"))


async def loop_cancel(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.loop_cancel(s, ops.text_of(args, "loop"))


async def run_log(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.run_log(s, ops.run_id_of(args))


async def logs_tail(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return ops.logs_tail(s, args)


async def run_grade(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.run_grade(s, ops.run_id_of(args), args)


async def contract_check(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return ops.contract_check(s, args)


async def network_test(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.network_test(s, args)


async def backups_list(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.backups_list(s)


async def backup_now(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.backup_now(s)


async def backup_restore(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.backup_restore(s, args)


async def system_export(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return (await ops.system_export(s, args))[1]


async def system_import(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    path = Path(ops.text_of(args, "path")).resolve()
    if not path.is_relative_to(ops.exports(s).resolve()) or not path.is_file():
        raise BadRequest("Send {path}: a bundle under this rrotor's exports.", code="E_BUNDLE")
    return await ops.system_import(s, path)


async def approvals(s: Services, _: dict[str, Any]) -> dict[str, Any]:
    return {"approvals": await ops.approvals(s)}


async def program_deploy(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.deploy(s, args)


async def program_remove(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.program_remove(s, ops.text_of(args, "name"), args.get("version"), bool(args.get("purge")))


async def reviews(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.reviews_list(s, args.get("state"))


async def program_approve(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.review_decide(s, args.get("request"), True, args.get("note"), bool(args.get("purge")))


async def program_reject(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.review_decide(s, args.get("request"), False, args.get("note"), block=args.get("block") is True)


async def contributor_block(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    blocked = args.get("blocked") is not False
    return await ops.contributor_block(s, args.get("contributor"), blocked, args.get("note"))


async def program_revoke(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.program_revoke(s, ops.text_of(args, "program"), bool(args.get("purge")), args.get("note"))


async def program_restore(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.program_restore(s, ops.text_of(args, "program"), args.get("version"))


async def program_data(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.program_data(s, args.get("program"))


async def program_purge(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.program_purge(s, args.get("program"))


async def audit_query(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    from rrotord.api.routes import audited

    return await audited(s, args)


async def cluster_status(s: Services, _: dict[str, Any]) -> dict[str, Any]:
    from rrotord.api.routes import clustered

    return clustered(s)


async def secrets_list(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.secrets_list(s, ops.text_of(args, "program"))


async def secret_set(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.secret_set(s, ops.text_of(args, "program"), ops.text_of(args, "name"), args.get("value"))


async def secret_delete(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.secret_delete(s, ops.text_of(args, "program"), ops.text_of(args, "name"))


async def secrets_form(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.secrets_form(s, ops.text_of(args, "program"))


async def rules_show(s: Services, _: dict[str, Any]) -> dict[str, Any]:
    return await ops.rules_show(s)


async def rules_set(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.rules_set(s, str(args.get("name") or "default"), args)


async def rules_remove(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.rules_remove(s, ops.text_of(args, "name"))


def graph_tool(op: str) -> Callable[[Services, dict[str, Any]], Awaitable[dict[str, Any]]]:
    async def handler(s: Services, args: dict[str, Any]) -> dict[str, Any]:
        return await ops.graph(s, op, args)

    return handler


def ada_tool(op: str) -> Callable[[Services, dict[str, Any]], Awaitable[dict[str, Any]]]:
    async def handler(s: Services, args: dict[str, Any]) -> dict[str, Any]:
        return await ops.ada(s, op, args)

    return handler


async def ada_models(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.ada(s, "model" if args.get("model") else "models", args)


async def ada_learn(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    """learn (or, with `calibrate`, the temperature alone) as the job it is, waited for a while."""
    kind = "calibrate" if args.get("calibrate") else "learn"
    return await ops.ada_job(s, kind, args.get("model"), wait=JOB_WAIT)


async def ada_backtest(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    asked = {k: v for k, v in args.items() if k != "model"}
    return await ops.ada_job(s, "backtest", args.get("model"), asked, wait=JOB_WAIT)


async def ada_job(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.ada(s, "cancel" if args.get("cancel") else "job", args)


async def ada_settings(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.ada(s, "settings" if args.get("changes") is None else "configure", args)


async def ada_query(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    what = args.get("what") or ADA_READS[0]
    if what not in ADA_READS:
        raise RpcError(INVALID_PARAMS, f"what is one of {', '.join(ADA_READS)}.")
    return await ops.ada(s, what, {k: v for k, v in args.items() if k != "what"})


async def ada_versions(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    if args.get("activate") is None:
        return await ops.ada(s, "history", args)
    return await ops.ada(s, "activate", {"model": args.get("model"), "version": args["activate"]})


async def clis_list(s: Services, _: dict[str, Any]) -> dict[str, Any]:
    return await ops.clis_list(s)


async def cli_run(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.cli_run(s, args)


async def cli_login(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.cli_login(s, {"cli": ops.text_of(args, "cli")})


async def agent_start(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.cli_agent(s, {**args, "cli": ops.text_of(args, "cli")})


async def agent_prompt(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.resume(s, ops.run_id_of(args), ops.text_of(args, "prompt"))


async def agent_stop(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.resume(s, ops.run_id_of(args), {"end": True})


async def apps_list(s: Services, _: dict[str, Any]) -> dict[str, Any]:
    return await ops.apps_list(s)


async def app_publish(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.app_publish(s, args)


async def app_default(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.app_default(s, args)


async def visibility_tool(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await visible.visibility(s, args)


async def schedules_list(s: Services, _: dict[str, Any]) -> dict[str, Any]:
    return await ops.schedules(s)


async def schedule_pause(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.schedule_pause(s, ops.text_of(args, "program"), ops.text_of(args, "name"), True)


async def schedule_resume(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.schedule_pause(s, ops.text_of(args, "program"), ops.text_of(args, "name"), False)


NODE_REF = _obj({"type": {"type": "string"}, "key": {"type": "string"}}, ["type", "key"])
NODE = {
    "type": "object",
    "properties": {
        "type": {"type": "string"},
        "key": {"type": "string"},
        "title": {"type": "string"},
        "props": {"type": "object"},
        "text": {"type": "string"},
    },
    "required": ["type", "key"],
}
EDGE = {
    "type": "object",
    "properties": {"from": NODE_REF, "rel": {"type": "string"}, "to": NODE_REF, "props": {"type": "object"}},
    "required": ["from", "rel", "to"],
}
PAGE = {"type": "integer", "minimum": 1, "maximum": 200}
GRAPH_TOOLS: tuple[Tool, ...] = (
    Tool(
        "graph_schema",
        "What this runtime's graph holds: each type of node (how many, the props its nodes carry, the programs that "
        "wrote them), each relation between two types (how many), and the totals. Read it before writing a pipeline, "
        "an app's functions or a search.",
        _obj({}),
        graph_tool("schema"),
        True,
    ),
    Tool(
        "graph_search",
        "Search the graph by words: the nodes whose title, props or text answer the query, the best first (BM25), "
        "each with the passage that matched (the text to answer from), a snippet and its score; types narrows it to "
        "some types of node; expand adds the nodes each hit is linked to (out, in).",
        _obj(
            {
                "query": {"type": "string"},
                "types": {"type": "array", "items": {"type": "string"}, "maxItems": 50},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "expand": {"type": "boolean"},
            },
            ["query"],
        ),
        graph_tool("search"),
        True,
    ),
    Tool(
        "graph_node",
        "One node of the graph, whole: its title, props, text, the program that wrote it and when, and its edges "
        "each way (out, in) with the nodes they reach.",
        NODE_REF,
        graph_tool("node"),
        True,
    ),
    Tool(
        "graph_nodes",
        "The nodes of one type, the newest first: those whose props equal every value in where ({prop: value}); "
        "total counts them all.",
        _obj(
            {
                "type": {"type": "string"},
                "where": {"type": "object"},
                "limit": PAGE,
                "offset": {"type": "integer", "minimum": 0},
            },
            ["type"],
        ),
        graph_tool("nodes"),
        True,
    ),
    Tool(
        "graph_neighbours",
        "The graph around a node: the nodes within depth edges of it (1 to 3), each with its distance, and the edges "
        "among them; rel follows one relation alone, direction out, in or both.",
        _obj(
            {
                "type": {"type": "string"},
                "key": {"type": "string"},
                "rel": {"type": "string"},
                "direction": {"type": "string", "enum": ["out", "in", "both"]},
                "depth": {"type": "integer", "minimum": 1, "maximum": 3},
                "limit": PAGE,
            },
            ["type", "key"],
        ),
        graph_tool("neighbours"),
        True,
    ),
    Tool(
        "graph_upsert",
        "Write nodes and edges to the graph, each made or changed, all of them or none: a node is {type, key, title?, "
        "props?, text?} (type: lower-case, digits, _; written again, it keeps what this write does not name), an edge "
        "{from: {type, key}, rel, to: {type, key}, props?} (an end not written yet is made, empty). At most 2,000 "
        'nodes and 10,000 edges a call. For data that keeps changing, write a pipeline (a program with "graph": '
        '"write" on a schedule) instead.',
        _obj({"nodes": {"type": "array", "items": NODE}, "edges": {"type": "array", "items": EDGE}}),
        graph_tool("upsert"),
    ),
    Tool(
        "graph_delete",
        "Remove nodes ({type, key}, with their edges) and edges ({from, rel, to}) from the graph: how many were there.",
        _obj({"nodes": {"type": "array", "items": NODE_REF}, "edges": {"type": "array", "items": EDGE}}),
        graph_tool("delete"),
    ),
    Tool(
        "duck_tables",
        "The DuckDB tables a program keeps (a program whose glyphh.json says duck aggregates data into its own DuckDB "
        "database with ctx.duck), as the access plan grants them to you: each table's name, rows and columns "
        "({name, type}); a table or a column you are not granted is not shown.",
        _obj({"program": {"type": "string"}}, ["program"]),
        lambda s, a: ops.duck(s, ops.text_of(a, "program"), "tables", {}),
        True,
    ),
    Tool(
        "duck_query",
        "Read a program's DuckDB tables: one SELECT (DESCRIBE, SHOW and SUMMARIZE are ones), over the tables the "
        "access plan grants you, each with the columns granted and no others. params fill its ? (a list) or $name "
        "(an object); limit is the rows answered (1,000 unless said, 10,000 at most). Answers {columns: [{name, "
        "type}], rows: [[...]], truncated}. use reads other datasets of the catalog beside, each under an alias "
        "({alias: dataset}: a table, or a file dataset), as the plan grants them. Never a write, a path, a URL or "
        "an extension. A dataset "
        "you are not granted is refused, E_ACCESS_DENIED, with the rule that decided.",
        _obj(
            {
                "program": {"type": "string"},
                "sql": {"type": "string"},
                "params": {"type": ["array", "object"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10000},
                "use": {"type": "object", "additionalProperties": {"type": "string"}},
            },
            ["program", "sql"],
        ),
        lambda s, a: ops.duck(s, ops.text_of(a, "program"), "query", {k: v for k, v in a.items() if k != "program"}),
        True,
    ),
    Tool(
        "catalog_list",
        "The data catalog: every dataset this runtime holds (a program's DuckDB tables duck:<program>/<table>, its "
        "files file:<program>/files/<path> and SQLite database sqlite:<program>, the graph's node types "
        "graph:<type>, the Ada models ada:<model>), each with its kind, owner, columns, description, tags, "
        "classification (0 to 1: the clearance reading it takes), when it was made and changed, who last touched "
        "it, the engines trusted to read it and who may read it raw. Narrow by kind, owner or tag, or search by "
        "query (names, descriptions, columns, tags). Reading an entry is not reading its data.",
        _obj(
            {
                "kind": {"type": "string", "enum": ["duck", "file", "sqlite", "graph", "ada"]},
                "owner": {"type": "string"},
                "tag": {"type": "string"},
                "query": {"type": "string"},
            }
        ),
        lambda s, a: ops.catalog(s, "list", a),
        True,
    ),
    Tool(
        "catalog_show",
        "One dataset of the data catalog, whole, by its name (duck:sales/orders).",
        _obj({"dataset": {"type": "string"}}, ["dataset"]),
        lambda s, a: ops.catalog(s, "show", a),
        True,
    ),
    Tool(
        "datasets_find",
        "Find datasets of the data catalog: search by q (names, descriptions, columns, tags), narrow by kind, "
        "owner, tag or classification (those at most that). Each is answered as catalog_list answers it, with "
        "produced_by and consumed_by: the programs whose contracts say they make it and read it. Finding a "
        "dataset grants nothing: reading its data stays with the access plan.",
        _obj(
            {
                "q": {"type": "string"},
                "kind": {"type": "string", "enum": ["duck", "file", "sqlite", "graph", "ada"]},
                "owner": {"type": "string"},
                "tag": {"type": "string"},
                "classification": {"type": "number", "minimum": 0, "maximum": 1},
            }
        ),
        lambda s, a: ops.datasets_find(s, a),
        True,
    ),
    Tool(
        "lineage",
        "A dataset's lineage: up, where it comes from (the datasets it derives from, the programs that produce it "
        "and what those consume); down, what comes of it (the datasets that derive from it, the programs that "
        "consume it and what those produce); depth datasets away (3 when not said, at most 10). Each dataset with "
        "its version (its publications), published_at, quality (its last publication's verdict) and its last "
        "publications. Metadata only: no rows, and finding grants nothing.",
        _obj(
            {
                "dataset": {"type": "string"},
                "direction": {"type": "string", "enum": ["up", "down"]},
                "depth": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            ["dataset"],
        ),
        lambda s, a: ops.lineage(s, a),
        True,
    ),
    Tool(
        "catalog_describe",
        "Say what a dataset is: its description, its tags, its classification (0 to 1: reading it takes that "
        "clearance, from the grant and from the run) and its owner. What the runtime found itself (its columns, "
        "when it was made) stays.",
        _obj(
            {
                "dataset": {"type": "string"},
                "description": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "classification": {"type": "number", "minimum": 0, "maximum": 1},
                "owner": {"type": "string"},
            },
            ["dataset"],
        ),
        lambda s, a: ops.catalog(s, "describe", a),
    ),
    Tool(
        "access_show",
        "The access plan: who may read or write which dataset, when. Every access to data passes it before it is "
        "done. defaults says allow or deny for each kind when no grant names a dataset (a program always reads and "
        "writes its own); grants is the list, the first that fits deciding: {id, to (program:<name>, agent:<name>, "
        "person:<subject>, role:<role>, key:<id>, operator or *), action (read or write), on ({dataset}, or any of "
        "{kind, owner, tag}), columns (those granted; none: all), when (a condition over hour, minute, time (hhmm), "
        "weekday (0 Monday), day, month, year, date (yyyymmdd), all UTC, clearance, classification), clearance (the "
        "highest classification it reaches)}. A grant of use says who may use what: {to (person:<subject>, "
        'role:<role>, key:<id> or *), action: use, on ({rrotor: "*"}, {app}, {program, function?} or {connection}, '
        "each by name or *)}; uses says allow or deny for each of rrotor, app, program, connection when no grant of "
        "use names it (allow: nothing is closed until the org closes it; the admin is never held to it); sign_in "
        "required opens nothing to a visitor nobody signed in, a public app's too. version shows an earlier one.",
        _obj({"version": {"type": "integer", "minimum": 1}}),
        lambda s, a: ops.access_plan(s, "show", a),
        True,
    ),
    Tool(
        "access_set",
        "Set the access plan: grants replaces the whole list (read access_show first and send every grant that "
        "stays), defaults changes a kind's default. Each change is a new version and an audit event. A grant with "
        "columns lets its principal read those columns alone, through the runtime's DuckDB. uses closes the rrotor, "
        "apps, programs or connections to all but those a grant of use names; sign_in: required closes it to anyone "
        "not signed in.",
        _obj(
            {
                "grants": {"type": "array", "items": {"type": "object"}},
                "defaults": {"type": "object"},
                "uses": {"type": "object"},
                "sign_in": {"type": "string", "enum": ["open", "required"]},
            }
        ),
        lambda s, a: ops.access_plan(s, "set", a),
    ),
    Tool(
        "access_check",
        "Ask the access plan without touching data: may principal (program:<name>, agent:<name>, person:<subject>, "
        "key:<id>, operator) read or write dataset at a moment (at, ISO 8601; none: now), acting with clearance "
        "(1 unless said) and, a person, these roles. Answers {allowed, rule (owner, a grant's id, default:<kind>, "
        "default-deny or classification), verdict (proved or refuted, where a grant's when decided), columns}. "
        "action call asks of callee (<program>.<function>); action use asks whether a person or key may use "
        "used: rrotor, app:<name>, program:<name>[.<function>] or connection:<name>.",
        _obj(
            {
                "principal": {"type": "string"},
                "action": {"type": "string", "enum": ["read", "write", "call", "use"]},
                "dataset": {"type": "string"},
                "callee": {"type": "string"},
                "used": {"type": "string"},
                "at": {"type": "string"},
                "clearance": {"type": "number", "minimum": 0, "maximum": 1},
                "roles": {"type": "array", "items": {"type": "string"}},
            },
            ["principal", "action"],
        ),
        lambda s, a: ops.access_plan(s, "check", a),
        True,
    ),
    Tool(
        "reason_check",
        "Check a claim against rules and facts by proof (a solver, no model). vars names each variable bool, int, "
        "real or the list of words it may be; a rule or the claim is a condition as Python writes one (and, or, not, "
        "comparisons, + - *, implies(a, b), iff(a, b)); facts give some variables their value now. ruleset names a "
        "node of type ruleset whose props hold vars and rules (those given here are added to them). Answers a "
        "verdict: proved; refuted (a counterexample); undetermined (an example and a counterexample); contradiction "
        "(the rules and facts that cannot all hold); consistent (no claim: the facts fit the rules); unknown.",
        _obj(
            {
                "claim": {"type": "string"},
                "facts": {"type": "object"},
                "ruleset": {"type": "string"},
                "vars": {"type": "object"},
                "rules": {"type": "array", "items": {"type": "string"}},
            }
        ),
        graph_tool("reason"),
        True,
    ),
    Tool(
        "rules_show",
        "The rules this runtime holds every run to, checked by the runtime itself when a run ends, outside the "
        "program: default (the owner's rules, else the built-in ones: built_in says which), programs (each "
        "program's own rules, added to the default for its runs), facts (what the runtime observes of a run, by "
        "name, with what each means: the variables a rule may bind) and broken (the runs that last broke a rule, "
        "with the rules, the facts and whether the run was failed or only recorded). default's on_broken says "
        "what becomes of a run that breaks a rule on this runtime (record or fail); a program's own says otherwise "
        "for its runs. Read it before writing rules.",
        _obj({}),
        rules_show,
        True,
    ),
    Tool(
        "rules_set",
        "Write a ruleset the runtime enforces: name default for the rules of every run, or a program's name for "
        "its own rules (added to the default for its runs). vars names each variable bool, int, real or the list "
        "of words it may be (keep the facts' names and types from rules_show: only a rule over those binds a run); "
        "rules are conditions as reason_check reads them. Checked first: rules that do not read are refused "
        "(E_REASON), and rules that cannot all hold (E_RULES). on_broken says what becomes of a run whose facts "
        "break a rule: record (it is recorded: rules.broken in the audit log, a line in the run's log, its Result "
        "unchanged) or fail (recorded, and the run ends failed, E_RULES_BROKEN); set on default it is the whole "
        "runtime's, set on a program's it is that program's. What a call does not name (vars, rules, on_broken) "
        "stays as it was, so on_broken alone changes only the setting.",
        _obj(
            {
                "name": {"type": "string"},
                "title": {"type": "string"},
                "vars": {"type": "object"},
                "rules": {"type": "array", "items": {"type": "string"}},
                "on_broken": {"type": "string", "enum": ["record", "fail"]},
            }
        ),
        rules_set,
    ),
    Tool(
        "rules_remove",
        "Remove a ruleset by name: a program's own rules, or default (the built-in rules are the default again).",
        _obj({"name": {"type": "string"}}, ["name"]),
        rules_remove,
    ),
)
CASE = {
    "type": "object",
    "properties": {
        "data": {"type": "object"},
        "outcome": {"type": "string"},
        "outcomes": {"type": "object"},
        "ts": {"type": "number"},
    },
    "required": ["data"],
}
ADA_TOOLS: tuple[Tool, ...] = (
    Tool(
        "ada_models",
        "The Ada models this runtime keeps: each one's name, version and how many precedents it holds. With model, "
        "that one whole, with its spec: the layers, segments and roles a case's data is shaped by, and its outputs. "
        "Read a model's spec before recording to it or asking it.",
        _obj({"model": {"type": "string"}}),
        ada_models,
        True,
    ),
    Tool(
        "ada_model_create",
        "Make an Ada model from its spec, checked by the kernel (E_SPEC names where it is wrong): name (lower-case "
        'letters, digits, _ . -) and spec, {"name", "layers": [{"name", "segments": [{"name", "roles": [{"name", '
        '"text_encoding": "bag_of_words"?, "numeric_config": {min_value, max_value, bin_width}?, "key_part"?}]}]}], '
        '"outputs": {name: {"values": [...]}}?, "output": {"costs", "ask"}?, "settings"?}. A case\'s data has the '
        "same shape by name: {layer: {segment: {role: value}}}. The model starts empty, at version 1.",
        _obj({"name": {"type": "string"}, "spec": {"type": "object"}}, ["name", "spec"]),
        ada_tool("create"),
    ),
    Tool(
        "ada_record",
        "Record cases to an Ada model as its precedents, all of them or none (1,000 a call at most): each {data, "
        "outcome? (the default output's), outcomes? ({output: value}, for named outputs), ts?}. A case whose key "
        "parts name one held already replaces it. Answers ids, added, replaced and precedents (how many it holds).",
        _obj(
            {"model": {"type": "string"}, "cases": {"type": "array", "items": CASE, "maxItems": 1000}},
            ["model", "cases"],
        ),
        ada_tool("record_many"),
    ),
    Tool(
        "ada_decide",
        "Ask an Ada model about a case (no LLM: it decides from its precedents): the outcome of least expected "
        "cost, its calibrated probabilities, ask (true: a person should decide, and the outcome is the best guess "
        "to show them) and receipts (the precedents it stands on). output names one of the model's outputs, "
        'outputs several at once; include ["facts"] adds the nearest fact tree; clearance (0 to 1) reads with less.',
        _obj(
            {
                "model": {"type": "string"},
                "data": {"type": "object"},
                "output": {"type": "string"},
                "outputs": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
                "include": {"type": "array", "items": {"type": "string", "enum": ["facts"]}},
                "clearance": {"type": "number", "minimum": 0, "maximum": 1},
            },
            ["model", "data"],
        ),
        ada_tool("decide"),
        True,
    ),
    Tool(
        "ada_model_delete",
        "Delete an Ada model and every precedent it holds. Not undone.",
        _obj({"model": {"type": "string"}}, ["model"]),
        ada_tool("delete"),
    ),
    Tool(
        "ada_query",
        "Read an Ada model about a case without deciding: what query (the default: the nearest precedents' vote, "
        "{sufficient, confidence, support, count, top, outcomes, receipts}), probabilities (P(outcome | data), "
        "calibrated) or facts (the nearest fact trees, best first; top says how many). output names one of the "
        "model's outputs; clearance (0 to 1) reads with less.",
        _obj(
            {
                "model": {"type": "string"},
                "data": {"type": "object"},
                "what": {"type": "string", "enum": list(ADA_READS)},
                "output": {"type": "string"},
                "top": {"type": "integer", "minimum": 1, "maximum": 50},
                "clearance": {"type": "number", "minimum": 0, "maximum": 1},
            },
            ["model", "data"],
        ),
        ada_query,
        True,
    ),
    Tool(
        "ada_grade",
        "Give a case already recorded its outcome (value; null takes it away): id is the precedent's, output one "
        "of the model's named outputs (none: the default one).",
        _obj(
            {"model": {"type": "string"}, "id": {"type": "string"}, "value": {}, "output": {"type": "string"}},
            ["model", "id"],
        ),
        ada_tool("grade"),
    ),
    Tool(
        "ada_forget",
        "Forget one precedent of an Ada model, with every outcome it carries. What the model learned from it stays "
        "until it learns again. Not undone.",
        _obj({"model": {"type": "string"}, "id": {"type": "string"}}, ["model", "id"]),
        ada_tool("forget"),
    ),
    Tool(
        "ada_learn",
        "Have an Ada model learn from its own graded precedents (ten at least, with two outcomes): each role's, "
        "value's, word's and pair's weight, then the temperature its probabilities are read at; calibrate true "
        "fits the temperature alone. It is a job: the answer is the job, done with its result when it ended within "
        "a few seconds, else queued or running (ada_job reads it by its id).",
        _obj({"model": {"type": "string"}, "calibrate": {"type": "boolean"}}, ["model"]),
        ada_learn,
    ),
    Tool(
        "ada_spec",
        "Replace an Ada model's spec: a new version, {version, active, job}. Where the stored cases read as they "
        "are under it (outputs, costs, asking, weights, settings) it is active at once; a change of what a stored "
        "case carries (dimension, seed, roles, declared pairs) is active once its job has encoded every case again "
        "(ada_job reads it). A role read another way (numeric_config, text_encoding, key_part) is refused. note "
        "says why, kept with the version.",
        _obj(
            {"model": {"type": "string"}, "spec": {"type": "object"}, "note": {"type": "string"}},
            ["model", "spec"],
        ),
        ada_tool("spec"),
    ),
    Tool(
        "ada_settings",
        "An Ada model's settings (its levers: k, min_sim, word_evidence, …): every one as it stands, or, with "
        "changes ({lever: value}), changed live, which makes a new version ({version, active, job}).",
        _obj({"model": {"type": "string"}, "changes": {"type": "object"}, "note": {"type": "string"}}, ["model"]),
        ada_settings,
    ),
    Tool(
        "ada_versions",
        "An Ada model's kept versions, oldest first: who made each, when and why, which is active. With activate "
        "(a version's number), that version is made the active one again (a rollback): {version, active, job}.",
        _obj({"model": {"type": "string"}, "activate": {"type": "integer", "minimum": 1}}, ["model"]),
        ada_versions,
    ),
    Tool(
        "ada_backtest",
        "Score an Ada model's active version and up to ten candidates ({settings}, {spec_version} or {spec}, each "
        "with an optional name) on its own held-out precedents (holdout {newest: n}, 200 by default, or "
        "{fraction, seed}), each learned on the rest; the live model is not touched. A job: its result has, per "
        "run, accuracy, log_loss, cost, ask_rate, coverage, calibration_error and mistakes, and each candidate's "
        "change against the active.",
        _obj(
            {
                "model": {"type": "string"},
                "candidates": {"type": "array", "items": {"type": "object"}, "maxItems": 10},
                "holdout": {"type": "object"},
                "output": {"type": "string"},
                "clearance": {"type": "number", "minimum": 0, "maximum": 1},
            },
            ["model"],
        ),
        ada_backtest,
        True,
    ),
    Tool(
        "ada_job",
        "One of Ada's jobs by its id (a learn, a calibrate, a backtest, a re-encode, an import, an export): its "
        "state (queued, running, done, failed), percent and stage, then its result or its error. cancel true asks "
        "it to stop: one not started ends at once, a running one at its next step.",
        _obj({"job": {"type": "string"}, "cancel": {"type": "boolean"}}, ["job"]),
        ada_job,
    ),
    Tool(
        "ada_beam",
        "A chain of Ada models, one model's outcome the next one's question: start (the value the beam starts "
        'with) and hops, each {model, role: "layer.segment.role", fixed?: {role: value}, output?}. Answers the '
        "likeliest end and its share (outcome, p), every end's (ends), each end's likeliest path (paths), the mass "
        "that arrived nowhere (lost) and each hop's model and version.",
        _obj(
            {
                "start": {"type": "string"},
                "hops": {"type": "array", "items": {"type": "object"}, "minItems": 1, "maxItems": 32},
                "width": {"type": "integer", "minimum": 1, "maximum": 50},
                "values": {"type": "array", "items": {"type": "string"}, "maxItems": 200},
                "miss": {"type": "number", "minimum": 0, "maximum": 1},
                "clearance": {"type": "number", "minimum": 0, "maximum": 1},
            },
            ["start", "hops"],
        ),
        ada_tool("beam"),
        True,
    ),
)
RUN = _obj({"run_id": {"type": "string"}}, ["run_id"])
SCHEDULE_ARGS = _obj({"program": {"type": "string"}, "name": {"type": "string"}}, ["program", "name"])
FILES = {
    "type": "object",
    "additionalProperties": {"anyOf": [{"type": "string"}, _obj({"base64": {"type": "string"}}, ["base64"])]},
}


async def connections_list(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.connections_list(s, args.get("program"))


async def connection_test(s: Services, args: dict[str, Any]) -> dict[str, Any]:
    return await ops.connection_test(s, args.get("program"), args.get("connection"))


async def license_show(s: Services, _: dict[str, Any]) -> dict[str, Any]:
    return await ops.license_show(s)


async def inference_usage(s: Services, _: dict[str, Any]) -> dict[str, Any]:
    return await ops.inference_usage(s)


# Connections (rrotord/connections.py) and the licence (rrotord/licence.py)
CONNECTION_TOOLS = (
    Tool(
        "connections_list",
        "Each program's connections (the outside tool servers it reaches through rrotor, glyphh.json's connections), "
        "or one program's: the kind (mcp: the org's own MCP server, free; app: Glyphh-managed, needs a licence), the "
        "server or app, the tools it may call, and whether its credential (secret CONNECTION_<NAME>, set with "
        "secrets_form, optional) or its licence is in place. Never a secret.",
        _obj({"program": {"type": "string"}}),
        connections_list,
        True,
    ),
    Tool(
        "connection_test",
        "Ask a connection's server which tools it offers (tools/list): each tool's name, description and whether the "
        "program's scope allows it, so the person can pick the tools to put in glyphh.json.",
        _obj({"program": {"type": "string"}, "connection": {"type": "string"}}, ["program", "connection"]),
        connection_test,
        True,
    ),
    Tool(
        "license_show",
        "This runtime's licence: none, valid (its tier and expiry), expired or bad; never the key. Everything local "
        "is free; a licence adds signing in through Glyphh, Glyphh-managed connections and the catalogue's review.",
        _obj({}),
        license_show,
        True,
    ),
    Tool(
        "inference_usage",
        "The inference tokens the CLIs' vendor keys were answered with here, metered at the proxy, each day's (newest "
        "first) by person and program, with the budgets (RROTOR_INFERENCE_*). The admin sees all of it; anyone else "
        "their own.",
        _obj({}),
        inference_usage,
        True,
    ),
)
TOOLS: tuple[Tool, ...] = (
    Tool(
        "apps_list",
        "The apps here (what Claude made, published for the org's people): each one's title, type (page, dashboard, "
        "doc, diagram, deck, design), version, roles, the catalogue's review state (draft, approved, rejected, "
        "retired, unknown) and the address a browser opens it at.",
        _obj({}),
        apps_list,
        True,
    ),
    Tool(
        "app_publish",
        "Publish what Claude made (a Claude Code artifact: one .html or .md file and any files beside it; or a React "
        "page (.jsx, .tsx), a Markdown document, a diagram (.mmd, .svg), a PDF or an image) to this runtime as an app "
        "for the org's people: name (the program's name: lower-case, digits, _), title, description, type (page, "
        "dashboard, doc, diagram, deck, design; default by the entry: a page, .md and .pdf a doc, .mmd and .svg a "
        "diagram, an image a design; say dashboard or deck yourself), roles (groups, admin, member; empty: everyone in "
        "the org), files (path to text or {base64} for a PDF or an image; 64 and 16 MiB at most), entry (default "
        "index.html, or the one file sent), and, when the page calls functions, functions ({name: {description, "
        "inputs}}) with program (the text of program.py; a function runs as the viewer, with their CLIs; graph: "
        '"read" lets its functions read this runtime\'s graph with ctx.graph, ada: "read" ask its Ada models with '
        "ctx.ada). The app "
        "awaits the org's review in Glyphh (an admin or a reviewer approves it), then is served at the url answered. "
        "A new version of an approved app keeps the approved one serving until it is approved.",
        _obj(
            {
                "name": {"type": "string"},
                "title": {"type": "string"},
                "description": {"type": "string"},
                "type": {"type": "string", "enum": ["page", "dashboard", "doc", "diagram", "deck", "design"]},
                "roles": {"type": "array", "items": {"type": "string"}, "maxItems": 50},
                "files": FILES,
                "entry": {"type": "string"},
                "functions": {"type": "object", "additionalProperties": {"type": "object"}},
                "program": {"type": "string"},
                "hosts": {"type": "array", "items": {"type": "string"}},
                "secrets": {"type": "array", "items": {"type": "string"}},
                "clis": {"type": "array", "items": {"type": "string"}},
                "graph": {"type": "string", "enum": ["read", "write"]},
                "ada": {"type": "string", "enum": ["read", "write"]},
                "limits": {"type": "object"},
                "requirements": {"type": "string"},
                "public": {"type": "boolean"},
                "public_functions": {"type": "array", "items": {"type": "string"}},
                "streams": {"type": "array", "items": {"type": "string"}},
                "libraries": {"type": "array", "items": {"type": "string"}},
                "permissions": {"type": "array", "items": {"type": "string", "enum": ["microphone"]}},
            },
            ["name", "title", "files"],
        ),
        app_publish,
    ),
    Tool(
        "app_default",
        "Set the app this runtime serves at its root (its address alone, /), or none (name null): the admin's. The "
        "page at the root calls its functions (call/<function>) and follows its stream (events) as at /apps/<name>/.",
        _obj({"name": {"type": ["string", "null"]}}, ["name"]),
        app_default,
    ),
    Tool(
        "visibility",
        "Who can connect to this rrotor through Glyphh: private (the default: only its org's members) or public "
        "(anyone with a Glyphh account, e.g. a public demo; someone outside the org calls its tools as a plain "
        "caller and is never its admin). With no visibility, says which it is; with one, sets it: the admin's alone "
        "(E_ADMIN), sent to Glyphh, where it is kept (E_LINK_OFFLINE while the link is down), on a self-hosted or "
        "hosted rrotor only (E_NOT_SELF_HOSTED).",
        _obj({"visibility": {"type": "string", "enum": ["private", "public"]}}),
        visibility_tool,
    ),
    Tool(
        "programs_list",
        "The programs here: each one's versions, the active one, its functions (ui: the page a function is shown "
        "in, as the tool <program>__<function>), its contract (classifications, purpose, the datasets it consumes "
        "and produces, side_effects, idempotent; null when it says none) and its state: active, pending (deployed, "
        "waiting for the admin), revoked or inactive. Narrow by classification, by a dataset it consumes or "
        "produces (duck:<program>/<table>, graph:<type>...), or search by q (its description, purpose and "
        "functions, the best first). Finding a program grants nothing.",
        _obj(
            {
                "classification": {"type": "string", "enum": list(manifests.CLASSIFICATIONS)},
                "consumes": {"type": "string"},
                "produces": {"type": "string"},
                "q": {"type": "string"},
            }
        ),
        programs_list,
        True,
    ),
    Tool(
        "program_call",
        "Run a function of a program: the first Result, with its data. Waits for the program.",
        _obj(
            {
                "program": {"type": "string"},
                "function": {"type": "string", "default": "start"},
                "inputs": {"type": "object"},
                "version": {"type": "integer", "minimum": 1},
                "clearance": {"type": "number", "minimum": 0, "maximum": 1},
            },
            ["program"],
        ),
        program_call,
    ),
    Tool(
        "program_test",
        "Test one version of a program, a version waiting for review too: a run held tight, with no secret, no "
        "network, no CLI, agent, call or connection, the graph, Ada and DuckDB read at most, nothing written, "
        "nothing emitted. The admin's, the program's owner's, or the contributor's whose change waits.",
        _obj(
            {
                "program": {"type": "string"},
                "version": {"type": "integer", "minimum": 1},
                "function": {"type": "string", "default": "start"},
                "inputs": {"type": "object"},
            },
            ["program", "version"],
        ),
        program_test,
    ),
    Tool(
        "program_continue",
        "Answer a run that is waiting for input or an approval: the next Result.",
        _obj({"run_id": {"type": "string"}, "answer": {}}, ["run_id"]),
        program_continue,
    ),
    Tool("program_cancel", "Stop a run; its end runs.", RUN, program_cancel),
    Tool("run_status", "A run's status, timing and last Result.", RUN, run_status, True),
    Tool("run_log", "A run's log lines.", RUN, run_log, True),
    Tool(
        "logs_tail",
        "The admin's tail of this rrotor's log: the daemon's lines, runs' log lines and audit events, the newest "
        "first kept in memory, each with its cursor seq. Filters: program, run (a run's id), level (at least: "
        "debug, info, warning, error), origin (the id of who started the work), stream (daemon, run, audit); since "
        "(a cursor: the lines after it; pass the answer's next to read on), limit (100; 1000).",
        _obj(
            {
                "program": {"type": "string"},
                "run": {"type": "string"},
                "level": {"type": "string", "enum": ["debug", "info", "warning", "error", "critical"]},
                "origin": {"type": "string"},
                "stream": {"type": "string", "enum": ["daemon", "run", "audit"]},
                "since": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
            },
            [],
        ),
        logs_tail,
        True,
    ),
    Tool(
        "run_grade",
        "Grade a run: a score from 0 to 1, with the objective it scores and a note, kept on the run (run_status "
        "shows its grades) and in the outcomes programs read with ctx.history.outcomes. Your own runs, or any for "
        "the admin.",
        _obj(
            {
                "run_id": {"type": "string"},
                "score": {"type": "number", "minimum": 0, "maximum": 1},
                "objective": {"type": "string"},
                "note": {"type": "string"},
            },
            ["run_id", "score"],
        ),
        run_grade,
    ),
    Tool(
        "loop_status",
        "A declared loop (a function's recurs, ctx.recur): its program, function, running iteration (current), the "
        "inference tokens its iterations spent and whether it was cancelled. loop is its first run's id.",
        _obj({"loop": {"type": "string"}}, ["loop"]),
        loop_status,
        True,
    ),
    Tool(
        "loop_cancel",
        "Cancel a declared loop: its running iteration and every one after it.",
        _obj({"loop": {"type": "string"}}, ["loop"]),
        loop_cancel,
    ),
    Tool(
        "contract_check",
        "Whether what one program function answers is what another takes, each <program>.<function>: compatible, "
        "the inputs the second requires that the first never answers (missing) and the ones whose types differ "
        "(mismatched).",
        _obj({"from": {"type": "string"}, "to": {"type": "string"}}, ["from", "to"]),
        contract_check,
        True,
    ),
    Tool(
        "network_test",
        "Test several program versions together (proposed ones too): programs {name: version}, entry {program, "
        "function?, inputs?}, fixtures {connections: {'<conn>.<tool>': {result, tokens?}}, agents: {'<cli>': {reply, "
        "tokens?}}, clis: {'<cli>': {exit_code, stdout, tokens?}}}, expect {status?, outputs?}. Calls among them run; "
        "nothing reaches out; the graph, DuckDB and Ada are forked copies. Answers each run, the calls, tokens, "
        "passed.",
        _obj(
            {
                "programs": {"type": "object"},
                "entry": {"type": "object"},
                "fixtures": {"type": "object"},
                "expect": {"type": "object"},
            },
            ["programs", "entry"],
        ),
        network_test,
    ),
    Tool(
        "backups_list",
        "The admin's: the backups Glyphh keeps of this hosted rrotor (each one's key, time and size, as the server "
        "lists them) and the last made here.",
        _obj({}),
        backups_list,
        True,
    ),
    Tool(
        "backup_now", "The admin's: a backup of this hosted rrotor made now, beside its schedule.", _obj({}), backup_now
    ),
    Tool(
        "backup_restore",
        "The admin's: a backup (key, from backups_list) downloaded and checked now, restored over all of this "
        "rrotor's data when it next starts; nothing changes until then.",
        _obj({"key": {"type": "string"}}, ["key"]),
        backup_restore,
    ),
    Tool(
        "system_export",
        "The admin's: a bundle of this whole rrotor (programs and their versions, the graph, DuckDB, Ada's models, "
        "the rules, the access plan, apps, schedules, runs, audit), never a secret's value: its path under "
        "/data/exports, SHA-256, bytes and the secrets each program needs set. data false: no DuckDB data.",
        _obj({"data": {"type": "boolean"}, "compression": {"type": "string", "enum": ["zstd", "gzip"]}}),
        system_export,
    ),
    Tool(
        "system_import",
        "The admin's: a bundle's programs added to this rrotor (path: one under /data/exports), every hash checked "
        "first; versions this rrotor holds are never overwritten.",
        _obj({"path": {"type": "string"}}, ["path"]),
        system_import,
    ),
    Tool(
        "approvals",
        "The runs waiting for the person's approval: run, program, step, prompt.",
        _obj({}),
        approvals,
        True,
    ),
    Tool(
        "program_deploy",
        "Deploy a commit of a program's GitHub repo (owner/name) as its next version; a token for a private repo.",
        _obj(
            {"repo": {"type": "string"}, "commit": {"type": "string"}, "token": {"type": "string"}}, ["repo", "commit"]
        ),
        program_deploy,
    ),
    Tool(
        "program_remove",
        "Remove a program from this runtime, with all that is its alone: every version, its files and data, its "
        "secrets, its schedules, its own ruleset. A CLI (clis_list) and an app (apps_list) are programs too and are "
        "removed the same way: a CLI with its install and the sign-ins kept for it, an app with its pages. Not "
        "undone. Refused for a built-in the image carries (E_PROGRAM_BUILTIN), a CLI another program names "
        "(E_PROGRAM_IN_USE), and while a run of it has not ended (E_PROGRAM_BUSY: cancel it first). Its runs' "
        "records and audit events stay, and so does what it wrote to Ada models and to the graph: the answer's "
        "graph counts the nodes and edges it wrote there, and purge true (the admin's alone) pulls them with it "
        "(ask the person whether to, when it wrote any). With version, only that version, which may not be the "
        "active one (E_VERSION_ACTIVE). Where this runtime reviews removals and you are not its admin, nothing is "
        "removed: the answer is state pending with the review request.",
        _obj(
            {"name": {"type": "string"}, "version": {"type": "integer", "minimum": 1}, "purge": {"type": "boolean"}},
            ["name"],
        ),
        program_remove,
    ),
    Tool(
        "reviews",
        "The changes to programs that wait for this runtime's admin: review (which changes wait here: create, "
        "update, remove; none: nothing waits), admin (whether you are the admin), requests (each one's id, op, "
        "program, version, who asked and when, and its state) and revoked (the programs the admin took out of "
        "use). state pending by default; approved, rejected, withdrawn or all.",
        _obj({"state": {"type": "string", "enum": ["pending", "approved", "rejected", "withdrawn", "all"]}}),
        reviews,
        True,
    ),
    Tool(
        "program_approve",
        "The admin's alone (E_ADMIN): approve a review request by its id. A deploy's version is made active (an "
        "app's stays for the catalogue while an approved one serves); a removal is done, with purge true pulling "
        "what the program wrote to the graph too. note says why, kept with the request.",
        _obj({"request": {"type": "string"}, "note": {"type": "string"}, "purge": {"type": "boolean"}}, ["request"]),
        program_approve,
    ),
    Tool(
        "program_reject",
        "The admin's alone (E_ADMIN): reject a review request by its id. A deploy's version is removed (the "
        "program too, when it has no other version); a removal is not done. note says why. block true also "
        "blocks the contributor who asked (contributor_block).",
        _obj({"request": {"type": "string"}, "note": {"type": "string"}, "block": {"type": "boolean"}}, ["request"]),
        program_reject,
    ),
    Tool(
        "contributor_block",
        "The admin's alone (E_ADMIN): block a contributor, named as a review request names them (a sign-in's "
        "subject, key:<hash>). Nothing of theirs is placed or asked for again (E_BLOCKED), and what they have "
        "waiting is rejected. blocked false unblocks them. reviews lists who is blocked and who owns each program.",
        _obj(
            {"contributor": {"type": "string"}, "blocked": {"type": "boolean"}, "note": {"type": "string"}},
            ["contributor"],
        ),
        contributor_block,
    ),
    Tool(
        "program_revoke",
        "The admin's alone (E_ADMIN): take a program out of use. It is left with no active version, so it cannot "
        "be called, its schedules do not fire and its applets are not listed, until program_restore or an approved "
        "deploy; its versions, files and secrets stay. purge true also pulls its data: the nodes and edges it "
        "alone wrote to the graph, and its data folder. Answers graph: what it wrote there (pulled or not).",
        _obj({"program": {"type": "string"}, "purge": {"type": "boolean"}, "note": {"type": "string"}}, ["program"]),
        program_revoke,
    ),
    Tool(
        "program_restore",
        "The admin's alone (E_ADMIN): bring a revoked program back, the version that was active when it was "
        "revoked (or the one named) active again.",
        _obj({"program": {"type": "string"}, "version": {"type": "integer", "minimum": 1}}, ["program"]),
        program_restore,
    ),
    Tool(
        "program_data",
        "What a program keeps on this runtime, counted, whether it is here or was removed: its state (active, "
        "pending, revoked, inactive, removed), the files in its files and data folders, and graph: the nodes and "
        "edges it alone wrote (what a purge deletes) and shared_nodes and shared_edges, which another writer wrote "
        "too (what a purge keeps).",
        _obj({"program": {"type": "string"}}, ["program"]),
        program_data,
        True,
    ),
    Tool(
        "program_purge",
        "The admin's alone (E_ADMIN): pull a program's data from this runtime, whether the program is here, "
        "revoked or removed. The nodes and edges it alone wrote to the graph are deleted (one another writer wrote "
        "too is kept, no longer under its name), and its data folder while it has no active version. Not undone.",
        _obj({"program": {"type": "string"}}, ["program"]),
        program_purge,
    ),
    Tool(
        "audit_query",
        "The audit log, newest first: who called what and how it ended, deploys and key changes.",
        _obj(
            {
                "since": {"type": "string", "format": "date-time"},
                "until": {"type": "string", "format": "date-time"},
                "kind": {"type": "string"},
                "program": {"type": "string"},
                "run_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
            }
        ),
        audit_query,
        True,
    ),
    Tool(
        "cluster_status",
        "This runtime's cluster as this node sees it: its id, the head, the term, the members and the nodes refused; "
        "a standalone node says so.",
        _obj({}),
        cluster_status,
        True,
    ),
    Tool(
        "secrets_list",
        "A program's secrets by name: whether its active version declares each and whether it is set. Never a value.",
        _obj({"program": {"type": "string"}}, ["program"]),
        secrets_list,
        True,
    ),
    Tool(
        "secrets_form",
        "Show the person a form to set a program's secrets themselves: each name its glyphh.json declares, whether it "
        "is set, and a field for its value, which goes straight to this runtime's vault and never into the chat. Call "
        "this whenever a program needs a secret set (a run failed E_SECRET_MISSING, or a pipeline was just deployed); "
        "never ask the person to paste a secret's value into the chat. Answers the names and which are unset.",
        _obj({"program": {"type": "string"}}, ["program"]),
        secrets_form,
        True,
        panel.SECRETS_URI,
    ),
    Tool(
        "secret_set",
        "Set a program's secret (a name its glyphh.json declares), kept encrypted on this runtime; never shown back. "
        "The secrets form calls this with what the person typed; do not ask for a value in the chat: use secrets_form.",
        _obj(
            {"program": {"type": "string"}, "name": {"type": "string"}, "value": {"type": "string"}},
            ["program", "name", "value"],
        ),
        secret_set,
    ),
    Tool(
        "secret_delete",
        "Delete a program's secret.",
        SCHEDULE_ARGS,
        secret_delete,
    ),
    Tool(
        "schedules_list",
        "The programs' schedules: function, cron and zone, the next fire, the last run and skip, paused or not.",
        _obj({}),
        schedules_list,
        True,
    ),
    Tool(
        "schedule_pause",
        "Pause a schedule (by program and name: the function's, unless it names itself); kept across restarts.",
        SCHEDULE_ARGS,
        schedule_pause,
    ),
    Tool("schedule_resume", "Resume a paused schedule.", SCHEDULE_ARGS, schedule_resume),
    Tool(
        "runs_dead",
        "The dead letter: events (a dataset published, a function done, a graph type written, a hook) whose "
        "triggered runs failed past their function's retries, or that their chain's budget refused "
        "(E_BUDGET): each with its id, event, function, attempts, last run and code; newest first.",
        _obj({"program": {"type": "string"}}),
        lambda s, a: ops.runs_dead(s, a),
        True,
    ),
    Tool(
        "run_replay",
        "Run a dead event again (its id, as runs_dead lists it), from the queue, as a fresh chain. The admin's alone.",
        _obj({"id": {"type": "integer"}}, ["id"]),
        lambda s, a: ops.run_replay(s, a),
    ),
    Tool(
        "clis_list",
        "The command-line tools here: each one's version, command, install, allowed argument patterns, the "
        "patterns that need the person's approval, and signed_in: whether it is signed in for you (each signed-in "
        "person has their own HOME on the rrotor; false: call cli_login first).",
        _obj({}),
        clis_list,
        True,
    ),
    Tool(
        "cli_run",
        "Run one command of a CLI in the sandbox (no shell): its exit code, stdout and stderr (64 KB each, the rest "
        "in run_log) and the files it made or changed in its working folder; needs_approval when its arguments need "
        "the person's approval. files: path to text, or {base64}.",
        _obj(
            {
                "cli": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}, "maxItems": 256},
                "stdin": {"type": "string"},
                "files": {
                    "type": "object",
                    "additionalProperties": {
                        "anyOf": [
                            {"type": "string"},
                            _obj({"base64": {"type": "string"}}, ["base64"]),
                        ]
                    },
                },
            },
            ["cli", "args"],
        ),
        cli_run,
    ),
    Tool(
        "cli_login",
        "Sign a CLI in from afar (one whose clis_list entry has login), its sign-in kept in your own private HOME "
        "on the rrotor (each signed-in person signs in as themselves) for later cli_run calls: answers needs_input "
        "with data.url (and data.code for a device flow) for the person to open on their phone; then "
        "program_continue with the code the page shows (or, if the page ends on an http://localhost… address that "
        "does not load, that address; after a device code, any answer once they signed in). Answers done with "
        "signed_in when it has.",
        _obj({"cli": {"type": "string"}}, ["cli"]),
        cli_login,
    ),
    Tool(
        "agent_start",
        "Only where this runtime's owner opened agents to callers (else E_AGENT_SESSIONS: here an agent is run by a "
        "program, with ctx.agent, and a program is what to write). Open a session with a CLI as an agent (one whose "
        "clis_list entry says agent: true), by the Agent Client Protocol: the agent runs in the sandbox, in a "
        "working folder of its own (with files, if given: path to text, or {base64}) and your own HOME on the "
        "rrotor (sign it in first with cli_login), and is sent prompt. "
        "Answers needs_input when its turn ends, with data.reply (what it said), data.tools (each tool it used and "
        "how it ended) and data.stop_reason: then agent_prompt sends the next prompt and agent_stop ends the "
        "session. Answers needs_approval when the agent asks before using a tool (data.options are its choices): "
        'program_continue with {"approved": true} or {"approved": false} (or {"option": "<an option\'s id>"}). '
        "A session waits 15 minutes for its next prompt.",
        _obj(
            {
                "cli": {"type": "string"},
                "prompt": {"type": "string"},
                "files": {
                    "type": "object",
                    "additionalProperties": {
                        "anyOf": [
                            {"type": "string"},
                            _obj({"base64": {"type": "string"}}, ["base64"]),
                        ]
                    },
                },
            },
            ["cli", "prompt"],
        ),
        agent_start,
    ),
    Tool(
        "agent_prompt",
        "Send an agent's session its next prompt (the run_id agent_start answered): needs_input again with the "
        "agent's reply to it, or needs_approval when it asks before using a tool.",
        _obj({"run_id": {"type": "string"}, "prompt": {"type": "string"}}, ["run_id", "prompt"]),
        agent_prompt,
    ),
    Tool(
        "agent_stop",
        "End an agent's session: the agent is stopped and the run answers done, with the files it made or changed "
        "in its working folder.",
        RUN,
        agent_stop,
    ),
    *GRAPH_TOOLS,
    *ADA_TOOLS,
    *CONNECTION_TOOLS,
)
BY_NAME = {t.name: t for t in TOOLS}


def listed(tool: Tool, research: bool = False) -> dict[str, Any]:
    shown: dict[str, Any] = {
        "name": tool.name,
        "title": tool.name.replace("_", " ").capitalize(),
        "description": tool.description,
        "inputSchema": tool.schema,
        "annotations": {"readOnlyHint": tool.read_only, "openWorldHint": False},
    }
    if research and tool.name == "program_call":
        properties = tool.schema["properties"] | {"model": {"type": "string", "enum": ["on", "off"]}}
        shown["inputSchema"] = tool.schema | {"properties": properties}
    if tool.panel is not None:  # a client without panels ignores it
        shown["_meta"] = {"ui": {"resourceUri": tool.panel}}
    return shown


def shown(s: Services) -> dict[str, applets.Applet]:
    """The applets this caller may be shown (rrotord/applets.py), by their tool's name: listed after rrotor's own
    tools, and read as resources beside its panels."""
    return applets.listed(s.programs, s.catalogue, viewer_roles(current().actor))


async def applet_call(s: Services, applet: applets.Applet, args: dict[str, Any]) -> dict[str, Any]:
    """An applet's tool called: a function's run (its first Result), or what an app is, for its page to show."""
    if applet.function is not None:
        asked = {"program": applet.program, "function": applet.function, "inputs": args}
        return await ops.call(s, {**asked, "version": applet.version.version})
    app = applet.version.manifest.app
    assert app is not None  # noqa: S101  (an applet with no function is an app's page)
    return {
        "app": applet.program,
        "title": app.title,
        "type": app.type,
        "version": applet.version.version,
        "functions": app.functions,
        "url": f"{s.config.address}/apps/{applet.program}/",
    }


def read_resource(s: Services, params: dict[str, Any]) -> dict[str, Any]:
    uri = params.get("uri")
    if uri in panel.PAGES:
        return {"contents": [panel.contents(uri)]}
    applet = next((a for a in shown(s).values() if a.uri == uri), None)
    if applet is None:
        raise RpcError(INVALID_PARAMS, f"There is no resource {uri!r}.")
    return {"contents": [applet.contents()]}


def server_info() -> dict[str, str]:
    return {"name": "rrotor", "title": "Glyphh runtime", "version": VERSION}


def read(raw: bytes) -> tuple[dict[str, Any], str]:
    """One JSON-RPC message and the revision it speaks (MODERN when its _meta says so, else the oldest legacy)."""
    try:
        msg = json.loads(raw)
    except ValueError as err:
        raise RpcError(PARSE_ERROR, "The body is not JSON.", 400) from err
    ok = isinstance(msg, dict) and msg.get("jsonrpc") == "2.0" and isinstance(msg.get("method"), str)
    if not ok or not isinstance(msg.get("params", {}), dict):
        raise RpcError(INVALID_REQUEST, "One JSON-RPC 2.0 request or notification per POST.", 400)
    if "id" in msg and (isinstance(msg["id"], bool) or not isinstance(msg["id"], str | int)):
        raise RpcError(INVALID_REQUEST, "A request's id is a string or an integer.", 400)
    meta = msg.get("params", {}).get("_meta")
    version = meta.get(VERSION_META) if isinstance(meta, dict) else None
    return msg, MODERN if version == MODERN else LEGACY[-1]


async def tool_call(s: Services, params: dict[str, Any]) -> dict[str, Any]:
    name = str(params.get("name", ""))
    tool = BY_NAME.get(name)
    applet = shown(s).get(name) if tool is None else None
    if tool is None and applet is None:
        raise RpcError(INVALID_PARAMS, f"There is no tool {params.get('name')!r}.")
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        raise RpcError(INVALID_PARAMS, "arguments is an object.")
    try:
        data = await (applet_call(s, applet, args) if applet is not None else BY_NAME[name].handler(s, args))
    except RrotorError as err:
        body = err.to_json()
        return {"content": [{"type": "text", "text": err.message}], "structuredContent": body, "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data, "isError": False}


async def handle(s: Services, msg: dict[str, Any], version: str) -> dict[str, Any]:
    params = msg.get("params", {})
    match msg["method"]:
        case "initialize":
            if version == MODERN:
                raise RpcError(METHOD_NOT_FOUND, "initialize is not part of MCP 2026-07-28: use server/discover.", 404)
            asked = params.get("protocolVersion")
            return {
                "protocolVersion": asked if asked in LEGACY else LEGACY[0],
                "capabilities": CAPABILITIES,
                "serverInfo": server_info(),
                "instructions": INSTRUCTIONS,
            }
        case "ping":
            return {}
        case "server/discover":
            return {"supportedVersions": [MODERN, *LEGACY], "capabilities": CAPABILITIES, "instructions": INSTRUCTIONS}
        case "tools/list":
            return {"tools": [*(listed(t, s.config.research) for t in TOOLS), *(a.listed() for a in shown(s).values())]}
        case "tools/call":
            return await tool_call(s, params)
        case "resources/list":
            return {"resources": [*panel.RESOURCES, *(a.resource() for a in shown(s).values())]}
        case "resources/templates/list":
            return {"resourceTemplates": []}
        case "resources/read":
            return read_resource(s, params)
    raise RpcError(METHOD_NOT_FOUND, f"There is no method {msg['method']!r}.", 404 if version == MODERN else 200)


def failure(err: RpcError, rpc_id: Any = None) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "error": {"code": err.code, "message": err.message}}
    if rpc_id is not None:
        body["id"] = rpc_id
    return body


def route(s: Services) -> Callable[[web.Request], Awaitable[web.StreamResponse]]:
    async def mcp(request: web.Request) -> web.StreamResponse:
        try:
            msg, version = read(await request.read())
        except RpcError as err:
            return web.json_response(failure(err), status=err.status)
        if "id" not in msg:
            return web.Response(status=202)
        try:
            result = await handle(s, msg, version)
        except RpcError as err:
            return web.json_response(failure(err, msg["id"]), status=err.status)
        if version == MODERN:
            result = {
                **result,
                **(NO_CACHE if msg["method"] in CACHEABLE else {}),
                "resultType": "complete",
                "_meta": {"io.modelcontextprotocol/serverInfo": server_info()},
            }
        return web.json_response({"jsonrpc": "2.0", "id": msg["id"], "result": result})

    return mcp

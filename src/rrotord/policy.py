"""The data catalog and the access plan: what data this rrotor holds, and who may touch it, when
(docs/concepts/data-catalog.md, docs/concepts/access-control.md).

**One graph** (docs/specs/semantic-pipelines.md, D2): the catalog's datasets are nodes of the rrotor's graph, of
type `dataset` (keyed by the dataset's name), beside a node `program/<name>` for each program with an active version,
its contract in its props and its edges `produces` and `consumes` to the datasets its contract names. rrotor writes
them all, as `rrotor`; the graph refuses them to anyone else (rrotord/graph.py, `reserved`). A dataset a contract
names before it is made is an empty node, filled when it is registered, and emptied again, not deleted, while an
edge still reaches it. The access plan alone is kept in a store of its own, `/data/catalog/graph/graph.sqlite3`,
where an earlier release kept the datasets too: they are copied into the graph once, at the first start
(`migrate`), and left there, read by nothing, for one release.

**The data catalog** is one registry of every dataset here, a node of type `dataset` each: a program's DuckDB
tables (`duck:<program>/<table>`), its files
(`file:<program>/files/<path>`, `file:<program>/data/<path>`) and its SQLite database (`sqlite:<program>`), the
graph's node types (`graph:<type>`) and the Ada models (`ada:<model>`). An entry says its kind, its owner (the
program whose it is), its columns where rrotor can read them, a description, tags and a **classification** (0 to 1:
the clearance reading it takes), when it was made and changed, who last touched it, and its `version`,
`published_at` and `quality` (0, null and null until publication is built). rrotor registers an entry
when the data is made; an operator describes and labels it. It is not the apps' catalogue (rrotord/catalogue.py).

**The access plan** is the one policy every data access passes through, before the access: a list of **grants**,
kept as the node `access_plan/current` (each earlier version beside it), changed only through here (an audit event
each time). A grant is

    {id, to, action, on, columns?, when?, clearance?}

- `to`, a principal: `program:<name>`, `agent:<name>` (an agent a program calls, and asks on behalf of),
  `person:<subject>`, `role:<role>`, `key:<its first 12 hex>`, `operator` (the local token) or `*`.
- `action`: `read` or `write`.
- `on`, the datasets: `{dataset}` by its name, or any of `{kind, owner, tag}` together.
- `columns`: the columns granted (a read through rrotor's DuckDB shows these alone); none named: all of them.
- `when`: a condition in the rules' own language (rrotord/reason.py), over `hour`, `minute`, `time` (hhmm),
  `weekday` (0 Monday to 6), `day`, `month`, `year`, `date` (yyyymmdd), all UTC, `clearance` and
  `classification`: the grant holds when the moment's facts prove it.
- `clearance`: the highest classification this grant reaches (0 when not said: unclassified data alone).

A decision, in order: a **program is its own data's owner** and reads and writes it (rule `owner`); else the first
grant that names the principal, the action and the dataset and whose `when` is proved decides (the rule is its
`id`), if the dataset's classification is within both the grant's clearance and the clearance the principal acts
with; else the plan's **default** for the dataset's kind (`deny` for a program's own stores: duck, file, sqlite;
`allow` for the stores every program shared before there was a plan: graph, ada; an operator sets either); else it
is refused, `E_ACCESS_DENIED`, naming the rule that decided: `default-deny`, `classification`, or the grant whose
`when` did not hold. `check` answers the same for any principal, dataset and moment without touching the data."""

from __future__ import annotations

import datetime as dt
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from rrotord import reason as reasons
from rrotord.errors import BadRequest, Forbidden, NotFound, RrotorError
from rrotord.graph import DATASET, LIMIT_MAX, PROGRAM, PUBLICATION, Graph
from rrotord.graph import TEXT_MAX as NODE_TEXT_MAX
from rrotord.manifest import APP_SLUG, NAME, seconds_of

if TYPE_CHECKING:
    from rrotord.programs import Programs, Version

PLAN, MOVED = "access_plan", "migration"  # the access plan's store: the plan, and the mark of the datasets' move
LINKS = ("produces", "consumes")  # a program's edges to the datasets its contract names
CALLS = "calls"  # a program's edge to each program a function of it calls (ctx.call)
UNPUBLISHED: dict[str, Any] = {
    "version": 0,
    "published_at": None,
    "quality": None,
}  # a dataset's until its first publication: its publications' count, the last one's moment and verdict
LINEAGE_DEPTH, LINEAGE_MAX, LINEAGE_PUBLICATIONS = 3, 10, 5  # a lineage's default and most steps; publications shown
KINDS = ("duck", "file", "sqlite", "graph", "ada")
OWNED = KINDS[:3]  # a program's own stores: the owner is in the dataset's name
DEFAULTS = {"duck": "deny", "file": "deny", "sqlite": "deny", "graph": "allow", "ada": "allow"}
ACTIONS = ("read", "write")  # on a dataset; a program's call of another is its own action, CALL
CALL = "call"
USE = "use"  # a person's, a role's or a key's use of the rrotor, an app, a program or a connection
USES = ("rrotor", "app", "program", "connection")
CONNECTED = f"{NAME}|{APP_SLUG}"  # a connection by its name here, or a managed one by its app's slug
SIGN_IN = ("open", "required")  # required: no visitor nobody signed in, a public app's included
GRANTS_MAX, COLUMNS_MAX, TAGS_MAX, TEXT_MAX = 500, 500, 32, 2000
WHEN = {  # the facts of a moment a grant's `when` may name
    "hour": "int",
    "minute": "int",
    "time": "int",
    "weekday": "int",
    "day": "int",
    "month": "int",
    "year": "int",
    "date": "int",
    "clearance": "real",
    "classification": "real",
}
# how each kind is read: the engines trusted to keep a grant, and who may read it raw
PATHS = {
    "duck": (["rrotor's DuckDB (ctx.duck, duck_query)"], "its owner alone, through ctx.duck"),
    "file": (["rrotor's DuckDB (ctx.duck, duck_query)"], "its owner alone (ctx.files, its sandbox)"),
    "sqlite": ([], "its owner alone (ctx.db)"),
    "graph": (["the graph (ctx.graph, graph_* tools)"], "nobody: the graph is rrotor's"),
    "ada": (["Ada (ctx.ada, the models' API)"], "nobody: a model's store is rrotor's"),
}


def refused(message: str, code: str = "E_ACCESS") -> BadRequest:
    return BadRequest(message, code=code, status=422)


@dataclass(frozen=True, slots=True)
class Principal:
    """Who an access is for: set by rrotor from the run or the request, never by what was asked."""

    kind: str  # program, agent, person, key, operator, rrotor, public
    name: str = ""
    clearance: float = 1.0
    roles: frozenset[str] = frozenset()
    via: str = ""  # an agent's: the program that asks on its behalf

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.name}" if self.name else self.kind

    def named(self, to: str) -> bool:
        """Whether a grant's `to` names this principal."""
        return to in ("*", self.id) or (to.startswith("role:") and to[5:].lower() in self.roles)


def caller(actor: dict[str, Any]) -> Principal:
    """The principal a request's actor is (rrotord/audit.py)."""
    kind = actor.get("type")
    if kind == "sign-in":
        named = [actor.get("role"), *(actor.get("groups") or [])]  # as an app's `roles` is matched (introspect.py)
        roles = frozenset(str(r).lower() for r in named if r)
        return Principal("person", str(actor.get("sub") or ""), roles=roles)
    if kind == "key":
        return Principal("key", str(actor.get("key_sha256") or "")[:12])
    if kind == "public":  # a visitor of a public app, nobody signed in: never the rrotor's own
        return Principal("public")
    return Principal("operator" if kind == "local" else "rrotor")


def asked(a: dict[str, Any]) -> Principal:
    """The principal a `check` asks about: `principal` (as a grant's `to` names one), with the `clearance` it acts
    with (1 when not said) and, a person's, their `roles`."""
    named, roles = a.get("principal"), a.get("roles") or []
    kind, _, name = named.partition(":") if isinstance(named, str) else ("", "", "")
    lone = kind in ("operator", "rrotor") and not name
    if not (lone or (kind in ("program", "agent", "person", "key") and name)) or a.get("action") not in ACTIONS:
        raise refused(
            "Send {principal, action, dataset, at?, clearance?, roles?}: a principal is program:<name>, "
            "agent:<name>, person:<subject>, key:<id> or operator; an action is read or write."
        )
    if not isinstance(a.get("dataset"), str):
        raise refused("dataset is a dataset's name in the catalog.")
    clearance = level(a.get("clearance", 1), "clearance")
    return Principal(kind, name, clearance, frozenset(r.lower() for r in words(roles, "roles", TAGS_MAX)))


def at(value: Any) -> dt.datetime | None:
    """The moment a `check` asks about (ISO 8601; no zone said: UTC); none: now."""
    if value is None:
        return None
    try:
        found = dt.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise refused("at is a moment, as ISO 8601 writes it (2026-12-02T10:30:00Z).") from None
    return found if found.tzinfo is not None else found.replace(tzinfo=dt.UTC)


def dataset(kind: str, owner: str = "", name: str = "") -> str:
    """A dataset's name in the catalog."""
    return f"{kind}:{'/'.join(part for part in (owner, name) if part)}"


def moment(at: dt.datetime, clearance: float, classification: float) -> dict[str, Any]:
    at = at.astimezone(dt.UTC)
    return {
        "hour": at.hour,
        "minute": at.minute,
        "time": at.hour * 100 + at.minute,
        "weekday": at.weekday(),
        "day": at.day,
        "month": at.month,
        "year": at.year,
        "date": at.year * 10000 + at.month * 100 + at.day,
        "clearance": clearance,
        "classification": classification,
    }


def level(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1:
        raise refused(f"{what} is a number from 0 to 1.")
    return float(value)


def words(value: Any, what: str, most: int) -> list[str]:
    if not isinstance(value, list) or len(value) > most or not all(isinstance(v, str) and v for v in value):
        raise refused(f"{what} is a list of at most {most} names.")
    return list(dict.fromkeys(value))


def grant(given: Any, at: int) -> dict[str, Any]:
    """One grant of a plan, checked."""
    where = f"grants[{at}]"
    if not isinstance(given, dict) or set(given) - {"id", "to", "action", "on", "columns", "when", "clearance", "note"}:
        raise refused(f"{where} is {{id, to, action, on, columns?, when?, clearance?, note?}}.")
    name, to, on = given.get("id"), given.get("to"), given.get("on")
    if not isinstance(name, str) or not name or len(name) > 64 or name in ("owner", "default-deny", "classification"):
        raise refused(f"{where}.id is the grant's own name, at most 64 characters.")
    kinds = ("program:", "agent:", "person:", "role:", "key:")
    if not isinstance(to, str) or not (to in ("*", "operator") or (to.startswith(kinds) and to.split(":", 1)[1])):
        raise refused(f"{where}.to is program:, agent:, person:, role: or key: and a name, operator or *.")
    if given.get("action") == CALL:
        return call_grant(given, where, name, to, on)
    if given.get("action") == USE:
        return use_grant(given, where, name, to, on)
    if given.get("action") not in ACTIONS:
        raise refused(f"{where}.action is read, write, call or use.")
    if not isinstance(on, dict) or not on or set(on) - {"dataset", "kind", "owner", "tag"}:
        raise refused(f"{where}.on names the datasets: {{dataset}}, or any of {{kind, owner, tag}}.")
    if not all(isinstance(v, str) and v for v in on.values()) or on.get("kind", KINDS[0]) not in KINDS:
        raise refused(f"{where}.on names each by its text; a kind is one of {', '.join(KINDS)}.")
    out: dict[str, Any] = {"id": name, "to": to, "action": given["action"], "on": dict(on)}
    if given.get("columns") is not None:
        out["columns"] = words(given["columns"], f"{where}.columns", COLUMNS_MAX)
    return finished(out, given, where)


def finished(out: dict[str, Any], given: dict[str, Any], where: str) -> dict[str, Any]:
    """A grant's `when`, `clearance` and `note`, checked."""
    if given.get("when") is not None:
        try:
            reasons.check(WHEN, [], moment(dt.datetime.now(dt.UTC), 0.0, 0.0), given["when"])
        except RrotorError as err:
            raise refused(f"{where}.when does not read: {err.message}") from None
        out["when"] = given["when"]
    out["clearance"] = level(given.get("clearance", 0), f"{where}.clearance")
    if given.get("note") is not None:
        out["note"] = str(given["note"])[:TEXT_MAX]
    return out


def call_grant(given: dict[str, Any], where: str, name: str, to: str, on: Any) -> dict[str, Any]:
    """A grant of `call` (docs/concepts/access-control.md, calls): `to` a program (or a role, or *), `on` the program
    it may call, `{program, function?}` (no function: any of its functions); no columns."""
    if not to.startswith("program:") and to != "*":
        raise refused(f"{where}.to: a call is a program's, so a grant of call is to program:<name> or *.")
    if not isinstance(on, dict) or "program" not in on or set(on) - {"program", "function"}:
        raise refused(f"{where}.on names what may be called: {{program, function?}}.")
    if not all(isinstance(v, str) and re.match(NAME, v) for v in on.values()):
        raise refused(f"{where}.on names a program and a function by their names.")
    if given.get("columns") is not None:
        raise refused(f"{where}.columns are a read's: a call has none.")
    return finished({"id": name, "to": to, "action": CALL, "on": dict(on)}, given, where)


def use_grant(given: dict[str, Any], where: str, name: str, to: str, on: Any) -> dict[str, Any]:
    """A grant of `use` (docs/concepts/access-control.md, use): `to` a person, a role, a key or *, `on` one thing it
    may use: `{rrotor: "*"}` (the rrotor at all), `{app}`, `{program, function?}` or `{connection}`, each by its name
    or `*` (any); no columns."""
    if not to.startswith(("person:", "role:", "key:")) and to != "*":
        raise refused(f"{where}.to: a use is a person's, a role's or a key's: person:, role:, key: or *.")
    things = [k for k in USES if k in on] if isinstance(on, dict) else []
    extra = set(on) - {*USES, "function"} if isinstance(on, dict) else set()
    if len(things) != 1 or extra or ("function" in on and things != ["program"]):
        raise refused(
            f'{where}.on names one thing used: {{rrotor: "*"}}, {{app}}, {{program, function?}} or {{connection}}.'
        )
    named = {k: NAME if k != "connection" else CONNECTED for k in on}  # a managed connection by its app's slug too
    if (
        not all(isinstance(v, str) and (v == "*" or re.match(named[k], v)) for k, v in on.items())
        or on.get("rrotor", "*") != "*"
    ):
        raise refused(f'{where}.on names it by its name or *; the rrotor is {{rrotor: "*"}}.')
    if given.get("columns") is not None:
        raise refused(f"{where}.columns are a read's: a use has none.")
    return finished({"id": name, "to": to, "action": USE, "on": dict(on)}, given, where)


class Policy:
    def __init__(self, store: Graph, now: Callable[[], dt.datetime] | None = None, graph: Graph | None = None) -> None:
        self.store = store  # the access plan's own
        self.graph = graph or store  # the rrotor's graph: the datasets and the programs (with no graph: the store)
        self.now = now or (lambda: dt.datetime.now(dt.UTC))
        self._lock = threading.Lock()
        self._plan: dict[str, Any] | None = None
        self._org: dict[str, Any] | None = None  # the org's roles (`org_plan`)
        self._known: dict[str, dict[str, Any]] = {}  # the entries read or written here, by name
        self._touched: dict[str, tuple[str, str]] = {}  # each entry's last access as last written: (minute, by)
        self._programs: Programs | None = None  # the programs it follows (`follow`): what their manifests say

    def _stamp(self) -> str:
        return self.now().astimezone(dt.UTC).isoformat(timespec="seconds")

    # the catalog

    def _put(self, name: str, props: dict[str, Any]) -> dict[str, Any]:
        text = " ".join([props.get("description", ""), *(c["name"] for c in props.get("columns", [])), *props["tags"]])
        node = {"type": DATASET, "key": name, "title": name, "props": props, "text": text}
        self.graph.upsert([node], source="rrotor")
        self._known[name] = props
        return props

    def _held(self, name: str) -> dict[str, Any] | None:
        """A dataset's entry; None for one not registered (not in the graph, or only named by a contract)."""
        if name not in self._known:
            try:
                props = self.graph.node(DATASET, name)["props"]
            except NotFound:
                return None
            if "kind" not in props:
                return None
            self._known[name] = props
        return self._known[name]

    def migrate(self) -> int:
        """Once, at the first start of this release: the datasets an earlier release kept in the access plan's store
        copied into the graph (each with what publication will fill), unless the graph has one of that name. They
        are left in the store, read by nothing, for one release. Answers how many were copied."""
        if self.store is self.graph:
            return 0
        try:
            self.store.node(MOVED, DATASET)
            return 0
        except NotFound:
            pass
        moved, offset = 0, 0
        with self._lock:
            while page := self.store.nodes(DATASET, None, LIMIT_MAX, offset)["nodes"]:
                offset += len(page)
                for node in page:
                    if self._held(node["key"]) is None:
                        self._put(node["key"], {**UNPUBLISHED, **node["props"]})
                        moved += 1
            mark = {"type": MOVED, "key": DATASET, "props": {"at": self._stamp(), "moved": moved}}
            self.store.upsert([mark], source="rrotor")
        return moved

    def known(self, name: str) -> bool:
        with self._lock:
            return self._held(name) is not None

    def register(self, name: str, owner: str = "", columns: list[dict[str, str]] | None = None) -> dict[str, Any]:
        """A dataset made or changed: in the catalog from now, its columns as they are now; what an operator said
        of it stays."""
        with self._lock:
            held, at = self._held(name), self._stamp()
            if held is not None and (columns is None or columns == held.get("columns")):
                return held
            props = {**self._fresh(name, owner, at), **(held or {}), "updated_at": at}
            if columns is not None:
                props["columns"] = columns[:COLUMNS_MAX]
            return self._put(name, props)

    @staticmethod
    def _fresh(name: str, owner: str, at: str) -> dict[str, Any]:
        """A dataset's entry as it is first registered."""
        return {
            "kind": name.split(":", 1)[0],
            "owner": owner,
            "description": "",
            "classification": 0.0,
            "tags": [],
            **UNPUBLISHED,
            "created_at": at,
        }

    def published(self, program: str, done: dict[str, Any]) -> None:
        """A publication of a program's table (rrotord/publication.py, a row of its journal) held by the graph and
        the catalog, the same however often it is applied: the node `publication/<program>/<seq>` with the row in
        its props; and, for one not refused, the dataset's `version`, `published_at`, `quality` (its verdict:
        passed or quarantined) and columns, the edges `produces` from the publication and from the program to the
        dataset, and `derives_from` from the dataset to each of its inputs (docs/specs/semantic-pipelines.md, D3,
        D6)."""
        name = dataset("duck", program, done["table"])
        here = {"type": PUBLICATION, "key": f"{program}/{done['seq']}"}
        target = {"type": DATASET, "key": name}
        props = {**{k: v for k, v in done.items() if k != "repeated"}, "dataset": name, "program": program}
        title = f"{name} v{done['version']}: {done['verdict']}"
        edges: list[dict[str, Any]] = []
        accepted = done["verdict"] != "refused"
        if accepted:
            edges += [
                {"from": here, "rel": "produces", "to": target},
                {
                    "from": {"type": PROGRAM, "key": program},
                    "rel": "produces",
                    "to": target,
                    "props": {"published": True},
                },
            ]
            edges += [
                {
                    "from": target,
                    "rel": "derives_from",
                    "to": {"type": DATASET, "key": one["dataset"]},
                    "props": {"publication": here["key"], "version": one["version"]},
                }
                for one in done["inputs"]
            ]
        with self._lock:
            held = self._held(name)
            if accepted and (held is None or held.get("version", 0) <= done["version"]):
                columns = [{"name": c, "type": t} for c, t in done["columns"].items()]
                self._put(
                    name,
                    {
                        **self._fresh(name, program, done["at"]),
                        **(held or {}),
                        "version": done["version"],
                        "published_at": done["at"],
                        "quality": done["verdict"],
                        "columns": [*columns, {"name": "_deleted_at", "type": "TIMESTAMP WITH TIME ZONE"}],
                        "updated_at": self._stamp(),
                    },
                )
            self.graph.upsert([{**here, "title": title, "props": props}], edges, source="rrotor")

    def lineage(self, name: Any, direction: Any = None, depth: Any = None) -> dict[str, Any]:
        """Where a dataset comes from (`up`) or what comes of it (`down`), `depth` datasets away (3, at most 10):
        `up`, the datasets it `derives_from` and the programs that `produce` it, with the datasets those `consume`;
        `down`, the datasets that derive from it and the programs that consume it, with what those produce. Each
        dataset with its version, freshness, quality and its last publications. What it answers is metadata, for
        discovery: no row of any dataset, and no grant (docs/specs/semantic-pipelines.md, D12)."""
        if direction not in (None, "up", "down"):
            raise BadRequest("direction is up or down.", code="E_INPUTS")
        if isinstance(depth, str) and depth.isdigit():
            depth = int(depth)
        if depth is not None and (
            isinstance(depth, bool) or not isinstance(depth, int) or not 0 < depth <= LINEAGE_MAX
        ):
            raise BadRequest(f"depth is a whole number from 1 to {LINEAGE_MAX}.", code="E_INPUTS")
        up, depth = direction != "down", depth or LINEAGE_DEPTH
        try:
            self.graph.node(DATASET, name)
        except NotFound:
            raise NotFound(f"The catalog has no dataset {name!r}.", code="E_DATASET_MISSING") from None
        datasets: dict[str, int] = {name: 0}
        programs: dict[str, int] = {}
        edges: dict[tuple[str, str, str, str, str], None] = {}
        frontier = [name]
        # up: what it derives_from, and the programs that produce it and what they consume; down: what derives from
        # it, and the programs that consume it and what they produce (a program's edges point at its datasets)
        derived, linked, fed = ("out", "produces", "consumes") if up else ("in", "consumes", "produces")
        for step in range(1, depth + 1):
            found: list[str] = []
            for key in frontier:
                node = self.graph.node(DATASET, key)
                for other in node[derived]:
                    if other["rel"] == "derives_from" and other["type"] == DATASET:
                        ends = (key, other["key"]) if up else (other["key"], key)
                        edges[(DATASET, ends[0], "derives_from", DATASET, ends[1])] = None
                        found.append(other["key"])
                for other in node["in"]:
                    if other["rel"] != linked or other["type"] != PROGRAM:
                        continue
                    edges[(PROGRAM, other["key"], other["rel"], DATASET, key)] = None
                    programs.setdefault(other["key"], step)
                    for then in self.graph.node(PROGRAM, other["key"])["out"]:
                        if then["rel"] == fed and then["type"] == DATASET:
                            edges[(PROGRAM, other["key"], fed, DATASET, then["key"])] = None
                            found.append(then["key"])
            frontier = [key for key in dict.fromkeys(found) if key not in datasets]
            datasets.update(dict.fromkeys(frontier, step))
        nodes = [self._lineage_dataset(key, at) for key, at in datasets.items()]
        nodes += [self._lineage_program(key, at) for key, at in programs.items()]
        shown = [{"from": {"type": a, "key": b}, "rel": r, "to": {"type": c, "key": d}} for a, b, r, c, d in edges]
        return {"dataset": name, "direction": "up" if up else "down", "depth": depth, "nodes": nodes, "edges": shown}

    def _lineage_dataset(self, key: str, distance: int) -> dict[str, Any]:
        props = self.graph.node(DATASET, key)["props"]
        found = self.graph.nodes(PUBLICATION, {"dataset": key}, LINEAGE_PUBLICATIONS)["nodes"]
        said = ("seq", "version", "verdict", "rows_in", "merged", "quarantined", "deleted", "inputs", "run", "at")
        return {
            "type": DATASET,
            "key": key,
            "distance": distance,
            **{k: props.get(k) for k in ("kind", "owner", "classification", "version", "published_at", "quality")},
            "publications": [{"key": n["key"], **{k: n["props"].get(k) for k in said}} for n in found],
        }

    def _lineage_program(self, key: str, distance: int) -> dict[str, Any]:
        contract = self.graph.node(PROGRAM, key)["props"].get("contract") or {}
        return {
            "type": PROGRAM,
            "key": key,
            "distance": distance,
            "classifications": contract.get("classifications", []),
        }

    def forget(self, name: str) -> bool:
        """A dataset gone with its data: out of the catalog. Its node goes too, unless a program's contract still
        names it (an edge reaches it): then it is left empty, as a contract's dataset not made yet is."""
        with self._lock:
            self._known.pop(name, None)
            self._touched.pop(name, None)
            try:
                node = self.graph.node(DATASET, name)
            except NotFound:
                return False
            if node["in_total"] or node["out_total"]:
                self.graph.upsert(
                    [{"type": DATASET, "key": name, "title": "", "props": {}, "text": ""}], source="rrotor"
                )
            else:
                self.graph.delete([{"type": DATASET, "key": name}])
            return "kind" in node["props"]

    def forget_owned(self, owner: str) -> int:
        """Every dataset of a program's own, gone with the program."""
        names = [e["name"] for e in self.entries(owner=owner) if e["kind"] in OWNED]
        return sum(self.forget(name) for name in names)

    def touch(self, name: str, by: str, action: str) -> None:
        """An access that went through, noted on the entry: at most once a minute for the same principal."""
        with self._lock:
            held, at = self._held(name), self._stamp()
            if held is None or self._touched.get(name) == (at[:16], by):
                return
            self._touched[name] = (at[:16], by)
            self._put(name, {**held, "last_access": {"at": at, "by": by, "action": action}})

    def shown(self, name: str, props: dict[str, Any]) -> dict[str, Any]:
        engines, raw = PATHS[props["kind"]]
        said = {"name": name, **props, "fresh": self.fresh(name, props.get("published_at"))}
        return {**said, "trusted_engines": engines, "raw_access": raw}

    def freshness(self, name: str) -> str | None:
        """A dataset's `freshness` (an ISO 8601 duration), as the active version of the program that keeps it says
        in its `datasets`; None for one that says none, or a dataset that is not a program's DuckDB table."""
        if self._programs is None or not name.startswith("duck:"):
            return None
        owner, _, table = name[5:].partition("/")
        active = self._programs.active(owner)
        spec = active.manifest.datasets.get(table) if active is not None else None
        return spec.freshness if spec is not None else None

    def fresh(self, name: str, published_at: Any) -> bool | None:
        """Whether a dataset is as fresh as its `freshness` says (docs/concepts/data-catalog.md, freshness): its last
        publication within that long of now (never published: false); None when it says no freshness."""
        freshness = self.freshness(name)
        if freshness is None:
            return None
        if not isinstance(published_at, str):
            return False
        age = (self.now() - dt.datetime.fromisoformat(published_at)).total_seconds()
        return age <= seconds_of(freshness)

    def entry(self, name: Any) -> dict[str, Any]:
        """One entry, whole; 404 `E_DATASET_MISSING`."""
        held = self._held(name) if isinstance(name, str) else None
        if held is None:
            raise NotFound(f"The catalog has no dataset {name!r}.", code="E_DATASET_MISSING")
        return self.shown(name, held)

    def entries(self, kind: Any = None, owner: Any = None, tag: Any = None, query: Any = None) -> list[dict[str, Any]]:
        """The catalog's entries, by name: those of a kind, an owner or a tag, or whose words answer `query`."""
        if query:
            found = self.graph.search(query, [DATASET], 50)["hits"]  # the most a search answers
        else:
            found, offset = [], 0
            while page := self.graph.nodes(DATASET, None, LIMIT_MAX, offset)["nodes"]:
                found, offset = found + page, offset + len(page)
        out = [self.shown(n["key"], n["props"]) for n in found if "kind" in n["props"]]
        return sorted(
            (
                e
                for e in out
                if kind in (None, e["kind"]) and owner in (None, e["owner"]) and (tag is None or tag in e["tags"])
            ),
            key=lambda e: str(e["name"]),
        )

    def describe(self, name: Any, a: dict[str, Any]) -> dict[str, Any]:
        """What an operator says of a dataset: its `description`, `tags`, `classification` and `owner`."""
        with self._lock:
            held = self._held(name) if isinstance(name, str) else None
            if held is None:
                raise NotFound(f"The catalog has no dataset {name!r}.", code="E_DATASET_MISSING")
            props = dict(held)
            if a.get("description") is not None:
                props["description"] = str(a["description"])[:TEXT_MAX]
            if a.get("tags") is not None:
                props["tags"] = words(a["tags"], "tags", TAGS_MAX)
            if a.get("classification") is not None:
                props["classification"] = level(a["classification"], "classification")
            if a.get("owner") is not None:
                props["owner"] = str(a["owner"])
            return self.shown(name, self._put(name, {**props, "updated_at": self._stamp()}))

    def find(
        self, query: Any = None, kind: Any = None, owner: Any = None, tag: Any = None, classification: Any = None
    ) -> list[dict[str, Any]]:
        """Discovery (docs/specs/semantic-pipelines.md, D12): the entries `entries` answers, those classified at most
        `classification` alone when it is said, each with the programs whose contracts say they produce it and
        consume it. What is found is described, never granted: its data stays behind the access plan."""
        ceiling = None if classification is None else level(classification, "classification")
        found = []
        for entry in self.entries(kind, owner, tag, query):
            if ceiling is not None and entry["classification"] > ceiling:
                continue
            linked = self.graph.node(DATASET, entry["name"])["in"]
            for rel, said in (("produces", "produced_by"), ("consumes", "consumed_by")):
                entry[said] = sorted(n["key"] for n in linked if n["rel"] == rel and n["type"] == PROGRAM)
            found.append(entry)
        return found

    # the programs: rrotor's own node of each, with its contract (docs/concepts/graph.md)

    def follow(self, programs: Programs) -> None:
        """Each program's node kept as its versions change: written when a version is made active, gone with its last
        version; and written now for each program with an active version (an earlier release wrote none)."""

        def changed(kind: str, found: Version) -> None:
            if kind == "activate":
                self.put_program(found)
            elif not programs.versions(found.program):
                self.drop_program(found.program)

        self._programs = programs
        programs.watchers.append(changed)
        for name in programs.names():
            active = programs.active(name)
            if active is not None:
                self.put_program(active)

    def _linked(self, name: str, published: bool = False) -> list[str]:
        """The datasets a program's node has an edge to (what its contract named when it was written); `published`,
        those of its `produces` edges a publication wrote."""
        try:
            out = self.graph.node(PROGRAM, name)["out"]
        except NotFound:
            return []
        if published:
            return [n["key"] for n in out if n["rel"] == "produces" and n["edge"].get("published")]
        return [n["key"] for n in out if n["rel"] in LINKS and n["type"] == DATASET]

    def put_program(self, version: Version) -> None:
        """A program's node, `program/<name>`, as its active version says: its kind, description, version, functions,
        datasets and contract in its props, its words (description, purpose, classifications, functions) in its
        text, and an edge `produces` or `consumes` to each dataset its contract names (those it named before and
        names no longer are gone, and an empty dataset node left with no edge with them)."""
        name, said = version.program, version.manifest
        contract = said.contract
        props = {
            "kind": said.kind,
            "description": said.description[:TEXT_MAX],
            "version": version.version,
            "functions": sorted(said.functions),
            "datasets": sorted(said.datasets),
            "contract": version.contract(),
        }
        words = [said.description]
        if contract is not None:
            words += [contract.purpose, " ".join(contract.classifications)]
        words += [f"{function}: {f.description}" for function, f in said.functions.items()]
        node = {"type": PROGRAM, "key": name, "title": name, "props": props, "text": "\n\n".join(words)[:NODE_TEXT_MAX]}
        here = {"type": PROGRAM, "key": name}
        edges: list[dict[str, Any]] = [
            {"from": here, "rel": rel, "to": {"type": DATASET, "key": dataset}}
            for rel, datasets in zip(
                LINKS, (contract.produces, contract.consumes) if contract else ([], []), strict=True
            )
            for dataset in datasets
        ]
        published = self._linked(name, published=True)  # what it published it produces, whatever its contract says
        edges = [e for e in edges if e["rel"] != "produces" or e["to"]["key"] not in published]
        edges += [
            {"from": here, "rel": "produces", "to": {"type": DATASET, "key": key}, "props": {"published": True}}
            for key in published
        ]
        # an edge `calls` to each program a function of it calls (docs/concepts/runs.md, calls), with the functions
        callees: dict[str, list[str]] = {}
        for function in said.functions.values():
            for callee in function.calls:
                program, _, called = callee.partition(".")
                if not called:  # `*` and `@<classification>` name no program: what they reach is each run's
                    continue
                callees.setdefault(program, []).append(called)
        edges += [
            {"from": here, "rel": CALLS, "to": {"type": PROGRAM, "key": key}, "props": {"functions": sorted(set(fns))}}
            for key, fns in sorted(callees.items())
        ]
        before, called_before = self._linked(name), self._called(name)
        self.graph.rewire(node, edges, (*LINKS, CALLS), "rrotor")
        self.graph.prune(DATASET, before)
        self.graph.prune(PROGRAM, called_before)

    def _called(self, name: str) -> list[str]:
        """The programs a program's node has an edge `calls` to."""
        try:
            out = self.graph.node(PROGRAM, name)["out"]
        except NotFound:
            return []
        return [n["key"] for n in out if n["rel"] == CALLS and n["type"] == PROGRAM]

    def drop_program(self, name: str) -> None:
        """A program gone: its node and its edges, and an empty dataset or program node left with no edge. A program
        another still calls stays an empty node, with that edge `calls`, as a dataset a contract names does."""
        before, called = self._linked(name), self._called(name)
        try:
            callers = [n for n in self.graph.node(PROGRAM, name)["in"] if n["rel"] == CALLS]
        except NotFound:
            callers = []
        if callers:
            empty = {"type": PROGRAM, "key": name, "title": "", "props": {}, "text": ""}
            self.graph.rewire(empty, [], (*LINKS, CALLS), "rrotor")
        else:
            self.graph.delete([{"type": PROGRAM, "key": name}])
        self.graph.prune(DATASET, before)
        self.graph.prune(PROGRAM, called)

    def programs(self, query: str) -> list[str]:
        """The programs whose node's words answer `query` (BM25 over the graph's program nodes), the best first."""
        return [hit["key"] for hit in self.graph.search(query, [PROGRAM], 50)["hits"]]

    # the plan

    def plan(self, version: Any = None) -> dict[str, Any]:
        """The access plan in force (or an earlier `version` of it): `{version, defaults, grants, at, by}`."""
        if version is not None:
            try:
                found: dict[str, Any] = self.store.node(PLAN, f"v{version}")["props"]
            except NotFound:
                raise NotFound(f"There is no version {version} of the access plan.", code="E_ACCESS_VERSION") from None
            return found
        with self._lock:
            if self._plan is None:
                try:
                    self._plan = self.store.node(PLAN, "current")["props"]
                except NotFound:
                    self._plan = {"version": 0, "defaults": dict(DEFAULTS), "grants": [], "at": None, "by": None}
            return self._plan

    def set_plan(self, a: dict[str, Any], by: str) -> dict[str, Any]:
        """A new version of the plan: its `grants`, whole, and its `defaults` by kind (those not named stay)."""
        held = self.plan()
        given = a.get("grants", held["grants"])
        if not isinstance(given, list) or len(given) > GRANTS_MAX:
            raise refused(f"grants is a list of at most {GRANTS_MAX} grants.")
        grants = [grant(g, at) for at, g in enumerate(given)]
        if len({g["id"] for g in grants}) != len(grants):
            raise refused("Each grant has its own id.")
        defaults = a.get("defaults") or {}
        if not isinstance(defaults, dict) or set(defaults) - set(KINDS) or set(defaults.values()) - {"allow", "deny"}:
            raise refused(f"defaults says allow or deny for a kind: {', '.join(KINDS)}.")
        uses = a.get("uses") or {}
        if not isinstance(uses, dict) or set(uses) - set(USES) or set(uses.values()) - {"allow", "deny"}:
            raise refused(f"uses says allow or deny for what no grant of use names: {', '.join(USES)}.")
        sign_in = a.get("sign_in", held.get("sign_in", "open"))
        if sign_in not in SIGN_IN:
            raise refused("sign_in is open or required.")
        plan = {
            "version": held["version"] + 1,
            "defaults": {**held["defaults"], **defaults},
            "grants": grants,
            "at": self._stamp(),
            "by": by,
        }
        if uses or held.get("uses"):
            plan["uses"] = {**(held.get("uses") or {}), **uses}
        if sign_in != "open" or "sign_in" in held:
            plan["sign_in"] = sign_in
        with self._lock:
            keys = ("current", f"v{plan['version']}")
            nodes = [{"type": PLAN, "key": key, "title": f"access plan {key}", "props": plan} for key in keys]
            self.store.upsert(nodes, source="rrotor")
            self._plan = plan
        return plan

    # the decision

    def decide(self, who: Principal, action: str, name: str, at: dt.datetime | None = None) -> dict[str, Any]:
        """Whether `who` may `action` the dataset `name` at `at` (now), and the rule that decided it."""
        held = self._held(name)
        kind = held["kind"] if held else name.split(":", 1)[0]
        named = name.split(":", 1)[-1].split("/", 1)[0] if kind in OWNED else ""  # not in the catalog: its name's
        owner = held["owner"] if held else named
        classification = float(held["classification"]) if held else 0.0
        tags, at = (held["tags"] if held else []), at or self.now()
        stamp = at.astimezone(dt.UTC).isoformat(timespec="seconds")
        said = {"principal": who.id, "action": action, "dataset": name, "at": stamp}
        if who.kind == "program" and owner == who.name:
            if classification > who.clearance:
                return {**said, "allowed": False, "rule": "classification", "verdict": None, "columns": None}
            return {**said, "allowed": True, "rule": "owner", "verdict": None, "columns": None}
        plan, missed = self.plan(), None
        for one in plan["grants"]:
            on = one["on"]
            fits = (
                on.get("dataset", name) == name
                and on.get("kind", kind) == kind
                and on.get("owner", owner) == owner
                and ("tag" not in on or on["tag"] in tags)
            )
            if not (fits and one["action"] == action and who.named(one["to"])):
                continue
            reach = min(who.clearance, one["clearance"])
            if classification > reach:
                missed = missed or {"rule": "classification", "verdict": None}
                continue
            verdict = "proved"
            if "when" in one:
                verdict = reasons.check(WHEN, [], moment(at, reach, classification), one["when"])["verdict"]
            if verdict == "proved":
                return {**said, "allowed": True, "rule": one["id"], "verdict": verdict, "columns": one.get("columns")}
            missed = {"rule": one["id"], "verdict": verdict}
        if missed is None and plan["defaults"][kind] == "allow":
            if classification <= who.clearance:
                return {**said, "allowed": True, "rule": f"default:{kind}", "verdict": None, "columns": None}
            missed = {"rule": "classification", "verdict": None}
        return {**said, "allowed": False, **(missed or {"rule": "default-deny", "verdict": None}), "columns": None}

    def require(self, who: Principal, action: str, name: str) -> dict[str, Any]:
        """The decision that lets this access through; refused, 403 `E_ACCESS_DENIED` with the rule that decided."""
        decided = self.decide(who, action, name)
        if decided["allowed"]:
            self.touch(name, who.id, action)
            return decided
        why = {
            "default-deny": "no grant names it",
            "classification": "its classification is above the clearance this access has",
        }.get(decided["rule"], f"the grant {decided['rule']} does not hold now")
        raise Forbidden(
            f"{who.id} may not {action} {name}: {why}. Access to data is by the access plan.",
            code="E_ACCESS_DENIED",
            decision=decided,
        )

    def decide_call(self, who: Principal, program: str, function: str, at: dt.datetime | None = None) -> dict[str, Any]:
        """Whether `who` (a program's run) may call `program.function` (docs/concepts/access-control.md, calls): the
        first grant of `call` that names it and the callee, whose `when` is proved, decides; else it is refused,
        `default-deny`. No owner rule (a program's call of itself needs a grant too), no default allow."""
        at = at or self.now()
        stamp = at.astimezone(dt.UTC).isoformat(timespec="seconds")
        callee = f"{program}.{function}"
        said = {"principal": who.id, "action": CALL, "dataset": None, "callee": callee, "at": stamp}
        missed: dict[str, Any] = {"rule": "default-deny", "verdict": None}
        for one in self.plan()["grants"]:
            on = one["on"]
            if one["action"] != CALL or not who.named(one["to"]):
                continue
            if on["program"] != program or on.get("function", function) != function:
                continue
            verdict = "proved"
            if "when" in one:
                facts = moment(at, min(who.clearance, one["clearance"]), 0.0)
                verdict = reasons.check(WHEN, [], facts, one["when"])["verdict"]
            if verdict == "proved":
                return {**said, "allowed": True, "rule": one["id"], "verdict": verdict, "columns": None}
            missed = {"rule": one["id"], "verdict": verdict}
        return {**said, "allowed": False, **missed, "columns": None}

    def require_call(self, who: Principal, program: str, function: str) -> dict[str, Any]:
        """The decision that lets a program's run call `program.function`; refused, 403 `E_CALL_DENIED` with the rule
        that decided."""
        decided = self.decide_call(who, program, function)
        if decided["allowed"]:
            return decided
        why = (
            "no grant of call names it"
            if decided["rule"] == "default-deny"
            else f"the grant {decided['rule']} does not hold now"
        )
        raise Forbidden(
            f"{who.id} may not call {program}.{function}: {why}. A call is granted by the access plan.",
            code="E_CALL_DENIED",
            decision=decided,
        )

    def org_plan(self) -> dict[str, Any]:
        """The org's roles as Glyphh sends them down the link (`roles`; docs/concepts/access-control.md, use): its
        `sign_in`, its `uses` and its grants of use, held beside this rrotor's own plan and read with it."""
        with self._lock:
            if self._org is None:
                try:
                    self._org = self.store.node(PLAN, "org")["props"]
                except NotFound:
                    self._org = {"sign_in": "open", "uses": {}, "grants": []}
            return self._org

    def set_org_plan(self, said: dict[str, Any]) -> dict[str, Any]:
        """The org's roles, whole, as Glyphh last said them; a grant here is one of use and nothing else."""
        given = said.get("grants") or []
        if not isinstance(given, list) or len(given) > GRANTS_MAX:
            raise refused(f"grants is a list of at most {GRANTS_MAX} grants.")
        grants = [grant(g, at) for at, g in enumerate(given)]
        if any(g["action"] != USE for g in grants):
            raise refused("The org's roles grant use and nothing else.")
        uses = said.get("uses") or {}
        if not isinstance(uses, dict) or set(uses) - set(USES) or set(uses.values()) - {"allow", "deny"}:
            raise refused(f"uses says allow or deny for what no grant of use names: {', '.join(USES)}.")
        sign_in = said.get("sign_in") or "open"
        if sign_in not in SIGN_IN:
            raise refused("sign_in is open or required.")
        plan = {"sign_in": sign_in, "uses": dict(uses), "grants": grants, "at": self._stamp()}
        with self._lock:
            self.store.upsert(
                [{"type": PLAN, "key": "org", "title": "the org's roles", "props": plan}], source="rrotor"
            )
            self._org = plan
        return plan

    def sign_in_required(self) -> bool:
        """Whether the org requires a sign-in for everything here: no visitor nobody signed in, a public app's too."""
        return "required" in (self.plan().get("sign_in"), self.org_plan().get("sign_in"))

    def closed(self, what: str) -> bool:
        """Whether what no grant of use names is closed: by this rrotor's plan or by the org's roles."""
        return "deny" in ((self.plan().get("uses") or {}).get(what), self.org_plan()["uses"].get(what))

    def decide_use(
        self, who: Principal, what: str, name: str = "*", function: str | None = None, at: dt.datetime | None = None
    ) -> dict[str, Any]:
        """Whether `who` (a person, a key) may use the rrotor, the app, the program (its `function`) or the
        connection `name`: the first grant of use that names them and it, whose `when` is proved, decides; with
        none, the plan's `uses` for that kind (allow, the default: nothing is closed until the org closes it)."""
        at = at or self.now()
        stamp = at.astimezone(dt.UTC).isoformat(timespec="seconds")
        thing = f"{what}:{name}" + (f".{function}" if function else "")
        said = {"principal": who.id, "action": USE, "dataset": None, "used": thing, "at": stamp}
        missed: dict[str, Any] | None = None
        for one in [*self.plan()["grants"], *self.org_plan()["grants"]]:
            on = one["on"]
            if one["action"] != USE or what not in on or not who.named(one["to"]):
                continue
            if on[what] not in ("*", name) or on.get("function", function) != function:
                continue
            verdict = "proved"
            if "when" in one:
                verdict = reasons.check(WHEN, [], moment(at, who.clearance, 0.0), one["when"])["verdict"]
            if verdict == "proved":
                return {**said, "allowed": True, "rule": one["id"], "verdict": verdict, "columns": None}
            missed = {"rule": one["id"], "verdict": verdict}
        if missed is None and not self.closed(what):
            return {**said, "allowed": True, "rule": f"default:{what}", "verdict": None, "columns": None}
        return {**said, "allowed": False, **(missed or {"rule": "default-deny", "verdict": None}), "columns": None}

    def require_use(self, who: Principal, what: str, name: str = "*", function: str | None = None) -> dict[str, Any]:
        """The decision that lets `who` use it; refused, 403 `E_USE_DENIED` with the rule that decided."""
        decided = self.decide_use(who, what, name, function)
        if decided["allowed"]:
            return decided
        why = (
            "no grant of use names it"
            if decided["rule"] == "default-deny"
            else f"the grant {decided['rule']} does not hold now"
        )
        shown = "this rrotor" if what == "rrotor" else f"the {what} {name}"
        raise Forbidden(
            f"{who.id} may not use {shown}: {why}. Who may use what is the org's access plan.",
            code="E_USE_DENIED",
            decision=decided,
        )

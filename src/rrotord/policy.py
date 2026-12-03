"""The data catalog and the access plan: what data this rrotor holds, and who may touch it, when
(docs/concepts/data-catalog.md, docs/concepts/access-control.md).

Both are kept in a store of their own, `/data/catalog/graph/graph.sqlite3`: the graph's own engine (nodes, and
full-text search over them), but not the rrotor's graph, so nothing a program or a caller writes to the graph
reaches them, and they are in no search of it.

**The data catalog** is one registry of every dataset here, a node of type `dataset` each: a program's DuckDB
tables (`duck:<program>/<table>`), its files
(`file:<program>/files/<path>`, `file:<program>/data/<path>`) and its SQLite database (`sqlite:<program>`), the
graph's node types (`graph:<type>`) and the Ada models (`ada:<model>`). An entry says its kind, its owner (the
program whose it is), its columns where rrotor can read them, a description, tags and a **classification** (0 to 1:
the clearance reading it takes), when it was made and changed, and who last touched it. rrotor registers an entry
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
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from rrotord import reason as reasons
from rrotord.errors import BadRequest, Forbidden, NotFound, RrotorError
from rrotord.graph import LIMIT_MAX, Graph

DATASET, PLAN = "dataset", "access_plan"  # the two types of node this store holds
KINDS = ("duck", "file", "sqlite", "graph", "ada")
OWNED = KINDS[:3]  # a program's own stores: the owner is in the dataset's name
DEFAULTS = {"duck": "deny", "file": "deny", "sqlite": "deny", "graph": "allow", "ada": "allow"}
ACTIONS = ("read", "write")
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

    kind: str  # program, agent, person, key, operator, rrotor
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
    if given.get("action") not in ACTIONS:
        raise refused(f"{where}.action is read or write.")
    if not isinstance(on, dict) or not on or set(on) - {"dataset", "kind", "owner", "tag"}:
        raise refused(f"{where}.on names the datasets: {{dataset}}, or any of {{kind, owner, tag}}.")
    if not all(isinstance(v, str) and v for v in on.values()) or on.get("kind", KINDS[0]) not in KINDS:
        raise refused(f"{where}.on names each by its text; a kind is one of {', '.join(KINDS)}.")
    out: dict[str, Any] = {"id": name, "to": to, "action": given["action"], "on": dict(on)}
    if given.get("columns") is not None:
        out["columns"] = words(given["columns"], f"{where}.columns", COLUMNS_MAX)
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


class Policy:
    def __init__(self, graph: Graph, now: Callable[[], dt.datetime] | None = None) -> None:
        self.graph = graph
        self.now = now or (lambda: dt.datetime.now(dt.UTC))
        self._lock = threading.Lock()
        self._plan: dict[str, Any] | None = None
        self._known: dict[str, dict[str, Any]] = {}  # the entries read or written here, by name
        self._touched: dict[str, tuple[str, str]] = {}  # each entry's last access as last written: (minute, by)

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
        if name not in self._known:
            try:
                self._known[name] = self.graph.node(DATASET, name)["props"]
            except NotFound:
                return None
        return self._known[name]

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
            kind = name.split(":", 1)[0]
            fresh = {"kind": kind, "owner": owner, "description": "", "classification": 0.0, "tags": []}
            props = {**fresh, "created_at": at, **(held or {}), "updated_at": at}
            if columns is not None:
                props["columns"] = columns[:COLUMNS_MAX]
            return self._put(name, props)

    def forget(self, name: str) -> bool:
        """A dataset gone with its data."""
        with self._lock:
            self._known.pop(name, None)
            self._touched.pop(name, None)
            return bool(self.graph.delete([{"type": DATASET, "key": name}])["nodes"])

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

    @staticmethod
    def shown(name: str, props: dict[str, Any]) -> dict[str, Any]:
        engines, raw = PATHS[props["kind"]]
        return {"name": name, **props, "trusted_engines": engines, "raw_access": raw}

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
        out = [self.shown(n["key"], n["props"]) for n in found]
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

    # the plan

    def plan(self, version: Any = None) -> dict[str, Any]:
        """The access plan in force (or an earlier `version` of it): `{version, defaults, grants, at, by}`."""
        if version is not None:
            try:
                found: dict[str, Any] = self.graph.node(PLAN, f"v{version}")["props"]
            except NotFound:
                raise NotFound(f"There is no version {version} of the access plan.", code="E_ACCESS_VERSION") from None
            return found
        with self._lock:
            if self._plan is None:
                try:
                    self._plan = self.graph.node(PLAN, "current")["props"]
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
        plan = {
            "version": held["version"] + 1,
            "defaults": {**held["defaults"], **defaults},
            "grants": grants,
            "at": self._stamp(),
            "by": by,
        }
        with self._lock:
            keys = ("current", f"v{plan['version']}")
            nodes = [{"type": PLAN, "key": key, "title": f"access plan {key}", "props": plan} for key in keys]
            self.graph.upsert(nodes, source="rrotor")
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

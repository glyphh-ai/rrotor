"""The one door to data: every read and write of a dataset, by a program's ctx or a caller of the API, is decided
here by the access plan (rrotord/policy.py) before it is done, and the catalog is kept as the data changes.

A refusal is `E_ACCESS_DENIED` (403) with the decision, and an audit event `access.deny`; an access a grant let
through is `access.allow`, with the grant that decided it (an owner's own access and a kind's default are not
events: they are every call). What a principal may not read is never in an answer: a table it is not granted is not
in its DuckDB at all, a column not granted is not in the copy it reads, a graph node of a type it may not read is
left out of what a search or a walk answers."""

from __future__ import annotations

import asyncio
import datetime as dt
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rrotord import ada as adas
from rrotord import duck as ducks
from rrotord import graph as graphs
from rrotord import publication as publications
from rrotord import reason as reasons
from rrotord.audit import Audit
from rrotord.duck import Duck, Shared
from rrotord.errors import BadRequest, Forbidden, NotFound, RrotorError, Unavailable
from rrotord.manifest import Dataset, dataset_kind
from rrotord.policy import Policy, Principal, dataset


class Guard:
    def __init__(
        self,
        access: Policy,
        duck: Duck | None = None,
        audit: Audit | None = None,
        graph: graphs.Graph | None = None,
    ) -> None:
        self.access, self.ducks, self.audit = access, duck, audit
        self.graph = graph  # the rrotor's graph: asked whether a type still has nodes, when some were deleted
        # told of each publication not refused as it is applied (its triggers' events, rrotord/triggers.py)
        self.on_published: Callable[[str, dict[str, Any]], object] | None = None

    def need_call(self, who: Principal, program: str, function: str) -> dict[str, Any]:
        """The decision that lets a program's run call `program.function` (rrotord/policy.py, `decide_call`), or its
        refusal, E_CALL_DENIED: an audit event either way (`access.allow`, `access.deny`)."""
        try:
            decided = self.access.require_call(who, program, function)
        except RrotorError as err:
            if self.audit is not None:
                refusal: dict[str, Any] = {"status": "refused", "code": err.code}
                self.audit.emit("access.deny", **err.detail["decision"], outcome=refusal)
            raise
        if self.audit is not None:
            self.audit.emit("access.allow", **decided, outcome={"status": "done", "code": None})
        return decided

    def need(self, who: Principal, action: str, name: str) -> dict[str, Any]:
        """The decision that lets `who` through to a dataset, or its refusal: an audit event either way when a
        grant, or the lack of one, decided."""
        try:
            decided = self.access.require(who, action, name)
        except RrotorError as err:
            if self.audit is not None:
                refusal: dict[str, Any] = {"status": "refused", "code": err.code}
                self.audit.emit("access.deny", **err.detail["decision"], on_behalf_of=who.via or None, outcome=refusal)
            raise
        if self.audit is not None and decided["rule"] != "owner" and not decided["rule"].startswith("default:"):
            outcome: dict[str, Any] = {"status": "done", "code": None}
            self.audit.emit("access.allow", **decided, on_behalf_of=who.via or None, outcome=outcome)
        return decided

    def may(self, who: Principal, action: str, name: str) -> bool:
        """Whether `who` may, asked without an event: what an answer leaves out is not a refusal."""
        return bool(self.access.decide(who, action, name)["allowed"])

    # the catalog, read

    def catalog(self, op: str, a: dict[str, Any]) -> dict[str, Any]:
        """The catalog as a program's ctx.catalog and the API read it: `list` (by kind, owner, tag or query), `show`,
        and `find` (discovery: `q`, kind, owner, tag and a ceiling of classification, with who produces and consumes
        each)."""
        if op == "list":
            return {"datasets": self.access.entries(a.get("kind"), a.get("owner"), a.get("tag"), a.get("query"))}
        if op == "show":
            return self.access.entry(a.get("dataset"))
        if op == "find":
            said = (a.get(k) for k in ("q", "kind", "owner", "tag", "classification"))
            return {"datasets": self.access.find(*said)}
        if op == "lineage":
            return self.access.lineage(a.get("dataset"), a.get("direction"), a.get("depth"))
        raise BadRequest(f"There is no catalog operation {op!r}: list, show, find, lineage.", code="E_ACCESS")

    def sqlite(self, program: str, path: Path) -> None:
        """A program's SQLite database in the catalog, with its tables' columns as they are now."""
        columns: list[dict[str, str]] = []
        if path.is_file():
            try:
                db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                try:
                    tables = "select name from sqlite_master where type = 'table' order by 1"
                    for (name,) in db.execute(tables).fetchall():
                        found = db.execute("select name, type from pragma_table_info(?)", (name,)).fetchall()
                        columns += [{"name": f"{name}.{column}", "type": kind} for column, kind in found]
                finally:
                    db.close()
            except sqlite3.Error:
                columns = []
        self.access.register(dataset("sqlite", program), program, columns)

    # DuckDB

    def _shared(self, who: Principal, program: str, use: Any, alone: bool) -> Shared:
        """What `use` names, each decided: the table or file, and the columns granted."""
        if use is None:
            use = {}
        if not isinstance(use, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in use.items()):
            raise BadRequest("use names each dataset by an alias: {alias: dataset}.", code="E_DUCK")
        shared: Shared = {}
        if alone and who.kind != "agent":  # a caller reads the program's tables: those it is granted, by their names
            mine = [e for e in self.access.entries("duck", program) if e["name"] not in use.values()]
            granted = {e["name"].split("/", 1)[1]: e["name"] for e in mine if self.may(who, "read", e["name"])}
            if mine and not granted and not use:
                self.need(who, "read", mine[0]["name"])
            use = {**granted, **use}
        for alias, name in use.items():
            ducks.table(alias)
            entry = self.access.entry(name)
            if entry["kind"] not in ("duck", "file"):
                raise BadRequest(f"{name} is read through its own engine, not DuckDB.", code="E_DUCK")
            columns = self.need(who, "read", name)["columns"]
            owner, rest = name.split(":", 1)[1].split("/", 1)
            if entry["kind"] == "duck":
                shared[alias] = {"owner": owner, "table": rest, "columns": columns}
            else:
                folder, path = rest.split("/", 1)
                shared[alias] = {"owner": owner, "mark": "$data" if folder == "data" else "$file", "file": path}
                shared[alias]["columns"] = columns
        return shared

    def _classified(self, who: Principal, program: str, write: bool, shared: Shared) -> bool:
        """A program's run called with less than full clearance: its own tables above that clearance are out of
        its reach (a read sees the rest alone, a write is refused). True when the read is to see the rest alone."""
        mine = self.access.entries("duck", program)
        above = [e["name"] for e in mine if e["classification"] > who.clearance]
        if not above:
            return False
        if write:
            self.need(who, "write", above[0])
        for name in (e["name"].split("/", 1)[1] for e in mine if e["name"] not in above):
            shared.setdefault(name, {"owner": program, "table": name, "columns": None})
        return True

    async def _kept(self, program: str, op: str, a: dict[str, Any]) -> None:
        """The catalog after a write: the program's tables as they are now, each with its columns."""
        assert self.ducks is not None  # noqa: S101  (a write was just done)
        if op == "load":
            columns = await asyncio.to_thread(self.ducks.columns, program, str(a.get("table")))
            self.access.register(dataset("duck", program, str(a.get("table"))), program, columns)
            return
        tables = (await self.ducks.call(program, "tables", {}))["tables"]
        for one in tables:
            self.access.register(dataset("duck", program, one["name"]), program, one["columns"])
        names = {dataset("duck", program, one["name"]) for one in tables}
        for entry in self.access.entries("duck", program):
            if entry["name"] not in names:
                self.access.forget(entry["name"])

    async def _files(self, program: str, params: Any) -> None:
        """The files of its own a program's statement named, in the catalog: each with its columns, read once."""
        assert self.ducks is not None  # noqa: S101  (a statement was just run)
        values = params.values() if isinstance(params, dict) else params if isinstance(params, list) else []
        for value in values:
            mark, path = next(iter(value.items())) if isinstance(value, dict) and len(value) == 1 else ("", None)
            if mark not in ducks.MARKS or not isinstance(path, str) or ducks.GLOB.search(path):
                continue
            reader = ducks.READERS.get(Path(path).suffix.lower())
            name = dataset("file", program, f"{ducks.MARKS[mark]}/{path}")
            if reader is None or self.access.known(name):
                continue
            asked = {"sql": f"describe select * from {reader}(?)", "params": [value]}  # noqa: S608  (a reader's name)
            try:
                said = await self.ducks.call(program, "query", asked, True)
            except RrotorError:
                continue
            self.access.register(name, program, [{"name": r[0], "type": r[1]} for r in said["rows"]])

    async def duck(
        self,
        who: Principal,
        program: str,
        op: str,
        a: dict[str, Any],
        datasets: dict[str, Dataset] | None = None,
        run: str = "",
    ) -> dict[str, Any]:
        """One operation of a program's DuckDB for `who`: the program itself (its own tables and files, and what
        `use` names beside), an agent it asks for (what `use` names, as the agent is granted, and nothing else), or
        a caller of the API (the program's tables it is granted). A `publish` is the program's own, of a table its
        manifest's `datasets` says (`publish`)."""
        if self.ducks is None:
            raise Unavailable("This rrotor keeps no DuckDB.", code="E_DUCK")
        if op == "publish":
            return await self.publish(who, program, a, datasets or {}, run)
        own = who.kind == "program" and who.name == program
        write = op in ducks.WRITES
        if write and not own:
            raise Forbidden("A program's tables are written by the program alone.", code="E_DUCK_READONLY")
        shared = self._shared(who, program, a.get("use"), not own)
        alone = not own or (who.clearance < 1 and self._classified(who, program, write, shared))
        done = await self.ducks.call(program, op, a, own and not alone, shared=shared, alone=alone, run=run)
        if write:
            await self._kept(program, op, a)
        if own and not alone:
            await self._files(program, a.get("params"))
        return done

    # publication (rrotord/publication.py; docs/concepts/duck.md, publication)

    async def publish(
        self, who: Principal, program: str, a: dict[str, Any], datasets: dict[str, Dataset], run: str
    ) -> dict[str, Any]:
        """A program's publication of one of its `datasets`: a batch staged (`{stage, batch, rows, deleted}`), or,
        with `final`, the stage published in one transaction of its database and then applied to the graph and the
        catalog. A refused one is answered `E_PUBLISH_REFUSED` or `E_SCHEMA_INCOMPATIBLE` (422), with the
        publication, once it is on the journal and in the graph."""
        assert self.ducks is not None  # noqa: S101  (duck checked it)
        if who.kind != "program" or who.name != program:
            raise Forbidden("A program's tables are published by the program alone.", code="E_DUCK_READONLY")
        name = a.get("table")
        ducks.table(name)
        spec = datasets.get(str(name))
        if spec is None:
            raise BadRequest(
                f"{name} is not one of {program}'s datasets: a table is published when glyphh.json's datasets says "
                "it, with its key and its columns.",
                code="E_PUBLISH",
            )
        if len(str(name)) > publications.TABLE_MAX:
            raise BadRequest(f"A published table's name is at most {publications.TABLE_MAX}.", code="E_PUBLISH")
        if who.clearance < 1:
            self._classified(who, program, True, {})
        if not a.get("final"):
            deleted = [self._key(spec.key, one) for one in self._listed(a.get("deleted"), "deleted")]
            return await asyncio.to_thread(
                self.ducks.stage, program, a.get("stage"), a.get("batch"), a.get("rows", []), deleted, run
            )
        target = dataset("duck", program, str(name))
        inputs, facts = self._inputs(a.get("uses"))
        marks = a.get("watermark") or {}
        if not isinstance(marks, dict) or not all(isinstance(k, str) and 0 < len(k) <= 256 for k in marks):
            raise BadRequest("watermark is {source: value}, each source text of 1 to 256.", code="E_PUBLISH")
        asked = publications.Asked(
            table=str(name),
            id=str(a.get("stage")),
            key=list(spec.key),
            declared=dict(spec.columns),
            checks=list(spec.checks),
            evolution=spec.evolution,
            replace=bool(a.get("replace")),
            watermark=marks,
            inputs=inputs,
            facts=facts,
            consumers=self._consumers(target),
            run=run,
            at=self.access.now().astimezone(dt.UTC).isoformat(timespec="seconds"),
        )
        done = await asyncio.to_thread(
            self.ducks.publish, program, a.get("stage"), asked, lambda f: self._judge(spec, f), run
        )
        if not done["repeated"]:
            self.apply(program, done)
            await self._kept(program, "execute", {})
        if done["verdict"] == publications.REFUSED:
            refusal = done["refusal"]
            if refusal["code"] == "E_SCHEMA_INCOMPATIBLE":
                changed = [
                    *refusal["removed"],
                    *(f"{r['column']} ({r['was']} to {r['now']})" for r in refusal["retyped"]),
                ]
                consumers = ", ".join(refusal["consumers"]) or "none the graph knows"
                said = f"its columns changed: {', '.join(changed)}; its consumers: {consumers}"
            else:
                said = refusal["reason"]
            raise RrotorError(
                f"The publication of {target} is refused: {said}.", code=refusal["code"], status=422, publication=done
            )
        return done

    @staticmethod
    def _listed(value: Any, what: str) -> list[Any]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise BadRequest(f"{what} is a list.", code="E_PUBLISH")
        return value

    @staticmethod
    def _key(key: list[str], given: Any) -> dict[str, Any]:
        """A key deleted, as the dataset's key names its columns: a value (a key of one column), a list of them in
        the key's order, or a dict by column."""
        if isinstance(given, dict):
            found = given
        elif isinstance(given, list):
            found = dict(zip(key, given, strict=False)) if len(given) == len(key) else {}
        else:
            found = {key[0]: given} if len(key) == 1 else {}
        if set(found) != set(key):
            raise BadRequest(f"A key deleted names {', '.join(key)}: a value, a list or a dict.", code="E_PUBLISH")
        return found

    def _inputs(self, uses: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """The datasets a publication derives from, each with its version and freshness as the catalog holds them
        now; and the facts its rules may bind of them: how many, how many never published, the oldest's age."""
        named = self._listed(uses, "uses")
        if len(named) > 50:
            raise BadRequest("uses names at most 50 datasets.", code="E_PUBLISH")
        inputs, now, ages, stale = [], self.access.now(), [0.0], 0
        for name in dict.fromkeys(named):
            try:
                dataset_kind(name if isinstance(name, str) else "")
            except ValueError as err:
                raise BadRequest(f"uses: {err}", code="E_PUBLISH") from None
            held: dict[str, Any] = {"version": 0, "published_at": None}
            if self.access.known(name):
                held = self.access.entry(name)
            inputs.append({"dataset": name, "version": held["version"], "published_at": held["published_at"]})
            if held["published_at"] is not None:
                ages.append((now - dt.datetime.fromisoformat(held["published_at"])).total_seconds())
            stale += self.access.fresh(name, held["published_at"]) is False  # older than its own freshness says
        unpublished = sum(one["published_at"] is None for one in inputs)
        facts = {"inputs": len(inputs), "inputs_unpublished": unpublished, "inputs_oldest_seconds": max(ages)}
        return inputs, {**facts, "inputs_stale": stale}

    def _consumers(self, name: str) -> list[str]:
        """The programs whose contracts say they consume a dataset, as the graph holds them."""
        try:
            linked = self.access.graph.node(graphs.DATASET, name)["in"]
        except NotFound:
            return []
        return sorted(n["key"] for n in linked if n["rel"] == "consumes" and n["type"] == graphs.PROGRAM)

    def _judge(self, spec: Dataset, facts: dict[str, Any]) -> dict[str, Any] | None:
        """A publication's facts proved against its dataset's `rules` (a ruleset node, rrotord/reason.py): None when
        they hold (or it names none), else the refusal: the rules broken, or why they could not be read."""
        if spec.rules is None:
            return None
        ruleset = spec.rules.split("/", 1)[1]
        refusal: dict[str, Any] = {"code": "E_PUBLISH_REFUSED", "ruleset": spec.rules, "facts": facts}
        try:
            held = self.access.graph.node(graphs.RULESET, ruleset)["props"]
        except NotFound:
            return {**refusal, "reason": f"its rules, {spec.rules}, are not in the graph"}
        variables = {k: "real" if isinstance(v, float) else "int" for k, v in facts.items()}
        try:
            variables.update(reasons.named(held.get("vars"), "vars"))
            verdict = reasons.check(variables, held.get("rules"), facts)
        except RrotorError as err:
            return {**refusal, "reason": f"its rules, {spec.rules}, do not read: {err.message}"}
        if verdict["verdict"] == "consistent":
            return None
        broken = "; ".join(verdict.get("rules", [])) or verdict["verdict"]
        return {**refusal, "verdict": verdict, "reason": f"its facts break its rules, {spec.rules}: {broken}"}

    def apply(self, program: str, done: dict[str, Any]) -> None:
        """A row of a program's journal applied to the graph and the catalog (the same however often), then marked
        applied: a crash between the two applies it again at the next start."""
        assert self.ducks is not None  # noqa: S101  (a journal is a database's)
        self.access.published(program, done)
        if self.on_published is not None and done["verdict"] != publications.REFUSED:
            self.on_published(program, done)  # its event, kept before the row is marked applied (rrotord/triggers.py)
        self.ducks.applied(program, done["seq"])

    def replay(self) -> int:
        """At the start: each publication the journals hold that the graph and the catalog do not, applied. Answers
        how many."""
        if self.ducks is None:
            return 0
        done = 0
        for program in self.ducks.programs():
            for row in self.ducks.unapplied(program):
                self.apply(program, row)
                done += 1
        return done

    # the graph

    @staticmethod
    def types(a: dict[str, Any]) -> set[str]:
        """The node types a write names: its nodes', and those at its edges' ends."""
        nodes: list[Any] = a["nodes"] if isinstance(a.get("nodes"), list) else []
        edges: list[Any] = a["edges"] if isinstance(a.get("edges"), list) else []
        named = [*nodes, *(e.get(end) for e in edges if isinstance(e, dict) for end in ("from", "to"))]
        return {n["type"] for n in named if isinstance(n, dict) and isinstance(n.get("type"), str)}

    def graph_before(self, who: Principal, op: str, a: dict[str, Any]) -> None:
        """A call of the graph, decided before it is done: a write of each type it names, a read of the type it
        names."""
        if op in graphs.WRITES:
            for kind in sorted(self.types(a)):
                self.need(who, "write", dataset("graph", name=kind))
        elif op in ("node", "nodes", "neighbours") and isinstance(a.get("type"), str):
            self.need(who, "read", dataset("graph", name=a["type"]))

    def graph_after(self, who: Principal, op: str, a: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
        """A call of the graph, done: the types it wrote are in the catalog (their first writer their owner), a type
        whose last node it deleted is out of it, and what it read is answered without the nodes of a type `who` may
        not read."""
        if op == "upsert":
            for kind in sorted(self.types(a)):
                self.access.register(dataset("graph", name=kind), who.name if who.kind == "program" else "")
            return answer
        if op == "delete" and self.graph is not None:
            for kind in sorted(self.types({"nodes": a.get("nodes")})):
                if not self.graph.nodes(kind, None, 1, 0)["total"]:
                    self.access.forget(dataset("graph", name=kind))
        if op in graphs.WRITES or op == "reason":
            return answer
        seen: dict[str, bool] = {}

        def kept(kind: Any) -> bool:
            if not isinstance(kind, str):
                return True
            if kind not in seen:
                seen[kind] = self.may(who, "read", dataset("graph", name=kind))
            return seen[kind]

        def gone(item: Any) -> bool:
            """A node of a type not read, or an edge with such a node at an end."""
            if not isinstance(item, dict):
                return False
            ends = [end for end in (item.get("from"), item.get("to")) if isinstance(end, dict)]
            return not all(kept(kind) for kind in (item.get("type"), *(end.get("type") for end in ends)))

        def clean(value: Any) -> Any:
            if isinstance(value, dict):
                return {k: clean(v) for k, v in value.items()}
            if isinstance(value, list):
                return [clean(item) for item in value if not gone(item)]
            return value

        cleaned: dict[str, Any] = clean(answer)
        return cleaned

    # Ada

    def ada_before(self, who: Principal, op: str, a: dict[str, Any]) -> None:
        """A call of Ada that names a model, decided before it is done."""
        model = a.get("name") if op == "create" else a.get("model")
        if isinstance(model, str) and model:
            self.need(who, "write" if op in adas.WRITES else "read", dataset("ada", name=model))

    def ada_after(self, who: Principal, op: str, a: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
        """A call of Ada, done: a model made is in the catalog (its maker its owner), one deleted is out of it, and
        the list of models is answered without those `who` may not read."""
        if op == "create":
            self.access.register(dataset("ada", name=str(a.get("name"))), who.name if who.kind == "program" else "")
        elif op == "delete":
            self.access.forget(dataset("ada", name=str(a.get("model"))))
        elif op == "models":
            models = [m for m in answer["models"] if self.may(who, "read", dataset("ada", name=str(m.get("name"))))]
            return {**answer, "models": models}
        return answer

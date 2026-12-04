"""The graph (rrotord/graph.py): nodes and edges written whole or not at all, a node rewritten keeping what a write
does not name, searched by its words with the passage that matched, read with its edges, walked to its neighbours,
listed by type and property, and described by its schema; what is misshapen refused with E_GRAPH."""

from __future__ import annotations

import datetime as dt

import pytest

from rrotord.errors import BadRequest, NotFound, RrotorError
from rrotord.graph import CHUNK, Graph, chunks, match, words

REFUNDS = {"vars": {"amount": "int", "approved": "bool"}, "rules": ["implies(amount > 1000, approved)"]}
ACME = {"type": "account", "key": "acme"}
DEAL = {"type": "deal", "key": "d1"}


@pytest.fixture
def graph(tmp_path):
    clock = iter(dt.datetime(2026, 11, 18, 9, 0, s, tzinfo=dt.UTC) for s in range(60))
    g = Graph(tmp_path, now=lambda: next(clock))
    yield g
    g.close()


def seed(g: Graph) -> None:
    g.upsert(
        nodes=[
            {**ACME, "title": "Acme Corp", "props": {"tier": "gold", "seats": 40, "active": True, "tags": ["a"]}},
            {**DEAL, "title": "Renewal 2027", "props": {"stage": "won"}, "text": "The renewal closed in March."},
            {"type": "deal", "key": "d2", "title": "Expansion", "props": {"stage": "open"}},
            {"type": "person", "key": 7, "title": "Dana Ruiz", "text": "Dana signs every renewal."},
        ],
        edges=[
            {"from": DEAL, "rel": "belongs_to", "to": ACME, "props": {"since": "2026"}},
            {"from": {"type": "deal", "key": "d2"}, "rel": "belongs_to", "to": ACME},
            {"from": {"type": "person", "key": "7"}, "rel": "works_at", "to": ACME},
        ],
        source="crm_sync",
    )


def test_a_write_is_read_back_whole_with_its_edges(graph, tmp_path):
    assert graph.schema() == {"types": [], "relations": [], "nodes": 0, "edges": 0, "chunks": 0}
    seed(graph)
    got = graph.node("account", "acme")
    assert (got["title"], got["props"]["seats"], got["source"]) == ("Acme Corp", 40, "crm_sync")
    assert got["updated_at"] == "2026-11-18T09:00:00+00:00"
    assert (got["out"], got["out_total"], got["in_total"]) == ([], 0, 3)
    assert {(e["rel"], e["type"], e["key"]) for e in got["in"]} == {
        ("belongs_to", "deal", "d1"),
        ("belongs_to", "deal", "d2"),
        ("works_at", "person", "7"),
    }
    assert next(e for e in got["in"] if e["key"] == "d1")["edge"] == {"since": "2026"}
    assert graph.node("deal", "d1")["out"][0]["title"] == "Acme Corp"
    assert (tmp_path / "graph" / "graph.sqlite3").is_file()


def test_writing_a_node_again_keeps_what_the_write_does_not_name(graph):
    seed(graph)
    graph.upsert(nodes=[{**DEAL, "props": {"stage": "lost"}}], source="fixer")
    got = graph.node("deal", "d1")
    assert (got["title"], got["props"], got["text"]) == (
        "Renewal 2027",
        {"stage": "lost"},
        "The renewal closed in March.",
    )
    assert (got["source"], got["updated_at"]) == ("fixer", "2026-11-18T09:00:01+00:00")
    graph.upsert(edges=[{"from": DEAL, "rel": "belongs_to", "to": ACME, "props": {"since": "2027"}}])
    assert graph.node("deal", "d1")["out"][0]["edge"] == {"since": "2027"}
    assert graph.schema()["edges"] == 3


def test_an_edge_to_a_node_not_written_yet_makes_it_empty(graph):
    graph.upsert(edges=[{"from": DEAL, "rel": "belongs_to", "to": ACME}])
    assert graph.node("account", "acme")["title"] == ""
    graph.upsert(nodes=[{**ACME, "title": "Acme Corp"}])
    assert graph.node("account", "acme")["in_total"] == 1


def test_a_write_with_one_bad_part_keeps_none_of_it(graph):
    with pytest.raises(BadRequest, match="rel is a name"):
        graph.upsert(nodes=[{**ACME, "title": "Acme"}], edges=[{"from": DEAL, "rel": "Belongs To", "to": ACME}])
    assert graph.schema()["nodes"] == 0


def test_search_answers_the_passage_that_matched_the_best_first(graph):
    seed(graph)
    hits = graph.search("renewals")["hits"]  # stemmed: renewal, renewals
    assert [h["key"] for h in hits] == ["d1", "7"] or [h["key"] for h in hits] == ["7", "d1"]
    first = next(h for h in hits if h["key"] == "d1")
    assert "[renewal]" in first["snippet"].lower() and "closed in March" in first["passage"]
    assert first["score"] >= 0 and first["chunk"] == 0 and "out" not in first
    gold = graph.search("gold")["hits"]  # a property's value is found too; a rare word scores above a common one
    assert [h["key"] for h in gold] == ["acme"] and gold[0]["score"] > first["score"]
    assert [h["key"] for h in graph.search("renewal", types=["person"])["hits"]] == ["7"]
    assert len(graph.search("renewal", limit=1)["hits"]) == 1
    expanded = graph.search("Dana", expand=True)["hits"][0]
    assert (expanded["out"][0]["key"], expanded["out_total"], expanded["in"]) == ("acme", 1, [])
    assert graph.search("nothing-like-it")["hits"] == []
    assert graph.search('"" ( ) *')["hits"] == []  # no words at all


def test_a_long_text_is_found_by_its_later_passages_and_one_hit_a_node(graph):
    long = "\n\n".join(f"Paragraph {n} mentions zebras." + " filler" * 150 for n in range(4))
    graph.upsert(nodes=[{"type": "doc", "key": "handbook", "title": "Handbook", "text": long}])
    hits = graph.search("zebras")["hits"]
    assert len(hits) == 1 and hits[0]["key"] == "handbook"
    assert graph.schema()["chunks"] > 3
    graph.upsert(nodes=[{"type": "doc", "key": "handbook", "text": "Short now."}])
    assert graph.search("zebras")["hits"] == [] and graph.schema()["chunks"] == 1


def test_neighbours_walk_out_in_and_by_relation(graph):
    seed(graph)
    graph.upsert(edges=[{"from": ACME, "rel": "in_region", "to": {"type": "region", "key": "emea"}}])
    one = graph.neighbours("deal", "d1")
    assert {(n["key"], n["distance"]) for n in one["nodes"]} == {("d1", 0), ("acme", 1)}
    assert one["edges"] == [{"from": DEAL, "rel": "belongs_to", "to": ACME}]
    two = graph.neighbours("deal", "d1", depth=2)
    assert {(n["key"], n["distance"]) for n in two["nodes"]} == {
        ("d1", 0),
        ("acme", 1),
        ("d2", 2),
        ("7", 2),
        ("emea", 2),
    }
    assert len(two["edges"]) == 4
    out = graph.neighbours("deal", "d1", direction="out", depth=3)
    assert {n["key"] for n in out["nodes"]} == {"d1", "acme", "emea"}
    assert {n["key"] for n in graph.neighbours("account", "acme", direction="in")["nodes"]} == {"acme", "d1", "d2", "7"}
    by_rel = graph.neighbours("account", "acme", rel="works_at")
    assert {n["key"] for n in by_rel["nodes"]} == {"acme", "7"}
    capped = graph.neighbours("account", "acme", limit=2)
    assert len(capped["nodes"]) == 3 and len(capped["edges"]) == 2
    assert graph.neighbours("region", "emea", direction="out", depth=3)["nodes"][0]["distance"] == 0
    with pytest.raises(NotFound, match="no region 'apac'"):
        graph.neighbours("region", "apac")


def test_nodes_are_listed_by_type_and_property(graph):
    seed(graph)
    assert [n["key"] for n in graph.nodes("deal")["nodes"]] == ["d2", "d1"]
    won = graph.nodes("deal", where={"stage": "won"})
    assert ([n["key"] for n in won["nodes"]], won["total"]) == (["d1"], 1)
    assert graph.nodes("account", where={"seats": 40, "active": True, "missing": None})["total"] == 1
    assert graph.nodes("account", where={"seats": 41})["total"] == 0
    paged = graph.nodes("deal", limit=1, offset=1)
    assert ([n["key"] for n in paged["nodes"]], paged["total"]) == (["d1"], 2)


def test_the_schema_names_types_properties_sources_and_relations(graph):
    seed(graph)
    schema = graph.schema()
    assert schema["types"] == [
        {"type": "account", "count": 1, "props": ["active", "seats", "tags", "tier"], "sources": ["crm_sync"]},
        {"type": "deal", "count": 2, "props": ["stage"], "sources": ["crm_sync"]},
        {"type": "person", "count": 1, "props": [], "sources": ["crm_sync"]},
    ]
    assert schema["relations"] == [
        {"from": "deal", "rel": "belongs_to", "to": "account", "count": 2},
        {"from": "person", "rel": "works_at", "to": "account", "count": 1},
    ]
    assert (schema["nodes"], schema["edges"]) == (4, 3)


def test_delete_takes_a_nodes_edges_and_words_with_it(graph):
    seed(graph)
    gone = graph.delete(
        nodes=[DEAL, {"type": "deal", "key": "never"}],
        edges=[
            {"from": {"type": "person", "key": "7"}, "rel": "works_at", "to": ACME},
            {"from": DEAL, "rel": "x", "to": DEAL},
        ],
    )
    assert gone == {"nodes": 1, "edges": 1}
    assert graph.node("account", "acme")["in_total"] == 1
    assert [h["key"] for h in graph.search("renewal")["hits"]] == ["7"]
    with pytest.raises(NotFound) as err:
        graph.node("deal", "d1")
    assert err.value.code == "E_GRAPH_NODE"
    with pytest.raises(BadRequest, match="An edge is"):
        graph.delete(edges=["deal:d1"])


@pytest.mark.parametrize(
    ("nodes", "edges", "why"),
    [
        ("x", None, "nodes is a list"),
        (["x"], None, "A node is named"),
        ([{"type": "Deal", "key": "1"}], None, "type is a name"),
        ([{"type": "deal", "key": ""}], None, "key is 1 to 256"),
        ([{"type": "deal", "key": "a\nb"}], None, "key is 1 to 256"),
        ([{"type": "deal", "key": True}], None, "key is 1 to 256"),
        ([{**DEAL, "colour": "red"}], None, "not colour"),
        ([{**DEAL, "title": 5}], None, "title is text"),
        ([{**DEAL, "text": "x" * (1024 * 1024 + 1)}], None, "text is text"),
        ([{**DEAL, "props": []}], None, "props is an object"),
        ([{**DEAL, "props": {"big": "x" * 70000}}], None, "over 64 KB"),
        (None, ["x"], "An edge is"),
        (None, [{"from": DEAL, "rel": "r", "to": ACME, "weight": 1}], "An edge is"),
        (None, [{"from": DEAL, "rel": "r", "to": "acme"}], "An edge's to is named"),
    ],
)
def test_a_misshapen_write_is_refused(graph, nodes, edges, why):
    with pytest.raises(BadRequest, match=why) as err:
        graph.upsert(nodes=nodes, edges=edges)
    assert err.value.code == "E_GRAPH"


@pytest.mark.parametrize(
    ("call", "why"),
    [
        (lambda g: g.search(""), "query is what to look for"),
        (lambda g: g.search(5), "query is what to look for"),
        (lambda g: g.search("x", types="deal"), "types is a list"),
        (lambda g: g.search("x", limit=0), "limit is a whole number from 1 to 50"),
        (lambda g: g.search("x", limit=True), "limit is a whole number"),
        (lambda g: g.nodes("deal", where=["stage"]), "where is"),
        (lambda g: g.nodes("deal", where={'a"b': 1}), "where is"),
        (lambda g: g.nodes("deal", where={"stage": ["won"]}), "where compares"),
        (lambda g: g.nodes("deal", offset=-1), "offset is a whole number from 0"),
        (lambda g: g.neighbours("deal", "d1", direction="up"), "direction is out, in or both"),
        (lambda g: g.neighbours("deal", "d1", depth=4), "depth is a whole number from 1 to 3"),
        (lambda g: g.neighbours("deal", "d1", rel="No"), "rel is a name"),
    ],
)
def test_a_misshapen_read_is_refused(graph, call, why):
    with pytest.raises(BadRequest, match=why):
        call(graph)


def test_a_claim_is_checked_against_the_rules_a_ruleset_node_holds_and_those_given_with_it(graph):
    graph.upsert(nodes=[{"type": "ruleset", "key": "refunds", "title": "Refunds", "props": REFUNDS}])
    asked = {"ruleset": "refunds", "facts": {"amount": 1200}, "claim": "approved"}
    assert graph.do("reason", asked) == {"verdict": "proved"}
    more = {"vars": {"vip": "bool"}, "rules": ["implies(vip, not approved)"]}
    broken = graph.reason("refunds", **more, facts={"amount": 1200, "vip": True})
    assert broken == {
        "verdict": "contradiction",
        "rules": [*REFUNDS["rules"], *more["rules"]],
        "facts": ["amount", "vip"],
    }
    assert graph.reason(vars={"p": "bool"}, claim="p or not p") == {"verdict": "proved"}  # no ruleset: what is given
    with pytest.raises(NotFound) as none:
        graph.reason("nope", claim="approved")
    assert none.value.code == "E_GRAPH_NODE"
    graph.upsert(nodes=[{"type": "ruleset", "key": "bad", "props": {"vars": ["amount"], "rules": "amount > 1"}}])
    with pytest.raises(BadRequest) as bad:
        graph.reason("bad")
    assert bad.value.code == "E_REASON"


def test_text_is_cut_into_passages_at_paragraphs_and_spaces():
    assert chunks("") == [] and chunks("one\n\n\n\ntwo") == ["one\n\ntwo"]
    long = "word " * 500  # one paragraph of 2,500 characters
    cut = chunks(long)
    assert len(cut) == 3 and all(len(c) <= CHUNK for c in cut) and "".join(cut).count("word") == 500
    assert chunks("x" * 2500) == ["x" * 1200, "x" * 1200, "x" * 100]  # no space to cut at
    packed = chunks("a" * 700 + "\n\n" + "b" * 700 + "\n\n" + "c" * 100)
    assert [len(p) for p in packed] == [700, 802]
    assert chunks("short\n\n" + "y" * 1300)[0] == "short"


def test_a_nodes_words_and_a_querys_terms():
    assert words("T", {"a": "x", "n": 2, "flag": True, "list": [1]}, "body") == "T\n\na: x\nn: 2\n\nbody"
    assert words("", {}, "") == ""
    assert match('acme "OR" NEAR(acme') == '"acme" OR "or" OR "near"'
    assert match("...") is None


PROGRAM = {"type": "program", "key": "resolve"}


def test_rrotors_own_types_and_relations_are_refused_to_any_other_writer(graph):
    """docs/concepts/graph.md, rrotor's own nodes: program, dataset and publication, produces, consumes... are written
    by rrotor alone; an operation by name (the API's, a program's ctx.graph) that names one is refused, 403."""
    for asked in (
        ("upsert", {"nodes": [{"type": "dataset", "key": "duck:p/t"}]}),
        ("upsert", {"edges": [{"from": DEAL, "rel": "produces", "to": ACME}]}),
        ("upsert", {"edges": [{"from": DEAL, "rel": "near", "to": {"type": "publication", "key": "1"}}, 7]}),
        ("delete", {"nodes": [PROGRAM]}),
        ("delete", {"edges": [{"from": DEAL, "rel": "supersedes", "to": ACME}]}),
    ):
        with pytest.raises(RrotorError) as refused:
            graph.do(*asked)
        assert (refused.value.status, refused.value.code) == (403, "E_GRAPH_RESERVED")
    assert "rrotor's own to write" in str(refused.value) and graph.schema()["nodes"] == 0
    for misshapen in ({"nodes": "x", "edges": "y"}, {"nodes": ["x"]}):  # not rrotor's: refused for its shape
        with pytest.raises(BadRequest) as bad:
            graph.do("upsert", misshapen)
        assert bad.value.code == "E_GRAPH"


def test_a_ruleset_the_admin_wrote_is_theirs_and_a_programs_own_is_not_among_them(graph):
    """docs/concepts/rules.md: the rules runs and proposals are held to are rulesets the admin wrote (no source); a
    program writes rulesets of its own for ctx.graph.reason, never over one of the admin's, and a caller with no
    program who is not the admin writes none."""
    admins = {"type": "ruleset", "key": "default", "props": {"vars": {}, "rules": []}}
    graph.do("upsert", {"nodes": [admins]}, governs=True)
    mine = {"type": "ruleset", "key": "customer_invoice", "props": REFUNDS}
    graph.do("upsert", {"nodes": [mine]}, source="customer_validate")
    graph.do("upsert", {"edges": [{"from": DEAL, "rel": "held_to", "to": {"type": "ruleset", "key": "deals"}}]}, "p")
    assert graph.governing() == {"default": {"vars": {}, "rules": []}}
    for asked, source in (
        (("upsert", {"nodes": [{**admins, "props": {}}]}), "p"),
        (("delete", {"nodes": [{"type": "ruleset", "key": "default"}]}), "p"),
        (("upsert", {"edges": [{"from": DEAL, "rel": "x", "to": {"type": "ruleset", "key": "default"}}]}), "p"),
        (("upsert", {"nodes": [{"type": "ruleset", "key": "new"}]}), ""),
    ):
        with pytest.raises(RrotorError) as refused:
            graph.do(*asked, source=source)
        assert (refused.value.status, refused.value.code) == (403, "E_GRAPH_RESERVED")
    graph.do("delete", {"nodes": [{"type": "ruleset", "key": "customer_invoice"}]}, source="customer_validate")
    graph.do("delete", {"nodes": [{"type": "ruleset", "key": "default"}]}, governs=True)
    assert graph.governing() == {}


def test_rewire_replaces_a_nodes_edges_by_relation_and_prune_drops_empty_ends(graph):
    """rrotor's own writes: a program's node with its edges `produces` and `consumes` replaced whole, in one
    transaction; an empty node left with no edge pruned, one with props or an edge kept."""
    to = [{"type": "dataset", "key": k} for k in ("duck:a/x", "duck:a/y", "graph:deal")]
    graph.upsert(nodes=[{**to[2], "props": {"kind": "graph"}}], source="rrotor")
    graph.upsert(edges=[{"from": PROGRAM, "rel": "owns", "to": ACME}], source="rrotor")
    graph.rewire(
        {**PROGRAM, "title": "resolve", "props": {"kind": "program"}},
        [{"from": PROGRAM, "rel": "produces", "to": to[0]}, {"from": PROGRAM, "rel": "consumes", "to": to[1]}],
        ("produces", "consumes"),
        "rrotor",
    )
    assert {(e["rel"], e["key"]) for e in graph.node(**PROGRAM)["out"]} == {
        ("owns", "acme"),
        ("produces", "duck:a/x"),
        ("consumes", "duck:a/y"),
    }
    graph.rewire({**PROGRAM}, [{"from": PROGRAM, "rel": "consumes", "to": to[2]}], ("produces", "consumes"), "rrotor")
    node = graph.node(**PROGRAM)
    assert {(e["rel"], e["key"]) for e in node["out"]} == {("owns", "acme"), ("consumes", "graph:deal")}
    assert node["props"] == {"kind": "program"}  # what the second write did not name stays
    assert graph.prune("dataset", ["duck:a/x", "duck:a/y", "graph:deal", "duck:none/z"]) == 2
    assert graph.nodes("dataset")["total"] == 1  # graph:deal: its props, and an edge
    graph.delete(nodes=[PROGRAM])
    assert graph.prune("dataset", ["graph:deal"]) == 0  # its props keep it

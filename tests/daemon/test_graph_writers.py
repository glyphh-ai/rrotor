"""Who wrote what in the graph (rrotord/graph.py, `written` and `purge`): every write kept by its writer, a node's
writers shown, what a program alone wrote counted and pulled, what another writer wrote too kept without its name,
and a graph from before writers were kept taken over by its `source`."""

from __future__ import annotations

import sqlite3

import pytest

from rrotord.errors import BadRequest
from rrotord.graph import Graph

ACME = {"type": "account", "key": "acme"}
DEAL = {"type": "deal", "key": "d1"}
NOTE = {"type": "note", "key": "n1"}
BELONGS = {"from": DEAL, "rel": "belongs_to", "to": ACME}
ABOUT = {"from": NOTE, "rel": "about", "to": ACME}


@pytest.fixture
def graph(tmp_path):
    g = Graph(tmp_path)
    yield g
    g.close()


def seed(g: Graph) -> None:
    """crm_sync writes an account and a deal of it; notes writes a note about the account, and the account's text;
    a person, through the API, retitles the deal."""
    g.upsert(nodes=[{**ACME, "title": "Acme"}, {**DEAL, "title": "Renewal"}], edges=[BELONGS], source="crm_sync")
    g.upsert(nodes=[{**NOTE, "text": "Call them."}, {**ACME, "text": "A note."}], edges=[ABOUT], source="notes")
    g.upsert(edges=[BELONGS], source="notes")
    g.upsert(nodes=[{**DEAL, "title": "Renewal 2027"}])


def test_every_write_is_kept_by_its_writer(graph):
    seed(graph)
    account, deal = graph.node(**ACME), graph.node(**DEAL)
    assert (account["source"], account["writers"]) == ("notes", ["crm_sync", "notes"])
    assert (deal["source"], deal["writers"]) == ("", ["crm_sync"])  # the API's write is under no name
    assert graph.written("crm_sync") == {"nodes": 0, "edges": 0, "shared_nodes": 2, "shared_edges": 1}
    assert graph.written("notes") == {"nodes": 1, "edges": 1, "shared_nodes": 1, "shared_edges": 1}
    assert graph.written("nobody") == {"nodes": 0, "edges": 0, "shared_nodes": 0, "shared_edges": 0}
    with pytest.raises(BadRequest) as caught:
        graph.written("Not A Name")
    assert caught.value.code == "E_GRAPH"


def test_a_purge_pulls_what_a_program_alone_wrote_and_keeps_the_rest(graph):
    seed(graph)
    assert graph.purge("notes") == {"nodes": 1, "edges": 1, "shared_nodes": 1, "shared_edges": 1}
    assert graph.nodes("note")["total"] == 0  # its own node is gone, and the edge from it
    account = graph.node(**ACME)
    assert (account["source"], account["writers"], account["text"]) == ("crm_sync", ["crm_sync"], "A note.")
    assert [(e["rel"], e["key"]) for e in account["in"]] == [("belongs_to", "d1")]  # the shared edge is kept
    assert graph.written("notes") == {"nodes": 0, "edges": 0, "shared_nodes": 0, "shared_edges": 0}
    assert graph.purge("notes") == graph.written("notes")  # again: nothing left to pull
    # what a person wrote too is not a program's alone: the deal stays, the account and the edge go
    assert graph.purge("crm_sync") == {"nodes": 1, "edges": 1, "shared_nodes": 1, "shared_edges": 0}
    deal = graph.node(**DEAL)
    assert (deal["title"], deal["source"], deal["writers"], deal["out"]) == ("Renewal 2027", "", [], [])
    assert graph.schema()["nodes"] == 1
    with pytest.raises(BadRequest):
        graph.purge("")


def test_a_node_an_edge_made_is_its_writers_until_another_writes_it(graph):
    graph.upsert(edges=[BELONGS], source="crm_sync")  # both ends made, empty
    assert graph.written("crm_sync") == {"nodes": 2, "edges": 1, "shared_nodes": 0, "shared_edges": 0}
    graph.upsert(nodes=[{**ACME, "title": "Acme"}], source="accounts")
    assert graph.purge("crm_sync") == {"nodes": 1, "edges": 1, "shared_nodes": 1, "shared_edges": 0}
    assert graph.node(**ACME)["writers"] == ["accounts"] and graph.nodes("deal")["total"] == 0


def test_a_graph_from_before_writers_were_kept_is_taken_over_by_its_source(tmp_path):
    g = Graph(tmp_path)
    g.upsert(nodes=[{**ACME, "title": "Acme"}, DEAL], edges=[BELONGS], source="crm_sync")
    g.close()
    db = sqlite3.connect(g.path)
    db.executescript("delete from node_writers; delete from edge_writers;")  # as an earlier release left it
    db.close()
    again = Graph(tmp_path)
    assert again.written("crm_sync") == {"nodes": 2, "edges": 1, "shared_nodes": 0, "shared_edges": 0}
    again.close()

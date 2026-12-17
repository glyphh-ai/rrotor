"""Exercise the program against real on-disk Ada precedents and the context graph."""

import importlib.util
import json
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from rrotor.ada import Ada as ClientAda
from rrotor.graph import Graph as ClientGraph
from rrotor.testing import Harness
from rrotord.ada import Ada
from rrotord.errors import RrotorError
from rrotord.graph import Graph
from rrotord.manifest import read

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "programs/research/spec_memory"


def module(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


indexer = module(ROOT / "scripts/index_spec.py")
memory = module(SRC / "program.py")


@contextmanager
def open_stores(tmp_path):
    ada, graph = Ada(tmp_path), Graph(tmp_path)

    def api(path, data=None):
        if path == "graph/upsert":
            return graph.do("upsert", data)
        if path == "models":
            return ada.do("create", data) if data else ada.do("models", {})
        _, model, op = path.split("/")
        return ada.do(op, {"model": model, **data})

    def ask(request):
        try:
            value = ada.do(request["ada"], request["args"]) if "ada" in request else graph.do(request["graph"], request)
            return {"status": "done", "data": value}
        except RrotorError as error:
            return {"status": "failed", "data": {"reason": str(error), "code": error.code}}

    try:
        yield api, SimpleNamespace(ada=ClientAda("read", ask), graph=ClientGraph("read", ask))
    finally:
        graph.close()
        ada.close()


@pytest.fixture
def stores(tmp_path):
    with open_stores(tmp_path) as opened:
        yield opened


def test_reopen_without_source_files_or_model(tmp_path):
    source = tmp_path / "checkout"
    docs = source / "docs/reference"
    docs.mkdir(parents=True)
    page = docs / "demo.md"
    page.write_text("# Demo\nA stable document.")
    with open_stores(tmp_path) as (api, _):
        stats = indexer.publish(api, source)
    page.rename(docs / "moved.txt")
    with open_stores(tmp_path) as (_, ctx):
        result = memory.lookup(ctx, {"query": "stable document"}).data
        assert result["index"] == stats["index"]
        assert result["passages"][0]["text"] == "A stable document."


def test_reference_retrieval_and_links(stores):
    api, ctx = stores
    manifest = read(SRC)
    assert manifest.ada_access == manifest.graph == "read"
    assert not manifest.local_model and not manifest.propose
    assert memory.lookup(ctx, {"query": "ctx.recur"}).status == "failed"
    stats = indexer.publish(api)
    assert stats["passages"] == api("models")["models"][0]["precedents"]
    for query, expected in [
        ("glyphh.json", "docs/reference/manifest.md"),
        ("ctx.recur", "src/rrotor/ctx.py"),
        ("ctx.ada.facts", "src/rrotor/ada.py"),
        ("ctx.graph.neighbours", "src/rrotor/graph.py"),
        ("Result.done", "src/rrotor/result.py"),
    ]:
        result = memory.lookup(ctx, {"query": query}).data
        assert len(json.dumps({"result": result})) <= 8192
        first = result["passages"][0]
        assert first["source"].split(":")[0] == expected
        assert query in first["title"]
    hits = memory.lookup(ctx, {"query": "minimal glyphh.json Python program"}).data["passages"]
    assert any('"functions"' in hit["text"] for hit in hits)
    first = memory.lookup(ctx, {"query": "glyphh.json"}).data["passages"][0]
    nxt = memory.lookup(ctx, {"query": first["next"]}).data["passages"]
    assert len(nxt) == 1 and nxt[0]["previous"] == first["key"]
    assert not memory.lookup(ctx, {"query": "p999999"}).data["passages"]


def test_snapshot_isolation_and_retry(stores, tmp_path):
    api, ctx = stores
    docs = tmp_path / "docs/reference"
    docs.mkdir(parents=True)
    page = docs / "one.md"
    page.write_text("# Intro\nOriginal xylophone.")
    api("graph/upsert", {"nodes": [{"type": "other", "key": "p0", "text": "xylophone private"}]})
    first = indexer.publish(api, tmp_path)
    assert indexer.publish(api, tmp_path) == first
    assert api("models")["models"][0]["precedents"] == 1
    page.write_text("# Latest\nReplacement trombone.")

    def interrupted(path, data=None):
        if path == "graph/upsert":
            raise OSError("interrupted")
        return api(path, data)

    with pytest.raises(OSError, match="interrupted"):
        indexer.publish(interrupted, tmp_path)
    lookup = memory.lookup(ctx, {"query": "xylophone"}).data
    assert lookup["index"] == first["index"]
    assert [p["text"] for p in lookup["passages"]] == ["Original xylophone."]
    second = indexer.publish(api, tmp_path)
    assert second["index"] != first["index"]
    assert not memory.lookup(ctx, {"query": "xylophone"}).data["passages"]
    assert memory.lookup(ctx, {"query": "trombone"}).data["passages"][0]["text"] == "Replacement trombone."


def test_discovery_and_lookup_are_separate_model_choices(stores, tmp_path):
    api, ctx = stores
    docs = tmp_path / "docs/reference"
    docs.mkdir(parents=True)
    (docs / "demo.md").write_text("# Demo\nA unique passage about nested calls.")
    indexer.publish(api, tmp_path)
    function = json.loads((SRC / "glyphh.json").read_text())["functions"]["lookup"]
    replies = iter(
        [
            '{"rrotor":"inspect"}',
            '{"rrotor":"spec_memory.lookup","arguments":{"query":"nested calls"}}',
            "done",
        ]
    )
    harness = Harness(
        module(SRC.parent / "local_chat/program.py"),
        tmp_path,
        local_model=lambda _: next(replies),
        found=[{"program": "spec_memory", "function": "lookup", **function}],
        calls={"spec_memory.lookup": lambda inputs: memory.lookup(ctx, inputs).data},
    )
    assert harness.call("answer", {"prompt": "unchanged"}).data == "done"
    first, inspected, recalled = harness.local_model_requests
    assert "spec_memory" not in first["system"] and "turns" not in first
    assert all(request["prompt"] == "unchanged" for request in harness.local_model_requests)
    assert "spec_memory.lookup" in inspected["turns"][0][1]
    assert "unique passage" not in inspected["turns"][0][1]
    assert "unique passage" in recalled["turns"][1][1]
    assert harness.call_calls == [("spec_memory.lookup", {"query": "nested calls"})]

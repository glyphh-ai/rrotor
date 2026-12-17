"""Native heartbeat and independent cognitive cells."""

import importlib.util
from pathlib import Path
from types import ModuleType

from rrotor.testing import Harness
from rrotord.manifest import read

ROOT = Path(__file__).resolve().parents[2] / "programs/cognition"


def load(name: str) -> ModuleType:
    path = ROOT / name
    assert read(path).name == name
    spec = importlib.util.spec_from_file_location(name, path / "program.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_heartbeat_transports_only_the_selected_signal(tmp_path):
    found = [
        {"program": name, "function": fn, "version": 2}
        for name, fn in (("cog_field", "choose"), ("working_memory", "apply"), ("left", "fire"), ("right", "fire"))
    ]
    calls = {
        "cog_field.choose": lambda data: {"cell": "right.fire" if data["memory"]["path"] else "left.fire"},
        "working_memory.apply": lambda data: load("working_memory").apply(None, data),
        "left.fire": {"signal": {"value": "retained"}},
        "right.fire": lambda data: {"answer": data["memory"]["signals"]["left.fire"]["value"]},
    }
    h = Harness(load("heartbeat"), tmp_path, found=found, calls=calls, recurs=10)
    first = h.call("tick", {"prompt": "unchanged"})
    assert first.data["path"] == ["left.fire"] and len(h.recurred) == 1
    # A later change in discovery must not silently change the versions.
    next_run = Harness(load("heartbeat"), tmp_path, calls=calls, loop={"iteration": 2, "id": "x"}, recurs=10)
    last = next_run.call("tick", h.recurred[0])
    assert last.data["answer"] == "retained" and last.data["path"] == ["left.fire", "right.fire"]
    assert next_run.call_versions["right.fire"] == 2 and not next_run.recurred
    assert not h.local_model_requests and not next_run.local_model_requests


def test_heartbeat_refuses_injected_state_or_missing_cells(tmp_path):
    for inputs in ({"prompt": "x", "continuation": {}}, {"prompt": "x"}):
        h = Harness(load("heartbeat"), tmp_path)
        assert h.call("tick", inputs).status == "failed"
        assert not h.call_calls and not h.recurred

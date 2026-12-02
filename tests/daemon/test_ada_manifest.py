"""The manifest's `ada` (docs/architecture.md, 8): read or write, the head's alone in a cluster, never a CLI's, and
carried into an app's manifest when app_publish names it."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from rrotord import apps
from rrotord.manifest import Manifest
from tests.fakes import cli_manifest, manifest


def test_a_program_names_ada_to_ask_or_to_record():
    assert Manifest.model_validate(manifest()).ada is None
    asker = Manifest.model_validate(manifest(ada="read"))
    recorder = Manifest.model_validate(manifest(ada="write"))
    assert (asker.ada, recorder.ada) == ("read", "write")
    assert asker.head_only and asker.writes("start")  # the models are the head's, as the graph is
    assert not Manifest.model_validate(manifest()).head_only
    with pytest.raises(ValidationError, match="'read' or 'write'"):
        Manifest.model_validate(manifest(ada="all"))


def test_a_cli_has_no_ada():
    with pytest.raises(ValidationError, match="a cli runs its command, so it has no ada"):
        Manifest.model_validate(cli_manifest(ada="read"))


def test_an_app_published_with_ada_asks_it():
    data = {"title": "Triage", "ada": "read", "functions": {"decide": {}}}
    made = apps.manifest_of(data, "triage", {"index.html": b"<p>hi</p>"})
    assert made["ada"] == "read" and Manifest.model_validate(made).ada == "read"
    assert "ada" not in apps.manifest_of({"title": "Triage"}, "triage", {"index.html": b"<p>hi</p>"})

"""What a deploy brings in from outside (rrotord/reviews.py, dependencies), and an app's manifest saying what opens
publicly (rrotord/manifest.py, App)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from rrotord import manifest as manifests
from rrotord import policy, reviews
from rrotord.programs import Programs, Version
from tests.fakes import cli_manifest, install, manifest

LOCK = """# a lock, as uv writes one
httpx==0.28.1 \\
    --hash=sha256:aaa
Pydantic_Core[extra]==2.33.2 ; python_version >= "3.12" \\
    --hash=sha256:bbb
--index-url https://pypi.org/simple
"""


def placed(programs: Programs, data: dict[str, Any], sha: str, lock: str | None = None) -> Version:
    made = install(programs, data, "def start(ctx, inputs):\n    pass\n", sha=sha)
    if lock is not None:
        (made.src / "requirements.lock").write_text(lock)
    return made


def test_the_packages_a_lock_pins(tmp_path):
    (tmp_path / "requirements.lock").write_text(LOCK)
    assert reviews.packages(tmp_path) == {"httpx": "0.28.1", "pydantic-core": "2.33.2"}
    assert reviews.packages(tmp_path / "none") == {}


def test_a_first_version_brings_in_everything_it_names(tmp_path):
    programs = Programs(tmp_path)
    made = placed(programs, manifest("p", hosts=["api.example.com"], clis=["gh"]), "a" * 40, LOCK)
    assert reviews.dependencies(None, made) == {
        "packages": {"added": {"httpx": "0.28.1", "pydantic-core": "2.33.2"}},
        "hosts": ["api.example.com"],
        "clis": ["gh"],
    }
    assert reviews.dependencies(None, placed(programs, manifest("q"), "b" * 40)) == {}


def test_an_update_names_only_what_comes_in_new(tmp_path):
    programs = Programs(tmp_path)
    old = placed(programs, manifest("p", hosts=["a.example.com", "b.example.com"]), "a" * 40, LOCK)
    same = placed(programs, manifest("p", hosts=["a.example.com"]), "b" * 40, LOCK)
    assert reviews.dependencies(old, same) == {}  # a host taken away brings nothing in
    lock = LOCK.replace("0.28.1", "0.29.0").replace("Pydantic_Core[extra]", "rich")
    new = placed(programs, manifest("p", hosts=["a.example.com", "c.example.com"]), "c" * 40, lock)
    assert reviews.dependencies(old, new) == {
        "packages": {
            "added": {"rich": "2.33.2"},
            "removed": ["pydantic-core"],
            "changed": {"httpx": ["0.28.1", "0.29.0"]},
        },
        "hosts": ["c.example.com"],
    }


def test_a_clis_install_and_a_pages_libraries_are_brought_in(tmp_path):
    programs = Programs(tmp_path)
    tool = Version("tool", 1, "a" * 40, "", tmp_path / "tool", manifests.Manifest.model_validate(cli_manifest()))
    assert reviews.dependencies(None, tool)["install"]["url"] == "https://example.com/tool.tar.gz"
    assert reviews.dependencies(tool, tool) == {}
    page = {"kind": "app", "app": {"title": "Nous", "libraries": ["https://cdn.example.com"]}}
    made = placed(programs, {"name": "nous", **page}, "b" * 40)
    assert reviews.dependencies(None, made) == {"libraries": ["https://cdn.example.com"]}
    mic = {"title": "Nous", "libraries": ["https://cdn.example.com"], "permissions": ["microphone"]}
    asks = placed(programs, {"name": "nous", "kind": "app", "app": mic}, "c" * 40)
    assert reviews.dependencies(made, asks) == {"permissions": ["microphone"]}  # the microphone waits for the admin


@pytest.mark.parametrize(
    ("app", "why"),
    [
        ({"public": True, "functions": ["a"], "public_functions": ["b"]}, "public_functions are some of"),
        ({"functions": ["a"], "public_functions": ["a"]}, "for a public app"),
        ({"libraries": ["http://cdn.example.com"]}, "libraries"),
        ({"libraries": ["https://cdn.example.com/x.js"]}, "libraries"),
        ({"streams": ["Bad"]}, "streams"),
    ],
)
def test_what_a_public_app_says_is_checked(app, why):
    with pytest.raises(ValidationError, match=why):
        manifests.App.model_validate({"title": "Nous", **app})


def test_a_visitor_is_never_the_rrotor_itself():
    assert policy.caller({"type": "public"}).id == "public"


def test_what_an_update_drops_raises_or_reopens_is_named_too(tmp_path):
    programs = Programs(tmp_path)
    app = {"kind": "app", "app": {"title": "Nous", "roles": ["sales"]}}
    old = placed(programs, {**manifest("p", functions={"start": {"approvals": ["send"]}}), **app}, "a" * 40)
    raised = {"functions": {"start": {}}, "limits": {"seconds": 600, "memory_mb": 512}}
    new = placed(programs, {**manifest("p", **raised), "kind": "app", "app": {"title": "Nous"}}, "b" * 40)
    assert reviews.dependencies(old, new) == {
        "approvals_removed": ["start.send"],
        "limits": {"seconds": [300, 600]},
        "roles": {"from": ["sales"], "to": []},
    }

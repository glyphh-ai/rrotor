"""The program the image carries (programs/glyphh_swarm, which a server calls over the link), deployed at boot as a
built-in after the CLIs a built-in program may name, never over one the person deployed."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import shutil
from pathlib import Path

import pytest

import rrotor
from rrotord import manifest as m
from rrotord.config import Config
from rrotord.deploy import builtin_files
from rrotord.errors import DeployError
from tests.daemon.test_builtin_clis import builtin_folder, daemon, deployer
from tests.fakes import install, manifest

PROGRAMS = Path(__file__).resolve().parents[2] / "programs"
NAMES = ["glyphh_swarm", "review_guard"]


def naming_a_cli(root: Path, name: str = "claude_user") -> Path:
    """A built-in program as an image would carry one that runs a CLI: its manifest names `claude`."""
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "glyphh.json").write_text(json.dumps(manifest(name, clis=["claude"])))
    (folder / "vendor.json").write_text(json.dumps({"vendor": "Acme", "title": "Claude's user", "version": "1"}))
    (folder / "program.py").write_text("def start(ctx, inputs):\n    pass\n")
    (folder / "helper.py").write_text("WORD = 'kept'\n")
    return folder


def test_the_image_carries_these_programs():
    # Induction is installed separately for research. Only the built-ins ship in the image.
    assert {p.parent.name for p in PROGRAMS.glob("*/glyphh.json")} == {*NAMES, "induction"}
    dockerfile = (PROGRAMS.parent / "image" / "Dockerfile").read_text()
    assert set(re.findall(r"programs/([a-z_]+)/", dockerfile)) == set(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_each_builtin_program_has_a_manifest_rrotor_takes_and_a_vendor(name):
    found = m.read(PROGRAMS / name)
    assert found.name == name and found.kind == "program"
    assert found.contract is not None and found.contract.classifications and found.contract.purpose  # discoverable
    vendor = json.loads((PROGRAMS / name / "vendor.json").read_text())
    assert vendor["vendor"] == "Glyphh" and vendor["version"]
    assert [rel for rel, _ in builtin_files(PROGRAMS / name)] == sorted(
        str(p.relative_to(PROGRAMS / name)) for p in (PROGRAMS / name).glob("*.py")
    )


def test_review_guard_reaches_nothing():
    guard = m.read(PROGRAMS / "review_guard")
    assert list(guard.functions) == ["screen"] and not any(f.writes for f in guard.functions.values())
    assert (guard.hosts, guard.secrets, guard.clis, guard.graph, guard.ada, guard.data) == (
        [],
        [],
        [],
        None,
        None,
        False,
    )
    assert guard.egress() == frozenset() and not guard.connections and not guard.schedules


def test_glyphh_swarm_keeps_its_data_and_every_function_of_it_writes():
    swarm = m.read(PROGRAMS / "glyphh_swarm")
    assert set(swarm.functions) == {"turn", "pick", "merge", "reject"} and swarm.data and swarm.optional() == set()
    assert all(f.writes for f in swarm.functions.values())
    assert swarm.limits.memory_mb == 4096  # Claude Code, a child of the turn's worker, has the worker's limit


@pytest.mark.parametrize("name", NAMES)
def test_the_image_carries_every_module_of_a_builtin_program(name):
    dockerfile = (PROGRAMS.parent / "image" / "Dockerfile").read_text()
    for module in (PROGRAMS / name).glob("*.py"):
        assert f"programs/{name}/{module.name}" in dockerfile, f"image/Dockerfile does not copy {module.name}"


def test_a_builtin_programs_files_leave_out_its_tests_caches_and_dotfiles(tmp_path):
    folder = tmp_path / "p"
    for rel in (
        "glyphh.json",
        "vendor.json",
        "program.py",
        "lib/x.py",
        "files/seed.txt",
        "tests/test_p.py",
        "__pycache__/program.pyc",
        "lib/__pycache__/x.pyc",
        ".hidden",
    ):
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(rel)
    assert [rel for rel, _ in builtin_files(folder)] == ["files/seed.txt", "lib/x.py", "program.py"]


async def test_a_builtin_program_is_deployed_once_and_again_when_its_code_changes(tmp_path):
    d = deployer(tmp_path)
    image = tmp_path / "image"
    shutil.copytree(PROGRAMS / "glyphh_swarm", image / "glyphh_swarm")
    first = await d.builtin(image / "glyphh_swarm")
    assert first is not None and first.builtin == {"vendor": "Glyphh", "title": "Glyphh project", "version": "2"}
    assert (first.src / "program.py").is_file() and (first.src / "swarm_turns.py").is_file()
    assert (first.src / "terminal.py").is_file()  # the clone's command log, imported by program.py
    assert not (first.src / "tests").exists() and (first.root / "venv").is_dir()
    assert d.programs.deployed() == [] and d.programs.active("glyphh_swarm") == first
    assert await d.builtin(image / "glyphh_swarm") is None  # the same files: nothing to do
    turns = image / "glyphh_swarm" / "swarm_turns.py"
    turns.write_text(turns.read_text() + "\n# changed\n")
    newer = await d.builtin(image / "glyphh_swarm")
    assert newer is not None and newer.version == 2 and newer.commit_sha != first.commit_sha


async def test_a_builtin_program_waits_for_the_cli_it_names_and_one_the_person_deployed_is_theirs(tmp_path):
    d = deployer(tmp_path)
    user = naming_a_cli(tmp_path / "image")
    with pytest.raises(DeployError, match="names the CLI claude, not on this rrotor"):
        await d.builtin(user)
    assert d.programs.names() == []
    await d.builtin(builtin_folder(tmp_path / "clis", "claude"))
    made = await d.builtin(user)
    assert made is not None and (made.src / "helper.py").is_file()
    install(d.programs, manifest("glyphh_swarm"), "def start(ctx, inputs):\n    pass\n", sha="e" * 40)
    assert await d.builtin(PROGRAMS / "glyphh_swarm") is None
    assert d.programs.active("glyphh_swarm").builtin is None  # type: ignore[union-attr]


async def test_the_daemon_deploys_the_image_programs_at_boot_after_the_clis(tmp_path, short_dir, caplog):
    clis = tmp_path / "clis"
    builtin_folder(clis, "claude")
    image = tmp_path / "image"
    shutil.copytree(PROGRAMS / "glyphh_swarm", image / "glyphh_swarm")
    naming_a_cli(image)
    c = Config(
        tmp_path / "data",
        "local",
        "http://127.0.0.1:1",
        0,
        0,
        None,
        Path(rrotor.__file__).parent,
        short_dir,
        builtin_clis=clis,
        builtin_programs=image,
    )
    alone = daemon(dataclasses.replace(c, data=tmp_path / "alone", builtin_clis=tmp_path / "nowhere"))
    with caplog.at_level("WARNING", logger="rrotor"):
        assert await alone.install_builtin_programs() == ["glyphh_swarm v1"]
    assert "a built-in program was not deployed" in caplog.text  # claude_user: no claude CLI there
    stop = asyncio.Event()
    stop.set()
    with caplog.at_level("INFO", logger="rrotor"):
        await daemon(c).serve(stop)
    assert "built-in program deployed" in caplog.text
    assert await daemon(dataclasses.replace(c, builtin_programs=tmp_path / "none")).install_builtin_programs() == []
    again = await daemon(dataclasses.replace(c, builtin_programs=PROGRAMS)).install_builtin_programs()
    assert again == ["review_guard v1"]  # glyphh_swarm's the same: the guard alone is new


async def test_a_builtin_the_image_no_longer_carries_is_retired_at_the_next_start(tmp_path, short_dir, caplog):
    clis, image = tmp_path / "clis", tmp_path / "image"
    builtin_folder(clis, "claude")
    builtin_folder(clis, "oldcli")
    naming_a_cli(image)
    naming_a_cli(image, "dropped")
    c = Config(
        tmp_path / "data",
        "local",
        "http://127.0.0.1:1",
        0,
        0,
        None,
        Path(rrotor.__file__).parent,
        short_dir,
        builtin_clis=clis,
        builtin_programs=image,
    )
    first = daemon(c)
    await first.install_builtin_clis()
    assert await first.install_builtin_programs() == ["claude_user v1", "dropped v1"]
    install(first.runner.programs, manifest("mine"), "def start(ctx, inputs):\n    pass\n", sha="e" * 40)
    assert first.runner.vault is not None
    first.runner.vault.set("dropped", "TOKEN", "kept for it")
    assert await first.retire_builtins() == []  # the image carries them all
    # the next image carries neither `dropped` nor `oldcli`, nor `claude`, which a built-in program still names
    for gone in (image / "dropped", clis / "oldcli", clis / "claude"):
        shutil.rmtree(gone)
    second = daemon(c)
    with caplog.at_level("WARNING", logger="rrotor"):
        assert await second.retire_builtins() == ["dropped", "oldcli"]
    assert "a built-in the image no longer carries was not retired" in caplog.text  # claude: claude_user runs it
    assert second.runner.programs.names() == ["claude", "claude_user", "mine"]
    assert second.runner.vault is not None and second.runner.vault.names("dropped") == []
    events = second.audit.query({"kind": "program.remove"})["events"]
    assert [(e["program"], e["retired"], e["versions"]) for e in reversed(events)] == [
        ("dropped", True, [1]),
        ("oldcli", True, [1]),
    ]
    # with no image at all (its folders are not there) nothing is retired; and a start says what it retired
    nowhere = dataclasses.replace(c, builtin_clis=tmp_path / "none", builtin_programs=tmp_path / "none")
    assert await daemon(nowhere).retire_builtins() == []
    shutil.rmtree(image / "claude_user")
    stop = asyncio.Event()
    stop.set()
    with caplog.at_level("INFO", logger="rrotor"):
        await daemon(c).serve(stop)
    assert "built-in retired: the image no longer carries it" in caplog.text
    assert second.runner.programs.names() == ["claude", "mine"]  # claude goes at the start after that one
    await second.runner.shutdown()

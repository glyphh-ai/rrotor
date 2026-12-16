"""Offline paired control with a real sandbox and proxy, and a local fixture in place of the vendor."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from tests.fakes import FakeFetch, cli_manifest, install, install_cli, manifest, sha, tarball  # noqa: E402

import rrotor  # noqa: E402
from rrotor_research.checkpoints import Checkpoints  # noqa: E402
from rrotord.config import Config  # noqa: E402
from rrotord.daemon import Daemon  # noqa: E402
from rrotord.runner.record import Records  # noqa: E402
from rrotord.sandbox.probe import probe  # noqa: E402
from rrotord.store import write_json  # noqa: E402

DRIVER = """
from rrotor import CallError, Result

def start(ctx, inputs):
    answer = ctx.call("increment", "start", inputs)
    try:
        advice = ctx.call("advisor", "start", {})
    except CallError as err:
        advice = err.code
    return Result.done([answer, advice])
"""
INCREMENT = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done(inputs["n"] + 1)
"""
ADVISOR = """
from rrotor import Result

def start(ctx, inputs):
    reply = ctx.cli("tool", [])
    return Result.done(reply.stdout.strip() if reply.exit_code == 0 else reply.stderr)
"""
TOOL = """#!/usr/bin/python3
import http.client, json, os
conn = http.client.HTTPConnection("127.0.0.1", 3128, timeout=5)
conn.request("POST", os.environ["FIXTURE_URL"] + "/v1", b"{}")
print(json.load(conn.getresponse())["answer"])
"""
HOST = "fixture.example.org"


async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        header = await reader.readuntil(b"\r\n\r\n")
        if b"x-api-key: test-only" not in header or await reader.readexactly(2) != b"{}":
            return
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
        writer.write(b'{"answer":"fixture","usage":{"input_tokens":3,"output_tokens":4}}')
        await writer.drain()
    finally:
        writer.close()


async def resolve(host: str, port: int) -> list[str]:
    if (host, port) != (HOST, 443):
        raise ValueError("Unexpected endpoint")
    return ["93.184.216.34"]  # test address for the proxy's public-address check, never dialled


def check_records(data: Path, digest: str, mode: str, probes: list[int]) -> dict[str, Any]:
    records = Records(data).all()
    expected = "fixture" if mode == "on" else "E_MODEL_OFF"
    totals = {"model_calls": 0, "inference_tokens": 0, "model_tunnels": 0}
    answers = []
    chains: dict[str, dict[str, tuple[int, int]]] = {}
    for run in records:
        if run.checkpoint != digest or run.model_access != mode or not run.outcome:
            raise RuntimeError(f"Unmatched or incomplete run {run.id}")
        for key in totals:
            totals[key] += run.outcome[key]
        chain = chains.setdefault((run.chain or {}).get("id", run.id), {})
        if run.program in chain:
            raise RuntimeError(f"Duplicate {run.program} in a probe")
        chain[run.program] = (run.outcome["model_calls"], run.outcome["inference_tokens"])
        if run.program == "driver":
            answers.append((run.result or {}).get("data"))
        elif run.status != "done" and (mode != "off" or run.outcome["code"] != "E_MODEL_OFF"):
            raise RuntimeError(f"{run.program} failed: {run.result}")
    layout = dict.fromkeys(("driver", "advisor", "increment"), (0, 0))
    if mode == "on":
        layout["tool"] = (1, 7)
    if len(chains) != len(probes) or any(chain != layout for chain in chains.values()):
        raise RuntimeError(f"Unexpected chain membership or inference attribution in {mode} arm")
    calls = len(probes) if mode == "on" else 0
    if answers != [[n + 1, expected] for n in probes] or len(records) != 3 * len(probes) + calls:
        raise RuntimeError(f"Unexpected {mode} arm: {answers}, {len(records)} records")
    if totals != {"model_calls": calls, "inference_tokens": calls * 7, "model_tunnels": 0}:
        raise RuntimeError(f"Unexpected {mode} counts: {totals}")
    return {"probes": len(answers), "runs": len(records), **totals}


async def arm(root: Path, path: Path, digest: str, mode: str, probes: list[int]) -> dict[str, Any]:
    data = root / "data"
    await Checkpoints(data, research=True).restore(path, digest)
    config = Config(
        data, "local", "http://127.0.0.1:1", 0, 0, "ab" * 32, Path(rrotor.__file__).parent, root, research=True
    )
    runner = Daemon(config, await probe()).runner
    try:
        if runner.guard is None or runner.vault is None:
            raise RuntimeError("Missing guard or fixture vault")
        grants = [{"id": f"g-{n}", "to": "*", "action": "call", "on": {"program": n}} for n in ("increment", "advisor")]
        runner.guard.access.set_plan({"grants": grants}, "check")
        archive = tarball({"tool/bin/tool": TOOL}, {"tool/bin/tool": 0o755})
        url = "https://example.org/tool.tar.gz"
        key = {"secret": "KEY", "host": HOST, "header": "x-api-key", "env": "FIXTURE_KEY", "base_url": "FIXTURE_URL"}
        cli = cli_manifest(cli={"keys": [key], "install": {"url": url, "sha256": sha(archive)}}, secrets=["KEY"])
        installed = await install_cli(runner.programs, cli, FakeFetch({url: archive}))
        (installed.venv / "bin").mkdir()
        (installed.venv / "bin/python").symlink_to("/usr/bin/python3")
        runner.vault.set("tool", "KEY", "test-only")
        socket = root / "fixture.sock"

        async def local(address: str, host: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            return await asyncio.open_unix_connection(socket)

        runner.proxy.resolver = resolve
        runner.proxy.secure = local
        async with await asyncio.start_unix_server(respond, socket):
            for n in probes:
                await asyncio.wait_for(runner.call(program="driver", function="start", inputs={"n": n}, model=mode), 30)
    finally:
        await runner.shutdown()
    return check_records(data, digest, mode, probes)


async def check(root: Path, count: int) -> dict[str, Any]:
    source = Checkpoints(root / "source", research=True)
    functions = {"start": {"calls": ["increment.start", "advisor.start"]}}
    for spec, code in [
        (manifest("driver", functions=functions), DRIVER),
        (manifest("increment", trajectory=True), INCREMENT),
        (manifest("advisor", clis=["tool"]), ADVISOR),
    ]:
        version = install(source.programs, spec, code)
        write_json(version.src / "glyphh.json", spec)
    path = root / "network.bundle"
    digest = source.export(["driver", "increment", "advisor"], path)
    probes = [0, 7, 19, *range(20, 17 + count)][:count]
    arms = {mode: await arm(root / mode, path, digest, mode, probes) for mode in ("on", "off")}
    return {"checkpoint": digest, "provider": "offline fixture", **arms}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probes", type=int, default=3)
    count = parser.parse_args().probes
    if count < 1:
        parser.error("Use at least one probe")
    with tempfile.TemporaryDirectory(prefix="rr-") as directory:
        print(json.dumps(asyncio.run(check(Path(directory), count))))

"""A program's ctx.duck and ctx.catalog on the runner's side of the channel: a worker with neither to serve refuses
each, by its own code."""

from __future__ import annotations

from rrotord.runner.launch import Spec
from rrotord.runner.worker import Worker
from tests.daemon.runner.test_worker import Script

ASKS = (
    "import json\n"
    "os.write(fd, json.dumps({'op': 'duck', 'id': 1, 'duck': 'tables'}).encode() + b'\\n')\n"
    "os.write(fd, json.dumps({'op': 'catalog', 'id': 2, 'catalog': 'list'}).encode() + b'\\n')\n"
    "got = b''\n"
    "while got.count(b'\\n') < 2:\n"
    "    got += os.read(fd, 4096)\n"
    "os.write(fd, json.dumps({'op': 'result', 'got': got.decode()}).encode() + b'\\n')"
)


async def test_a_worker_with_no_duckdb_and_no_catalog_to_serve_refuses():
    w = await Worker.start(Script(ASKS), lambda fd: Spec(None, None, fd), lambda m: None)  # type: ignore[arg-type]
    message = await w.next(5)
    assert message is not None and "This run has no DuckDB." in message["got"]
    assert "duck_result" in message["got"] and "This run has no catalog." in message["got"]
    await w.stop()

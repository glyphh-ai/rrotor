"""A program's ctx.ada on the runner's side of the channel: served, answered by its id as `ada_result`; a worker with
no Ada to serve refuses; one whose Ada breaks is still answered."""

from __future__ import annotations

import json
from typing import Any

from rrotord.runner.launch import Spec
from rrotord.runner.worker import Worker
from tests.daemon.runner.test_worker import Script
from tests.daemon.runner.test_worker_graph import refuses

ADA_ASK = (
    "import json\n"
    "for n in (1, 2):\n"
    "    os.write(fd, json.dumps({'op': 'ada', 'id': n, 'ada': 'models', 'args': {}}).encode() + b'\\n')\n"
    "got = b''\n"
    "while got.count(b'\\n') < 2:\n"
    "    got += os.read(fd, 4096)\n"
    "os.write(fd, json.dumps({'op': 'result', 'got': got.decode()}).encode() + b'\\n')"
)


async def test_a_programs_ctx_ada_is_served_and_answered_by_its_id():
    async def ada(ask: dict[str, Any]) -> dict[str, Any]:
        if ask["id"] == 2:
            raise RuntimeError("broke")
        return {"status": "done", "data": {"asked": ask["ada"]}}

    w = await Worker.start(Script(ADA_ASK), lambda fd: Spec(None, None, fd), lambda m: None, refuses, refuses, ada)  # type: ignore[arg-type]
    message = await w.next(5)
    assert message is not None
    answers = sorted((json.loads(line) for line in message["got"].splitlines()), key=lambda a: a["id"])
    assert answers[0] == {"op": "ada_result", "id": 1, "result": {"status": "done", "data": {"asked": "models"}}}
    assert answers[1]["result"]["data"] == {"code": "E_ADA", "reason": "broke"}
    await w.stop()


async def test_a_worker_with_no_ada_to_serve_refuses():
    w = await Worker.start(Script(ADA_ASK), lambda fd: Spec(None, None, fd), lambda m: None)  # type: ignore[arg-type]
    message = await w.next(5)
    assert message is not None and "This run has no Ada." in message["got"]
    await w.stop()

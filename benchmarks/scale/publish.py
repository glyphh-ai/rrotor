"""The app benchmarks/scale loads (README.md, "The app"), published to a rrotor with its admin's runtime key:

RROTOR_TOKEN=... uv run python benchmarks/scale/publish.py https://rrotor-scale.fly.dev
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

PROGRAM = '''
import time

from rrotor import Result

DOC = {"rows": [{"n": i, "label": "row %d" % i} for i in range(60)]}  # about 2 KB


def read(ctx, inputs):
    return Result.done(DOC)


def slow(ctx, inputs):
    time.sleep(0.2)
    return Result.done({"slept": 0.2})


def tick(ctx, inputs):
    """Each minute: one event a second, and `board` published each time."""
    began = time.monotonic()
    for i in range(58):
        ctx.emit("tick", n=i)
        ctx.publish("board", {**DOC, "n": i})
        time.sleep(max(0.0, began + i + 1 - time.monotonic()))
    return Result.done({"ticks": 58})
'''

PAGE = """<!doctype html><html><head><link rel="stylesheet" href="app.css"></head>
<body><h1>Scale board</h1><pre id="out"></pre><script src="app.js"></script></body></html>"""

BODY = {
    "name": "scale_board",
    "title": "Scale board",
    "description": "The app benchmarks/scale loads",
    "public": True,
    "public_functions": ["read", "slow"],
    "files": {"index.html": PAGE, "app.css": "body{font:14px sans-serif}" * 40, "app.js": "// app\n" * 300},
    "functions": {
        "read": {"description": "A 2 KB document", "writes": False, "cache": {"seconds": 5, "stale": 30}},
        "slow": {"description": "200 ms of work", "writes": False},
        "tick": {"description": "A minute of events", "writes": False},
    },
    "program": PROGRAM,
    "limits": {"seconds": 70, "memory_mb": 128},
    "schedules": [{"function": "tick", "cron": "* * * * *", "name": "each_minute"}],
}


def main() -> None:
    base = sys.argv[1].rstrip("/")
    request = urllib.request.Request(
        f"{base}/v1/apps",
        data=json.dumps(BODY).encode(),
        headers={"Authorization": f"Bearer {os.environ['RROTOR_TOKEN']}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as res:  # noqa: S310  (the rrotor named)
        print(res.status, res.read().decode()[:400])


if __name__ == "__main__":
    main()

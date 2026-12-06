"""The load for benchmarks/scale (README.md): followers of an app's events, open-loop reads at a fixed rate, and a
burst of uncached calls, against a public app's URL. Prints one JSON summary; keeps every sample with --raw.

    uv run python benchmarks/scale/load.py https://rrotor-scale.fly.dev/apps/scale_board/ \
        --followers 5000 --rate 500 --burst 0 --seconds 1800

Run it on machines near the target, each under 50% CPU: two of them, each with half the followers and the rate,
make the bar's load."""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import random
import resource
import statistics
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp
from yarl import URL

READS = (("call/read", 0.4), ("state/board", 0.4), ("", 0.1), ("app.css", 0.05), ("app.js", 0.05))
TIMEOUT = 5.0


@dataclass
class Tally:
    latencies: dict[str, list[float]] = field(default_factory=dict)
    statuses: dict[str, dict[str, int]] = field(default_factory=dict)
    delays: list[float] = field(default_factory=list)
    followers_open: int = 0
    followers_dropped: int = 0
    followers_refused: dict[str, int] = field(default_factory=dict)
    events: int = 0
    late: int = 0  # behind the schedule: the client, not the server, fell behind
    burst: dict[str, int] = field(default_factory=dict)

    def note(self, kind: str, status: str, seconds: float) -> None:
        self.latencies.setdefault(kind, []).append(seconds)
        counts = self.statuses.setdefault(kind, {})
        counts[status] = counts.get(status, 0) + 1


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * p))] * 1000, 1)


async def door(session: aiohttp.ClientSession, url: str) -> str:
    """A visitor's pass: the app's door redirects to its address under the pass; that address is kept."""
    async with session.get(url, allow_redirects=False) as res:
        where = res.headers.get("Location")
        if res.status != 302 or not where:
            raise RuntimeError(f"the door answered {res.status}")
    return str(res.url.join(URL(where)))


async def follow(session: aiohttp.ClientSession, at: str, tally: Tally, stop: asyncio.Event) -> None:
    try:
        async with session.get(at + "events", timeout=aiohttp.ClientTimeout(total=None, sock_read=60)) as res:
            if res.status != 200:
                tally.followers_refused[str(res.status)] = tally.followers_refused.get(str(res.status), 0) + 1
                return
            tally.followers_open += 1
            try:
                while not stop.is_set():
                    line = await res.content.readline()
                    if not line:
                        tally.followers_dropped += 1
                        return
                    if line.startswith(b"data: "):
                        event = json.loads(line[6:])
                        at_ = dt.datetime.fromisoformat(event["at"]).timestamp()
                        tally.delays.append(time.time() - at_)
                        tally.events += 1
            finally:
                tally.followers_open -= 1
    except (aiohttp.ClientError, TimeoutError) as err:
        tally.followers_refused[type(err).__name__] = tally.followers_refused.get(type(err).__name__, 0) + 1


async def read(session: aiohttp.ClientSession, at: str, path: str, tally: Tally, etags: dict[str, str]) -> None:
    headers = {"If-None-Match": etags[path]} if path in etags and random.random() < 0.5 else {}
    began = time.monotonic()
    try:
        method = session.post if path.startswith("call/") else session.get
        async with method(at + path, headers=headers, timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as res:
            await res.read()
            if res.headers.get("ETag"):
                etags[path] = res.headers["ETag"]
            status = str(res.status)
    except (aiohttp.ClientError, TimeoutError) as err:
        status = type(err).__name__
    tally.note(path or "page", status, time.monotonic() - began)


async def reads(sessions: list[tuple[aiohttp.ClientSession, str]], rate: float, seconds: float, tally: Tally) -> None:
    """Open loop: `rate` reads a second whatever the answers' times, each from a visitor drawn at random."""
    paths, weights = zip(*READS, strict=True)
    etags: dict[str, str] = {}
    tasks: set[asyncio.Task[None]] = set()
    start, n = time.monotonic(), 0
    while (elapsed := time.monotonic() - start) < seconds:
        due = int(elapsed * rate)
        if n < due - rate:  # more than a second behind: the client cannot keep up
            tally.late += due - n
            n = due
        while n < due:
            session, at = random.choice(sessions)
            task = asyncio.create_task(read(session, at, random.choices(paths, weights)[0], tally, etags))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            n += 1
        await asyncio.sleep(0.005)
    await asyncio.gather(*tasks)


async def burst(sessions: list[tuple[aiohttp.ClientSession, str]], rate: float, seconds: float, tally: Tally) -> None:
    async def one(session: aiohttp.ClientSession, at: str) -> None:
        try:
            async with session.post(at + "call/slow", timeout=aiohttp.ClientTimeout(total=60)) as res:
                body = await res.json(content_type=None)
                key = body.get("status") or body.get("error", {}).get("code") or str(res.status)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            key = type(err).__name__
        tally.burst[key] = tally.burst.get(key, 0) + 1

    tasks = []
    for i in range(int(rate * seconds)):
        tasks.append(asyncio.create_task(one(*sessions[i % len(sessions)])))
        await asyncio.sleep(1 / rate)
    await asyncio.gather(*tasks)


async def main(args: argparse.Namespace) -> dict[str, Any]:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(hard, 1_000_000), hard))
    tally, stop = Tally(), asyncio.Event()
    connector = aiohttp.TCPConnector(limit=0, ttl_dns_cache=300)
    async with aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar()) as session:
        visitors = [(session, await door(session, args.url)) for _ in range(args.visitors)]
        followers = []
        for i in range(args.followers):  # ramped: `ramp` seconds for all of them
            followers.append(asyncio.create_task(follow(session, visitors[i % len(visitors)][1], tally, stop)))
            await asyncio.sleep(args.ramp / max(args.followers, 1))
        began = time.monotonic()
        work = [reads(visitors, args.rate, args.seconds, tally)] if args.rate else []
        if args.burst:
            work.append(burst(visitors, args.burst, args.burst_seconds, tally))
        await asyncio.gather(*work, asyncio.sleep(args.seconds))
        held = tally.followers_open
        stop.set()
        for task in followers:
            task.cancel()
        await asyncio.gather(*followers, return_exceptions=True)
    every = [v for vs in tally.latencies.values() for v in vs]
    statuses: dict[str, int] = {}
    for counts in tally.statuses.values():
        for k, v in counts.items():
            statuses[k] = statuses.get(k, 0) + v
    total = sum(statuses.values())
    errors = sum(v for k, v in statuses.items() if k not in ("200", "304"))
    return {
        "seconds": round(time.monotonic() - began, 1),
        "followers": {
            "asked": args.followers,
            "open_at_end": held,
            "dropped": tally.followers_dropped,
            "refused": tally.followers_refused,
            "events": tally.events,
            "delay_p50_ms": pct(tally.delays, 0.5),
            "delay_p99_ms": pct(tally.delays, 0.99),
            "delay_over_2s": sum(d > 2 for d in tally.delays),
        },
        "reads": {
            "done": total,
            "per_second": round(total / args.seconds, 1) if args.seconds else 0,
            "p50_ms": pct(every, 0.5),
            "p99_ms": pct(every, 0.99),
            "error_rate": round(errors / total, 5) if total else None,
            "statuses": statuses,
            "by_path": {k: {"p99_ms": pct(v, 0.99), "n": len(v)} for k, v in tally.latencies.items()},
            "client_late": tally.late,
            "mean_ms": round(statistics.mean(every) * 1000, 1) if every else None,
        },
        "burst": tally.burst,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("url", help="the public app's door, e.g. https://host/apps/scale_board/")
    parser.add_argument("--followers", type=int, default=0)
    parser.add_argument("--visitors", type=int, default=50, help="passes taken, the load spread over them")
    parser.add_argument("--rate", type=float, default=0, help="reads a second")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--ramp", type=float, default=60, help="seconds to open every follower")
    parser.add_argument("--burst", type=float, default=0, help="uncached calls a second")
    parser.add_argument("--burst-seconds", type=float, default=60)
    print(json.dumps(asyncio.run(main(parser.parse_args())), indent=2))

"""Which machine serves another rrotor's host, asked of the Cloud: only on Fly, linked, under its own domain; each
answer kept a minute (a miss ten seconds); nothing asked without the runtime's own token; an odd answer is none."""

from __future__ import annotations

import dataclasses
import uuid
from pathlib import Path
from typing import Any

from rrotord import config as cfg
from rrotord.link.credentials import Credentials
from rrotord.route import KEEP, Router, routes, under

TOKEN = "tok_" + "a" * 20


class Cloud:
    def __init__(self, answers: list[tuple[int, Any] | OSError]) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, dict[str, str], dict[str, Any]]] = []

    async def post(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> tuple[int, Any]:
        self.calls.append((url, headers, body))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def credentials(tmp_path: Path, token: str | None = TOKEN) -> Credentials:
    c = Credentials(tmp_path)
    if token:
        c.set(str(uuid.uuid4()), token)
    return c


async def test_a_machine_is_kept_a_minute_and_a_miss_ten_seconds(tmp_path):
    now = [100.0]
    cloud = Cloud(
        [(200, {"machine_id": "a1b2c3d4e5f6a7"}), (404, {"error": {}}), (200, {"machine_id": "0f0f0f0f0f0f0f"})]
    )
    r = Router("https://glyphh.example.com/", credentials(tmp_path), cloud.post, clock=lambda: now[0])
    assert await r.machine("beta.glyphh.app") == "a1b2c3d4e5f6a7"
    assert await r.machine("beta.glyphh.app") == "a1b2c3d4e5f6a7"
    url = "https://glyphh.example.com/v1/runtime/route"
    assert cloud.calls == [(url, {"Authorization": f"Bearer {TOKEN}"}, {"host": "beta.glyphh.app"})]
    assert await r.machine("new.glyphh.app") is None and len(cloud.calls) == 2
    now[0] += 11
    assert await r.machine("new.glyphh.app") == "0f0f0f0f0f0f0f" and len(cloud.calls) == 3  # a miss is asked again
    assert await r.machine("beta.glyphh.app") == "a1b2c3d4e5f6a7" and len(cloud.calls) == 3  # the minute is not up


async def test_no_runtime_token_the_cloud_down_or_an_odd_answer_is_none(tmp_path):
    cloud = Cloud([])
    assert await Router("https://c", credentials(tmp_path, None), cloud.post).machine("b.glyphh.app") is None
    assert cloud.calls == []
    odd = (OSError("down"), (500, None), (200, "junk"), (200, {"machine_id": 7}), (200, {"machine_id": "NOT-AN-ID"}))
    for answer in odd:
        assert await Router("https://c", credentials(tmp_path), Cloud([answer]).post).machine("b.glyphh.app") is None


async def test_a_renamed_rrotors_old_host_is_moved_only_to_a_host_under_the_same_domain(tmp_path):
    answers = {
        "spike.glyphh.app": {"machine_id": "a1b2c3d4e5f6a7", "moved_to": "nous.glyphh.app"},
        "away.glyphh.app": {"machine_id": "a1b2c3d4e5f6a7", "moved_to": "evil.example.com"},  # another domain
        "deep.glyphh.app": {"machine_id": "a1b2c3d4e5f6a7", "moved_to": "a.b.glyphh.app"},  # not one label under
        "loop.glyphh.app": {"machine_id": "a1b2c3d4e5f6a7", "moved_to": "loop.glyphh.app"},  # itself
        "odd.glyphh.app": {"machine_id": "a1b2c3d4e5f6a7", "moved_to": 7},
        "lost.glyphh.app": {"moved_to": "nous.glyphh.app"},  # no machine: no answer at all
    }
    for host, body in answers.items():
        r = Router("https://c", credentials(tmp_path), Cloud([(200, body)]).post)
        found = await r.served(host)
        moved = found.moved_to
        assert moved == ("nous.glyphh.app" if host == "spike.glyphh.app" else None), host
        assert found.machine == (None if host == "lost.glyphh.app" else "a1b2c3d4e5f6a7"), host
    cloud = Cloud([(200, answers["spike.glyphh.app"])])
    r = Router("https://c", credentials(tmp_path), cloud.post)
    assert await r.moved("spike.glyphh.app") == "nous.glyphh.app"
    assert await r.machine("spike.glyphh.app") == "a1b2c3d4e5f6a7" and len(cloud.calls) == 1  # one answer, kept


async def test_past_the_answers_kept_the_oldest_tenth_goes(tmp_path):
    now = [0.0]
    cloud = Cloud([(404, None)] * (KEEP + 1))
    r = Router("https://c", credentials(tmp_path), cloud.post, clock=lambda: now[0])
    for n in range(KEEP + 1):
        now[0] += 0.001
        await r.machine(f"h{n}.glyphh.app")
    assert len(r.answers) == KEEP + 1 - KEEP // 10 and "h0.glyphh.app" not in r.answers


def test_a_host_is_one_label_under_the_domain():
    assert under("Beta.Glyphh.App.:443", "glyphh.app") == "beta.glyphh.app"
    for host in ("glyphh.app", "a.b.glyphh.app", "beta.glyphh.app.evil.com", "be_ta.glyphh.app", "x.example.com"):
        assert under(host, "glyphh.app") is None, host


def test_only_a_rrotor_glyphh_hosts_on_fly_routes(tmp_path):
    env = {
        "RROTOR_MODE": "self",
        "RROTOR_DATA": str(tmp_path),
        "RROTOR_SERVER": "https://api.glyphh.ai",
        "RROTOR_PUBLIC_HOST": "acme.glyphh.app",
        "FLY_MACHINE_ID": "3d8f1a2b3c4d5e",
    }
    on = cfg.load(env)
    assert routes(on)
    assert not routes(cfg.load({k: v for k, v in env.items() if k != "FLY_MACHINE_ID"}))  # not on Fly
    assert not routes(cfg.load(env | {"RROTOR_LINK": "off"}))  # no Cloud to ask
    assert not routes(cfg.load(env | {"RROTOR_PUBLIC_HOST": "rrotor.acme.com"}))  # its own domain
    assert not routes(dataclasses.replace(on, mode="hosted"))  # a hosted rrotor's address is its machine

"""Inference metered, and held to budgets (docs/concepts/inference.md). The egress proxy reads each response of a
keyed host (a CLI's vendor key, set by the proxy: rrotord/proxy.py) as it passes to the run, never holding it back:
the tokens its usage says (Anthropic's `usage`, in JSON or its stream's `message_start` and `message_delta`;
OpenAI's `prompt_tokens` and `completion_tokens`, or `input_tokens` and `output_tokens`; Gemini's `usageMetadata`)
are counted to the run, its program (the one that ran the CLI, else the CLI), its owner and the day (UTC).

Budgets, each unset by default: the tokens of a day (`RROTOR_INFERENCE_DAILY_TOKENS`), of one person's day
(`RROTOR_INFERENCE_PERSON_DAILY_TOKENS`) and of one run (`RROTOR_INFERENCE_RUN_TOKENS`). Once one is spent, the proxy
answers the next request 429 without sending it, an audit event `inference.refused`, and the run fails
`E_INFERENCE_BUDGET`. A response under way is never cut: a budget is checked before a request, so the last one may
end past it.

Kept in `/data/inference.json`: each day's tokens (the newest DAYS_KEPT days), by person and their programs, and
each run's (the newest RUNS_KEPT runs). Node-local, as the proxy is: a cluster's nodes each keep and hold their own."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rrotord.store import read_json, write_json

DAYS_KEPT, RUNS_KEPT = 90, 10_000
HEAD_MAX, JSON_MAX, LINE_MAX = 64 * 1024, 8 * 1024 * 1024, 1024 * 1024  # what of a response is read to meter it
# the usage's fields, as the vendors name them: what was read (the prompt, the cache) and what was written
INPUT = ("input_tokens", "prompt_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "promptTokenCount")
OUTPUT = ("output_tokens", "completion_tokens", "candidatesTokenCount", "thoughtsTokenCount")


def _whole(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def usage_of(said: Any) -> tuple[int, int] | None:
    """The tokens (read, written) one JSON object of a response says it used: a whole response, or one event of a
    stream (Anthropic's `message_start` holds them in its `message`, OpenAI's `response.completed` in its
    `response`); None when it says none."""
    if not isinstance(said, dict):
        return None
    found = [said.get("usage"), said.get("usageMetadata")]
    found += [inner.get("usage") for inner in (said.get("message"), said.get("response")) if isinstance(inner, dict)]
    for held in found:
        if isinstance(held, dict):
            return sum(_whole(held.get(k)) for k in INPUT), sum(_whole(held.get(k)) for k in OUTPUT)
    return None


class Reading:
    """One response, read as it passes (`feed`), for the tokens it used (`used`): its head, then its body (chunked
    or not); a stream of server-sent events line by line, the most each of its events says (the vendors' counts
    grow as a stream goes: Anthropic's `message_delta` says the tokens written so far), or one JSON body whole (at
    most JSON_MAX). Nothing it reads is held back from the run."""

    def __init__(self) -> None:
        self.head, self.headed, self.chunked, self.stream = bytearray(), False, False, False
        self.body, self.lines, self.pending = bytearray(), bytearray(), bytearray()
        self.left = self.skip = 0  # chunked: the bytes of the chunk still to come, the CRLF after it to skip
        self.ended = False  # nothing more is read: its last chunk came, or it could not be read
        self.over = False  # a JSON body past JSON_MAX: not read
        self.read, self.written = 0, 0

    def feed(self, data: bytes) -> None:
        if self.ended:
            return
        if not self.headed:
            self.head += data
            end = self.head.find(b"\r\n\r\n")
            if end < 0:
                self.ended = len(self.head) > HEAD_MAX
                return
            data, fields = bytes(self.head[end + 4 :]), bytes(self.head[:end]).decode("latin-1").lower().split("\r\n")
            self.headed = True
            for line in fields[1:]:
                name, _, value = line.partition(":")
                if name.strip() == "transfer-encoding" and "chunked" in value:
                    self.chunked = True
                if name.strip() == "content-type" and "text/event-stream" in value:
                    self.stream = True
        self._body(self._dechunked(data) if self.chunked else data)

    def _dechunked(self, data: bytes) -> bytes:
        held, out = self.pending, bytearray()
        held += data
        while True:  # until it needs more, or the last chunk came
            if self.skip:
                n = min(self.skip, len(held))
                del held[:n]
                self.skip -= n
                if self.skip:
                    break
            if self.left == 0:
                end = held.find(b"\r\n")
                if end < 0:
                    break
                size = bytes(held[:end]).split(b";")[0].strip()
                del held[: end + 2]
                try:
                    self.left = int(size, 16)
                except ValueError:
                    self.left = 0
                if self.left == 0:  # the last chunk, or one that does not read
                    self.ended = True
                    break
            n = min(self.left, len(held))
            if n == 0:
                break
            out += held[:n]
            del held[:n]
            self.left -= n
            if self.left == 0:
                self.skip = 2
        return bytes(out)

    def _body(self, data: bytes) -> None:
        if not self.stream:
            if len(self.body) + len(data) <= JSON_MAX:
                self.body += data
            else:
                self.ended = self.over = True
            return
        self.lines += data
        *whole, rest = bytes(self.lines).split(b"\n")
        self.lines = bytearray(rest if len(rest) <= LINE_MAX else b"")
        for line in whole:
            if line.startswith(b"data:"):
                self._seen(line[5:])

    def _seen(self, text: bytes) -> None:
        try:
            said = usage_of(json.loads(text))
        except ValueError:
            return
        if said is not None:
            self.read, self.written = max(self.read, said[0]), max(self.written, said[1])

    def used(self) -> tuple[int, int]:
        """The tokens (read, written) the response said it used; (0, 0) when it said none that could be read."""
        if not self.stream and self.headed and not self.over:
            self._seen(bytes(self.body))
        return self.read, self.written


class Inference:
    """The tokens metered, each day's and each run's, and the budgets they are held to."""

    def __init__(
        self,
        data: Path,
        daily: int | None = None,
        person_daily: int | None = None,
        run: int | None = None,
        today: Callable[[], dt.date] | None = None,
    ) -> None:
        self.path = data / "inference.json"
        self.daily, self.person_daily, self.run = daily, person_daily, run
        self._today = today or (lambda: dt.datetime.now(dt.UTC).date())
        kept = read_json(self.path) or {}
        # {day: {input, output, people: {owner: {input, output, programs: {program: {input, output}}}}}}
        self.days: dict[str, dict[str, Any]] = dict(kept.get("days") or {})
        self.runs: dict[str, dict[str, Any]] = dict(
            kept.get("runs") or {}
        )  # {run: {program, owner, day, input, output}}

    def budgets(self) -> dict[str, int | None]:
        return {"daily": self.daily, "person_daily": self.person_daily, "run": self.run}

    def add(self, run_id: str, program: str, owner: str, read: int, written: int) -> None:
        """A response's tokens, counted to its run, program, owner and today."""
        if not read and not written:
            return
        day = self._today().isoformat()
        held = self.days.setdefault(day, {"input": 0, "output": 0, "people": {}})
        person = held["people"].setdefault(owner, {"input": 0, "output": 0, "programs": {}})
        own = person["programs"].setdefault(program, {"input": 0, "output": 0})
        ran = self.runs.setdefault(run_id, {"program": program, "owner": owner, "day": day, "input": 0, "output": 0})
        for each in (held, person, own, ran):
            each["input"] += read
            each["output"] += written
        for old in sorted(self.days)[:-DAYS_KEPT]:
            del self.days[old]
        for old in list(self.runs)[:-RUNS_KEPT]:
            del self.runs[old]
        write_json(self.path, {"days": self.days, "runs": self.runs})

    def spent(self, run_id: str, owner: str) -> str | None:
        """Which budget is spent, said for the run's log; None while each has tokens left."""
        day = self.days.get(self._today().isoformat()) or {}
        person = (day.get("people") or {}).get(owner) or {}
        held = (
            ("today's", self.daily, total(day)),
            (f"{owner}'s today", self.person_daily, total(person)),
            ("this run's", self.run, total(self.runs.get(run_id) or {})),
        )
        for name, budget, used in held:
            if budget is not None and used >= budget:
                return f"The inference budget is spent: {name} {budget} tokens."
        return None

    def tokens(self) -> dict[str, int]:
        """Each run's tokens, by its id (history's counts)."""
        return {run: total(held) for run, held in self.runs.items()}

    def view(self, owner: str | None) -> dict[str, Any]:
        """The days, the newest first, with the budgets: each day's tokens, its people's and its programs' (`owner`
        None: the admin's view, all of it); a person's own alone (their tokens, and their programs')."""
        days = []
        for day, held in sorted(self.days.items(), reverse=True):
            if owner is None:
                programs: dict[str, dict[str, int]] = {}
                for person in held["people"].values():
                    for name, used in person["programs"].items():
                        add = programs.setdefault(name, {"input": 0, "output": 0})
                        add["input"], add["output"] = add["input"] + used["input"], add["output"] + used["output"]
                people = {k: {"input": v["input"], "output": v["output"]} for k, v in held["people"].items()}
                days.append({"day": day, **counted(held), "people": people, "programs": programs})
            elif owner in held["people"]:
                mine = held["people"][owner]
                days.append({"day": day, **counted(mine), "programs": mine["programs"]})
        return {"budgets": self.budgets(), "days": days}


def total(held: dict[str, Any]) -> int:
    return int(held.get("input") or 0) + int(held.get("output") or 0)


def counted(held: dict[str, Any]) -> dict[str, int]:
    return {"input": held["input"], "output": held["output"], "total": total(held)}


class Meter:
    """One run's inference, as its proxy meets it: whether a budget is spent before each request (`spent`, the
    refusal kept in `refused`), and each response's tokens counted (`add`)."""

    def __init__(
        self,
        inference: Inference,
        run_id: str,
        program: str,
        owner: str,
        refused: Callable[[str], None],
        counted: Callable[[int], None],
    ) -> None:
        self.inference, self.run_id, self.program, self.owner = inference, run_id, program, owner
        self._refused, self._counted = refused, counted
        self.refused: str | None = None

    def spent(self) -> str | None:
        why = self.inference.spent(self.run_id, self.owner)
        if why is not None:
            self.refused = why
            self._refused(why)
        return why

    def add(self, read: int, written: int) -> None:
        self.inference.add(self.run_id, self.program, self.owner, read, written)
        if read or written:
            self._counted(read + written)

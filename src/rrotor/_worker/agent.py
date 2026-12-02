"""A CLI spoken to as an agent (docs/architecture.md, 5.7, agents), by the Agent Client Protocol (ACP,
agentclientprotocol.com): the worker starts the CLI's own ACP mode in its sandbox and is its client, over the
command's stdin and stdout: JSON-RPC 2.0, one message a line.

- **Starting:** `initialize` (protocol 1; rrotor offers the agent no file system and no terminal of its own, so the
  agent uses its own tools, inside this sandbox, which is what confines them), then `session/new` in the run's
  working folder. An agent that asks to be signed in first (`-32000`) is a failed run, `E_AGENT_AUTH`: the CLI's
  sign-in (`cli_login`) is how.
- **A turn:** `session/prompt` with the prompt as text. What the agent streams back (`session/update`) is gathered:
  its message, and each tool it calls with how it ended (a line each in the run's log). The turn's end is a
  `needs_input` Result with the agent's `reply`, its `stop_reason` and its `tools`: the session stays up, waiting
  for the next prompt.
- **A permission:** when the agent asks before a tool call (`session/request_permission`), the run answers
  `needs_approval` with what it wants to do and the options it gave; the person's answer (`{"approved": true}`, or
  `{"option": "<its id>"}`) is sent back and the turn goes on.
- **The answer a continue brings:** the next prompt (text, or `{"prompt": …}`), or `{"end": true}`, which ends the
  session: the run is `done`.

The session ends with the run: at `end`, a cancel or its seconds, the command and everything it started are
stopped. Nothing of a session is kept: an agent that left (or a rrotor restarted) is a failed turn, `E_AGENT_GONE`."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
from typing import IO, Any

from rrotor._worker.command import argv
from rrotor.invoke import failure
from rrotor.result import Result

PROTOCOL = 1
STEP = "agent"
PENDING = {"kind": "agent", "key": "cli"}  # never kept in the run's state: the answer goes to the session alone
CLIENT = {"name": "rrotor", "title": "rrotor", "version": "1"}
OFFERED = {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}
AUTH_REQUIRED, NO_METHOD = -32000, -32601
REPLY_MAX = 256 * 1024  # characters of a turn's reply kept
TOOLS_MAX = 200  # tool calls of a turn kept
LINE_MAX = 16 * 1024 * 1024  # bytes of one message read
STOP_GRACE = 3.0
ALLOW, REJECT = ("allow_once", "allow_always"), ("reject_once", "reject_always")
NEXT = 'Continue this run with the next prompt (text), or with {"end": true} to end the session.'


class Gone(Exception):
    """The agent left, or said something that is not the protocol."""


class Refused(Exception):
    """The agent answered a request with an error."""

    def __init__(self, code: Any, message: Any) -> None:
        super().__init__(str(message or "The agent refused."))
        self.code = code


def text_of(content: Any) -> str:
    """The text of a content block; anything else (an image, a link) is none."""
    return str(content["text"]) if isinstance(content, dict) and content.get("type") == "text" else ""


class Session:
    """One ACP session with one command: started, prompted, answered, stopped."""

    def __init__(self, spec: dict[str, Any], out: IO[bytes] | None = None) -> None:
        self.spec, self.out = spec, out or sys.stdout.buffer
        self.proc: subprocess.Popen[bytes] | None = None
        self.sent = 0  # the id of the last request sent
        self.session: str | None = None
        self.turn: int | None = None  # the prompt in hand: its request's id
        self.asked: tuple[Any, list[dict[str, Any]]] | None = None  # a permission the agent waits for: its id, options
        self.reply: list[str] = []
        self.tools: dict[str, dict[str, Any]] = {}

    # The wire

    def _write(self, message: dict[str, Any]) -> None:
        proc = self.proc
        assert proc is not None and proc.stdin is not None  # noqa: S101  (started)
        try:
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}, separators=(",", ":")).encode() + b"\n")
            proc.stdin.flush()
        except OSError as err:
            raise Gone(f"The agent is gone ({err}).") from None

    def _send(self, method: str, params: dict[str, Any]) -> int:
        self.sent += 1
        self._write({"id": self.sent, "method": method, "params": params})
        return self.sent

    def _read(self) -> dict[str, Any]:
        proc = self.proc
        assert proc is not None and proc.stdout is not None  # noqa: S101  (started)
        line = proc.stdout.readline(LINE_MAX)
        if not line:
            raise Gone("The agent ended.")
        try:
            message = json.loads(line)
        except ValueError:
            raise Gone("The agent wrote what is not a message.") from None
        if not isinstance(message, dict):
            raise Gone("The agent wrote what is not a message.")
        return message

    def _until(self, request: int) -> dict[str, Any] | None:
        """What the agent answers `request`, everything it says meanwhile taken; None when, in a turn, it asks a
        permission first."""
        while True:
            message = self._read()
            method, params = message.get("method"), message.get("params")
            params = params if isinstance(params, dict) else {}
            if method is None:
                if message.get("id") != request:
                    continue
                error = message.get("error")
                if isinstance(error, dict):
                    raise Refused(error.get("code"), error.get("message"))
                result = message.get("result")
                return result if isinstance(result, dict) else {}
            if "id" not in message:
                if method == "session/update":
                    self._took(params.get("update"))
            elif method == "session/request_permission" and request == self.turn:
                options = [o for o in params.get("options") or [] if isinstance(o, dict) and "optionId" in o]
                self.asked = (message["id"], options)
                self._took({"sessionUpdate": "tool_call_update", **(params.get("toolCall") or {})})
                return None
            else:  # a file, a terminal, anything else: not offered
                refusal = {"code": NO_METHOD, "message": f"rrotor does not offer {method}."}
                self._write({"id": message["id"], "error": refusal})

    def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        return self._until(self._send(method, params)) or {}

    # What the agent says

    def _took(self, update: Any) -> None:
        if not isinstance(update, dict):
            return
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            if sum(map(len, self.reply)) < REPLY_MAX:
                self.reply.append(text_of(update.get("content")))
        elif kind in ("tool_call", "tool_call_update") and update.get("toolCallId") is not None:
            name = str(update["toolCallId"])
            if name not in self.tools and len(self.tools) >= TOOLS_MAX:
                return
            tool = self.tools.setdefault(name, {"title": "", "kind": None, "status": "pending"})
            before = tool["status"]
            tool.update({k: update[k] for k in ("title", "kind", "status") if update.get(k) is not None})
            if tool["status"] != before or kind == "tool_call":
                self._log(f"tool: {tool['title'] or name} ({tool['status']})")

    def _log(self, line: str) -> None:
        with contextlib.suppress(OSError, ValueError):
            self.out.write(line.encode(errors="replace")[:2000] + b"\n")
            self.out.flush()

    # Starting, prompting, answering, stopping

    def start(self) -> Result:
        """The command started as an agent, its session opened in the working folder, and its first prompt's turn."""
        command = argv(self.spec)
        env = {str(k): str(v) for k, v in (self.spec.get("env") or {}).items()}
        cwd = self.spec.get("cwd") or os.getcwd()
        try:
            self.proc = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=cwd, env=env, start_new_session=True
            )
        except OSError as error:
            return failure(STEP, "E_CLI_EXEC", f"{command[0]} could not start: {error}")
        try:
            offered = {"protocolVersion": PROTOCOL, "clientCapabilities": OFFERED, "clientInfo": CLIENT}
            speaks = self._call("initialize", offered).get("protocolVersion")
            if speaks != PROTOCOL:
                reason = f"The agent speaks protocol {speaks!r}; rrotor speaks {PROTOCOL}."
                return failure(STEP, "E_AGENT_PROTOCOL", reason)
            session = self._call("session/new", {"cwd": str(cwd), "mcpServers": []}).get("sessionId")
        except Refused as err:
            if err.code == AUTH_REQUIRED:
                return failure(STEP, "E_AGENT_AUTH", f"The agent is not signed in ({err}): sign it in with cli_login.")
            return failure(STEP, "E_AGENT", f"The agent refused to start: {err}")
        except Gone as err:
            return failure(STEP, "E_AGENT_GONE", str(err))
        if not isinstance(session, str) or not session:
            return failure(STEP, "E_AGENT_PROTOCOL", "The agent opened no session.")
        self.session = session
        return self.prompt((self.spec.get("agent") or {}).get("prompt"))

    def prompt(self, text: Any) -> Result:
        """One turn: the prompt sent, and what comes of it."""
        if not isinstance(text, str) or not text.strip():
            return self._waiting({"note": "A prompt is text."})
        self.reply, self.tools = [], {}
        try:
            block = {"type": "text", "text": text}
            self.turn = self._send("session/prompt", {"sessionId": self.session, "prompt": [block]})
        except Gone as err:
            return failure(STEP, "E_AGENT_GONE", str(err))
        return self._turned()

    def _turned(self) -> Result:
        """The turn in hand, until it ends or the agent asks a permission."""
        assert self.turn is not None  # noqa: S101  (a prompt is in hand)
        try:
            ended = self._until(self.turn)
        except Refused as err:
            self.turn = None
            return failure(STEP, "E_AGENT", f"The agent failed the turn: {err}")
        except Gone as err:
            return failure(STEP, "E_AGENT_GONE", str(err))
        if ended is None:
            assert self.asked is not None  # noqa: S101  (set by _until)
            options = [{"id": o["optionId"], "name": o.get("name"), "kind": o.get("kind")} for o in self.asked[1]]
            wanted = next(reversed(self.tools.values()), {}).get("title") or "use a tool"
            said = {"reply": self._reply(), "tools": list(self.tools.values()), "options": options}
            return Result("needs_approval", said, step=STEP, prompt=f"The agent asks to: {wanted}. Approve?")
        self.turn = None
        return self._waiting({"stop_reason": ended.get("stopReason")})

    def _reply(self) -> str:
        return "".join(self.reply)[:REPLY_MAX]

    def _waiting(self, more: dict[str, Any]) -> Result:
        said = {"reply": self._reply(), "tools": list(self.tools.values()), **more}
        return Result("needs_input", {**said, "schema": None, "options": None}, step=STEP, prompt=NEXT)

    def answer(self, value: Any) -> Result:
        """What a continue brought: a permission's answer when the agent waits for one; else `{"end": true}`, which
        ends the session, or the next prompt."""
        if self.asked is not None:
            return self._permit(value)
        if isinstance(value, dict) and value.get("end") is True:
            return Result.done({"ended": True})
        return self.prompt(value.get("prompt") if isinstance(value, dict) else value)

    def _permit(self, value: Any) -> Result:
        assert self.asked is not None  # noqa: S101  (checked by answer)
        (request, options), self.asked = self.asked, None
        given = value if isinstance(value, dict) else {}
        kinds = ALLOW if given.get("approved") is True else REJECT
        chosen = given.get("option") or next(
            (o["optionId"] for k in kinds for o in options if o.get("kind") == k), None
        )
        if chosen in [o["optionId"] for o in options]:
            outcome: dict[str, Any] = {"outcome": "selected", "optionId": chosen}
        else:  # no such option (or none to decline with): the request is cancelled, as the protocol has it
            outcome = {"outcome": "cancelled"}
        try:
            self._write({"id": request, "result": {"outcome": outcome}})
        except Gone as err:
            return failure(STEP, "E_AGENT_GONE", str(err))
        return self._turned()

    def stop(self) -> None:
        """The command and everything it started stopped (its process group)."""
        proc = self.proc
        if proc is None:
            return
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(STOP_GRACE)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        assert proc.stdin is not None and proc.stdout is not None  # noqa: S101  (started with both)
        for pipe in (proc.stdin, proc.stdout):
            with contextlib.suppress(OSError):
                pipe.close()

"""A stand-in for a vendor's CLI in its Agent Client Protocol mode: a script that speaks ACP on its stdin and stdout
as the real ones do (JSON-RPC, a message a line), and misbehaves when its prompt or `ACP_MODE` says so."""

from __future__ import annotations

import sys

AGENT = (
    f"#!{sys.executable}\n"
    + r"""
import json
import os
import signal
import sys

MODE = os.environ.get("ACP_MODE", "")


def send(message):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
    sys.stdout.flush()


def update(session, **what):
    send({"method": "session/update", "params": {"sessionId": session, "update": what}})


def say(session, text):
    update(session, sessionUpdate="agent_message_chunk", content={"type": "text", "text": text})


def ask(session, call, options):
    send({"id": 100, "method": "session/request_permission",
          "params": {"sessionId": session, "toolCall": {"toolCallId": call}, "options": options}})


OPTIONS = [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
           {"optionId": "no", "name": "Reject", "kind": "reject_once"}]
if MODE == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
for line in sys.stdin:
    m = json.loads(line)
    method, p = m.get("method"), m.get("params") or {}
    if method == "initialize":
        if MODE == "exit":
            sys.exit(0)
        if MODE in ("junk", "list"):
            print("not json" if MODE == "junk" else "[1]", flush=True)
            continue
        send({"id": m["id"], "result": {"protocolVersion": 2 if MODE == "old" else 1, "agentCapabilities": {}}})
    elif method == "session/new":
        if MODE == "auth":
            send({"id": m["id"], "error": {"code": -32000, "message": "Authentication required"}})
        elif MODE == "refuse":
            send({"id": m["id"], "error": {"code": -32603, "message": "no room"}})
        elif MODE == "nosession":
            send({"id": m["id"], "result": {}})
        else:
            with open(os.path.join(p["cwd"], "session.json"), "w") as f:
                json.dump({"cwd": p["cwd"], "mcp": p["mcpServers"], "home": os.environ.get("HOME")}, f)
            send({"id": m["id"], "result": {"sessionId": "s1"}})
    elif method == "session/prompt":
        text, session = p["prompt"][0]["text"], p["sessionId"]
        if text == "die":
            sys.exit(1)
        if text == "fail":
            send({"id": m["id"], "error": {"code": -32603, "message": "model overloaded"}})
            continue
        say(session, "You said: ")
        say(session, text)
        update(session, sessionUpdate="agent_thought_chunk", content={"type": "text", "text": "hm"})
        update(session, sessionUpdate="agent_message_chunk", content={"type": "image", "data": ""})
        update(session, sessionUpdate="tool_call_update", status="completed")  # names no tool call
        send({"method": "session/update", "params": {"sessionId": session, "update": "odd"}})
        send({"method": "something/else", "params": ["odd"]})
        send({"id": 999, "result": {}})  # an answer to nothing asked
        if text.startswith(("write ", "peek ")):  # peek: a tool that only reads, asking all the same
            name, kind = text.split()[1], "edit" if text.startswith("write ") else "read"
            update(session, sessionUpdate="tool_call", toolCallId="t1", title=f"Write {name}", kind=kind)
            ask(session, "t1", OPTIONS if MODE != "nochoice" else [{"optionId": "yes", "kind": "allow_once"}, "odd"])
            outcome = json.loads(sys.stdin.readline())["result"]["outcome"]
            if outcome.get("optionId") == "yes":
                with open(name, "w") as f:
                    f.write("made\n")
            done = "completed" if outcome.get("optionId") == "yes" else "failed"
            update(session, sessionUpdate="tool_call_update", toolCallId="t1", status=done)
            say(session, f" [{outcome['outcome']}:{outcome.get('optionId')}]")
        if text == "ask-die":
            ask(session, "t9", OPTIONS)
            sys.exit(1)
        if text == "read":
            send({"id": 101, "method": "fs/read_text_file", "params": {"sessionId": session, "path": "/etc/hosts"}})
            say(session, f" [{json.loads(sys.stdin.readline())['error']['code']}]")
        if text == "many":
            for n in range(3):
                update(session, sessionUpdate="tool_call", toolCallId=f"t{n}", title=f"Step {n}", status="completed")
                say(session, "x" * 40)
        send({"id": m["id"], "result": {"stopReason": "end_turn"}})
"""
)

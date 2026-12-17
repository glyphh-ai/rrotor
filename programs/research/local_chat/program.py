"""A request/response channel. The model decides whether to use it."""

import json
import re
from functools import partial

from rrotor import LocalModelError, ProgramError, Result

PROTOCOL = (
    'Optional interface: reply with exactly {"rrotor":"inspect"} to see available operations, '
    'or {"rrotor":"NAME","arguments":{}} to invoke one. '
)
INTERFACE = PROTOCOL + "Any other reply is final."
OPEN_INTERFACE = PROTOCOL + "Any other reply is a draft."
REVIEW = (
    "Reconsider your last response against the original request. "
    'To return that response, reply with exactly {"rrotor":"finish"}. Otherwise continue.'
)
MAX_OBSERVATION = 8192
REFLECTION = "Reconsider your last response against the original request. Give your best answer or continue if needed."


def direct(ctx, inputs):
    return Result.done(ctx.local_model(inputs["prompt"], max_tokens=inputs.get("max_tokens", 512)))


def request(reply):
    try:
        value = json.loads(reply)
    except (ValueError, RecursionError):
        # Llama sometimes prepends commentary. Accept one complete final JSON
        # paragraph, never an inline fragment, a fenced example or trailing prose.
        _, separator, tail = reply.strip().replace("\r\n", "\n").rpartition("\n\n")
        if not separator:
            return None
        try:
            value = json.loads(tail)
        except (ValueError, RecursionError):
            return None
    if not isinstance(value, dict) or "rrotor" not in value or value.keys() - {"rrotor", "arguments"}:
        return None
    return value


def inspect(ctx):
    functions = [
        {"name": f"{f['program']}.{f['function']}", "description": f["description"], "arguments": f["inputs"]}
        for f in ctx.find()
        if f["program"] != "local_chat"
    ]
    return {
        "operations": [
            {"name": "inspect", "arguments": {"name": "optional operation name"}},
            *functions,
            {
                "name": "propose",
                "description": "Submit a Python rrotor program for review. It stays inactive until approved.",
                "arguments": {"manifest": "glyphh.json object, name must start draft_", "source": "program.py text"},
            },
        ]
    }


def invoke(ctx, action, index):
    name = action["rrotor"]
    args = action.get("arguments", {})
    if not isinstance(name, str) or not isinstance(args, dict):
        raise ValueError("Expected an operation name and an arguments object.")
    if name == "inspect":
        if not args:
            return inspect(ctx)
        if set(args) != {"name"}:
            raise ValueError("inspect accepts an optional name.")
        if args["name"] == "propose":
            return {
                "manifest": {"name": "draft_example", "functions": {"start": {}}},
                "source": "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.done(inputs)",
                "context": sorted(
                    k for k in dir(type(ctx)) if not k.startswith("_") and callable(getattr(type(ctx), k))
                ),
                "state": "pending review",
            }
        for op in inspect(ctx)["operations"]:
            if op["name"] == args["name"]:
                return op
        raise ValueError("Unknown operation.")
    if name == "propose":
        manifest, source = args.get("manifest"), args.get("source")
        if not isinstance(manifest, dict) or not isinstance(source, str):
            raise ValueError("Expected a manifest object and source text.")
        program = manifest.get("name")
        if not isinstance(program, str) or not re.fullmatch(r"draft_[a-z0-9_]{1,57}", program):
            raise ValueError("Expected a draft_ program name.")
        if manifest.get("kind", "program") != "program":
            raise ValueError("Only Python program drafts are accepted.")
        files = {"glyphh.json": json.dumps(manifest), "program.py": source}
        return ctx.propose(program, files, note="Local model draft")
    if not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", name):
        raise ValueError("Unknown operation.")
    program, function = name.split(".")
    if program == "local_chat":
        raise ValueError("The interface cannot invoke itself.")
    # The daemon checks the call grant again, even for names previously discovered.
    return ctx.call(program, function, args, key=str(index))


def observe(ctx, action, index):
    try:
        result = {"result": invoke(ctx, action, index)}
    except ProgramError as err:
        result = {"error": err.code, "reason": err.message}
    except ValueError as err:
        result = {"error": "invalid_request", "reason": str(err)}
    text = json.dumps(result, separators=(",", ":"), ensure_ascii=True)
    if len(text) > MAX_OBSERVATION:
        return json.dumps({"error": "observation_too_large", "bytes": len(text)})
    return text


def window(prompt, system, turns):
    """Keep the original request and the most recent complete pairs the daemon accepts."""
    available = 65536 - len(prompt.encode()) - len(system.encode())
    recent = []
    for reply, observation in reversed(turns[-32:]):
        available -= len(reply.encode()) + len(observation.encode())
        if available < 0:
            if not recent:
                raise LocalModelError("The latest exchange cannot fit alongside the original request.", "E_MODEL_INPUT")
            break
        recent.append((reply, observation))
    return recent[::-1]


def answer(ctx, inputs):
    if "request_id" in inputs:
        ctx.checkpoint("started", partial(ctx.log, "local_chat", request_id=inputs["request_id"]))
    turns = []
    remaining = inputs.get("reflections", 0)
    open_ended = remaining == "open"
    system = OPEN_INTERFACE if open_ended else INTERFACE
    draft = None
    actions = 0
    while True:
        reply = ctx.local_model(
            inputs["prompt"],
            system=system,
            turns=window(inputs["prompt"], system, turns),
            max_tokens=inputs.get("max_tokens", 512),
            # After the window slides, identical messages can represent distinct steps.
            key=str(len(turns)),
        )
        action = request(reply)
        if open_ended and action == {"rrotor": "finish"}:
            if draft is None:
                turns.append((reply, "There is no draft to return yet."))
                continue
            reply = draft
            break
        if action is None:
            if open_ended:
                draft = reply
                turns.append((reply, REVIEW))
                continue
            if remaining:
                turns.append((reply, REFLECTION))
                remaining -= 1
                continue
            break
        # A child call can park and replay the parent. Preserve the first observation for every turn.
        observation = ctx.checkpoint(f"observation:{actions}", partial(observe, ctx, action, actions))
        turns.append((reply, observation))
        actions += 1
    if inputs.get("trace"):
        return Result.done({"reply": reply, "turns": turns})
    return Result.done(reply)

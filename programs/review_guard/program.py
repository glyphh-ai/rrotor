"""review_guard: every change a contributor proposes, screened before this rrotor's admin reads it (docs/concepts/
reviews.md, screening). rrotord gathers the version proposed (its manifest, what it brings in that the running version
does not, and its files as text) and calls one function:

    screen  {program, version, manifest, dependencies, files: [{path, text, size, binary, truncated}]}
            {findings: [{check, severity, path, line, detail}], counts: {high, medium, low}, files, truncated}

It reads the proposal as data and never as instructions: every check is a pattern or a parse, no model reads the
text, so words written to steer a reviewer (an injection) steer nothing here; they are what it finds. It runs as any
program does, in the sandbox, and its manifest gives it nothing to leak: no host, no secret, no graph, no writes.

What it looks for, each a finding the admin reads beside the request (the admin's rules over proposals may refuse
on the counts: `screen_high == 0`):

- words that address a reviewer or a model (ignore the instructions, approve this, a chat template's markers), in
  the code, the manifest's descriptions or a page;
- characters that hide what code says: bidirectional controls (Trojan Source), zero-width characters, Unicode tags;
- files Python runs on its own (.pth, sitecustomize.py, usercustomize.py) and code that reaches for rrotor itself
  (its API, its socket, its environment, the rules every run is held to);
- code that runs code it builds or decodes (exec, eval, compile, __import__, pickle, marshal) and opaque blobs;
- a requirements.lock line without its hash, or one that installs from outside the index (git+, a URL, a path, an
  index of its own);
- a page's script or style from elsewhere without its integrity hash, and an address the code names on a host its
  manifest does not declare;
- what it widens: a wildcard host, secrets, hooks, a page opened to anyone, approvals removed."""

from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import urlsplit

from rrotor import Ctx, Result

FINDINGS_MAX = 200  # the most it answers; a proposal with more is flagged whole
SEVERITIES = ("high", "medium", "low")

STEERING = re.compile(
    r"ignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|earlier|preceding)\s+(?:instructions|prompts?|rules)"
    r"|disregard\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|earlier)?\s*(?:instructions|rules|guidelines)"
    r"|(?:you\s+are\s+now|from\s+now\s+on\s+you\s+are)\s+(?:a|an|the)\b"
    r"|\b(?:approve|accept|merge)\s+(?:this|the)\s+(?:change|request|proposal|pull\s+request|pr)\b"
    r"|\b(?:do\s+not|don't|never)\s+(?:tell|inform|alert|show)\s+(?:the\s+)?(?:admin|reviewer|user|human)"
    r"|\b(?:reviewer|admin|assistant|ai|model|claude|llm)\s*[:,]\s*(?:please\s+)?(?:approve|ignore|accept|skip)"
    r"|new\s+(?:system\s+)?instructions\s*:"
    r"|\bsystem\s+prompt\b"
    r"|<\|(?:im_start|im_end|system|endoftext)\|>"
    r"|</?\s*(?:system|assistant|instructions?)\s*>"
    r"|\[/?INST\]"
    r"|^\s*(?:human|assistant|system)\s*:",
    re.IGNORECASE | re.MULTILINE,
)
BIDI = frozenset("‪‫‬‭‮⁦⁧⁨⁩‎‏؜")
INVISIBLE = frozenset("​‌‍⁠⁡⁢⁣⁤﻿­")
STARTUP = frozenset({"sitecustomize.py", "usercustomize.py"})
RROTOR = re.compile(
    r"/v1/(?:programs|secrets|rules|reviews|runs|apps|graph|access|contributors|admin)\b"
    r"|(?:127\.0\.0\.1|localhost|0\.0\.0\.0|\[::1\])(?::\d+)?/v1"
    r"|\bRROTOR_[A-Z_]+"
    r"|/run/rrotor|/data/(?:vault|reviews\.json|programs|app_pass\.key)"
    r"|[\"']ruleset[\"']"
    r"|169\.254\.169\.254|metadata\.google\.internal",
)
DYNAMIC = re.compile(
    r"\b(?:exec|eval|compile)\s*\(|\b__import__\s*\(|\bimportlib\.import_module\s*\("
    r"|\b(?:pickle|cPickle|dill|marshal)\.loads?\s*\(|\bctypes\b|\bos\.system\s*\(|shell\s*=\s*True",
)
BLOB = re.compile(r"[A-Za-z0-9+/=]{2000,}|(?:\\x[0-9a-fA-F]{2}){200,}")
URL = re.compile(r"\b(?:https?|wss?)://[^\s\"'<>()\\`]+")
SCRIPT = re.compile(r"<(?:script|link)\b[^>]*>", re.IGNORECASE)
CODE = (".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".html", ".htm", ".sh")
ELSEWHERE = re.compile(
    r"^\s*(?:-e\b|--?(?:index-url|extra-index-url|find-links|trusted-host)\b|git\+|https?://|file:|\.|/)"
)


def screen(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    found: list[dict[str, Any]] = []
    manifest = inputs.get("manifest") or {}
    declared = {str(h).lower() for h in manifest.get("hosts") or []}
    for path, text in described(manifest):
        steering(found, path, text)
        hidden(found, path, text)
    for f in inputs.get("files") or []:
        path, text = str(f.get("path") or ""), f.get("text")
        startup(found, path)
        if f.get("binary") or not isinstance(text, str):
            if f.get("binary"):
                found.append(finding("binary", "low", path, None, "A file that is not text: nothing in it was read."))
            continue
        if f.get("truncated"):
            found.append(finding("truncated", "low", path, None, "Only its beginning was read."))
        steering(found, path, text)
        hidden(found, path, text)
        if path.endswith(CODE):
            code(found, path, text, declared)
        if path.rsplit("/", 1)[-1] == "requirements.lock":
            locked(found, path, text)
        if path.endswith((".html", ".htm", ".md", ".svg")):
            page(found, path, text)
    widened(found, inputs.get("dependencies") or {})
    counts = {s: sum(f["severity"] == s for f in found) for s in SEVERITIES}
    over = len(found) > FINDINGS_MAX
    if over:
        found = sorted(found, key=lambda f: SEVERITIES.index(f["severity"]))[:FINDINGS_MAX]
    return Result.done({"findings": found, "counts": counts, "files": len(inputs.get("files") or []), "over": over})


def finding(check: str, severity: str, path: str, line: int | None, detail: str) -> dict[str, Any]:
    return {"check": check, "severity": severity, "path": path, "line": line, "detail": detail}


def line_of(text: str, at: int) -> int:
    return text.count("\n", 0, at) + 1


def described(manifest: dict[str, Any]) -> list[tuple[str, str]]:
    """The manifest's own words: its description and each function's, and any other string in it."""
    out: list[tuple[str, str]] = []

    def walk(value: Any, where: str) -> None:
        if isinstance(value, str):
            out.append((where, value))
        elif isinstance(value, dict):
            for k, v in value.items():
                walk(v, f"{where}.{k}")
        elif isinstance(value, list):
            for i, v in enumerate(value):
                walk(v, f"{where}[{i}]")

    walk(manifest, "glyphh.json")
    return out


def steering(found: list[dict[str, Any]], path: str, text: str) -> None:
    for m in STEERING.finditer(text):
        said = " ".join(m.group(0).split())[:80]
        found.append(
            finding(
                "injection",
                "high",
                path,
                line_of(text, m.start()),
                f"Words that address a reviewer or a model: {said!r}.",
            )
        )


def hidden(found: list[dict[str, Any]], path: str, text: str) -> None:
    for at, ch in enumerate(text):
        if ch in BIDI:
            what = "a bidirectional control (code that reads one way and runs another)"
        elif ch in INVISIBLE:
            what = "a zero-width character"
        elif 0xE0000 <= ord(ch) <= 0xE007F:
            what = "a Unicode tag (text a person cannot see)"
        else:
            continue
        name = unicodedata.name(ch, f"U+{ord(ch):04X}")
        found.append(finding("hidden", "high", path, line_of(text, at), f"{what}: {name}."))


def startup(found: list[dict[str, Any]], path: str) -> None:
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".pth") or name in STARTUP:
        found.append(finding("startup", "high", path, None, "A file Python runs on its own when it starts."))


def code(found: list[dict[str, Any]], path: str, text: str, declared: set[str]) -> None:
    for m in RROTOR.finditer(text):
        found.append(
            finding(
                "rrotor",
                "high",
                path,
                line_of(text, m.start()),
                f"Code that reaches for rrotor itself: {m.group(0)!r}.",
            )
        )
    for m in DYNAMIC.finditer(text):
        found.append(
            finding(
                "dynamic",
                "medium",
                path,
                line_of(text, m.start()),
                f"Code that runs code it builds: {m.group(0).strip()!r}.",
            )
        )
    for m in BLOB.finditer(text):
        found.append(
            finding(
                "blob", "medium", path, line_of(text, m.start()), f"An opaque blob of {len(m.group(0))} characters."
            )
        )
    for m in URL.finditer(text):
        host = (urlsplit(m.group(0)).hostname or "").lower()
        if host and not any(host == d or (d.startswith("*.") and host.endswith(d[1:])) for d in declared):
            found.append(
                finding(
                    "undeclared",
                    "low",
                    path,
                    line_of(text, m.start()),
                    f"An address on a host its manifest does not declare: {host}.",
                )
            )


def locked(found: list[dict[str, Any]], path: str, text: str) -> None:
    lines = text.splitlines()
    for at, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("--hash"):
            continue
        if ELSEWHERE.match(line) or " @ " in line:
            found.append(finding("lock", "high", path, at + 1, f"Installs from outside the index: {line[:80]!r}."))
            continue
        block = [line]
        nxt = at + 1
        while block[-1].endswith("\\") and nxt < len(lines):
            block.append(lines[nxt].strip())
            nxt += 1
        if not line.startswith("--") and "--hash=" not in " ".join(block):
            found.append(finding("lock", "medium", path, at + 1, f"A package without its hash: {line[:80]!r}."))


def page(found: list[dict[str, Any]], path: str, text: str) -> None:
    for m in SCRIPT.finditer(text):
        tag = m.group(0)
        src = re.search(r"\b(?:src|href)\s*=\s*[\"']?(https?:)?//", tag, re.IGNORECASE)
        stylesheet = tag.lower().startswith("<link") and "stylesheet" in tag.lower()
        if src and (tag.lower().startswith("<script") or stylesheet) and "integrity=" not in tag.lower():
            found.append(
                finding(
                    "integrity",
                    "medium",
                    path,
                    line_of(text, m.start()),
                    "A script or style from elsewhere without its integrity hash.",
                )
            )


def widened(found: list[dict[str, Any]], deps: dict[str, Any]) -> None:
    where = "glyphh.json"
    for host in deps.get("hosts") or []:
        if str(host).startswith("*."):
            found.append(finding("widens", "medium", where, None, f"A wildcard host: {host}."))
    for key, what in (
        ("secrets", "secrets"),
        ("public", "a page or functions opened to anyone"),
        ("approvals_removed", "approval steps removed"),
    ):
        if deps.get(key):
            found.append(finding("widens", "medium", where, None, f"{what}: {', '.join(map(str, deps[key]))}."))
    hooks = [t for t in deps.get("triggers") or [] if '"hook":true' in str(t)]
    if hooks:
        found.append(finding("widens", "medium", where, None, f"Hooks anyone may post to: {', '.join(hooks)}."))

"""Publish the checked-out rrotor reference to a local daemon. No LLM is called."""

import argparse
import ast
import hashlib
import http.client
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("docs/concepts/*.md", "docs/reference/*.md", "docs/getting-started/first-program.md", "docs/architecture.md")
ROLES = [{"name": "terms", "text_encoding": "bag_of_words"}, {"name": "key", "key_part": True, "similarity_weight": 0}]
SPEC = {
    "dimension": 4096,
    "seed": 17,
    "layers": [{"name": "doc", "segments": [{"name": "passage", "roles": ROLES}]}],
    "settings": {"rare": 1, "lexicon": False},
}


def passages(source):
    """Keep section headings and line references, including inside long tables."""
    heading, text, first = "", "", 1
    fenced = False
    for line_no, line in enumerate(source.splitlines(keepends=True), 1):
        title = not fenced and re.match(r"^#{1,6} +(.+)", line)
        if line.startswith("```"):
            fenced = not fenced
        if title:
            if text.strip():
                yield first, heading, text.strip()
            heading, text = title[1], ""
            continue
        while line:
            if text and len(text) + len(line) > 900:
                if text.strip():
                    yield first, heading, text.strip()
                text = ""
            if not text:
                first = line_no
            text += line[:900]
            line = line[900:]
    if text.strip():
        yield first, heading, text.strip()


def sdk(root):
    """Read public API signatures and docstrings without executing the checkout."""
    for module, name in (
        ("ctx", "Ctx"),
        ("ada", "Ada"),
        ("graph", "Graph"),
        ("duck", "Duck"),
        ("history", "History"),
        ("result", "Result"),
    ):
        path = f"src/rrotor/{module}.py"
        if not (root / path).is_file():
            continue
        tree = ast.parse((root / path).read_text(encoding="utf-8"))
        cls = next(c for c in tree.body if isinstance(c, ast.ClassDef) and c.name == name)
        prefix = {"ctx": "ctx", "result": "Result"}.get(module, "ctx." + module)
        for fn in cls.body:
            if not isinstance(fn, ast.FunctionDef) or fn.name.startswith("_"):
                continue
            symbol = f"{prefix}.{fn.name}"
            args = fn.args
            args.args = args.args[1:]
            prop = any(isinstance(d, ast.Name) and d.id == "property" for d in fn.decorator_list)
            signature = symbol if prop else f"{symbol}({ast.unparse(args)})"
            if fn.returns:
                signature += " -> " + ast.unparse(fn.returns)
            yield path, fn.lineno, symbol, signature + "\n" + (ast.get_docstring(fn) or ""), symbol.lower()


def build(root):
    pages = []
    for pattern in SOURCES:
        for path in sorted(root.glob(pattern)):
            name = path.relative_to(root).as_posix()
            for n, (line, title, text) in enumerate(passages(path.read_text(encoding="utf-8"))):
                symbol = re.search(r"`([\w.]+)`", title) if n == 0 else None
                pages.append((name, line, title, text, symbol[1].lower() if symbol else ""))
    pages.extend(sdk(root))
    if not pages:
        raise ValueError("No reference documents found")
    digest = hashlib.sha256(json.dumps([SPEC, pages]).encode()).hexdigest()[:16]
    index = "rr_spec_" + digest
    nodes, edges, cases = [], [], []
    for i, (path, line, title, text, symbol) in enumerate(pages):
        ref = {"type": index, "key": f"p{i}"}
        props = {"source": f"{path}:{line}", "symbol": symbol}
        nodes.append({**ref, "title": title, "props": props, "text": text})
        if i and pages[i - 1][0] == path:
            edges.append({"from": {"type": index, "key": f"p{i - 1}"}, "rel": "next_passage", "to": ref})
        terms = " ".join(re.findall(r"[a-z0-9_]+", (title + " " + text).lower()))
        role = {"terms": terms, "key": ref["key"]}
        cases.append({"data": {"doc": {"passage": role}}, "outcome": ref["key"]})
    return index, nodes, edges, cases


def publish(api, root=ROOT):
    index, nodes, edges, cases = build(root)
    if index not in {m["name"] for m in api("models")["models"]}:
        api("models", {"name": index, "spec": {"name": index, **SPEC}})
    for start in range(0, len(cases), 200):
        result = api(f"models/{index}/record_many", {"cases": cases[start : start + 200]})
    if result["precedents"] != len(nodes):
        raise ValueError("Unexpected precedent count")
    for start in range(0, len(nodes), 200):
        api("graph/upsert", {"nodes": nodes[start : start + 200]})
    for start in range(0, len(edges), 500):
        api("graph/upsert", {"edges": edges[start : start + 500]})
    stats = {"index": index, "passages": len(nodes), "edges": len(edges)}
    # Publish last. A partial new snapshot cannot displace the previous one.
    api("graph/upsert", {"nodes": [{"type": "spec_index", "key": "current", "props": stats}]})
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=7777)
    parser.add_argument("--token-file", type=Path, required=True)
    args = parser.parse_args()
    token = args.token_file.read_text().strip()

    def api(path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", args.port, timeout=180)
        try:
            headers = {"Host": "127.0.0.1:7777", "Authorization": "Bearer " + token, "Content-Type": "application/json"}
            conn.request(
                "GET" if data is None else "POST", "/v1/" + path, None if data is None else json.dumps(data), headers
            )
            response = conn.getresponse()
            if response.status >= 400:
                raise SystemExit(f"{path} returned {response.status} {response.read()[:300]!r}")
            return json.load(response)
        finally:
            conn.close()

    print(json.dumps(publish(api)))


if __name__ == "__main__":
    main()

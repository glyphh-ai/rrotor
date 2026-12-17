"""Read a published documentation snapshot from Ada and the context graph."""

import json
import re

from rrotor import Result

STOP = {
    "a",
    "an",
    "and",
    "are",
    "be",
    "by",
    "can",
    "ctx",
    "do",
    "does",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "to",
    "what",
    "where",
    "which",
    "with",
}


def ranked(ctx, index, query):
    words = [w for w in re.findall(r"[a-z0-9_]+", query.lower()) if w not in STOP]
    if not words:
        return []
    text = " ".join(words)
    hits = ctx.graph.search(text, types=[index], limit=12)
    facts = ctx.ada.facts(index, {"doc": {"passage": {"terms": text}}}, top=12)
    # Combine lexical and exact Ada rank. Use the bipolar glyph similarity
    # as a separate signal only for candidates with evidence in the text.
    scores = {hit["key"]: 1 / (rank + 4) for rank, hit in enumerate(hits)}
    for rank, fact in enumerate(facts):
        key = fact["outcome"]
        if fact["score"] > 0 and (key in scores or fact["score"] >= 0.1):
            scores[key] = scores.get(key, 0) + (1 + fact["sim"]) / (rank + 4)
    symbol = query.lower().strip("` ()")
    if re.fullmatch(r"[a-z_][\w.]*", symbol):
        for node in ctx.graph.nodes(index, where={"symbol": symbol}, limit=1):
            scores[node["key"]] = 1.0
    return sorted(scores, key=lambda key: (-scores[key], key))[:3]


def lookup(ctx, inputs):
    root = ctx.graph.node("spec_index", "current")
    index = root["props"].get("index", "") if root else ""
    if not re.fullmatch(r"rr_spec_[a-f0-9]{16}", index):
        return Result.failed("lookup", "No published specification index.")
    query = inputs["query"].strip()
    keys = [query] if re.fullmatch(r"p[0-9]{1,12}", query) else ranked(ctx, index, query)
    result = {"index": index, "passages": []}
    for key in keys:
        node = ctx.graph.node(index, key)
        if not node:
            continue
        passage = {"key": key, "source": node["props"]["source"], "title": node["title"], "text": node["text"]}
        for side, field in (("in", "previous"), ("out", "next")):
            for link in node[side]:
                if link["rel"] == "next_passage" and link["type"] == index:
                    passage[field] = link["key"]
        result["passages"].append(passage)
        if len(json.dumps({"result": result})) > 8192:
            result["passages"].pop()
            break
    return Result.done(result)

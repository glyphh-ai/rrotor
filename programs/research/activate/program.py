"""Supply the fixed pathway contribution to the current field's cue."""

from rrotor import Result


def features(context):
    return {(key, word) for key in ("goal", "cue") for word in context[key].casefold().split()}


def start(ctx, inputs):
    query = features(inputs)
    # One neutral observation shrinks sparse evidence. Use thousandths throughout.
    totals = {name: [0, 1000] for name in inputs["names"]}
    for row in inputs["memory"]:
        if row["previous"] != inputs["previous"] or row["action"] not in totals:
            continue
        seen = features(row)
        overlap = 1000 * len(query & seen) // len(query | seen) if query or seen else 1000
        pair = totals[row["action"]]
        pair[0] += row["credit"] * overlap * overlap
        pair[1] += overlap
    bias = [round(total / (1000 * count)) for total, count in totals.values()]
    return Result.done({"bias": bias})

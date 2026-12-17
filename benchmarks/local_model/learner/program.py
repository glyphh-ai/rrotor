import itertools
import json

from rrotor import Result

OPS = {
    "reverse": lambda row: row[::-1],
    "unique": lambda row: list(dict.fromkeys(row)),
    "sort": sorted,
    "inc": lambda row: [x + 1 for x in row],
    "double": lambda row: [2 * x for x in row],
    "even": lambda row: [x for x in row if x % 2 == 0],
    "drop_first": lambda row: row[1:],
    "drop_last": lambda row: row[:-1],
}


def apply(steps, row):
    for step in steps:
        row = OPS[step](row)
    return row


def target(job, row):
    # Independent specification for the gate only. The solver sees input/output pairs.
    values = [x for i, x in enumerate(row) if x not in row[i + 1 :]]
    return values if job == "base" else [2 * x for x in values]


def read(ctx, name):
    row = ctx.db.execute("select steps from patterns where name = ?", (name,)).fetchone()
    return json.loads(row[0]) if row else []


def neighbors(sequence, allowed):
    # One deletion, substitution or insertion. Never interpret generated code.
    for i in range(len(sequence)):
        yield sequence[:i] + sequence[i + 1 :]
    for i in range(len(sequence) + 1):
        for op in allowed:
            if i < len(sequence) and op != sequence[i]:
                yield [*sequence[:i], op, *sequence[i + 1 :]]
            yield [*sequence[:i], op, *sequence[i:]]


def expand(sequence, saved):
    return [op for step in sequence for op in (saved if step == "saved" else [step])]


def verify(steps, job):
    checked = 0
    for n in range(6):
        for xs in itertools.product((-2, 0, 1, 3), repeat=n):
            row = list(xs)
            checked += 1
            if apply(steps, row) != target(job, row):
                return checked, row
    return checked, None


def learn(ctx, inputs):
    with ctx.db:
        ctx.db.execute("create table if not exists patterns(name text primary key, steps text not null)")
    job = inputs["job"]
    saved = read(ctx, "base") if job == "extend" else []
    examples = inputs.get("examples") or [[2, 2, -3, 7, 7], [4, 1, 1, 3], [0, 0], []]
    context = {"input_output_pairs": [[r, target(job, r)] for r in examples], "failed": inputs.get("failed", [])}
    if saved:
        context["saved_operation"] = saved
    reuse = inputs.get("reuse", False)
    seed = ["saved"] if saved else []
    sequence = seed if reuse else ctx.call("advisor", "propose", context)
    allowed = [*OPS, "saved"] if saved else list(OPS)
    candidate, selected, checked, failure = [], [], 0, None
    edits = 0
    if (
        isinstance(sequence, list)
        and (reuse or 1 <= len(sequence) <= 5)
        and all(type(x) is str and x in allowed for x in sequence)
    ):
        selected = sequence
        candidate = expand(sequence, saved)
        if candidate and len(candidate) <= 6:
            checked, failure = verify(candidate, job)
        if inputs.get("repair", True) and (not checked or failure is not None):
            for proposal in neighbors(sequence, allowed):
                steps = expand(proposal, saved)
                if not steps or len(steps) > 6 or len(proposal) > 5:
                    continue
                edits += 1
                if any(apply(steps, x) != y for x, y in context["input_output_pairs"]):
                    continue
                count, missed = verify(steps, job)
                if missed is None:
                    candidate, selected, checked, failure = steps, proposal, count, None
                    break
    passed = checked > 0 and failure is None
    attempt = inputs.get("attempt", 1)
    if passed:
        with ctx.db:
            ctx.db.execute("insert or replace into patterns values (?,?)", (job, json.dumps(candidate)))
    elif not reuse and attempt < 4:
        ctx.recur(
            {
                "job": job,
                "examples": examples + ([failure] if failure is not None else []),
                "failed": [*inputs.get("failed", []), sequence],
                "attempt": attempt + 1,
                "repair": inputs.get("repair", True),
            }
        )
    return Result.done(
        {
            "job": job,
            "attempt": attempt,
            "sequence": sequence,
            "selected": selected,
            "edits_tried": edits,
            "expanded": candidate,
            "passed": passed,
            "checked": checked,
            "counterexample": failure,
        }
    )


def recall(ctx, inputs):
    steps = read(ctx, inputs["job"])
    return Result.done({"steps": steps, "rows": [apply(steps, row) for row in inputs["rows"]]})

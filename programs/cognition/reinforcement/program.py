"""A single writer for external outcomes. Store path credit, never prompts or answers."""

from itertools import pairwise

from rrotor import Result


def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS episodes (id TEXT PRIMARY KEY, shape TEXT, reward INTEGER, path TEXT)")
    db.execute("CREATE INDEX IF NOT EXISTS by_shape ON episodes(shape)")


def record(ctx, inputs):
    db = ctx.db
    key = inputs["episode"]
    values = (inputs["shape"], inputs["reward"], " ".join(inputs["path"]))
    with db:
        schema(db)
        added = db.execute("INSERT OR IGNORE INTO episodes VALUES (?, ?, ?, ?)", (key, *values)).rowcount
        if db.execute("SELECT shape, reward, path FROM episodes WHERE id=?", (key,)).fetchone() != values:
            return Result.failed("credit", "Conflicting outcome for an existing episode.")
    return Result.done({"added": bool(added)})


def weights(ctx, inputs):
    db = ctx.db
    rows = {}
    with db:
        schema(db)
        episodes = db.execute("SELECT reward, path FROM episodes WHERE shape=?", (inputs["shape"],)).fetchall()
    for reward, path in episodes:
        names = path.split()
        edges = {tuple(sorted((a, b))) for a, b in pairwise(names) if a != b}
        for a, b in edges:
            for i, j in ((a, b), (b, a)):
                row = rows.setdefault(i, {})
                row[j] = row.get(j, 0) + reward
    for row in rows.values():
        for key, value in row.items():
            row[key] = round(12 * value / (len(episodes) + 1))
    return Result.done({"rows": rows, "episodes": len(episodes)})

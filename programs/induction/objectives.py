"""Durable boundaries between cognitive ticks. Only the owner can read or resume."""

import json

from rrotor import LoopError, Result


def store(ctx):
    actor = ctx.initiator or {}
    if not actor.get("type") or not actor.get("id"):
        raise ValueError("An objective requires a caller identity.")
    owner = json.dumps([actor["type"], actor["id"]])
    db = ctx.db
    db.execute("""CREATE TABLE IF NOT EXISTS objectives (
        owner TEXT, id TEXT, loop TEXT, turn INTEGER, status TEXT, reason TEXT,
        prompt TEXT, snapshot TEXT, PRIMARY KEY(owner,id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS speech (
        owner TEXT, id TEXT, turn INTEGER, message TEXT, PRIMARY KEY(owner,id,turn))""")
    db.execute("""CREATE TABLE IF NOT EXISTS forecasts (
        owner TEXT, route TEXT, revisiting INTEGER, samples INTEGER, total INTEGER,
        PRIMARY KEY(owner,route,revisiting))""")
    return db, owner


def get(db, owner, key):
    return db.execute(
        "SELECT loop,turn,status,reason,prompt,snapshot FROM objectives WHERE owner=? AND id=?", (owner, key)
    ).fetchone()


def status(ctx, inputs):
    db, owner = store(ctx)
    key = inputs.get("id")
    if key is None:
        rows = db.execute(
            "SELECT id,loop,turn,status,reason FROM objectives WHERE owner=? ORDER BY rowid DESC LIMIT 100", (owner,)
        )
        return Result.done(
            {"objectives": [dict(id=i, loop=loop, turn=n, status=s, reason=r) for i, loop, n, s, r in rows]}
        )
    row = get(db, owner, key)
    if not row:
        return Result.failed("objective", "No such objective.")
    loop, n, status, reason, _, snapshot = row
    saved = json.loads(snapshot)
    messages = db.execute(
        "SELECT turn,message FROM speech WHERE owner=? AND id=? AND turn>? AND turn<=? ORDER BY turn LIMIT 50",
        (owner, key, inputs.get("after", 0), n),
    )
    return Result.done(
        {
            "id": key,
            "loop": loop,
            "turn": n,
            "status": status,
            "reason": reason,
            "driver": saved.get("driver", "full"),
            "assessment": saved.get("assessment"),
            "verified": False,
            "trace": saved.get("trace", []),
            "speech": [{"turn": turn, "text": message} for turn, message in messages],
        }
    )


def start(ctx, inputs):
    """The first run registers a loop before any slow model call. The loop ID is the first objective ID."""
    db, owner = store(ctx)
    key = inputs.get("resume")
    if key is None:
        following = ctx.recur({"cycle": "start"})
        key = following["loop"]
        initial = json.dumps({"driver": inputs.get("driver", "predictive")})
        with db:
            db.execute(
                "INSERT INTO objectives VALUES (?,?,?,0,'active',NULL,?,?)",
                (owner, key, key, inputs["prompt"], initial),
            )
    else:
        row = get(db, owner, key)
        if not row:
            return Result.failed("objective", "No such objective.")
        old, n, phase, _, _, raw = row
        if phase == "active" and inputs.get("interrupted") != old:
            return Result.failed("objective", "This objective already has an active loop.")
        if phase == "satisfied" and not inputs.get("feedback"):
            return Result.failed("objective", "Reopening a self-assessed objective requires new feedback.")
        saved = json.loads(raw)
        saved.update(recent=[], automatic=False)
        saved.pop("assessment", None)
        # Never replay a queued side effect across a pause or an interruption.
        if saved.pop("pending", None):
            saved["discarded"] = True
        saved["wake"] = inputs.get("feedback", "Resuming this unresolved objective.")
        following = ctx.recur({"cycle": key})
        with db:
            changed = db.execute(
                """UPDATE objectives SET loop=?,status='active',reason=NULL,snapshot=?
                WHERE owner=? AND id=? AND loop=? AND turn=? AND status=?""",
                (following["loop"], json.dumps(saved), owner, key, old, n, phase),
            )
            if changed.rowcount != 1:
                return Result.failed("objective", "The objective changed during resume.")
    return Result.done({"objective": key, "next": following})


def restore(ctx, cycle):
    db, owner = store(ctx)
    loop = ctx.loop["id"]
    key = loop if cycle == "start" else cycle
    row = get(db, owner, key)
    if not row or row[0] != loop or row[2] != "active":
        return None
    saved = json.loads(row[5])
    saved.update(id=key, turn=row[1])
    return row[4], saved


def save(ctx, prior, saved, step, decision, phase, reason, spoken):
    db, owner = store(ctx)
    key = prior["id"]
    turn = step["turn"]
    loop = ctx.loop["id"]
    following = None
    if phase == "active":
        try:
            following = ctx.recur({"cycle": key})
        except LoopError as err:
            if err.code != "E_RECUR_LIMIT":
                raise
            phase, reason = "paused", "budget"
    with db:
        changed = db.execute(
            """UPDATE objectives SET turn=?,status=?,reason=?,snapshot=?
            WHERE owner=? AND id=? AND loop=? AND turn=? AND status='active'""",
            (turn, phase, reason, json.dumps(saved), owner, key, loop, prior["turn"]),
        )
        if changed.rowcount != 1:
            return Result.failed("objective", "Stale objective revision.")
        if "prediction" in step:
            p = step["prediction"]
            db.execute(
                """INSERT INTO forecasts VALUES (?,?,?,1,?)
                ON CONFLICT(owner,route,revisiting) DO UPDATE SET
                samples=samples+1,total=total+excluded.total""",
                (owner, p["route"], p["revisiting"], p["observed"]),
            )
        if spoken is not None:
            db.execute("INSERT INTO speech VALUES (?,?,?,?)", (owner, key, turn, spoken))
    data = {
        "objective": key,
        "turn": turn,
        "status": phase,
        "step": step,
        "operation": step["operation"],
        "decision": decision,
        "path": saved["memory"]["path"],
    }
    if spoken is not None:
        data["speech"] = {"turn": turn, "text": spoken}
    if following:
        return Result.done({**data, "next": following})
    return Result.done(
        {
            **data,
            "reason": reason,
            "verified": False,
            "driver": saved.get("driver", "full"),
            "assessment": saved.get("assessment"),
            "answer": saved.get("last_speech"),
            "trace": saved["trace"],
        }
    )

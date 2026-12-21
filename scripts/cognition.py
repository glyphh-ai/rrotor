"""Deploy or observe the cognition experiment on a dedicated loopback Rrotor."""

import argparse
import base64
import http.client
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CELLS = ROOT / "programs/cognition"


def client(port, token_file):
    headers = {
        "Host": "127.0.0.1:7777",
        "Authorization": "Bearer " + token_file.read_text().strip(),
        "Content-Type": "application/json",
    }

    def api(path, data=None, method=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=510)
        try:
            conn.request(
                method or ("GET" if data is None else "POST"),
                "/v1/" + path,
                None if data is None else json.dumps(data),
                headers,
            )
            response = conn.getresponse()
            body = json.load(response)
            if response.status >= 400:
                raise RuntimeError(path, response.status, body)
            return body
        finally:
            conn.close()

    return api


def bundle(folder):
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "program"
        repo.mkdir()
        for filename in ("program.py", "glyphh.json"):
            (repo / filename).write_bytes((folder / filename).read_bytes())
        if folder.name == "induction":
            for filename in ("full_loop.py", "objectives.py", "prediction.py", "valuation.py", "STARTUP.md"):
                (repo / filename).write_bytes((folder / filename).read_bytes())
        if folder.name in {"cog_field", "induction"}:
            (repo / "field.py").write_bytes((ROOT / "src/rrotor_research/field.py").read_bytes())

        def git(*args):
            return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

        git("init", "-q", "-b", "main")
        git("add", ".")
        git("-c", "user.name=Rrotor", "-c", "user.email=local@localhost", "commit", "-qm", folder.name)
        git("bundle", "create", "../program.bundle", "main")
        return {
            "bundle": base64.b64encode((Path(tmp) / "program.bundle").read_bytes()).decode(),
            "commit": git("rev-parse", "HEAD"),
        }


def grants():
    for path in sorted(CELLS.glob("*/glyphh.json")):
        manifest = json.loads(path.read_text())
        for fn in manifest["functions"].values():
            for target in fn.get("calls", []):
                if target == "*":
                    continue
                yield manifest["name"], target
        if "fire" in manifest["functions"]:
            yield "heartbeat", manifest["name"] + ".fire"
    yield "heartbeat", "working_memory.apply"
    yield "heartbeat", "cog_field.choose"


def access_plan():
    entries = []
    for caller, target in sorted(set(grants())):
        name, function = target.split(".")
        entries.append(
            {
                "id": f"{caller}-{name}-{function}",
                "to": "program:" + caller,
                "action": "call",
                "on": {"program": name, "function": function},
            }
        )
    return {"grants": entries}


def install(api):
    if not api("health")["sandbox"]["ready"]:
        raise RuntimeError("The program sandbox is unavailable.")
    original = api("access")
    if original["grants"]:
        raise RuntimeError("Install on a fresh instance with no existing grants.")
    for path in sorted(CELLS.glob("*/glyphh.json")):
        result = api("programs/deploy", bundle(path.parent))
        print(result["program"], result["version"], flush=True)
    if original["version"] != api("access")["version"]:
        raise RuntimeError("Access plan changed during deployment.")
    api("access", access_plan(), "PUT")


def induction_plan(original):
    manifest = json.loads((ROOT / "programs/induction/glyphh.json").read_text())
    grants = list(original["grants"])
    existing = {grant["id"]: grant for grant in grants}
    for target in manifest["functions"]["tick"]["calls"]:
        name, function = target.split(".")
        grant = {
            "id": f"induction-{name}-{function}",
            "to": "program:induction",
            "action": "call",
            "on": {"program": name, "function": function},
        }
        if grant["id"] in existing:
            old = existing[grant["id"]]
            if any(old.get(key) != value for key, value in grant.items()):
                raise RuntimeError("Conflicting grant", grant["id"])
        else:
            grants.append(grant)
    return {"grants": grants}


def install_induction(api):
    if not api("health")["sandbox"]["ready"]:
        raise RuntimeError("The program sandbox is unavailable.")
    original = api("access")
    plan = induction_plan(original)
    result = api("programs/deploy", bundle(ROOT / "programs/induction"))
    print(result["program"], result["version"], flush=True)
    if plan["grants"] != original["grants"]:
        if original["version"] != api("access")["version"]:
            raise RuntimeError("Access plan changed during deployment.")
        api("access", plan, "PUT")


def objective_status(api, key=None, after=0):
    inputs = {"id": key, "after": after} if key else {}
    response = api("runs", {"program": "induction", "function": "status", "inputs": inputs})
    if response["status"] != "done":
        raise RuntimeError("Cannot read objective", response.get("data"))
    data = response["data"]
    for item in [data] if key else data["objectives"]:
        if item["status"] != "active":
            continue
        loop = api("loops/" + item["loop"])
        current = {"status": "cancelled"} if loop["cancelled"] else api("runs/" + loop["current"])
        if current["status"] in {"failed", "cancelled", "expired"}:
            item.update(status="interrupted", reason=current["status"])
            failure = (current.get("result") or {}).get("data") or {}
            if isinstance(failure, dict) and failure.get("code"):
                item["code"] = failure["code"]
    return data


def prediction_report(record):
    """Score the recorded forecasts in time order, using only the retained trace."""
    if record.get("driver") not in {"predictive", "network"}:
        raise ValueError("Prediction measurements require a predictive objective.")
    trace = record["trace"]
    errors = []
    neutral = []
    switched = []
    checks = {"matched": 0, "missed": 0, "unobserved": 0}
    for step in trace:
        p = step["prediction"]
        # Exclude a cold route equally from both sides. Its first forecast is 50.
        if p["samples"]:
            errors.append((p["expected"] - p["observed"]) ** 2)
            neutral.append((50 - p["observed"]) ** 2)
        if step["field"] != step["without_feedback"]:
            switched.append(step["turn"])
        if "expectation" in p:
            checks[p["expectation"]] += 1
    return {
        "id": record["id"],
        "status": record["status"],
        "reason": record["reason"],
        "turns_completed": record["turn"],
        "turns_retained": len(trace),
        "selection_changes": switched,
        **(
            {
                "value_changes": [t["turn"] for t in trace if t["field"] != t["without_value"]],
                "model_calls": sum(t["model_call"] for t in trace),
                "independent_checks": sum(t["consequence"] == "new_check" for t in trace),
            }
            if record["driver"] == "network"
            else {}
        ),
        "forecasts_with_history": len(errors),
        "mean_squared_error": sum(errors) / len(errors) if errors else None,
        "constant_50_mean_squared_error": sum(neutral) / len(neutral) if neutral else None,
        "result_predictions": checks,
    }


def watch_objective(api, first, *, after=0, detach=False, emit=None):
    if first["status"] != "done":
        raise RuntimeError("Objective was not started", first.get("data"))
    key = first["data"]["objective"]
    loop = first["run_id"]
    print("Objective", key, "loop", loop, file=sys.stderr, flush=True)
    if detach:
        return {"objective": key, "episode": loop, "detached": True}
    messages = []
    last_run = None
    try:
        while True:
            status = api("loops/" + loop)
            current = status["current"]
            run = api("runs/" + current)
            interrupted = status["cancelled"] or run["status"] in {"failed", "cancelled", "expired"}
            if run["status"] in {"needs_input", "needs_approval"}:
                raise RuntimeError(current, run["status"], run["result"])
            receipt = run["result"]["data"] if run["status"] == "done" else None
            done = receipt is not None and "next" not in receipt
            # A fast cell can complete between polls. Catch up from the durable
            # speech log before returning or waiting on the next model call.
            if done or interrupted or current != last_run:
                while True:
                    live = objective_status(api, key, after)
                    if live["loop"] != loop:
                        raise RuntimeError("Objective resumed by another loop", live["loop"])
                    for item in live["speech"]:
                        after = item["turn"]
                        messages.append(item)
                        if emit is not None:
                            emit(item["text"])
                    if len(live["speech"]) < 50:
                        break
                if interrupted and not done:
                    # This loop never emitted a terminal receipt. Report the last
                    # checkpoint without promoting a prior publication to an answer.
                    live.pop("speech")
                    return {
                        **live,
                        "objective": key,
                        "episode": loop,
                        "last": current,
                        "messages": messages,
                        "answer": None,
                    }
                last_run = current
            if done:
                return {"episode": loop, "last": current, **receipt, "messages": messages}
            time.sleep(0.25)
    except KeyboardInterrupt:
        api(f"loops/{loop}/cancel", {})
        raise


def resume_objective(api, key, feedback=None, **options):
    old = objective_status(api, key)
    data = {"resume": key}
    if old["status"] == "active":
        raise RuntimeError("Already active", old["loop"])
    if old["status"] == "interrupted":
        data["interrupted"] = old["loop"]
    if feedback:
        data["feedback"] = feedback
    first = api("runs", {"program": "induction", "function": "tick", "inputs": data})
    return watch_objective(api, first, after=old["turn"], **options)


def show(result, as_json):
    if as_json or result.get("detached"):
        print(json.dumps(result))
    elif "objective" in result:
        print("Objective", result["status"], result.get("code", result["reason"]), file=sys.stderr)
    else:
        print(result["answer"])
    if result.get("status") == "interrupted":
        print(
            "Resume from turn",
            result["turn"],
            "using python3 scripts/cognition.py resume",
            result["objective"],
            file=sys.stderr,
        )
        raise SystemExit(1)


def publish(text):
    print(text, flush=True)


def episode(
    api,
    prompt,
    entry="heartbeat",
    *,
    explicit_finish=False,
    model_directed=False,
    field_only=False,
    controller_only=False,
    predictive_only=False,
    detach=False,
    emit=None,
):
    # The client submits one input. Only the daemon advances the loop.
    inputs = {"prompt": prompt}
    if predictive_only:
        inputs["driver"] = "predictive"
    if controller_only:
        inputs["driver"] = "full"
    if field_only:
        inputs["driver"] = "field"
    if model_directed or explicit_finish:
        inputs["driver"] = "model"
    if explicit_finish:
        inputs["explicit_finish"] = True
    first = api("runs", {"program": entry, "function": "tick", "inputs": inputs})
    if entry == "induction" and inputs.get("driver") in {None, "full", "predictive"}:
        return watch_objective(api, first, detach=detach, emit=emit)
    loop = first["run_id"]
    print("Episode", loop, file=sys.stderr, flush=True)
    current = loop
    try:
        while True:
            run = api("runs/" + current)
            if run["status"] == "done":
                receipt = run["result"]["data"]
                if "answer" in receipt:
                    return {"episode": loop, "last": current, **receipt}
                if "next" not in receipt:
                    raise RuntimeError("No terminal answer or next iteration", run["run_id"])
            elif run["status"] in {"failed", "cancelled", "expired", "needs_input", "needs_approval"}:
                raise RuntimeError(current, run["status"], run["result"])
            time.sleep(0.15)
            status = api("loops/" + loop)
            if status["cancelled"]:
                raise RuntimeError("Cancelled", loop)
            current = status["current"]
    except KeyboardInterrupt:
        api(f"loops/{loop}/cancel", {})
        raise


def grade_episode(api, prompt, result, expected):
    inputs = {k: result[k] for k in ("episode", "path", "answer")}
    inputs.update(prompt=prompt, expected=expected)
    grade = api("runs", {"program": "evaluation", "function": "grade", "inputs": inputs})
    if grade["status"] != "done":
        raise RuntimeError(grade)
    return grade["data"]


def pilot(api):
    train = ("ALPHA", "BRAVO", "CHARLIE", "DELTA")
    test = ("ECHO", "FOXTROT", "GOLF", "HOTEL")
    for phase, words in (("before", test), ("train", train), ("after", test)):
        for word in words:
            prompt = "Reply with only " + word
            result = episode(api, prompt)
            result.update(phase=phase, word=word, correct=result["answer"] == word)
            if phase == "train":
                result["grade"] = grade_episode(api, prompt, result, word)
            yield result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=7780)
    parser.add_argument("--token-file", type=Path, default=Path.home() / ".config/rrotor-llama/token")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("install")
    commands.add_parser("install-induction", help="Add only the induction entry point and its call grants.")
    commands.add_parser("pilot", help="Run the transfer comparison. This records four training outcomes.")
    status = commands.add_parser("status", help="Read my induction objectives and published messages.")
    status.add_argument("objective", nargs="?")
    status.add_argument("--after", type=int, default=0)
    status.add_argument("--metrics", action="store_true", help="Score the retained predictions for one objective.")
    resume = commands.add_parser("resume", help="Continue an interrupted or paused objective.")
    resume.add_argument("objective")
    resume.add_argument("--feedback")
    resume.add_argument("--detach", action="store_true")
    resume.add_argument("--json", action="store_true")
    cancel = commands.add_parser("cancel", help="Stop the current loop and keep its last checkpoint.")
    cancel.add_argument("objective")
    ask = commands.add_parser("ask")
    ask.add_argument("--detach", action="store_true", help="Return the objective ID and let induction keep working.")
    ask.add_argument("prompt", nargs="?")
    ask.add_argument("--expected-file", type=Path, help="Grade exact text after the episode and retain its path.")
    ask.add_argument("--entry", default="heartbeat", help="Program with a tick function (default: heartbeat).")
    ask.add_argument(
        "--controller-only", action="store_true", help="Use the v9 controller without predictive scheduling."
    )
    ask.add_argument("--predictive-only", action="store_true", help="Use the v11 predictive field without valuation.")
    ask.add_argument("--field-only", action="store_true", help="Use the earlier field-only driver.")
    ask.add_argument("--model-directed", action="store_true", help="Induction lets the model choose each step.")
    ask.add_argument("--explicit-finish", action="store_true", help="Induction keeps text as a draft until finish.")
    ask.add_argument("--json", action="store_true")
    args = parser.parse_args()
    api = client(args.port, args.token_file)
    if args.action == "status":
        if args.metrics and (not args.objective or args.after):
            parser.error("--metrics requires an objective ID and uses the entire retained trace")
        record = objective_status(api, args.objective, args.after)
        if args.metrics:
            if record["driver"] not in {"predictive", "network"}:
                parser.error("--metrics requires a predictive objective")
            record = prediction_report(record)
        print(json.dumps(record, indent=2))
        return
    if args.action == "cancel":
        old = objective_status(api, args.objective)
        if old["status"] != "active":
            parser.error("Only active objectives can be cancelled.")
        print(json.dumps(api("loops/" + old["loop"] + "/cancel", {})))
        return
    if args.action == "resume":
        result = resume_objective(
            api, args.objective, args.feedback, detach=args.detach, emit=None if args.json else publish
        )
        show(result, args.json)
        return
    if args.action == "install":
        install(api)
        return
    if args.action == "install-induction":
        install_induction(api)
        return
    if args.action == "pilot":
        for row in pilot(api):
            print(json.dumps(row), flush=True)
        return
    prompt = args.prompt if args.prompt is not None else sys.stdin.read()
    if args.expected_file and args.entry != "heartbeat":
        parser.error("The graded pilot is specific to heartbeat.")
    if (
        args.model_directed or args.explicit_finish or args.field_only or args.controller_only
    ) and args.entry != "induction":
        parser.error("Controller options require --entry induction")
    if args.predictive_only and (
        args.entry != "induction"
        or args.controller_only
        or args.model_directed
        or args.explicit_finish
        or args.field_only
    ):
        parser.error("--predictive-only requires induction without another driver")
    if args.controller_only and (args.field_only or args.model_directed or args.explicit_finish):
        parser.error("--controller-only cannot be combined with comparison drivers")
    if args.field_only and (args.model_directed or args.explicit_finish):
        parser.error("--field-only cannot be combined with model-directed controls")
    if args.detach and (args.entry != "induction" or args.model_directed or args.explicit_finish or args.field_only):
        parser.error("--detach requires the full induction driver.")
    result = episode(
        api,
        prompt,
        args.entry,
        explicit_finish=args.explicit_finish,
        model_directed=args.model_directed,
        field_only=args.field_only,
        controller_only=args.controller_only,
        predictive_only=args.predictive_only,
        detach=args.detach,
        emit=None if args.json else publish,
    )
    if args.expected_file:
        result["grade"] = grade_episode(api, prompt, result, args.expected_file.read_text())
    show(result, args.json)


if __name__ == "__main__":
    main()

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
            for filename in ("full_loop.py", "STARTUP.md"):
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


def episode(api, prompt, entry="heartbeat", *, explicit_finish=False, model_directed=False, field_only=False):
    # The client submits one input. Only the daemon advances the loop.
    inputs = {"prompt": prompt}
    if field_only:
        inputs["driver"] = "field"
    if model_directed or explicit_finish:
        inputs["driver"] = "model"
    if explicit_finish:
        inputs["explicit_finish"] = True
    first = api("runs", {"program": entry, "function": "tick", "inputs": inputs})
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
    ask = commands.add_parser("ask")
    ask.add_argument("prompt", nargs="?")
    ask.add_argument("--expected-file", type=Path, help="Grade exact text after the episode and retain its path.")
    ask.add_argument("--entry", default="heartbeat", help="Program with a tick function (default: heartbeat).")
    ask.add_argument("--field-only", action="store_true", help="Use the earlier field-only driver.")
    ask.add_argument("--model-directed", action="store_true", help="Induction lets the model choose each step.")
    ask.add_argument("--explicit-finish", action="store_true", help="Induction keeps text as a draft until finish.")
    ask.add_argument("--json", action="store_true")
    args = parser.parse_args()
    api = client(args.port, args.token_file)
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
    if (args.model_directed or args.explicit_finish or args.field_only) and args.entry != "induction":
        parser.error("Controller options require --entry induction")
    if args.field_only and (args.model_directed or args.explicit_finish):
        parser.error("--field-only cannot be combined with model-directed controls")
    result = episode(
        api,
        prompt,
        args.entry,
        explicit_finish=args.explicit_finish,
        model_directed=args.model_directed,
        field_only=args.field_only,
    )
    if args.expected_file:
        result["grade"] = grade_episode(api, prompt, result, args.expected_file.read_text())
    print(json.dumps(result) if args.json else result["answer"])


if __name__ == "__main__":
    main()

"""An operator's admissions on one isolated research network. Only a kept, explicitly trusted caller can
receive the source of a cell. Parse here, execute only in the worker. Unsupported modules stay ordinary runs."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from rrotord.manifest import NAME
from rrotord.programs import Programs, Version
from rrotord.runner.record import Run
from rrotord.store import read_json

IMPORTS = {"from rrotor import Result", "from rrotor import Ctx, Result"}
ATTRIBUTES = {"Result.done", "dict.fromkeys"}
CALLS = ATTRIBUTES | {"len", "min", "max", "sum", "abs", "sorted", "list", "isinstance", "any", "ValueError"}


def eligible(source: str, function: str) -> str | None:
    """Accept a standalone cell or the typed op / _state / apply layout of the CHN list primitives.
    All helpers are inspected as well. Neither module initialization nor lifecycle hooks are admitted."""
    try:
        module = ast.parse(source)
    except SyntaxError:
        return None
    if len(module.body) not in (2, 4) or ast.unparse(module.body[0]) not in IMPORTS:
        return None
    definitions = module.body[1:]
    expected = [("op", {"xs"}), ("_state", {"rows"})] if len(definitions) == 3 else []
    permitted = CALLS | {name for name, _ in expected}
    expected.append((function, {"ctx, inputs", "ctx: Ctx, inputs: dict"}))
    for declaration, (name, signatures) in zip(definitions, expected, strict=True):
        if not isinstance(declaration, ast.FunctionDef) or declaration.name != name:
            return None
        if declaration.decorator_list or declaration.type_params or ast.unparse(declaration.args) not in signatures:
            return None
        if declaration.returns is not None and ast.unparse(declaration.returns) != "Result":
            return None
    if len({name for name, _ in expected}) != len(expected):
        return None
    for node in ast.walk(ast.Module(body=definitions, type_ignores=[])):
        if isinstance(node, ast.Name) and (node.id == "ctx" or node.id.startswith("__")):
            return None
        if isinstance(node, ast.Attribute) and ast.unparse(node) not in ATTRIBUTES:
            return None
        if isinstance(node, ast.Call) and ast.unparse(node.func) not in permitted:
            return None
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef, ast.Lambda)):
            return None
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node not in definitions:
            return None
    return "\n\n".join(map(ast.unparse, definitions))


class Admissions:
    def __init__(self, data: Path, programs: Programs) -> None:
        self.allowed: dict[tuple[str, str, str, str], tuple[Version, Version, str]] = {}
        self.pending: dict[str, tuple[Version, str, str, dict[str, Any]]] = {}
        for entry in read_json(data / "research" / "admissions.json", []):
            if not all(
                re.fullmatch(NAME, entry[k]) and re.fullmatch("[0-9a-f]{40}", entry[f"{k}_sha"])
                for k in ("caller", "cell")
            ):
                raise ValueError("A research admission needs program names and full commit SHAs.")
            caller = programs.by_sha(entry["caller"], entry["caller_sha"])
            cell = programs.by_sha(entry["cell"], entry["cell_sha"])
            if caller and cell:
                self.admit(caller, cell, entry["function"])

    def admit(self, caller: Version, cell: Version, function: str) -> bool:
        if not cell.manifest.pure or not cell.manifest.reuse or function not in cell.manifest.functions:
            return False
        body = eligible((cell.src / "program.py").read_text(), function)
        if body is None:
            return False
        self.allowed[caller.program, caller.commit_sha, cell.program, function] = caller, cell, body
        return True

    def source(self, run: Run, caller: Version, cell: Version, function: str) -> str | None:
        allowed = self.allowed.get((run.program, run.commit_sha, cell.program, function))
        if allowed and allowed[0] is caller and allowed[1] is cell:
            return allowed[2]
        return None

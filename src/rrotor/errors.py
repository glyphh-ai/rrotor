"""What the SDK raises. A program never needs to catch these: the worker turns each into a `failed` Result with
its stable code."""

from __future__ import annotations

from typing import Any


class ProgramError(Exception):
    """An error with a stable code, shown in the run's `failed` Result."""

    code: str = "E_PROGRAM"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class PartMissing(ProgramError):
    """Something a program asked for comes with a part this rrotor does not have (docs/concepts/parts.md)."""

    code = "E_PART_MISSING"

    def __init__(self, what: str, mod: str) -> None:
        super().__init__(f"{what} comes with the {mod} mod's part, which this rrotor does not have.")
        self.what, self.mod = what, mod


class DatabaseUndeclared(ProgramError):
    """`ctx.db` read by a program whose manifest asks for no SQLite database."""

    code = "E_DATABASE_UNDECLARED"

    def __init__(self) -> None:
        super().__init__('ctx.db is a SQLite database: add "databases": ["sqlite"] to glyphh.json.')


class StepUndeclared(ProgramError):
    """A step asked approval for is not named in the function's `approvals` in the manifest."""

    code = "E_STEP_UNDECLARED"

    def __init__(self, step: str) -> None:
        super().__init__(f"The step {step!r} is not in this function's approvals in glyphh.json.")
        self.step = step


class SecretUndeclared(ProgramError):
    """A secret read that the manifest's `secrets` does not name."""

    code = "E_SECRET_UNDECLARED"

    def __init__(self, name: str) -> None:
        super().__init__(f"The secret {name!r} is not in this program's secrets in glyphh.json.")
        self.name = name


class SecretMissing(ProgramError):
    """A declared secret with no value set (rrotor itself stops such a run before the function, `step: secrets`)."""

    code = "E_SECRET_MISSING"

    def __init__(self, name: str) -> None:
        super().__init__(f"The secret {name!r} is not set on this rrotor.")
        self.name = name


class CliError(ProgramError):
    """`ctx.cli` refused or failed: a CLI the manifest does not name, not on this rrotor, arguments it does not
    allow, a command the person declined, or one that did not run."""

    def __init__(self, message: str, code: str = "E_CLI") -> None:
        super().__init__(message)
        self.code = code

    @classmethod
    def undeclared(cls, name: str) -> CliError:
        return cls(
            f'The CLI {name!r} is not in this program\'s clis in glyphh.json (add "clis": ["{name}"]).',
            "E_CLI_UNDECLARED",
        )

    @classmethod
    def missing(cls, name: str) -> CliError:
        return cls(f"The CLI {name!r} is not on this rrotor.", "E_CLI_MISSING")


class GraphError(ProgramError):
    """`ctx.graph` refused or failed: a program whose manifest does not name the graph, one that only reads it
    writing, or a call the graph refused (E_GRAPH, with why)."""

    def __init__(self, message: str, code: str = "E_GRAPH") -> None:
        super().__init__(message)
        self.code = code

    @classmethod
    def undeclared(cls) -> GraphError:
        return cls(
            'ctx.graph is the rrotor\'s graph: add "graph": "read" (or "write") to glyphh.json.', "E_GRAPH_UNDECLARED"
        )

    @classmethod
    def readonly(cls) -> GraphError:
        return cls(
            'This program reads the graph: writing it needs "graph": "write" in glyphh.json.', "E_GRAPH_READONLY"
        )


class AdaError(ProgramError):
    """`ctx.ada` refused or failed: a program whose manifest does not name `ada`, one that only asks recording, a
    model that is not there (E_MODEL_MISSING), a case or a spec the kernel refused (E_SPEC, with where), or a call
    Ada refused (E_ADA, with why)."""

    def __init__(self, message: str, code: str = "E_ADA") -> None:
        super().__init__(message)
        self.code = code

    @classmethod
    def undeclared(cls) -> AdaError:
        return cls(
            'ctx.ada is the rrotor\'s Ada models: add "ada": "read" (or "write") to glyphh.json.', "E_ADA_UNDECLARED"
        )

    @classmethod
    def readonly(cls) -> AdaError:
        return cls(
            'This program asks Ada: recording, making or deleting needs "ada": "write" in glyphh.json.',
            "E_ADA_READONLY",
        )


class DuckError(ProgramError):
    """`ctx.duck` or `ctx.catalog` refused or failed: a program whose manifest does not name `duck`, one that only
    reads writing, a statement DuckDB could not run or that is not run here (E_DUCK, E_DUCK_DENIED), a file that is
    not the program's own (E_DUCK_FILE), one that took too long (E_DUCK_TIMEOUT), or data the access plan does not
    grant (E_ACCESS_DENIED)."""

    def __init__(self, message: str, code: str = "E_DUCK") -> None:
        super().__init__(message)
        self.code = code

    @classmethod
    def undeclared(cls) -> DuckError:
        return cls(
            'ctx.duck is the program\'s DuckDB database: add "duck": "read" (or "write") to glyphh.json.',
            "E_DUCK_UNDECLARED",
        )

    @classmethod
    def readonly(cls) -> DuckError:
        return cls('This program reads with DuckDB: writing needs "duck": "write" in glyphh.json.', "E_DUCK_READONLY")


class LocalModelError(ProgramError):
    """The local model refused a request or failed to answer it."""

    def __init__(self, message: str, code: str = "E_LOCAL_MODEL") -> None:
        super().__init__(message)
        self.code = code


class CallError(ProgramError):
    """`ctx.call` refused or failed: a function the manifest's `calls` does not name (E_CALL_UNDECLARED), no grant
    of `call` (E_CALL_DENIED), its chain's budget spent (E_BUDGET), or the child run's own failure, with its
    code."""

    def __init__(self, message: str, code: str = "E_CALL") -> None:
        super().__init__(message)
        self.code = code


class HistoryError(ProgramError):
    """`ctx.history` refused: a manifest that does not say `"history": "read"` (E_HISTORY_UNDECLARED), or an ask
    history does not take (E_HISTORY)."""

    def __init__(self, message: str, code: str = "E_HISTORY") -> None:
        super().__init__(message)
        self.code = code


class ProposeError(ProgramError):
    """`ctx.propose` refused: a manifest that does not say `"propose": true` (E_PROPOSE_UNDECLARED), files that are
    not a version of the program named (E_PROPOSE, E_DEPLOY), a contributor blocked (E_BLOCKED), the program a
    built-in (E_OWNER), the rules over proposals broken (E_RULES_PROPOSAL), or a test of a version (E_TRIAL)."""

    def __init__(self, message: str, code: str = "E_PROPOSE") -> None:
        super().__init__(message)
        self.code = code


class LoopError(ProgramError):
    """`ctx.recur` or `ctx.once` refused: a function that declares no loop (E_RECUR_UNDECLARED), a loop past its
    iterations, seconds or tokens (E_RECUR_LIMIT) or cancelled (E_LOOP_CANCELLED), inputs its function refuses
    (E_INPUTS), a once key refused (E_ONCE), or a test of a version (E_TRIAL)."""

    def __init__(self, message: str, code: str = "E_RECUR") -> None:
        super().__init__(message)
        self.code = code


class ComposeError(ProgramError):
    """`ctx.find` or `ctx.contract_check` refused: what it asked for is not well formed (E_FIND, E_CONTRACT), or a
    function it names is not on this rrotor (E_PROGRAM_MISSING, E_FUNCTION_MISSING)."""

    def __init__(self, message: str, code: str = "E_FIND") -> None:
        super().__init__(message)
        self.code = code


class GradeError(ProgramError):
    """`ctx.grade` refused: a manifest that does not say `"grades": true` (E_GRADES_UNDECLARED), no such run
    (E_RUN_MISSING), a score outside 0 to 1 (E_GRADE), or a test of a version (E_TRIAL)."""

    def __init__(self, message: str, code: str = "E_GRADE") -> None:
        super().__init__(message)
        self.code = code


class ConnectionsError(ProgramError):
    """`ctx.connection` refused or failed: a connection the manifest does not name (E_CONNECTION_UNDECLARED), a tool
    outside its scope (E_CONNECTION_TOOL), a Glyphh-managed one on a rrotor with no licence (E_LICENSE_REQUIRED), or
    a server that could not be reached or refused the call (E_CONNECTION)."""

    def __init__(self, message: str, code: str = "E_CONNECTION") -> None:
        super().__init__(message)
        self.code = code

    @classmethod
    def undeclared(cls, name: str) -> ConnectionsError:
        return cls(
            f"The connection {name!r} is not in this program's connections in glyphh.json.", "E_CONNECTION_UNDECLARED"
        )

    @classmethod
    def out_of_scope(cls, name: str, tool: str, tools: list[str]) -> ConnectionsError:
        allowed = ", ".join(tools) or "none"
        message = f"The connection {name} does not allow the tool {tool!r}: its tools are {allowed}."
        return cls(message, "E_CONNECTION_TOOL")


class NotJson(ProgramError):
    """A checkpoint's value or a Result's data that JSON cannot carry."""

    code = "E_NOT_JSON"


class Wait(BaseException):
    """Raised by `ctx.ask_approval` and `ctx.needs_input` when the answer is not there yet: the function stops, and
    the run answers the Result it carries. A BaseException, so a program's `except Exception` does not swallow it."""

    def __init__(self, result: object, pending: dict[str, Any]) -> None:
        super().__init__("waiting")
        self.result, self.pending = result, pending

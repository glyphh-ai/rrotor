"""The rrotor SDK: what a program imports. Standard library only.

    from rrotor import Ctx, Result

A program is a module with `load(ctx)`, its functions `fn(ctx, inputs) -> Result` and `end(ctx)`; rrotor runs it in
its sandbox (docs/concepts/programs.md)."""

from rrotor.ada import Ada
from rrotor.connection import Connection
from rrotor.ctx import Agent, AgentTurn, CliResult, Ctx, Secrets
from rrotor.duck import Catalog, Duck
from rrotor.errors import (
    AdaError,
    CallError,
    CliError,
    ComposeError,
    ConnectionsError,
    DatabaseUndeclared,
    DuckError,
    GradeError,
    GraphError,
    HistoryError,
    LocalModelError,
    LoopError,
    PartMissing,
    ProgramError,
    ProposeError,
    SecretMissing,
    SecretUndeclared,
    StepUndeclared,
)
from rrotor.graph import Graph
from rrotor.history import History
from rrotor.http import Http, Response
from rrotor.result import STATUSES, Result

__all__ = [
    "STATUSES",
    "Ada",
    "AdaError",
    "Agent",
    "AgentTurn",
    "CallError",
    "Catalog",
    "CliError",
    "CliResult",
    "ComposeError",
    "Connection",
    "ConnectionsError",
    "Ctx",
    "DatabaseUndeclared",
    "Duck",
    "DuckError",
    "GradeError",
    "Graph",
    "GraphError",
    "History",
    "HistoryError",
    "Http",
    "LocalModelError",
    "LoopError",
    "PartMissing",
    "ProgramError",
    "ProposeError",
    "Response",
    "Result",
    "SecretMissing",
    "SecretUndeclared",
    "Secrets",
    "StepUndeclared",
]

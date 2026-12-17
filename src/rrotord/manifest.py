"""glyphh.json, the program's manifest (docs/reference/manifest.md): read, checked, and its functions found in
program.py without running it (its syntax tree), since no program code runs outside the sandbox. A CLI
(docs/concepts/clis.md) has no program.py; an app (docs/concepts/apps.md) has one only when its page calls
functions."""

from __future__ import annotations

import ast
import datetime as dt
import json
import re
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import jsonschema
from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator

from rrotord.cron import Cron, zone
from rrotord.errors import BadRequest, DeployError

NAME = r"^[a-z][a-z0-9_]{0,62}$"
FUNCTION = r"^[a-z][a-z0-9_]{0,62}$"
CAPS = r"^[A-Z][A-Z0-9_]{0,63}$"  # a secret's name
HOST = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
PYTHON = "3.13"
RESERVED = frozenset({"load", "end"})
NPM = re.compile(
    r"^(?P<name>(@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*)@"
    r"(?P<version>\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?)$"
)
PYPI = re.compile(r"^(?P<name>[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?)==(?P<version>[0-9][0-9A-Za-z.!+_-]*)$")
IMAGE = re.compile(r"^(/usr/[A-Za-z0-9._+/-]+|[A-Za-z0-9._+-]{1,64})$")
COMMAND = re.compile(r"^[A-Za-z0-9._+-]{1,128}(/[A-Za-z0-9._+-]{1,128}){0,15}$")
ENV_NAME = r"^[A-Za-z_][A-Za-z0-9_]{0,127}$"
# secret:NAME takes a secret the run needs; secret?:NAME one it passes only when it is set (an optional API key)
SECRET_REF = re.compile(r"^secret(?P<optional>\?)?:(?P<name>[A-Z][A-Z0-9_]{0,63})$")
# rrotor:address is this rrotor's own address, from its configuration (the built-in glyphh CLI's GLYPHH_ADA_URL: the
# Ada it asks is the one here); where that address is a public one, its host is one the CLI's run may reach
OWN_ADDRESS = "rrotor:address"
HOME_FILE = re.compile(r"^[A-Za-z0-9._-]{1,128}(/[A-Za-z0-9._-]{1,128}){0,7}$")
# What rrotor sets in a CLI's environment itself: its PATH, HOME and temporary folder, and the egress proxy
ENV_RESERVED = frozenset({"PATH", "HOME", "TMPDIR", "NODE_USE_ENV_PROXY"})
PROXY_ENV = re.compile(r"^(http|https|all|no)_proxy$", re.IGNORECASE)
# The hosts an install source reaches beside the manifest's own (docs/concepts/clis.md): a release URL's host
# (GitHub serves its release assets from its object storage), npm's registry, PyPI's API and its files
GITHUB_ASSETS = frozenset({"objects.githubusercontent.com", "release-assets.githubusercontent.com"})
NPM_REGISTRY = "registry.npmjs.org"
PYPI_HOSTS = frozenset({"pypi.org", "files.pythonhosted.org"})
# What a page shown inside Claude may be (an applet, rrotord/applets.py): a page as it is, or one of rrotor's shells
# around it. A PDF is not one: an MCP App is an HTML document.
APPLETS = frozenset(
    {".html", ".htm", ".jsx", ".tsx", ".md", ".mmd", ".mermaid", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif"}
)
APPLET_REFUSED = "ui is a file inside src/: a page (.html, .jsx, .tsx), a .md document, a diagram or an image"
CALLEE = r"^[a-z][a-z0-9_]{0,62}\.[a-z][a-z0-9_]{0,62}$"  # a function of a program: <program>.<function>
# what a function's `calls` may name (docs/specs/chn-completion.md, 3): a function, every function of a program
# (`<program>.*`), any function (`*`) or any function of a program of a classification (`@DECIDE`)
CALLS = r"^(\*|[a-z][a-z0-9_]{0,62}\.(\*|[a-z][a-z0-9_]{0,62})|@[A-Z]{1,20})$"
DURATION = re.compile(r"^P(?!$)(\d+Y)?(\d+M)?(\d+W)?(\d+D)?(T(?=\d)(\d+H)?(\d+M)?(\d+(\.\d+)?S)?)?$")
SPANS = (365 * 86400, 30 * 86400, 7 * 86400, 86400, 0, 3600, 60, 1)  # each group of DURATION in seconds (0: the T)
EVENTS = ("published", "completed", "graph", "hook")  # what a function's `on` names


def seconds_of(duration: str) -> float:
    """An ISO 8601 duration (PT26H, P1D) in seconds, a year 365 days and a month 30; ValueError when it is none."""
    found = DURATION.match(duration)
    if found is None:
        raise ValueError(f"{duration!r} is not an ISO 8601 duration: PT26H, P1D")
    groups = (found.group(i) for i in (1, 2, 3, 4, 5, 6, 7, 8))
    return sum(float(part[:-1]) * span for part, span in zip(groups, SPANS, strict=True) if part and span)


class Trigger(BaseModel):
    """One event a function runs on (`on`, docs/concepts/runs.md, triggers): one of a dataset published, a function
    of a program done, a graph type written, or a hook posted to the function."""

    model_config = ConfigDict(extra="forbid")
    published: Annotated[str, Field(max_length=256)] | None = None
    completed: Annotated[str, Field(pattern=CALLEE)] | None = None
    graph: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")] | None = None
    hook: Literal[True] | None = None

    @model_validator(mode="after")
    def _one(self) -> Trigger:
        given = [k for k in EVENTS if getattr(self, k) is not None]
        if len(given) != 1:
            raise ValueError(
                "an event is one of {published: dataset}, {completed: program.function}, {graph: type}, {hook: true}"
            )
        if self.published is not None:
            dataset_kind(self.published)
        return self

    @property
    def kind(self) -> str:
        return next(k for k in EVENTS if getattr(self, k) is not None)

    @property
    def subject(self) -> str:
        """What the event names: the dataset, the function, the type; a hook's is empty (it names its function)."""
        return "" if self.hook else str(getattr(self, self.kind))


class Cached(BaseModel):
    """A function whose answer may be served again (`cache`, docs/specs/app-server.md, 3): fresh for `seconds`,
    then served for `stale` more while one run computes the next; one answer per distinct inputs (`by: inputs`) or
    one for everyone (`by: none`). Only a `done` answer is kept."""

    model_config = ConfigDict(extra="forbid")
    seconds: int = Field(ge=1, le=86400)
    stale: int = Field(0, ge=0, le=86400)
    by: Literal["inputs", "none"] = "inputs"


class Retry(BaseModel):
    """A triggered run that failed, run again (`retry`): at most `max` more times, `backoff` (an ISO 8601 duration,
    a day at most) before the first, twice as long before each next one; then its event is dead letter."""

    model_config = ConfigDict(extra="forbid")
    max: int = Field(ge=0, le=20)
    backoff: str = "PT30S"

    @field_validator("backoff")
    @classmethod
    def _backoff(cls, value: str) -> str:
        if not DURATION.match(value) or seconds_of(value) > 86400:
            raise ValueError("backoff is an ISO 8601 duration of a day at most: PT30S, PT5M")
        return value

    def wait(self, attempt: int) -> float:
        """The seconds before retry `attempt` (1, the first): the backoff, doubled each time."""
        return seconds_of(self.backoff) * float(2 ** (attempt - 1))


class Conditions(BaseModel):
    """What must hold of a function's inputs (`pre`) or of its inputs and outputs (`post`): variables and rules in
    the language of the rules (rrotord/reason.py), each variable bound from the top-level field of the same name
    (`pre`), or `in_<field>` and `out_<field>` (`post`). Checked by proof when the function is called or ends."""

    model_config = ConfigDict(extra="forbid")
    vars: dict[Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")], Any] = Field(max_length=50)
    rules: list[Annotated[str, Field(min_length=1, max_length=1000)]] = Field(min_length=1, max_length=50)


class Recurs(BaseModel):
    """A declared loop (`recurs`, docs/specs/chn-completion.md, 1): the function may run itself again with new inputs
    (ctx.recur), as a new run once this one ends `done`, at most `max` iterations in all, within `seconds` of the
    first and `tokens` of inference, all its iterations together (each unset: no limit of its own)."""

    model_config = ConfigDict(extra="forbid")
    max: int = Field(ge=2, le=1_000_000)
    seconds: int | None = Field(None, ge=1)
    tokens: int | None = Field(None, ge=1)


class Function(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memo: bool = Field(False, strict=True, exclude_if=lambda value: not value)
    description: str = ""
    inputs: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    approvals: list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")]] = []
    writes: bool | None = None  # whether it runs on the head; unset: the program's `data` (docs/specs/cluster.md, 3)
    # its applet (docs/concepts/applets.md): a page in src/ its Result is shown in, inside Claude, as an MCP App
    ui: str | None = None

    @field_validator("ui")
    @classmethod
    def _ui(cls, value: str | None) -> str | None:
        if value is not None and (
            not HOME_FILE.match(value)
            or {".", ".."} & set(value.split("/"))
            or PurePosixPath(value).suffix.lower() not in APPLETS
        ):
            raise ValueError(APPLET_REFUSED)
        return value

    # what its Result's data is, as a JSON Schema (docs/reference/manifest.md, contract): said, not enforced
    outputs: dict[str, Any] | None = None

    @field_validator("inputs", "outputs")
    @classmethod
    def _schema(cls, value: dict[str, Any] | None, info: ValidationInfo) -> dict[str, Any] | None:
        if value is None:
            return value
        try:
            jsonschema.Draft202012Validator.check_schema(value)
        except jsonschema.SchemaError as err:
            raise ValueError(f"{info.field_name} is not a JSON Schema: {err.message}") from None
        return value

    # the functions of other programs it calls with ctx.call, `<program>.<function>` (docs/concepts/runs.md, calls):
    # a call needs one named here and a grant of `call` in the access plan
    calls: list[Annotated[str, Field(pattern=CALLS)]] = Field([], max_length=50)
    # the events it runs on (docs/concepts/runs.md, triggers): a dataset published, a function done, a graph type
    # written, a hook posted to it
    on: list[Trigger] = Field([], max_length=50)
    retry: Retry | None = None  # a triggered run that failed, run again: at most `max` times, `backoff` doubling
    recurs: Recurs | None = None  # a loop it may run as (ctx.recur); none: it never runs itself again
    # what must hold of its inputs before a run (`pre`) and of its inputs and outputs after one ends done (`post`),
    # proved by rrotor (rrotord/contracts.py): a call that breaks `pre` is refused, a run that breaks `post` fails
    pre: Conditions | None = None
    post: Conditions | None = None
    cache: Cached | None = None  # its answer served again for a time, to everyone who asks (rrotord/served.py)

    @field_validator("calls")
    @classmethod
    def _calls(cls, value: list[str]) -> list[str]:
        for named in value:
            if named.startswith("@") and named[1:] not in CLASSIFICATIONS:
                raise ValueError(f"{named} names no classification: one of {', '.join(CLASSIFICATIONS)}")
        return list(dict.fromkeys(value))


def names_callee(calls: list[str], program: str, function: str, classifications: list[str]) -> bool:
    """Whether a function's `calls` names `program.function`: by its name, `<program>.*`, `*`, or `@<C>` for a
    program whose contract says the classification `C`. Naming it is not leave to call it: a grant is."""
    for named in calls:
        if named in (f"{program}.{function}", f"{program}.*", "*"):
            return True
        if named.startswith("@") and named[1:] in classifications:
            return True
    return False


# A program's contract (docs/reference/manifest.md, contract; docs/specs/semantic-pipelines.md, D1): what it is,
# what it reads and what it makes, said for discovery. Descriptive: rrotor checks its shape, not the program's code.
CLASSIFICATIONS = (
    "SOURCE",
    "TRANSFORM",
    "RESOLVE",
    "VALIDATE",
    "REASON",
    "DECIDE",
    "PUBLISH",
    "ACT",
    "PRESENT",
    "COMPOSE",
)
Classification = Literal[
    "SOURCE", "TRANSFORM", "RESOLVE", "VALIDATE", "REASON", "DECIDE", "PUBLISH", "ACT", "PRESENT", "COMPOSE"
]
COLUMN = r"^[A-Za-z_][A-Za-z0-9_]{0,62}$"  # a DuckDB table's or column's name (rrotord/duck.py, TABLE)
# A dataset by its name in the data catalog (rrotord/policy.py): each kind's own shape
DATASET = re.compile(
    r"^(?:duck:(?P<duck>[a-z][a-z0-9_]{0,62})/[A-Za-z_][A-Za-z0-9_]{0,62}"
    r"|file:(?P<file>[a-z][a-z0-9_]{0,62})/(?:files|data)/[A-Za-z0-9._-]{1,128}(?:/[A-Za-z0-9._-]{1,128}){0,15}"
    r"|sqlite:(?P<sqlite>[a-z][a-z0-9_]{0,62})"
    r"|graph:(?P<graph>[a-z][a-z0-9_]{0,62})"
    r"|ada:(?P<ada>[a-z0-9][a-z0-9_.-]{0,62})"
    r"|connection:(?P<connection>[a-z][a-z0-9_]{0,52}))$"  # one of the program's own connections, consumed only
)
RESERVED_TYPES = frozenset({"program", "dataset", "publication"})  # graph types rrotor alone writes (graph.py)
DatasetId = Annotated[str, Field(max_length=256)]


def dataset_kind(name: str) -> tuple[str, str]:
    """A dataset's kind and, for a program's own store (duck, file, sqlite), the program it is; ValueError when the
    name is not one the catalog uses."""
    found = DATASET.match(name)
    if found is None or {".", ".."} & set(name.split("/")):
        raise ValueError(
            f"{name!r} is not a dataset's name: duck:<program>/<table>, file:<program>/files/<path>, "
            "file:<program>/data/<path>, sqlite:<program>, graph:<type>, ada:<model> or connection:<name>"
        )
    kind = next(k for k, v in found.groupdict().items() if v is not None)
    return kind, found[kind] if kind in ("duck", "file", "sqlite") else ""


class Cost(BaseModel):
    """What one run of a program is expected to cost (`contract.cost`): said, kept in the graph and among the facts
    the rules read (`expected_seconds`, `expected_tokens`)."""

    model_config = ConfigDict(extra="forbid")
    seconds: float | None = Field(None, ge=0)
    tokens: int | None = Field(None, ge=0)


class Contract(BaseModel):
    """What a program is and what it reads and makes (`contract`, docs/reference/manifest.md)."""

    model_config = ConfigDict(extra="forbid")
    classifications: list[Classification] = Field([], max_length=len(CLASSIFICATIONS))
    purpose: Annotated[str, Field(max_length=2000)] = ""
    consumes: list[DatasetId] = Field([], max_length=50)
    produces: list[DatasetId] = Field([], max_length=50)
    side_effects: Literal["none", "internal", "external"] | None = None
    idempotent: bool | None = None
    # whether the same inputs always give the same outputs (no model, no clock, no outside call that varies)
    deterministic: bool | None = None
    cost: Cost | None = None  # what one run is expected to cost: its seconds and inference tokens

    @field_validator("classifications", "consumes", "produces")
    @classmethod
    def _once(cls, value: list[str], info: ValidationInfo) -> list[str]:
        if info.field_name != "classifications":
            for name in value:
                dataset_kind(name)
        return list(dict.fromkeys(value))


class Dataset(BaseModel):
    """One of its DuckDB tables, said (`datasets`, docs/reference/manifest.md): its key, its columns and, for
    publication (not built yet), its checks, rules, freshness and how its schema may change. Kept, not enforced."""

    model_config = ConfigDict(extra="forbid")
    key: list[Annotated[str, Field(pattern=COLUMN)]] = Field(min_length=1, max_length=16)
    columns: dict[Annotated[str, Field(pattern=COLUMN)], Annotated[str, Field(pattern=r"^[A-Za-z][^\x00-\x1f]{0,63}$")]]
    checks: list[Annotated[str, Field(min_length=1, max_length=2000)]] = Field([], max_length=100)
    rules: Annotated[str, Field(pattern=r"^ruleset/[a-z][a-z0-9_]{0,62}$")] | None = None  # a ruleset node
    freshness: str | None = None  # an ISO 8601 duration: PT26H
    evolution: Annotated[str, Field(pattern=r"^(additive|[a-z][a-z0-9_]{0,62})$")] = "additive"

    @field_validator("freshness")
    @classmethod
    def _freshness(cls, value: str | None) -> str | None:
        if value is not None and not DURATION.match(value):
            raise ValueError("freshness is an ISO 8601 duration: PT26H, P1D")
        return value

    @model_validator(mode="after")
    def _key(self) -> Dataset:
        if not self.columns:
            raise ValueError("columns names at least one column: {name: type}")
        unknown = sorted(set(self.key) - set(self.columns))
        if unknown:
            raise ValueError(f"key names {', '.join(unknown)}, not among its columns")
        return self


class Schedule(BaseModel):
    """A function the daemon calls on a cron schedule (docs/concepts/schedules.md)."""

    model_config = ConfigDict(extra="forbid")
    function: Annotated[str, Field(pattern=FUNCTION)]
    cron: str
    tz: str = "UTC"
    input: dict[str, Any] = Field(default_factory=dict)
    name: Annotated[str, Field(pattern=NAME)] | None = None  # the function's name by default

    @field_validator("cron")
    @classmethod
    def _cron(cls, value: str) -> str:
        Cron.parse(value)
        return value

    @field_validator("tz")
    @classmethod
    def _tz(cls, value: str) -> str:
        zone(value)
        return value

    @property
    def id(self) -> str:
        return self.name or self.function

    def next_after(self, after: dt.datetime) -> dt.datetime:
        return Cron.parse(self.cron).next_after(after, zone(self.tz))


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seconds: int = Field(300, ge=1, le=3600)
    memory_mb: int = Field(512, ge=64, le=8192)


SOURCES = ("url", "npm", "pypi", "image")


class Install(BaseModel):
    """Where a CLI comes from, pinned (docs/concepts/clis.md): one source, and the SHA-256 of what is downloaded
    (optional for a binary already in the image, checked when given)."""

    model_config = ConfigDict(extra="forbid")
    url: str | None = None  # a release's tarball, zip or binary, over HTTPS
    npm: str | None = None  # name@exact-version
    pypi: str | None = None  # name==exact-version: the wheel whose SHA-256 is sha256
    image: str | None = None  # a binary in the image: its name on PATH or its path under /usr
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None

    @model_validator(mode="after")
    def _source(self) -> Install:
        given = [k for k in SOURCES if getattr(self, k) is not None]
        if len(given) != 1:
            raise ValueError("install names one source: url, npm, pypi or image")
        if self.sha256 is None and self.source != "image":
            raise ValueError(f"install from {self.source} needs its sha256, the checksum of what is downloaded")
        if self.url is not None:
            parts = urlsplit(self.url)
            if parts.scheme != "https" or not HOST.match(parts.hostname or "") or parts.username or parts.port:
                raise ValueError("install.url is an https:// address on port 443, with no user or password")
        if self.npm is not None and not NPM.match(self.npm):
            raise ValueError("install.npm is name@version, an exact version (1.2.3)")
        if self.pypi is not None and not PYPI.match(self.pypi):
            raise ValueError("install.pypi is name==version, an exact version")
        if self.image is not None and (not IMAGE.match(self.image) or ".." in self.image.split("/")):
            raise ValueError("install.image is a binary's name on PATH, or its path under /usr")
        return self

    @property
    def source(self) -> str:
        return next(k for k in SOURCES if getattr(self, k) is not None)

    @property
    def pinned(self) -> str:
        """What is installed, as the manifest names it."""
        return str(getattr(self, self.source))

    def implied_hosts(self) -> frozenset[str]:
        """The hosts the install reaches beside the manifest's own `hosts`."""
        if self.url is not None:
            host = urlsplit(self.url).hostname or ""
            return frozenset({host} | (GITHUB_ASSETS if host == "github.com" else set()))
        if self.npm is not None:
            return frozenset({NPM_REGISTRY})
        if self.pypi is not None:
            return PYPI_HOSTS
        return frozenset()


Pattern = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00\n\r]+$")]
Env = dict[Annotated[str, Field(pattern=ENV_NAME)], Annotated[str, Field(max_length=4096)]]


def _check_env(value: dict[str, str]) -> dict[str, str]:
    for name, text in value.items():
        if name in ENV_RESERVED or name.startswith("LD_") or PROXY_ENV.match(name):
            raise ValueError(f"{name} is set by rrotor (PATH, HOME, TMPDIR, the proxy, LD_*): leave it out")
        if text.startswith(("secret:", "secret?:")) and not SECRET_REF.match(text):
            raise ValueError(f"{name}: secret:NAME (or secret?:NAME) names a secret, ^[A-Z][A-Z0-9_]{{0,63}}$")
        if text.startswith("rrotor:") and text != OWN_ADDRESS:
            raise ValueError(f"{name}: {OWN_ADDRESS} is this rrotor's own address; rrotor: names nothing else")
    return value


def _refs(env: dict[str, str]) -> dict[str, re.Match[str]]:
    return {k: m for k, v in env.items() if (m := SECRET_REF.match(v))}


class Login(BaseModel):
    """How a CLI signs in from afar (docs/concepts/clis.md, signing in): the command that starts its sign-in, run
    on a pseudo-terminal and kept running while the person opens its address on their phone; the code they paste (or
    the address the browser ended on) is typed into it by program_continue."""

    model_config = ConfigDict(extra="forbid")
    args: list[Annotated[str, Field(max_length=8192)]] = Field(max_length=16)  # its arguments ([]: the bare command)
    env: Env = {}  # beside the CLI's own env, for the sign-in only
    listen: bool = False  # it listens on loopback for the browser's redirect: TCP inside the sandbox left open
    paste: bool = True  # it waits for a code pasted back; false: it finds out itself (a device code, polling)
    code: Annotated[str, Field(max_length=200)] | None = None  # a regex for its device code; a generic one otherwise
    signed_in: Annotated[str, Field(pattern=HOME_FILE.pattern)] | None = None  # a file in HOME that means it is done
    home_files: dict[Annotated[str, Field(pattern=HOME_FILE.pattern)], Annotated[str, Field(max_length=65536)]] = {}
    seconds: int = Field(600, ge=30, le=1800)  # its time running (not the time it waits for the person)

    @field_validator("env")
    @classmethod
    def _env(cls, value: dict[str, str]) -> dict[str, str]:
        return _check_env(value)

    @field_validator("code")
    @classmethod
    def _code(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                re.compile(value)
            except re.error as err:
                raise ValueError(f"login.code is not a regular expression: {err}") from None
        return value

    @field_validator("signed_in", "home_files")
    @classmethod
    def _inside(cls, value: Any) -> Any:
        for path in [value] if isinstance(value, str) else (value or {}):
            if {".", ".."} & set(path.split("/")):
                raise ValueError(f"{path} is a path inside HOME, without . or ..")
        return value


class Agent(BaseModel):
    """How a CLI is spoken to as an agent (docs/concepts/acp-agents.md): the arguments that start it in its
    Agent Client Protocol mode (ACP: JSON-RPC over its stdin and stdout), kept running across the session's turns."""

    model_config = ConfigDict(extra="forbid")
    args: list[Annotated[str, Field(max_length=8192)]] = Field(max_length=16)  # e.g. ["--acp"]
    seconds: int = Field(1800, ge=30, le=3600)  # its time working, over the session (not the time it waits)


class Key(BaseModel):
    """A vendor's API key a CLI is given without ever holding it (docs/concepts/clis.md, keys): its run's env has a
    stand-in for the key (`env`) and the vendor's address as plain HTTP (`base_url`, with `base_path`); the egress
    proxy forwards what the CLI sends there over HTTPS, setting the key's header (`prefix`, then the secret's value)
    on the way out. The value stays in rrotord: nothing in the sandbox can print it."""

    model_config = ConfigDict(extra="forbid")
    secret: Annotated[str, Field(pattern=CAPS)]
    host: Annotated[str, Field(pattern=r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")]  # exact: no *.
    header: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9-]{0,63}$")]
    prefix: Annotated[str, Field(max_length=32, pattern=r"^[A-Za-z0-9 ._-]*$")] = ""  # e.g. "Bearer "
    env: Annotated[str, Field(pattern=ENV_NAME)]  # the variable the CLI reads its key from: given a stand-in
    base_url: Annotated[str, Field(pattern=ENV_NAME)]  # the variable the CLI reads the vendor's address from
    base_path: Annotated[str, Field(max_length=64, pattern=r"^(/[A-Za-z0-9._-]+)*$")] = ""  # e.g. "/v1"


class Cli(BaseModel):
    """A command-line tool rrotor runs in the sandbox (`"kind": "cli"`, docs/concepts/clis.md)."""

    model_config = ConfigDict(extra="forbid")
    install: Install
    command: str  # what runs: a path in the install (or a name found in it), npm's bin, PyPI's console script
    allow: list[Pattern] = []  # globs over the arguments, joined as a shell would quote them; none: any
    approvals: list[Pattern] = []  # the arguments that wait for the person's approval first
    deny: list[Pattern] = []  # globs over each argument alone (and a --flag's name before =): one matching refuses
    env: Env = {}
    keys: list[Key] = Field([], max_length=8)  # vendors' API keys the egress proxy sets, never in the sandbox
    home: bool = False  # a private HOME kept across calls
    interactive: bool = False
    login: Login | None = None  # how it signs in from afar (cli_login); needs its private HOME to keep the sign-in
    agent: Agent | None = None  # how it is spoken to as an agent, by ACP (agent_start); none: one-shot commands only

    @field_validator("command")
    @classmethod
    def _command(cls, value: str) -> str:
        if not COMMAND.match(value) or {".", ".."} & set(value.split("/")):
            raise ValueError("command is a name, or a relative path inside the install")
        return value

    @field_validator("env")
    @classmethod
    def _env(cls, value: dict[str, str]) -> dict[str, str]:
        return _check_env(value)

    @field_validator("interactive")
    @classmethod
    def _interactive(cls, value: bool) -> bool:
        if value:
            raise ValueError("interactive sessions are not built yet: this release runs one-shot commands only")
        return value

    @model_validator(mode="after")
    def _image(self) -> Cli:
        image = self.install.image
        if image is not None and self.command != image.rsplit("/", 1)[-1]:
            raise ValueError(f"command is the image binary's name, {image.rsplit('/', 1)[-1]}")
        if self.login is not None and not self.home:
            raise ValueError("login keeps its sign-in in the CLI's private HOME: set home to true")
        for key in self.keys:
            _check_env({key.env: "", key.base_url: ""})
            taken = {key.env, key.base_url} & (set(self.env) | set(self.login.env if self.login else {}))
            if taken:
                raise ValueError(f"{', '.join(sorted(taken))}: set by keys, so not in env as well")
        if len({key.host for key in self.keys}) < len(self.keys):
            raise ValueError("keys: one key for each host")
        return self

    def secret_refs(self, login: bool = False) -> dict[str, str]:
        """Each variable that takes a secret, and the secret's name (a sign-in's own env beside, with `login`)."""
        env = self.env | (self.login.env if login and self.login else {})
        return {k: m["name"] for k, m in _refs(env).items()}

    def optional_secrets(self) -> set[str]:
        """The secrets only ever taken as secret?:NAME, and the keys' (a key not set: the CLI goes on its sign-in): a
        run goes without them when they are not set."""
        refs = list(_refs(self.env).values()) + (list(_refs(self.login.env).values()) if self.login else [])
        keys = {key.secret for key in self.keys}
        return ({m["name"] for m in refs} | keys) - {m["name"] for m in refs if not m["optional"]}


ENTRY = HOME_FILE  # the same shape as a relative path in HOME: a file in src/, up to eight parts
ROLE = r"^[A-Za-z0-9][A-Za-z0-9_.@:/ -]{0,119}$"
LIBRARY = r"^https://([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$"  # an https origin, no path, no port
# What an app's entry may be, by its extension (lower-cased), and the type it is unless the manifest says one;
# `dashboard` and `deck` are never inferred (docs/concepts/apps.md; the server's docs/specs/apps.md, 4.1).
AppType = Literal["page", "dashboard", "doc", "diagram", "deck", "design"]
ENTRIES: dict[str, AppType] = {
    ".html": "page",
    ".htm": "page",
    ".jsx": "page",
    ".tsx": "page",
    ".md": "doc",
    ".pdf": "doc",
    ".mmd": "diagram",
    ".mermaid": "diagram",
    ".svg": "diagram",
    ".png": "design",
    ".jpg": "design",
    ".jpeg": "design",
    ".webp": "design",
    ".gif": "design",
}
ENTRY_REFUSED = "entry is a page (.html, .jsx, .tsx), a document (.md, .pdf), a diagram (.mmd, .svg) or an image"


def entry_type(entry: str) -> AppType | None:
    """The type an entry is by its extension; None for an extension that is no entry."""
    return ENTRIES.get(PurePosixPath(entry).suffix.lower())


class App(BaseModel):
    """A page Claude wrote, served to the org's people (`"kind": "app"`, docs/concepts/apps.md): its entry
    file in src/, its type, its title, the roles that may open it (none: everyone in the org) and the functions
    the page may call."""

    model_config = ConfigDict(extra="forbid")
    entry: str = "index.html"  # the file opened at /apps/<name>/, in src/: one of ENTRIES
    type: AppType | None = None  # what the app is; absent, the entry's own (ENTRIES)
    title: Annotated[str, Field(min_length=1, max_length=120)]
    roles: list[Annotated[str, Field(pattern=ROLE)]] = Field([], max_length=50)
    functions: list[Annotated[str, Field(pattern=FUNCTION)]] = Field([], max_length=100)
    # Open to anyone, signed in or not: the page, its files and its stream; and of its functions, the ones named
    # here alone (each a subset of `functions`), rate-limited per address (docs/concepts/apps.md, public apps).
    public: bool = False
    public_functions: list[Annotated[str, Field(pattern=FUNCTION)]] = Field([], max_length=100)
    # The programs whose events (ctx.emit) the page may follow besides its own, by name.
    streams: list[Annotated[str, Field(pattern=NAME)]] = Field([], max_length=20)
    # The page's own third-party libraries: https origins its scripts and styles may load from, besides rrotor's
    # CDNs. A change to them is a change of dependencies, which waits for the admin (docs/concepts/reviews.md).
    libraries: list[Annotated[str, Field(pattern=LIBRARY)]] = Field([], max_length=20)
    # What of the viewer's device the page may ask for: "microphone". No browser lets a sandboxed page (its origin
    # opaque) use the microphone, so such a page is served on its own host instead (rrotord/passes.py, own hosts).
    # A change to them is a change of dependencies, which waits for the admin.
    permissions: list[Literal["microphone"]] = Field([], max_length=5)

    @field_validator("entry")
    @classmethod
    def _entry(cls, value: str) -> str:
        if not ENTRY.match(value) or {".", ".."} & set(value.split("/")):
            raise ValueError("app.entry is a file inside src/, by its relative path")
        if entry_type(value) is None:
            raise ValueError(ENTRY_REFUSED)
        return value

    @model_validator(mode="after")
    def _type(self) -> App:
        if self.type is None:
            self.type = entry_type(self.entry)  # never None: _entry checked the extension
        if set(self.public_functions) - set(self.functions):
            raise ValueError("app.public_functions are some of app.functions")
        if self.public_functions and not self.public:
            raise ValueError("app.public_functions are for a public app (app.public: true)")
        return self

    @field_validator("roles")
    @classmethod
    def _roles(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(r.strip().lower() for r in value))

    def allows(self, roles: set[str]) -> bool:
        """Whether a viewer with these roles (their role and groups, lower-cased) may open the page."""
        return not self.roles or bool(set(self.roles) & {r.lower() for r in roles})


class AdaAccess(BaseModel):
    """`"ada": {"access": "write", "learn": "approved"}` (docs/concepts/ada.md, approved learning): what `"ada":
    "<access>"` says, and whether an outcome it gives a case (a grade, a record with its outcome) needs an approval
    the run holds."""

    model_config = ConfigDict(extra="forbid")
    access: Literal["read", "write"]
    learn: Literal["any", "approved"] = "any"

    @model_validator(mode="after")
    def _learns(self) -> AdaAccess:
        if self.learn == "approved" and self.access != "write":
            raise ValueError('learn: "approved" is about the outcomes it records: set access to "write"')
        return self


# A connection (docs/concepts/connections.md; rrotord/connections.py): an outside tool server rrotor calls for the
# program, never its sandbox. Its name is snake_case, short enough that CONNECTION_<NAME> is a secret's name.
CONNECTION = r"^[a-z][a-z0-9_]{0,52}$"
CONNECTION_SECRET = "CONNECTION_"  # noqa: S105  (a name's prefix, no secret) + the name in capitals: an MCP server's auth header value, in the vault
TOOL = r"^[A-Za-z0-9_./-]{1,128}$"  # an MCP tool's name
APP_SLUG = r"^[a-z0-9][a-z0-9_-]{0,99}$"  # a Pipedream app's slug
MCP_REFUSED = "mcp is the server's https:// address, with no user or password"


class Connection(BaseModel):
    """`{"mcp": "https://host/mcp", "tools": [...]}`, an MCP server the org brings itself, or `{"app": "<slug>",
    "tools": [...]}`, a Glyphh-managed one; `tools` is what the program may call of it (none: nothing)."""

    model_config = ConfigDict(extra="forbid")
    mcp: str | None = None
    app: Annotated[str, Field(pattern=APP_SLUG)] | None = None
    tools: list[Annotated[str, Field(pattern=TOOL)]] = Field([], max_length=500)
    # the server is another rrotor's /mcp: its calls carry the run's lineage (rrotord/federation.py), and ctx.remote
    # reaches it; any other server is sent none
    rrotor: bool = False

    @model_validator(mode="after")
    def _kind(self) -> Connection:
        if (self.mcp is None) == (self.app is None):
            raise ValueError('a connection is {"mcp": "https://..."} or {"app": "<app>"}, one of them')
        if self.rrotor and self.mcp is None:
            raise ValueError('"rrotor": true is a connection to another rrotor\'s /mcp, {"mcp": "https://..."}')
        if self.mcp is not None:
            parts = urlsplit(self.mcp)
            try:
                parts.port  # noqa: B018  (a port that does not read is refused)
            except ValueError:
                raise ValueError(MCP_REFUSED) from None
            host = parts.hostname or ""
            if parts.scheme != "https" or not HOST.match(host) or host.startswith("*.") or parts.username:
                raise ValueError(MCP_REFUSED)
        return self

    @property
    def kind(self) -> Literal["mcp", "app"]:
        return "mcp" if self.mcp is not None else "app"

    @property
    def host(self) -> str | None:
        """An MCP server's host: added to the program's egress allowlist."""
        return urlsplit(self.mcp).hostname if self.mcp is not None else None


def connection_secret(name: str) -> str:
    """The secret an MCP connection's credential is kept as: CONNECTION_<NAME>."""
    return CONNECTION_SECRET + name.upper()


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(pattern=NAME)]
    kind: Literal["program", "cli", "app"] = "program"  # what runs: program.py's functions, a CLI's command, a page
    version: int | None = Field(None, ge=1)
    description: str = ""
    python: str = PYTHON
    functions: dict[Annotated[str, Field(pattern=FUNCTION)], Function] = {}  # a program's: at least one
    cli: Cli | None = None  # a CLI's: what it installs and runs
    app: App | None = None  # an app's: its page, title, roles and the functions the page calls
    hosts: list[str] = []
    secrets: list[Annotated[str, Field(pattern=CAPS)]] = []  # what it reads from the vault (rrotord/vault.py)
    # of its secrets, those a run goes without when they are not set (an optional API key): ctx.secrets.get is None
    optional_secrets: list[Annotated[str, Field(pattern=CAPS)]] = []
    # sqlite: a database file in its data folder, opened as ctx.db (rrotor's own); the others are parts, not built yet
    databases: list[Literal["sqlite", "postgres", "mongodb", "neo4j"]] = []
    needs: list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")]] = []  # parts by name
    limits: Limits = Limits()
    connectors: list[str] = []
    data: bool = False
    schedules: list[Schedule] = []  # functions the daemon calls on a cron schedule (rrotord/scheduler.py)
    clis: list[Annotated[str, Field(pattern=NAME)]] = []  # the CLIs on this rrotor its functions run (ctx.cli)
    # the rrotor's graph (rrotord/graph.py), as ctx.graph: read it, or write it too (a pipeline); unset: neither
    graph: Literal["read", "write"] | None = None
    # the rrotor's Ada models (rrotord/ada.py), as ctx.ada: decide and describe, or record, make and delete too; or
    # {access, learn}: with learn "approved", an outcome is given only with a person's approval (docs/concepts/ada.md)
    ada: Literal["read", "write"] | AdaAccess | None = None
    # its own DuckDB database (rrotord/duck.py), as ctx.duck: query (its files, what it is granted), or keep tables too
    duck: Literal["read", "write"] | None = None
    # its calls may carry folders of this machine (rrotord/folders.py), mounted for the run and told as ctx.folders
    folders: bool = False
    # its worker is kept live and serves its calls on threads, sharing its module (rrotord/runner/live.py); false: a
    # process of its own for each run (it keeps one call's things in its globals, or runs what a person gave it)
    reuse: bool = True
    local_model: bool = Field(False, strict=True, exclude_if=lambda value: not value)
    pure: bool = Field(False, strict=True, exclude_if=lambda value: not value)
    trajectory: bool = Field(False, strict=True, exclude_if=lambda value: not value)
    # it may propose a version of a program (ctx.propose): placed, screened, and waiting for the admin always
    propose: bool = False
    # the runs' history of every program here (ctx.history): what ran and how it ended, never inputs or results
    history: Literal["read"] | None = None
    # it may grade another run (ctx.grade): a score kept on that run and in the outcomes (rrotord/outcomes.py)
    grades: bool = False
    # what it is and what it reads and makes (docs/reference/manifest.md, contract): for discovery, never a grant
    contract: Contract | None = None
    # its DuckDB tables, said: key, columns, and what publication will check (docs/reference/manifest.md, datasets)
    datasets: dict[Annotated[str, Field(pattern=COLUMN)], Dataset] = Field({}, max_length=100)
    # the outside tool servers rrotor calls for it (rrotord/connections.py), as ctx.connection(name)
    connections: dict[Annotated[str, Field(pattern=CONNECTION)], Connection] = {}

    @model_validator(mode="after")
    def _repeatable(self) -> Manifest:
        for fn in self.functions.values():
            if self.pure or fn.memo:
                if not self.contract or self.contract.deterministic is not True or self.contract.side_effects != "none":
                    raise ValueError("memo and pure require a deterministic contract with side_effects 'none'.")
                if (
                    fn.writes
                    or fn.calls
                    or fn.approvals
                    or self.data
                    or self.secrets
                    or self.egress()
                    or self.local_model
                    or self.databases
                ):
                    raise ValueError("memo and pure cannot write, call out, request approvals or require secrets.")
        return self

    def egress(self) -> frozenset[str]:
        """The hosts its sandbox may reach: its `hosts`, and each MCP connection's."""
        return frozenset(self.hosts) | {c.host for c in self.connections.values() if c.host is not None}

    def connection_secrets(self) -> dict[str, str]:
        """Each MCP connection's credential, by the secret it is kept as (optional: none, no auth)."""
        return {connection_secret(n): n for n, c in self.connections.items() if c.kind == "mcp"}

    @field_validator("hosts")
    @classmethod
    def _hosts(cls, value: list[str]) -> list[str]:
        for host in value:
            if not HOST.match(host):
                raise ValueError(f"{host!r} is not a host name")
        return value

    @field_validator("python")
    @classmethod
    def _python(cls, value: str) -> str:
        if value != PYTHON:
            raise ValueError(f"this rrotor runs Python {PYTHON}")
        return value

    @model_validator(mode="after")
    def _optional(self) -> Manifest:
        unknown = sorted(set(self.optional_secrets) - set(self.secrets))
        if unknown:
            raise ValueError(f"optional_secrets names {', '.join(unknown)}, not in secrets: declare it there")
        return self

    def optional(self) -> set[str]:
        """The secrets a run goes without when they are not set: its optional_secrets, and a CLI's secret?:NAME."""
        return set(self.optional_secrets) | (self.cli.optional_secrets() if self.cli else set())

    @model_validator(mode="after")
    def _functions(self) -> Manifest:
        if self.kind == "cli":
            return self._a_cli()
        if self.cli is not None:
            raise ValueError('cli is for a manifest of "kind": "cli"')
        if self.kind == "app":
            self._an_app()
        elif self.app is not None:
            raise ValueError('app is for a manifest of "kind": "app"')
        elif not self.functions:
            raise ValueError("functions names at least one function")
        reserved = RESERVED & set(self.functions)
        if reserved:
            raise ValueError(f"{', '.join(sorted(reserved))} cannot be a function: load and end run on their own")
        for function in self.functions.values():
            if function.writes is None:
                function.writes = self.keeps_data  # safe: a program with data writes unless it says one does not
        return self

    def _an_app(self) -> None:
        if self.app is None:
            raise ValueError('a manifest of "kind": "app" has an app block: entry, title, roles, functions')
        unknown = sorted(set(self.app.functions) - set(self.functions))
        if unknown:
            raise ValueError(f"app.functions names {', '.join(unknown)}, not among its functions")

    @property
    def static(self) -> bool:
        """An app with no functions: its page alone, no program.py."""
        return self.kind == "app" and not self.functions

    def _a_cli(self) -> Manifest:
        if self.cli is None:
            raise ValueError('a manifest of "kind": "cli" has a cli block: install, command, allow, approvals, env')
        given = [
            key
            for key, value in (
                ("functions", self.functions),
                ("schedules", self.schedules),
                ("data", self.data),
                ("databases", self.databases),
                ("needs", self.needs),
                ("clis", self.clis),
                ("local_model", self.local_model),
                ("graph", self.graph),
                ("ada", self.ada),
                ("duck", self.duck),
                ("folders", self.folders),
                ("propose", self.propose),
                ("history", self.history),
                ("grades", self.grades),
                ("contract", self.contract),
                ("datasets", self.datasets),
                ("connections", self.connections),
            )
            if value
        ]
        if given:
            raise ValueError(f"a cli runs its command, so it has no {', '.join(given)}")
        unset = sorted(set(self.cli.secret_refs(login=True).values()) - set(self.secrets))
        if unset:
            raise ValueError(f"cli.env takes the secret {', '.join(unset)}, not in secrets: declare it there")
        unset = sorted({key.secret for key in self.cli.keys} - set(self.secrets))
        if unset:
            raise ValueError(f"cli.keys take the secret {', '.join(unset)}, not in secrets: declare it there")
        return self

    @model_validator(mode="after")
    def _schedules(self) -> Manifest:
        seen: set[str] = set()
        for i, schedule in enumerate(self.schedules):
            where = f"schedules.{i}"
            function = self.functions.get(schedule.function)
            if function is None:
                raise ValueError(f"{where}: {schedule.function} is not one of its functions")
            errors = sorted(jsonschema.Draft202012Validator(function.inputs).iter_errors(schedule.input), key=str)
            if errors:
                raise ValueError(f"{where}.input does not fit {schedule.function}'s inputs: {errors[0].message}")
            if schedule.id in seen:
                raise ValueError(f"{where}: two schedules are named {schedule.id}; give each its own name")
            seen.add(schedule.id)
        return self

    @model_validator(mode="after")
    def _contract(self) -> Manifest:
        """What the contract and the datasets name fits what the manifest asks for: a program makes its own stores'
        datasets alone, never one of rrotor's graph types, and reads and makes each through the access it names."""
        if self.datasets and self.duck != "write":
            raise ValueError('datasets are its DuckDB tables: set "duck": "write"')
        if self.contract is None:
            return self
        sqlite = "sqlite" in self.databases
        for side, names in (("produces", self.contract.produces), ("consumes", self.contract.consumes)):
            for name in names:
                kind, owner = dataset_kind(name)
                own = owner == self.name
                if side == "produces" and owner and not own:
                    raise ValueError(f"contract.produces: {name} is {owner}'s; a program makes its own stores alone")
                if side == "produces" and kind == "graph" and name[6:] in RESERVED_TYPES:
                    raise ValueError(f"contract.produces: {name} is rrotor's own type; no program writes it")
                if kind == "connection":
                    self._connection_consumed(side, name)
                    continue
                reached, fix = {
                    ("produces", "duck"): (self.duck == "write", 'set "duck": "write"'),
                    ("produces", "file"): (True, ""),
                    ("produces", "sqlite"): (sqlite, 'add "sqlite" to databases'),
                    ("produces", "graph"): (self.graph == "write", 'set "graph": "write"'),
                    ("produces", "ada"): (self.ada_access == "write", 'set "ada": "write"'),
                    ("consumes", "duck"): (self.duck is not None, 'set "duck"'),
                    ("consumes", "file"): (own or self.duck is not None, 'set "duck"'),
                    ("consumes", "sqlite"): (own and sqlite, "only its owner reads it, with sqlite in databases"),
                    ("consumes", "graph"): (self.graph is not None, 'set "graph"'),
                    ("consumes", "ada"): (self.ada is not None, 'set "ada"'),
                }[(side, kind)]
                if not reached:
                    raise ValueError(f"contract.{side}: {name} is reached through {kind}: {fix}")
        return self

    def _connection_consumed(self, side: str, name: str) -> None:
        """`connection:<name>` in a contract: what one of its own connections answers, read, never made; the name is
        one its `connections` declares (docs/concepts/connections.md)."""
        if side == "produces":
            raise ValueError(f"contract.produces: {name} is a connection's; a program consumes it, never produces it")
        if name.removeprefix("connection:") not in self.connections:
            raise ValueError(f"contract.consumes: {name} is not among its connections: declare it in connections")

    @property
    def ada_access(self) -> Literal["read", "write"] | None:
        """What `ada` lets ctx.ada do: read, write, or nothing (None), whichever form says it."""
        return self.ada.access if isinstance(self.ada, AdaAccess) else self.ada

    @property
    def ada_learn(self) -> str:
        """Whether an outcome it gives a case needs an approval the run holds (`approved`) or not (`any`)."""
        return self.ada.learn if isinstance(self.ada, AdaAccess) else "any"

    @property
    def calling(self) -> bool:
        """Whether a function of it calls another program's (ctx.call)."""
        return any(f.calls for f in self.functions.values())

    @property
    def keeps_data(self) -> bool:
        """Whether its persistent data folder is mounted: it asks for one (`data`), or for a SQLite database, a file
        in it (ctx.db)."""
        return self.data or "sqlite" in self.databases

    @property
    def head_only(self) -> bool:
        """A program that keeps state in its data folder (its SQLite database too), which never replicates, or reads
        secrets, which only the head's vault holds, or a CLI (its install, the head's build, and its home never
        replicate), or a program that runs CLIs (which run on the head), or one that names the graph, Ada or
        DuckDB (the head's alone, as the vault is), or one that calls another program (a call runs on the head), or
        connections (their credentials in the head's vault): every call to it runs on the head."""
        local = self.graph is not None or self.ada is not None or self.duck is not None or self.calling
        local = local or self.local_model or bool(self.connections)
        return self.keeps_data or bool(self.secrets) or self.kind == "cli" or bool(self.clis) or local

    def writes(self, function: str) -> bool:
        """Whether a call of `function` runs on the cluster's head: it writes, or its program is the head's alone. A
        function the manifest does not name writes (the head says it is missing)."""
        found = self.functions.get(function)
        return found is None or bool(found.writes) or self.head_only

    def parts(self) -> list[str]:
        """The parts this program needs beside the base (docs/concepts/parts.md): its databases (but SQLite, which
        is rrotor's own), and the ones it names, each once, in order."""
        return list(dict.fromkeys([*(d for d in self.databases if d != "sqlite"), *self.needs]))


def _defined(program: Path) -> set[str]:
    try:
        tree = ast.parse(program.read_bytes(), filename="program.py")
    except SyntaxError as err:
        raise DeployError(f"program.py does not parse: line {err.lineno}: {err.msg}", code="E_MANIFEST") from None
    return {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}


def read(src: Path, *, research: bool = False) -> Manifest:
    """The manifest of a checked-out version, refused with E_MANIFEST and why."""
    path, program = src / "glyphh.json", src / "program.py"
    if not path.is_file():
        raise DeployError("The commit has no glyphh.json.", code="E_MANIFEST")
    try:
        raw = json.loads(path.read_text())
        kind = raw.get("kind") if isinstance(raw, dict) else None
        if kind != "cli" and not (kind == "app" and not raw.get("functions")) and not program.is_file():
            raise DeployError("The commit has no program.py.", code="E_MANIFEST")  # a CLI or a static app needs none
        manifest = Manifest.model_validate(raw)
        if not research and ("pure" in raw or "trajectory" in raw):
            raise DeployError("The pure and trajectory declarations require RROTOR_RESEARCH=on.", code="E_MANIFEST")
    except (ValueError, ValidationError) as err:
        errors = err.errors(include_url=False, include_input=False) if isinstance(err, ValidationError) else None
        why = (
            "; ".join(f"{'.'.join(map(str, e['loc'])) or 'glyphh.json'}: {e['msg']}" for e in errors)
            if errors
            else str(err)
        )
        raise DeployError(f"glyphh.json is refused: {why}", code="E_MANIFEST") from None
    if manifest.kind == "cli":
        return manifest
    if manifest.app is not None and not (src / manifest.app.entry).is_file():
        raise DeployError(f"The commit has no {manifest.app.entry}, the app's page.", code="E_MANIFEST")
    for name, function in manifest.functions.items():
        if function.ui is not None and not (src / function.ui).is_file():
            raise DeployError(f"The commit has no {function.ui}, the page of {name}.", code="E_MANIFEST")
    if manifest.static:
        return manifest
    missing = sorted(set(manifest.functions) - _defined(program))
    if missing:
        raise DeployError(f"program.py has no function {', '.join(missing)}.", code="E_MANIFEST")
    return manifest


def simple_match(schema: Any, value: Any) -> bool:
    """Fast positive check for plain structural schemas. Any other keyword or mismatch goes to Draft 2020-12."""
    if not isinstance(schema, dict):
        return False
    kind = schema.get("type")
    if kind == "integer":
        return len(schema) == 1 and type(value) is int
    if kind == "array" and isinstance(value, list) and schema.keys() == {"type", "items"}:
        return all(simple_match(schema["items"], item) for item in value)
    if kind == "object" and isinstance(value, dict) and schema.keys() <= {"type", "required", "properties"}:
        return all(k in value for k in schema.get("required", ())) and all(
            k not in value or simple_match(sub, value[k]) for k, sub in schema.get("properties", {}).items()
        )
    return False


def check_inputs(function: Function, inputs: dict[str, Any]) -> None:
    if simple_match(function.inputs, inputs):
        return
    errors = sorted(jsonschema.Draft202012Validator(function.inputs).iter_errors(inputs), key=lambda e: list(e.path))
    if errors:
        e = errors[0]
        where = "/".join(map(str, e.path)) or "inputs"
        raise BadRequest(f"{where}: {e.message}", code="E_INPUTS")

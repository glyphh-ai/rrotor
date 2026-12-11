"""Ada's refusals, typed: every one an `AdaError` with the server's `code`, `message`, HTTP `status` and `detail` (the
rest of the refusal's body: `reason`, `used`, `max`, `plan`, `limit`, `path`, `job`, `trace_id`, ...). Branch on the
class or on `code`; a code the SDK does not know is a plain `AdaError`."""

from __future__ import annotations

from typing import Any, Dict, Optional, Type


class AdaError(Exception):
    """Ada refused, or could not be reached. `code` is the server's (E_AUTH, E_LIMIT, E_MODEL_MISSING, E_SPEC, ...),
    or E_UNREACHABLE / E_CONFIG from the SDK itself; `status` is the HTTP status, 0 when there was none."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int = 0,
        detail: Optional[Dict[str, Any]] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
        self.detail = detail or {}
        self.retry_after = retry_after  # seconds, when the server said when to ask again

    @property
    def trace_id(self) -> Optional[str]:
        """The request's trace id, when the refusal carries one."""
        return self.detail.get("trace_id")

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.code!r}, {self.message!r}, status={self.status})"


class ConfigError(AdaError):
    """E_CONFIG: the client was not told what it needs, raised when it is made and before anything is sent. A
    rrotor's address has no default: give `url=`, or set RROTOR_URL. The message says how."""


class AuthError(AdaError):
    """E_AUTH (401): no key, or not one this rrotor takes. An API key is `glyphh_ak_` and then one of the rrotor's
    own credentials (a runtime key, or a local rrotor's local token): set GLYPHH_API_KEY."""


class LimitError(AdaError):
    """E_LIMIT (403): a limit is reached. `reason` names it: `cases` (413, record_many past 1,000), or the contract's
    `requests` and `precedents`, which a rrotor never answers (it has no plans and caps neither). `used` and `max` say
    where the count stands; `plan`, `upgrade` and `resets_at` are kept for code that reads them."""

    @property
    def reason(self) -> Optional[str]:
        return self.detail.get("reason")

    @property
    def used(self) -> Optional[int]:
        return self.detail.get("used")

    @property
    def max(self) -> Optional[int]:
        return self.detail.get("max")

    @property
    def plan(self) -> Optional[str]:
        return self.detail.get("plan")

    @property
    def upgrade(self) -> Optional[str]:
        """The contract's field; None from a rrotor, which has no plans."""
        return self.detail.get("upgrade")

    @property
    def resets_at(self) -> Optional[str]:
        """When the month's requests start again, YYYY-MM-DD (UTC)."""
        return self.detail.get("resets_at")


class RateError(AdaError):
    """E_RATE (429): more calls a second than the rrotor allows. The client waits `retry_after` seconds (the
    Retry-After header, else the body's `retry_after`) and asks again while its deadline allows; raised after that.
    `max` is the calls a second allowed."""

    @property
    def max(self) -> Optional[int]:
        return self.detail.get("max")


class InvalidError(AdaError):
    """E_INVALID: the request is not valid (`detail["problems"]` names each), or a string holds NUL."""


class TooLargeError(AdaError):
    """E_TOO_LARGE (413): a body over its bound (1 MB; record_many and a file in an import's body 5 MB)."""


class ModelMissingError(AdaError):
    """E_MODEL_MISSING (404): no model of that name on the rrotor."""


class JobMissingError(AdaError):
    """E_JOB_MISSING (404): no job of that id on the rrotor."""


class PrecedentMissingError(AdaError):
    """E_PRECEDENT_MISSING (404): no precedent of that id (grade, forget)."""


class VersionMissingError(AdaError):
    """E_VERSION_MISSING (404): the model has no such version."""


class SpecError(AdaError):
    """E_SPEC (422): the kernel refused the spec, or data that does not fit it; `detail["path"]` says where."""

    @property
    def path(self) -> Optional[str]:
        return self.detail.get("path")


class SpecLimitError(SpecError):
    """E_SPEC_LIMIT: past a bound on a spec (64 KB of JSON; `limit` names the bound, `max` its value)."""


class SpecReadingError(SpecError):
    """E_SPEC_READING (422): the new spec reads a role's values differently (`numeric_config`, `text_encoding`,
    `key_part`). The stored cases cannot be read again another way: make a new model and import into it."""


class FewRolesError(AdaError):
    """E_FEW_ROLES (422): a model over 100,000 precedents asked with under half its voting roles, which a shortlist
    answers badly. Give more of the roles (the detail names those given and those it could)."""


class MappingError(AdaError):
    """E_MAPPING (422): an import's CSV header the spec cannot take (`column`, `target`)."""


class ImportRefusedError(AdaError):
    """E_IMPORT (422): the import's file is not what its format says (an SQLite store of another dimension, ...)."""


class BacktestError(AdaError):
    """E_BACKTEST (422): nothing to hold out (no graded precedents for the output)."""


class BusyError(AdaError):
    """E_BUSY (409): an import or re-encode is open on the model (`detail["job"]`): wait for it to end."""


class NotReadyError(AdaError):
    """E_NOT_READY (409): that version is still being made: wait for its job."""


class NoChangeError(AdaError):
    """E_NO_CHANGE (409): the spec or settings are the active version's already."""


class IdempotencyError(AdaError):
    """E_IDEMPOTENCY (409): this Idempotency-Key was sent before with another body."""


class ConflictError(AdaError):
    """E_CONFLICT (409): e.g. deleting a model without confirming its name, or an upload link already used."""


class VersionGoneError(AdaError):
    """E_VERSION_GONE (410): the version's store was dropped (7 days after it stopped being read)."""


class ExpiredError(AdaError):
    """E_EXPIRED: an import whose file never came while its upload link worked (an hour)."""


class AdaTimeoutError(AdaError):
    """E_TIMEOUT (504): no answer in time (10 s a read, 30 s a big write). A read is sent again by the client; a write
    with the same Idempotency-Key (the SDK sends one) is made once even if it landed."""


class UnavailableError(AdaError):
    """E_UNAVAILABLE (503): Ada is unreachable for a moment; retried while the deadline allows."""


class JobFailedError(AdaError):
    """A job ended `failed`: `code` and `message` are its error's; `detail["job"]` is the job."""


# Ada versions (contract 5): every model version runs one Ada version, chosen by name (ada-1-0, ada-1-1-beta)


class AdaVersionError(AdaError):
    """An Ada version refused. `ada` is the name asked for, `latest` the latest stable, which the server names as the
    fix: `client.ada.versions()` lists them all."""

    @property
    def ada(self) -> Optional[str]:
        return self.detail.get("ada")

    @property
    def latest(self) -> Optional[str]:
        return self.detail.get("latest")


class AdaVersionUnknownError(AdaVersionError):
    """E_ADA_UNKNOWN (422): no Ada version has that name. Never substituted: choose one `client.ada.versions()` lists,
    or leave `ada` out for the latest stable."""


class AdaVersionRetiredError(AdaVersionError):
    """E_ADA_RETIRED (410): that Ada version is retired, so it cannot be chosen or made live again (its models were
    moved to the latest stable, `latest`)."""


class AdaVersionDeprecatedError(AdaVersionError):
    """E_ADA_DEPRECATED (422): that Ada version is deprecated: it still answers for the models on it, but cannot be
    chosen for a new model or as an upgrade's target. Choose `latest`."""


class AdaBetaClosedError(AdaVersionError):
    """E_ADA_BETA (422): that beta is closed to new models (its models run on). Choose `latest`, or another beta."""


class AdaVersionUnavailableError(AdaVersionError):
    """E_ADA_UNAVAILABLE (503): the model's Ada version is not on this rrotor. Not retried."""


class ClientTooOldError(AdaError):
    """E_CLIENT_TOO_OLD: the server speaks a newer contract (`contract`) than this SDK (`supported`): upgrade the SDK
    (`pip install -U rrotor`). Raised rather than reading answers whose shape the SDK does not know."""

    @property
    def contract(self) -> Optional[int]:
        return self.detail.get("contract")

    @property
    def supported(self) -> Optional[int]:
        return self.detail.get("supported")


class AdaDeprecationWarning(FutureWarning):
    """A model runs a deprecated Ada version, or was just moved off a retired one (the server's `Glyphh-Ada-Notice`).
    A FutureWarning, so it shows by default; once per client and notice. `warnings.simplefilter("error",
    AdaDeprecationWarning)` makes it raise."""


# A clustered self-hosted runtime's refusals (SDK 3.1 for rrotor): kept so code that catches them still imports.
class NoHeadError(AdaError):
    """E_NO_HEAD (503): a self-hosted cluster has no head. Retried; raised once retries are spent."""


class HeadLostError(AdaError):
    """E_HEAD_LOST (503): a self-hosted cluster's head went while it had the write. Never resent."""


class NotCommittedError(AdaError):
    """E_NOT_COMMITTED (503): a self-hosted cluster kept the write but most voters do not hold it yet."""


class RunLostError(AdaError):
    """E_RUN_LOST (410): a self-hosted cluster's node that held the run left."""


class ReadOnlyError(AdaError):
    """E_READ_ONLY: on a self-hosted cluster's follower, a function marked `"writes": false` wrote."""


TYPED: Dict[str, Type[AdaError]] = {
    "E_AUTH": AuthError,
    "E_UNAUTHORIZED": AuthError,
    "E_LIMIT": LimitError,
    "E_RATE": RateError,
    "E_INVALID": InvalidError,
    "E_TOO_LARGE": TooLargeError,
    "E_MODEL_MISSING": ModelMissingError,
    "E_JOB_MISSING": JobMissingError,
    "E_PRECEDENT_MISSING": PrecedentMissingError,
    "E_VERSION_MISSING": VersionMissingError,
    "E_SPEC": SpecError,
    "E_SPEC_LIMIT": SpecLimitError,
    "E_SPEC_READING": SpecReadingError,
    "E_FEW_ROLES": FewRolesError,
    "E_MAPPING": MappingError,
    "E_IMPORT": ImportRefusedError,
    "E_BACKTEST": BacktestError,
    "E_BUSY": BusyError,
    "E_NOT_READY": NotReadyError,
    "E_NO_CHANGE": NoChangeError,
    "E_IDEMPOTENCY": IdempotencyError,
    "E_CONFLICT": ConflictError,
    "E_VERSION_GONE": VersionGoneError,
    "E_EXPIRED": ExpiredError,
    "E_TIMEOUT": AdaTimeoutError,
    "E_UNAVAILABLE": UnavailableError,
    "E_ADA_UNKNOWN": AdaVersionUnknownError,
    "E_ADA_RETIRED": AdaVersionRetiredError,
    "E_ADA_DEPRECATED": AdaVersionDeprecatedError,
    "E_ADA_BETA": AdaBetaClosedError,
    "E_ADA_UNAVAILABLE": AdaVersionUnavailableError,
    "E_CLIENT_TOO_OLD": ClientTooOldError,
    "E_NO_HEAD": NoHeadError,
    "E_HEAD_LOST": HeadLostError,
    "E_NOT_COMMITTED": NotCommittedError,
    "E_RUN_LOST": RunLostError,
    "E_READ_ONLY": ReadOnlyError,
}


def error(
    code: str, message: str, status: int = 0, detail: Optional[Dict[str, Any]] = None, retry_after: Optional[float] = None
) -> AdaError:
    """The typed error for a code (AdaError for one the SDK does not know). A refusal that says when to ask again in
    its body (E_RATE's `retry_after`) and not in a header is read from the body."""
    if retry_after is None and detail and isinstance(detail.get("retry_after"), (int, float)):
        retry_after = float(detail["retry_after"])
    return TYPED.get(code, AdaError)(code, message, status, detail, retry_after)


# A rrotor's own refusals (rrotor_client.Runtime): the runtime you host that runs your programs and CLIs.
# Each is an AdaError too, so one `except AdaError` still catches everything the package raises.


class RrotorError(AdaError):
    """rrotor refused, or could not be reached (`E_UNREACHABLE`: is it running, and is the address its own?). A code
    the SDK does not know is a plain RrotorError."""


class RrotorAuthError(RrotorError):
    """E_AUTH (401): no token, or not this rrotor's. A local rrotor takes its local token (the installer keeps it in
    ~/.glyphh/rrotor/token); a self-hosted one a runtime key."""


class RrotorForbiddenError(RrotorError):
    """E_FORBIDDEN, E_HOST, E_ORIGIN (403, 421): a local rrotor answers only on 127.0.0.1 or localhost at its own
    port, and never to a web page."""


class LocalOnlyError(RrotorError):
    """E_LOCAL_ONLY (403): changing the runtime itself (its parts) is for a local rrotor; one on a server takes
    those from its environment."""


class ProgramMissingError(RrotorError):
    """E_PROGRAM_MISSING (404): no program (or CLI) of that name is deployed here."""


class FunctionMissingError(RrotorError):
    """E_FUNCTION_MISSING (404): the program has no such function."""


class RunMissingError(RrotorError):
    """E_RUN_MISSING (404): no run of that id here."""


class ScheduleMissingError(RrotorError):
    """E_SCHEDULE_MISSING (404): the program has no schedule of that name."""


class ManifestError(RrotorError):
    """E_MANIFEST (422): glyphh.json (or program.py's functions) refused at deploy; the message says where."""


class DeployError(RrotorError):
    """A deploy refused: E_DEPLOY, E_BUNDLE, E_COMMIT, E_COMMIT_MISSING, E_GIT, E_REPO, E_DEPS, E_VENV, E_TOO_BIG, or
    a CLI's install (E_CLI_INSTALL, E_CLI_CHECKSUM)."""


class InputsError(RrotorError):
    """E_INPUTS, E_CLI_INPUTS (400): the inputs do not fit the function's schema, or a CLI call's arguments, stdin or
    files are past their bounds."""


class RunStateError(RrotorError):
    """E_RUN_STATE (409): the run is not waiting (a continue), or has ended (a cancel)."""


class NotProgramError(RrotorError):
    """E_NOT_PROGRAM (400): a CLI was called as a program: use `run_cli`."""


class NotCliError(RrotorError):
    """E_NOT_CLI (400): a program was run as a CLI: use `call`."""


class CliDeniedError(RrotorError):
    """E_CLI_DENIED (403): the CLI's `allow` patterns do not take these arguments."""


class NotHeadError(RrotorError):
    """E_NOT_HEAD (503): in a cluster, secrets and schedules change on the head (`head`), not on a follower."""

    @property
    def head(self) -> Optional[str]:
        return self.detail.get("head")


class LicenceError(RrotorError):
    """E_LICENCE (400): a rrotor before 0.11.0 refused a licence key (`set_licence`). Glyphh issues no licences
    and a rrotor needs none; kept so code that catches it still imports."""


class NotInPlanError(RrotorError):
    """E_NOT_IN_PLAN (403): an older rrotor's refusal of what its licence did not cover. A rrotor limits nothing
    now; kept so code that catches it still imports."""


RUNTIME_TYPED: Dict[str, Type[AdaError]] = {
    "E_AUTH": RrotorAuthError,
    "E_UNAUTHORIZED": RrotorAuthError,
    "E_FORBIDDEN": RrotorForbiddenError,
    "E_HOST": RrotorForbiddenError,
    "E_ORIGIN": RrotorForbiddenError,
    "E_LOCAL_ONLY": LocalOnlyError,
    "E_PROGRAM_MISSING": ProgramMissingError,
    "E_FUNCTION_MISSING": FunctionMissingError,
    "E_RUN_MISSING": RunMissingError,
    "E_SCHEDULE_MISSING": ScheduleMissingError,
    "E_MANIFEST": ManifestError,
    "E_DEPLOY": DeployError,
    "E_BUNDLE": DeployError,
    "E_COMMIT": DeployError,
    "E_COMMIT_MISSING": DeployError,
    "E_GIT": DeployError,
    "E_REPO": DeployError,
    "E_DEPS": DeployError,
    "E_VENV": DeployError,
    "E_TOO_BIG": DeployError,
    "E_CLI_INSTALL": DeployError,
    "E_CLI_CHECKSUM": DeployError,
    "E_INPUTS": InputsError,
    "E_CLI_INPUTS": InputsError,
    "E_RUN_STATE": RunStateError,
    "E_NOT_PROGRAM": NotProgramError,
    "E_NOT_CLI": NotCliError,
    "E_CLI_DENIED": CliDeniedError,
    "E_NOT_HEAD": NotHeadError,
    "E_LICENCE": LicenceError,
    "E_NOT_IN_PLAN": NotInPlanError,
}
#: What a runtime shares with a self-hosted cluster's refusals above: those classes, as they were.
SHARED = ("E_NO_HEAD", "E_HEAD_LOST", "E_NOT_COMMITTED", "E_RUN_LOST", "E_READ_ONLY", "E_VERSION_MISSING")


def runtime_error(
    code: str, message: str, status: int = 0, detail: Optional[Dict[str, Any]] = None, retry_after: Optional[float] = None
) -> AdaError:
    """The typed error for a runtime's code (RrotorError for one the SDK does not know)."""
    cls = RUNTIME_TYPED.get(code) or (TYPED[code] if code in SHARED else RrotorError)
    return cls(code, message.replace("Ada answered", "rrotor answered"), status, detail, retry_after)

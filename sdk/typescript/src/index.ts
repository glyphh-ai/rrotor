/**
 * @glyphh-ai/glyphh — two clients for a rrotor you host yourself (github.com/glyphh-ai/rrotor). `Ada`: the Ada models
 * your rrotor keeps. Every call is one request to its API (a job-backed call: one request, then its job's progress),
 * with a key as the bearer. The address is yours to give, `url` or RROTOR_URL: there is no default.
 *
 *     const ada = new Ada();                                 // RROTOR_URL and GLYPHH_API_KEY from the environment
 *     const d = await ada.decide("tickets", { ticket: { ... } });
 *     if (d.ask) await sendToAPerson(d);                     // d.outcome is the best guess, for them to see
 *     else act(d.outcome);
 *
 * And `Runtime` (at the end of this file): a client for the rrotor's own API, the programs and CLIs it hosts. It
 * shares the wire's helpers with `Ada`, and `Runtime.ada` is the `Ada` client of the same rrotor.
 */

/** The environment's names for a rrotor's address, in the order read. `Runtime` reads RROTOR_URL alone. */
const ADA_URLS: readonly string[] = ["RROTOR_URL", "GLYPHH_ADA_URL", "GLYPHH_RUNTIME_URL"];
const RROTOR_URLS: readonly string[] = ["RROTOR_URL"];
/**
 * The contract (contract/contract.json) this SDK speaks. A server that speaks a newer one (its Glyphh-Contract header,
 * or /v1/ada's `contract`) is refused with ClientTooOldError, asking for the SDK to be upgraded.
 */
export const SUPPORTED_CONTRACT = 5;
/**
 * The Ada versions this release was made and tested against. Any other name the server lists is sent as it is: the
 * server's registry decides (`ada.ada.versions()`); an unknown one is refused there, never substituted.
 */
export const SUPPORTED_ADA: readonly string[] = ["ada-1-0", "ada-1-1-beta"];
const CONTRACT_HEADER = "glyphh-contract";
const NOTICE_HEADER = "glyphh-ada-notice";
/** How long, in seconds, a call keeps retrying what is safe to send again before it throws. */
export const RETRY_DEADLINE = 30;
/** How long, in seconds, waiting for a job lasts before it throws (the job goes on; wait for it again by its id). */
export const JOB_TIMEOUT = 3600;
/** The longest pause, in seconds, between two looks at a job. */
export const POLL = 2;
/** Cases one record_many request carries; recordMany sends more in chunks of this many. */
export const RECORD_MANY_MAX = 1000;
/** An Ada model's functions that only read: safe to send again when Ada could not be reached. */
export const READS: readonly string[] = ["query", "facts", "probabilities", "decide", "beam"];
/** An import's format by its file's extension. */
export const FORMATS: Record<string, string> = {
  ".jsonl": "jsonl",
  ".ndjson": "jsonl",
  ".csv": "csv",
  ".sqlite": "ada_sqlite",
  ".db": "ada_sqlite",
  ".zip": "jsonl",
};
const CLUSTER_SEQ = "rrotor-cluster-seq";
const MIN_SEQ = "rrotor-min-seq";

export type Status = "done" | "needs_input" | "needs_approval" | "failed" | "expired" | "cancelled";
export type Data = Record<string, unknown>;

/** What a run answered (`POST /v1/runs`, SDK 3.0's call shape). A rrotor answers a model's run at once, `done`. */
export interface Result<T = unknown> {
  run_id: string;
  model: string;
  version: number;
  function: string;
  status: Status;
  data: T;
  step: string | null;
  prompt: string | null;
  seconds: number;
  /** Done but indexed nothing (a 3.0 runtime's answer; a rrotor does not send it). */
  limit_exceeded: boolean;
}

export interface Receipt {
  id: string;
  sim: number;
  outcome: string | null;
  hash: string;
  author: string | null;
}

/** What an Ada model's `query` answers. Trust `top` when `sufficient` and `confidence` clears your bar. */
export interface Answer {
  sufficient: boolean;
  confidence: number;
  support: number;
  count: number;
  top: string | null;
  outcomes: Record<string, number>;
  receipts: Receipt[];
}

/**
 * A named output's outcome by its kind (Ada kernel 3.15.0): a choice's or score's value, a noul's true/false, a
 * number, a many output's list of values.
 */
export type Outcome = string | boolean | number | string[];

/** One output's decision. */
export interface Decided {
  /** The outcome of least expected cost (a many output's: a list); when `ask`, the best guess, for the person to see. */
  outcome: string | string[] | null;
  /** A noul's P(true). */
  p?: number;
  /** A number's expected value. */
  value?: number;
  /** A score's expected level (0 = the first). */
  level?: number;
  /** A union's branch: false when the output it hangs on was decided an outcome that leaves it out (not asked). */
  applies?: boolean;
  expected_cost: number | null;
  probabilities: Record<string, number>;
  /** A person should decide instead: nothing is known, asking is cheaper, or the top probability is under the spec's bar. */
  ask: boolean;
  receipts: Receipt[];
  /** The nearest fact tree, when asked for (`include: ["facts"]`). */
  facts?: unknown[];
}

/**
 * `POST /v1/decide`: one call, one typed answer, from the model's active version. `outputs` when several outputs
 * were decided at once. It reads as a 3.0 `Result` too: `status` "done" and `data` (the answer as sent).
 */
export interface Decision extends Decided {
  model: string;
  version: number;
  /** The Ada version that answered (contract 5); "" from an older server. */
  ada: string;
  outputs?: Record<string, Decided>;
  status: "done";
  data: Data;
}

/** One hop of a beam: the model asked, the role the beam's value is placed in, the roles fixed beside it. */
export interface BeamHop {
  model: string;
  /** `layer.segment.role`: where the value the beam holds goes. */
  role: string;
  /** Roles given the same value on every question of this hop. */
  fixed?: Record<string, unknown>;
  /** Which of the model's named outputs passes the mass on. */
  output?: string;
}

export interface BeamOptions {
  /** How many heaviest values are kept after every hop but the last (default 10). */
  width?: number;
  /** What a model that does not know spreads `miss` of its mass over; without it such a path ends, its mass lost. */
  values?: string[];
  /** 0..1 (default 0): the share of a hop's mass a model that does not know passes on over `values`. */
  miss?: number;
  clearance?: number;
}

/** One end's likeliest single path through the beam. */
export interface BeamPath {
  value: string;
  /** The end's share of the mass that arrived. */
  p: number;
  /** This path's own share. */
  trail_p: number;
  /** From the start to the end. */
  steps: string[];
}

/**
 * `POST /v1/beam` (SDK 3.10): a chain of models, one model's outcome the next model's question. `outcome` is the
 * heaviest end and `p` its share of the mass that arrived (null and 0 when none); `ends` every end's share;
 * `paths` each end's likeliest single path, best first; `lost` the mass that arrived nowhere; `hops` each model and
 * the version that answered; `ada` the last hop's Ada version. `data` is the answer as sent.
 */
export interface Beam {
  outcome: string | null;
  p: number;
  ends: Record<string, number>;
  paths: BeamPath[];
  lost: number;
  hops: { model: string; version: number }[];
  ada: string;
  data: Data;
}

export interface Link {
  url: string;
  expires_at: number;
}

export type JobState = "awaiting" | "queued" | "running" | "done" | "failed";

/** Work too long for a request (learn, calibrate, import, export, backtest, re-encode), as the server answers it. */
export interface Job<R = any> {
  id: string;
  model: string;
  kind: "learn" | "calibrate" | "import" | "export" | "reencode" | "backtest";
  state: JobState;
  percent: number;
  args: Data;
  result: R;
  error: { code: string; message: string; [k: string]: unknown } | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  made_by: string | null;
  /** What a running job is doing now, with its counts ("restating 41,000 of 52,000 precedents"); `cancelling` once
   * asked to stop. A cancelled job ends `failed`, its error `E_CANCELLED`. */
  stage?: string | null;
  /** A done export's one-hour download link. */
  download?: Link;
  /** An import's one-hour upload link, while it waits for its file. */
  upload?: Link;
}

/** A new version from a spec or settings change, or another made active: `job` when it re-encodes. */
export interface Change {
  version: number;
  active: boolean;
  job: Job | null;
}

/**
 * `GET /v1/usage`: what the rrotor's Ada holds and has answered in the calendar `month` counted (YYYY-MM, UTC), which
 * starts again on `resets_at` (YYYY-MM-DD): its `models`, the `precedents` they hold and its `requests`. A rrotor has
 * no plans and caps nothing: `plan` is `rrotor`, and every `max` and `requests_per_second` null (by contract: no cap).
 */
export interface Usage {
  plan: string;
  month: string;
  resets_at: string;
  models: number;
  precedents: { used: number; max: number | null };
  /**
   * Reads this month (decide, query, probabilities, facts; a decide of several outputs once per output). `over` and
   * `overage` are the contract's fields for a capped month; a rrotor caps none.
   */
  requests: { used: number; max: number | null; over: number; overage: boolean };
  requests_per_second: number | null;
  /** The Ada versions (contract 5), each with how many models run it, and the latest stable. */
  ada?: AdaVersions;
}

export type AdaStatus = "stable" | "beta" | "deprecated" | "retired";

/**
 * What to tell the person about a model's Ada version: `upgrade` (a newer stable exists, `to`), `beta` (it runs a
 * beta), `deprecated` (its version ends on `ends`; it moves to `to` then), `moved` (it was moved off a retired one, to
 * `to`), `retired`.
 */
export interface AdaNotice {
  kind: "upgrade" | "beta" | "deprecated" | "moved" | "retired";
  message: string;
  to?: string;
  ends?: string;
}

/** A model as the server lists it (`models()`): its active version, precedents and the Ada version it runs. */
export interface ModelInfo {
  name: string;
  version?: number;
  precedents?: number;
  /** The Ada version its active version runs, e.g. ada-1-0 (contract 5). */
  ada?: string;
  [key: string]: unknown;
}

/** One model (`info()`, `createModel`'s `created`), with its Ada version, its status and what to tell the person. */
export interface Model extends ModelInfo {
  id: string;
  version: number;
  precedents: number;
  created_at: string;
  spec: Data;
  ada: string;
  ada_status: AdaStatus;
  ada_notice: AdaNotice | null;
}

/** One version of a model (`versions()`): who made it and why, which is active, and the Ada it was made with. */
export interface ModelVersion {
  version: number;
  active: boolean;
  note?: string | null;
  made_by?: string | null;
  /** The Ada version it was made and learned with (the name), and the exact kernel release. */
  ada: string;
  kernel: string;
  [key: string]: unknown;
}

/** One Ada version (`GET /v1/ada`). */
export interface AdaVersion {
  name: string;
  /** The kernel release: shown only in a release's details. */
  kernel: string;
  status: AdaStatus;
  beta: boolean;
  /** A beta still open to new models. */
  open: boolean;
  released: string;
  deprecated: string | null;
  ends: string | null;
  /** Against the version before it. */
  changes_answers: boolean;
  aliases: string[];
  summary: string;
  notes: string;
  /** How many of the models run it. */
  models: number;
}

/** `GET /v1/ada`: every Ada version, newest first, the latest stable (the default) and the server's contract. */
export interface AdaVersions {
  latest_stable: string;
  contract: number;
  versions: AdaVersion[];
}

/** An upgrade: a new version of the active spec on another Ada, re-encoded by `job`; active once it is done. */
export interface Upgrade extends Change {
  ada: string;
  from: string;
}

/** A model on a deprecated Ada version, or just moved off a retired one (the server's Glyphh-Ada-Notice). */
export interface AdaWarning {
  kind: string;
  message: string;
}

/**
 * Sends one request; give your own to use another HTTP client. Answer the headers for Retry-After; `raw`, the body's
 * bytes, for a download (else `body` is encoded).
 */
export type Transport = (
  method: string,
  url: string,
  headers: Record<string, string>,
  body?: string | Uint8Array,
) => Promise<{ status: number; body: string; headers?: Record<string, string>; raw?: Uint8Array }>;

export type Progress = (job: Job) => void;

export interface AdaOptions {
  /** Your rrotor's address; else RROTOR_URL, GLYPHH_ADA_URL or GLYPHH_RUNTIME_URL. No default: ConfigError. */
  url?: string;
  /** One of your rrotor's runtime keys (or a local one's token); else GLYPHH_API_KEY (or 3.0's GLYPHH_RUNTIME_KEY). */
  key?: string;
  transport?: Transport;
  /** Seconds a call keeps retrying what is safe to send again; 0: never. Default 30. */
  retryDeadline?: number;
  /** A cluster's read-your-writes (Rrotor-Min-Seq); nothing to a standalone rrotor. Default true. */
  readYourWrites?: boolean;
  /**
   * Told when a model runs a deprecated Ada version, or was just moved off a retired one: once per client and notice.
   * Default `console.warn`.
   */
  onWarning?: (warning: AdaWarning) => void;
  /** @internal The tests' clock: seconds now, and a wait of so many seconds. */
  clock?: { now(): number; sleep(seconds: number): Promise<void> };
}

export interface WaitOptions {
  /** Wait for the job to end (default); false answers it as it stands. */
  wait?: boolean;
  /** Seconds; default an hour. */
  timeout?: number;
  /** Gets the job each time it is looked at. */
  onProgress?: Progress;
}

// Refusals

/** Ada refused, or could not be reached: `code` is the server's (E_AUTH, E_LIMIT, ...), or E_UNREACHABLE / E_CONFIG. */
export class AdaError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status = 0,
    /** The rest of the refusal: reason, used, max, limit, path, job, trace_id, ... */
    readonly detail: Record<string, unknown> = {},
    /** Seconds, when the server said when to ask again (Retry-After). */
    readonly retryAfter?: number,
  ) {
    super(message);
    this.name = "AdaError";
  }

  /** Quote it to support. */
  get traceId(): string | undefined {
    return this.detail.trace_id as string | undefined;
  }
}

/** E_AUTH (401): no key, or not one the rrotor takes. */
export class AuthError extends AdaError {
  override name = "AuthError";
}
/**
 * E_CONFIG: the client was not told what it needs, thrown when it is made and before anything is sent. A rrotor's
 * address has no default: give `url`, or set RROTOR_URL (for `Ada`, GLYPHH_ADA_URL or GLYPHH_RUNTIME_URL too). The
 * message says how.
 */
export class ConfigError extends AdaError {
  override name = "ConfigError";
}
const str = (value: unknown) => (typeof value === "string" ? value : undefined);
const num = (value: unknown) => (typeof value === "number" ? value : undefined);

/**
 * E_LIMIT (403; 413 for `cases`, recordMany past 1,000): a limit the server keeps is reached. `reason` names it, and
 * `used` and `max` say where it stands. `plan`, `upgrade` and `resetsAt` read the contract's plan fields, which a
 * rrotor, having no plans, does not send.
 */
export class LimitError extends AdaError {
  override name = "LimitError";
  get reason(): string | undefined {
    return str(this.detail.reason);
  }
  get used(): number | undefined {
    return num(this.detail.used);
  }
  get max(): number | undefined {
    return num(this.detail.max);
  }
  get plan(): string | undefined {
    return str(this.detail.plan);
  }
  /** The contract's `upgrade` field; a rrotor does not send it. */
  get upgrade(): string | null | undefined {
    return this.detail.upgrade === null ? null : str(this.detail.upgrade);
  }
  /** When the month's requests start again, YYYY-MM-DD (UTC). */
  get resetsAt(): string | undefined {
    return str(this.detail.resets_at);
  }
}
/**
 * E_RATE (429): more calls a second than the rrotor allows. The client waits `retryAfter` seconds (the Retry-After
 * header, else the body's `retry_after`) and asks again while its deadline allows; thrown after that. `max` is the
 * calls a second allowed.
 */
export class RateError extends AdaError {
  override name = "RateError";
  get max(): number | undefined {
    return num(this.detail.max);
  }
}
/** E_INVALID: the request is not valid (`detail.problems`), or a string holds NUL. */
export class InvalidError extends AdaError {
  override name = "InvalidError";
}
/** E_TOO_LARGE (413): a body over its bound. */
export class TooLargeError extends AdaError {
  override name = "TooLargeError";
}
/** E_MODEL_MISSING (404). */
export class ModelMissingError extends AdaError {
  override name = "ModelMissingError";
}
/** E_JOB_MISSING (404). */
export class JobMissingError extends AdaError {
  override name = "JobMissingError";
}
/** E_PRECEDENT_MISSING (404). */
export class PrecedentMissingError extends AdaError {
  override name = "PrecedentMissingError";
}
/** E_VERSION_MISSING (404). */
export class VersionMissingError extends AdaError {
  override name = "VersionMissingError";
}
/** E_SPEC (422): the kernel refused the spec, or data that does not fit it; `detail.path` says where. */
export class SpecError extends AdaError {
  override name = "SpecError";
}
/** E_SPEC_LIMIT: past the server's bound on a spec (`detail.limit`, `detail.max`). */
export class SpecLimitError extends SpecError {
  override name = "SpecLimitError";
}
/** E_SPEC_READING (422): the new spec reads a role's values differently; make a new model and import into it. */
export class SpecReadingError extends SpecError {
  override name = "SpecReadingError";
}
/** E_FEW_ROLES (422): a model over 100,000 precedents asked with under half its voting roles. */
export class FewRolesError extends AdaError {
  override name = "FewRolesError";
}
/** E_MAPPING (422): an import's CSV header the spec cannot take. */
export class MappingError extends AdaError {
  override name = "MappingError";
}
/** E_IMPORT (422): the import's file is not what its format says. */
export class ImportRefusedError extends AdaError {
  override name = "ImportRefusedError";
}
/** E_BACKTEST (422): nothing to hold out. */
export class BacktestError extends AdaError {
  override name = "BacktestError";
}
/** E_BUSY (409): an import or re-encode is open on the model (`detail.job`). */
export class BusyError extends AdaError {
  override name = "BusyError";
}
/** E_NOT_READY (409): that version is still being made. */
export class NotReadyError extends AdaError {
  override name = "NotReadyError";
}
/** E_NO_CHANGE (409): the spec or settings are the active version's already. */
export class NoChangeError extends AdaError {
  override name = "NoChangeError";
}
/** E_IDEMPOTENCY (409): this Idempotency-Key was sent before with another body. */
export class IdempotencyError extends AdaError {
  override name = "IdempotencyError";
}
/** E_CONFLICT (409). */
export class ConflictError extends AdaError {
  override name = "ConflictError";
}
/** E_VERSION_GONE (410): the version's store was dropped. */
export class VersionGoneError extends AdaError {
  override name = "VersionGoneError";
}
/** E_EXPIRED: an import whose file never came while its upload link worked. */
export class ExpiredError extends AdaError {
  override name = "ExpiredError";
}
/** E_TIMEOUT (504), or a wait for a job past its timeout (the job goes on). */
export class AdaTimeoutError extends AdaError {
  override name = "AdaTimeoutError";
}
/** E_UNAVAILABLE (503): Ada is unreachable for a moment; retried while the deadline allows. */
export class UnavailableError extends AdaError {
  override name = "UnavailableError";
}
/** A job ended `failed`: `code` and `message` are its error's; `detail.job` is the job. */
export class JobFailedError extends AdaError {
  override name = "JobFailedError";
}
/**
 * An Ada version refused (contract 5). `ada` is the name asked for, `latest` the latest stable, which the server names
 * as the fix: `ada.ada.versions()` lists them all.
 */
export class AdaVersionError extends AdaError {
  override name = "AdaVersionError";
  get ada(): string | undefined {
    return str(this.detail.ada);
  }
  get latest(): string | undefined {
    return str(this.detail.latest);
  }
}
/** E_ADA_UNKNOWN (422): no Ada version has that name. Never substituted. */
export class AdaVersionUnknownError extends AdaVersionError {
  override name = "AdaVersionUnknownError";
}
/** E_ADA_RETIRED (410): retired, so it cannot be chosen or made live again (its models were moved to `latest`). */
export class AdaVersionRetiredError extends AdaVersionError {
  override name = "AdaVersionRetiredError";
}
/** E_ADA_DEPRECATED (422): still answers for its models, but cannot be chosen for a new model or as an upgrade's target. */
export class AdaVersionDeprecatedError extends AdaVersionError {
  override name = "AdaVersionDeprecatedError";
}
/** E_ADA_BETA (422): that beta is closed to new models (its models run on). */
export class AdaBetaClosedError extends AdaVersionError {
  override name = "AdaBetaClosedError";
}
/** E_ADA_UNAVAILABLE (503): the model's Ada version is not on this deploy. Not retried: tell support, quoting `traceId`. */
export class AdaVersionUnavailableError extends AdaVersionError {
  override name = "AdaVersionUnavailableError";
}
/**
 * E_CLIENT_TOO_OLD: the server speaks a newer contract (`contract`) than this SDK (`supported`): upgrade the SDK. Thrown
 * rather than reading answers whose shape the SDK does not know.
 */
export class ClientTooOldError extends AdaError {
  override name = "ClientTooOldError";
  get contract(): number | undefined {
    return num(this.detail.contract);
  }
  get supported(): number | undefined {
    return num(this.detail.supported);
  }
}
/** E_NO_HEAD (503): a self-hosted cluster has no head. */
export class NoHeadError extends AdaError {
  override name = "NoHeadError";
}
/** E_HEAD_LOST (503): a self-hosted cluster's head went while it had the write. Never resent. */
export class HeadLostError extends AdaError {
  override name = "HeadLostError";
}
/** E_NOT_COMMITTED (503): a self-hosted cluster kept the write; most voters do not hold it yet. */
export class NotCommittedError extends AdaError {
  override name = "NotCommittedError";
}
/** E_RUN_LOST (410): a self-hosted cluster's node that held the run left. */
export class RunLostError extends AdaError {
  override name = "RunLostError";
}
/** E_READ_ONLY: on a self-hosted cluster's follower, a function marked `"writes": false` wrote. */
export class ReadOnlyError extends AdaError {
  override name = "ReadOnlyError";
}

export const TYPED: Record<string, typeof AdaError> = {
  E_AUTH: AuthError,
  E_UNAUTHORIZED: AuthError,
  E_LIMIT: LimitError,
  E_RATE: RateError,
  E_INVALID: InvalidError,
  E_TOO_LARGE: TooLargeError,
  E_MODEL_MISSING: ModelMissingError,
  E_JOB_MISSING: JobMissingError,
  E_PRECEDENT_MISSING: PrecedentMissingError,
  E_VERSION_MISSING: VersionMissingError,
  E_SPEC: SpecError,
  E_SPEC_LIMIT: SpecLimitError,
  E_SPEC_READING: SpecReadingError,
  E_FEW_ROLES: FewRolesError,
  E_MAPPING: MappingError,
  E_IMPORT: ImportRefusedError,
  E_BACKTEST: BacktestError,
  E_BUSY: BusyError,
  E_NOT_READY: NotReadyError,
  E_NO_CHANGE: NoChangeError,
  E_IDEMPOTENCY: IdempotencyError,
  E_CONFLICT: ConflictError,
  E_VERSION_GONE: VersionGoneError,
  E_EXPIRED: ExpiredError,
  E_TIMEOUT: AdaTimeoutError,
  E_UNAVAILABLE: UnavailableError,
  E_ADA_UNKNOWN: AdaVersionUnknownError,
  E_ADA_RETIRED: AdaVersionRetiredError,
  E_ADA_DEPRECATED: AdaVersionDeprecatedError,
  E_ADA_BETA: AdaBetaClosedError,
  E_ADA_UNAVAILABLE: AdaVersionUnavailableError,
  E_CLIENT_TOO_OLD: ClientTooOldError,
  E_NO_HEAD: NoHeadError,
  E_HEAD_LOST: HeadLostError,
  E_NOT_COMMITTED: NotCommittedError,
  E_RUN_LOST: RunLostError,
  E_READ_ONLY: ReadOnlyError,
};

const BY_STATUS: Record<number, string> = { 401: "E_AUTH", 402: "E_LIMIT", 404: "E_NOT_FOUND", 429: "E_RATE" };
const TRANSIENT = ["E_UNREACHABLE", "E_UNAVAILABLE", "E_TIMEOUT"];
/** Refusals that asking again cannot change: a kernel this deploy lacks (503), a server newer than the SDK, a rrotor
 * that keeps no tail (503). */
const NEVER_AGAIN = ["E_ADA_UNAVAILABLE", "E_CLIENT_TOO_OLD", "E_LOGS_OFF"];

/** The refusal to read a newer contract than this SDK's, or undefined. */
export function tooOld(contract: unknown): ClientTooOldError | undefined {
  const n = typeof contract === "string" && contract.trim() !== "" ? Number(contract) : contract;
  if (typeof n !== "number" || !Number.isInteger(n) || n <= SUPPORTED_CONTRACT) return undefined;
  return new ClientTooOldError(
    "E_CLIENT_TOO_OLD",
    `This rrotor speaks contract ${n}; this @glyphh-ai/glyphh speaks contract ${SUPPORTED_CONTRACT}. Upgrade it: npm install @glyphh-ai/glyphh@latest.`,
    0,
    { contract: n, supported: SUPPORTED_CONTRACT },
  );
}

/** Retry-After as seconds: a number of them, or an HTTP date. */
export function retryAfter(value: string | undefined): number | undefined {
  if (!value) return undefined;
  const n = Number(value);
  if (value.trim() !== "" && Number.isFinite(n)) return Math.max(0, n);
  const at = Date.parse(value);
  return Number.isNaN(at) ? undefined : Math.max(0, (at - Date.now()) / 1000);
}

/**
 * Refused before anything ran (429, a self-hosted cluster's E_NO_HEAD): any call. Ada unreachable for a moment
 * (E_UNREACHABLE, E_UNAVAILABLE, E_TIMEOUT, a proxy's 502, 503, 504): a call safe to send again, a read or a write
 * carrying an Idempotency-Key.
 */
function retryable(err: AdaError, safe: boolean): boolean {
  if (NEVER_AGAIN.includes(err.code)) return false;
  if (err.code === "E_NO_HEAD" || err.status === 429) return true;
  return safe && (TRANSIENT.includes(err.code) || [502, 503, 504].includes(err.status));
}

function asResult<T>(body: Omit<Result<T>, "limit_exceeded">): Result<T> {
  const data = body.data as { status?: unknown; code?: unknown; reason?: unknown } | null;
  const isObject = typeof data === "object" && data !== null;
  if (body.status === "failed" && isObject && data.code === "E_READ_ONLY") {
    const reason = typeof data.reason === "string" ? data.reason : `${body.function} wrote, and it is marked read-only`;
    throw new ReadOnlyError("E_READ_ONLY", reason, 200, { run_id: body.run_id, function: body.function });
  }
  return { ...body, limit_exceeded: body.status === "done" && isObject && data.status === "limit_exceeded" };
}

function asDecided(body: Data): Decided {
  const out: Decided = {
    outcome: (body.outcome as string | string[] | null | undefined) ?? null,
    expected_cost: (body.expected_cost as number | null | undefined) ?? null,
    probabilities: (body.probabilities as Record<string, number> | undefined) ?? {},
    ask: Boolean(body.ask),
    receipts: (body.receipts as Receipt[] | undefined) ?? [],
  };
  if (body.facts !== undefined) out.facts = body.facts as unknown[];
  for (const k of ["p", "value", "level"] as const) if (typeof body[k] === "number") out[k] = body[k] as number;
  if (typeof body.applies === "boolean") out.applies = body.applies;
  return out;
}

/** A `POST /v1/decide` answer as a Decision. */
export function asDecision(body: Data): Decision {
  const decision: Decision = {
    ...asDecided(body),
    model: String(body.model ?? ""),
    version: Number(body.version ?? 0),
    ada: String(body.ada ?? ""),
    status: "done",
    data: body,
  };
  const outputs = body.outputs as Record<string, Data> | undefined;
  if (outputs !== undefined) {
    decision.outputs = Object.fromEntries(Object.entries(outputs).map(([k, v]) => [k, asDecided(v)]));
    if (!("ask" in body)) decision.ask = Object.values(decision.outputs).some((d) => d.ask);
  }
  return decision;
}

/** A `POST /v1/beam` answer as a Beam. */
export function asBeam(body: Data): Beam {
  return {
    outcome: (body.outcome as string | null | undefined) ?? null,
    p: Number(body.p ?? 0),
    ends: { ...((body.ends as Record<string, number> | undefined) ?? {}) },
    paths: [...((body.paths as BeamPath[] | undefined) ?? [])],
    lost: Number(body.lost ?? 0),
    hops: [...((body.hops as { model: string; version: number }[] | undefined) ?? [])],
    ada: String(body.ada ?? ""),
    data: body,
  };
}

function refusal(status: number, text: string, headers: Record<string, string>): AdaError {
  let parsed: unknown = {};
  try {
    parsed = text ? JSON.parse(text) : {};
  } catch {
    parsed = {};
  }
  const err = ((parsed as { error?: Record<string, unknown> } | null)?.error ?? {}) as Record<string, unknown>;
  const { code, message, ...detail } = err;
  const named = (code as string | undefined) ?? BY_STATUS[status] ?? "E_RUNTIME";
  return new (TYPED[named] ?? AdaError)(
    named,
    (message as string | undefined) ?? `Ada answered ${status}`,
    status,
    detail,
    // the header, else a refusal's own (E_RATE's retry_after)
    retryAfter(headers["retry-after"]) ?? num(detail.retry_after),
  );
}

/** An answer's JSON, or its refusal thrown as the typed error; an answer of a newer contract is refused first. */
function parsed<T>(status: number, text: string, headers: Record<string, string>): T {
  const old = tooOld(headers[CONTRACT_HEADER]);
  if (old) throw old;
  if (status >= 400) throw refusal(status, text, headers);
  try {
    return (text ? JSON.parse(text) : {}) as T;
  } catch {
    return {} as T;
  }
}

const realClock = {
  now: () => performance.now() / 1000,
  sleep: (seconds: number) => new Promise<void>((resolve) => setTimeout(resolve, seconds * 1000)),
};

function env(name: string): string | undefined {
  const p = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process;
  const value = p?.env?.[name];
  return value === "" ? undefined : value;
}

/** A client's address: the option, else the first of the environment's names that is set; none: ConfigError. */
function address(client: string, url: string | undefined, names: readonly string[]): string {
  const given = [url, ...names.map(env)].find((value) => typeof value === "string" && value.trim() !== "");
  if (given === undefined) {
    throw new ConfigError(
      "E_CONFIG",
      `No address for your rrotor: pass it, new ${client}({ url: "https://rrotor.example.com" }), or set RROTOR_URL` +
        (names.length > 1 ? ` (${names.filter((name) => name !== "RROTOR_URL").join(" and ")} are read too). ` : ". ") +
        "There is no default address: a rrotor is one you host yourself (github.com/glyphh-ai/rrotor).",
    );
  }
  return given.trim().replace(/\/+$/, "");
}

const fetchTransport: Transport = async (method, url, headers, body) => {
  const res = await fetch(url, body === undefined ? { method, headers } : { method, headers, body: body as BodyInit });
  const answered: Record<string, string> = {};
  res.headers.forEach((value, name) => (answered[name] = value));
  const raw = new Uint8Array(await res.arrayBuffer());
  return { status: res.status, body: new TextDecoder().decode(raw), headers: answered, raw };
};

function newKey(): string {
  const c = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  return c?.randomUUID ? c.randomUUID().replace(/-/g, "") : `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
}

function drop<T extends Record<string, unknown>>(values: T): Partial<T> {
  return Object.fromEntries(Object.entries(values).filter(([, v]) => v !== undefined)) as Partial<T>;
}

const q = encodeURIComponent;

/** Node's file system, loaded only when a path is given (the SDK has no dependencies and runs in browsers too). */
type Files = { readFile(path: string): Promise<Uint8Array>; writeFile(path: string, data: Uint8Array): Promise<void> };
const FS = "node:fs/promises";
const files = async (): Promise<Files> => (await import(FS)) as Files;

/**
 * The Ada models of the rrotor at `url`, for one key. Calls safe to send again (reads, and writes, which carry an Idempotency-Key) are retried
 * while Ada is unreachable for a moment, with backoff (Retry-After honoured), for up to `retryDeadline` seconds.
 */
export class Ada {
  readonly url: string;
  readonly retryDeadline: number;
  readonly readYourWrites: boolean;
  readonly #key: string;
  readonly #send: Transport;
  readonly #clock: { now(): number; sleep(seconds: number): Promise<void> };
  readonly #onWarning: (warning: AdaWarning) => void;
  readonly #noticed = new Set<string>();
  #seq = 0;
  /** Ada's versions: `ada.versions()`. */
  readonly ada: AdaReleases;

  constructor(options: AdaOptions = {}) {
    this.url = address("Ada", options.url, ADA_URLS);
    this.#key = options.key ?? env("GLYPHH_API_KEY") ?? env("GLYPHH_RUNTIME_KEY") ?? "";
    if (!this.#key) {
      throw new ConfigError(
        "E_CONFIG",
        "A key is needed: pass `key`, or set GLYPHH_API_KEY, to one of your rrotor's runtime keys (a local rrotor: its local token), with or without glyphh_ak_ in front.",
      );
    }
    this.#send = options.transport ?? fetchTransport;
    this.retryDeadline = options.retryDeadline ?? RETRY_DEADLINE;
    this.readYourWrites = options.readYourWrites ?? true;
    this.#clock = options.clock ?? realClock;
    this.#onWarning = options.onWarning ?? ((w) => console.warn(`Glyphh Ada: ${w.kind}: ${w.message}`));
    this.ada = new AdaReleases(this);
  }

  /** A cluster's highest `Rrotor-Cluster-Seq` answered (0: none, or a standalone rrotor). */
  get clusterSeq(): number {
    return this.#seq;
  }

  /**
   * One request, sent again while it may be and the deadline allows. `read`: safe to send again (a GET by default);
   * a write with an `idempotencyKey` is safe too.
   */
  async call<T = unknown>(method: string, path: string, body?: unknown, read = method === "GET", idempotencyKey?: string): Promise<T> {
    const raw = body === undefined ? undefined : JSON.stringify(body);
    const safe = read || idempotencyKey !== undefined;
    const deadline = this.#clock.now() + this.retryDeadline;
    for (let attempt = 0; ; attempt++) {
      try {
        return await this.#once<T>(method, path, raw, idempotencyKey);
      } catch (e) {
        if (!(e instanceof AdaError) || !retryable(e, safe)) throw e;
        // Retry-After, else 0.25 s doubling to 2 s, jittered by up to half
        const wait = e.retryAfter ?? Math.min(2, 0.25 * 2 ** attempt) * (0.5 + Math.random() / 2);
        if (this.#clock.now() + wait > deadline) throw e;
        await this.#clock.sleep(wait);
      }
    }
  }

  /** A write: it carries an Idempotency-Key (the caller's, or a new one), so it is made once. */
  write<T = unknown>(method: string, path: string, body?: unknown, idempotencyKey?: string): Promise<T> {
    return this.call<T>(method, path, body, false, idempotencyKey ?? newKey());
  }

  /** @internal One exchange with any URL (an upload or download link carries its own credential). */
  async exchange(
    method: string,
    url: string,
    headers: Record<string, string>,
    body?: string | Uint8Array,
  ): Promise<{ status: number; body: string; headers: Record<string, string>; raw?: Uint8Array }> {
    let answer: Awaited<ReturnType<Transport>>;
    try {
      answer = await this.#send(method, url, headers, body);
    } catch (e) {
      if (e instanceof AdaError) throw e; // a rrotor's Ada with no token to send (Runtime.ada)
      throw new AdaError("E_UNREACHABLE", `Ada could not be reached: ${(e as Error).message}`);
    }
    const got: Record<string, string> = {};
    for (const [k, v] of Object.entries(answer.headers ?? {})) got[k.toLowerCase()] = String(v);
    const out: { status: number; body: string; headers: Record<string, string>; raw?: Uint8Array } = {
      status: answer.status,
      body: answer.body,
      headers: got,
    };
    if (answer.raw !== undefined) out.raw = answer.raw;
    return out;
  }

  async #once<T>(method: string, path: string, raw: string | undefined, idempotencyKey: string | undefined): Promise<T> {
    const headers: Record<string, string> = { authorization: `Bearer ${this.#key}`, accept: "application/json" };
    if (raw !== undefined) headers["content-type"] = "application/json";
    if (idempotencyKey !== undefined) headers["idempotency-key"] = idempotencyKey;
    if (this.readYourWrites && this.#seq) headers[MIN_SEQ] = String(this.#seq);
    const answer = await this.exchange(method, `${this.url}${path}`, headers, raw);
    const seq = Number(answer.headers[CLUSTER_SEQ]);
    if (Number.isInteger(seq) && seq > this.#seq) this.#seq = seq;
    const body = parsed<T>(answer.status, answer.body, answer.headers);
    this.#notice(answer.headers[NOTICE_HEADER]);
    return body;
  }

  /** The server's Glyphh-Ada-Notice (`deprecated: ...`, `moved: ...`), told once per client and notice. */
  #notice(notice: string | undefined): void {
    if (!notice || this.#noticed.has(notice)) return;
    this.#noticed.add(notice);
    const at = notice.indexOf(": ");
    const warning = at > 0 ? { kind: notice.slice(0, at), message: notice.slice(at + 2) } : { kind: "notice", message: notice };
    try {
      this.#onWarning(warning);
    } catch {
      // a caller's handler never breaks the call
    }
  }

  // models

  /** The rrotor's models: each one's name, active version, how many precedents it holds and its `ada`. */
  async models(): Promise<ModelInfo[]> {
    return (await this.call<{ models: ModelInfo[] }>("GET", "/v1/models")).models;
  }

  model(name: string): AdaModel {
    return new AdaModel(this, name);
  }

  /**
   * A model from its JSON spec, checked by the kernel and the rrotor's bounds: version 1, empty. `ada`: the Ada version it
   * runs (`ada.versions()`); left out, the latest stable. A beta only by its name; a deprecated, retired, unknown or
   * closed one is refused (`AdaVersionError`). `created` is the answer.
   */
  async createModel(name: string, spec: Data, options: { ada?: string; idempotencyKey?: string } = {}): Promise<AdaModel> {
    const made = await this.write<Model>("POST", "/v1/models", drop({ name, spec, ada: options.ada }), options.idempotencyKey);
    return new AdaModel(this, name, made);
  }

  /** Delete a model and every precedent it holds. Not undone. */
  deleteModel(name: string): Promise<{ name: string; deleted: boolean }> {
    return this.write("DELETE", `/v1/models/${q(name)}?confirm=${q(name)}`);
  }

  // asking

  /**
   * The headline, `POST /v1/decide`: one call, one typed answer. `outputs` decides several of the model's named
   * outputs at once; `include: ["facts"]` adds the nearest fact tree; `clearance` reads with less than the key's.
   */
  async decide(model: string, data: Data, options: DecideOptions = {}): Promise<Decision> {
    const body = drop({ model, data, output: options.output, outputs: options.outputs, include: options.include, clearance: options.clearance });
    return asDecision(await this.call<Data>("POST", "/v1/decide", body, true));
  }

  /**
   * A chain of models, `POST /v1/beam`: one model's outcome is the next model's question. Each hop places the value
   * the beam holds in its `role` (`fixed` roles beside it) and passes the value's mass on by the model's calibrated
   * probabilities, summing where paths meet; `width` (default 10) keeps that many heaviest values between hops;
   * `values` with `miss` lets the chain pass through a model that does not know. A read: one read per hop in
   * the month's count (`usage()`).
   */
  async beam(start: string, hops: BeamHop[], options: BeamOptions = {}): Promise<Beam> {
    const body = drop({ start, hops, width: options.width, values: options.values, miss: options.miss, clearance: options.clearance });
    return asBeam(await this.call<Data>("POST", "/v1/beam", body, true));
  }

  // jobs

  /** A job's state and progress. */
  job<R = any>(id: string): Promise<Job<R>> {
    return this.call("GET", `/v1/jobs/${q(id)}`);
  }

  /**
   * Stop a job (`POST /v1/jobs/{id}/cancel`). One not started ends at once; a running one stops at its next step,
   * within seconds, `stage` `cancelling` until then. It ends `failed` with `E_CANCELLED` (`wait` throws
   * JobFailedError), its message saying what of its work stays. Asking again answers the job as it stands; a job
   * that has already ended is refused, E_JOB_ENDED (409). (`cancel(runId)` stays the 3.0 call for a run.)
   */
  cancelJob<R = any>(job: Job<R> | string): Promise<Job<R>> {
    const id = typeof job === "string" ? job : job.id;
    return this.call("POST", `/v1/jobs/${q(id)}/cancel`, undefined, true);
  }

  /** Wait for a job to end: the done job, or `JobFailedError` with the job's own error. */
  async wait<R = any>(job: Job<R> | string, options: { timeout?: number; poll?: number; onProgress?: Progress } = {}): Promise<Job<R>> {
    let current = typeof job === "string" ? await this.job<R>(job) : job;
    const timeout = options.timeout ?? JOB_TIMEOUT;
    const deadline = this.#clock.now() + timeout;
    let pause = 0.25;
    for (;;) {
      options.onProgress?.(current);
      if (current.state === "failed") {
        const { code, message, ...rest } = current.error ?? { code: "E_JOB_FAILED", message: "" };
        throw new JobFailedError(code || "E_JOB_FAILED", message || `The ${current.kind} job failed.`, 0, { ...rest, job: current });
      }
      if (current.state === "done") return current;
      if (this.#clock.now() + pause > deadline) {
        throw new AdaTimeoutError(
          "E_TIMEOUT",
          `The ${current.kind} job ${current.id} did not end within ${timeout} s; it goes on: wait for it again by its id.`,
          0,
          { job: current.id },
        );
      }
      await this.#clock.sleep(pause);
      pause = Math.min(options.poll ?? POLL, pause * 2);
      current = await this.job<R>(current.id);
    }
  }

  /** A done export's file, by its job or its download URL: the link is its own credential, for an hour. */
  async download(job: Job | string): Promise<Uint8Array> {
    const url = typeof job === "string" ? job : job.download?.url;
    if (!url) throw new AdaError("E_INVALID", "This job has no download link: export, and wait for it to be done.");
    const answer = await this.exchange("GET", url, { accept: "*/*" });
    if (answer.status >= 400) throw refusal(answer.status, answer.body, answer.headers);
    return answer.raw ?? new TextEncoder().encode(answer.body);
  }

  /** The models, the precedents they hold and the reads counted this month. */
  usage(): Promise<Usage> {
    return this.call("GET", "/v1/usage");
  }

  // SDK 3.0's calls, for a runtime of that time: a rrotor keeps no model's run and deploys no model from a repo

  /** A 3.0 runtime's. A rrotor's model is its spec (`createModel`, `setSpec`), never a deploy. */
  deploy(repo: string, commit: string, token?: string): Promise<{ model: string; version: number; commit_sha: string }> {
    return this.call("POST", "/v1/models/deploy", token === undefined ? { repo, commit } : { repo, commit, token });
  }

  /** A 3.0 runtime's run. A rrotor answers a model's run at once and keeps none. */
  run(runId: string): Promise<Record<string, unknown>> {
    return this.call("GET", `/v1/runs/${q(runId)}`);
  }

  async log(runId: string): Promise<unknown[]> {
    return (await this.call<{ lines: unknown[] }>("GET", `/v1/runs/${q(runId)}/log`)).lines;
  }

  /** A 3.0 runtime's run that waits. A rrotor's model never waits: a decision says `ask` instead. */
  async resume<T = unknown>(runId: string, answer: unknown): Promise<Result<T>> {
    return asResult(await this.call("POST", `/v1/runs/${q(runId)}/continue`, { answer }));
  }

  async cancel<T = unknown>(runId: string): Promise<Result<T>> {
    return asResult(await this.call("POST", `/v1/runs/${q(runId)}/cancel`, {}));
  }
}

/** Ada's versions, as `ada.ada`. */
export class AdaReleases {
  constructor(readonly client: Ada) {}

  /**
   * `GET /v1/ada`: every Ada version (name, status, dates, whether it changes answers, notes, the models on it),
   * newest first, and the latest stable. A server of a newer contract than the SDK's: `ClientTooOldError`.
   */
  async versions(): Promise<AdaVersions> {
    const body = await this.client.call<AdaVersions>("GET", "/v1/ada");
    const old = tooOld(body.contract);
    if (old) throw old;
    return body;
  }

  /** The name of the latest stable Ada version: the default for a new model, an upgrade and a backtest. */
  async latestStable(): Promise<string> {
    return (await this.versions()).latest_stable;
  }
}

export interface CallOptions {
  version?: number;
  /** Who asks, 0 to 1: the model's secured roles are cut from the answer below their weight. */
  clearance?: number;
  /** A named output; left out, the default one. */
  output?: string;
}

export interface DecideOptions {
  output?: string;
  outputs?: string[];
  include?: "facts"[];
  clearance?: number;
}

export interface ChangeOptions extends WaitOptions {
  /** Why: kept with the version. */
  note?: string;
  /** The backtest job this change was chosen by: kept with the version. */
  backtest?: string;
  idempotencyKey?: string;
}

export interface Case {
  data: Data;
  outcome?: string;
  outcomes?: Record<string, Outcome>;
  ts?: number;
}

export interface Candidate {
  settings?: Data;
  spec_version?: number;
  spec?: Data;
  /** Scored on this Ada version: alone, the active spec on it. */
  ada?: string;
  name?: string;
}

/**
 * One model of the rrotor. 3.0's calls (`call`, `record`, `query`, `facts`, `probabilities`, `learn`) answer a Result.
 * `model.ada` is the client; the Ada version a model runs is `(await model.info()).ada`, each version's in `versions()`.
 */
export class AdaModel {
  constructor(
    readonly ada: Ada,
    readonly name: string,
    /** createModel's answer. */
    readonly created?: Model,
  ) {}

  #path(rest = ""): string {
    return `/v1/models/${q(this.name)}${rest}`;
  }

  async #change(made: Change, options: WaitOptions): Promise<Change> {
    if (made.job && options.wait !== false) made.job = await this.ada.wait(made.job, options);
    return made;
  }

  async #job<R>(rest: string, body: unknown, options: WaitOptions): Promise<Job<R>> {
    const job = await this.ada.write<Job<R>>("POST", this.#path(rest), body ?? {});
    return options.wait === false ? job : this.ada.wait(job, options);
  }

  // the model

  /**
   * The model: its active version and spec, how many precedents it holds, and its Ada version (`ada`, `ada_status`,
   * `ada_notice`: a newer stable exists, it runs a beta, or its version ends).
   */
  info(): Promise<Model> {
    return this.ada.call("GET", this.#path());
  }

  delete(): Promise<{ name: string; deleted: boolean }> {
    return this.ada.deleteModel(this.name);
  }

  /** The active version's spec. */
  async spec(): Promise<Data> {
    return (await this.info()).spec;
  }

  /**
   * A new version from a whole spec: active at once when it reads the stored cases as they are; else `job` re-encodes
   * them while the old version serves (waited for unless `wait: false`). A role read another way: `SpecReadingError`.
   */
  async setSpec(spec: Data, options: ChangeOptions = {}): Promise<Change> {
    const body = drop({ spec, note: options.note, backtest: options.backtest });
    return this.#change(await this.ada.write<Change>("PUT", this.#path("/spec"), body, options.idempotencyKey), options);
  }

  /** No changes: every lever as it stands. With changes: a new version with them, as `setSpec`. */
  settings(): Promise<{ version: number; settings: Data }>;
  settings(changes: Data, options?: ChangeOptions): Promise<Change>;
  async settings(changes?: Data, options: ChangeOptions = {}): Promise<Change | { version: number; settings: Data }> {
    if (changes === undefined) return this.ada.call("GET", this.#path("/settings"));
    const body = drop({ changes, note: options.note, backtest: options.backtest });
    return this.#change(await this.ada.write<Change>("PATCH", this.#path("/settings"), body, options.idempotencyKey), options);
  }

  /** Every version: who made it and why, which is active, and the Ada version it was made with (`ada`, `kernel`). */
  async versions(): Promise<ModelVersion[]> {
    return (await this.ada.call<{ versions: ModelVersion[] }>("GET", this.#path("/versions"))).versions;
  }

  /**
   * Make another version active (a rollback, an upgrade's too: it answers on that version's Ada again): at once, or by a
   * job bringing its store up to date first. A version on a retired Ada: `AdaVersionRetiredError`.
   */
  async activate(version: number, options: WaitOptions = {}): Promise<Change> {
    return this.#change(await this.ada.write<Change>("POST", this.#path(`/versions/${Math.trunc(version)}/activate`), {}), options);
  }

  /**
   * Move the model to another Ada version: `ada` (left out, the latest stable; any supported version, an older one too, a
   * downgrade). A new version of the active spec on it, always re-encoded by a job while the old version serves, waited
   * for unless `wait: false`; once its job is done the new version is active (`active` true). Backtest first
   * (`backtest([], { ada })`) and pass its job's id as `backtest`; roll back with `activate(<the version before>)`. The
   * Ada it runs already: `NoChangeError`; a deprecated, retired, unknown or closed one: `AdaVersionError`.
   */
  async upgrade(options: ChangeOptions & { ada?: string } = {}): Promise<Upgrade> {
    const body = drop({ ada: options.ada, note: options.note, backtest: options.backtest });
    const made = await this.ada.write<Upgrade>("POST", this.#path("/upgrade"), body, options.idempotencyKey);
    const out = (await this.#change(made, options)) as Upgrade;
    if (out.job?.state === "done") out.active = true;
    return out;
  }

  // cases

  /**
   * Cases, a thousand a request, each request one transaction: {ids, added, replaced, precedents}. Each request
   * carries an Idempotency-Key (`idempotencyKey`, with the chunk's number after the first), so it is made once.
   */
  async recordMany(
    cases: Iterable<Case>,
    options: { idempotencyKey?: string } = {},
  ): Promise<{ ids: string[]; added: number; replaced: number; precedents: number }> {
    const total = { ids: [] as string[], added: 0, replaced: 0, precedents: 0 };
    let batch: Case[] = [];
    let sent = 0;
    const send = async () => {
      const key = options.idempotencyKey === undefined ? undefined : sent === 0 ? options.idempotencyKey : `${options.idempotencyKey}.${sent}`;
      const got = await this.ada.write<{ ids?: string[]; added?: number; replaced?: number; precedents?: number }>(
        "POST",
        this.#path("/record_many"),
        { cases: batch },
        key,
      );
      total.ids.push(...(got.ids ?? []));
      total.added += got.added ?? 0;
      total.replaced += got.replaced ?? 0;
      total.precedents = got.precedents ?? total.precedents;
      sent += 1;
    };
    for (const c of cases) {
      batch.push(c);
      if (batch.length === RECORD_MANY_MAX) {
        await send();
        batch = [];
      }
    }
    if (batch.length || sent === 0) await send();
    return total;
  }

  /** One output's outcome on a case already recorded (null takes it away), by the output's kind (`Outcome`). */
  grade(id: string, value: Outcome | null, options: { output?: string } = {}): Promise<Data> {
    return this.ada.write("POST", this.#path("/grade"), { id, value, ...drop({ output: options.output }) });
  }

  /** Forget one case; what was learned from it stays until the next learn. */
  forget(id: string): Promise<Data> {
    return this.ada.write("DELETE", this.#path(`/precedents/${q(id)}`));
  }

  // asking

  /** `Ada.decide` for this model. */
  decide(data: Data, options: DecideOptions = {}): Promise<Decision> {
    return this.ada.decide(this.name, data, options);
  }

  // learning and tuning, as jobs

  /** `learn` as the job it is, with its progress: the weights from the graded precedents, then calibration. */
  learnJob(options: WaitOptions = {}): Promise<Job> {
    return this.#job("/learn", {}, options);
  }

  /** Fit the temperature alone, so the probabilities mean what they say (or decide best, by the costs). */
  calibrate(options: WaitOptions = {}): Promise<Job> {
    return this.#job("/calibrate", {}, options);
  }

  /**
   * Score the active version and up to ten candidates (each may name an `ada`: scored on that Ada version) on the
   * model's own held-out precedents (`holdout` {newest: n}, 200 by default, or {fraction, seed}), each learned on the
   * rest by its own Ada. `ada` is shorthand for the candidate {ada}: the active spec on that Ada, before an upgrade. The
   * live model is never touched. The result's active run and each candidate carry their `ada`.
   */
  backtest(
    candidates: Candidate[] = [],
    options: WaitOptions & { ada?: string; holdout?: { newest?: number; fraction?: number; seed?: number }; output?: string; clearance?: number } = {},
  ): Promise<Job> {
    const body = drop({ candidates, ada: options.ada, holdout: options.holdout, output: options.output, clearance: options.clearance });
    return this.#job("/backtest", body, options);
  }

  // in and out

  /**
   * A file of cases into the model, as a job: JSON Lines, CSV (with `mapping`), `ada_sqlite`, or a model's own export
   * (a zip). A path (Node) or the bytes; the format from the extension when not given. The file goes to a one-hour
   * signed upload link, then the import runs; rows the spec refuses are named in the result.
   */
  async importFile(
    source: string | Uint8Array,
    options: WaitOptions & { format?: string; mapping?: Record<string, string | null>; partial?: boolean; learn?: boolean } = {},
  ): Promise<Job> {
    let content: Uint8Array;
    let format = options.format;
    if (typeof source === "string") {
      const dot = source.lastIndexOf(".");
      format ??= dot >= 0 ? FORMATS[source.slice(dot).toLowerCase()] : undefined;
      if (format === undefined) throw new AdaError("E_INVALID", `The format of ${source} is not known by its extension: say it.`);
      content = new Uint8Array(await (await files()).readFile(source));
    } else {
      content = source;
      if (format === undefined) throw new AdaError("E_INVALID", "Say the format of a file given as bytes: jsonl, csv or ada_sqlite.");
    }
    const body = drop({ format, mapping: options.mapping, partial: options.partial ?? false, learn: options.learn ?? true });
    const job = await this.ada.write<Job>("POST", this.#path("/imports"), body);
    if (!job.upload?.url) throw new AdaError("E_IMPORT", "The import answered no upload link.", 0, { job });
    const sent = await this.ada.exchange("PUT", job.upload.url, { "content-type": "application/octet-stream", accept: "application/json" }, content);
    const queued = parsed<Job>(sent.status, sent.body, sent.headers);
    return options.wait === false ? queued : this.ada.wait(queued, options);
  }

  /**
   * Everything of the model, as a job: `jsonl` (a zip of the precedents as stored situations, every spec version and
   * what was learned) or `ada_sqlite`. The done job's `download` is a one-hour link; `to` (Node) also writes the file.
   */
  async export(options: WaitOptions & { format?: "jsonl" | "ada_sqlite"; to?: string } = {}): Promise<Job> {
    const wait = options.to !== undefined ? { ...options, wait: true } : options;
    const job = await this.#job("/export", { format: options.format ?? "jsonl" }, wait);
    if (options.to !== undefined) {
      await (await files()).writeFile(options.to, await this.ada.download(job));
    }
    return job;
  }

  // SDK 3.0's calls, through POST /v1/runs: each answers a Result, as it did

  async call<T = unknown>(fn = "start", inputs: Data = {}, options: CallOptions = {}): Promise<Result<T>> {
    const body: Data = { model: this.name, function: fn, inputs };
    if (options.version !== undefined) body.version = options.version;
    if (options.clearance !== undefined) body.clearance = options.clearance;
    return asResult(await this.ada.call("POST", "/v1/runs", body, READS.includes(fn)));
  }

  resume<T = unknown>(runId: string, answer: unknown): Promise<Result<T>> {
    return this.ada.resume(runId, answer);
  }

  /** One case, with its outcome when known: `data` {id, precedents}. */
  record(data: Data, outcome?: string, more: { outcomes?: Record<string, Outcome>; ts?: number } = {}): Promise<Result<{ id: string; precedents: number }>> {
    return this.call("record", { data, ...drop({ outcome, outcomes: more.outcomes, ts: more.ts }) });
  }

  /** The nearest precedents' vote. */
  query(data: Data, options: CallOptions = {}): Promise<Result<Answer>> {
    const { output, ...rest } = options;
    return this.call("query", { data, ...drop({ output }) }, rest);
  }

  facts(data: Data, options: CallOptions & { top?: number } = {}): Promise<Result<unknown[]>> {
    const { top, output, ...rest } = options;
    return this.call("facts", { data, ...drop({ top, output }) }, rest);
  }

  probabilities(data: Data, options: CallOptions = {}): Promise<Result<Record<string, number>>> {
    const { output, ...rest } = options;
    return this.call("probabilities", { data, ...drop({ output }) }, rest);
  }

  /**
   * The model weighs its roles from its own precedents and calibrates: `data` the roles' weights. A learn that
   * outlasts the call's minute is waited for as the job it is (`learnJob` for the job itself).
   */
  async learn(options: CallOptions & { sample?: number; timeout?: number; onProgress?: Progress } = {}): Promise<Result<any>> {
    const { sample, timeout, onProgress, ...rest } = options;
    const r = await this.call<any>("learn", sample === undefined ? {} : { sample }, rest);
    const data = r.data as { job?: Job } | null;
    if (data && typeof data === "object" && Object.keys(data).length === 1 && data.job && typeof data.job === "object") {
      const job = await this.ada.wait(data.job, drop({ timeout, onProgress }));
      return { ...r, data: job.result };
    }
    return r;
  }
}

// ---------------------------------------------------------------------------------------------------------------------
// A rrotor: the runtime you host yourself (open source, the image ghcr.io/glyphh-ai/rrotor) that runs your programs
// (glyphh.json and program.py, sandboxed, with a secrets vault, cron schedules, a SQLite database and approvals) and
// your CLIs (a kind of program, run one command at a time in the same sandbox), and keeps your Ada models
// (`Runtime.ada`). It needs no licence and calls nobody. Its address is yours to give: there is no default.
//
//     const rt = new Runtime();                          // RROTOR_URL and RROTOR_TOKEN from the environment
//     await rt.deploy({ path: "./daily_sales" });         // the folder's HEAD commit, as a git bundle
//     let run = await rt.call("daily_sales", "start", { day: "2026-10-30" });
//     if (run.status === "needs_approval") run = await rt.approve(run.run_id);   // only as the person decides
// ---------------------------------------------------------------------------------------------------------------------

/** Seconds `Runtime.wait` waits for a run to end before it throws (the run goes on). */
export const RUN_TIMEOUT = 1200;
/** What a rrotor answers at `/v1/visibility`: a setting of the sign-in through Glyphh, which no longer runs. */
export type Visibility = "private" | "public";
export const VISIBILITIES: readonly Visibility[] = ["private", "public"];
const ENDED: readonly string[] = ["done", "failed", "expired", "cancelled"];

export type RunStatus = Status | "running";

/** A run's Result: a call, a continue, a cancel or a CLI command (`data` then a CliOutput). */
export interface Run<T = unknown> {
  run_id: string;
  program: string;
  version: number;
  function: string;
  status: RunStatus;
  data: T;
  step: string | null;
  prompt: string | null;
  seconds: number;
}

/** A CLI command's answer, a done Run's `data`: a nonzero exit is still done. stdout and stderr: their first 64 KB. */
export interface CliOutput {
  exit_code: number;
  stdout: string;
  stderr: string;
  stdout_bytes: number;
  stderr_bytes: number;
  truncated: boolean;
  files: Record<string, unknown>;
  files_skipped: string[];
}

/** `GET /v1/runs/{id}`: who called it (`caller`: claude, schedule), from where, its times and its last Result. */
export interface RunInfo {
  run_id: string;
  program: string;
  version: number;
  function: string;
  caller?: string | null;
  origin?: string | null;
  status: RunStatus;
  created_at?: unknown;
  updated_at?: unknown;
  ended_at?: unknown;
  seconds: number;
  result: Record<string, unknown> | null;
}

/** A deployed version; what a deploy answers (active at once). */
export interface ProgramVersion {
  program: string;
  version: number;
  commit_sha: string;
  deployed_at: unknown;
}

/** A program (or a CLI, `kind` "cli") deployed here. */
export interface Program {
  name: string;
  kind: "program" | "cli";
  description: string;
  active: number | null;
  functions: Record<string, { description?: string; inputs?: Data; approvals?: string[]; writes?: boolean | null }>;
  versions: ProgramVersion[];
}

/** A run waiting for the person's approval: approve or decline only as they decide. */
export interface Approval {
  run_id: string;
  program: string;
  function: string;
  origin?: string | null;
  step: string | null;
  prompt: string | null;
  asked_at?: unknown;
}

/** A secret by name: declared by the active version, set here. Never its value. */
export interface Secret {
  name: string;
  declared: boolean;
  set: boolean;
}

/** A schedule the runtime fires itself: `next_at` null while paused. */
export interface Schedule {
  id: string;
  program: string;
  name: string;
  version: number;
  function: string;
  cron: string;
  tz: string;
  input: Data;
  paused: boolean;
  next_at: string | null;
  last: { run_id: string | null; at: string; status: string; code: string | null } | null;
  skipped: { at: string; run_id: string; count: number } | null;
}

/** A CLI installed here. */
export interface Cli {
  name: string;
  description: string;
  version: number;
  command: string;
  install: { source: "url" | "npm" | "pypi" | "image"; pinned: string };
  allow: string[];
  approvals: string[];
  needs_approval: boolean;
  home: boolean;
  hosts: string[];
}

/**
 * What a rrotor answers at `GET /v1/licence`, never a key. A rrotor needs no licence and Glyphh issues none: one with
 * no key answers `state` none and `licensed` false (`refused`: the sources it found no key in), and nothing it does
 * is limited. The other fields are those of a key issued before.
 */
export interface Licence {
  state: "none" | "valid" | "expired" | "bad";
  licensed: boolean;
  tier?: string;
  license_id?: string | null;
  customer_id?: string | null;
  source?: string | null;
  issued_at?: string | null;
  expires_at?: string | null;
  grace_until?: string | null;
  in_grace?: boolean;
  refused?: Array<{ source: string; reason: string }>;
}

/** @deprecated What a rrotor before 0.11.0 answered `setLicence` with. */
export interface LegacyLicence {
  tier: "free" | "pro" | "team" | "enterprise";
  community: boolean;
  license_id: string | null;
  customer_id: string | null;
  source: string | null;
  issued_at: string | null;
  expires_at: string | null;
  state: "live" | "grace" | "expired" | "bad" | "none";
  days_left: number | null;
  max_nodes: number | null;
  cluster_sync_enabled: boolean;
  ha: boolean;
}

/**
 * One of a program's connections (glyphh.json's `connections`, rrotor 1.1.0): an outside tool server its functions
 * call with `ctx.connection(name)`, the call made by rrotor, never from the sandbox. `kind` mcp: your own MCP
 * server (`mcp`; `secret`, the program's secret `CONNECTION_<NAME>` sent as the whole Authorization header, optional;
 * `credential`, whether it is set). `kind` app: one that was managed by Glyphh (`app`, `licensed`), which no longer
 * runs: never ready. `tools` is the scope. Never a secret's value.
 */
export interface Connection {
  program: string;
  name: string;
  kind: "mcp" | "app";
  tools: string[];
  ready: boolean;
  mcp?: string;
  secret?: string;
  credential?: boolean;
  app?: string;
  licensed?: boolean;
}

/** One `tools/list` of a connection's server: each tool with whether the program's scope allows it. */
export interface ConnectionTest {
  program: string;
  connection: string;
  kind: "mcp" | "app";
  scope: string[];
  tools: Array<{ name: string; description?: string; inputSchema?: Data; in_scope: boolean }>;
}

/** A hook posted: `queued` false when that event id was kept already (it runs once). */
export interface HookQueued {
  event: string;
  program: string;
  function: string;
  queued: boolean;
}

/**
 * A trigger's event whose runs failed past its function's `retry`, or that its chain refused (E_CALL_CYCLE,
 * E_CALL_DEPTH): the dead letter. A replay answers it waiting in the queue again (`state` pending), attempts from 0.
 */
export interface DeadEvent {
  id: number;
  event: string;
  kind: string;
  subject: string | null;
  program: string;
  function: string;
  state: string;
  attempts: number;
  run_id: string | null;
  by: string | null;
  depth: number;
  code: string | null;
  reason: string | null;
  created_at: unknown;
  updated_at: unknown;
}

export interface RuntimeOptions {
  /** Your rrotor's address; else RROTOR_URL. No default: ConfigError. */
  url?: string;
  /** A runtime key (a local rrotor: its local token); else RROTOR_TOKEN, else the file ~/.glyphh/rrotor/token. */
  token?: string;
  transport?: Transport;
  /** Seconds a read keeps being sent again while rrotor is unreachable; 0: never. Default 30. */
  retryDeadline?: number;
  /** A cluster's read-your-writes (Rrotor-Min-Seq). Default true. */
  readYourWrites?: boolean;
  /** @internal The tests' clock. */
  clock?: { now(): number; sleep(seconds: number): Promise<void> };
  /** @internal Where the kept token is read from; default ~/.glyphh/rrotor/token. */
  tokenFile?: string;
}

export type Deploy =
  | { path: string; commit?: string }
  | { repo: string; commit: string; token?: string }
  | { bundle: Uint8Array; commit: string };

/** rrotor refused, or could not be reached (E_UNREACHABLE: is it running?). An AdaError too. */
export class RrotorError extends AdaError {
  override name = "RrotorError";
}
/** E_AUTH (401): no token, or not this rrotor's. */
export class RrotorAuthError extends RrotorError {
  override name = "RrotorAuthError";
}
/** E_FORBIDDEN, E_HOST, E_ORIGIN: a local rrotor answers only on its loopback address, never to a web page. */
export class RrotorForbiddenError extends RrotorError {
  override name = "RrotorForbiddenError";
}
/** E_LOCAL_ONLY (403): changing the runtime itself (its parts) is for a local rrotor. */
export class LocalOnlyError extends RrotorError {
  override name = "LocalOnlyError";
}
/** E_PROGRAM_MISSING (404). */
export class ProgramMissingError extends RrotorError {
  override name = "ProgramMissingError";
}
/** E_FUNCTION_MISSING (404). */
export class FunctionMissingError extends RrotorError {
  override name = "FunctionMissingError";
}
/** E_RUN_MISSING (404). */
export class RunMissingError extends RrotorError {
  override name = "RunMissingError";
}
/** E_SCHEDULE_MISSING (404). */
export class ScheduleMissingError extends RrotorError {
  override name = "ScheduleMissingError";
}
/** E_MANIFEST (422): glyphh.json refused at deploy; the message says where. */
export class ManifestError extends RrotorError {
  override name = "ManifestError";
}
/** A deploy refused: E_DEPLOY, E_BUNDLE, E_COMMIT, E_GIT, E_REPO, E_DEPS, E_VENV, E_TOO_BIG, E_CLI_INSTALL, ... */
export class DeployError extends RrotorError {
  override name = "DeployError";
}
/** E_INPUTS, E_CLI_INPUTS (400): the inputs do not fit the function's schema, or a CLI call is past its bounds. */
export class InputsError extends RrotorError {
  override name = "InputsError";
}
/** E_RUN_STATE (409): the run is not waiting, or has ended. */
export class RunStateError extends RrotorError {
  override name = "RunStateError";
}
/** E_NOT_PROGRAM (400): a CLI called as a program: use `runCli`. */
export class NotProgramError extends RrotorError {
  override name = "NotProgramError";
}
/** E_NOT_CLI (400): a program run as a CLI: use `call`. */
export class NotCliError extends RrotorError {
  override name = "NotCliError";
}
/** E_CLI_DENIED (403): the CLI's allow patterns do not take these arguments. */
export class CliDeniedError extends RrotorError {
  override name = "CliDeniedError";
}
/** E_NOT_HEAD (503): in a cluster, secrets and schedules change on the head (`head`). */
export class NotHeadError extends RrotorError {
  override name = "NotHeadError";
  get head(): string | undefined {
    return str(this.detail.head);
  }
}
/** E_LICENCE (400): a rrotor before 0.11.0 refused the key handed to `setLicence`. */
export class LicenceError extends RrotorError {
  override name = "LicenceError";
}
/** E_NOT_IN_PLAN (403): a rrotor before 0.11.0's limit. A rrotor since limits nothing. */
export class NotInPlanError extends RrotorError {
  override name = "NotInPlanError";
}

export const RUNTIME_TYPED: Record<string, typeof AdaError> = {
  E_AUTH: RrotorAuthError,
  E_UNAUTHORIZED: RrotorAuthError,
  E_FORBIDDEN: RrotorForbiddenError,
  E_HOST: RrotorForbiddenError,
  E_ORIGIN: RrotorForbiddenError,
  E_LOCAL_ONLY: LocalOnlyError,
  E_PROGRAM_MISSING: ProgramMissingError,
  E_FUNCTION_MISSING: FunctionMissingError,
  E_RUN_MISSING: RunMissingError,
  E_SCHEDULE_MISSING: ScheduleMissingError,
  E_MANIFEST: ManifestError,
  E_DEPLOY: DeployError,
  E_BUNDLE: DeployError,
  E_COMMIT: DeployError,
  E_COMMIT_MISSING: DeployError,
  E_GIT: DeployError,
  E_REPO: DeployError,
  E_DEPS: DeployError,
  E_VENV: DeployError,
  E_TOO_BIG: DeployError,
  E_CLI_INSTALL: DeployError,
  E_CLI_CHECKSUM: DeployError,
  E_INPUTS: InputsError,
  E_CLI_INPUTS: InputsError,
  E_RUN_STATE: RunStateError,
  E_NOT_PROGRAM: NotProgramError,
  E_NOT_CLI: NotCliError,
  E_CLI_DENIED: CliDeniedError,
  E_NOT_HEAD: NotHeadError,
  E_LICENCE: LicenceError,
  E_NOT_IN_PLAN: NotInPlanError,
};
/** What a runtime shares with a cluster's refusals: those classes, as they were. */
const SHARED = ["E_NO_HEAD", "E_HEAD_LOST", "E_NOT_COMMITTED", "E_RUN_LOST", "E_READ_ONLY", "E_VERSION_MISSING"];

/** The typed error for a runtime's code (RrotorError for one the SDK does not know). */
export function runtimeError(code: string, message: string, status = 0, detail: Record<string, unknown> = {}, after?: number): AdaError {
  const cls = RUNTIME_TYPED[code] ?? (SHARED.includes(code) ? TYPED[code] : undefined) ?? RrotorError;
  return new cls(code, message, status, detail, after);
}

function runtimeParsed<T>(status: number, text: string, headers: Record<string, string>): T {
  let body: unknown = {};
  try {
    body = text ? JSON.parse(text) : {};
  } catch {
    body = {};
  }
  if (status < 400) return body as T;
  const err = ((body as { error?: Record<string, unknown> } | null)?.error ?? {}) as Record<string, unknown>;
  const { code, message, ...detail } = err;
  const named = str(code) ?? BY_STATUS[status] ?? "E_RUNTIME";
  throw runtimeError(named, str(message) ?? `rrotor answered ${status}`, status, detail, retryAfter(headers["retry-after"]));
}

const SHA = /^[0-9a-f]{40}$/;

function base64(bytes: Uint8Array): string {
  const B = (globalThis as { Buffer?: { from(b: Uint8Array): { toString(enc: string): string } } }).Buffer;
  if (B) return B.from(bytes).toString("base64");
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(text);
}

type Exec = (
  file: string,
  args: string[],
  options: { encoding: "buffer"; maxBuffer: number },
  done: (err: Error | null, stdout: Uint8Array, stderr: Uint8Array) => void,
) => unknown;
const CHILD = "node:child_process";
const OS = "node:os";

async function git(folder: string, args: string[]): Promise<{ ok: boolean; out: Uint8Array; err: string }> {
  const { execFile } = (await import(CHILD)) as { execFile: Exec };
  return new Promise((resolve) => {
    execFile("git", ["-C", folder, ...args], { encoding: "buffer", maxBuffer: 96 * 1024 * 1024 }, (e, out, err) =>
      resolve({ ok: e === null, out: out ?? new Uint8Array(), err: new TextDecoder().decode(err ?? new Uint8Array()).trim() }),
    );
  });
}

async function gitText(folder: string, args: string[]): Promise<string> {
  const r = await git(folder, args);
  if (!r.ok) throw new RrotorError("E_GIT", r.err.split("\n")[0] || "git failed");
  return new TextDecoder().decode(r.out);
}

/**
 * A program's folder at a commit, as rrotor deploys it: `{bundle, commit}`, a git bundle in base64 and the commit's
 * full SHA (Node only). The folder must be a git repo with the commit made, glyphh.json at its root.
 */
export async function bundleOf(folder: string, commit?: string): Promise<{ bundle: string; commit: string }> {
  const wanted = commit ?? "HEAD";
  const sha = (await gitText(folder, ["rev-parse", "--verify", `${wanted}^{commit}`])).trim();
  if (!SHA.test(sha)) throw new RrotorError("E_COMMIT", `${wanted} is not a commit in ${folder}.`);
  if (!(await git(folder, ["cat-file", "-e", `${sha}:glyphh.json`])).ok) {
    throw new RrotorError("E_MANIFEST", `The commit ${sha.slice(0, 12)} has no glyphh.json at the folder's root.`);
  }
  const onHead = (await git(folder, ["merge-base", "--is-ancestor", sha, "HEAD"])).ok;
  const made = await git(folder, ["bundle", "create", "-", onHead ? "HEAD" : "--all"]);
  if (!made.ok || made.out.length === 0) throw new RrotorError("E_GIT", made.err.split("\n")[0] || "git could not bundle the commit.");
  return { bundle: base64(made.out), commit: sha };
}

/**
 * A rrotor you host, by its address (`url`, else RROTOR_URL; none: ConfigError) and a token (a runtime key, or a
 * local one's token). Reads are sent again while it is unreachable for a moment; a write never is, but a cluster's
 * E_NO_HEAD and a 429 are waited out (the write was not made).
 */
export class Runtime {
  readonly url: string;
  readonly retryDeadline: number;
  readonly readYourWrites: boolean;
  #token: string | undefined;
  readonly #tokenFile: string | undefined;
  readonly #send: Transport;
  readonly #clock: { now(): number; sleep(seconds: number): Promise<void> };
  #seq = 0;
  #ada: Ada | undefined;

  constructor(options: RuntimeOptions = {}) {
    this.url = address("Runtime", options.url, RROTOR_URLS);
    this.#token = options.token ?? env("RROTOR_TOKEN");
    this.#tokenFile = options.tokenFile;
    this.#send = options.transport ?? fetchTransport;
    this.retryDeadline = options.retryDeadline ?? RETRY_DEADLINE;
    this.readYourWrites = options.readYourWrites ?? true;
    this.#clock = options.clock ?? realClock;
  }

  /**
   * The Ada models this rrotor keeps, through the `Ada` client: `models()`, `decide(model, data)`, and `model(name)`'s
   * `query`, `record` and `grade`, sent to this rrotor with its token. The same as `new Ada({ url, key })` of it.
   */
  get ada(): Ada {
    if (!this.#ada) {
      const send = this.#send;
      this.#ada = new Ada({
        url: this.url,
        key: "rrotor", // each request carries this rrotor's token, read as the Runtime reads it
        transport: async (method, url, headers, body) =>
          send(method, url, { ...headers, authorization: `Bearer ${await this.#tokenNow()}` }, body),
        retryDeadline: this.retryDeadline,
        readYourWrites: this.readYourWrites,
        clock: this.#clock,
      });
    }
    return this.#ada;
  }

  /** A cluster's highest `Rrotor-Cluster-Seq` answered (0: none, or a standalone rrotor). */
  get clusterSeq(): number {
    return this.#seq;
  }

  async #tokenNow(): Promise<string> {
    if (this.#token) return this.#token;
    try {
      const path = this.#tokenFile ?? `${((await import(OS)) as { homedir(): string }).homedir()}/.glyphh/rrotor/token`;
      const text = new TextDecoder().decode(await (await files()).readFile(path)).trim();
      if (text) this.#token = text;
    } catch {
      // no file: said below
    }
    if (!this.#token) {
      throw new RrotorError(
        "E_CONFIG",
        "A token is needed: pass `token`, or set RROTOR_TOKEN, to one of your rrotor's runtime keys (a local rrotor keeps its local token in ~/.glyphh/rrotor/token, read when it is there).",
      );
    }
    return this.#token;
  }

  /** One request to rrotor's API; a read is sent again while rrotor is unreachable and the deadline allows. */
  async request<T = unknown>(method: string, path: string, body?: unknown, raw?: string, headers: Record<string, string> = {}): Promise<T> {
    const content = raw ?? (body === undefined ? undefined : JSON.stringify(body));
    const deadline = this.#clock.now() + this.retryDeadline;
    for (let attempt = 0; ; attempt++) {
      try {
        return await this.#once<T>(method, path, content, raw === undefined, headers);
      } catch (e) {
        if (!(e instanceof AdaError) || !retryable(e, method === "GET")) throw e;
        const wait = e.retryAfter ?? Math.min(2, 0.25 * 2 ** attempt) * (0.5 + Math.random() / 2);
        if (this.#clock.now() + wait > deadline) throw e;
        await this.#clock.sleep(wait);
      }
    }
  }

  async #once<T>(method: string, path: string, content: string | undefined, json: boolean, extra: Record<string, string> = {}): Promise<T> {
    const headers: Record<string, string> = { authorization: `Bearer ${await this.#tokenNow()}`, accept: "application/json", ...extra };
    if (content !== undefined) headers["content-type"] = json ? "application/json" : "text/plain";
    if (this.readYourWrites && this.#seq) headers[MIN_SEQ] = String(this.#seq);
    let answer: Awaited<ReturnType<Transport>>;
    try {
      answer = await this.#send(method, `${this.url}${path}`, headers, content);
    } catch (e) {
      throw new RrotorError(
        "E_UNREACHABLE",
        `rrotor is not answering at ${this.url}: ${(e as Error).message}. Is it running, and is this its address?`,
      );
    }
    const got: Record<string, string> = {};
    for (const [k, v] of Object.entries(answer.headers ?? {})) got[k.toLowerCase()] = String(v);
    const seq = Number(got[CLUSTER_SEQ]);
    if (Number.isInteger(seq) && seq > this.#seq) this.#seq = seq;
    return runtimeParsed<T>(answer.status, answer.body, got);
  }

  // the runtime

  /** Its version, mode, sandbox layers, cluster, runs waiting for approval and how many programs. */
  health(): Promise<Data> {
    return this.request("GET", "/v1/health");
  }

  /**
   * What the rrotor answers at `GET /v1/licence`, never a key. A rrotor needs no licence and Glyphh issues none: with
   * no key it answers `state` none, and nothing is limited.
   */
  async licence(): Promise<Licence> {
    const got = await this.request<Licence & { licence?: Licence }>("GET", "/v1/licence");
    return got.licence && typeof got.licence === "object" ? got.licence : got;
  }

  /**
   * @deprecated A rrotor before 0.11.0's way to take a key over its API. rrotor 0.11.0 and later have no such route,
   * and a rrotor needs no licence: there is nothing to hand in.
   */
  setLicence(key: string): Promise<{ licence: LegacyLicence; kept: boolean }> {
    return this.request("PUT", "/v1/licence", undefined, key.trim());
  }

  /**
   * @deprecated What the rrotor answers at `GET /v1/visibility`: `private` or `public`, a setting of the sign-in
   * through Glyphh, which no longer runs. It decides nothing about who reaches a rrotor you host: its keys do.
   */
  async visibility(): Promise<Visibility> {
    return (await this.request<{ visibility: Visibility }>("GET", "/v1/visibility")).visibility;
  }

  /**
   * @deprecated `PUT /v1/visibility`. Glyphh's server kept the setting and no longer runs, so a rrotor refuses it:
   * E_LINK_OFFLINE (a local rrotor: E_NOT_SELF_HOSTED; not the admin: E_ADMIN).
   */
  async setVisibility(value: Visibility): Promise<Visibility> {
    if (!VISIBILITIES.includes(value)) {
      throw new RrotorError("E_BAD_REQUEST", `A rrotor's visibility is private or public, not ${JSON.stringify(value)}.`);
    }
    return (await this.request<{ visibility: Visibility }>("PUT", "/v1/visibility", { visibility: value })).visibility;
  }

  // programs

  /** Every program and CLI deployed here: its versions, the active one, its functions. */
  async programs(): Promise<Program[]> {
    return (await this.request<{ programs: Program[] }>("GET", "/v1/programs")).programs;
  }

  async program(name: string): Promise<Program> {
    const found = (await this.programs()).find((p) => p.name === name);
    if (!found) throw new ProgramMissingError("E_PROGRAM_MISSING", `No program ${name} is deployed here.`, 404, { program: name });
    return found;
  }

  /**
   * A program's (or a CLI's) next version, active at once: from a folder at a commit (`path`, HEAD by default: commit
   * first; Node only), from a GitHub repo (`repo` owner/name, `commit` the full SHA, `token` for a private one), or
   * from a git bundle's bytes and its commit. A refused manifest: ManifestError.
   */
  async deploy(what: Deploy): Promise<ProgramVersion> {
    let body: Data;
    if ("path" in what) body = await bundleOf(what.path, what.commit);
    else if ("repo" in what) {
      if (!SHA.test(what.commit)) throw new RrotorError("E_COMMIT", "A deploy from a repo names its commit: the full 40-character SHA.");
      body = { repo: what.repo, commit: what.commit, ...drop({ token: what.token }) };
    } else body = { bundle: base64(what.bundle), commit: what.commit };
    return this.request("POST", "/v1/programs/deploy", body);
  }

  /** Open a run of a program's function in the sandbox: its first Result. A failed run is a Result, never thrown. */
  call<T = unknown>(program: string, fn = "start", inputs: Data = {}, options: { version?: number; clearance?: number } = {}): Promise<Run<T>> {
    return this.request("POST", "/v1/runs", { program, function: fn, inputs, ...drop(options) });
  }

  /**
   * Answer a waiting run (MCP's program_continue): for needs_approval `{approved: true | false}`, only as the person
   * decided; for needs_input the value or choice. The next Result.
   */
  resume<T = unknown>(runId: string, answer: unknown): Promise<Run<T>> {
    return this.request("POST", `/v1/runs/${q(runId)}/continue`, { answer });
  }

  /** `resume(runId, {approved})`: the person's decision on a needs_approval run. */
  approve<T = unknown>(runId: string, approved = true): Promise<Run<T>> {
    return this.resume(runId, { approved });
  }

  /** Stop a run; its `end` runs; `cancelled`. */
  cancel<T = unknown>(runId: string): Promise<Run<T>> {
    return this.request("POST", `/v1/runs/${q(runId)}/cancel`, {});
  }

  /** A run's status, times and last Result. */
  run(runId: string): Promise<RunInfo> {
    return this.request("GET", `/v1/runs/${q(runId)}`);
  }

  /** A run's log lines (secret values masked). */
  async log(runId: string): Promise<unknown[]> {
    return (await this.request<{ lines: unknown[] }>("GET", `/v1/runs/${q(runId)}/log`)).lines;
  }

  /**
   * Wait for a run to end (done, failed, expired or cancelled): its last Result, as `call` answers one. A run waiting
   * for a person (needs_input, needs_approval) is waited on until it is answered (`resume`, `approve`) or expires.
   * Past `timeout` seconds (default 1200), RrotorError E_TIMEOUT (the run goes on: wait for it again by its id).
   */
  async wait<T = unknown>(run: string | Run<T> | RunInfo, options: { timeout?: number; poll?: number } = {}): Promise<Run<T>> {
    if (typeof run !== "string" && "data" in run && ENDED.includes(run.status)) return run;
    const runId = typeof run === "string" ? run : run.run_id;
    const timeout = options.timeout ?? RUN_TIMEOUT;
    const deadline = this.#clock.now() + timeout;
    for (let pause = 0.25; ; pause = Math.min(options.poll ?? POLL, pause * 2)) {
      const info = await this.run(runId);
      if (ENDED.includes(info.status)) {
        const last = info.result ?? {};
        const { run_id, program, version, function: fn, status, seconds } = info;
        return { run_id, program, version, function: fn, status, seconds, data: last.data as T, step: (last.step as string | null) ?? null, prompt: (last.prompt as string | null) ?? null };
      }
      if (this.#clock.now() + pause > deadline) {
        throw new RrotorError(
          "E_TIMEOUT",
          `The run ${runId} did not end within ${timeout} s (${info.status}); it goes on: wait for it again by its id.`,
          0,
          { run_id: runId, status: info.status },
        );
      }
      await this.#clock.sleep(pause);
    }
  }

  /** The runs waiting for the person's approval. */
  async approvals(): Promise<Approval[]> {
    return (await this.request<{ approvals: Approval[] }>("GET", "/v1/approvals")).approvals;
  }

  // secrets: names only, never a value back

  async secrets(program: string): Promise<Secret[]> {
    return (await this.request<{ secrets: Secret[] }>("GET", `/v1/programs/${q(program)}/secrets`)).secrets;
  }

  /** Keep a secret's value for a program, encrypted on the runtime; answers its name, never the value. */
  async setSecret(program: string, name: string, value: string): Promise<Secret> {
    if (typeof value !== "string") throw new RrotorError("E_BAD_REQUEST", "A secret's value is a string.");
    const got = await this.request<{ name?: string; set?: boolean }>("PUT", `/v1/programs/${q(program)}/secrets/${q(name)}`, { value });
    return { name: got.name ?? name, declared: true, set: got.set ?? true };
  }

  async deleteSecret(program: string, name: string): Promise<Secret> {
    const got = await this.request<{ name?: string; set?: boolean }>("DELETE", `/v1/programs/${q(program)}/secrets/${q(name)}`);
    return { name: got.name ?? name, declared: true, set: got.set ?? false };
  }

  // schedules

  async schedules(): Promise<Schedule[]> {
    return (await this.request<{ schedules: Schedule[] }>("GET", "/v1/schedules")).schedules;
  }

  /** Pause a schedule, kept across restarts and new versions. */
  pauseSchedule(program: string, name: string): Promise<Schedule> {
    return this.request("POST", `/v1/schedules/${q(program)}/${q(name)}/pause`, {});
  }

  resumeSchedule(program: string, name: string): Promise<Schedule> {
    return this.request("POST", `/v1/schedules/${q(program)}/${q(name)}/resume`, {});
  }

  // CLIs

  async clis(): Promise<Cli[]> {
    return (await this.request<{ clis: Cli[] }>("GET", "/v1/clis")).clis;
  }

  /**
   * One command of a CLI in the sandbox (MCP's cli_run): done with a CliOutput (a nonzero exit is still done), or
   * needs_approval when its arguments match an approval pattern (then `approve`). Not allowed: CliDeniedError.
   */
  runCli(cli: string, args: Array<string | number> = [], options: { stdin?: string; files?: Record<string, unknown> } = {}): Promise<Run<CliOutput | null>> {
    return this.request("POST", `/v1/clis/${q(cli)}/run`, { args: args.map(String), ...drop(options) });
  }

  // connections (rrotor 1.1.0): the outside tool servers a program calls with ctx.connection

  /** Each program's connections (or one program's): the kind, the server or app, the scope, whether it is ready. Never a secret. */
  async connections(program?: string): Promise<Connection[]> {
    const path = "/v1/connections" + (program === undefined ? "" : `?program=${q(program)}`);
    return (await this.request<{ connections: Connection[] }>("GET", path)).connections;
  }

  /**
   * One `tools/list` of a connection's server, each tool with `in_scope`: what the person picks the scope from. A
   * `kind` app one (Glyphh's, which no longer runs): RrotorError E_LICENSE_REQUIRED; a server that failed: E_CONNECTION.
   */
  testConnection(program: string, connection: string): Promise<ConnectionTest> {
    return this.request("POST", `/v1/programs/${q(program)}/connections/${q(connection)}/test`, {});
  }

  // triggers (rrotor 1.1.0): hooks and the dead letter

  /**
   * Post a hook to a function whose `on` has `{"hook": true}`. The event id (1 to 200 characters) runs it at most once:
   * sent again, `queued` is false. Its run gets `inputs = {event: {..., data}}`. A function that takes no hook:
   * E_HOOK_MISSING; a full queue: E_QUEUE_FULL (keep the event and send it again after its Retry-After).
   */
  hook(program: string, fn: string, eventId: string, data: unknown = {}): Promise<HookQueued> {
    if (typeof eventId !== "string" || eventId.length < 1 || eventId.length > 200) {
      return Promise.reject(new RrotorError("E_HOOK", "A hook's event id is 1 to 200 characters."));
    }
    return this.request("POST", `/v1/hooks/${q(program)}/${q(fn)}`, data ?? {}, undefined, { "rrotor-event-id": eventId });
  }

  /** The triggers' dead letter, newest first: events whose runs failed past their retries, or that their chain refused. */
  async dead(program?: string): Promise<DeadEvent[]> {
    const path = "/v1/dead" + (program === undefined ? "" : `?program=${q(program)}`);
    return (await this.request<{ dead: DeadEvent[] }>("GET", path)).dead;
  }

  /** A dead event run again from the queue as a fresh chain, attempts from 0: the admin's alone (else E_ADMIN). */
  replay(event: number | DeadEvent): Promise<DeadEvent> {
    const id = typeof event === "number" ? event : event.id;
    return this.request("POST", `/v1/dead/${id}/replay`, {});
  }

  /** The rrotor's log lines, the admin's alone: the daemon's lines, its runs' log lines and its audit events (`stream`:
   * daemon, run, audit), oldest first, each with its cursor `seq`. Narrowed by `program`, `run` (a run's id), `level`
   * (at least: debug, info, warning, error, critical; a run's and an audit's lines count as info), `origin` (the
   * initiator's id: who started the work), `stream`; `since` a cursor (the lines after it), `limit` the newest so many
   * (100; 1000 at most). With `follow`, it goes on, asking for the lines after the last (up to 1000 at a time, `limit`
   * being the first read's alone) and waiting `poll` seconds when none came, until you stop iterating (`break`).
   * rrotor 1.7.0 and later. No lines kept: E_LOGS_OFF; an ask it does not take: E_LOGS; not the admin: E_ADMIN. */
  async *logs(options: LogsOptions = {}): AsyncGenerator<LogLine, void, undefined> {
    const { follow = false, poll = LOGS_POLL, since, ...given } = options;
    let cursor = since;
    let filters: Omit<LogsOptions, "follow" | "poll" | "since"> = given;
    for (;;) {
      const asked = Object.entries({ ...filters, since: cursor }).filter(([, v]) => v !== undefined);
      const query = asked.map(([k, v]) => `${k}=${q(String(v))}`).join("&");
      const said = await this.request<{ lines: LogLine[]; next: number }>("GET", "/v1/logs" + (query ? `?${query}` : ""));
      yield* said.lines;
      if (!follow) return;
      // From here on every line after the cursor is wanted, not the newest few: a burst between two asks is read
      // whole, a thousand at a time, with no wait while they keep coming.
      cursor = said.next;
      filters = { ...given, limit: LOGS_MAX };
      if (said.lines.length === 0) await this.#clock.sleep(poll);
    }
  }
}

/** `Runtime` by the product's name: `new Rrotor({ url, token }).logs({ follow: true })`. */
export const Rrotor = Runtime;
export type Rrotor = Runtime;

/** Seconds `Runtime.logs({ follow: true })` waits before it asks again when no line came. */
export const LOGS_POLL = 1;

/** The most lines a rrotor answers at once (`GET /v1/logs`'s `limit`): what a follow asks for after its first read. */
export const LOGS_MAX = 1000;

/** One of a rrotor's log lines: `seq` its cursor, `stream` daemon, run or audit; the rest is the line's own. A daemon
 * line has `at`, `level`, `logger`, `message`; a run's line `at` and what the run logged; an audit event `kind` and
 * `actor`; one written while a run is handled carries `run_id`, `program` and `initiator`. */
export interface LogLine {
  seq: number;
  stream: "daemon" | "run" | "audit";
  at?: string;
  level?: string;
  logger?: string;
  message?: string;
  event?: string;
  kind?: string;
  actor?: Record<string, unknown>;
  run_id?: string;
  program?: string;
  initiator?: { type?: string; id?: string; [key: string]: unknown };
  [key: string]: unknown;
}

/** What `Runtime.logs` reads: the filters, the cursor to start after, and whether to follow. */
export interface LogsOptions {
  program?: string;
  run?: string;
  level?: "debug" | "info" | "warning" | "error" | "critical";
  origin?: string;
  stream?: "daemon" | "run" | "audit";
  since?: number;
  limit?: number;
  follow?: boolean;
  poll?: number;
}

// The person's own rrotor: where it is, its token, and the two calls this
// plugin makes to it (GET /v1/health, POST /v1/apps). No address is written
// in this code: it comes from RROTOR_URL in the environment, else from the
// file the rrotor skill's installer wrote (~/.glyphh/rrotor/url); with
// neither, nothing is called. Refusals come back in rrotor's own words.
import type { RrotorAddress, RrotorStatus } from '../../types'
import { firstLine, glyphhPath } from './home'
import type { Host } from './host'

/** The rrotor release this plugin was made against: what the rrotor skill's script installs (its PINNED_VERSION,
 *  which CI holds equal to this), and what /rrotor offers to update to. */
export const RROTOR_PINNED = '1.7.2'

/** What is said, and all that is done, while no address is set. */
export const HOW_TO_SET =
  "No rrotor address is set. Set RROTOR_URL to your rrotor's address and RROTOR_TOKEN to its token, " +
  'or ask Claude to "install rrotor": the installer writes the address to ~/.glyphh/rrotor/url and the token beside it.'

export const HOW_TO_TOKEN = 'No token to send: set RROTOR_TOKEN, or put the token in ~/.glyphh/rrotor/token.'

export class RrotorError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly status = 0,
  ) {
    super(message)
  }
}

/** A refusal as a person reads it. */
export const describe = (err: unknown): string => (err instanceof Error ? err.message : String(err))

/** Whether a running rrotor is older than the pinned release (a dev build's odd version counts as current). */
export function isBehind(version: string): boolean {
  if (!/^\d+\.\d+\.\d+$/.test(version)) return false
  const parts = (v: string) => v.split('.').map(n => Number.parseInt(n, 10))
  const have = parts(version)
  const want = parts(RROTOR_PINNED)
  for (let i = 0; i < 3; i++) {
    if (have[i]! < want[i]!) return true
    if (have[i]! > want[i]!) return false
  }
  return false
}

/** The rrotor's address and where it came from: RROTOR_URL, else the installer's file. Undefined with neither;
 *  an `E_ADDRESS` refusal for a value that is not http(s)://host[:port]. */
export async function rrotorAddress(gh: Host): Promise<RrotorAddress | undefined> {
  const set = (await gh.env.rrotorUrl().catch(() => undefined))?.trim()
  let found: RrotorAddress | undefined
  if (set) {
    found = { url: set, from: 'RROTOR_URL' }
  } else {
    const file = await glyphhPath(gh, 'rrotor/url')
    const kept = await firstLine(gh, file)
    if (file && kept) found = { url: kept, from: file }
  }
  if (!found) return undefined
  if (!/^https?:\/\/[^\s/]+\/*$/.test(found.url)) {
    throw new RrotorError('E_ADDRESS', `${found.from} is not a rrotor's address: ${found.url}. An address is http(s)://host[:port].`)
  }
  return { url: found.url.replace(/\/+$/, ''), from: found.from }
}

/** The rrotor's token: RROTOR_TOKEN, else the file beside the address. */
export async function rrotorToken(gh: Host): Promise<string | undefined> {
  const set = (await gh.env.rrotorToken().catch(() => undefined))?.trim()
  return set || firstLine(gh, await glyphhPath(gh, 'rrotor/token'))
}

/** One call to the rrotor at `at`, with the token: its JSON answer, or its refusal. */
async function call(gh: Host, at: RrotorAddress, method: string, path: string, body?: unknown): Promise<Record<string, unknown>> {
  const token = await rrotorToken(gh)
  if (!token) throw new RrotorError('E_NO_TOKEN', HOW_TO_TOKEN)
  let r
  try {
    r = await gh.http.fetch(`${at.url}${path}`, {
      method,
      headers: { Accept: 'application/json', 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new RrotorError('E_NETWORK', `rrotor is not answering at ${at.url} (${at.from}).`)
  }
  let parsed: unknown
  try {
    parsed = r.text.trim() ? JSON.parse(r.text) : {}
  } catch {
    throw new RrotorError('E_BAD_REPLY', `The answer from ${at.url} to ${method} ${path} is not JSON: is a rrotor there?`, r.status)
  }
  if (!r.ok) {
    const err = (parsed as { error?: { code?: unknown; message?: unknown } }).error
    throw new RrotorError(String(err?.code ?? `E_HTTP_${r.status}`), String(err?.message ?? `rrotor refused ${method} ${path} (HTTP ${r.status}).`), r.status)
  }
  return parsed as Record<string, unknown>
}

/** Where the rrotor stands: one GET /v1/health at its address; with no address set, nothing is called. */
export async function rrotorStatus(gh: Host): Promise<RrotorStatus> {
  let at: RrotorAddress | undefined
  try {
    at = await rrotorAddress(gh)
  } catch (err) {
    return { state: 'bad', why: describe(err) }
  }
  if (!at) return { state: 'unset' }
  try {
    const health = await call(gh, at, 'GET', '/v1/health')
    return { state: 'up', ...at, version: String(health.version ?? '') }
  } catch (err) {
    if (err instanceof RrotorError && err.code === 'E_NETWORK') return { state: 'down', ...at }
    return { state: 'refused', ...at, why: describe(err) }
  }
}

/** The status in one line, as /rrotor answers it. */
export function statusLine(s: RrotorStatus): string {
  switch (s.state) {
    case 'unset': return HOW_TO_SET
    case 'bad': return s.why
    case 'down': return `rrotor is not answering at ${s.url} (${s.from}).`
    case 'refused': return `rrotor at ${s.url} (${s.from}) did not take the call: ${s.why}`
    case 'up': return `rrotor ${s.version} at ${s.url} (${s.from}).${isBehind(s.version) ? ` Update to ${RROTOR_PINNED}: /rrotor update` : ''}`
  }
}

/** What `POST /v1/apps` takes: the app's files (text, or `{base64}` for a PDF or an image) and how it is listed;
 *  `type` one of page, dashboard, doc, diagram, deck, design (absent: the entry's own). */
export type AppPublish = {
  name: string
  title: string
  description: string
  type?: string
  roles: string[]
  files: Record<string, string | { base64: string }>
  entry: string
}

/** What rrotor answers: the version made, its type, whether it is served already, and where. */
export type AppPublished = { program: string; version: number; type?: string; state?: string; active?: boolean; url?: string }

export const publishApp = async (gh: Host, at: RrotorAddress, body: AppPublish): Promise<AppPublished> =>
  (await call(gh, at, 'POST', '/v1/apps', body)) as AppPublished

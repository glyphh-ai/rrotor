// What the rrotor code may do, handed to it by index.tsx. The engine's scan
// follows `$` only inside the file that received it, and reads state only
// through atoms declared beside the call; so every `$` call and atom lives in
// index.tsx, and the modules here work on this interface. (It also makes them
// plain to test.)
import type { HttpInit, HttpResponse, ProcessRunInit, ProcessRunResult } from 'claude-code'

import type { GlyphhNote, RrotorStatus } from '../../types'

/** One state value: read it, or change it from what it is. */
export type Value<T> = { get(): Promise<T>; set(fn: (v: T) => T): Promise<void> }

/** A variable of Claude Code's environment, as it stands now. */
type Variable = () => Promise<string | undefined>

export type Host = {
  /** HOME, GLYPHH_HOME (moves ~/.glyphh), RROTOR_URL (the rrotor's address) and RROTOR_TOKEN (its token). */
  env: { home: Variable; glyphhHome: Variable; rrotorUrl: Variable; rrotorToken: Variable }
  http: { fetch(url: string, init?: HttpInit): Promise<HttpResponse> }
  fs: {
    read(path: string): Promise<string>
    /** A binary file's bytes, as base64 (the engine's `{ as: 'bytes' }` read). */
    readBytes(path: string): Promise<string>
  }
  process: { run(argv: readonly string[], init?: ProcessRunInit): Promise<ProcessRunResult> }
  /** Opens the rrotor panel; false where no surface could place it. */
  openPanel(): Promise<boolean>
  pluginRoot: string
  state: {
    rrotor: Value<RrotorStatus | null>
    note: Value<GlyphhNote | null>
  }
}

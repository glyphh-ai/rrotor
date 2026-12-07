// A Host in memory: an environment, files in a map, the rrotor skill's script
// answered, and the fake rrotor for HTTP. What the rrotor code sees of the world.
import type { GlyphhNote, RrotorStatus } from '../types'
import type { Host, Value } from '../hooks/rrotor/host'
import { fakeRrotor } from './fake-rrotor'

export const HOME = '/home/t'
/** Where the tests' rrotor answers: an address of a test's own, never one the plugin could have guessed. */
export const ADDRESS = 'http://127.0.0.1:8123'
export const URL_FILE = `${HOME}/.glyphh/rrotor/url`
export const TOKEN_FILE = `${HOME}/.glyphh/rrotor/token`

function value<T>(initial: T): Value<T> {
  let v = initial
  return {
    get: async () => v,
    set: async fn => {
      v = fn(v)
    },
  }
}

const done = (stdout = '', exitCode = 0) => ({ exitCode, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false })

/** `env` is Claude Code's environment beside HOME; `files` what is on the disk; `address` where the fake rrotor is. */
export function fakeHost(opts: { env?: Record<string, string>; files?: Record<string, string>; address?: string } = {}) {
  const rrotor = fakeRrotor(opts.address ?? ADDRESS)
  const env: Record<string, string> = { HOME, ...opts.env }
  const files = new Map<string, string>(Object.entries(opts.files ?? {}))
  const ran: string[][] = []
  /** What `rrotor.sh update` prints; a test sets it. */
  const script = { stdout: '', exitCode: 0 }
  const read = async (p: string) => {
    const t = files.get(p)
    if (t === undefined) throw new Error(`ENOENT ${p}`)
    return t
  }
  const gh: Host = {
    env: {
      home: async () => env.HOME,
      glyphhHome: async () => env.GLYPHH_HOME,
      rrotorUrl: async () => env.RROTOR_URL,
      rrotorToken: async () => env.RROTOR_TOKEN,
    },
    http: { fetch: (url, init) => rrotor.fetch(url, init) },
    // A binary file is kept as its bytes' characters; the engine's `{ as: 'bytes' }` read answers base64.
    fs: { read, readBytes: async p => btoa(await read(p)) },
    process: {
      run: async argv => {
        ran.push([...argv])
        return done(script.stdout, script.exitCode)
      },
    },
    openPanel: async () => true,
    pluginRoot: '/mod',
    state: { rrotor: value<RrotorStatus | null>(null), note: value<GlyphhNote | null>(null) },
  }
  const note = async () => (await gh.state.note.get())?.text ?? ''
  return { gh, rrotor, s: rrotor.s, env, files, ran, script, note }
}

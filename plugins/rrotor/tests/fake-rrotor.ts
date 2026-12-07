// A fake rrotor in memory, at the one address a test gives it: GET /v1/health
// and POST /v1/apps, to the bearer it was made with. Every call anywhere is
// recorded; a call to any other address is refused as unreachable and kept in
// `strays`, so a test can say that nothing else was called.
import type { HttpInit, HttpResponse } from 'claude-code'

type Json = Record<string, unknown>
export type Call = { url: string; method: string; path: string; body: Json; bearer?: string }

export const TOKEN = 'rt-local-1'
const TYPES = ['page', 'dashboard', 'doc', 'diagram', 'deck', 'design']

const refuse = (status: number, code: string, message: string) => ({ status, body: { error: { code, message } } })

export function fakeRrotor(address: string) {
  const s = {
    calls: [] as Call[],
    strays: [] as string[],
    down: false,
    version: '1.5.0',
    /** A rrotor where a publish waits for its admin: the version is placed, not active. */
    reviews: false,
    published: [] as Json[],
  }

  function route(c: Call): { status: number; body: unknown } {
    if (c.bearer !== TOKEN) return refuse(401, 'E_AUTH', 'Send the local token: Authorization: Bearer <local token>.')
    if (c.method === 'GET' && c.path === '/v1/health') return { status: 200, body: { version: s.version, mode: 'local', link: { state: 'off' } } }
    if (c.method !== 'POST' || c.path !== '/v1/apps') return refuse(404, 'E_NOT_FOUND', 'Not Found')
    const name = String(c.body.name ?? '')
    if (!/^[a-z][a-z0-9_]{0,62}$/.test(name)) return refuse(400, 'E_MANIFEST', `${name || '(none)'} is not a program name: ^[a-z][a-z0-9_]{0,62}$.`)
    const type = String(c.body.type ?? 'page')
    if (!TYPES.includes(type)) return refuse(400, 'E_INPUTS', 'type is one of page, dashboard, doc, diagram, deck, design.')
    const version = s.published.filter(a => a.program === name).length + 1
    const made = { program: name, version, commit_sha: 'd'.repeat(40), deployed_at: '2026-12-06T12:00:00Z', type, active: !s.reviews, url: `${address}/apps/${name}/`, body: c.body }
    s.published.push(made)
    return { status: 201, body: made }
  }

  async function fetch(url: string, init: HttpInit = {}): Promise<HttpResponse> {
    const u = new URL(url)
    const raw = typeof init.body === 'string' ? init.body : init.body ? atob(init.body.base64) : ''
    const call: Call = { url, method: init.method ?? 'GET', path: u.pathname, body: raw ? (JSON.parse(raw) as Json) : {}, bearer: init.headers?.Authorization?.replace(/^Bearer /, '') }
    s.calls.push(call)
    if (u.origin !== address) {
      s.strays.push(url)
      throw new Error(`ECONNREFUSED ${url}`)
    }
    if (s.down) throw new Error('ECONNREFUSED')
    const r = route(call)
    return { status: r.status, ok: r.status < 300, headers: {}, text: JSON.stringify(r.body) }
  }

  return { s, fetch, address }
}

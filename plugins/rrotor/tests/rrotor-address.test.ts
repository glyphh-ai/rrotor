// Where the rrotor is: RROTOR_URL, else the installer's file; with neither,
// how to set it is said and nothing is called.
import { expect, test } from 'claude-code/testing'

import { look, runRrotorUpdate } from '../hooks/rrotor/actions'
import { glyphhCommand } from '../hooks/rrotor/command'
import * as R from '../hooks/rrotor/rrotor'
import { ADDRESS, HOME, TOKEN_FILE, URL_FILE, fakeHost } from './fake-host'
import { TOKEN } from './fake-rrotor'

test('no address set: /rrotor, publish and update each say how to set it, and nothing is called or run', async () => {
  const w = fakeHost({ files: { [TOKEN_FILE]: `${TOKEN}\n`, '/tmp/board.html': '<title>Board</title>' } })
  expect(await R.rrotorAddress(w.gh)).toBeUndefined()
  expect(await R.rrotorStatus(w.gh)).toEqual({ state: 'unset' })
  for (const args of ['', 'publish /tmp/board.html', 'update']) {
    expect((await glyphhCommand(w.gh, args)).text).toBe(R.HOW_TO_SET)
  }
  expect(R.HOW_TO_SET).toContain('RROTOR_URL')
  expect(R.HOW_TO_SET).toContain('~/.glyphh/rrotor/url')
  expect(await w.gh.state.rrotor.get()).toEqual({ state: 'unset' })
  expect(w.s.calls).toEqual([])
  expect(w.ran).toEqual([])
})

test('the address from RROTOR_URL, the token from RROTOR_TOKEN: health is asked there, with it', async () => {
  const at = 'https://rrotor.example.test'
  const w = fakeHost({ address: at, env: { RROTOR_URL: `${at}/`, RROTOR_TOKEN: TOKEN } })
  expect(await R.rrotorAddress(w.gh)).toEqual({ url: at, from: 'RROTOR_URL' })
  expect(await look(w.gh)).toEqual({ state: 'up', url: at, from: 'RROTOR_URL', version: '1.5.0' })
  expect(w.s.calls).toEqual([{ url: `${at}/v1/health`, method: 'GET', path: '/v1/health', body: {}, bearer: TOKEN }])
  expect((await glyphhCommand(w.gh, '')).text).toBe(`rrotor 1.5.0 at ${at} (RROTOR_URL). Update to ${R.RROTOR_PINNED}: /rrotor update`)
  expect(w.s.strays).toEqual([])
})

test("the address from the installer's file, the token from the file beside it", async () => {
  const w = fakeHost({ files: { [URL_FILE]: `${ADDRESS}\n`, [TOKEN_FILE]: `${TOKEN}\n` } })
  expect(await R.rrotorAddress(w.gh)).toEqual({ url: ADDRESS, from: URL_FILE })
  w.s.version = R.RROTOR_PINNED
  expect((await glyphhCommand(w.gh, '')).text).toBe(`rrotor ${R.RROTOR_PINNED} at ${ADDRESS} (${URL_FILE}).`)
  expect(w.s.calls.map(c => c.url)).toEqual([`${ADDRESS}/v1/health`])
  expect(w.s.calls[0]?.bearer).toBe(TOKEN)
})

test('RROTOR_URL comes before the file, and GLYPHH_HOME moves the file', async () => {
  const elsewhere = 'https://rrotor.example.test'
  const both = fakeHost({ env: { RROTOR_URL: elsewhere }, files: { [URL_FILE]: ADDRESS } })
  expect(await R.rrotorAddress(both.gh)).toEqual({ url: elsewhere, from: 'RROTOR_URL' })
  const moved = fakeHost({ env: { GLYPHH_HOME: '/srv/glyphh' }, files: { [URL_FILE]: 'http://127.0.0.1:1', '/srv/glyphh/rrotor/url': ADDRESS, '/srv/glyphh/rrotor/token': TOKEN } })
  expect(await R.rrotorAddress(moved.gh)).toEqual({ url: ADDRESS, from: '/srv/glyphh/rrotor/url' })
  expect(await R.rrotorToken(moved.gh)).toBe(TOKEN)
  expect((await look(moved.gh)).state).toBe('up')
})

test('a value that is not an address is said so, and nothing is called', async () => {
  const w = fakeHost({ env: { RROTOR_URL: 'rrotor.example.test/mcp' } })
  const why = "RROTOR_URL is not a rrotor's address: rrotor.example.test/mcp. An address is http(s)://host[:port]."
  expect(await R.rrotorStatus(w.gh)).toEqual({ state: 'bad', why })
  expect((await glyphhCommand(w.gh, 'publish /tmp/x.html')).text).toBe(why)
  expect((await glyphhCommand(w.gh, 'update')).text).toBe(why)
  expect(w.s.calls).toEqual([])
  expect(w.ran).toEqual([])
})

test('where it stands: not answering, no token, a wrong token, up; each in one line', async () => {
  const w = fakeHost({ env: { RROTOR_URL: ADDRESS } })
  expect(await R.rrotorStatus(w.gh)).toEqual({ state: 'refused', url: ADDRESS, from: 'RROTOR_URL', why: R.HOW_TO_TOKEN })
  expect(w.s.calls).toEqual([]) // no token, no call
  w.env.RROTOR_TOKEN = 'wrong'
  const refused = await R.rrotorStatus(w.gh)
  expect(R.statusLine(refused)).toBe(`rrotor at ${ADDRESS} (RROTOR_URL) did not take the call: Send the local token: Authorization: Bearer <local token>.`)
  w.env.RROTOR_TOKEN = TOKEN
  w.s.down = true
  expect(R.statusLine(await R.rrotorStatus(w.gh))).toBe(`rrotor is not answering at ${ADDRESS} (RROTOR_URL).`)
  w.s.down = false
  expect(await R.rrotorStatus(w.gh)).toEqual({ state: 'up', url: ADDRESS, from: 'RROTOR_URL', version: '1.5.0' })
})

test('behind the pinned release: only an older release is; a dev build is not', () => {
  expect(R.RROTOR_PINNED).toBe('1.7.2')
  expect(R.isBehind('1.7.1')).toBe(true)
  expect(R.isBehind('0.9.9')).toBe(true)
  expect(R.isBehind('1.7.2')).toBe(false)
  expect(R.isBehind('1.10.0')).toBe(false)
  expect(R.isBehind('0.0.0+dev')).toBe(false)
  expect(R.isBehind('')).toBe(false)
})

test("/rrotor update runs the rrotor skill's script and says its answer; a refusal is said as the script says it", async () => {
  const w = fakeHost({ files: { [URL_FILE]: ADDRESS, [TOKEN_FILE]: TOKEN } })
  w.script.stdout = `RROTOR_URL=${ADDRESS}\n{"ok": true, "from": "1.5.0", "to": "1.7.2"}\n`
  expect(await runRrotorUpdate(w.gh)).toEqual({ ok: true, text: 'rrotor updated from 1.5.0 to 1.7.2. Claude Code loads its tools again at /mcp or its next start.' })
  expect(w.ran).toEqual([['sh', '/mod/skills/rrotor/scripts/rrotor.sh', 'update']])
  w.script.stdout = '{"ok": false, "error": "No container runtime is running here."}\n'
  w.script.exitCode = 1
  expect((await glyphhCommand(w.gh, 'update')).text).toBe('rrotor was not updated: No container runtime is running here.')
  expect(w.s.calls).toEqual([])
})

test('anything else answers the usage', async () => {
  const w = fakeHost({ env: { RROTOR_URL: ADDRESS, RROTOR_TOKEN: TOKEN } })
  for (const args of ['signin', 'apps', 'link', 'host show', 'plan']) {
    expect((await glyphhCommand(w.gh, args)).text).toBe('Usage: /rrotor [publish <file> | update]')
  }
  expect(w.s.calls).toEqual([])
  expect(HOME).toBe('/home/t')
})

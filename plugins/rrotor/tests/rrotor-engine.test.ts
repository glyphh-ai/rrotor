// Through the engine: the /rrotor command and its panel on both surfaces,
// the fake rrotor answering $.http.fetch, files kept in memory.
import type { CommandRunInput, On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'

import { ADDRESS, HOME, TOKEN_FILE, URL_FILE } from './fake-host'
import { TOKEN, fakeRrotor } from './fake-rrotor'

const SURFACES = ['terminal', 'desktop'] as const
const HOW = /^No rrotor address is set\. Set RROTOR_URL to your rrotor's address/

function world(on: On, surface: 'terminal' | 'desktop', env: Record<string, string> = {}, address = ADDRESS) {
  const rrotor = fakeRrotor(address)
  const files = new Map<string, string>()
  mock.env(on, surface === 'terminal' ? { HOME, TERM_PROGRAM: 'ghostty', ...env } : { HOME, ...env })
  on('session.start', (_$, e) => ({ cwd: e.cwd }))
  const commands: string[] = []
  on('command.register', (_$, e) => (commands.push(e.name), { value: { command: e.name } }))
  const tools: string[] = []
  on('tool.register', (_$, e) => (tools.push(e.name), { value: { tool: `mcp__rrotor__${e.name}` } }))
  on('http.fetch', async (_$, e) => ({ value: await rrotor.fetch(e.url, e.init) }))
  on('fs.read', (_$, e) => {
    const t = files.get(e.path)
    if (t === undefined) throw new Error('ENOENT')
    return { value: t }
  })
  const ran: string[][] = []
  on('process.run', (_$, e) => {
    ran.push([...e.argv])
    // The rrotor skill's script: the pinned release pulled and run on the same volume.
    const from = rrotor.s.version
    rrotor.s.version = '1.7.2'
    const out = `RROTOR_URL=${address}\n${JSON.stringify({ ok: true, from, to: '1.7.2' })}\n`
    return { value: { exitCode: 0, stdout: out, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('session.surface', () => ({ value: surface }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  return { rrotor, s: rrotor.s, files, ran, commands, tools }
}

const pane = (surface: (typeof SURFACES)[number]) => ({
  plugin: 'rrotor',
  surface,
  component: 'Pane' as const,
  requestId: 'rrotor',
  props: { title: 'rrotor', isFocused: true, bodyColumns: 100, placement: 'dock' as const, scroll: { offset: 0, bodyRows: 28 }, view: {} },
  viewport: { columns: 100, rows: 30 },
})

const run = async ($: { command: { run(input: CommandRunInput): Promise<unknown> } }, args: string) =>
  (await $.command.run({ command: 'rrotor', args } as unknown as CommandRunInput)) as { text: string }

test('session start: /rrotor is registered, no tool is, and nothing is called', async ($, on) => {
  const w = world(on, 'desktop', { RROTOR_URL: ADDRESS, RROTOR_TOKEN: TOKEN })
  await $.session.start({ cwd: '/proj', surface: 'desktop', isInteractive: true })
  expect(w.commands).toEqual(['rrotor'])
  expect(w.tools).toEqual([])
  expect(w.s.calls).toEqual([])
  expect(w.ran).toEqual([])
})

for (const surface of SURFACES) {
  test(`${surface}: no address set: /rrotor and the panel say how to set it, and nothing is called`, async ($, on) => {
    const w = world(on, surface)
    w.files.set(TOKEN_FILE, TOKEN)
    const ui = await $.ui.mount(pane(surface))
    expect(await ui.find({ type: 'Text', text: /Not looked at yet/ })).toBeDefined()
    expect((await run($, '')).text).toMatch(HOW)
    expect(await ui.find({ type: 'Text', text: HOW })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'Address' })).toBeUndefined()
    await ui.press({ key: 'rrotor-refresh' })
    expect(await ui.find({ type: 'Text', text: HOW })).toBeDefined()
    expect((await run($, 'update')).text).toMatch(HOW)
    expect((await run($, 'publish /tmp/board.html')).text).toMatch(HOW)
    expect(w.s.calls).toEqual([])
    expect(w.ran).toEqual([])
  })

  test(`${surface}: the address from RROTOR_URL: the panel shows it, where it came from, that it answers, and its version`, async ($, on) => {
    const at = 'https://rrotor.example.test'
    const w = world(on, surface, { RROTOR_URL: at, RROTOR_TOKEN: TOKEN }, at)
    w.s.version = '1.7.2'
    expect((await run($, '')).text).toBe(`rrotor 1.7.2 at ${at} (RROTOR_URL).`)
    const ui = await $.ui.mount(pane(surface))
    expect(await ui.find({ type: 'Text', text: at })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'RROTOR_URL' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'Answering · rrotor 1.7.2' })).toBeDefined()
    expect(await ui.find({ type: 'Button', key: 'rrotor-update' })).toBeUndefined()
    expect(w.s.calls.map(c => c.url)).toEqual([`${at}/v1/health`])

    w.s.down = true
    await ui.press({ key: 'rrotor-refresh' })
    expect(await ui.find({ type: 'Text', text: 'Not answering' })).toBeDefined()
    expect(w.s.strays).toEqual([])
  })

  test(`${surface}: the address from the installer's file; an older rrotor says "Update to 1.7.2" and update runs the skill's script`, async ($, on) => {
    const w = world(on, surface)
    w.files.set(URL_FILE, `${ADDRESS}\n`)
    w.files.set(TOKEN_FILE, `${TOKEN}\n`)
    expect((await run($, '')).text).toBe(`rrotor 1.5.0 at ${ADDRESS} (${URL_FILE}). Update to 1.7.2: /rrotor update`)
    const ui = await $.ui.mount(pane(surface))
    expect(await ui.find({ type: 'Text', text: ADDRESS })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: URL_FILE })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'Update to 1.7.2' })).toBeDefined()
    await ui.press({ key: 'rrotor-update' })
    expect(w.ran).toHaveLength(1)
    expect(w.ran[0]?.[0]).toBe('sh')
    expect(String(w.ran[0]?.[1])).toEndWith('/skills/rrotor/scripts/rrotor.sh')
    expect(w.ran[0]?.[2]).toBe('update')
    expect(await ui.find({ type: 'Text', text: 'rrotor updated from 1.5.0 to 1.7.2. Claude Code loads its tools again at /mcp or its next start.' })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'Answering · rrotor 1.7.2' })).toBeDefined()
    expect(await ui.find({ type: 'Button', key: 'rrotor-update' })).toBeUndefined()

    // /rrotor update: the same script, answered in a line.
    expect((await run($, 'update')).text).toBe('rrotor updated from 1.7.2 to 1.7.2. Claude Code loads its tools again at /mcp or its next start.')
    expect(w.ran).toHaveLength(2)
  })

  test(`${surface}: /rrotor publish sends the file to the rrotor at its address, and the panel keeps the reply`, async ($, on) => {
    const w = world(on, surface)
    w.files.set(URL_FILE, ADDRESS)
    w.files.set(TOKEN_FILE, TOKEN)
    w.files.set('/tmp/board.html', '<title>Deploy board</title>')
    const said = `Published Deploy board (page) as deploy_board v1 to your rrotor at ${ADDRESS}. It is served now. Open: ${ADDRESS}/apps/deploy_board/`
    expect((await run($, 'publish /tmp/board.html')).text).toBe(said)
    expect(w.s.calls.map(c => `${c.method} ${c.url}`)).toEqual([`POST ${ADDRESS}/v1/apps`])
    expect(w.s.published).toHaveLength(1)
    const ui = await $.ui.mount(pane(surface))
    expect(await ui.find({ type: 'Text', text: said })).toBeDefined()
    expect((await run($, 'nonsense')).text).toBe('Usage: /rrotor [publish <file> | update]')
  })
}

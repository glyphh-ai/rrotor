// /rrotor publish <file>: one file to the person's rrotor, at the address
// they gave, as an app.
import { expect, test } from 'claude-code/testing'

import { glyphhCommand } from '../hooks/rrotor/command'
import * as P from '../hooks/rrotor/publish'
import { ADDRESS, TOKEN_FILE, URL_FILE, fakeHost } from './fake-host'
import { TOKEN } from './fake-rrotor'

const PAGE = '<html><head><title>Deploy board</title></head><body><p>hi</p></body></html>'

/** A rrotor at the installer's address, with files to publish. */
const world = (files: Record<string, string> = {}) => fakeHost({ files: { [URL_FILE]: `${ADDRESS}\n`, [TOKEN_FILE]: `${TOKEN}\n`, ...files } })
const published = (w: ReturnType<typeof fakeHost>, n: number) => w.s.published[n]!.body as Record<string, unknown>

test('publish: the command words, a path then --key value pairs, quotes kept', () => {
  expect(P.parsePublish('/tmp/x/board.html --name deploy_board --title "Deploy board" --type Dashboard --roles sre,Admin')).toEqual({
    path: '/tmp/x/board.html',
    name: 'deploy_board',
    title: 'Deploy board',
    type: 'dashboard',
    roles: ['sre', 'admin'],
  })
  expect(P.parsePublish("notes.md --description='A note' --title").description).toBe('A note')
  expect(P.parsePublish('')).toEqual({ roles: [] })
})

test("publish: the name is a program's: lower case, digits and underscores, a letter first", () => {
  expect(P.slug('Deploy board')).toBe('deploy_board')
  expect(P.slug('Q3-review.PDF')).toBe('q3_review')
  expect(P.slug('2026 plan.md')).toBe('app_2026_plan')
  expect(P.slug('!!!')).toBe('app')
  expect(P.slug('x'.repeat(80))).toHaveLength(63)
})

test('publish: a page goes to the rrotor at the address given, and the reply says where, the type and that it is served', async () => {
  const w = world({ '/tmp/board.html': PAGE })
  const r = await glyphhCommand(w.gh, 'publish /tmp/board.html --description "Last week" --roles sre')
  expect(r.text).toBe(`Published Deploy board (page) as deploy_board v1 to your rrotor at ${ADDRESS}. It is served now. Open: ${ADDRESS}/apps/deploy_board/`)
  expect(w.s.calls).toHaveLength(1)
  expect(w.s.calls[0]).toMatchObject({ url: `${ADDRESS}/v1/apps`, method: 'POST', bearer: TOKEN })
  expect(w.s.strays).toEqual([])
  expect(w.s.published[0]).toMatchObject({ program: 'deploy_board', body: { name: 'deploy_board', title: 'Deploy board', description: 'Last week', type: 'page', roles: ['sre'], entry: 'index.html' } })
  expect((published(w, 0).files as Record<string, string>)['index.html']).toContain('<p>hi</p>')
  expect(await w.gh.state.note.get()).toEqual({ text: r.text, isError: false, link: `${ADDRESS}/apps/deploy_board/` })
})

test('publish: with RROTOR_URL set the file goes there, not to the address in the file', async () => {
  const at = 'https://rrotor.example.test'
  const w = fakeHost({ address: at, env: { RROTOR_URL: at, RROTOR_TOKEN: TOKEN }, files: { [URL_FILE]: ADDRESS, '/tmp/notes.md': '# Release notes\n\nAll good.' } })
  const r = await glyphhCommand(w.gh, 'publish /tmp/notes.md --name notes')
  expect(r.text).toBe(`Published Release notes (doc) as notes v1 to your rrotor at ${at}. It is served now. Open: ${at}/apps/notes/`)
  expect(w.s.calls.map(c => c.url)).toEqual([`${at}/v1/apps`])
  expect(w.s.published[0]).toMatchObject({ body: { entry: 'index.md', type: 'doc', description: 'Published from Claude Code: notes.md.' } })
})

test("publish: where the rrotor's admin reviews it, the reply says it waits for that admin", async () => {
  const w = world({ '/tmp/board.html': PAGE })
  w.s.reviews = true
  const r = await glyphhCommand(w.gh, 'publish /tmp/board.html')
  expect(r.text).toBe(`Published Deploy board (page) as deploy_board v1 to your rrotor at ${ADDRESS}. It waits for this rrotor's admin to approve it. Open: ${ADDRESS}/apps/deploy_board/`)
})

test("publish: the type by the file's extension, or as --type says it; dashboard and deck are never inferred", async () => {
  const w = world({
    '/tmp/board.html': '<title>Deploy failures</title>',
    '/tmp/Chart.tsx': 'export default function Chart() { return <div /> }',
    '/tmp/flow.mmd': 'graph TD; a-->b',
    '/tmp/logo.svg': '<svg xmlns="http://www.w3.org/2000/svg"/>',
  })
  expect((await glyphhCommand(w.gh, 'publish /tmp/board.html --type dashboard')).text).toStartWith('Published Deploy failures (dashboard) as deploy_failures v1')
  expect(published(w, 0)).toMatchObject({ type: 'dashboard', entry: 'index.html' })
  expect((await glyphhCommand(w.gh, 'publish /tmp/Chart.tsx')).text).toStartWith('Published chart (page) as chart v1')
  expect(published(w, 1)).toMatchObject({ type: 'page', entry: 'index.tsx', files: { 'index.tsx': 'export default function Chart() { return <div /> }' } })
  expect((await glyphhCommand(w.gh, 'publish /tmp/flow.mmd --title "Sign-in flow"')).text).toStartWith('Published Sign-in flow (diagram) as sign_in_flow v1')
  expect(published(w, 2)).toMatchObject({ type: 'diagram', entry: 'index.mmd' })
  expect((await glyphhCommand(w.gh, 'publish /tmp/logo.svg')).text).toStartWith('Published logo (diagram) as logo v1')
  expect(published(w, 3)).toMatchObject({ type: 'diagram', entry: 'index.svg' })
})

test('publish: a PDF or an image goes as base64; a deck says so with --type', async () => {
  const w = world({ '/tmp/Q3 review.pdf': '%PDF-1.4 \u0000\u0001 binary', '/tmp/home.png': '\u0089PNG\r\n', '/tmp/notes.pdf': '%PDF-1.7' })
  expect((await glyphhCommand(w.gh, 'publish "/tmp/Q3 review.pdf" --type deck --title "Q3 review"')).text).toStartWith('Published Q3 review (deck) as q3_review v1')
  expect(published(w, 0)).toMatchObject({ type: 'deck', entry: 'index.pdf', files: { 'index.pdf': { base64: btoa('%PDF-1.4 \u0000\u0001 binary') } } })
  expect((await glyphhCommand(w.gh, 'publish /tmp/home.png')).text).toStartWith('Published home (design) as home v1')
  expect(published(w, 1)).toMatchObject({ type: 'design', entry: 'index.png', files: { 'index.png': { base64: btoa('\u0089PNG\r\n') } } })
  expect((await glyphhCommand(w.gh, 'publish /tmp/notes.pdf')).text).toStartWith('Published notes (doc) as notes v1')
})

test('publish: no file, not an entry, a type outside the six, unreadable, no token, rrotor down, and rrotor refusing, each said plainly', async () => {
  const w = world({ '/tmp/board.html': PAGE })
  expect((await glyphhCommand(w.gh, 'publish')).text).toStartWith('Which file? Name what Claude wrote')
  expect((await glyphhCommand(w.gh, 'publish /tmp/x.py')).text).toStartWith('/tmp/x.py: entry is a page (.html, .jsx, .tsx), a document (.md, .pdf), a diagram (.mmd, .svg) or an image.')
  expect((await glyphhCommand(w.gh, 'publish /tmp/board.html --type slides')).text).toStartWith('slides is not a type: page, dashboard, doc, diagram, deck or design.')
  expect((await glyphhCommand(w.gh, 'publish /tmp/missing.html')).text).toBe('Cannot read /tmp/missing.html.')
  expect((await glyphhCommand(w.gh, 'publish /tmp/missing.pdf')).text).toBe('Cannot read /tmp/missing.pdf.')
  expect(w.s.calls).toEqual([])

  w.s.down = true
  expect((await glyphhCommand(w.gh, 'publish /tmp/board.html')).text).toBe(`rrotor is not answering at ${ADDRESS} (${URL_FILE}).`)
  expect(await w.gh.state.note.get()).toMatchObject({ isError: true })
  w.s.down = false
  expect((await glyphhCommand(w.gh, 'publish /tmp/board.html --name Bad-Name')).text).toBe('Bad-Name is not a program name: ^[a-z][a-z0-9_]{0,62}$.')
  w.files.set(TOKEN_FILE, 'wrong')
  expect((await glyphhCommand(w.gh, 'publish /tmp/board.html')).text).toBe('Send the local token: Authorization: Bearer <local token>.')
  w.files.delete(TOKEN_FILE)
  expect((await glyphhCommand(w.gh, 'publish /tmp/board.html')).text).toBe('No token to send: set RROTOR_TOKEN, or put the token in ~/.glyphh/rrotor/token.')
  expect(w.s.published).toEqual([])
})

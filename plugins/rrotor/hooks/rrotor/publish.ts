// /rrotor publish <file> [--name n] [--title t] [--description d] [--type t] [--roles a,b]: one file from this
// machine (what Claude made: a page, a document, a diagram, a PDF, an image) published to the person's rrotor as
// an app. The rrotor's own admin reviews it where that rrotor reviews such a change; rrotor's answer says whether
// the version is served already.
import { say } from './actions'
import type { Host } from './host'
import { HOW_TO_SET, describe, publishApp, rrotorAddress, type AppPublish } from './rrotor'

/** The six types an app is listed under. */
export const TYPES = ['page', 'dashboard', 'doc', 'diagram', 'deck', 'design']

type PublishArgs = { path?: string; name?: string; title?: string; description?: string; type?: string; roles: string[] }

/** The command's words: a path, then `--key value` pairs, quotes kept together. */
export function parsePublish(args: string): PublishArgs {
  const unquote = (w: string) => w.replace(/^(["'])(.*)\1$/, '$2')
  const words = args.match(/--\w+=(?:"[^"]*"|'[^']*')|"[^"]*"|'[^']*'|\S+/g)?.map(unquote) ?? []
  const out: PublishArgs = { roles: [] }
  for (let i = 0; i < words.length; i++) {
    const w = words[i]!
    const m = w.match(/^--(name|title|description|type|roles)(?:=(.*))?$/)
    if (!m) {
      if (!out.path) out.path = w
      continue
    }
    const value = m[2] !== undefined ? unquote(m[2]) : (words[++i] ?? '')
    if (m[1] === 'roles') out.roles = value.split(',').map(r => r.trim().toLowerCase()).filter(Boolean)
    else if (m[1] === 'type') out.type = value.trim().toLowerCase()
    else out[m[1] as 'name' | 'title' | 'description'] = value
  }
  return out
}

/** What rrotor takes as an entry, by extension: the type it implies when none is given, and which go as bytes
 *  (base64). */
export const ENTRIES: Record<string, { type: string; binary?: boolean }> = {
  html: { type: 'page' },
  htm: { type: 'page' },
  jsx: { type: 'page' },
  tsx: { type: 'page' },
  md: { type: 'doc' },
  pdf: { type: 'doc', binary: true },
  mmd: { type: 'diagram' },
  mermaid: { type: 'diagram' },
  svg: { type: 'diagram' },
  png: { type: 'design', binary: true },
  jpg: { type: 'design', binary: true },
  jpeg: { type: 'design', binary: true },
  webp: { type: 'design', binary: true },
  gif: { type: 'design', binary: true },
}

/** rrotor's refusal of any other entry, said before rrotor is called. */
export const NOT_AN_ENTRY = 'entry is a page (.html, .jsx, .tsx), a document (.md, .pdf), a diagram (.mmd, .svg) or an image'

export const USAGE_PUBLISH =
  'Usage: /rrotor publish <file> [--name deploy_failures] [--title "Deploy failures"] [--description "..."] [--type dashboard] [--roles sre,admin]'

const EXT = new RegExp(`\\.(${Object.keys(ENTRIES).join('|')})$`, 'i')

/** The name from the file or the title, as rrotor takes a program's: lower case, digits and underscores, a letter
 *  first, 63 at most. */
export function slug(text: string): string {
  const words = text.toLowerCase().replace(EXT, '').replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '')
  return (/^[a-z]/.test(words) ? words : `app_${words}`).slice(0, 63).replace(/_+$/, '') || 'page'
}

/** One file from this machine to the person's rrotor, as an app. */
export async function publishFromCommand(gh: Host, args: string): Promise<string> {
  const given = parsePublish(args)
  if (!given.path) return `Which file? Name what Claude wrote: a page, a document, a diagram or an image.\n${USAGE_PUBLISH}`
  const file = given.path.split('/').pop() ?? given.path
  const ext = file.match(EXT)?.[1]?.toLowerCase() ?? ''
  const kind = ENTRIES[ext]
  if (!kind) return `${given.path}: ${NOT_AN_ENTRY}.\n${USAGE_PUBLISH}`
  if (given.type && !TYPES.includes(given.type)) return `${given.type} is not a type: page, dashboard, doc, diagram, deck or design.\n${USAGE_PUBLISH}`
  let at
  try {
    at = await rrotorAddress(gh)
  } catch (err) {
    return describe(err)
  }
  if (!at) return HOW_TO_SET
  let text = ''
  let base64 = ''
  try {
    if (kind.binary) base64 = await gh.fs.readBytes(given.path)
    else text = await gh.fs.read(given.path)
  } catch {
    return `Cannot read ${given.path}.`
  }
  const entry = `index.${ext}`
  const type = given.type || kind.type
  const title = given.title?.trim() || text.match(/<title>([^<]+)<\/title>/i)?.[1]?.trim() || text.match(/^#\s+(.+)$/m)?.[1]?.trim() || slug(file)
  const body: AppPublish = {
    name: given.name?.trim() || slug(title),
    title,
    description: given.description?.trim() || `Published from Claude Code: ${file}.`,
    type,
    roles: given.roles,
    files: { [entry]: kind.binary ? { base64 } : text },
    entry,
  }
  try {
    const made = await publishApp(gh, at, body)
    const served = made.active ? 'It is served now.' : "It waits for this rrotor's admin to approve it."
    const where = made.url ? ` Open: ${made.url}` : ''
    const line = `Published ${body.title} (${made.type ?? type}) as ${made.program} v${made.version} to your rrotor at ${at.url}. ${served}${where}`
    await say(gh, line, false, made.url)
    return line
  } catch (err) {
    const why = describe(err)
    await say(gh, why, true)
    return why
  }
}

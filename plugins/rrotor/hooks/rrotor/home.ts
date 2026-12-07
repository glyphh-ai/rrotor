// ~/.glyphh: the files this machine keeps (GLYPHH_HOME moves it).
import type { Host } from './host'

/** GLYPHH_HOME, else `~/.glyphh`, absolute; undefined where neither it nor HOME is known. */
export async function glyphhDir(gh: Host): Promise<string | undefined> {
  const moved = (await gh.env.glyphhHome().catch(() => undefined))?.trim()
  if (moved) return moved.replace(/\/+$/, '')
  const home = await gh.env.home().catch(() => undefined)
  return home ? `${home.replace(/\/+$/, '')}/.glyphh` : undefined
}

export async function glyphhPath(gh: Host, name: string): Promise<string | undefined> {
  const dir = await glyphhDir(gh)
  return dir ? `${dir}/${name}` : undefined
}

/** A file's first line, trimmed; undefined when the file is missing or empty. */
export async function firstLine(gh: Host, path: string | undefined): Promise<string | undefined> {
  if (!path) return undefined
  const text = await gh.fs.read(path).catch(() => '')
  return String(text).split('\n')[0]?.trim() || undefined
}

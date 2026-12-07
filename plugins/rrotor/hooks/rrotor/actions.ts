// What /rrotor and its panel do: look at the rrotor again, and update the one on this machine.
import type { GlyphhNote, RrotorStatus } from '../../types'
import type { Host } from './host'
import { HOW_TO_SET, describe, rrotorAddress, rrotorStatus } from './rrotor'

/** The panel's last word. */
export const say = (gh: Host, text: string, isError = false, link?: string) =>
  gh.state.note.set((): GlyphhNote => (link ? { text, isError, link } : { text, isError }))

/** Looks at the rrotor (one GET /v1/health, or nothing with no address set) and keeps what it found for the panel. */
export async function look(gh: Host): Promise<RrotorStatus> {
  const found = await rrotorStatus(gh)
  await gh.state.rrotor.set(() => found)
  return found
}

const UPDATE_WAIT_MS = 10 * 60 * 1000 // a pull of the image over a slow line

/** The rrotor skill's script pulls the release this plugin pins and makes the container on this machine again on
 *  its volume; its one JSON line, in words. With no address set the script is not run. */
export async function runRrotorUpdate(gh: Host): Promise<{ ok: boolean; text: string }> {
  try {
    if (!(await rrotorAddress(gh))) return { ok: false, text: HOW_TO_SET }
  } catch (err) {
    return { ok: false, text: describe(err) }
  }
  const script = `${gh.pluginRoot}/skills/rrotor/scripts/rrotor.sh`
  const r = await gh.process.run(['sh', script, 'update'], { timeoutMs: UPDATE_WAIT_MS })
  let out: Record<string, unknown> = {}
  try {
    out = JSON.parse(r.stdout.trim().split('\n').pop() ?? '{}') as Record<string, unknown>
  } catch {
    out = {}
  }
  if (r.exitCode !== 0 || out.ok !== true) {
    return { ok: false, text: `rrotor was not updated: ${String(out.error ?? r.stdout.trim()).slice(0, 300) || `the script exited ${r.exitCode}`}` }
  }
  const from = out.from ? ` from ${String(out.from)}` : ''
  return { ok: true, text: `rrotor updated${from} to ${String(out.to ?? '')}. Claude Code loads its tools again at /mcp or its next start.` }
}

/** The panel's update: the script's answer becomes the panel's word, and the rrotor is looked at again. */
export async function updateRrotor(gh: Host) {
  const done = await runRrotorUpdate(gh)
  await say(gh, done.text, !done.ok)
  await look(gh)
}

/** The panel's Refresh: the last word cleared, the rrotor looked at again. */
export async function refresh(gh: Host) {
  await gh.state.note.set(() => null)
  await look(gh)
}

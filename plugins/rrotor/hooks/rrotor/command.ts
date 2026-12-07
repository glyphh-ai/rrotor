// /rrotor: where the person's rrotor is, whether it answers and its version, in the panel and in one line.
// /rrotor publish <file>: a file published to it as an app. /rrotor update: the rrotor on this machine moved to
// the release this plugin pins.
import { look, runRrotorUpdate } from './actions'
import type { Host } from './host'
import { publishFromCommand } from './publish'
import { statusLine } from './rrotor'

export const USAGE = 'Usage: /rrotor [publish <file> | update]'

export async function glyphhCommand(gh: Host, args: string): Promise<{ text: string }> {
  const arg = args.trim()
  if (/^publish(\s|$)/i.test(arg)) return { text: await publishFromCommand(gh, arg.replace(/^publish\s*/i, '')) }
  if (arg.toLowerCase() === 'update') return { text: (await runRrotorUpdate(gh)).text }
  if (arg) return { text: USAGE }
  const text = statusLine(await look(gh))
  const placed = await gh.openPanel()
  return { text: placed ? text : `${text}\n(The panel could not be placed here.)` }
}

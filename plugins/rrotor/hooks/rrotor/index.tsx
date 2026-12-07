// The person's rrotor, wired to the engine: the one file that holds `$` and
// the state atoms (the engine's scan reads them only here), handing the rest
// of hooks/rrotor a Host. Hooks: the /rrotor command and its panel. Nothing
// is called at session start.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, On } from 'claude-code'

import type { GlyphhNote, RrotorStatus } from '../../types'
import { glyphhCommand } from './command'
import type { Host } from './host'
import { Panel } from './panel'
import type { Ui } from './ui'

const rrotor = atom({ plugin: 'rrotor', key: 'rrotor' } as const, null as RrotorStatus | null)
const note = atom({ plugin: 'rrotor', key: 'note' } as const, null as GlyphhNote | null)

function host($: EngineInterface): Host {
  return {
    env: {
      home: () => $.env.get('HOME'),
      glyphhHome: () => $.env.get('GLYPHH_HOME'),
      rrotorUrl: () => $.env.get('RROTOR_URL'),
      rrotorToken: () => $.env.get('RROTOR_TOKEN'),
    },
    http: { fetch: (url, init) => $.http.fetch(url, init) },
    fs: {
      read: async path => String(await $.fs.read(path)),
      readBytes: async path => (await $.fs.read(path, { as: 'bytes' })).base64,
    },
    process: { run: (argv, init) => $.process.run(argv, init) },
    openPanel: async () => (await $.ui.open({ id: 'rrotor', title: 'rrotor' })).isPlaced,
    pluginRoot: $.plugin.root,
    state: {
      rrotor: { get: () => read($, rrotor), set: async fn => void (await update($, rrotor, fn)) },
      note: { get: () => read($, note), set: async fn => void (await update($, note, fn)) },
    },
  }
}

const DESCRIPTION = 'Your rrotor (its address, whether it answers, its version), publish a file to it, update it'

export function registerRrotor(on: On) {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await $.command.register({ name: 'rrotor', description: DESCRIPTION, argumentHint: '[publish <file> | update]' })
    return started
  })

  on('command.run', { command: 'rrotor' }, ($, e) => glyphhCommand(host($), e.args))

  on('ui.render', { component: 'Pane', requestId: 'rrotor' }, async ($, e) => {
    if (e.surface === 'mobile') {
      const { Text } = $.ui.resolve(e as typeof e & { surface: 'mobile' })
      return <Text dimColor>rrotor's panel draws on the desktop or in a terminal.</Text>
    }
    const ui: Ui = $.ui.resolve(e as typeof e & { surface: 'desktop' })
    return Panel({ ui, surface: e.surface }, host($), await read($, rrotor), await read($, note))
  })
}

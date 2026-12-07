// The rrotor panel: the person's rrotor. Its address and where the address
// came from (or how to set one), whether it answers and its version, "update
// to <pinned>" when it is older than the release this plugin pins, and the
// last word (what a command did, or why not).
import type { GlyphhNote, RrotorStatus } from '../../types'
import { refresh, updateRrotor } from './actions'
import type { Host } from './host'
import { HOW_TO_SET, RROTOR_PINNED, isBehind } from './rrotor'
import { kit, linkOrText, type Ctx, type RowProps } from './ui'

/** The row that says where the rrotor stands. */
function standing(gh: Host, s: Exclude<RrotorStatus, { state: 'unset' | 'bad' }>): RowProps {
  if (s.state === 'down') return { key: 'rrotor-row', primary: 'Not answering', tone: 'error' }
  if (s.state === 'refused') return { key: 'rrotor-row', primary: s.why, tone: 'warning' }
  const behind = isBehind(s.version)
  return {
    key: 'rrotor-row',
    primary: `Answering · rrotor ${s.version}`,
    tone: 'success',
    chip: behind ? { text: `Update to ${RROTOR_PINNED}`, tone: 'warning' } : undefined,
    actions: behind ? [{ key: 'rrotor-update', label: 'update', onPress: () => updateRrotor(gh) }] : [],
  }
}

export function Panel(ctx: Ctx, gh: Host, s: RrotorStatus | null, said: GlyphhNote | null) {
  const { Box, Text } = ctx.ui
  const k = kit(ctx)
  return (
    <Box flexDirection="column" gap="md" paddingX={1} paddingY="xs">
      {k.Head('rrotor', 'The rrotor you host: where it is, whether it answers, and its version.')}
      {said && k.Note('note', said.text, said.isError ? 'error' : 'success', said.link ? linkOrText(ctx.ui, 'note-link', said.link) : null)}
      {s === null && <Text key="rrotor-unseen" size="footnote" dimColor>Not looked at yet: press Refresh, or run /rrotor.</Text>}
      {s?.state === 'unset' && k.Note('rrotor-unset', HOW_TO_SET, 'warning')}
      {s?.state === 'bad' && k.Note('rrotor-bad', s.why, 'error')}
      {s && s.state !== 'unset' && s.state !== 'bad' && (
        <Box flexDirection="column" gap="xs">
          {k.Field('rrotor-url', 'Address', s.url)}
          {k.Field('rrotor-from', 'From', s.from)}
          {k.Row(standing(gh, s))}
        </Box>
      )}
      {k.Buttons([{ key: 'rrotor-refresh', label: 'Refresh', onPress: () => refresh(gh) }])}
    </Box>
  )
}

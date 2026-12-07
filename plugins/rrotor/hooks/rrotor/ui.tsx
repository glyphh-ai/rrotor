// The panel's kit: the few shapes the panel is built from, so it sits in
// Claude's own look (its type scale, its theme colours, its buttons). The
// panel composes Head, Field, Row, Note and Buttons; nothing else draws text
// of its own style.
import type { Elements, RenderSurface } from 'claude-code'

/** The elements the panel uses: the terminal's and the desktop's alike. */
export type Ui = Pick<Elements['desktop'], 'Box' | 'Text' | 'Button' | 'Link'>

/** What the panel draws from. */
export type Ctx = { ui: Ui; surface: RenderSurface }

/** A colour with a meaning, from Claude's theme. */
export type Tone = 'success' | 'error' | 'warning' | 'claude' | 'subtle'

/** Whether a surface draws `href` as a link: https, or http on localhost (a
 *  Link with any other address refuses the whole panel). */
export const isLinkable = (href: string) => /^https:\/\/[^\s]+$|^http:\/\/localhost(:\d+)?(\/[^\s]*)?$/.test(href)

/** A link where the surface takes one, else its address as text to copy. */
export function linkOrText(ui: Ui, key: string, href: string, label?: string) {
  const { Link, Text } = ui
  return isLinkable(href) ? <Link href={href} label={label} /> : <Text key={key}>{href}</Text>
}

type Node = ReturnType<Ui['Box']>
type Action = { key: string; label: string; onPress: () => unknown; primary?: boolean }

/** One row: what it is, and its actions at the right, drawn plain and dim so the row's words lead. */
export type RowProps = {
  key: string
  primary: string
  /** The primary's colour, for a state (a rrotor that answers, one that does not). */
  tone?: Tone
  /** A small word after the primary: the row's state. */
  chip?: { text: string; tone?: Tone }
  actions?: Action[]
}

export function kit(ctx: Ctx) {
  const { Box, Text, Button } = ctx.ui

  return {
    /** The panel's title and the one line that says what it is for. */
    Head: (title: string, description?: string) => (
      <Box flexDirection="column">
        <Text size="heading" weight="semibold">{title}</Text>
        {description ? <Text size="footnote" dimColor>{description}</Text> : null}
      </Box>
    ),

    Row: (r: RowProps) => (
      <Box key={r.key} justifyContent="space-between" alignItems="center" gap={1}>
        <Box gap={1} alignItems="center" flexShrink={1}>
          <Text color={r.tone} weight={r.tone ? 'medium' : undefined}>{r.primary}</Text>
          {r.chip ? <Text size="caption" weight="semibold" color={r.chip.tone ?? 'subtle'}>{r.chip.text}</Text> : null}
        </Box>
        {r.actions && r.actions.length ? (
          <Box gap={1} flexShrink={0}>
            {r.actions.map(a => (
              <Button key={a.key} plain dimColor label={a.label} onPress={a.onPress} />
            ))}
          </Box>
        ) : null}
      </Box>
    ),

    /** A label and its value on one line, the labels of a column lined up. */
    Field: (key: string, label: string, value: string) => (
      <Box key={key} gap={1} alignItems="center">
        <Box width={11} flexShrink={0}>
          <Text size="footnote" dimColor>{label}</Text>
        </Box>
        <Text>{value}</Text>
      </Box>
    ),

    /** A sentence in a tone: the panel's last word, or how to set the address. */
    Note: (key: string, text: string, tone: Tone, link?: Node | null) => (
      <Box key={key} borderStyle="round" borderColor={tone} borderDimColor paddingX={1} gap={1} alignItems="center">
        <Text size="footnote" color={tone}>{text}</Text>
        {link || null}
      </Box>
    ),

    /** The panel's buttons, in one row. */
    Buttons: (buttons: Action[]) => (
      <Box gap={1}>
        {buttons.map(b => (
          <Button key={b.key} label={b.label} variant={b.primary ? 'primary' : 'secondary'} onPress={b.onPress} />
        ))}
      </Box>
    ),
  }
}

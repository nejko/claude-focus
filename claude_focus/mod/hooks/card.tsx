// The body of a card in the pane, as a surface module (a `Client` region),
// so that a click anywhere on it goes to its session: a Box takes no press,
// and a Button draws its children on one line at its own size.
//
// It draws the priority bar, the name, the waiting time, the request and the
// caption from plain data (CardProps). A pointer that goes down and comes up
// inside the region posts `{ go: <session id> }`, which the hooks module's
// `ui.message` hook turns into `claude-focus go`. While the pointer is over
// the region, its ground is tinted: the feedback that a Box's `hover` would
// give, which Claude Desktop 6.28899 does not apply.
//
// It runs where the pane draws (no `$` here): what it needs comes in its props.

import type { ClientModule, ClientPointerEvent } from 'claude-code'

/** What the hooks module hands a card's body. */
export type CardProps = {
  session: string
  name: string
  /** How long it has waited, as text, or ''. */
  waited: string
  /** The request, or the name when the session said none. */
  text: string
  /** The dim caption: its kind and what else is said of it, joined. */
  notes: string
  /** A wake-up that was not sent, in the warning colour, or ''. */
  warning: string
  /** 0 to 100, or null for no bar (a to-do). */
  priority: number | null
  /** The bar's colour (draw.tsx barFill: red, amber, grey, or the accent for a dialog). */
  fill?: string
  /** The tint under the pointer, in the hue of the card's section (draw.tsx TONES). */
  tint?: string
}

/** Whether the pointer is over the region, and whether a press began in it. */
type State = { isOver: boolean; isDown: boolean }

const ACCENT = '#d97757' // the theme's accent, as the pane's own drawing has it
const BAR = 'rgba(128, 128, 128, 0.6)' // greys that read on a light and a dark ground
const TRACK = 'rgba(128, 128, 128, 0.22)'
const TINT = 'rgba(128, 128, 128, 0.12)' // the ground under the pointer
const BAR_CELLS = 6 // the bar's length, in cells

const REST: State = { isOver: false, isDown: false }

const Card: ClientModule<CardProps, State> = (props, surface) => {
  const { Box, Text } = surface.elements
  const state = surface.state ?? REST
  const change = (next: State) => {
    const now = surface.state ?? REST

    if (next.isOver !== now.isOver || next.isDown !== now.isDown) {
      surface.setState(next)
    }
  }
  // Inside the region: before its first layout it has no size, and counts as all of it.
  const isInside = (e: ClientPointerEvent) =>
    surface.columns === 0 ||
    (e.x >= 0 && e.y >= 0 && e.x < surface.columns && e.y < Math.max(1, surface.rows))

  // Set again on every call, so the listener posts this call's session.
  surface.onPointer(e => {
    const now = surface.state ?? REST

    if (e.type === 'leave') {
      change({ isOver: false, isDown: now.isDown })
    } else if (e.type === 'down') {
      change({ isOver: true, isDown: e.button === undefined || e.button === 'left' })
    } else if (e.type === 'up') {
      if (now.isDown && isInside(e)) {
        surface.post({ go: props.session })
      }
      change({ isOver: isInside(e), isDown: false })
    } else {
      change({ isOver: isInside(e), isDown: now.isDown })
    }
  })
  const value = Math.max(0, Math.min(100, Math.round(props.priority ?? 0)))

  return (
    <Box flexDirection="column" rowGap="xs" paddingX="sm" paddingY="xs" {...(state.isOver ? { backgroundColor: props.tint ?? TINT } : {})}>
      <Box flexDirection="row" alignItems="center" columnGap={1}>
        {props.priority !== null && (
          <Box flexDirection="column" justifyContent="center" width={BAR_CELLS} height={1} flexShrink={0}>
            <Box width="100%" height="35%" backgroundColor={TRACK}>
              <Box width={`${value}%`} height="100%" backgroundColor={props.fill ?? BAR} />
            </Box>
          </Box>
        )}
        <Box flexGrow={1} flexShrink={1} minWidth={0} overflow="hidden">
          <Text size="footnote" weight="bold" wrap="truncate-end">
            {props.name}
          </Text>
        </Box>
        {props.waited !== '' && (
          <Box flexShrink={0}>
            <Text size="caption" dimColor>
              {props.waited}
            </Text>
          </Box>
        )}
      </Box>
      <Text maxLines={2}>{props.text}</Text>
      {(props.notes !== '' || props.warning !== '') && (
        <Text size="caption" dimColor={props.warning === ''} wrap="truncate-end">
          {props.warning !== '' && <Text color="warning">{props.warning}</Text>}
          {props.notes !== '' && <Text dimColor>{props.warning === '' ? props.notes : ` · ${props.notes}`}</Text>}
        </Text>
      )}
    </Box>
  )
}

export default Card

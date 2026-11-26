// A row of PENDING, WORKING or FREE in the pane, as a surface module (a
// `Client` region), so that a click anywhere on it goes to its session and its
// parts keep their own sizes: Claude Desktop draws a Button's text at the
// button's own size and weight, so a name in a Button looked like the text
// beside it.
//
// It draws, on one line, the time (PENDING), the session's name in bold and
// what it waits for or does, dim. A pointer that goes down and comes up inside
// the region posts `{ go: <session id> }` (card.tsx does the same), and the
// row is tinted while the pointer is over it.
//
// It runs where the pane draws (no `$` here): what it needs comes in its props.

import type { ClientModule, ClientPointerEvent } from 'claude-code'

/** What the hooks module hands a row. */
export type RowProps = {
  session: string
  /** When it wakes (PENDING), or ''. */
  when: string
  name: string
  /** What it waits for, or ''. */
  text: string
  /** WORKING and FREE: the name dim too, as these need nothing now. */
  quiet: boolean
}

/** Whether the pointer is over the region, and whether a press began in it. */
type State = { isOver: boolean; isDown: boolean }

const TINT = 'rgba(128, 128, 128, 0.12)' // the ground under the pointer
const WHEN = 9 // cells of the time column: "Sun 19:00"

const REST: State = { isOver: false, isDown: false }

const Row: ClientModule<RowProps, State> = (props, surface) => {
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

  return (
    <Box flexDirection="row" alignItems="center" columnGap={1} paddingX="xs"
      {...(state.isOver ? { backgroundColor: TINT } : {})}>
      {props.when !== '' && (
        <Box width={WHEN} flexShrink={0}>
          <Text size="caption" tabular dimColor wrap="truncate-end">
            {props.when}
          </Text>
        </Box>
      )}
      <Box flexShrink={0}>
        <Text size="footnote" weight="semibold" dimColor={props.quiet} wrap="truncate-end">
          {props.name}
        </Text>
      </Box>
      {props.text !== '' && (
        <Box flexGrow={1} flexShrink={1} minWidth={0} overflow="hidden">
          <Text size="caption" dimColor wrap="truncate-end">
            {props.text}
          </Text>
        </Box>
      )}
    </Box>
  )
}

export default Row

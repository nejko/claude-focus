// What the mod draws: the pane, the pane as a widget of the desktop app, and
// the row above the prompt.
//
// The pane shows every item of NEED YOU and YOUR TO-DOS as a card. The
// request is the line that matters most, the name comes second, what kind of
// row it is and how long it has waited are a dim caption; the priority is a
// bar, not a number, grey but for an accent where it is high or a dialog is
// open. A card's quiet actions sit at its right edge, ✓ for done and +1 h for
// snooze, as Buttons of their own. They are not hidden until the pointer
// comes: Claude Desktop 6.28899 does not apply a Box's `hover`, so a reveal
// would hide them for good (seen 2026-11-25).
//
// On the desktop app the rest of a card is a `Client` (card.tsx): a click
// anywhere on it goes to the session, and the pointer over it tints it.
// Elsewhere the card draws its parts itself and ends in a button "Go →": a
// phone and VS Code draw no `Client`, and on the terminal the pane is used
// with the keys, which reach a Button (Tab, Enter) but never a `Client`.
//
// The desktop app draws a Button's Text children at the button's own size
// and weight, on one line, so the name (bold) and the request (two lines) are
// Text beside the buttons, not inside one.
//
// Nothing here takes `$`: a press goes through `press`, which the hooks
// module gives. The elements are the surface's own table.

import type { Elements, RenderElement } from 'claude-code'

import type { NameRow, NeedRow, PendingRow, Queue, TodoRow } from '../types'
import { cut } from './queue'
import type { Texts } from './text'

export type Verb = 'go' | 'done' | 'snooze'

/** The elements the drawings use: every surface has the first three, all but
 *  the terminal an `Svg`, the terminal and the desktop app a `Client`. */
export type Ui = Pick<Elements['terminal'], 'Box' | 'Text' | 'Button'> & {
  Svg?: Elements['desktop']['Svg']
  Client?: Elements['desktop']['Client']
}

/** What a drawing needs besides the queue. */
export type Draw = {
  ui: Ui
  t: Texts
  /** `terminal`, `desktop`, `vscode` or `mobile`. */
  surface: string
  /** The width of the body, in character cells. */
  columns: number
  press: (verb: Verb, session: string) => void
  /** Draw a card's body as a `Client` (card.tsx): on the desktop app, unless
   *  it refused one (the hooks module then draws again without). */
  clients: boolean
}

const HIGH = 70 // a priority this high, or an open dialog, gets the accent
const ACCENT = 'claude' // the theme's accent, on every surface
const ACCENT_SVG = '#d97757' // the same, in a drawing (no theme keys there)
const BAR_SVG = 'rgba(128, 128, 128, 0.6)' // greys that read on a light and a dark ground
const TRACK_SVG = 'rgba(128, 128, 128, 0.22)'
const HOVER = 'rgba(128, 128, 128, 0.12)' // a card under the pointer
const BORDER = 'rgba(128, 128, 128, 0.35)' // a plain card's edge, on the surfaces that take a raw colour
const BAR = { width: 40, height: 6 } // CSS pixels
const CELLS = 5 // the terminal's bar
const TIME = 10 // cells of PENDING's time column
const ACTIONS = 13 // cells a card keeps beside its body (a Client) for ✓, +1 h and the edge

/** Where the pointer can rest on a card, so it can light. */
const hasHover = (d: Draw) => d.surface === 'desktop' || d.surface === 'vscode'

const isAccent = (row: { priority: number | null; hasDialog: boolean }) =>
  row.hasDialog || (row.priority ?? 0) >= HIGH

/** A card's edge: the accent, else a light grey (the terminal: its dim theme colour). */
const edge = (d: Draw, accent: boolean) => (accent ? ACCENT : d.surface === 'terminal' ? 'inactive' : BORDER)

/** The priority as length: a thin bar filled from 0 to 100. A drawing where
 *  the surface has one, else five block characters. */
export const bar = (d: Draw, priority: number | null, accent: boolean): RenderElement => {
  const { ui, t } = d
  const value = Math.max(0, Math.min(100, Math.round(priority ?? 0)))
  const { Svg } = ui

  if (Svg !== undefined && d.surface !== 'terminal') {
    const { width, height } = BAR
    const round = height / 2
    const filled = value === 0 ? 0 : Math.max(height, Math.round((width * value) / 100))
    const fill = accent ? ACCENT_SVG : BAR_SVG
    const source =
      `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">` +
      `<rect width="${width}" height="${height}" rx="${round}" fill="${TRACK_SVG}"/>` +
      (filled === 0 ? '' : `<rect width="${filled}" height="${height}" rx="${round}" fill="${fill}"/>`) +
      '</svg>'

    return <Svg source={source} alt={t.priority(value)} width={width} height={height} />
  }
  const cells = Math.round((value / 100) * CELLS)

  return (
    <ui.Text color={accent ? ACCENT : undefined} dimColor={!accent}>
      {'▰'.repeat(cells)}
      <ui.Text dimColor>{'▱'.repeat(CELLS - cells)}</ui.Text>
    </ui.Text>
  )
}

/** A section's heading: a small bold caption with the count. */
const head = (d: Draw, label: string, count: number) => (
  <d.ui.Text size="caption" weight="semibold" dimColor>
    {`${label} · ${count}`}
  </d.ui.Text>
)

const more = (d: Draw, count: number, drawn: number) =>
  count > drawn && (
    <d.ui.Text size="caption" dimColor>
      {d.t.more(count - drawn)}
    </d.ui.Text>
  )

/** The session's name: second to the request, small and of medium weight. */
const nameText = (d: Draw, name: string, room: number) => (
  <d.ui.Text size="footnote" weight="medium" wrap="truncate-end">
    {d.surface === 'terminal' ? cut(name, Math.max(8, room)) : name}
  </d.ui.Text>
)

type Action = 'done' | 'snooze'

/** done (and snooze 1h for NEED YOU) as two quiet buttons of one glyph or
 *  two. No `label`: Claude Desktop draws a Button's label in place of its
 *  children. */
const quickActions = (d: Draw, session: string, verbs: readonly Action[]) => (
  <d.ui.Box flexDirection="row" columnGap={1} flexShrink={0}>
    {verbs.map(verb => (
      <d.ui.Button key={`${verb}:${session}`} plain dimColor onPress={() => d.press(verb, session)}>
        {d.t[verb]}
      </d.ui.Button>
    ))}
  </d.ui.Box>
)

/** What may shrink in a row of others: below its content too (in Desktop's
 *  flex boxes it would push the others out of the pane), cut at its edge. */
const SHRINK = { flexGrow: 1, flexShrink: 1, minWidth: 0, overflow: 'hidden' } as const

/** The dim caption of a card: its kind and what else is said of it. */
const meta = (d: Draw, notes: readonly string[], warning: string | null = null) => {
  const said = notes.filter(note => note !== '').join(' · ')

  return (
    (said !== '' || warning !== null) && (
      <d.ui.Text size="caption" dimColor={warning === null} wrap="truncate-end">
        {warning === null ? said : <d.ui.Text color="warning">{warning}</d.ui.Text>}
        {warning !== null && said !== '' ? <d.ui.Text dimColor>{` · ${said}`}</d.ui.Text> : null}
      </d.ui.Text>
    )
  )
}

const wakeUpNote = (d: Draw, row: NeedRow) =>
  row.wakeUp === null ? null : row.wakeUp === '' ? d.t.wakeUp : `${d.t.wakeUp}: ${row.wakeUp}`

const needNotes = (d: Draw, q: Queue, row: NeedRow) => [
  d.t.kind(row.kind),
  row.hasDialog ? d.t.dialog : '',
  row.session === q.me ? d.t.me : '',
]

const todoNotes = (d: Draw, q: Queue, row: TodoRow) => [
  d.t.kind(row.kind),
  row.waitsFor === '' ? '' : d.t.waitsFor(row.waitsFor),
  row.session === q.me ? d.t.me : '',
]

const NEED_VERBS = ['done', 'snooze'] as const
const TODO_VERBS = ['done'] as const

/** What a card shows, for either way of drawing it. */
type Item = {
  session: string
  name: string
  waited: string
  text: string
  notes: readonly string[]
  /** A wake-up that was not sent, or null. */
  warning: string | null
  /** NEED YOU: its priority (null: none given); YOUR TO-DOS: undefined, no bar. */
  priority?: number | null
  accent: boolean
  verbs: readonly Action[]
}

/** A card. On the desktop app: its body a `Client` (card.tsx) that goes
 *  there on a click, the quiet actions at its right edge. Elsewhere: bar,
 *  name, waiting time and the quiet actions; the request on up to two lines;
 *  the caption, with the button that goes there. A keyed Box, so it lights
 *  under the pointer where the surface does that. */
const card = (d: Draw, item: Item) => {
  const { ui, t } = d
  const { session, name, waited, verbs, accent } = item
  const shown = item.text === '' ? name : item.text
  const frame = {
    key: `row:${session}`,
    borderStyle: 'round',
    borderColor: edge(d, accent),
    ...(hasHover(d) ? { hover: { backgroundColor: HOVER } } : {}),
  } as const
  const { Client } = ui

  if (d.clients && Client !== undefined) {
    const notes = item.notes.filter(note => note !== '').join(' · ')

    // The body's width is set: a Client is as wide as what it draws, and
    // would push the actions out of the card.
    return (
      <ui.Box {...frame} flexDirection="row" alignItems="flex-start">
        <Client
          key={`card:${session}`}
          module="./card.tsx"
          width={Math.max(12, d.columns - ACTIONS)}
          props={{
            session,
            name,
            waited,
            text: shown,
            notes,
            warning: item.warning ?? '',
            priority: item.priority === undefined ? null : Math.round(item.priority ?? 0),
            isAccent: accent,
          }}
        />
        <ui.Box flexGrow={1} flexShrink={0} flexDirection="row" justifyContent="flex-end" paddingTop="xs" paddingRight="sm">
          {quickActions(d, session, verbs)}
        </ui.Box>
      </ui.Box>
    )
  }
  const lead = item.priority === undefined ? null : bar(d, item.priority, accent)

  return (
    <ui.Box {...frame} flexDirection="column" paddingX="sm" paddingY="xs" rowGap="xs">
      <ui.Box flexDirection="row" alignItems="center" columnGap={1}>
        {lead}
        <ui.Box {...SHRINK}>{nameText(d, name, d.columns - waited.length - 16)}</ui.Box>
        {waited !== '' && (
          <ui.Box flexShrink={0}>
            <ui.Text size="caption" dimColor wrap="truncate-end">
              {waited}
            </ui.Text>
          </ui.Box>
        )}
        {quickActions(d, session, verbs)}
      </ui.Box>
      <ui.Text maxLines={2}>
        {d.surface === 'terminal' ? cut(shown, Math.max(12, (d.columns - 4) * 2)) : shown}
      </ui.Text>
      <ui.Box flexDirection="row" alignItems="center" columnGap={1}>
        <ui.Box flexGrow={1} flexShrink={1}>
          {meta(d, item.notes, item.warning)}
        </ui.Box>
        <ui.Button key={`go:${session}`} plain onPress={() => d.press('go', session)}>
          {`${t.goNow} →`}
        </ui.Button>
      </ui.Box>
    </ui.Box>
  )
}

/** A row of PENDING: when it wakes, its name (the button that goes there),
 *  what it waits for. */
const pendingRow = (d: Draw, row: PendingRow) => (
  <d.ui.Box key={`row:${row.session}`} flexDirection="row" alignItems="center" columnGap={1} paddingX="xs"
    {...(hasHover(d) ? { hover: { backgroundColor: HOVER } } : {})}>
    <d.ui.Box width={TIME} flexShrink={0}>
      <d.ui.Text size="caption" tabular dimColor wrap="truncate-end">
        {row.when}
      </d.ui.Text>
    </d.ui.Box>
    <d.ui.Button key={`go:${row.session}`} plain onPress={() => d.press('go', row.session)}>
      <d.ui.Text size="footnote" weight="medium">
        {d.surface === 'terminal' ? cut(row.name, 20) : row.name}
      </d.ui.Text>
    </d.ui.Button>
    <d.ui.Box flexGrow={1} flexShrink={1}>
      <d.ui.Text size="caption" dimColor wrap="truncate-end">
        {row.text}
      </d.ui.Text>
    </d.ui.Box>
  </d.ui.Box>
)

/** A row of WORKING or FREE: the session's name, the button that goes there.
 *  Dim: these sessions need nothing from the user now. */
const nameRow = (d: Draw, row: NameRow) => (
  <d.ui.Box key={`row:${row.session}`} flexDirection="row" alignItems="center" paddingX="xs"
    {...(hasHover(d) ? { hover: { backgroundColor: HOVER } } : {})}>
    <d.ui.Button key={`go:${row.session}`} plain onPress={() => d.press('go', row.session)}>
      <d.ui.Text size="footnote" dimColor>
        {d.surface === 'terminal' ? cut(row.name, Math.max(12, d.columns - 4)) : row.name}
      </d.ui.Text>
    </d.ui.Button>
  </d.ui.Box>
)

const section = (d: Draw, label: string, count: number, rows: RenderElement[]) =>
  rows.length > 0 && (
    <d.ui.Box flexDirection="column" rowGap="xs">
      {head(d, label, count)}
      {rows}
      {more(d, count, rows.length)}
    </d.ui.Box>
  )

/** The pane in full: NEED YOU and YOUR TO-DOS as cards, PENDING as rows with
 *  their time, WORKING and FREE as one name per row. */
export const pane = (d: Draw, q: Queue): RenderElement => {
  const { ui, t } = d

  if (q.off !== '') {
    return (
      <ui.Box flexDirection="column">
        <ui.Text weight="semibold" color="warning">
          {t.off}
        </ui.Text>
        <ui.Text dimColor>{t.why[q.off]}</ui.Text>
      </ui.Box>
    )
  }
  const need = q.need.map(row =>
    card(d, { ...row, notes: needNotes(d, q, row), warning: wakeUpNote(d, row), accent: isAccent(row), verbs: NEED_VERBS }))
  const todo = q.todo.map(row =>
    card(d, { ...row, notes: todoNotes(d, q, row), warning: null, accent: false, verbs: TODO_VERBS }))

  return (
    <ui.Box flexDirection="column" rowGap="sm">
      {q.need.length === 0 && <ui.Text dimColor>{t.nothing}</ui.Text>}
      {section(d, t.need, q.counts.need, need)}
      {section(d, t.todo, q.counts.todo, todo)}
      {section(d, t.pending, q.counts.pending, q.pending.map(row => pendingRow(d, row)))}
      {section(d, t.working, q.counts.working, q.working.map(row => nameRow(d, row)))}
      {section(d, t.free, q.counts.free, q.free.map(row => nameRow(d, row)))}
    </ui.Box>
  )
}

/** The pane as a widget of the desktop app: the next session's request, its
 *  name and how many need the user. Clicks may not reach a widget: no buttons. */
export const glance = (d: Draw, q: Queue): RenderElement => {
  const { ui, t } = d
  const top = q.need.find(row => row.session === q.top) ?? q.need[0]

  if (q.off !== '') {
    return <ui.Text dimColor>{t.off}</ui.Text>
  }

  if (top === undefined) {
    return (
      <ui.Box flexDirection="column">
        <ui.Text dimColor>{t.nothing}</ui.Text>
        {q.counts.todo > 0 && (
          <ui.Text size="caption" dimColor>
            {t.todos(q.counts.todo)}
          </ui.Text>
        )}
      </ui.Box>
    )
  }

  return (
    <ui.Box flexDirection="column">
      <ui.Text size="caption" weight="semibold" dimColor>
        {`${t.kicker} · ${t.needYou(q.counts.need)}`}
      </ui.Text>
      <ui.Text weight="medium" maxLines={2}>
        {top.text === '' ? top.name : top.text}
      </ui.Text>
      <ui.Text size="caption" dimColor wrap="truncate-end">
        {top.name}
      </ui.Text>
    </ui.Box>
  )
}

/** The row above the prompt, while another session needs the user more than
 *  this one: its bar, its name and request, and a button that goes there. */
export const band = (d: Draw, q: Queue, columns: number): RenderElement | null => {
  const { ui, t } = d
  const top = q.need.find(row => row.session === q.top) ?? q.need[0]

  if (q.off !== '' || top === undefined || top.session === q.me) {
    return null
  }
  const lead = `claude-focus · ${t.needYou(q.counts.need)} · ${t.next}: `
  const name = cut(top.name, 32)
  // The line is cut by hand: in the band a Text does not give way to the button, which then
  // wraps (Claude Desktop 6.28899). On the terminal the button takes its label, two brackets
  // and two spaces, and a gap, the bar five cells; elsewhere the letters are narrower than
  // the cell that columns counts, and the button and the bar take about as much.
  const room = columns - lead.length - name.length - t.go.length - (d.surface === 'terminal' ? 14 : 8)

  return (
    <ui.Box flexDirection="row" alignItems="center" columnGap={1}>
      {bar(d, top.priority, isAccent(top))}
      <ui.Box {...SHRINK}>
        <ui.Text wrap="truncate-end">
          <ui.Text dimColor>{lead}</ui.Text>
          <ui.Text weight="semibold">{name}</ui.Text>
          {room > 4 && top.text !== '' && <ui.Text dimColor>{`: ${cut(top.text, room)}`}</ui.Text>}
        </ui.Text>
      </ui.Box>
      <ui.Button key="next" onPress={() => d.press('go', top.session)}>
        {t.go}
      </ui.Button>
    </ui.Box>
  )
}

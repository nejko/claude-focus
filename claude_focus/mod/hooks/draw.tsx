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

// The bar's colour, as the focus screen has it: red from HIGH, amber from MID,
// else grey, by the priority alone (Nejc, 2026-11-26: an orange bar for every
// open dialog made bars of one priority differ). A card that is high or shows
// a dialog gets the accent edge, and a dialog says "dialog open" under it.
const HIGH = 80
const MID = 60
const RED = '#e5484d'
const AMBER = '#e2a336'
const ACCENT = 'claude' // the theme's accent, on every surface
const BAR_SVG = 'rgba(128, 128, 128, 0.6)' // greys that read on a light and a dark ground
const TRACK_SVG = 'rgba(128, 128, 128, 0.22)'
const HOVER = 'rgba(128, 128, 128, 0.12)' // a card under the pointer
const BORDER = 'rgba(128, 128, 128, 0.35)' // a plain card's edge, on the surfaces that take a raw colour
// The ground of a card by its section, so both read at a glance and apart: light
// orange for NEED YOU, light yellow for YOUR TO-DOS (raw colours, light enough on a
// light and on a dark ground), an edge of the same hue, and a little more of it
// under the pointer. The terminal keeps its plain cards.
export const TONES = {
  need: { ground: 'rgba(217, 119, 87, 0.10)', edge: 'rgba(217, 119, 87, 0.45)', over: 'rgba(217, 119, 87, 0.18)', tint: 'rgba(217, 119, 87, 0.10)' },
  todo: { ground: 'rgba(214, 168, 0, 0.10)', edge: 'rgba(214, 168, 0, 0.50)', over: 'rgba(214, 168, 0, 0.18)', tint: 'rgba(214, 168, 0, 0.10)' },
} as const
export type Tone = keyof typeof TONES
const BAR = { width: 40, height: 6 } // CSS pixels
const CELLS = 5 // the terminal's bar
const TIME = 10 // cells of PENDING's time column
const ACTIONS = 13 // cells a card keeps beside its body (a Client) for ✓, +1 h and the edge

/** Where the pointer can rest on a card, so it can light. */
const hasHover = (d: Draw) => d.surface === 'desktop' || d.surface === 'vscode'

const isAccent = (row: { priority: number | null; hasDialog: boolean }) =>
  row.hasDialog || (row.priority ?? 0) >= HIGH

/** The bar's fill: red when high, amber when middling, else grey. */
export const barFill = (priority: number | null) =>
  (priority ?? 0) >= HIGH ? RED : (priority ?? 0) >= MID ? AMBER : BAR_SVG

/** The same on the terminal, as a theme colour (undefined: dim). */
const barTone = (priority: number | null) =>
  (priority ?? 0) >= HIGH ? 'error' : (priority ?? 0) >= MID ? 'warning' : undefined

/** A card's edge: the accent, else its section's hue (the terminal: its dim theme colour). */
const edge = (d: Draw, accent: boolean, tone: Tone) =>
  accent ? ACCENT : d.surface === 'terminal' ? 'inactive' : TONES[tone].edge

/** The priority as length: a thin bar filled from 0 to 100. A drawing where
 *  the surface has one, else five block characters. */
export const bar = (d: Draw, priority: number | null): RenderElement => {
  const { ui, t } = d
  const value = Math.max(0, Math.min(100, Math.round(priority ?? 0)))
  const { Svg } = ui

  if (Svg !== undefined && d.surface !== 'terminal') {
    const { width, height } = BAR
    const round = height / 2
    const filled = value === 0 ? 0 : Math.max(height, Math.round((width * value) / 100))
    const fill = barFill(priority)
    const source =
      `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">` +
      `<rect width="${width}" height="${height}" rx="${round}" fill="${TRACK_SVG}"/>` +
      (filled === 0 ? '' : `<rect width="${filled}" height="${height}" rx="${round}" fill="${fill}"/>`) +
      '</svg>'

    return <Svg source={source} alt={t.priority(value)} width={width} height={height} />
  }
  const cells = Math.round((value / 100) * CELLS)
  const tone = barTone(priority)

  return (
    <ui.Text color={tone} dimColor={tone === undefined}>
      {'▰'.repeat(cells)}
      <ui.Text dimColor>{'▱'.repeat(CELLS - cells)}</ui.Text>
    </ui.Text>
  )
}

/** A section's heading: bold, in the text colour, the count dim beside it, so
 *  it stands apart from the dim rows under it. */
const head = (d: Draw, label: string, count: number) => (
  <d.ui.Text size="footnote" weight="bold">
    {label}
    <d.ui.Text weight="regular" dimColor>{` · ${count}`}</d.ui.Text>
  </d.ui.Text>
)

const more = (d: Draw, count: number, drawn: number) =>
  count > drawn && (
    <d.ui.Text size="caption" dimColor>
      {d.t.more(count - drawn)}
    </d.ui.Text>
  )

/** The session's name: small and bold, apart from the request under it. */
const nameText = (d: Draw, name: string, room: number) => (
  <d.ui.Text size="footnote" weight="bold" wrap="truncate-end">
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

/** Under a card's request only what changes what the user does: an open
 *  dialog, a login, a queued question, what a task waits for. Its kind
 *  (decision, action, ...) is left out: the section and the colour say it. */
const needNotes = (d: Draw, q: Queue, row: NeedRow) => [
  row.kind === 'login' ? d.t.kind('login') : '',
  row.hasDialog ? d.t.dialog : '',
  row.isDormant ? d.t.dormant : '',
  row.session === q.me ? d.t.me : '',
]

const todoNotes = (d: Draw, q: Queue, row: TodoRow) => [
  row.kind === 'question' ? d.t.kind('question') : '',
  row.isDormant ? d.t.dormant : '',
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
  /** An open dialog: the bar takes the accent. */
  hasDialog?: boolean
  /** 1 to 9: the key that presses its Go where the pane holds the keys. */
  hotkey?: string
  /** Its section: the card's ground and edge. */
  tone: Tone
  verbs: readonly Action[]
}

/** A card. On the desktop app: its body a `Client` (card.tsx) that goes
 *  there on a click, the quiet actions at its right edge. Elsewhere: bar,
 *  name, waiting time and the quiet actions; the request on up to two lines;
 *  the caption, with the button that goes there. A keyed Box, so it lights
 *  under the pointer where the surface does that. */
const card = (d: Draw, item: Item) => {
  const { ui, t } = d
  const { session, name, waited, verbs, accent, tone } = item
  const shown = item.text === '' ? name : item.text
  const frame = {
    key: `row:${session}`,
    borderStyle: 'round',
    borderColor: edge(d, accent, tone),
    ...(d.surface === 'terminal' ? {} : { backgroundColor: TONES[tone].ground }),
    ...(hasHover(d) ? { hover: { backgroundColor: TONES[tone].over } } : {}),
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
            fill: barFill(item.priority ?? null),
            tint: TONES[tone].tint,
          }}
        />
        <ui.Box flexGrow={1} flexShrink={0} flexDirection="row" justifyContent="flex-end" paddingTop="xs" paddingRight="sm">
          {quickActions(d, session, verbs)}
        </ui.Box>
      </ui.Box>
    )
  }
  const lead = item.priority === undefined ? null : bar(d, item.priority)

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
        <ui.Button key={`go:${session}`} plain {...(item.hotkey === undefined ? {} : { hotkey: item.hotkey })}
          onPress={() => d.press('go', session)}>
          {`${t.goNow} →`}
        </ui.Button>
      </ui.Box>
    </ui.Box>
  )
}

/** A row drawn by row.tsx (a Client) where the pane draws cards that way:
 *  a click anywhere on it goes there, and its name keeps its weight. */
const clientRow = (d: Draw, session: string, when: string, name: string, text: string, quiet: boolean) => {
  const { Client } = d.ui

  return d.clients && Client !== undefined ? (
    <Client key={`row:${session}`} module="./row.tsx" width={Math.max(12, d.columns)}
      props={{ session, when, name, text, quiet }} />
  ) : null
}

/** A row of PENDING: when it wakes, its name (the button that goes there),
 *  what it waits for. */
const pendingRow = (d: Draw, row: PendingRow) =>
  clientRow(d, row.session, row.when, row.name, row.text, false) ?? (
  <d.ui.Box key={`row:${row.session}`} flexDirection="row" alignItems="center" columnGap={1} paddingX="xs"
    {...(hasHover(d) ? { hover: { backgroundColor: HOVER } } : {})}>
    <d.ui.Box width={TIME} flexShrink={0}>
      <d.ui.Text size="caption" tabular dimColor wrap="truncate-end">
        {row.when}
      </d.ui.Text>
    </d.ui.Box>
    <d.ui.Button key={`go:${row.session}`} plain onPress={() => d.press('go', row.session)}>
      <d.ui.Text size="footnote" weight="bold">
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
const nameRow = (d: Draw, row: NameRow) =>
  clientRow(d, row.session, '', row.name, '', true) ?? (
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
      <d.ui.Box paddingBottom="xs">{head(d, label, count)}</d.ui.Box>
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
  // The cards in order, NEED YOU then YOUR TO-DOS: the first nine have the keys 1 to 9.
  const key = (n: number) => (n < 9 ? { hotkey: String(n + 1) } : {})
  const need = q.need.map((row, n) =>
    card(d, { ...row, ...key(n), notes: needNotes(d, q, row), warning: wakeUpNote(d, row), accent: isAccent(row), tone: 'need', verbs: NEED_VERBS }))
  const todo = q.todo.map((row, n) =>
    card(d, { ...row, ...key(q.need.length + n), notes: todoNotes(d, q, row), warning: null, accent: false, tone: 'todo', verbs: TODO_VERBS }))

  return (
    <ui.Box flexDirection="column" rowGap="lg">
      {q.need.length === 0 && <ui.Text dimColor>{t.nothing}</ui.Text>}
      {section(d, t.need, q.counts.need, need)}
      {section(d, t.todo, q.counts.todo, todo)}
      {section(d, t.pending, q.counts.pending, q.pending.map(row => pendingRow(d, row)))}
      {section(d, t.working, q.counts.working, q.working.map(row => nameRow(d, row)))}
      {section(d, t.free, q.counts.free, q.free.map(row => nameRow(d, row)))}
      {d.surface === 'terminal' && (
        <ui.Text size="caption" dimColor>
          {t.keys}
        </ui.Text>
      )}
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
      {bar(d, top.priority)}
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

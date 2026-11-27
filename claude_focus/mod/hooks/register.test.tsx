// Tests of the mod, run by `claude plugin test <mod folder>`. Nothing sits
// beneath the plugin there: every hook that `world` registers stands for the
// engine or for the computer (the files, the clock, the processes).

import type { On } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import type { Mounted } from 'claude-code/testing'

const PLUGIN = 'focus-queue'
const ME = '11111111-1111-4111-8111-111111111111'
const NOTES = '22222222-2222-4222-8222-222222222222'
const OFFER = '33333333-3333-4333-8333-333333333333'
const REPORT = '44444444-4444-4444-8444-444444444444'
const TESTS = '55555555-5555-4555-8555-555555555555'
const HOME = '/home/ana'
const DIR = `${HOME}/.claude-focus`
const QUEUE = `${DIR}/queue.json`
const BEAT = `${DIR}/mod/${ME}.json`
const INBOX = `${DIR}/mod/inbox/${ME}.txt`
const TAKEN = `${DIR}/mod/inbox/${ME}.taken`
const NOW = 1_795_600_000_000
const TICK = 3000
const SURFACES = ['terminal', 'desktop'] as const

const PANE = {
  plugin: PLUGIN,
  component: 'Pane',
  requestId: 'queue',
  props: {
    title: 'claude-focus',
    isFocused: false,
    bodyColumns: 60,
    placement: 'dock',
    scroll: { offset: 0, bodyRows: 30 },
    view: {},
  },
} as const

const BAND = {
  plugin: PLUGIN,
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 10,
    bodyColumns: 90,
    scroll: { offset: 0, bodyRows: 10 },
    view: {},
  },
} as const

const row = (session: string, name: string, kind: string, text: string, more: object = {}) => ({
  session,
  name,
  folder: `${HOME}/${name}`,
  status: 'idle',
  since: NOW - 60_000,
  host: 'desktop',
  kind,
  text,
  ...more,
})

/** A queue.json as the engine writes it: `notes` needs the user most, this
 *  session is second. `top` names the session that go goes to. */
const queueFile = (top: string = NOTES, at: number = NOW - 1000, version: number = 1) => {
  const notes = row(NOTES, 'notes', 'decision', 'Send the offer?', {
    priority: 70.3,
    dialog: true,
    waiting_since: NOW - 2 * 3_600_000,
  })
  const mine = row(ME, 'site', 'question', 'Which domain?', {
    priority: 55.4,
    waiting_since: NOW - 20 * 60_000,
    wake_up: { reason: 'the deploy finished', why_not: 'Claude Desktop takes no typed message' },
  })
  const need = top === ME ? [mine, notes] : [notes, mine]

  return JSON.stringify({
    version,
    at,
    engine: { pid: 4242, mode: 'service', terminal: 'desktop' },
    counts: { need: 2, todo: 1, pending: 1, working: 1, free: 0 },
    top,
    sections: {
      need,
      todo: [
        row(OFFER, 'offer', 'your task', 'Review and send the draft', {
          waits_for: 'a reply to the mail',
          waiting_since: NOW - 30 * 60_000,
        }),
      ],
      pending: [row(REPORT, 'report', 'wait', 'the build', { wake: NOW + 26 * 3_600_000 })],
      working: [row(TESTS, 'tests', 'busy', '')],
      free: [],
    },
  })
}

/** What the commands beneath the plugin can do: `start` false, none starts;
 *  `move` false, mv does not start; `moveFails`, mv starts and ends with 1;
 *  `afterMove`, what runs right after a move (another writer, say). */
type Can = { start?: boolean; move?: boolean; moveFails?: boolean; afterMove?: () => void }

/** The world beneath the plugin, in memory: the files, the clock, the
 *  commands that ran and what the mod showed and submitted. */
const world = (on: On, files: Record<string, string> = {}, can: Can = {}) => {
  const disk = new Map(Object.entries(files))
  const ran: string[][] = []
  const toasts: string[] = []
  const submitted: string[] = []
  const opened: object[] = []
  const clock = mock.clock(on, { now: NOW })

  mock.env(on, { HOME })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: ME }))
  on('session.info', () => ({ value: { transcriptPath: '', platform: 'linux' } }))
  on('command.register', () => ({ value: { command: 'claude-focus' } }))
  on('ui.open', (_, e) => {
    opened.push(e)

    return { value: { isPlaced: true } }
  })
  on('ui.toast', (_, e) => {
    toasts.push(e.text)

    return { value: undefined }
  })
  on('ui.log', () => ({ value: undefined }))
  on('fs.read', (_, e) => {
    const text = e.path.endsWith('/.claude-plugin/plugin.json') ? '{"version":"9.9.9"}' : disk.get(e.path)

    return text === undefined ? { deny: `${e.path} failed: ENOENT` } : { value: text }
  })
  on('fs.write', (_, e) => {
    disk.set(e.path, e.text)

    return { value: undefined }
  })
  on('fs.exists', (_, e) => ({ value: disk.has(e.path) }))
  on('fs.stat', (_, e) =>
    disk.has(e.path)
      ? { value: { kind: 'file', size: disk.get(e.path)?.length ?? 0, mtimeMs: NOW, isLink: false } }
      : { deny: `${e.path} failed: ENOENT` },
  )
  on('process.run', (_, e) => {
    const [program = '', ...args] = e.argv
    const ended = (exitCode: number, stdout = '', stderr = '') => ({
      value: { exitCode, stdout, stderr, isStdoutTruncated: false, isStderrTruncated: false },
    })
    ran.push([...e.argv])

    if (can.start === false || (program === 'mv' && can.move === false)) {
      return { deny: `spawn ${program} ENOENT` }
    }

    if (program === 'mv') {
      const [, from = '', to = ''] = args
      const text = disk.get(from)

      if (can.moveFails === true || text === undefined) {
        return ended(1, '', `mv: cannot move ${from}`)
      }
      disk.set(to, text)
      disk.delete(from)
      can.afterMove?.()

      return ended(0)
    }

    if (program === 'rm') {
      disk.delete(args.at(-1) ?? '')

      return ended(0)
    }

    return ended(0, args.includes('go') ? 'notes: opened in Claude Desktop\n' : '')
  })
  on('prompt.submit', (_, e) => {
    submitted.push(e.text)

    return { text: e.text }
  })

  return { disk, ran, toasts, submitted, opened, clock }
}

const START = { cwd: '/', surface: 'desktop', isInteractive: true } as const

/** Every element of a drawn tree, outermost first. A `hover` stands beside
 *  the element's props there (a found element does not carry it). */
type Drawn = { type?: string; props?: Record<string, unknown>; hover?: Record<string, unknown>; children?: unknown[] }
const elements = (node: unknown): Drawn[] => {
  if (typeof node !== 'object' || node === null) {
    return []
  }
  const element = node as Drawn

  return [element, ...(Array.isArray(element.children) ? element.children.flatMap(elements) : [])]
}

type Surface = (typeof SURFACES)[number]
type PaneUi = Mounted<Surface, 'Pane'>

/** Goes to a session as the person does: on the desktop app a click on its
 *  card's body (a Client: the pointer goes down and comes up in it); on the
 *  terminal the card's button "Go →". */
const goTo = async (ui: PaneUi, surface: Surface, session: string) => {
  if (surface === 'desktop') {
    await ui.pointer({ type: 'down', x: 3, y: 1, button: 'left', in: `card:${session}` })
    await ui.pointer({ type: 'up', x: 3, y: 1, button: 'left', in: `card:${session}` })
  } else {
    await ui.press({ key: `go:${session}` })
  }
}

/** A Text of a session's card, where the surface draws it: in the card's body
 *  (a Client) on the desktop app, in the pane's own tree on the terminal. */
const cardText = (ui: PaneUi, surface: Surface, session: string, text: string | RegExp) =>
  ui.find({ type: 'Text', text, ...(surface === 'desktop' ? { in: `card:${session}` } : {}) })

/** The Box that a card's body (a Client) draws as its priority bar's fill. */
const fillOf = async (ui: PaneUi, session: string) =>
  elements(await ui.drawn({ in: `card:${session}` })).find(
    element => typeof element.props?.width === 'string' && String(element.props.width).endsWith('%') &&
      element.props.width !== '100%',
  )

test('the pane draws every item as a card, on every surface', async ($, on) => {
  const { ran } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...PANE, surface })

    await ui.drawn() // the surface takes the tree as it is
    // The request is the main line, the name second.
    expect(await cardText(ui, surface, NOTES, 'Send the offer?')).toBeDefined()
    expect(await cardText(ui, surface, ME, 'Which domain?')).toBeDefined()
    expect(await cardText(ui, surface, OFFER, 'Review and send the draft')).toBeDefined()
    expect(await cardText(ui, surface, ME, /^site/)).toBeDefined()
    // A card goes to its session: a click on its body on the desktop app, "Go →" on the terminal.
    ran.length = 0
    await goTo(ui, surface, ME)
    await goTo(ui, surface, OFFER)
    expect(ran).toEqual([
      ['claude-focus', 'go', ME],
      ['claude-focus', 'go', OFFER],
    ])
    expect((await ui.find({ key: `go:${ME}` }))?.text).toBe(surface === 'desktop' ? undefined : 'Go →')
    // Headings with their counts.
    expect((await ui.find({ type: 'Text', text: /^NEED YOU/ }))?.text).toBe('NEED YOU · 2')
    expect((await ui.find({ type: 'Text', text: /^YOUR TO-DOS/ }))?.text).toBe('YOUR TO-DOS · 1')
    expect((await ui.find({ type: 'Text', text: /^PENDING/ }))?.text).toBe('PENDING · 1')
    // WORKING and FREE: a heading of its own each, one name per row, the name goes there.
    expect((await ui.find({ type: 'Text', text: /^WORKING/ }))?.text).toBe('WORKING · 1')
    expect(await ui.find({ type: 'Text', text: /^FREE/ })).toBeUndefined() // none free: no heading
    // On the desktop app the row is a Client (row.tsx), elsewhere the name is the button.
    expect((await ui.find({ key: `go:${TESTS}` }))?.text).toBe(surface === 'desktop' ? undefined : 'tests')
    // How long each has waited, what it is (dim), the dialog, the wake-up that was not sent.
    expect(await cardText(ui, surface, NOTES, 'waiting 2h')).toBeDefined()
    expect(await cardText(ui, surface, ME, 'waiting 20m')).toBeDefined()
    // Under the request only the states that change what to do, not the kind.
    expect(await cardText(ui, surface, NOTES, /^dialog open/)).toBeDefined()
    expect(await cardText(ui, surface, NOTES, /decision/)).toBeUndefined()
    expect(await cardText(ui, surface, ME, /wake-up not sent: the deploy finished/)).toBeDefined()
    // The priority as length: in a card's body a filled Box, coloured by the priority alone
    // as on the focus screen (amber from 60, red from 80, else grey; an open dialog does not
    // change it), on the terminal five block characters; a to-do has none.
    if (surface === 'desktop') {
      const high = await fillOf(ui, NOTES) // 70, with an open dialog
      const low = await fillOf(ui, ME)
      expect([high?.props?.width, high?.props?.backgroundColor]).toEqual(['70%', '#e2a336'])
      expect(low?.props?.width).toBe('55%')
      expect(low?.props?.backgroundColor).toBe('rgba(128, 128, 128, 0.6)')
      expect(await fillOf(ui, OFFER)).toBeUndefined()
    } else {
      expect(await ui.find({ type: 'Text', text: '▰▰▰▱▱' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: '▰▰▰▰▱' })).toBeDefined()
    }
    // done and snooze: two quiet Buttons of the pane's own on every card, never hidden until
    // the pointer comes, which Claude Desktop 6.28899 does not apply.
    const drawn = elements(await ui.drawn())
    expect(drawn.filter(element => element.props?.display === 'none')).toHaveLength(0)
    const done = drawn.find(element => element.props?.key === `done:${ME}`)
    expect([done?.props?.plain, done?.props?.dimColor]).toEqual([true, true])
    expect((await ui.find({ key: `done:${ME}` }))?.text).toBe('✓')
    expect((await ui.find({ key: `snooze:${ME}` }))?.text).toBe('+1h')
    expect(await ui.find({ key: `snooze:${OFFER}` })).toBeUndefined() // a to-do has no snooze
    expect(await ui.find({ key: `done:${REPORT}` })).toBeUndefined() // a pending row has no actions
    // A card has a border, the accent where it matters.
    const card = drawn.find(element => element.props?.key === `row:${NOTES}`)
    expect([card?.props?.borderStyle, card?.props?.borderColor]).toEqual(['round', 'claude'])
    expect(drawn.find(element => element.props?.key === `row:${ME}`)?.props?.borderColor).not.toBe('claude')
    await ui.unmount()
  }
})

test('on the desktop app a click anywhere on a card goes to its session, and only that', async ($, on) => {
  const { ran, toasts } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  const card = { in: `card:${NOTES}` }

  await ui.resize({ columns: 40, rows: 3, ...card })
  // Down and up inside: the go command, and the toast of what it printed.
  await ui.pointer({ type: 'down', x: 20, y: 1, button: 'left', ...card })
  await ui.pointer({ type: 'up', x: 21, y: 1, button: 'left', ...card })
  expect(ran).toEqual([['claude-focus', 'go', NOTES]])
  expect(toasts).toEqual(['notes: opened in Claude Desktop'])
  // Down inside and up outside, an up with no down, the right button: nothing.
  ran.length = 0
  await ui.pointer({ type: 'down', x: 5, y: 0, button: 'left', ...card })
  await ui.pointer({ type: 'up', x: -3, y: 0, button: 'left', ...card })
  await ui.pointer({ type: 'up', x: 5, y: 0, button: 'left', ...card })
  await ui.pointer({ type: 'down', x: 5, y: 0, button: 'right', ...card })
  await ui.pointer({ type: 'up', x: 5, y: 0, button: 'right', ...card })
  expect(ran).toEqual([])
  // ✓ is a Button of its own beside the body: it marks done and does not go.
  await ui.press({ key: `done:${NOTES}` })
  expect(ran).toEqual([['claude-focus', 'done', NOTES]])
  await ui.unmount()
})

test('the pointer over the body of a card tints it, until it leaves', async ($, on) => {
  world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  const card = { in: `card:${ME}` }
  const ground = async () => elements(await ui.drawn(card))[0]?.props?.backgroundColor

  await ui.resize({ columns: 40, rows: 3, ...card })
  expect(await ground()).toBeUndefined()
  await ui.pointer({ type: 'enter', x: 4, y: 1, ...card })
  await ui.pointer({ type: 'move', x: 6, y: 1, ...card })
  expect(await ground()).toBeDefined()
  await ui.pointer({ type: 'leave', x: 6, y: 1, ...card })
  expect(await ground()).toBeUndefined()
  await ui.unmount()
})

test('a post that names no session of the pane runs nothing', async ($, on) => {
  const { ran } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })

  // One the queue does not hold, not an id, not a string.
  for (const data of [{ go: '99999999-9999-4999-8999-999999999999' }, { go: '../x' }, { go: 7 }, 'go']) {
    await ui.post(data, { in: `card:${NOTES}` })
  }
  expect(ran).toEqual([])
  await ui.post({ go: OFFER }, { in: `card:${OFFER}` })
  expect(ran).toEqual([['claude-focus', 'go', OFFER]])
  // A row of WORKING (row.tsx) goes there too.
  await ui.post({ go: TESTS }, { in: `row:${TESTS}` })
  expect(ran).toEqual([['claude-focus', 'go', OFFER], ['claude-focus', 'go', TESTS]])
  await ui.unmount()
})

test('a surface that draws no Client keeps the button "Go →" on each card', async ($, on) => {
  const { ran } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'vscode' })

  expect((await ui.find({ key: `go:${ME}` }))?.text).toBe('Go →')
  expect(await ui.find({ type: 'Text', text: 'Which domain?' })).toBeDefined()
  await ui.press({ key: `go:${ME}` })
  expect(ran).toEqual([['claude-focus', 'go', ME]])
  await ui.unmount()
})

test('a pane with nothing in NEED YOU says so in one line', async ($, on) => {
  const quiet = JSON.parse(queueFile())
  quiet.sections.need = []
  world(on, { [QUEUE]: JSON.stringify(quiet) })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })

  expect(await ui.find({ type: 'Text', text: 'Nothing needs you now.' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: /^NEED YOU/ })).toBeUndefined()
  expect(await cardText(ui, 'desktop', OFFER, 'Review and send the draft')).toBeDefined()
  await ui.unmount()
})

test('a session in Claude Desktop shows with the name its sidebar shows', async ($, on) => {
  const named = JSON.parse(queueFile())
  named.sections.need[0].title = 'Late check-out on Saturday'
  world(on, { [QUEUE]: JSON.stringify(named) })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })

  expect(await cardText(ui, 'desktop', NOTES, /^Late check-out on Saturday/)).toBeDefined()
  expect(await cardText(ui, 'desktop', NOTES, /^notes/)).toBeUndefined()
  await ui.unmount()
})

test('a narrow pane on the terminal cuts a long name', async ($, on) => {
  const long = JSON.parse(queueFile())
  long.sections.need[0].name = 'a-session-with-a-very-long-name-that-does-not-fit'
  world(on, { [QUEUE]: JSON.stringify(long) })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 24 } })
  // Beside the waiting time and the two actions, at least 8 cells are left for the name.
  const name = (await ui.find({ type: 'Text', text: /^a-sess/ }))?.text ?? ''

  expect(name).toBe('a-sessi…')
  await ui.unmount()
})

test('a press runs the command for that session and toasts what it printed', async ($, on) => {
  const { ran, toasts } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...PANE, surface })

    ran.length = 0
    toasts.length = 0
    await goTo(ui, surface, NOTES)
    expect(ran).toEqual([['claude-focus', 'go', NOTES]])
    expect(toasts).toEqual(['notes: opened in Claude Desktop'])

    // done and snooze print nothing here, so they raise no toast.
    await ui.press({ key: `done:${NOTES}` })
    await ui.press({ key: `snooze:${ME}` })
    expect(ran.slice(1)).toEqual([
      ['claude-focus', 'done', NOTES],
      ['claude-focus', 'snooze', ME, '+1h'],
    ])
    expect(toasts).toHaveLength(1)
    await ui.unmount()
  }
})

test(
  'the option command may hold a path with spaces and arguments',
  { options: { command: '"/opt/my tools/focus" --quiet' } },
  async ($, on) => {
    const { ran } = world(on, { [QUEUE]: queueFile() })
    await $.session.start(START)
    const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })

    await goTo(ui, 'desktop', NOTES)
    expect(ran).toEqual([['/opt/my tools/focus', '--quiet', 'go', NOTES]])
    await ui.unmount()
  },
)

test('the default command is taken from the folder uv installs into, when it is there', async ($, on) => {
  const installed = `${HOME}/.local/bin/claude-focus`
  const { ran } = world(on, { [QUEUE]: queueFile(), [installed]: '' })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })

  await goTo(ui, 'desktop', NOTES)
  expect(ran).toEqual([[installed, 'go', NOTES]])
  await ui.unmount()
})

test('a command that cannot start says which option to set', async ($, on) => {
  const { toasts } = world(on, { [QUEUE]: queueFile() }, { start: false })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  await ui.press({ key: `go:${NOTES}` })
  expect(toasts).toEqual(['Cannot run claude-focus. Set the option "command" of the claude-focus plugin.'])
  await ui.unmount()
})

for (const [name, files, why] of [
  ['no queue file', {}, /no queue file yet/],
  ['an old queue file', { [QUEUE]: queueFile(NOTES, NOW - 121_000) }, /is old/],
  ['a queue file of another version', { [QUEUE]: queueFile(NOTES, NOW - 1000, 2) }, /another version/],
  ['a queue file that is not JSON', { [QUEUE]: '{"version": 1, "at"' }, /cannot be read/],
] as const) {
  test(`${name} shows that claude-focus does not run, and no rows`, async ($, on) => {
    world(on, files)
    await $.session.start(START)

    for (const surface of SURFACES) {
      const ui = await $.ui.mount({ ...PANE, surface })

      expect(await ui.find({ type: 'Text', text: 'claude-focus is not running' })).toBeDefined()
      expect(await ui.find({ type: 'Text', text: why })).toBeDefined()
      expect(await ui.findAll({ type: 'Button' })).toHaveLength(0)
      expect(await ui.find({ type: 'Text', text: /NEED YOU/ })).toBeUndefined()
      await ui.unmount()

      const band = await $.ui.mount({ ...BAND, surface })
      expect(await band.find({ type: 'Button' })).toBeUndefined()
      await band.unmount()
    }
  })
}

test('the rows go when the engine stops: at the second failed read, or when the file is old', async ($, on) => {
  const { disk, clock } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })

  expect(await ui.find({ key: `row:${NOTES}` })).toBeDefined()
  disk.delete(QUEUE)
  // One failed read can be the engine replacing the file: the rows stay.
  await clock.advance(TICK)
  expect(await ui.find({ key: `row:${NOTES}` })).toBeDefined()
  await clock.advance(TICK)
  expect(await ui.find({ key: `row:${NOTES}` })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'claude-focus is not running' })).toBeDefined()

  // The file is back, then nobody writes it for more than two minutes.
  disk.set(QUEUE, queueFile(NOTES, NOW))
  await clock.advance(TICK)
  expect(await ui.find({ key: `row:${NOTES}` })).toBeDefined()
  await clock.advance(120_000)
  expect(await ui.find({ key: `row:${NOTES}` })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /The queue file is old/ })).toBeDefined()
  await ui.unmount()
})

test('the band names the next session and goes to it', { options: { band: 'all' } }, async ($, on) => {
  const { ran } = world(on, { [QUEUE]: queueFile(NOTES) })
  await $.session.start(START)

  for (const surface of SURFACES) {
    const band = await $.ui.mount({ ...BAND, surface })

    expect((await band.find({ type: 'Text', text: /next/ }))?.text).toBe(
      'claude-focus · 2 need you · next: notes: Send the offer?',
    )
    ran.length = 0
    await band.press({ key: 'next' })
    expect(ran).toEqual([['claude-focus', 'go', NOTES]])
    await band.unmount()
  }
})

test('the band is absent when this session is the top of the queue', async ($, on) => {
  world(on, { [QUEUE]: queueFile(ME) })
  await $.session.start(START)

  for (const surface of SURFACES) {
    const band = await $.ui.mount({ ...BAND, surface })

    expect(await band.find({ type: 'Button' })).toBeUndefined()
    expect(await band.find({ type: 'Text', text: /claude-focus/ })).toBeUndefined()
    await band.unmount()
  }
})

test('by default the band shows only in the desktop app', async ($, on) => {
  world(on, { [QUEUE]: queueFile(NOTES) })
  await $.session.start(START)

  const desk = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect((await desk.find({ type: 'Text', text: /next/ }))?.text).toBe('claude-focus · 2 need you · next: notes: Send the offer?')
  await desk.unmount()
  const term = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await term.find({ type: 'Text', text: /claude-focus/ })).toBeUndefined()
  expect(await term.find({ type: 'Button' })).toBeUndefined()
  await term.unmount()
})

test('the option band off: no row above the prompt, the pane as before', { options: { band: 'off' } }, async ($, on) => {
  world(on, { [QUEUE]: queueFile(NOTES) })
  await $.session.start(START)

  for (const surface of SURFACES) {
    const band = await $.ui.mount({ ...BAND, surface })
    expect(await band.find({ type: 'Button' })).toBeUndefined()
    expect(await band.find({ type: 'Text', text: /claude-focus/ })).toBeUndefined()
    await band.unmount()

    const ui = await $.ui.mount({ ...PANE, surface })
    await ui.drawn()
    expect(await cardText(ui, surface, NOTES, 'Send the offer?')).toBeDefined()
    await ui.unmount()
  }
})

test('the band is absent when no session needs the user', async ($, on) => {
  const quiet = JSON.parse(queueFile())
  quiet.sections.need = []
  quiet.top = OFFER
  world(on, { [QUEUE]: JSON.stringify(quiet) })
  await $.session.start(START)

  for (const surface of SURFACES) {
    const band = await $.ui.mount({ ...BAND, surface })
    expect(await band.find({ type: 'Button' })).toBeUndefined()
    await band.unmount()

    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ type: 'Text', text: 'Nothing needs you now.' })).toBeDefined()
    await ui.unmount()
  }
})

test('a mailbox file for this session is moved away first, then submitted once', async ($, on) => {
  const other = `${DIR}/mod/inbox/${NOTES}.txt`
  const { disk, ran, submitted, clock } = world(on, {
    [QUEUE]: queueFile(),
    [INBOX]: 'The deploy finished. Continue.\n',
    [other]: 'For another session.',
  })
  await $.session.start(START)

  expect(submitted).toEqual(['The deploy finished. Continue.'])
  expect(ran).toEqual([
    ['mv', '-f', INBOX, TAKEN],
    ['rm', '-f', TAKEN],
  ])
  expect(disk.has(INBOX)).toBe(false)
  expect(disk.has(TAKEN)).toBe(false)
  // Another session's file is that session's to take.
  expect(disk.get(other)).toBe('For another session.')

  await clock.advance(3 * TICK)
  expect(submitted).toHaveLength(1)

  // The next message, left while the session runs, is taken at the next tick.
  disk.set(INBOX, 'Second message.')
  await clock.advance(TICK)
  expect(submitted).toEqual(['The deploy finished. Continue.', 'Second message.'])
  expect(disk.has(INBOX)).toBe(false)
})

test('a message written while another is being taken waits for the next tick', async ($, on) => {
  const files = { [INBOX]: 'First.' }
  const { disk, submitted, clock } = world(on, files, {
    // The engine writes again right after the move, before the mod reads.
    afterMove: () => {
      if (!disk.has(INBOX) && submitted.length === 0) {
        disk.set(INBOX, 'Second.')
      }
    },
  })
  await $.session.start(START)

  expect(submitted).toEqual(['First.'])
  expect(disk.get(INBOX)).toBe('Second.')
  await clock.advance(TICK)
  expect(submitted).toEqual(['First.', 'Second.'])
  await clock.advance(3 * TICK)
  expect(submitted).toHaveLength(2)
})

test('where mv cannot start, the file is read and emptied, and submitted once', async ($, on) => {
  const { disk, ran, submitted, clock } = world(on, { [INBOX]: 'Continue.' }, { move: false })
  await $.session.start(START)

  expect(submitted).toEqual(['Continue.'])
  expect(disk.get(INBOX)).toBe('')
  await clock.advance(5 * TICK)
  expect(submitted).toHaveLength(1)
  // The mod does not try mv again at every tick.
  expect(ran).toEqual([['mv', '-f', INBOX, TAKEN]])

  disk.set(INBOX, 'Again.')
  await clock.advance(TICK)
  expect(submitted).toEqual(['Continue.', 'Again.'])
})

test('a move that fails is followed by the read and the emptying, in the same tick', async ($, on) => {
  const { disk, submitted, clock } = world(on, { [INBOX]: 'Continue.' }, { moveFails: true })
  await $.session.start(START)

  expect(submitted).toEqual(['Continue.'])
  expect(disk.get(INBOX)).toBe('')
  await clock.advance(3 * TICK)
  expect(submitted).toHaveLength(1)
})

test('an empty mailbox file submits nothing', async ($, on) => {
  const { submitted } = world(on, { [INBOX]: ' \n' })
  await $.session.start(START)

  expect(submitted).toEqual([])
})

test('every tick writes the heartbeat file of this session', async ($, on) => {
  const { disk, clock } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)

  // No render yet: no surface is known. The version is the manifest's.
  expect(JSON.parse(disk.get(BEAT) ?? '')).toEqual({ session: ME, at: NOW, surface: null, version: '9.9.9' })

  for (const surface of SURFACES) {
    const band = await $.ui.mount({ ...BAND, surface })
    const before = JSON.parse(disk.get(BEAT) ?? '').at

    await clock.advance(TICK)
    expect(JSON.parse(disk.get(BEAT) ?? '')).toEqual({
      session: ME,
      at: before + TICK,
      surface,
      version: '9.9.9',
    })
    await band.unmount()
  }
})

test('the heartbeat is written while no engine runs, too', async ($, on) => {
  const { disk } = world(on)
  await $.session.start(START)

  expect(JSON.parse(disk.get(BEAT) ?? '').session).toBe(ME)
})

test('the texts are Slovenian when the option language is sl', { options: { language: 'sl', band: 'all' } }, async ($, on) => {
  world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...PANE, surface })

    expect((await ui.find({ type: 'Text', text: /^ČAKAJO NATE/ }))?.text).toBe('ČAKAJO NATE · 2')
    expect((await ui.find({ type: 'Text', text: /^TVOJE NALOGE/ }))?.text).toBe('TVOJE NALOGE · 1')
    expect((await ui.find({ type: 'Text', text: /^ČAKAJO ·/ }))?.text).toBe('ČAKAJO · 1')
    expect((await ui.find({ type: 'Text', text: /^DELAJO/ }))?.text).toBe('DELAJO · 1')
    expect((await ui.find({ key: `done:${NOTES}` }))?.text).toBe('✓')
    expect((await ui.find({ key: `snooze:${NOTES}` }))?.text).toBe('+1 h')
    // The kinds are words too; the English pane shows their codes (the card test).
    expect(await cardText(ui, surface, NOTES, /^odprt dialog/)).toBeDefined()
    expect(await cardText(ui, surface, ME, /bujenje ni poslano/)).toBeDefined()
    expect(await cardText(ui, surface, OFFER, 'čaka na: a reply to the mail')).toBeDefined()
    expect(await cardText(ui, surface, NOTES, 'čaka 2 h')).toBeDefined()
    expect(await cardText(ui, surface, ME, 'čaka 20 min')).toBeDefined()
    expect((await ui.find({ key: `go:${NOTES}` }))?.text).toBe(surface === 'desktop' ? undefined : 'Pojdi →')
    await ui.unmount()

    const band = await $.ui.mount({ ...BAND, surface })
    expect((await band.find({ type: 'Text', text: /naslednja/ }))?.text).toBe(
      'claude-focus · čakajo nate: 2 · naslednja: notes: Send the offer?',
    )
    expect((await band.find({ key: 'next' }))?.text).toBe('pojdi')
    if (surface === 'desktop') {
      expect((await band.find({ type: 'Svg' }))?.props.alt).toBe('prioriteta 70')
    }
    await band.unmount()
  }
})

test('the Slovenian text for no engine', { options: { language: 'sl' } }, async ($, on) => {
  world(on)
  await $.session.start(START)

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...PANE, surface })

    expect(await ui.find({ type: 'Text', text: 'claude-focus ne teče' })).toBeDefined()
    await ui.unmount()
  }
})

test('the pane opens by itself only where the surface docks it as a sidebar', async ($, on) => {
  const { opened, clock } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)

  for (const surface of SURFACES) {
    // A surface that has not said it docks a pane, then one that says it does not.
    const unknown = await $.ui.mount({ ...BAND, surface })
    const inline = await $.ui.mount({ ...BAND, surface, viewport: { columns: 160, rows: 50, isFullscreen: false } })

    await clock.advance(TICK)
    expect(opened).toHaveLength(0)
    await unknown.unmount()
    await inline.unmount()
  }

  // The terminal has the claude-focus screen: it opens nothing by itself, also where it docks
  // panes (2026-11-27); /claude-focus opens it there.
  const term = await $.ui.mount({ ...BAND, surface: 'terminal', viewport: { columns: 160, rows: 50, isFullscreen: true } })
  await clock.settle()
  await clock.advance(2 * TICK)
  expect(opened).toHaveLength(0)
  await term.unmount()

  const docked = await $.ui.mount({ ...BAND, surface: 'desktop', viewport: { columns: 160, rows: 50, isFullscreen: true } })
  await clock.settle()
  // Once per session, as a widget where the surface has widgets.
  expect(opened).toEqual([{ id: 'queue', title: 'claude-focus', placement: 'widget' }])
  await clock.advance(2 * TICK)
  expect(opened).toHaveLength(1)
  await docked.unmount()
})

test('on the terminal the cards go by the keys 1 to 9, and a line says how', async ($, on) => {
  const { ran } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  // NEED YOU first, then YOUR TO-DOS: notes 1, site 2, the offer 3.
  expect((await ui.find({ key: `go:${NOTES}` }))?.props?.hotkey).toBe('1')
  expect((await ui.find({ key: `go:${ME}` }))?.props?.hotkey).toBe('2')
  expect((await ui.find({ key: `go:${OFFER}` }))?.props?.hotkey).toBe('3')
  expect(await ui.find({ type: 'Text', text: /^Keys: ctrl\+x tab/ })).toBeDefined()
  ran.length = 0
  await ui.press({ key: `go:${OFFER}` })
  expect(ran).toEqual([['claude-focus', 'go', OFFER]])
  await ui.unmount()

  const desk = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await desk.find({ type: 'Text', text: /^Keys:/ })).toBeUndefined() // the desktop app is clicked
  await desk.unmount()
})

test('a pane the desktop app shows as a widget draws a glance without buttons', async ($, on) => {
  world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)
  const ui = await $.ui.mount({
    ...PANE,
    surface: 'desktop',
    props: { ...PANE.props, placement: 'widget', anchoredEdges: ['bottom', 'right'] },
  })

  // The next session's request, its name, and how many need the user: nothing else.
  expect(await ui.find({ type: 'Text', text: 'NEXT · 2 need you' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Send the offer?' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'notes' })).toBeDefined()
  expect(await ui.findAll({ type: 'Text' })).toHaveLength(3)
  expect(await ui.findAll({ type: 'Button' })).toHaveLength(0)
  await ui.unmount()
})

test('on Windows the files are under USERPROFILE, with backslashes, and move runs in cmd.exe', async ($, on) => {
  const home = 'C:\\Users\\ana'
  const inbox = `${home}\\.claude-focus\\mod\\inbox\\${ME}.txt`
  const disk = new Map([
    [`${home}\\.claude-focus\\queue.json`, queueFile()],
    [inbox, 'Continue.'],
  ])
  const ran: string[][] = []
  const submitted: string[] = []
  const logs: string[] = []
  // The kit runs on this computer, where `C:\...` is no absolute path: it
  // puts the working folder before it. The disk is keyed by the path the mod
  // built, so that prefix is taken off.
  const windows = (path: string) => path.slice(Math.max(0, path.indexOf('C:\\')))

  mock.clock(on, { now: NOW })
  mock.env(on, { USERPROFILE: home })
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: ME }))
  on('session.info', () => ({ value: { transcriptPath: '', platform: 'windows' } }))
  on('command.register', () => ({ value: { command: 'claude-focus' } }))
  on('ui.log', (_, e) => {
    logs.push(e.text)

    return { value: undefined }
  })
  on('fs.read', (_, e) => {
    const text = e.path.endsWith('plugin.json') ? '{"version":"9.9.9"}' : disk.get(windows(e.path))

    return text === undefined ? { deny: `${e.path} failed: ENOENT` } : { value: text }
  })
  on('fs.write', (_, e) => {
    disk.set(windows(e.path), e.text)

    return { value: undefined }
  })
  on('fs.exists', (_, e) => ({ value: disk.has(windows(e.path)) }))
  on('process.run', (_, e) => {
    ran.push([...e.argv])
    const [from = '', to = ''] = e.argv.slice(-2)

    if (e.argv.includes('move')) {
      disk.set(to, disk.get(from) ?? '')
      disk.delete(from)
    } else if (e.argv.includes('del')) {
      disk.delete(to)
    }

    return { value: { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('prompt.submit', (_, e) => {
    submitted.push(e.text)

    return { text: e.text }
  })
  await $.session.start(START)

  const taken = `${home}\\.claude-focus\\mod\\inbox\\${ME}.taken`
  expect(logs).toEqual([])
  expect(ran).toEqual([
    ['cmd.exe', '/d', '/c', 'move', '/y', inbox, taken],
    ['cmd.exe', '/d', '/c', 'del', '/f', '/q', taken],
  ])
  expect(submitted).toEqual(['Continue.'])
  expect(JSON.parse(disk.get(`${home}\\.claude-focus\\mod\\${ME}.json`) ?? '').session).toBe(ME)

  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect((await ui.find({ key: `card:${NOTES}` }))?.type).toBe('Client')
  await ui.unmount()
})

test('the command opens the pane and asks for the keyboard', async ($, on) => {
  const { opened } = world(on, { [QUEUE]: queueFile() })
  await $.session.start(START)
  const answer = await $.command.run({
    command: 'claude-focus',
    args: '',
    origin: { kind: 'composer' },
    presentation: { isFullscreen: false, columns: 100 },
  })

  expect(opened).toEqual([{ id: 'queue', title: 'claude-focus', focus: true }])
  expect(answer).toEqual({ text: 'The claude-focus pane is open.', isTextDisplayOnly: true })
})


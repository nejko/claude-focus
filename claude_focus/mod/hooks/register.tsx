// claude-focus inside Claude Code: the queue of ~/.claude-focus/queue.json as
// a pane and as one row above the prompt, with buttons that run
// `claude-focus go | done | snooze <session>`.
//
// A timer reads the file every few seconds and keeps what the drawings show
// in `$.state`. On the same tick the mod tells the engine that it runs in
// this session (a heartbeat file), and takes a message that the engine left
// for the session (a mailbox file), which it submits as a prompt. Both are
// under ~/.claude-focus/mod/ and are described in the README of this folder.
//
// The module has no Node: files, processes and timers go through `$`. Every
// function that takes `$` stands at the top of this file, because that is
// where `claude plugin validate` follows it.

import { atom, read, update } from 'claude-code'
import type { Elements, EngineInterface, Register, RenderElement, Timer } from 'claude-code'

import type { NameRow, NeedRow, Off, PendingRow, Queue, TodoRow } from '../types'
import { cut, join, none, view, words } from './queue'
import { texts } from './text'
import type { Texts } from './text'

const PANE = 'queue'
const TITLE = 'claude-focus'
const TICK = 3000 // ms between two looks at the files
const RUN = 30_000 // ms that go, done or snooze may take
const SNOOZE = '+1h' // what the snooze action asks for
const FILE_RUN = 5000 // ms that moving or removing a file may take
const INDENT = 3 // columns that a row's second line stands in

// Change the tag when the fields of Queue change: it declines what an
// earlier version of the mod stored, which outlives a reload.
const queue = atom({ plugin: 'focus-queue', key: 'queue' } as const, none('', 'missing'), {
  shape: 'queue-1',
})
const hasOpened = atom({ plugin: 'focus-queue', key: 'hasOpened' } as const, false)

/** The elements both drawings use; every surface has them. */
type Ui = Pick<Elements['terminal'], 'Box' | 'Text' | 'Button'>
type Verb = 'go' | 'done' | 'snooze'

/** What one load of the module keeps between its hooks and ticks. It starts
 *  over at a reload; what must outlive one is in `$.state`. */
type Self = {
  t: Texts
  /** The option `command`, as set. */
  option: string
  timer: Timer | undefined
  isTicking: boolean
  /** The user's home folder, and claude-focus's own folder. */
  home: string | undefined
  folder: string | undefined
  isWindows: boolean
  /** The command as an argument list, once looked for. */
  program: string[] | undefined
  /** This plugin's version, for the heartbeat. */
  version: string | null
  /** The queue last written to `$.state`, as JSON, and whether an engine kept it. */
  shown: string
  isOn: boolean
  /** How many reads of the queue file failed in a row. */
  misses: number
  /** The last surface that a render saw. */
  surface: string | null
  /** A render saw a surface that docks a pane beside the transcript. */
  isSidebar: boolean
  isDocking: boolean
  /** False after the system's command could not move a file. */
  canMove: boolean
  /** The last failure of each step, so that it is logged once. */
  logged: Map<string, string>
}

/** A session id that is safe as a file name. */
const isId = (id: string) => /^[A-Za-z0-9_-]{1,128}$/.test(id)

const reason = (error: unknown) => (error instanceof Error ? error.message : String(error))

/** Runs one step and says whether it went through. A failure goes to the
 *  debug log, once per message, and never stops the steps after it. */
const attempt = async ($: EngineInterface, self: Self, step: string, work: () => Promise<unknown>) => {
  try {
    await work()
    self.logged.delete(step)

    return true
  } catch (error) {
    const why = reason(error)

    if (self.logged.get(step) !== why) {
      self.logged.set(step, why)
      $.ui.log(`${step}: ${why}`, { to: 'debug' })
    }

    return false
  }
}

/** claude-focus's folder, found as the Python side finds it (store.py):
 *  $CLAUDE_FOCUS_DIR when set, else .claude-focus in the home folder. */
const place = async ($: EngineInterface, self: Self) => {
  if (self.folder !== undefined) {
    return self.folder
  }
  const platform = await $.session.info().then(
    info => info.platform,
    () => undefined,
  )
  const profile = await $.env.get('USERPROFILE')
  const posix = await $.env.get('HOME')
  const set = await $.env.get('CLAUDE_FOCUS_DIR')

  self.isWindows =
    platform === 'windows' || (platform === undefined && /^[A-Za-z]:[\\/]/.test(profile ?? ''))
  self.home = (self.isWindows ? profile || posix : posix || profile) || undefined
  self.folder = set || (self.home === undefined ? undefined : join(self.home, '.claude-focus'))

  return self.folder
}

/** Writes the queue to `$.state` when it differs from what shows. */
const show = async ($: EngineInterface, self: Self, next: Queue) => {
  const json = JSON.stringify(next)

  if (json === self.shown) {
    return
  }
  await update($, queue, () => next)
  self.shown = json
  self.isOn = next.off === ''
}

/** Reads queue.json. No file, one that cannot be read, one of another
 *  version and an old one all mean that no engine runs. The file is looked
 *  for first: a read that fails is a line in Claude Code's debug log, and
 *  with no engine that would be one every tick. */
const look = async ($: EngineInterface, self: Self, dir: string, me: string, now: number) => {
  const path = join(dir, 'queue.json')
  let off: Off = 'missing'
  let next: Queue

  try {
    if (!(await $.fs.exists(path))) {
      throw new Error('no file')
    }
    off = 'unreadable'
    next = view(JSON.parse(await $.fs.read(path)), me, now, self.t)
    self.misses = 0
  } catch {
    self.misses += 1

    // The engine replaces the file while it runs, and on Windows a read at
    // that moment can fail. So one failed read changes nothing; two do.
    if (self.misses === 1 && self.isOn) {
      return
    }
    next = none(me, off)
  }
  await show($, self, next)
}

/** The heartbeat: tells the engine that the mod runs in this session, also
 *  while the session is idle. `$.fs` has no rename, so the write is not
 *  atomic: a reader skips a file that it cannot parse. */
const beat = ($: EngineInterface, self: Self, dir: string, me: string, now: number) =>
  $.fs.write(
    join(dir, 'mod', `${me}.json`),
    JSON.stringify({ session: me, at: now, surface: self.surface, version: self.version }),
  )

/** Moves or removes a file. `$.fs` can do neither, so the system's own
 *  command does: `mv` and `rm`, on Windows cmd.exe's `move` and `del`, which
 *  want backslashes. A command that cannot start at all clears `canMove`. */
const fileCommand = async ($: EngineInterface, self: Self, verb: 'move' | 'remove', paths: string[]) => {
  const command = self.isWindows
    ? ['cmd.exe', '/d', '/c', ...(verb === 'move' ? ['move', '/y'] : ['del', '/f', '/q'])]
    : [verb === 'move' ? 'mv' : 'rm', '-f']
  const files = self.isWindows ? paths.map(path => path.replace(/\//g, '\\')) : paths
  let ran: Awaited<ReturnType<EngineInterface['process']['run']>>

  try {
    ran = await $.process.run([...command, ...files], { timeoutMs: FILE_RUN })
  } catch (error) {
    self.canMove = false
    throw error
  }

  if (ran.exitCode !== 0) {
    throw new Error(`${command.join(' ')} ended with ${ran.exitCode}: ${ran.stderr.trim()}`)
  }
}

/** The mailbox: a message that the engine left for this session in
 *  mod/inbox/<session>.txt is submitted as a prompt of its own.
 *
 *  The file is first moved to <session>.taken, in one step, so the message
 *  can never be sent twice, and a message that the engine writes meanwhile
 *  lands in a new file, for the next tick. Where `mv` (or `move`) cannot
 *  start, the file is read and then emptied instead. */
const mail = async ($: EngineInterface, self: Self, dir: string, me: string) => {
  const inbox = join(dir, 'mod', 'inbox')
  const path = join(inbox, `${me}.txt`)
  const taken = join(inbox, `${me}.taken`)
  let text: string | undefined

  if (!(await $.fs.exists(path))) {
    return
  }

  if (self.canMove && (await attempt($, self, 'mailbox move', () => fileCommand($, self, 'move', [path, taken])))) {
    text = await $.fs.read(taken)
    // A file left behind is replaced by the next move.
    await fileCommand($, self, 'remove', [taken]).catch(() => undefined)
  }

  if (text === undefined) {
    text = await $.fs.read(path)

    if (text.trim() !== '') {
      await $.fs.write(path, '')
    }
  }
  text = text.trim()

  if (text === '') {
    return
  }
  // A prompt submitted while a turn runs waits, and starts a turn of its own
  // once the session is idle. The call resolves only then: do not wait.
  void $.prompt.submit({ text }).then(
    sent => {
      if (sent.drop !== undefined) {
        $.ui.log(`mailbox: the message was not taken: ${sent.drop}`, { to: 'debug' })
      }
    },
    (error: unknown) => {
      $.ui.log(`mailbox: ${reason(error)}`, { to: 'debug' })
    },
  )
}

/** Opens the pane by itself, once per session, and only where the surface
 *  docks a pane beside the transcript: there it is a sidebar, not a takeover.
 *
 *  It asks for the widget, the small form of a pane in the desktop app: a
 *  pane that nobody asked for should take little room, and the person can
 *  expand it. A surface without widgets (the terminal) docks it in full. */
const dock = async ($: EngineInterface, self: Self) => {
  if (!self.isSidebar || self.isDocking || (await read($, hasOpened))) {
    return
  }
  self.isDocking = true

  try {
    await update($, hasOpened, () => true)
    await $.ui.open({ id: PANE, title: TITLE, placement: 'widget' })
  } finally {
    self.isDocking = false
  }
}

const tick = async ($: EngineInterface, self: Self) => {
  if (self.isTicking) {
    return
  }
  self.isTicking = true

  try {
    await attempt($, self, 'tick', async () => {
      const me = await $.session.id()
      const now = await $.clock.now()
      const dir = await place($, self)

      if (dir === undefined) {
        await show($, self, none(me, 'missing'))

        return
      }
      await attempt($, self, 'queue', () => look($, self, dir, me, now))

      if (isId(me)) {
        await attempt($, self, 'heartbeat', () => beat($, self, dir, me, now))
        await attempt($, self, 'mailbox', () => mail($, self, dir, me))
      }
      await attempt($, self, 'pane', () => dock($, self))
    })
  } finally {
    self.isTicking = false
  }
}

/** Starts the timer, once per load of the module, and runs a first tick. */
const start = async ($: EngineInterface, self: Self) => {
  if (self.timer !== undefined) {
    return
  }
  self.timer = $.clock.every(TICK, () => void tick($, self))
  await attempt($, self, 'version', async () => {
    const manifest: unknown = JSON.parse(
      await $.fs.read(join($.plugin.root, '.claude-plugin', 'plugin.json')),
    )
    const found = (manifest as { version?: unknown } | null)?.version

    self.version = typeof found === 'string' ? found : null
  })
  await tick($, self)
}

/** What a render tells the timer: the surface, and whether it docks panes. */
const notice = (
  $: EngineInterface,
  self: Self,
  e: { surface: string; viewport?: { isFullscreen?: boolean } },
) => {
  self.surface = e.surface

  if (e.viewport?.isFullscreen === true && !self.isSidebar) {
    self.isSidebar = true

    // A render cannot write `$.state`, so the pane opens from a timer. The
    // next tick opens it too, if this timer is refused.
    try {
      $.clock.after(0, () => void attempt($, self, 'pane', () => dock($, self)))
    } catch {
      // the tick does it
    }
  }
}

/** The command as an argument list. The default name is found through PATH.
 *  A session that the desktop app starts can have a PATH without the folder
 *  that uv or Homebrew installs into, so a file there wins. */
const locate = async ($: EngineInterface, self: Self) => {
  if (self.program !== undefined) {
    return self.program
  }
  const asked = words(self.option)

  if (asked.length === 1 && asked[0] === 'claude-focus' && self.home !== undefined) {
    const bin = join(self.home, '.local', 'bin')
    const files = self.isWindows
      ? [join(bin, 'claude-focus.exe')]
      : [join(bin, 'claude-focus'), '/opt/homebrew/bin/claude-focus', '/usr/local/bin/claude-focus']

    for (const file of files) {
      if (await $.fs.exists(file).catch(() => false)) {
        self.program = [file]

        return self.program
      }
    }
  }
  self.program = asked

  return self.program
}

/** Runs `claude-focus go | done | snooze <session>` and shows what it printed
 *  as a toast. The queue file changes at the engine's next poll. */
const act = async ($: EngineInterface, self: Self, verb: Verb, session: string) => {
  const args = verb === 'snooze' ? [verb, session, SNOOZE] : [verb, session]
  let line: string

  try {
    const ran = await $.process.run([...(await locate($, self)), ...args], { timeoutMs: RUN })

    line =
      ran.stdout.trim() ||
      (ran.stderr.trim().split('\n')[0] ?? '') ||
      (ran.exitCode === 0 ? '' : self.t.failed)
  } catch {
    line = self.t.cannotRun(words(self.option).join(' '))
  }

  if (line !== '') {
    $.ui.toast(cut(line, 300))
  }
}

/** The pane as a widget of the desktop app: what reads at a glance. Clicks
 *  may not reach a widget, so it has no buttons; the person expands it. */
const glance = ({ t }: Self, { Box, Text }: Ui, q: Queue, columns: number): RenderElement => {
  const top = q.need.find(row => row.session === q.top) ?? q.need[0]
  const width = Math.max(12, columns)

  if (q.off !== '') {
    return (
      <Box>
        <Text dimColor>{t.off}</Text>
      </Box>
    )
  }

  return (
    <Box flexDirection="column">
      <Text bold={top !== undefined} dimColor={top === undefined}>
        {top === undefined ? t.nothing : `${TITLE} · ${t.needYou(q.counts.need)}`}
      </Text>
      {top !== undefined && (
        <Text wrap="truncate-end">
          {cut(`${t.next}: ${top.name}${top.text === '' ? '' : `: ${top.text}`}`, width)}
        </Text>
      )}
      {q.counts.todo > 0 && <Text dimColor>{t.todos(q.counts.todo)}</Text>}
    </Box>
  )
}

/** The pane in full: the sections of the focus screen, every row a button
 *  that goes to its session. `columns` is the width of the pane's body. */
const full = (
  $: EngineInterface,
  self: Self,
  { Box, Text, Button }: Ui,
  q: Queue,
  columns: number,
): RenderElement => {
  const { t } = self
  const width = Math.max(24, columns)

  if (q.off !== '') {
    return (
      <Box flexDirection="column">
        <Text bold color="warning">
          {t.off}
        </Text>
        <Text dimColor>{t.why[q.off]}</Text>
      </Box>
    )
  }

  const head = (label: string, count: number) => <Text bold>{`${label} (${count})`}</Text>
  const under = (text: string, color?: 'warning') =>
    text !== '' && (
      <Box paddingLeft={INDENT}>
        <Text wrap="truncate-end" color={color} dimColor={color === undefined}>
          {cut(text, width - INDENT)}
        </Text>
      </Box>
    )
  const rest = (count: number, drawn: number) =>
    count > drawn && <Text dimColor>{t.more(count - drawn)}</Text>
  const small = (verb: 'done' | 'snooze', session: string) => (
    <Button key={`${verb}:${session}`} dimColor onPress={() => act($, self, verb, session)}>
      {verb === 'done' ? t.done : t.snooze}
    </Button>
  )
  // The row's first line, one button: a lead and the name in bold, then what
  // is said of the row, dim. The name keeps its room; the notes take what the
  // width leaves and are cut there.
  const title = (session: string, lead: string, name: string, notes: readonly string[]) => {
    const bold = `${lead}${cut(name, Math.max(8, width - lead.length - 12))}`
    const said = notes
      .filter(note => note !== '')
      .map(note => ` · ${note}`)
      .join('')
    const room = width - bold.length
    const tail = room < 6 ? '' : cut(said, room)

    return (
      <Button key={`go:${session}`} plain onPress={() => act($, self, 'go', session)}>
        {tail === '' ? [<Text bold>{bold}</Text>] : [<Text bold>{bold}</Text>, <Text dimColor>{tail}</Text>]}
      </Button>
    )
  }
  const mine = (session: string) => (session === q.me ? t.me : '')

  const need = (row: NeedRow) => (
    <Box flexDirection="column">
      <Box flexWrap="wrap" columnGap={2}>
        {title(row.session, row.priority === null ? '' : `${row.priority} `, row.name, [
          t.kind(row.kind),
          row.hasDialog ? t.dialog : '',
          mine(row.session),
        ])}
        {small('done', row.session)}
        {small('snooze', row.session)}
      </Box>
      {row.wakeUp !== null && under(row.wakeUp === '' ? t.wakeUp : `${t.wakeUp}: ${row.wakeUp}`, 'warning')}
      {under(row.text)}
    </Box>
  )
  const todo = (row: TodoRow) => (
    <Box flexDirection="column">
      <Box flexWrap="wrap" columnGap={2}>
        {title(row.session, '', row.name, [t.kind(row.kind), mine(row.session)])}
        {small('done', row.session)}
      </Box>
      {under(row.text)}
      {under(row.waitsFor === '' ? '' : t.waitsFor(row.waitsFor))}
    </Box>
  )
  const pending = (row: PendingRow) =>
    title(row.session, row.when === '' ? '' : `${row.when} `, row.name, [row.text, mine(row.session)])
  const names = (rows: readonly NameRow[], count: number) => (
    <Box flexWrap="wrap" columnGap={2}>
      {rows.map(row => (
        <Button key={`go:${row.session}`} plain dimColor onPress={() => act($, self, 'go', row.session)}>
          {cut(row.name, 24)}
        </Button>
      ))}
      {rest(count, rows.length)}
    </Box>
  )

  return (
    <Box flexDirection="column" rowGap={1}>
      <Box flexDirection="column">
        {head(t.need, q.counts.need)}
        {q.need.length === 0 && <Text dimColor>{t.nothing}</Text>}
        {q.need.map(need)}
        {rest(q.counts.need, q.need.length)}
      </Box>
      {q.todo.length > 0 && (
        <Box flexDirection="column">
          {head(t.todo, q.counts.todo)}
          {q.todo.map(todo)}
          {rest(q.counts.todo, q.todo.length)}
        </Box>
      )}
      {q.pending.length > 0 && (
        <Box flexDirection="column">
          {head(t.pending, q.counts.pending)}
          {q.pending.map(pending)}
          {rest(q.counts.pending, q.pending.length)}
        </Box>
      )}
      {q.working.length > 0 && (
        <Box flexDirection="column">
          {head(t.working, q.counts.working)}
          {names(q.working, q.counts.working)}
        </Box>
      )}
      {q.free.length > 0 && (
        <Box flexDirection="column">
          {head(t.free, q.counts.free)}
          {names(q.free, q.counts.free)}
        </Box>
      )}
    </Box>
  )
}

export const register: Register = (on, options) => {
  const self: Self = {
    t: texts(options.language),
    option: typeof options.command === 'string' ? options.command : '',
    timer: undefined,
    isTicking: false,
    home: undefined,
    folder: undefined,
    isWindows: false,
    program: undefined,
    version: null,
    shown: '',
    isOn: false,
    misses: 0,
    surface: null,
    isSidebar: false,
    isDocking: false,
    canMove: true,
    logged: new Map(),
  }
  const { t } = self

  on('session.start', async ($, e, next) => {
    // `/focus` is a command of Claude Code's own, so the pane's command has
    // the program's name. The short alias is dropped when another command
    // holds it, which would refuse the whole registration.
    try {
      await $.command.register({
        name: 'claude-focus',
        aliases: ['queue'],
        description: t.describe,
        immediate: true,
      })
    } catch {
      await attempt($, self, 'command', () =>
        $.command.register({ name: 'claude-focus', description: t.describe, immediate: true }),
      )
    }
    await start($, self)

    return next(e)
  })

  on('command.run', { command: 'claude-focus' }, async $ => {
    await start($, self)
    await update($, hasOpened, () => true)
    const opened = await $.ui.open({ id: PANE, title: TITLE, focus: true })

    return { text: opened.isPlaced ? t.opened : t.waits(opened.reason), isTextDisplayOnly: true }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    notice($, self, e)
    const ui = $.ui.resolve(e)
    const q = await read($, queue)

    return e.props.placement === 'widget'
      ? glance(self, ui, q, e.props.bodyColumns)
      : full($, self, ui, q, e.props.bodyColumns)
  })

  // The row above the prompt: shown while another session needs the user
  // more than this one. No row when no session needs them, when this session
  // is the top of the queue, or when no engine runs.
  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    notice($, self, e)
    const q = await read($, queue)
    const top = q.need.find(row => row.session === q.top) ?? q.need[0]

    if (e.props.hasSurvey || q.off !== '' || top === undefined || top.session === q.me) {
      return next(e)
    }
    const { Box, Text, Button } = $.ui.resolve(e)
    const lead = `${TITLE} · ${t.needYou(q.counts.need)} · ${t.next}: `
    const name = cut(top.name, 24)
    // The button takes its label, two brackets and two spaces, and a gap.
    const room = e.props.bodyColumns - lead.length - name.length - t.go.length - 7

    return (
      <Box columnGap={1}>
        <Text wrap="truncate-end">
          <Text dimColor>{lead}</Text>
          <Text bold>{name}</Text>
          {room > 4 && top.text !== '' && <Text dimColor>{`: ${cut(top.text, room)}`}</Text>}
        </Text>
        <Button key="next" onPress={() => act($, self, 'go', top.session)}>
          {t.go}
        </Button>
      </Box>
    )
  })
}

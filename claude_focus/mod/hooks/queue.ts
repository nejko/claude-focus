// The queue file as the mod reads it. The docstring of claude_focus/snapshot.py
// is the file's contract; this module turns the file's content into what the
// drawings show (types/index.d.ts). Nothing here touches `$`, so it is plain
// functions over plain data.

import type { Counts, NameRow, NeedRow, Off, PendingRow, Queue, TodoRow } from '../types'
import type { Texts } from './text'

export const VERSION = 1 // the file version this mod reads
export const STALE = 120_000 // ms: an older file is of an engine that stopped

const ROWS = 30 // the most rows kept of NEED YOU, YOUR TO-DOS and PENDING
const NAMES = 12 // the most names kept of WORKING and of FREE
const TEXT = 200 // the most characters kept of a row's text
const DAY = 86_400_000

type Json = Record<string, unknown>

const isObject = (value: unknown): value is Json =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const number = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null

/** The text cut to `max` characters, with an ellipsis where it was cut. */
export const cut = (text: string, max: number): string => {
  const chars = Array.from(text)

  return chars.length <= max ? text : `${chars.slice(0, Math.max(1, max - 1)).join('')}…`
}

/** A value of the file as one line of text: no line breaks, cut to `max`. */
const line = (value: unknown, max = TEXT): string =>
  typeof value === 'string' ? cut(value.replace(/\s+/g, ' ').trim(), max) : ''

/** The queue with no rows: no engine keeps the file (`off` says why). */
export const none = (me: string, off: Off): Queue => ({
  me,
  off,
  top: null,
  counts: { need: 0, todo: 0, pending: 0, working: 0, free: 0 },
  need: [],
  todo: [],
  pending: [],
  working: [],
  free: [],
})

const two = (n: number) => String(n).padStart(2, '0')

const midnight = (date: Date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()

/** Unix ms as local time: "14:30" today, "Tue 14:30" in the next six days,
 *  "3 Dec 14:30" for any other day. */
export const when = (ms: number, now: number, t: Texts): string => {
  const at = new Date(ms)
  const clock = `${two(at.getHours())}:${two(at.getMinutes())}`
  const days = Math.round((midnight(at) - midnight(new Date(now))) / DAY)

  if (days === 0) {
    return clock
  }

  return days > 0 && days < 7
    ? `${t.days[at.getDay()] ?? ''} ${clock}`
    : `${t.date(at.getDate(), at.getMonth())} ${clock}`
}

/** What the drawings show of the file's content `doc` (parsed JSON).
 *  `me` is this session's id and `now` the time in Unix ms. A file of another
 *  version, or one older than STALE, gives a queue with no rows. */
export const view = (doc: unknown, me: string, now: number, t: Texts): Queue => {
  if (!isObject(doc)) {
    return none(me, 'unreadable')
  }

  if (doc.version !== VERSION) {
    return none(me, 'version')
  }

  if (now - (number(doc.at) ?? 0) > STALE) {
    return none(me, 'stale')
  }

  const sections = isObject(doc.sections) ? doc.sections : {}
  // A row without a session id cannot be gone to: it is left out.
  const rows = (section: keyof Counts): (Json & { session: string })[] => {
    const list = sections[section]

    return Array.isArray(list)
      ? list.filter(
          (row): row is Json & { session: string } =>
            isObject(row) && typeof row.session === 'string' && row.session !== '',
        )
      : []
  }
  // A session in Claude Desktop goes by the name the app's sidebar shows.
  const name = (row: Json) => line(row.title, 60) || line(row.name, 60) || '?'
  const waited = (row: Json) => {
    const since = number(row.waiting_since)

    return since === null ? '' : t.waited(Math.max(0, now - since))
  }
  // A Claude Desktop session that does not run now (the file's `dormant`).
  const dormant = (row: Json): { isDormant?: true } => (row.dormant === true ? { isDormant: true } : {})
  const names = (section: 'working' | 'free'): NameRow[] =>
    rows(section)
      .slice(0, NAMES)
      .map(row => ({ session: row.session, name: name(row) }))

  const need: NeedRow[] = rows('need')
    .slice(0, ROWS)
    .map(row => {
      const priority = number(row.priority)

      return {
        session: row.session,
        name: name(row),
        kind: line(row.kind, 24),
        text: line(row.text),
        priority: priority === null ? null : Math.round(priority),
        hasDialog: row.dialog === true,
        wakeUp: isObject(row.wake_up) ? line(row.wake_up.reason, 80) : null,
        waited: waited(row),
        ...dormant(row),
      }
    })
  const todo: TodoRow[] = rows('todo')
    .slice(0, ROWS)
    .map(row => ({
      session: row.session,
      name: name(row),
      kind: line(row.kind, 24),
      text: line(row.text),
      waitsFor: line(row.waits_for, 80),
      waited: waited(row),
      ...dormant(row),
    }))
  const pending: PendingRow[] = rows('pending')
    .slice(0, ROWS)
    .map(row => {
      const wake = number(row.wake)

      return {
        session: row.session,
        name: name(row),
        when: wake === null ? '' : when(wake, now, t),
        text: row.dormant === true ? `${line(row.text)} · ${t.dormant}` : line(row.text),
      }
    })

  return {
    me,
    off: '',
    top: typeof doc.top === 'string' && doc.top !== '' ? doc.top : null,
    counts: {
      need: rows('need').length,
      todo: rows('todo').length,
      pending: rows('pending').length,
      working: rows('working').length,
      free: rows('free').length,
    },
    need,
    todo,
    pending,
    working: names('working'),
    free: names('free'),
  }
}

/** The option `command` as an argument list: words split at spaces, and a
 *  part in double quotes kept whole (for a path with spaces). There are no
 *  escapes, so a Windows path stays as written. Empty: `claude-focus`. */
export const words = (command: string): string[] => {
  const out: string[] = []
  let word = ''
  let isQuoted = false
  let isWord = false

  for (const char of command) {
    if (char === '"') {
      isQuoted = !isQuoted
      isWord = true
    } else if (!isQuoted && /\s/.test(char)) {
      if (isWord) {
        out.push(word)
      }
      word = ''
      isWord = false
    } else {
      word += char
      isWord = true
    }
  }

  if (isWord) {
    out.push(word)
  }

  return out.length === 0 || out[0] === '' ? ['claude-focus'] : out
}

/** Path parts joined with the separator that `folder` already uses. */
export const join = (folder: string, ...parts: string[]): string => {
  const separator = folder.includes('\\') && !folder.includes('/') ? '\\' : '/'

  return [folder.replace(/[\\/]+$/, ''), ...parts].join(separator)
}

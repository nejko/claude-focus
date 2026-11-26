// Tests of the plain functions in queue.ts: no hook runs here.

import { expect, test } from 'claude-code/testing'

import { cut, join, view, when, words } from './queue'
import { texts } from './text'

const NOW = new Date(2026, 10, 25, 10, 0).getTime() // a Wednesday, local time
const HOUR = 3_600_000
const en = texts('en')
const sl = texts('sl')

test('words splits the command option at spaces and keeps a quoted part whole', () => {
  expect(words('claude-focus')).toEqual(['claude-focus'])
  expect(words('  uvx   claude-focus ')).toEqual(['uvx', 'claude-focus'])
  expect(words('"C:\\Program Files\\focus\\claude-focus.exe" --quiet')).toEqual([
    'C:\\Program Files\\focus\\claude-focus.exe',
    '--quiet',
  ])
  expect(words('python3 -m claude_focus')).toEqual(['python3', '-m', 'claude_focus'])
  // Nothing set is the default.
  expect(words('')).toEqual(['claude-focus'])
  expect(words('   ')).toEqual(['claude-focus'])
})

test('join uses the separator of the folder it is given', () => {
  expect(join('/home/ana', '.claude-focus', 'queue.json')).toBe('/home/ana/.claude-focus/queue.json')
  expect(join('C:\\Users\\ana', '.claude-focus', 'mod')).toBe('C:\\Users\\ana\\.claude-focus\\mod')
  expect(join('C:\\Users\\ana\\', 'x')).toBe('C:\\Users\\ana\\x')
  expect(join('C:/Users/ana', 'x')).toBe('C:/Users/ana/x')
})

test('cut keeps a short text and ends a long one with an ellipsis', () => {
  expect(cut('notes', 5)).toBe('notes')
  expect(cut('a long name', 6)).toBe('a lon…')
})

test('when says the time today, the day in the next six days, the date after', () => {
  expect(when(NOW + 4 * HOUR + 30 * 60_000, NOW, en)).toBe('14:30')
  expect(when(NOW + 24 * HOUR, NOW, en)).toBe('Thu 10:00')
  expect(when(NOW + 24 * HOUR, NOW, sl)).toBe('čet 10:00')
  expect(when(NOW + 8 * 24 * HOUR, NOW, en)).toBe('3 Dec 10:00')
  expect(when(NOW + 8 * 24 * HOUR, NOW, sl)).toBe('3. 12. 10:00')
  // A time on an earlier day reads as a date, never as a coming weekday.
  expect(when(NOW - 24 * HOUR, NOW, en)).toBe('24 Nov 10:00')
})

test('view keeps what the drawings show and ignores what it does not know', () => {
  const q = view(
    {
      version: 1,
      at: NOW,
      top: 'a',
      later: 'a field of a later engine',
      sections: {
        need: [
          { session: 'a', name: 'notes', kind: 'decision', text: 'Send\nthe  offer?', priority: 70.5, dialog: true },
          { session: 'b', name: 'site', kind: 'question', text: 'x', wake_up: { reason: null } },
          { name: 'a row without a session' },
          'not a row',
        ],
        pending: [{ session: 'c', name: 'report', text: 'the build', wake: NOW + HOUR }],
      },
    },
    'b',
    NOW,
    en,
  )

  expect(q.off).toBe('')
  expect(q.me).toBe('b')
  expect(q.top).toBe('a')
  expect(q.counts).toEqual({ need: 2, todo: 0, pending: 1, working: 0, free: 0 })
  expect(q.need).toEqual([
    {
      session: 'a',
      name: 'notes',
      kind: 'decision',
      text: 'Send the offer?',
      priority: 71,
      hasDialog: true,
      wakeUp: null,
      waited: '',
    },
    {
      session: 'b',
      name: 'site',
      kind: 'question',
      text: 'x',
      priority: null,
      hasDialog: false,
      wakeUp: '',
      waited: '',
    },
  ])
  expect(q.pending).toEqual([{ session: 'c', name: 'report', when: '11:00', text: 'the build' }])
})

test('a row goes by the name Claude Desktop shows, and says how long it has waited', () => {
  const q = view(
    {
      version: 1,
      at: NOW,
      top: 'a',
      sections: {
        need: [{ session: 'a', name: 'front-desk-3f', title: 'Late check-out', text: 'x', waiting_since: NOW - 2 * HOUR }],
        todo: [{ session: 'b', name: 'invoices-9a', title: '', text: 'y', waiting_since: NOW - 5 * 60_000 }],
        working: [{ session: 'c', name: 'linen-2c', title: 'Linen order' }],
      },
    },
    'z',
    NOW,
    sl,
  )

  expect([q.need[0]?.name, q.need[0]?.waited]).toEqual(['Late check-out', 'čaka 2 h'])
  expect([q.todo[0]?.name, q.todo[0]?.waited]).toEqual(['invoices-9a', 'čaka 5 min'])
  expect(q.working[0]?.name).toBe('Linen order')
  expect([en.waited(20_000), en.waited(90 * 60_000), en.waited(50 * HOUR)]).toEqual(['waiting 1m', 'waiting 1h', 'waiting 2d'])
  expect(sl.waited(50 * HOUR)).toBe('čaka 2 d')
})

test('view gives no rows for a file that no engine keeps', () => {
  const sections = { need: [{ session: 'a', name: 'notes' }] }

  expect(view(null, 'b', NOW, en).off).toBe('unreadable')
  expect(view([], 'b', NOW, en).off).toBe('unreadable')
  expect(view({ version: 2, at: NOW, sections }, 'b', NOW, en).off).toBe('version')
  expect(view({ at: NOW, sections }, 'b', NOW, en).off).toBe('version')
  expect(view({ version: 1, sections }, 'b', NOW, en).off).toBe('stale')
  expect(view({ version: 1, at: NOW - 120_001, sections }, 'b', NOW, en)).toEqual({
    me: 'b',
    off: 'stale',
    top: null,
    counts: { need: 0, todo: 0, pending: 0, working: 0, free: 0 },
    need: [],
    todo: [],
    pending: [],
    working: [],
    free: [],
  })
  // Exactly two minutes old is still fresh.
  expect(view({ version: 1, at: NOW - 120_000, sections }, 'b', NOW, en).off).toBe('')
})

test('the kinds of the queue file as words: codes in English, Slovenian words for sl', () => {
  const codes = ['decision', 'action', 'review', 'login', 'info', 'nothing', 'question', 'your task']
  const more = ['check', 'wait', 'snoozed', 'later', 'busy', 'shells', 'scoring', 'done', 'seen']

  for (const code of [...codes, ...more, '', 'something new']) {
    expect(en.kind(code)).toBe(code)
  }
  expect(codes.map(sl.kind)).toEqual([
    'odločitev',
    'opravilo',
    'pregled',
    'prijava',
    'obvestilo',
    'nič',
    'vprašanje',
    'tvoja naloga',
  ])
  expect(more.map(sl.kind)).toEqual([
    'preverjanje',
    'čakanje',
    'odloženo',
    'pozneje',
    'dela',
    'v ozadju',
    'ocenjujem',
    'opravljeno',
    'videno',
  ])
  // A kind that a later engine adds shows as it is.
  expect(sl.kind('something new')).toBe('something new')
  expect(sl.kind('')).toBe('')
})

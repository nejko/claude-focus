// Every text the mod shows, in English and in Slovenian. The option
// `language` picks the table; a value that is neither reads as English.

import type { Off } from '../types'

export type Texts = {
  need: string
  todo: string
  pending: string
  working: string
  free: string
  /** The two quiet actions of a card, as drawn: done, and snooze for an hour. */
  done: string
  snooze: string
  /** Marks on a row. */
  me: string
  dialog: string
  /** A Claude Desktop session that does not run now. */
  dormant: string
  wakeUp: string
  waitsFor: (what: string) => string
  /** Under an empty NEED YOU. */
  nothing: string
  more: (n: number) => string
  /** The row above the prompt: `claude-focus · 2 need you · next: notes: ...`. */
  needYou: (n: number) => string
  /** The widget's last line. */
  todos: (n: number) => string
  next: string
  go: string
  /** No engine keeps the queue file, and why. */
  off: string
  why: Record<Exclude<Off, ''>, string>
  /** The slash command. */
  describe: string
  opened: string
  waits: (reason: string) => string
  /** A command that could not start, or failed and said nothing. */
  cannotRun: (program: string) => string
  failed: string
  /** Sunday first, as Date.getDay counts. */
  days: readonly string[]
  /** A day more than six days away. */
  date: (day: number, month: number) => string
  /** A row's kind, a code in the queue file (snapshot.py: kind), as a word. */
  kind: (code: string) => string
  /** Over the session that needs the user most, in the widget. */
  kicker: string
  /** A card's button that goes to its session. */
  goNow: string
  /** The terminal's line on the keys under the pane. */
  keys: string
  /** How long a row has waited for the user, from milliseconds. */
  waited: (ms: number) => string
  /** What the priority bar says to a reader that cannot see it. */
  priority: (value: number) => string
}

/** A length of time, short: under an hour in minutes, under two days in
 *  hours, else in days; at least a minute. */
const span = (ms: number, minutes: string, hours: string, days: string) => {
  const minute = Math.max(1, Math.floor(ms / 60_000))

  if (minute < 60) {
    return `${minute}${minutes}`
  }
  const hour = Math.floor(minute / 60)

  return hour < 48 ? `${hour}${hours}` : `${Math.floor(hour / 24)}${days}`
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

const en: Texts = {
  need: 'NEED YOU',
  todo: 'YOUR TO-DOS',
  pending: 'PENDING',
  working: 'WORKING',
  free: 'FREE',
  done: '✓',
  snooze: '+1h',
  me: 'this session',
  dialog: 'dialog open',
  dormant: 'not running',
  wakeUp: 'wake-up not sent',
  waitsFor: what => `waiting for ${what}`,
  nothing: 'Nothing needs you now.',
  more: n => `+${n} more`,
  needYou: n => (n === 1 ? '1 needs you' : `${n} need you`),
  todos: n => (n === 1 ? '1 to-do' : `${n} to-dos`),
  next: 'next',
  go: 'go',
  off: 'claude-focus is not running',
  why: {
    missing: 'There is no queue file yet. Start claude-focus on this computer.',
    unreadable: 'The queue file cannot be read.',
    version: 'The queue file is of another version. Update this plugin.',
    stale: 'The queue file is old: the claude-focus service has stopped.',
  },
  describe: 'Show the claude-focus queue in a pane',
  opened: 'The claude-focus pane is open.',
  waits: reason => `The claude-focus pane is open, but not shown: ${reason}`,
  cannotRun: program => `Cannot run ${program}. Set the option "command" of the claude-focus plugin.`,
  failed: 'The command failed.',
  days: ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'],
  date: (day, month) => `${day} ${MONTHS[month] ?? ''}`,
  kind: code => code,
  kicker: 'NEXT',
  goNow: 'Go',
  keys: 'Keys: ctrl+x tab or a click takes them into the queue · 1–9 go to that card · Tab and arrows move, Enter presses · Esc back to the prompt',
  waited: ms => `waiting ${span(ms, 'm', 'h', 'd')}`,
  priority: value => `priority ${value}`,
}

/** The kinds that the queue file names, in Slovenian. A code that is not
 *  here shows as it is. */
const KINDS_SL: Record<string, string> = {
  decision: 'odločitev',
  action: 'opravilo',
  review: 'pregled',
  login: 'prijava',
  info: 'obvestilo',
  nothing: 'nič',
  question: 'vprašanje',
  'your task': 'tvoja naloga',
  check: 'preverjanje',
  wait: 'čakanje',
  snoozed: 'odloženo',
  later: 'pozneje',
  busy: 'dela',
  shells: 'v ozadju',
  scoring: 'ocenjujem',
  done: 'opravljeno',
  seen: 'videno',
}

const sl: Texts = {
  need: 'ČAKAJO NATE',
  todo: 'TVOJE NALOGE',
  pending: 'ČAKAJO',
  working: 'DELAJO',
  free: 'PROSTE',
  done: '✓',
  snooze: '+1 h',
  me: 'ta seja',
  dialog: 'odprt dialog',
  dormant: 'ne teče',
  wakeUp: 'bujenje ni poslano',
  waitsFor: what => `čaka na: ${what}`,
  nothing: 'Nič te ne potrebuje.',
  more: n => `in še ${n}`,
  needYou: n => `čakajo nate: ${n}`,
  todos: n => `tvoje naloge: ${n}`,
  next: 'naslednja',
  go: 'pojdi',
  off: 'claude-focus ne teče',
  why: {
    missing: 'Datoteke z vrsto še ni. Zaženi claude-focus na tem računalniku.',
    unreadable: 'Datoteke z vrsto ni mogoče prebrati.',
    version: 'Datoteka z vrsto je druge različice. Posodobi ta vtičnik.',
    stale: 'Datoteka z vrsto je stara: storitev claude-focus se je ustavila.',
  },
  describe: 'Pokaži vrsto claude-focus v podoknu',
  opened: 'Podokno claude-focus je odprto.',
  waits: reason => `Podokno claude-focus je odprto, a ni prikazano: ${reason}`,
  cannotRun: program => `Ukaza ${program} ni mogoče zagnati. Nastavi možnost »command« vtičnika claude-focus.`,
  failed: 'Ukaz ni uspel.',
  days: ['ned', 'pon', 'tor', 'sre', 'čet', 'pet', 'sob'],
  date: (day, month) => `${day}. ${month + 1}.`,
  kind: code => KINDS_SL[code] ?? code,
  kicker: 'NASLEDNJA',
  goNow: 'Pojdi',
  keys: 'Tipke: ctrl+x tab ali klik jih prestavi v vrsto · 1–9 pojdi na to kartico · Tab in puščice premik, Enter pritisk · Esc nazaj v poziv',
  waited: ms => `čaka ${span(ms, ' min', ' h', ' d')}`,
  priority: value => `prioriteta ${value}`,
}

export const texts = (language: unknown): Texts => (language === 'sl' ? sl : en)

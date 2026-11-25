// Every text the mod shows, in English and in Slovenian. The option
// `language` picks the table; a value that is neither reads as English.

import type { Off } from '../types'

export type Texts = {
  need: string
  todo: string
  pending: string
  working: string
  free: string
  /** The two small actions of a row. */
  done: string
  snooze: string
  /** Marks on a row. */
  me: string
  dialog: string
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
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

const en: Texts = {
  need: 'NEED YOU',
  todo: 'YOUR TO-DOS',
  pending: 'PENDING',
  working: 'WORKING',
  free: 'FREE',
  done: 'done',
  snooze: 'snooze 1h',
  me: 'this session',
  dialog: 'dialog open',
  wakeUp: 'wake-up not sent',
  waitsFor: what => `waits for ${what}`,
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
  done: 'opravljeno',
  snooze: 'odloži 1 h',
  me: 'ta seja',
  dialog: 'odprt dialog',
  wakeUp: 'bujenje ni poslano',
  waitsFor: what => `čaka na: ${what}`,
  nothing: 'Zdaj nič ne čaka nate.',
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
}

export const texts = (language: unknown): Texts => (language === 'sl' ? sl : en)

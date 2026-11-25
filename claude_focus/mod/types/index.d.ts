// What the mod keeps in `$.state`: the queue as the pane and the band draw it.
// The timer writes it from ~/.claude-focus/queue.json (hooks/queue.ts), and
// only when something a drawing shows has changed.

/** Why no queue shows: '' while an engine keeps the file. */
export type Off = '' | 'missing' | 'unreadable' | 'version' | 'stale'

/** A row of NEED YOU. */
export type NeedRow = {
  session: string
  name: string
  kind: string
  text: string
  /** Rounded; null when the file gave none. */
  priority: number | null
  /** The session shows a dialog and can do nothing until it is answered. */
  hasDialog: boolean
  /** The reason of a wake-up that was not sent ('' when it has none); null: no such wake-up. */
  wakeUp: string | null
}

/** A row of YOUR TO-DOS. */
export type TodoRow = {
  session: string
  name: string
  kind: string
  text: string
  /** What the session waits for meanwhile, or ''. */
  waitsFor: string
}

/** A row of PENDING. `when` is the wake time as text, in local time. */
export type PendingRow = {
  session: string
  name: string
  when: string
  text: string
}

/** A row of WORKING or FREE. */
export type NameRow = { session: string; name: string }

export type Counts = {
  need: number
  todo: number
  pending: number
  working: number
  free: number
}

export type Queue = {
  /** The id of the session the mod runs in. */
  me: string
  off: Off
  /** The session that `claude-focus go` goes to, or null. */
  top: string | null
  /** How many rows each section has in the file; the lists below can be cut. */
  counts: Counts
  need: NeedRow[]
  todo: TodoRow[]
  pending: PendingRow[]
  working: NameRow[]
  free: NameRow[]
}

declare module 'claude-code' {
  interface PluginState {
    'focus-queue': {
      queue: Shaped<Queue>
      /** True once the mod has opened the pane by itself in this session. */
      hasOpened: boolean
    }
  }
}

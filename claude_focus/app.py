"""The focus screen: every session in sections (the selected row, by default
the one that needs the user most, is highlighted), the free terminals, and the
keys. Runs in its own iTerm window or herdr pane. It also runs the waker for
pending waits. The terminal is behind a bridge (iterm.py, herdr.py)."""
import asyncio
import datetime as dt
import json
import os
import shutil
import sys
import threading
import time

from . import costs, folders, look
from . import pending as pend
from . import queue as q
from . import __version__, asks, history, restore, scorer, sessions as sessions_mod, store, system, terminal
from . import desktop, lang, snapshot, themes, update, watch
from . import health
from . import sleep as sleeping
from . import realm, tabname, wakefail
from .look import B, R, bg, fg, fit, mix, width
from .screen import EMPTY, OTHER
from .terminal import shell_name, start_command

FOCUS_BAR = "\033[1;30;42m"  # the title bar while this window has the keys: bold black on green
# A status must hold this long before it is scored. A Claude score costs
# about $0.010, a jev score about $0.0001, so jev may score one that changes again.
STABLE_SECONDS = {"jev": 4, "claude": 15}
STATUS_FILE = os.path.join(store.DIR, "engine.json")
TUI_FILE = restore.TUI_FILE
BIN = shutil.which("claude-focus") or os.path.join(  # installed, else run from the checkout
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "claude-focus")
RESCORE_AFTER_H = 12      # rescore a waiting session twice a day
# After a failed score, wait this long before that session is scored again.
# Without it every poll retried: 1,377 failed jev calls in one hour while the
# Mac had no DNS (2026-11-06, 22:40 to 22:47).
SCORE_RETRY_S = 30
CHECK_TIMEOUT = 120       # seconds for one pending check command
SNAPSHOT_SECONDS = 10     # how often the engine saves the layout for a restore
ANSWER_POLL = 0.4         # seconds between two looks at a dialog the user went to answer
SEEN_WRITE_SECONDS = 30   # while the user stays in one pane, how often its "seen" time is written
SEEN_KEEP_DAYS = 14
BLOCKED_KEEP_H = 24       # hours that a wake-up held back by a dialog may still go (retry_wakeups)
ENDED_GRACE = 60          # seconds after a session ended in which its pane must be back at a bare shell
DORMANT_START_S = 45      # how long a woken Claude Desktop session may take to start (_wake_dormant)
PASS_ON_S = 600           # a question the user went to is passed on once its Desktop session runs, within this
SHELL_START_POLLS = 20    # x 0.5 s: how long a wake-up waits for a pane whose shell is starting
REDRAW_EVERY_S = 300      # at most one Ctrl-L (a full redraw) per session in this long (_readable)
BRANCH_RENAME_EVERY_S = 30  # how often _rename_branch tries again while the branch's prompt is not free
EVENT_PAUSE = 0.3         # seconds: a burst of terminal or file events (watch_events, watch.py) makes one poll
TERMINAL_CHECK = 60       # seconds between two looks of the service at which terminal runs the sessions
TERMINAL_CHECK_DESKTOP = 5  # the same while it drives no terminal (desktop.Bridge): one that starts takes over soon

KIND_LABEL = {"decision": "decision", "action": "action", "login": "login",
              "review": "review", "info": "info", "nothing": "nothing"}
# How a session starts in a folder where Claude Code ran before (the step
# after the folder picker): key, label, what follows new_session_command.
START_KINDS = [("n", "New session", ""), ("c", "Continue the last session", " --continue"),
               ("r", "Resume an earlier session", " --resume")]  # --resume: Claude Code's own list
# ask_nudge: the kinds of score that leave the user something to answer or do,
# how long one session waits for its next reminder, and the reminder.
NUDGE_KINDS = ("decision", "action", "review", "login")
NUDGE_PAUSE_S = 1800
NUDGE_TEXT = lang.TEXTS["nudge"]["en"]  # sent in the configured language (lang.text("nudge"))
# The settings that i shows and changes (config.json), in this order: key,
# its kind (bool, str, a list of choices where "" is off, or "themes"), and
# what it does. The rest of the config is for the file (README, Configuration).
SETTINGS = [
    ("user_name", str, "how sessions and the scorer call you"),
    ("confirm_close", bool, "x asks y before it closes a session"),
    ("ask_nudge", bool, "remind a session to ask with AskUserQuestion when its text leaves you a decision"),
    ("return_after_answer", bool, "back here after you answer a session's question"),
    ("zoom", bool, "Enter maximizes the session's pane"),
    ("only_reachable", bool, "show only the sessions Enter can go to (a): not those in another terminal"),
    ("auto_profiles", bool, "iTerm2: free terminals turn green, and back, by themselves"),
    ("hotkeys", bool, "iTerm2: global keys ⌃⌥N and ⌃⌥F (when this screen opens again)"),
    ("cmd_tab_home", bool, "iTerm2: ⌘Tab to iTerm2 opens this screen; a click on a window opens that window"),
    ("scorer", ["jev", "claude"], "who scores the sessions (jev needs a TypeSafe or OpenRouter key)"),
    ("ask_model", ["claude-haiku-5-5", ""], "with jev: the model that writes the one-line request"),
    ("history_model", ["claude-haiku-5-5", ""], "the model that describes past sessions for the search"),
    ("view", list(realm.VIEWS), "which sessions the list shows: all, work or personal (key v)"),
    ("realm_model", ["claude-haiku-5-5", ""], "the model that sorts sessions into work and personal (key w overrides)"),
    ("check_updates", bool, "look on PyPI once a day for a new version"),
    ("auto_update", bool, "install a new version by itself: at night or after logon, never while a session works"),
    ("claude_md_notice", bool, "tell a session when ~/.claude/CLAUDE.md changed"),
    ("wake_check_output", bool, "put a check's output into its wake-up message"),
    ("deep_after_days", [7, 3, 14, 30, 0], "a wait or snooze further away than this leaves PENDING for deep "
                                          "snooze (key l shows it; 0 = never)"),
    ("sleep_after_min", [0, 10, 30, 60], "end a PENDING or FREE session after this many idle minutes to free "
                                         "memory, and resume it when it is needed (0 = off)"),
    ("new_session_command", str, "what a new session from a free terminal runs"),
    ("theme", "themes", "the look of this screen (t and T try them)"),
]
SECTIONS = [("need", "NEED YOU"), ("todo", "YOUR TO-DOS"), ("pending", "PENDING"),
            ("working", "WORKING"), ("free", "FREE"), ("terminals", "AVAILABLE TERMINALS")]
COUNT_LABEL = {"need": "need you", "todo": "to-do", "pending": "pending", "working": "working",
               "free": "free", "terminals": "terminals"}
HIGH, MID = 80, 60        # priorities shown in red and in amber
PRIORITY_CELLS = 8        # the length of a priority bar at 100
PATH_CELLS = 40           # the widest folder column; a longer path keeps its end


def fmt_wait(h):
    """Hours as 37m, 5h20m, 1.9d or 12d: at most 6 columns."""
    if h < 1:
        return f"{int(h * 60)}m"
    if h < 24:
        return f"{int(h)}h{int((h % 1) * 60):02d}m"
    return f"{h / 24:.1f}d" if h < 240 else f"{int(h / 24)}d"


def fmt_when(ms):
    t = dt.datetime.fromtimestamp(ms / 1000)
    now = dt.datetime.now()
    if t.date() == now.date():
        return t.strftime("%H:%M")
    if (t.date() - now.date()).days < 7:
        return t.strftime("%a %H:%M")
    return t.strftime("%d %b %H:%M")


def ago(t):
    """Unix s as "now" or "5h20m ago"."""
    return "now" if time.time() - t < 60 else f"{fmt_wait((time.time() - t) / 3600)} ago"


def new_session_score(s):
    """The score of a session without a transcript: Claude Code writes it
    with the first message, so nothing was said and nothing is asked. No
    scorer runs: the pane can still show the session that ran there before,
    which the scorer took for this one's request (2026-11-10)."""
    return {"priority": 1, "kind": "nothing", "ask": "New session: nothing said yet", "effort_min": 0,
            "deadline": "", "pending_until": "", "level": 0, "level_p": 1.0, "company": "", "confidence": 1.0,
            "cost_usd": None, "model": "none", "scored_for": s["statusSince"], "scored_at": int(time.time() * 1000)}


def marked(text, words, tone, match):
    """Plain text in tone, every place where one of the words (lower case)
    occurs in match."""
    low, on = text.lower(), set()
    for w in words:
        i = low.find(w)
        while i >= 0:
            on.update(range(i, i + len(w)))
            i = low.find(w, i + len(w))
    return "".join(f"{match if i in on else tone}{c}{R}" for i, c in enumerate(text))


def short_path(path):
    home = os.path.expanduser("~")
    inside = path == home or (path or "").startswith((home + "/", home + os.sep))
    return "~" + path[len(home):] if inside else path or "?"


def work_label(s):
    label = {"busy": "working", "shell": "waiting for its background shells"}.get(
        s["status"], s["status"])
    return label + (" (background session)" if s.get("kind") in ("bg", "background") else "")


_pid_alive = system.pid_alive


def log_status_changes(before, after):
    """One log line for each session whose status changed since the last poll,
    and for each that started or ended, so a row that stayed too long in one
    place can be explained later. Nothing on the first poll (no list yet).
    A start names the pid, entrypoint and folder: sessions named data-xx came
    and went in 1 to 3 s, up to 532 times an hour (2026-10-24), from no known
    source."""
    if not before:
        return
    old = {s["key"]: s for s in before}
    new = {s["key"]: s for s in after}
    for key, s in new.items():
        was = old.get(key)
        if was is None:
            store.log(f"status {s.get('name')}: started, {s['status']} "
                      f"(pid {s.get('pid')}, {s.get('entrypoint')}, {s.get('cwd')})")
        elif was["status"] != s["status"]:
            # How long after Claude Code's own time of the change the poll saw it
            lag = f" (+{time.time() - s['statusSince'] / 1000:.2f} s)" if s.get("statusSince") else ""
            store.log(f"status {s.get('name')}: {was['status']} -> {s['status']}{lag}")
    for key in old.keys() - new.keys():
        store.log(f"status {old[key].get('name')}: ended")


# Windows: msvcrt.getwch gives an arrow key as \xe0 (or \x00) and a letter
WIN_KEYS = {"H": "\x1b[A", "P": "\x1b[B", "M": "\x1b[C", "K": "\x1b[D"}


def win_keys(getwch, kbhit):
    """One read from the Windows console: a key, and the keys that came with
    it (an escape sequence that the console passes through as characters),
    in the form tokens() splits. Ctrl-C ends the focus screen, as on a Unix
    terminal."""
    out = ""
    while True:
        c = getwch()
        if c in ("\x00", "\xe0"):
            out += WIN_KEYS.get(getwch(), "")
        elif c == "\x03":
            raise KeyboardInterrupt
        else:
            out += c
        if not kbhit():
            return out


def _read_keys_windows(loop, keyq):
    """A thread: put the console's keys into keyq (Windows has no add_reader
    for the console)."""
    import _thread
    import msvcrt
    while True:
        try:
            data = win_keys(msvcrt.getwch, msvcrt.kbhit)
        except KeyboardInterrupt:
            _thread.interrupt_main()
            return
        if data:
            loop.call_soon_threadsafe(keyq.put_nowait, data)


def tokens(data):
    """Split one read from stdin into keys: arrow keys arrive as ESC [ A."""
    out, i = [], 0
    while i < len(data):
        if data[i] == "\x1b" and data[i + 1:i + 2] in ("[", "O") and i + 2 < len(data):
            out.append(data[i:i + 3])
            i += 3
        else:
            out.append(data[i])
            i += 1
    return out


class App:
    """One class, two roles. The ENGINE (whoever holds the engine lock: the
    background service, or else the first focus window) scores sessions,
    runs the waker and owns the hotkeys. Every focus window is a VIEW of the
    shared state. `headless` = the background service: engine only, no screen.
    `passive` = a one-off command (`claude-focus go`): a view, never the engine.
    `bridge` = the terminal (iterm.Bridge or herdr.Bridge; see terminal.py)."""

    def __init__(self, bridge, headless=False, passive=False):
        self.headless = headless
        self.passive = passive
        self._tasks = set()  # background tasks, kept until they end (_spawn)
        self.cfg = store.load_config()
        self.bridge = bridge
        self.sessions = []        # the live sessions, then a row for each asleep one (sleep.rows)
        self.live = []            # the live sessions only (sessions.list_sessions)
        self.awake_why = {}       # session id -> (status stamp, Unix s, why it stays awake) from its transcript
        self.view = None
        self.elsewhere = 0        # sessions that "only_reachable" leaves out of the view
        self.scoring = set()      # state keys being scored now
        self.score_failed = {}    # state key -> time of its last failed score (SCORE_RETRY_S)
        self.realm_tried = {}     # state key -> when the model last sorted it (realm.RETRY_S)
        self.sorting = False      # a realm.classify call runs (one at a time)
        self.show_deep = False    # l: the list shows the rows in deep snooze (queue.deep)
        self.probing = False      # scorer.probe runs (no session to score after an outage)
        self.checking = set()     # session ids whose pending check runs now
        self.sem = asyncio.Semaphore(self.cfg["scorer_parallel"])
        self.mode = "main"        # main | snooze | snooze_time | priority | restore | folders | close | settings
        self.buf = ""
        self.msg = ""
        self.msg_until = 0
        self.sel = None           # state key of the selected row; None = top
        self.last_frame = None
        self.engine = None        # engine lock file while this process is the engine
        self.remote = {}          # the other engine's status (engine.json) when we are a view
        self.last_status = None
        self.last_queue = None    # what queue.json holds (snapshot.py), as this engine wrote it
        self.queue_error = None   # why the last write of queue.json failed (logged once)
        self.wake = asyncio.Event()
        self.poll_now = asyncio.Event()  # set by terminal and file events: poll before poll_seconds pass
        self.polled = False
        self.run_id = None        # start time of the running iTerm2 (the engine's run)
        self.snap_at = 0
        self.snap_sig = None
        self.prev_layout = None   # the last layout of the previous iTerm2 run
        self.restore_handled = None
        self.restore_lines = []
        self.answer_watch = None  # the task that waits for an answer (see _return_after_answer)
        self.focused = False      # this window has the keys (green title bar)
        self.typed_check = {}     # session id -> the statusSince whose transcript was read (pending_tick)
        self.seen_sid = None      # the session whose pane had the user's keys at the last poll
        self.seen_written = 0     # Unix ms of the last write of state["seen"]
        self.desktop_seen = {}    # session id -> the Claude Desktop focus time written to state["seen"]
        self.terminals = []       # the free terminals (see _free_terminals); only a focus window reads them
        self.claude_panes = {}    # iterm session id -> (session name, Unix s last seen) of panes that ran a session
        self.pal = look.DARK      # the colors now: config "theme" for the terminal's appearance
        self.appearance = "dark"  # the terminal's appearance (bridge.theme)
        self.theme_was = None     # the theme from before the preview (theme_step)
        self.pick = None          # the folder picker: {"term": free terminal, "sel": row}
        self.folders = []         # its folders (see folders.candidates)
        self.matches = []         # the folders that match what the user typed (self.buf)
        self.new_folder = None    # the folder it can create from what the user typed (folders.new_folder)
        self.hits = []            # the past sessions that match it (history.search), below the folders
        self.hit_seq = 0          # the newest search: an older one that ends later is dropped
        self.closing = None       # the session that x asks to close (mode "close")
        self.index_proc = None    # `claude-focus index` while it runs (the engine starts it, _index_tick)
        self.index_at = 0         # Unix s when it last started
        self.prune_at = 0         # Unix s when the mod's old files were last removed (desktop.prune)
        self.update_v = None      # a newer version on PyPI that U installs (update.available)
        self.update_checking = False
        self.install = update.install_kind()  # how this copy was installed; a checkout is never updated
        self.started = time.time()  # when this process started: auto_update may run right after a logon
        self.relaunched = False     # the focus screen was opened again after an automatic update
        self.cfg_mtime = store.config_mtime()  # of the config that self.cfg was read from (poll reads it again)
        self.set_sel, self.set_edit = 0, False  # the settings screen (i): its selected row, typing a value
        self.query = ""           # what the user types after / (mode "find"): marked in every row
        self.naming = set()       # herdr tab ids whose name is being made now (_name_tabs)
        self.redrawn = {}         # state key -> Unix s of its last Ctrl-L (_readable)
        self.branch_tries = {}    # session id -> (Unix s, why) of the last /rename try (_rename_branch)

    # ---- data -------------------------------------------------------------

    def _reload_config(self):
        """config.json changed (the settings screen, or by hand): in use at once."""
        if store.config_mtime() != self.cfg_mtime:
            self.cfg_mtime, self.cfg = store.config_mtime(), store.load_config()

    async def poll(self):
        self._reload_config()
        rows = await asyncio.get_event_loop().run_in_executor(None, sessions_mod.list_sessions)
        if rows is not None:
            sleeping.keep_names(store.load_state(), rows)
            if self.engine:
                log_status_changes(self.live, rows)
            self.live = rows
        await self.bridge.refresh()
        if self.engine:
            await self._sleep_bookkeeping(store.load_state())
        state = store.load_state()
        self.sessions = self.live + sleeping.rows(state, self.live) + desktop.dormant_rows(state, self.live)
        if not self.headless and not self.passive:
            self.terminals = await self._free_terminals()
            self.appearance = await self.bridge.theme()
            self.pal = look.palette(self.appearance, self.cfg["theme"])
        # The service is the preferred engine. A focus window is the engine
        # only while no service runs, and it hands the role back when one does.
        if self.engine and not self.headless and pend.service_alive():
            self.engine.close()
            self.engine = None
            store.log(f"engine handed to the service (window pid {os.getpid()})")
        elif self.engine is None and not self.passive and (self.headless or not pend.service_alive()):
            self.engine = pend.take_engine_lock()
            if self.engine:
                self._start_engine()
        if self.engine:
            self._note_seen()
            if self.cfg["auto_profiles"] and self.bridge.profiles:
                try:
                    await self._recolor_panes()
                except Exception as ex:  # never let it break the waker
                    store.log(f"profile switch error: {ex!r}")
            self._follow_parked()
            await self._follow_branches()
            await self._name_tabs(store.load_state())
            await self._wake_on_visit()
            await self.pending_tick(store.load_state())
        state = store.load_state()
        self.restore_handled = state.get("restore_handled")
        self.update_v = update.available(state, self.install)
        if self.engine:
            if self.cfg["check_updates"] and self.install != "checkout" and update.due(state) \
                    and not self.update_checking:
                self.update_checking = True
                asyncio.ensure_future(self._update_check())
            self._reset_skips(state)
            await self._relaunch_focus(state)
            await self._auto_update(state)
            self._take_rescore_requests(state)
            await self.retry_wakeups(state)
            self._pass_on_asks(store.load_state())
            await self.wake_failures(store.load_state())
            if self.bridge.restores:
                await self._snapshot_tick(state)
        self.view = q.classify(self.sessions, state, dt.datetime.now(), self.cfg)
        self.view["terminals"] = self.terminals
        if self.engine:
            await self._sleep_tick(state)
            self._schedule_scores(state)
            self._schedule_realm(state)
            await self._index_tick()
            self._write_status()
            self._write_queue()
            if time.time() - self.prune_at > 600:  # the mod's files of ended sessions, every 10 min
                self.prune_at = time.time()
                desktop.prune()
            if self.cfg["herdr_sidebar"] and self.bridge.sidebar:
                await self.bridge.report(self._marks())
        else:
            self._read_status()
        self.polled = True

    def _start_engine(self):
        store.log(f"engine started ({'background service' if self.headless else 'focus window'}, "
                  f"{self.bridge.label}, pid {os.getpid()})")
        if not self.bridge.restores:
            return  # herdr keeps its own layout and resumes the sessions in it
        self.run_id = restore.iterm_run()
        try:
            restore.prune(self.run_id)
        except OSError as ex:
            store.log(f"layouts not pruned: {ex!r}")
        self._spawn(self._guard("auto restore", self._auto_restore()))

    async def _auto_restore(self):
        """After a restart prepared with `claude-focus reboot`: open the saved
        layout without a key press (once; see restore.auto)."""
        await asyncio.sleep(restore.AUTO_RESTORE_DELAY)
        if await restore.auto(self.bridge.conn, self.run_id, self.flash):
            self.wake.set()

    async def _snapshot_tick(self, state):
        """Save the layout, so a restore can open it after a crash."""
        if time.time() - self.snap_at < SNAPSHOT_SECONDS:
            return
        self.snap_at = time.time()
        try:
            snap = await restore.take(self.bridge, self.live, state)
            self.snap_sig = restore.record(snap, self.run_id, self.snap_sig)
        except Exception as ex:  # never let the snapshot break the poll
            store.log(f"snapshot error: {ex!r}")

    async def _home_on_return(self):
        """⌘Tab to iTerm2 opens the focus screen, not the window that was in
        front last (config "cmd_tab_home", Nejc's wish of 2026-12-08). A
        click on a window still opens that window (iterm.keyboard_return)."""
        if not self.cfg.get("cmd_tab_home"):
            return
        own = self.bridge.own_pane()
        if not own or await self.bridge.has_focus(own):
            return
        store.log("⌘Tab to iTerm2: the focus screen comes to the front")
        await self.bridge.activate_own()

    def _start_hotkeys(self):
        """Optional (config "hotkeys"). Only a focus window registers them:
        from the background service they did not reach iTerm2. herdr has key
        bindings of its own instead (setup adds them: `claude-focus go`,
        `claude-focus show`)."""
        if self.headless or not self.cfg.get("hotkeys") or not self.bridge.hotkeys:
            return
        self._spawn(self._guard("hotkeys", self.bridge.watch_hotkeys({
            self.cfg["hotkey_go"]: self.go_top,
            self.cfg["hotkey_focus_window"]: self.show_focus_window,
        })))

    async def _update_check(self):
        """Once a day, the engine asks PyPI for the newest version (update.py)."""
        try:
            await asyncio.get_event_loop().run_in_executor(None, update.check)
        except Exception as ex:  # never let it break the poll
            store.log(f"update check error: {ex!r}")
        finally:
            self.update_checking = False

    async def _auto_update(self, state):
        """Config "auto_update": install a new version by itself (update.auto_due):
        close the focus screen, start the update script detached (update.spawn),
        and on Windows end this engine and its supervisor, whose files the
        install replaces. setup --yes in the script starts the new service,
        which opens the focus screen again (_relaunch_focus)."""
        if not self.cfg.get("auto_update") or not self.update_v or not self.headless:
            return  # only the service: a focus window that is the engine for a while never installs
        busy = any(s["status"] == "busy" for s in self.live)
        if not update.auto_due(state, self.update_v, self.install, busy, dt.datetime.now().hour,
                               time.time() - self.started):
            return
        v, now_ms = self.update_v, int(time.time() * 1000)
        pane = await self._close_focus_screen()

        def fn(st):
            rec = st.setdefault("update", {})
            rec.update(auto_version=v, auto_at=now_ms)
            if pane:
                rec["relaunch"] = {"pane": pane, "at": now_ms}
        store.update_state(fn)
        store.log(f"update: installing {v} by itself (auto_update, {self.install})")
        update.spawn(self.install)
        if system.WINDOWS:
            from . import winservice
            winservice.stop_supervisor()
            raise SystemExit("automatic update: the update script installs the new version and starts the service")

    async def _close_focus_screen(self):
        """Quit an open focus screen (Esc, then q, as the user would), so the
        update can replace its program. Its pane, or None."""
        try:
            with open(TUI_FILE, encoding="utf-8") as f:
                tui = json.load(f)
        except (OSError, ValueError):
            return None
        pid, pane = tui.get("pid"), tui.get("session")
        if not pane or not pid or not system.pid_alive(pid) or pid == os.getpid():
            return None
        await self.bridge.send_text(pane, "\x1b")
        await asyncio.sleep(0.4)
        await self.bridge.send_text(pane, "q")
        for _ in range(25):
            if not system.pid_alive(pid):
                break
            await asyncio.sleep(0.2)
        return pane

    async def _relaunch_focus(self, state):
        """After an automatic update: open the focus screen again in the pane it
        ran in, once, if that pane is at a shell."""
        if self.relaunched:
            return
        self.relaunched = True
        pane = update.relaunch_due(state)
        if not pane:
            return
        store.update_state(lambda st: (st.get("update") or {}).pop("relaunch", None))
        try:
            job = next((p[4] for p in await self.bridge.pane_info() if p[0] == pane), "")
        except Exception:
            return
        line = terminal.start_command(job, os.path.expanduser("~"), "claude-focus")
        if line and await self.bridge.send_text(pane, line):
            store.log(f"update: claude-focus {__version__} runs; the focus screen opened again")

    async def run_update(self):
        """U: install the new version (update.run), then say what to do."""
        if not self.update_v:
            self.flash(f"claude-focus {__version__} is the newest version.")
            return
        if system.WINDOWS:
            # uv cannot replace the files of this running program: the install runs
            # in a script of its own, and the new service opens this screen again here.
            if not update.commands(self.install):
                self.flash("This copy does not update itself: upgrade it the way you installed it.", 12)
                return
            update.update_detached(self.install, self.bridge.own_pane())
            store.log(f"update: U, installing {self.update_v} in the background")
            raise SystemExit(f"Updating claude-focus to {self.update_v}: this screen opens again in about a minute.")
        self.flash(f"Updating claude-focus to {self.update_v}…", 600)
        ok, text = await asyncio.get_event_loop().run_in_executor(
            None, lambda: update.run(say=lambda t: store.log("update: " + t)))
        self.flash(("Updated: " if ok else "Not updated: ") + text, 20)

    async def _index_tick(self):
        """Keep the search over past sessions current (history.py): every
        INDEX_SECONDS the engine runs `claude-focus index` in a process of its
        own at a low priority, so reading the transcripts never holds up a
        poll. The first run reads all of them (28 GB in 66 s, 2026-11-09)."""
        proc = self.index_proc
        if proc and proc.returncode is None:
            return
        if proc and proc.returncode:
            err = (await proc.stderr.read()).decode(errors="replace").strip()
            store.log(f"index failed ({proc.returncode}): {err[-300:]}")
        self.index_proc = None
        if time.time() - self.index_at < history.INDEX_SECONDS:
            return
        self.index_at = time.time()
        try:
            self.index_proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "claude_focus", "index", stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                **({"creationflags": system.HIDDEN.get("creationflags", 0) | 0x4000}  # BELOW_NORMAL_PRIORITY_CLASS
                   if system.WINDOWS else {"preexec_fn": lambda: os.nice(10)}))
        except OSError as ex:
            store.log(f"index not started: {ex!r}")

    def _write_status(self):
        status = {"pid": os.getpid(), "mode": "service" if self.headless else "window",
                  "scoring": sorted(self.scoring), "error": scorer.last_error}
        if status != self.last_status or int(time.time()) % 30 < self.cfg["poll_seconds"]:
            self.last_status = status
            tmp = STATUS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dict(status, at=int(time.time())), f)
            system.replace(tmp, STATUS_FILE)

    def reachable(self, s):
        """Can Enter go to this session? It has a pane in this terminal, it is
        asleep (Enter resumes it), Claude Desktop hosts it, or it is a
        background session (Enter attaches it). Not a session in another
        terminal, in tmux or on another machine, which a row could only show
        (config "only_reachable" leaves those out of the list)."""
        return bool(s.get("asleep") or self.pane_of(s) or desktop.session_id(s) or s.get("jobId") or s.get("id"))

    def _filters(self):
        """Is "only_reachable" in force? Never with the bridge that has no
        panes at all (Claude Desktop alone; `done` and `snooze` use it)."""
        return bool(self.cfg.get("only_reachable")) and getattr(self.bridge, "name", None) != terminal.DESKTOP

    def _only_reachable(self, v):
        """The view without the rows Enter cannot go to (config
        "only_reachable"), and how many those are. Only NEED YOU, WORKING and
        FREE lose rows: a to-do or a wait of a session without a pane stays
        (a wake-up that could not be typed is such a to-do), and so does the
        row that go|done|snooze named. The engine's view, queue.json and the
        waits keep every session; this is what the list shows and where
        `go` goes. Not with the bridge that has no panes at all."""
        if not self._filters():
            return v, 0
        out, gone = dict(v), 0
        for sec in ("need", "working", "free"):
            keep = [i for i in v.get(sec) or [] if self.reachable(i["s"]) or i["s"].get("key") == self.sel]
            gone += len(v.get(sec) or []) - len(keep)
            out[sec] = keep
        return out, gone

    def host_of(self, s):
        """(where a session runs, Claude Desktop's id of it or None), for a
        view outside this program (snapshot.py)."""
        if s.get("asleep"):
            return "asleep", None
        if self.pane_of(s):
            return "terminal", None
        desk = desktop.session_id(s)
        if desk:
            return "desktop", desk
        return ("background" if s.get("jobId") or s.get("id") else "none"), None

    def queue_doc(self):
        """The queue as queue.json holds it (snapshot.py). "engine" names the
        process that runs the queue: this one, or the one whose status a view reads."""
        me = {"pid": os.getpid(), "mode": "service" if self.headless else "window"}
        engine = me if self.engine else {k: self.remote.get(k) for k in ("pid", "mode")}
        return snapshot.build(self.view, self.host_of, dict(engine, terminal=self.bridge.name))

    def _write_queue(self):
        """The engine keeps queue.json: written when the queue changed, and
        every snapshot.HEARTBEAT s, so a reader sees that the engine runs."""
        doc = self.queue_doc()
        last = self.last_queue
        if not snapshot.changed(doc, last) and doc["at"] - last["at"] < snapshot.HEARTBEAT * 1000:
            return
        try:
            snapshot.write(doc)
        except OSError as ex:  # a reader holds the file (Windows), a full disk: the next poll tries again
            if self.queue_error != repr(ex):
                store.log(f"queue.json not written: {ex!r}")
            self.queue_error = repr(ex)
            return
        self.last_queue, self.queue_error = doc, None

    def _read_status(self):
        try:
            with open(STATUS_FILE, encoding="utf-8") as f:
                self.remote = json.load(f)
        except (OSError, ValueError):
            self.remote = {}

    def _take_rescore_requests(self, state):
        keys = state.get("rescore", [])
        if not keys:
            return
        store.update_state(lambda st: st.__setitem__("rescore", []))
        for s in self.sessions:
            if s["key"] in keys and s["key"] not in self.scoring and not s.get("asleep"):
                self.scoring.add(s["key"])
                self._spawn(self._score(s))

    def scoring_now(self):
        return self.scoring if self.engine else set(self.remote.get("scoring", []))

    def scorer_error(self):
        return scorer.last_error if self.engine else self.remote.get("error")

    def _reset_skips(self, state):
        busy = [s["key"] for s in self.sessions if q.working(s)
                and state["sessions"].get(s["key"], {}).get("skips")]
        if busy:
            def fn(st):
                for key in busy:
                    st["sessions"][key]["skips"] = 0
            store.update_state(fn)

    def _schedule_scores(self, state):
        now_ms = time.time() * 1000
        todo = []
        for s in self.sessions:
            key = s["key"]
            # A shell session is scored too: its turn may have asked the user
            # for something (queue.shell_asks_user).
            if (q.working(s) and s["status"] != "shell") or key in self.scoring or q.hidden_by_wait(state, s):
                continue
            if s.get("asleep") or s.get("dormant"):
                continue  # no screen to read; its score stays until it wakes or runs
            if self._filters() and not self.reachable(s):
                continue  # not in the list (only_reachable): a score would cost and show nowhere
            if self._user_in(s):
                continue  # the user is in this session now; score it when they leave
            if time.time() - self.score_failed.get(key, 0) < SCORE_RETRY_S:
                continue
            if now_ms - s["statusSince"] < STABLE_SECONDS.get(self.cfg["scorer"], 15) * 1000:
                continue
            sc = q.fresh_score(state["sessions"].get(key, {}), s["statusSince"])
            if sc and now_ms - sc.get("scored_at", 0) < RESCORE_AFTER_H * 3.6e6:
                continue
            todo.append(s)
        todo.sort(key=lambda s: s["statusSince"])
        if scorer.last_error:
            # After a failure all scoring pauses (health.failed: 30 s up to 5
            # min), and then one probe goes, not every session at once.
            if health.blocked(scorer.last_error) or self.scoring or self.probing:
                return
            todo = todo[:1]
            if not todo and health.probe_due(scorer.last_error):
                # Nothing to score: check the connection, so the line on the
                # screen does not stay after the network is back.
                self.probing = True
                self._spawn(self._probe())
                return
        for s in todo:
            self.scoring.add(s["key"])
            self._spawn(self._score(s))

    def _schedule_realm(self, state):
        """One session at a time that is not sorted into work or personal
        yet (realm.of): the model sorts it (realm.classify)."""
        if self.sorting or not self.cfg.get("realm_model"):
            return
        now = time.time()
        for s in sorted(self.sessions, key=lambda s: -s.get("statusSince", 0)):
            if not s.get("cwd") or realm.of(state, s)[0] or now - self.realm_tried.get(s["key"], 0) < realm.RETRY_S:
                continue
            self.sorting = True
            self.realm_tried[s["key"]] = now
            self._spawn(self._sort_realm(s))
            return

    async def _sort_realm(self, s):
        try:
            r = await realm.classify(s, self.cfg)
            if r:
                store.update_state(lambda st: st["sessions"].setdefault(s["key"], {}).__setitem__("realm", r))
                store.log(f"realm of {s.get('name')}: {r} (the model)")
        finally:
            self.sorting = False
            self.poll_now.set()

    async def _probe(self):
        try:
            await scorer.probe(self.cfg)
        finally:
            self.probing = False
            self.poll_now.set()

    async def _score(self, s):
        key = s["key"]
        try:
            async with self.sem:
                loop = asyncio.get_event_loop()
                if not await loop.run_in_executor(None, sessions_mod.transcript_path, s["cwd"], s["sessionId"]):
                    result = new_session_score(s)
                else:
                    screen = ""
                    pane = self.pane_of(s)
                    if pane:
                        screen = await self.bridge.screen_text(pane)
                    ended = await loop.run_in_executor(None, wakefail.tail, s["cwd"], s["sessionId"])
                    account = wakefail.account_dialog(screen)
                    if ended:  # the turn ended with an API error: it needs the user, whatever the screen says
                        result = wakefail.score(s, ended, time.time() * 1000)
                    elif account:  # Claude Code asks which account it goes on with
                        result = wakefail.account_score(s, account, time.time() * 1000)
                    else:
                        last = await loop.run_in_executor(
                            None, sessions_mod.last_assistant_text, s["cwd"], s["sessionId"])
                        result = await scorer.score(s, screen, last, self.cfg)
            if result is None:
                self.score_failed[key] = time.time()
            else:
                self.score_failed.pop(key, None)
            if result:
                store.update_state(lambda st: st["sessions"].setdefault(key, {}).__setitem__("score", result))
                line = f" + {result['ask_model']} ${result['ask_cost_usd']:.4f}" if "ask_model" in result else ""
                now_flag = {True: "; needed now", False: "; nothing needed now"}.get(result.get("ask_needed_now"), "")
                store.log(f"scored {s.get('name')}: {result['priority']} {result['kind']} {result['ask']}"
                          f" (${result.get('cost_usd') or 0:.4f}{line}{now_flag})")
                costs.record(s.get("name"), result.get("model"), result.get("cost_usd"))
                if "ask_model" in result:
                    costs.record(s.get("name"), result["ask_model"], result["ask_cost_usd"])
                await self._nudge(s, result)
        finally:
            self.scoring.discard(key)
            self.wake.set()

    async def _nudge(self, s, sc):
        """Config "ask_nudge": the turn ended with a decision or a step for the
        user in its text, not as a question (AskUserQuestion), so the queue
        shows only a line made from the text and the answer takes typing. A
        reminder typed into the empty prompt makes the session ask (dobri-filmi
        on 2026-11-10: "if you want X, tell me"). At most once in NUDGE_PAUSE_S
        per session, so one that ignores it is not told again and again; never
        into a session the user is in, one that waits, or one marked done."""
        if not self.cfg["ask_nudge"] or s["status"] != "idle" or sc.get("kind") not in NUDGE_KINDS \
                or q.nothing_needed(sc) or sc.get("api_error") or self._user_in(s):
            return
        state = store.load_state()
        e = state["sessions"].get(s["key"], {})
        if q.pending_of(state, s) or q.ask_of(state, s) or e.get("dismissed_stamp") == s["statusSince"] \
                or time.time() - e.get("nudged_at", 0) < NUDGE_PAUSE_S:
            return
        now = sessions_mod.status_of(s["pid"], s["sessionId"])
        pane = self.pane_of(s)
        if not pane or not now or now != ("idle", s["statusSince"]):
            return  # it has moved on since it was scored
        ok, why = await self.bridge.send_prompt(pane, store.say(lang.text("nudge")))
        if ok:
            store.update_state(lambda st: st["sessions"].setdefault(s["key"], {}).__setitem__("nudged_at", time.time()))
            store.log(f"nudged {s.get('name')}: ask with AskUserQuestion (scored {sc.get('kind')})")

    def _user_in(self, s):
        """True while this session's pane gets the user's keys (the active pane
        of the front window): the user usually answers at once, so a score
        would be wasted."""
        pane = self.pane_of(s)
        return pane is not None and pane == self.bridge.user_pane()

    def pane_of(self, s):
        """The pane of a running session. None for an asleep one: its pane runs
        a shell, and nothing may type a prompt into it (sleeping_pane)."""
        if s.get("asleep"):
            return None
        return self.bridge.pane_of(s)

    def desktop_of(self, s):
        """Claude Desktop's id of a session that runs there and has no pane
        (desktop.py), else None: Enter goes to it with a link."""
        if s.get("asleep") or self.pane_of(s):
            return None
        return desktop.session_id(s)

    def no_pane(self, s):
        """Why nothing can be typed into a session without a pane."""
        return desktop.NO_TYPING if desktop.hosted(s) else f"no {self.bridge.label} pane"

    @staticmethod
    def sleeping_pane(s):
        return (s.get("asleep") or {}).get("pane")

    async def _free_terminals(self):
        """The free panes, ready for a new session. In iTerm2, the ones the
        user marked: when they end a session, they switch its pane to the
        green profile (config "free_profile", Available), or the engine does
        it (_recolor_panes); oldest pane (lowest tty) first. In herdr, every
        pane at a bare shell, in herdr's order. A pane with a running Claude
        session is not free, and neither is this window."""
        taken = ({self.pane_of(s) for s in self.sessions} | sleeping.reserved_panes(store.load_state())) - {None}
        own = self.bridge.own_pane()
        out = []
        for sid, where, profile, path, job in await self.bridge.pane_info():
            if not self.bridge.is_free(profile, job, self.cfg) or sid == own or sid in taken:
                continue
            here = short_path(path)
            out.append({"s": {"key": "pane:" + sid, "name": os.path.basename(here) or here},
                        "e": {}, "score": None, "fresh": None,
                        "pane": sid, "tty": where, "path": here, "job": job or ""})
        return out

    def _marks(self):
        """{pane: (section, priority, request)} of every session with a pane:
        its place in the queue, for herdr's sidebar (bridge.report)."""
        out = {}
        for sec, _ in SECTIONS:
            for i in (self.view or {}).get(sec) or []:
                pane = (self.pane_of(i["s"]) or self.sleeping_pane(i["s"])) if sec != "terminals" else None
                if not pane:
                    continue
                ask = {"need": (i.get("fresh") or {}).get("ask"), "todo": i.get("needs"),
                       "pending": i.get("why"), "free": (i.get("fresh") or {}).get("ask") or i.get("why")}
                label = f"wakes {fmt_when(i['wake'])}" if sec == "pending" else COUNT_LABEL[sec]
                out[pane] = (label, i.get("eff") if sec == "need" else None, ask.get(sec) or "")
        return out

    async def _recolor_panes(self):
        """Keep the green color true (config "auto_profiles"), so the user no
        longer switches profiles by hand:
        - a Claude session runs in a free (green) pane: the pane gets the
          session profile (Default);
        - a session ended and its pane is back at a bare shell: the pane is
          free (green). A pane that runs another program then is not free;
          after ENDED_GRACE s it is forgotten. A session file that is
          unreadable for a moment does not count: the pane still runs claude."""
        free, back = self.cfg["free_profile"], self.cfg["session_profile"]
        reserved = sleeping.reserved_panes(store.load_state())
        by_pane = {}
        for s in self.sessions:
            if self.pane_of(s):
                by_pane[self.pane_of(s)] = s
        now = time.time()
        seen = set()
        for sid, tty, profile, path, job in await self.bridge.pane_info():
            seen.add(sid)
            s = by_pane.get(sid)
            if s:
                self.claude_panes[sid] = (s.get("name") or s["sessionId"][:8], now)
                if profile == free and await self.bridge.set_profile(sid, back):
                    store.log(f"pane {tty}: {s.get('name')} runs in a free terminal, profile {back}")
                continue
            if sid in reserved:
                self.claude_panes.pop(sid, None)  # kept for an asleep session: not free
                continue
            if sid not in self.claude_panes:
                continue
            name, last = self.claude_panes[sid]
            if shell_name(job):
                del self.claude_panes[sid]
                if profile != free and await self.bridge.set_profile(sid, free):
                    store.log(f"pane {tty}: {name} ended, the terminal is free (profile {free})")
            elif now - last > ENDED_GRACE:
                del self.claude_panes[sid]
        for sid in set(self.claude_panes) - seen:
            del self.claude_panes[sid]  # the pane closed

    # ---- waker ------------------------------------------------------------

    def _follow_parked(self):
        """A session moved to the background (/bg) goes on as a background job
        with another session id (sessions.list_sessions: parked_from). Its wait
        and its queued question move to that job, or the wait stays with the
        parked process and never fires (sellestial-cashflow-40's reminder for
        09:00, 2026-11-12)."""
        moves = [(s["parked_from"], s) for s in self.sessions if s.get("parked_from")]
        if not moves:
            return
        moved = []

        def fn(st):
            for old, s in moves:
                for kind in ("pending", "asks"):
                    recs = st.setdefault(kind, {})
                    if old in recs and s["sessionId"] not in recs:
                        recs[s["sessionId"]] = dict(recs.pop(old), pid=s["pid"], name=s.get("name"))
                        moved.append((kind, s))
        if any(old in (store.load_state().get(k) or {}) for old, _ in moves for k in ("pending", "asks")):
            store.update_state(fn)
            for kind, s in moved:
                what = "wait" if kind == "pending" else "question"
                store.log(f"{what} of {s.get('name')} follows it into the background (job {s.get('jobId')})")

    async def _follow_branches(self):
        """After a change of account, Claude Code goes on with a conversation
        as a branch: a new session named "<first prompt> (Branch)"
        (branch.py, sessions.list_sessions: branched_from). The old session's
        wait and queued question move to it, or the wait is dropped with the
        old session (notes, 2026-12-08), and the branch gets back the name
        the user gave the old one (_rename_branch)."""
        moves = [(s["branched_from"], s) for s in self.sessions if s.get("branched_from")]
        if not moves:
            return
        if any(old in (store.load_state().get(k) or {}) for old, _ in moves for k in ("pending", "asks")):
            moved = []

            def fn(st):
                for old, s in moves:
                    for kind in ("pending", "asks"):
                        recs = st.setdefault(kind, {})
                        if old in recs and s["sessionId"] not in recs:
                            rec = dict(recs.pop(old), pid=s["pid"], name=s.get("name"))
                            rec.pop("armed_stamp", None)  # the branch's own turn arms the wait again
                            recs[s["sessionId"]] = rec
                            moved.append((kind, s))
            store.update_state(fn)
            for kind, s in moved:
                what = "wait" if kind == "pending" else "question"
                store.log(f"{what} of {s.get('name')} follows it into its branch on another account "
                          f"({s.get('claude_name')!r})")
        for _, s in moves:
            if s.get("branch_name"):
                await self._rename_branch(s)

    async def _rename_branch(self, s):
        """Type /rename <the name the user gave the old session> into the
        branch, so Claude Code (its prompt, /resume) and the tab show it too
        (Nejc's choice, 2026-12-08). Only at the prompt, and only into an empty
        one (bridge.send_prompt): never over a draft or during a turn. A
        session without a pane (Claude Desktop, background) keeps Claude
        Code's name there; claude-focus shows the user's name anyway."""
        sid, name = s["sessionId"], s["branch_name"]
        pane = self.pane_of(s)
        if not pane or s["status"] not in q.AT_PROMPT:
            return
        last, last_why = self.branch_tries.get(sid, (0, None))
        if time.time() - last < BRANCH_RENAME_EVERY_S:
            return
        await self._readable(s, pane)
        ok, why = await self.bridge.send_prompt(pane, f"/rename {name}")
        self.branch_tries[sid] = (time.time(), why)
        if ok:
            store.log(f"branch {s.get('claude_name')!r} renamed back to {name!r} (/rename)")
        elif why != last_why:
            store.log(f"branch {s.get('claude_name')!r} of {name}: not renamed yet ({why})")

    async def pending_tick(self, state):
        now_ms = time.time() * 1000
        live = {}
        for s in self.sessions:
            live.setdefault(s["sessionId"], []).append(s)
        self._keep_dormant(state)
        for sid, p in list(state.get("pending", {}).items()):
            s = next((x for x in live.get(sid, []) if p.get("pid") in (None, x["pid"]) or x.get("dormant")), None)
            if s is None:
                # A session file can be unreadable for a moment while Claude
                # Code rewrites it; drop the wait only when the process is gone.
                if p.get("pid") and _pid_alive(p["pid"]):
                    continue
                pend.clear_pending(sid)
                store.log(f"pending dropped, session closed: {p.get('name')}")
                continue
            if p.get("armed_stamp") is None:
                if q.turn_ended(s):  # the turn that set the wait has ended (its shells may still run)
                    store.update_state(lambda st: st["pending"][sid].__setitem__("armed_stamp", s["statusSince"]))
                    self._answer_seen(s, sid, p)
                continue
            if s["statusSince"] > p["armed_stamp"]:
                # The status changed after the turn that set the wait. Only a
                # prompt from the user ends it (the prompt hook usually ends it
                # first). An idle compaction, the answer to a question, a
                # background task or another session's message does not.
                if self.typed_check.get(sid) != s["statusSince"]:
                    self.typed_check[sid] = s["statusSince"]
                    if await asyncio.get_event_loop().run_in_executor(
                            None, sessions_mod.user_typed_since, s["cwd"], sid, p["armed_stamp"]):
                        pend.clear_pending(sid)
                        store.log(f"pending cleared, {store.user()} typed (seen in the transcript): {s.get('name')}")
                        continue
                if not q.turn_ended(s):
                    continue  # no wake-up while a turn runs
                store.update_state(lambda st: st["pending"][sid].__setitem__("armed_stamp", s["statusSince"]))
                store.log(f"pending kept, {s.get('name')} was active without a prompt from {store.user()}")
            self._answer_seen(s, sid, p)
            if p.get("until") and now_ms >= p["until"]:
                await self.fire(s, p, "time")
            elif (p.get("check") and sid not in self.checking
                  and now_ms - (p.get("last_check") or 0) >= p.get("every_min", 5) * 60000):
                self.checking.add(sid)
                self._spawn(self.run_check(s, p))

    def _note_seen(self):
        """Remember when the user's keys were last in each session's pane (state
        "seen": session id -> Unix ms, kept since state "seen_since").
        `claude-focus pending` reads it: did they see an answer to their message
        before a later turn, started by a background task, set a wait?"""
        self._note_seen_desktop()
        cur = next((s["sessionId"] for s in self.sessions if self._user_in(s)), None)
        now = int(time.time() * 1000)
        prev = self.seen_sid
        if cur == prev and (cur is None or now - self.seen_written < SEEN_WRITE_SECONDS * 1000):
            return
        self.seen_sid, self.seen_written = cur, now

        def fn(st):
            seen = st.setdefault("seen", {})
            for sid in {prev, cur} - {None}:
                seen[sid] = now  # the one they left: they were there until now
            st.setdefault("seen_since", now)
            for sid in [k for k, v in seen.items() if now - v > SEEN_KEEP_DAYS * 86400000]:
                del seen[sid]
        store.update_state(fn)

    def _note_seen_desktop(self):
        """A session in Claude Desktop has no pane: there, the time the app
        says it was last in front (desktop.focused_at) is when the user saw
        it, also when they opened it by hand."""
        hosted = {desktop.session_id(s): s["sessionId"] for s in self.sessions if desktop.session_id(s)}
        if not hosted:
            return
        focused = desktop.focused_at()
        new = {sid: focused[local] for local, sid in hosted.items()
               if focused.get(local, 0) > self.desktop_seen.get(sid, 0)}
        if not new:
            return
        self.desktop_seen.update(new)
        now = int(time.time() * 1000)

        def fn(st):
            seen = st.setdefault("seen", {})
            for sid, at in new.items():
                seen[sid] = max(seen.get(sid, 0), at)
            st.setdefault("seen_since", now)
        store.update_state(fn)

    def _focused_after(self, s, ms):
        """True when Claude Desktop had this session in front after ms."""
        local = desktop.session_id(s)
        return bool(local) and desktop.focused_at().get(local, 0) > ms

    def _desktop_front(self, s):
        """True while Claude Desktop shows this session (desktop.front_session)."""
        local = desktop.session_id(s)
        return bool(local) and local == desktop.front_session()

    def _answer_seen(self, s, sid, p):
        """The automatic to-do "read its answer" (pend.READ_ANSWER) is done
        once the user's keys are in the session's pane after the turn ended,
        or, for a session in Claude Desktop, once the app had it in front
        after the turn ended, or while the app shows it as the turn ends: the
        user who watched the answer come had the to-do until they went to
        another session and back (the twin's test, 2026-11-30)."""
        if not p.get("needs_auto") or p.get("needs_done") or not q.turn_ended(s):
            return
        if not (self._user_in(s) or self._focused_after(s, s["statusSince"]) or self._desktop_front(s)):
            return

        def fn(st):
            rec = st.get("pending", {}).get(sid)
            if rec:
                rec["needs_done"] = True
        store.update_state(fn)
        store.log(f"answer seen: {s.get('name')}")

    async def run_check(self, s, p):
        sid = s["sessionId"]
        try:
            proc = await asyncio.create_subprocess_exec(
                *system.shell_argv(p["check"]), cwd=p.get("cwd") or os.path.expanduser("~"),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, **system.HIDDEN)
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=CHECK_TIMEOUT)
                rc, out = proc.returncode, out.decode("utf-8", "replace")
            except asyncio.TimeoutError:
                proc.kill()
                rc, out = -1, "timeout"
            now_ms = int(time.time() * 1000)

            def fn(st):
                rec = st.get("pending", {}).get(sid)
                if rec:
                    rec.update(last_check=now_ms, last_rc=rc, last_out=out[-300:])
            st = store.update_state(fn)
            store.log(f"check {s.get('name')}: exit {rc}")
            rec = st.get("pending", {}).get(sid)
            if rc == 0 and rec:
                await self.fire(s, rec, "check", out)
        except Exception as ex:
            store.log(f"check error {s.get('name')}: {ex!r}")
        finally:
            self.checking.discard(sid)
            self.wake.set()

    def _keep_dormant(self, state):
        """A session of Claude Desktop that does not run (desktop.dormant_rows)
        keeps its wait and its queued question: their pid goes, so the
        process that runs it next takes them (pending_tick, queue.ask_of)."""
        dormant = {s["sessionId"]: s for s in self.sessions if s.get("dormant")}
        hit = [(kind, sid) for kind in ("pending", "asks") for sid, rec in (state.get(kind) or {}).items()
               if sid in dormant and rec.get("pid")]
        if not hit:
            return

        def fn(st):
            for kind, sid in hit:
                rec = (st.get(kind) or {}).get(sid)
                if rec:
                    rec["pid"] = None
        store.update_state(fn)
        for kind, sid in hit:
            what = "wait" if kind == "pending" else "question"
            store.log(f"{what} of {dormant[sid].get('name')} kept: it does not run in Claude Desktop now "
                      "(it starts when it is opened)")

    async def _wake_dormant(self, s, p, reason, output=""):
        """The wait of a Claude Desktop session that does not run has come:
        open the session (its link starts it), wait for the claude-focus mod
        in it, and hand it the wake-up (desktop.send). Then the session that
        was in front opens again, so the user stays where they were; with the
        app closed, it stays on the woken one (Nejc, 2026-12-03)."""
        sid, host, name = s["sessionId"], s.get("hostSessionId"), s.get("name")
        msg = pend.wake_message(p, reason, output)
        text = "the check succeeded" if reason == "check" else (
            "the check did not succeed in time" if p.get("check") else "the time came")
        was_open, prev = desktop.app_open(), desktop.front_session()
        ok, why = desktop.go(host)
        if ok:
            alive = False
            for _ in range(int(DORMANT_START_S / 1.5)):
                await asyncio.sleep(1.5)
                if desktop.mod_alive(sid):
                    alive = True
                    break
            ok, why = desktop.send(sid, msg) if alive else (
                False, f"it did not start in Claude Desktop within {DORMANT_START_S} s")
        back = bool(was_open and prev and prev != host)
        if back:
            desktop.go(prev)
        woke = {"at": int(time.time() * 1000), "reason": lang.render(text, self.cfg), "delivered": ok,
                "why_not": lang.render(why, self.cfg), "stamp": s["statusSince"], "message": msg, "dormant": True}
        store.update_state(lambda st: st["sessions"].setdefault(s["key"], {}).__setitem__("woke", woke))
        store.log(f"wake {name}: {text}; it did not run in Claude Desktop, so it was opened; "
                  + ("message sent" if ok else f"not sent ({why})")
                  + ("; the session that was in front is open again" if back else ""))
        self.flash(f"Woke {name}: {text}" + ("" if ok else f" (not sent: {why})"))
        self.wake.set()

    async def fire(self, s, p, reason, output=""):
        """Wake a pending session: type the wake-up message into its prompt.
        If that is not safe, put it into the user's queue instead."""
        if s.get("dormant"):  # a session of Claude Desktop that does not run: opening it starts it
            store.update_state(lambda st: st.get("pending", {}).pop(s["sessionId"], None))
            self._spawn(self._guard("dormant wake", self._wake_dormant(s, p, reason, output)))
            return
        msg = pend.wake_message(p, reason, output)
        pane = self.pane_of(s)
        if s.get("asleep"):
            msg += sleeping.asleep_note()
            ok, why = await self.wake_asleep(s, msg)
        elif not pane and (s.get("jobId") or s.get("kind") == "bg") and s["status"] in q.AT_PROMPT:
            ok, why = await self._wake_background(s, msg)
        elif not pane and desktop.hosted(s) and s["status"] in q.AT_PROMPT:
            ok, why = desktop.send(s["sessionId"], msg)  # through the claude-focus mod, if it runs there
        elif not pane and not desktop.hosted(s):
            ok, why = False, self.no_pane(s)
        elif s["status"] not in q.AT_PROMPT:  # also a session in Claude Desktop: no pane, but the mod may run
            ok, why = False, ("the session waits on a question" if s["status"] == "waiting"
                              else f"the session is not at its prompt (status {s['status']})")
        else:
            await self._readable(s, pane)
            ok, why = await self.bridge.send_prompt(pane, msg)
        text = "the check succeeded" if reason == "check" else (
            "the check did not succeed in time" if p.get("check") else "the time came")
        # The record shows in the queue, so its reasons are kept in the user's
        # language (lang.render); the log and the flash stay English.
        woke = {"at": int(time.time() * 1000), "reason": lang.render(text, self.cfg), "delivered": ok,
                "why_not": lang.render(why, self.cfg), "stamp": s["statusSince"], "message": msg}
        if not ok and s["status"] == "waiting" and not s.get("asleep"):
            # An open dialog held it back. Its answer changes the session's
            # state, so retry_wakeups sends it once the turn after the answer
            # has ended, though the state is not the same any more.
            woke["blocked_by_dialog"] = True

        def fn(st):
            st.get("pending", {}).pop(s["sessionId"], None)
            st["sessions"].setdefault(s["key"], {})["woke"] = woke
        store.update_state(fn)
        store.log(f"wake {s.get('name')}: {text}; " + ("message sent" if ok else f"not sent ({why})"))
        self.flash(f"Woke {s.get('name')}: {text}" + ("" if ok else f" (not sent: {why})"))

    async def _wake_background(self, s, msg):
        """A background session has no pane to type into: open a terminal (as
        for n with no free one) and run `claude --resume <id> "<message>"`
        there, which hands the message to the session as its next turn and
        shows it in that window (the user's choice, 2026-11-12). Plain
        `claude`: a flag that sets up a session, such as
        --dangerously-skip-permissions, makes Claude Code refuse to open a
        running background session."""
        if not hasattr(self.bridge, "new_terminal"):
            return False, f"no {self.bridge.label} pane"
        pane = await self.bridge.new_terminal()
        if not pane:
            return False, f"{self.bridge.label} opened no window for it"
        claude = shutil.which("claude") or "claude"
        # Ctrl-U first: the new window takes the keys, and what the user typed
        # meanwhile lands in its prompt (a live test got ↑ and "cd" from history).
        # In the session's folder: elsewhere Claude Code first asks whether to trust that folder.
        job = await self._shell_of(pane)
        line = terminal.start_command(job, s.get("cwd") or os.path.expanduser("~"),
                                      terminal.command_line(job, [claude, "--resume", s["sessionId"], msg]))
        if line is None or not await self.bridge.send_text(pane, line):
            return False, "the new window took no text"
        store.log(f"wake {s.get('name')}: a background session, resumed in a new window")
        return True, ""

    # ---- herdr tab names (tabname.py) -------------------------------------

    async def _name_tabs(self, state):
        """The engine names each tab that n opened (state "tab_names"): when a
        session runs in it and its first prompt is there, the tab gets 1 to 3
        words about that task, or the name the user gave the session. A tab
        that the user renamed, or that closed, is forgotten, and so is one in
        which no session started within a day."""
        recs = state.get("tab_names") or {}
        if not recs or not hasattr(self.bridge, "rename_tab"):
            return
        labels = await self.bridge.tab_labels()
        if not labels:
            return  # herdr did not answer: try again at the next poll
        now_ms, drop = time.time() * 1000, {}
        for tab, rec in recs.items():
            if tab in self.naming:
                continue
            if tab not in labels:
                drop[tab] = "it closed"
            elif labels[tab] != rec.get("label"):
                drop[tab] = f"renamed to {labels[tab]!r} by {store.user()}"
            elif now_ms - rec.get("at", now_ms) > 86_400_000:
                drop[tab] = "no session started in it within a day"
            else:
                panes = self.bridge.tab_panes(tab)
                s = next((x for x in self.live if self.pane_of(x) in panes), None)
                if s:
                    self.naming.add(tab)
                    asyncio.ensure_future(self._guard("tab name", self._name_tab(tab, rec, s)))
        if drop:
            def fn(st):
                for t in drop:
                    (st.get("tab_names") or {}).pop(t, None)
            store.update_state(fn)
            for tab, why in drop.items():
                store.log(f"tab {recs[tab].get('label')}: no name given, {why}")

    async def _name_tab(self, tab, rec, s):
        try:
            if s.get("nameSource") == "user" and s.get("name"):
                label = tabname.tidy(s["name"])
            else:
                prompt = await asyncio.get_event_loop().run_in_executor(
                    None, tabname.first_prompt, s.get("cwd"), s["sessionId"])
                if not prompt:
                    return  # no prompt yet: the next poll looks again
                label = await tabname.label_for(prompt, self.cfg.get("history_model"), s.get("name"))
            if not label:
                return
            current = (await self.bridge.tab_labels()).get(tab)
            if current != rec.get("label"):
                return  # renamed meanwhile, or closed: the next poll forgets it
            if await self.bridge.rename_tab(tab, label):
                store.update_state(lambda st: (st.get("tab_names") or {}).pop(tab, None))
                store.log(f"tab {rec.get('label')} renamed to {label!r} after the first prompt of {s.get('name')}")
                self.wake.set()
        finally:
            self.naming.discard(tab)

    # ---- sleeping sessions (sleep.py) -------------------------------------

    async def _sleep_tick(self, state):
        """The engine ends a session that has waited (PENDING) or needed nothing
        (FREE) for config "sleep_after_min" minutes, when nothing of its
        process would be lost (sleep.why_awake, sleep.keeps_awake)."""
        if not self.cfg.get("sleep_after_min"):
            return
        now_ms = time.time() * 1000
        loop = asyncio.get_event_loop()
        for sec in self.cfg.get("sleep_sections") or sleeping.SECTIONS:
            for item in list((self.view or {}).get(sec) or []):
                s = item["s"]
                pane = self.pane_of(s)
                if sleeping.why_awake(s, item, state, self.cfg, now_ms, user_in=self._user_in(s),
                                      has_pane=bool(pane)):
                    continue
                sid = s["sessionId"]
                known = self.awake_why.get(sid)
                if known and known[0] == s["statusSince"] and time.time() - known[1] < sleeping.AWAKE_RECHECK_S:
                    why = known[2]
                else:
                    why = await loop.run_in_executor(None, sleeping.keeps_awake, s["cwd"], sid,
                                                     s.get("startedAt"), now_ms)
                    if why and (not known or known[2] != why):
                        store.log(f"sleep {s.get('name')}: stays awake, {why}")
                    self.awake_why[sid] = (s["statusSince"], time.time(), why)
                if why:
                    continue
                ok, why = await self.sleep_session(s, f"{sec}, idle {self.cfg['sleep_after_min']} min")
                if not ok:  # a draft in its prompt, or it moved on: try again later
                    self.awake_why[sid] = (s["statusSince"], time.time(), why)
                    store.log(f"sleep {s.get('name')}: not now, {why}")

    async def sleep_session(self, s, reason):
        """End a session with /exit and keep what resumes it (sleep.record):
        its pane stays for it, its wait and question stay with its id."""
        pane, sid = self.pane_of(s), s["sessionId"]
        if not pane:
            return False, f"no {self.bridge.label} pane"
        if sessions_mod.status_of(s["pid"], sid) != ("idle", s["statusSince"]):
            return False, "it moved on"
        tty, args = restore._proc_info([s["pid"]]).get(s["pid"], ("", ""))
        if not args:
            return False, "its command line is unknown"
        turn = await asyncio.get_event_loop().run_in_executor(None, sleeping.last_turn, s["cwd"], sid)
        rec = sleeping.record(s, pane, tty, restore.keep_flags(args), turn, time.time() * 1000)

        def put(st):
            st.setdefault("asleep", {})[sid] = rec
            for kind in ("pending", "asks"):  # pid None: they outlive the process
                if sid in (st.get(kind) or {}):
                    st[kind][sid]["pid"] = None
        store.update_state(put)  # first, so the pane is never shown as free
        await self._readable(s, pane)
        ok, why = await self.bridge.send_prompt(pane, "/exit")
        if not ok:
            store.update_state(lambda st: (st.get("asleep") or {}).pop(sid, None))
            return False, why
        store.log(f"asleep {s.get('name')}: /exit ({reason}); it resumes with: {sleeping.resume_line(rec)}")
        return True, ""

    async def _sleep_bookkeeping(self, state):
        """Forget an asleep record when its session runs again (woken here or
        resumed by the user), when /exit did not end it, or when the user
        closed its pane and nothing waits for it; and end a resume that never
        started."""
        recs = state.get("asleep") or {}
        if not recs:
            return
        now_ms = time.time() * 1000
        procs = {}
        for r in self.live:
            procs.setdefault(r["sessionId"], []).append(r)
        panes, drop, stuck = None, {}, []
        for sid, rec in recs.items():
            running = procs.get(sid, [])
            if any(r["pid"] != rec.get("pid") for r in running):
                drop[sid] = "it runs again"
            elif running:
                if now_ms - rec.get("at", now_ms) > sleeping.EXIT_GRACE_MS:
                    drop[sid] = "it did not end after /exit"
            elif rec.get("waking"):
                if now_ms - rec["waking"] > sleeping.WAKE_TIMEOUT_MS:
                    stuck.append(sid)
            elif rec.get("pane"):
                if panes is None:
                    panes = {p[0] for p in await self.bridge.pane_info()}
                if rec["pane"] not in panes and sid not in (state.get("pending") or {}) \
                        and sid not in (state.get("asks") or {}):
                    drop[sid] = "its pane was closed"
        if not drop and not stuck:
            return

        renamed = {sid: recs[sid]["name"] for sid, why in drop.items() if why == "it runs again"
                   and recs[sid].get("name") and any(r.get("nameSource") == "derived" for r in procs.get(sid, []))}

        def fn(st):
            for sid in drop:
                (st.get("asleep") or {}).pop(sid, None)
            names = st.setdefault("names", {})
            names.update(renamed)
            for sid in [k for k in names if k not in procs and k not in (st.get("asleep") or {})]:
                del names[sid]  # it ended, or another process name took over: forget it
            for sid in stuck:
                rec = (st.get("asleep") or {}).get(sid)
                if rec:
                    rec.pop("waking", None)
        store.update_state(fn)
        for sid, why in drop.items():
            store.log(f"asleep {recs[sid].get('name')}: forgotten, {why}")
            if why == "it runs again":
                await self._free_pane_of(recs[sid])
        for sid in stuck:
            store.log(f"wake {recs[sid].get('name')}: its resume did not start in "
                      f"{sleeping.WAKE_TIMEOUT_MS // 1000} s")
            self.flash(f"{recs[sid].get('name')} did not start again: look at its pane.", 12)

    async def _free_pane_of(self, rec):
        """A session that was asleep runs again, maybe in another pane: its
        old pane, back at a shell, is a free terminal again (iTerm2: green)."""
        pane = rec.get("pane")
        if not pane or not self.bridge.profiles or not self.cfg["auto_profiles"]:
            return
        if any(self.pane_of(s) == pane for s in self.live):
            return  # it woke in its own pane
        for sid, _, profile, _, job in await self.bridge.pane_info():
            if sid == pane and terminal.shell_name(job) and profile != self.cfg["free_profile"]:
                await self.bridge.set_profile(sid, self.cfg["free_profile"])

    async def wake_asleep(self, s, message=None, go=False):
        """Resume an asleep session: in its pane while that is at a shell, else
        in a new window (a new herdr tab). The message, if any, is its first
        prompt. Returns (ok, why)."""
        rec, sid = s["asleep"], s["sessionId"]
        now_ms = time.time() * 1000
        if rec.get("waking") and now_ms - rec["waking"] < sleeping.WAKE_TIMEOUT_MS:
            if go and rec.get("pane"):
                await self.bridge.go(rec["pane"], zoom=self.cfg["zoom"])
            return True, ""  # on its way already
        pane = rec.get("pane")
        jobs = {p[0]: p[4] for p in await self.bridge.pane_info()}
        for _ in range(SHELL_START_POLLS):
            # A pane that a restore just opened can still be starting its shell
            # (login): wait for it, not a new window (a session got one, 2026-11-20).
            if pane not in jobs or terminal.shell_name(jobs[pane]) or (jobs[pane] or "login") not in ("login", ""):
                break
            await asyncio.sleep(0.5)
            jobs = {p[0]: p[4] for p in await self.bridge.pane_info()}
        if pane not in jobs or not terminal.shell_name(jobs[pane]):
            if not hasattr(self.bridge, "new_terminal"):
                return False, f"its {self.bridge.label} pane is gone"
            pane = await self.bridge.new_terminal()
            if not pane:
                return False, f"{self.bridge.label} opened no window for it"
        # Ctrl-U (Esc in PowerShell) first: anything typed at that shell prompt goes away.
        job = jobs.get(pane) if terminal.shell_name(jobs.get(pane)) else await self._shell_of(pane)
        line = terminal.start_command(job, rec.get("cwd") or os.path.expanduser("~"),
                                      terminal.command_line(job, sleeping.resume_argv(rec, message)))
        if line is None or not await self.bridge.send_text(pane, line):
            return False, "its pane took no text"

        def fn(st):
            r = (st.get("asleep") or {}).get(sid)
            if r:
                r.update(waking=int(now_ms), pane=pane)
        store.update_state(fn)
        store.log(f"wake {s.get('name')}: resumed" + (" with a message" if message else "")
                  + ("" if pane == rec.get("pane") else " in a new window"))
        if go:
            self.sel = None
            await self.bridge.go(pane, zoom=self.cfg["zoom"])
        self.wake.set()
        return True, ""

    async def wake_selected(self, sec, item):
        """Enter on an asleep session: resume it and go there. A queued question
        or an undelivered wake-up becomes its first prompt."""
        s, message, after = item["s"], None, None
        if sec == "todo" and item.get("ask_q"):
            message = asks.here_message(item["ask_q"])
            after = lambda: asks.clear(s["sessionId"], "passed on: the user came to it")  # noqa: E731
        elif item.get("woke"):
            message = pend.late_wake_message(item["woke"])
            if sleeping.asleep_note() not in message:
                message += sleeping.asleep_note()
            key = s["key"]

            def after():
                def fn(st):
                    rec = st["sessions"].get(key, {}).get("woke")
                    if rec:
                        rec.update(delivered=True, delivered_at=int(time.time() * 1000))
                store.update_state(fn)
        self.flash(f"Waking {s.get('name')}…", 8)
        ok, why = await self.wake_asleep(s, message, go=True)
        if not ok:
            self.flash(f"{s.get('name')}: not woken, {why}.", 10)
        elif after:
            after()

    async def _wake_on_visit(self):
        """The user went to the pane of an asleep session (a click on its tab):
        resume it there, so the pane is the session again."""
        if not self.cfg.get("sleep_wake_on_visit", True):
            return
        here = self.bridge.user_pane()
        if not here or restore.restoring(store.load_state()):
            return  # a restore opens the windows: the active pane is not the user's choice
        for s in self.sessions:
            rec = s.get("asleep")
            if rec and rec.get("pane") == here and not rec.get("waking"):
                ok, why = await self.wake_asleep(s)
                store.log(f"wake {s.get('name')}: {store.user()} went to its pane"
                          + ("" if ok else f", not resumed ({why})"))

    def forget_asleep(self, s, why):
        """x on an asleep session: it leaves the list with its wait and its
        question; its pane is a free terminal again."""
        sid = s["sessionId"]

        def fn(st):
            for kind in ("asleep", "pending", "asks"):
                (st.get(kind) or {}).pop(sid, None)
        store.update_state(fn)
        store.log(f"asleep {s.get('name')}: {why}")
        rec = s["asleep"]
        if rec.get("pane") and self.bridge.profiles and self.cfg["auto_profiles"]:
            asyncio.ensure_future(self.bridge.set_profile(rec["pane"], self.cfg["free_profile"]))

    async def sleep_or_wake(self, item):
        """z: an asleep session wakes (in its pane, without going there); any
        other one falls asleep now, if nothing of its process would be lost."""
        s = item["s"]
        if s.get("asleep"):
            ok, why = await self.wake_asleep(s)
            self.flash(f"Waking {s.get('name')} in its pane." if ok else f"{s.get('name')}: not woken, {why}.")
            return
        cfg = dict(self.cfg, sleep_after_min=0)  # z does not wait for the idle time
        pane = self.pane_of(s)
        why = sleeping.why_awake(s, item, store.load_state(), cfg, time.time() * 1000, has_pane=bool(pane))
        if why == "you keep it awake (Z)":
            why = None  # z is the user's own choice
        if not why:
            why = await asyncio.get_event_loop().run_in_executor(
                None, sleeping.keeps_awake, s["cwd"], s["sessionId"], s.get("startedAt"))
        if not why:
            ok, why = await self.sleep_session(s, "z")
            if ok:
                self.flash(f"{s.get('name')} is asleep: Enter or its pane wakes it.")
                return
        self.flash(f"{s.get('name')} stays awake: {why}.", 8)

    def keep_awake(self, item):
        """Z: this session never falls asleep by itself (again: it may)."""
        s = item["s"]
        on = not item["e"].get("keep_awake")
        store.update_state(lambda st: st["sessions"].setdefault(s["key"], {}).__setitem__("keep_awake", on))
        text = (f"{s.get('name')} stays awake until Z again." if on
                else f"{s.get('name')} may fall asleep again when it waits.")
        self.flash(text)
        store.log("key: " + text)

    async def _readable(self, s, pane):
        """The prompt state of a session at its prompt; when the screen does not
        read as an input box at all, after Ctrl-L, which makes Claude Code draw
        the whole screen again and leaves what is typed as it is (2.1.126 and
        later). After the restart of 2026-11-20 some panes kept pieces of old
        frames (an old prompt glued to the box's rule), and a wake-up waited
        2.5 days for a prompt it could not see. One Ctrl-L per REDRAW_EVERY_S."""
        state = await self.bridge.prompt_state(pane)
        if state != OTHER or s.get("status") not in q.AT_PROMPT:
            return state
        if time.time() - self.redrawn.get(s["key"], 0) < REDRAW_EVERY_S:
            return state
        self.redrawn[s["key"]] = time.time()
        if not await self.bridge.send_text(pane, "\x0c"):
            return state
        await asyncio.sleep(0.8)
        state = await self.bridge.prompt_state(pane)
        store.log(f"redraw {s.get('name')}: its screen read as no prompt; after Ctrl-L: {state}")
        return state

    async def _shell_of(self, pane):
        """The shell a pane runs (its program, from pane_info), else the
        platform's usual one: a pane that new_terminal just opened."""
        try:
            job = next((p[4] for p in await self.bridge.pane_info() if p[0] == pane), "")
        except Exception:  # a bridge that cannot tell
            job = ""
        return job if terminal.shell_name(job) else terminal.DEFAULT_SHELL

    async def retry_wakeups(self, state):
        """Type a wake-up that could not be typed (a draft, an open question,
        an unread screen) when its session is at an empty prompt again, in
        the same state. Not while the user is in that pane: they may type there.
        A session in Claude Desktop gets it once the claude-focus mod runs
        there (desktop.send).

        One that an open dialog held back (fire: blocked_by_dialog) goes in
        another state too: answering the dialog starts the rest of the turn,
        and the wake-up follows when that turn has ended. It is dropped when
        the session set a newer wait meanwhile, when the user marked the
        session done, or after BLOCKED_KEEP_H hours."""
        now_ms = time.time() * 1000
        for s in self.sessions:
            e = state["sessions"].get(s["key"], {})
            wk = e.get("woke")
            if not wk or wk.get("delivered"):
                continue
            if wk.get("stamp") != s["statusSince"]:
                # One held back by a dialog, or one of a Claude Desktop session
                # that did not run (_wake_dormant), still goes in a later state.
                if not (wk.get("blocked_by_dialog") or wk.get("dormant")):
                    continue  # the state it was for has passed
                gone = self._blocked_wake_gone(s, e, wk, state, now_ms)
                if gone:
                    self._drop_wake(s, wk, gone)
                    continue
            if s["status"] not in q.AT_PROMPT or e.get("dismissed_stamp") == s["statusSince"] or self._user_in(s):
                continue
            pane = self.pane_of(s)
            if pane:
                if await self._readable(s, pane) != EMPTY:
                    continue
                ok, _ = await self.bridge.send_prompt(pane, pend.late_wake_message(wk))
            elif desktop.hosted(s) and desktop.mod_alive(s["sessionId"]):
                ok, _ = desktop.send(s["sessionId"], pend.late_wake_message(wk))
            else:
                continue
            if not ok:
                continue
            key = s["key"]

            def fn(st, key=key):
                rec = st["sessions"].get(key, {}).get("woke")
                if rec:
                    rec.update(delivered=True, delivered_at=int(time.time() * 1000))
            store.update_state(fn)
            store.log(f"wake {s.get('name')}: {wk.get('reason')}; message sent late "
                      f"(it could not be sent at {pend.fmt_ms(wk['at'])})")
            self.flash(f"Woke {s.get('name')} late: {wk.get('reason')}")

    def _pass_on_asks(self, state):
        """A queued question that the user went to while its Claude Desktop
        session did not run (go_desktop: "pass_on"): pass it on once the
        claude-focus mod runs there, within PASS_ON_S."""
        now = time.time() * 1000
        for s in self.sessions:
            sid = s["sessionId"]
            a = (state.get("asks") or {}).get(sid)
            if not a or not a.get("pass_on") or s.get("dormant"):
                continue
            if now - a["pass_on"] > PASS_ON_S * 1000:
                store.update_state(lambda st, sid=sid: (st.get("asks") or {}).get(sid, {}).pop("pass_on", None))
                continue
            if desktop.mod_alive(sid) and desktop.send(sid, asks.here_message(a))[0]:
                asks.clear(sid, "passed on: the user came to it")
                store.log(f"ask {a['id']} passed on to {s.get('name')} through the claude-focus mod, once it ran")

    async def wake_failures(self, state):
        """A wake-up whose turn ended with an API error before the model ran
        (wakefail.py): read how the turn after each delivered wake-up ended,
        and type the wake-up again when its pause is over. Never into a
        working session: Claude Code can retry a request for up to an hour,
        and the session is busy all that time."""
        now_ms = time.time() * 1000
        loop = asyncio.get_event_loop()
        for s in self.sessions:
            if s.get("asleep") or not s.get("pid"):
                continue
            key, stamp = s["key"], s["statusSince"]
            e = state["sessions"].get(key, {})
            wk = e.get("woke")
            if not wk:
                continue
            if wakefail.to_examine(wk, s):
                t = await loop.run_in_executor(None, wakefail.tail, s["cwd"], s["sessionId"])
                failed, line, settled = wakefail.decide(wk.get("failed"), t, stamp, now_ms)

                def fn(st, key=key, failed=failed, settled=settled, stamp=stamp):
                    rec = st["sessions"].get(key, {}).get("woke")
                    if rec:
                        rec["checked"] = stamp
                        rec["settled"] = settled
                        if failed:
                            rec["failed"] = failed
                        else:
                            rec.pop("failed", None)
                store.update_state(fn)
                if line:
                    store.log(f"wake {s.get('name')}: {line}")
                if failed and failed.get("gave_up"):
                    self.flash(f"{s.get('name')}: {failed['why']}", 12)
                continue
            failed = wakefail.applies(wk, stamp)
            if (not failed or failed.get("gave_up") or not failed.get("next") or now_ms < failed["next"]
                    or s["status"] not in q.AT_PROMPT or e.get("dismissed_stamp") == stamp or self._user_in(s)):
                continue
            pane = self.pane_of(s)
            if pane:
                if await self._readable(s, pane) != EMPTY:
                    continue  # a draft or an unread screen: the next poll tries again
                ok, _ = await self.bridge.send_prompt(pane, wakefail.message(wk, failed))
            elif desktop.hosted(s) and desktop.mod_alive(s["sessionId"]):
                ok, _ = desktop.send(s["sessionId"], wakefail.message(wk, failed))  # Claude Desktop: the mod's mailbox
            else:
                continue
            if not ok:
                continue
            sent = int(time.time() * 1000)

            def put(st, key=key, sent=sent):
                rec = st["sessions"].get(key, {}).get("woke")
                if rec and rec.get("failed"):
                    rec["failed"].update(tries=rec["failed"]["tries"] + 1, next=None, sent_at=sent)
                    rec["sent_at"] = sent
            store.update_state(put)
            store.log(f"wake {s.get('name')}: sent again after the API error "
                      f"(try {failed['tries'] + 1} of {wakefail.MAX_TRIES})")

    @staticmethod
    def _blocked_wake_gone(s, e, wk, state, now_ms):
        """Why a wake-up that a dialog held back no longer goes, or None."""
        if now_ms - wk["at"] > BLOCKED_KEEP_H * 3600000:
            return f"it is older than {BLOCKED_KEEP_H} h"
        newer = (state.get("pending") or {}).get(s["sessionId"])
        if newer and (newer.get("set_at") or 0) > wk["at"]:
            return "the session set a newer wait"
        if e.get("dismissed_stamp") == s["statusSince"]:
            return f"{store.user()} marked it done"
        return None

    def _drop_wake(self, s, wk, why):
        key, at = s["key"], wk["at"]

        def fn(st):
            e = st["sessions"].get(key, {})
            if (e.get("woke") or {}).get("at") == at:
                e.pop("woke")
        store.update_state(fn)
        store.log(f"wake {s.get('name')}: the one from {pend.fmt_ms(at)} that a dialog held back is dropped: {why}")

    # ---- selection and actions -------------------------------------------

    def finding(self):
        """What / filters the list with now ("" when it does not)."""
        return self.query if self.mode == "find" else ""

    def _find_fields(self, sec, item):
        """The parts of a row that / searches: its name, folder and text."""
        text = self._row_parts(sec, item, path_col=True)[4]
        return item["s"].get("name") or "", self._path(sec, item), text

    def in_view(self, deep=False):
        """The queue in the chosen view (config "view", key v): all sessions,
        or only the work or the personal ones; one not sorted yet is in every
        view (realm.shows). Free terminals are in every view. Without the rows
        Enter cannot go to (config "only_reachable"; self.elsewhere counts
        them). The rows in deep snooze (queue.deep) only while l shows them,
        or with deep=True."""
        v, view = self.view or {}, self.cfg.get("view")
        if view in realm.REALMS:
            v = dict(v, **{sec: [i for i in v.get(sec) or [] if sec == "terminals" or realm.shows(i.get("realm"), view)]
                           for sec, _ in SECTIONS})
        v, self.elsewhere = self._only_reachable(v)
        if deep or self.show_deep or not any(i.get("deep") for i in v.get("pending") or []):
            return v
        return dict(v, pending=[i for i in v["pending"] if not i.get("deep")])

    def deep_rows(self):
        """The rows of the chosen view in deep snooze, the soonest back first."""
        return [i for i in self.in_view(deep=True).get("pending") or [] if i.get("deep")]

    def shown(self):
        """The view as the list shows it: the chosen view (in_view), and with
        a find (/) only the rows whose name, folder or text has what the user
        typed, ignoring case."""
        v, query = self.in_view(deep=bool(self.finding())), self.finding()  # a find also searches deep snooze
        if not query:
            return v
        return dict(v, **{sec: [i for i in v.get(sec) or []
                                if any(look.contains(f, query) for f in self._find_fields(sec, i))]
                          for sec, _ in SECTIONS})

    def rows(self):
        v = self.shown()
        return [(sec, i) for sec, _ in SECTIONS for i in v.get(sec, [])]

    def selected(self):
        """The selected row, or else the top of NEED YOU, or else the oldest
        of YOUR TO-DOS (None, None when there is none of them)."""
        if self.sel:
            for sec, i in self.rows():
                if i["s"]["key"] == self.sel:
                    return sec, i
            for sec, _ in SECTIONS:  # named outside the view (`claude-focus go <session>`, select)
                for i in (self.view or {}).get(sec) or []:
                    if i["s"]["key"] == self.sel:
                        return sec, i
        v = self.shown()
        for sec in ("need", "todo"):
            if v.get(sec):
                return sec, v[sec][0]
        return None, None

    def select(self, ref):
        """Select the row of the session that ref names: its session id, the
        start of it (6 characters or more), or its name. Returns None, or why
        not; `claude-focus go|done|snooze <session>` name a row this way.
        A Claude Desktop session that needs nothing is in no section of the
        list (queue.free_or_hidden); named, it is found too, and shown under
        FREE in this process, so go goes there (2026-12-01: go to a test
        session that needed nothing ended with "no session")."""
        hidden = (self.view or {}).get("hidden") or []
        # Every session, also one outside the view or that "only_reachable" leaves out: named, it is found.
        rows = [i["s"] for sec, _ in SECTIONS if sec != "terminals"
                for i in (self.view or {}).get(sec) or []] + [i["s"] for i in hidden]
        hits = [s for s in rows if s["sessionId"] == ref] or \
               [s for s in rows if len(ref) >= 6 and s["sessionId"].startswith(ref)] or \
               [s for s in rows if s.get("name") == ref]
        if len(hits) != 1:
            return (f"no session {ref!r} in the queue" if not hits else
                    f"{len(hits)} sessions match {ref!r}: name it by its session id")
        item = next((i for i in hidden if i["s"] is hits[0]), None)
        if item is not None:
            self.view["hidden"] = [i for i in hidden if i is not item]
            self.view.setdefault("free", []).append(item)
        if any(i["s"] is hits[0] and i.get("deep") for i in (self.view or {}).get("pending") or []):
            self.show_deep = True  # its row in the list, under DEEP SNOOZE
        self.sel = hits[0]["key"]
        return None

    def move(self, delta):
        """Select the next (delta 1) or previous (-1) row. The list wraps:
        down from the last row goes to the first, up from the first to the last."""
        rows = self.rows()
        if not rows:
            return
        sec, cur = self.selected()
        if cur is None:
            idx = 0 if delta > 0 else len(rows) - 1
        else:
            idx = next((n for n, (_, i) in enumerate(rows) if i is cur), 0)
            idx = (idx + delta) % len(rows)
        self.sel = rows[idx][1]["s"]["key"]

    def find_first(self):
        """/: after each key, the first row that is left is selected."""
        rows = self.rows()
        if rows:
            self.sel = rows[0][1]["s"]["key"]

    async def go_selected(self):
        sec, item = self.selected()
        if not item:
            self.flash("Nothing selected: ↑ ↓ select a row.")
            return
        if sec == "terminals":
            await self.pick_folder(item)
            return
        s = item["s"]
        if s.get("asleep"):
            await self.wake_selected(sec, item)
            return
        pane = self.pane_of(s)
        if sec == "todo" and item.get("ask_q") and pane:
            await self.deliver_ask(s, pane, item["ask_q"])
        desk = self.desktop_of(s)
        if desk:
            await self.go_desktop(s, desk, item.get("ask_q") if sec == "todo" else None)
            return
        job = s.get("jobId") or s.get("id")
        if not pane and job:
            # A background session (/bg) has no pane: attach it in a new window (a new herdr tab).
            claude = shutil.which("claude") or "claude"
            self.sel = None
            await self.bridge.open_window([claude, "attach", job])
            return
        if not pane:
            self.flash(f"{s.get('name')}: no {self.bridge.label} pane found")
            return
        self.sel = None  # after this, the highlight is on the top of the queue again
        if self.answer_watch:
            self.answer_watch.cancel()
            self.answer_watch = None
        before = await self._dialog_snapshot(s) if self.cfg["return_after_answer"] else None
        if await self.bridge.go(pane, zoom=self.cfg["zoom"]) and before:
            self.answer_watch = self._spawn(
                self._guard("answer watch", self._return_after_answer(s, pane, *before)))

    async def go_desktop(self, s, desk, ask=None):
        """Enter on a session that Claude Desktop hosts: Desktop opens it for a
        link (desktop.go) and comes to the front. A queued question is passed
        on through the claude-focus mod when it runs there; else the user
        asks the session for it."""
        ok, why = await asyncio.get_event_loop().run_in_executor(None, desktop.go, desk)
        if not ok:
            self.flash(f"{s.get('name')}: Claude Desktop did not open it ({why}).", 10)
            return
        self.sel = None  # after this, the highlight is on the top of the queue again
        store.log(f"go {s.get('name')}: opened in Claude Desktop")
        # Desktop does not say which session the user looks at, so going there
        # from the queue is what counts as seeing it (state "seen", _note_seen;
        # the to-do "read its answer", _answer_seen).
        sid, now, ended = s["sessionId"], int(time.time() * 1000), q.turn_ended(s)

        def fn(st):
            st.setdefault("seen", {})[sid] = now
            st.setdefault("seen_since", now)
            rec = st.get("pending", {}).get(sid)
            if rec and ended and rec.get("needs_auto") and not rec.get("needs_done"):
                rec["needs_done"] = True
        store.update_state(fn)
        if not ask:
            return
        if s.get("dormant"):
            # Opening it starts it; the engine passes the question on once the
            # claude-focus mod runs there (_pass_on_asks).
            store.update_state(lambda st: (st.get("asks") or {}).get(sid, {}).__setitem__("pass_on", now))
            store.log(f"ask {ask['id']} of {s.get('name')}: passed on once it runs in Claude Desktop")
            return
        ok, why = desktop.send(sid, asks.here_message(ask))
        if ok:
            asks.clear(sid)
            store.log(f"ask {ask['id']} passed on to {s.get('name')} through the claude-focus mod")
        else:
            self.flash(f"{s.get('name')} is open in Claude Desktop. Tell it to ask its queued question "
                       f"{ask['id']} (claude-focus ask --show); not passed on: {why}.", 12)

    async def deliver_ask(self, s, pane, rec):
        """Enter on a queued question: the user is here, so type that into the
        session (asks.here_message); it asks with AskUserQuestion now. Into
        an empty prompt only; a working session takes it after its step.
        Delivered, the question leaves the queue."""
        ok, why = await self.bridge.send_prompt(pane, asks.here_message(rec))
        if not ok:
            self.flash(f"{s.get('name')}: question {rec['id']} not passed on, {why}. Tell it to ask "
                       "its queued question (claude-focus ask --show).", 12)
            return
        asks.clear(s["sessionId"], "passed on: the user came to it")
        store.log(f"ask {rec['id']} passed on to {s.get('name')}")

    async def _dialog_snapshot(self, s):
        """(status stamp, id of the last question) of a session that shows a
        dialog now, or None."""
        st = sessions_mod.status_of(s["pid"], s["sessionId"])
        if not st or st[0] != "waiting":
            return None
        qid, _ = await asyncio.get_event_loop().run_in_executor(
            None, sessions_mod.last_question, s["cwd"], s["sessionId"])
        return st, qid

    async def _return_after_answer(self, s, pane, start, before):
        """After Enter on a session that shows a dialog: when the user submits
        the answers to its question, bring the focus window back (config
        "return_after_answer"). Claude Code writes the question to the
        transcript only when the dialog closes, so the watch starts on every
        dialog and ends when the status changes: a new answered question
        brings the focus window back; Esc, "Chat about this" or a permission
        prompt leaves the focus where it is."""
        while True:
            await asyncio.sleep(ANSWER_POLL)
            st = sessions_mod.status_of(s["pid"], s["sessionId"])
            if st is None:
                return  # the session ended
            if st != start:
                break
        loop = asyncio.get_event_loop()
        for _ in range(10):  # the result can reach the transcript a moment later
            qid, outcome = await loop.run_in_executor(
                None, sessions_mod.last_question, s["cwd"], s["sessionId"])
            if qid != before and outcome:
                break
            await asyncio.sleep(0.2)
        else:
            return  # no new question: a permission prompt
        # Only when the user is still in that pane: never pull them out of another window or app.
        if outcome == "answered" and await self.bridge.has_focus(pane):
            await self.bridge.activate_own()
            self.flash(f"Back from {s.get('name')}: you answered its question.")
            store.log(f"answered {s.get('name')}: back to the focus window")

    async def go_top(self):
        self.sel = None
        await self.go_selected()

    def _free_terminal(self, item=None):
        """The selected free terminal, or the first one (key n). With none
        free, a new window (a new tab in herdr) that opens when the session
        starts (_open_new), as Cmd+N would: before, n only said that no
        terminal was free."""
        terms = (self.view or {}).get("terminals") or []
        item = item or (terms[0] if terms else None)
        if not item and hasattr(self.bridge, "new_terminal"):
            where = "a new window" if self.bridge.profiles else "a new tab"
            item = {"new": True, "pane": None, "tty": where, "path": "~", "job": "",
                    "s": {"key": "pane:new", "name": where}}
        if not item:
            self.flash(f"No free terminal: switch a pane to the {self.cfg['free_profile']} profile."
                       if self.bridge.profiles else "No free terminal: open a herdr pane at a shell prompt.")
        return item

    async def _open_new(self, term):
        """The terminal itself, opened now when it is the new one (_free_terminal)."""
        if not term.get("new"):
            return term
        self.flash(f"Opening {term['tty']}…", 15)  # the shell can take seconds to start
        label = None
        if self.cfg.get("tab_names", True) and hasattr(self.bridge, "tab_labels"):
            # herdr: the tab is named by the next free number, and by its session's task later (_name_tabs)
            labels = await self.bridge.tab_labels(self.bridge.active_workspace())
            label = tabname.next_number(labels.values())
        pane = await self.bridge.new_terminal(label=label) if label else await self.bridge.new_terminal()
        if not pane:
            self.flash(f"{self.bridge.label} opened no new window: nothing started.")
            return None
        tab = self.bridge.tab_of(pane) if label else None
        if tab:
            rec = {"label": label, "at": int(time.time() * 1000)}
            store.update_state(lambda st: st.setdefault("tab_names", {}).__setitem__(tab, rec))
        store.log(f"opened {term['tty']} for a new session" + (f", tab {label}" if label else ""))
        return dict(term, new=False, pane=pane)

    async def go_terminal(self, item=None):
        """Go to a free terminal without starting anything in it."""
        item = await self._open_new(self._free_terminal(item) or {})
        if not item or not item.get("pane"):
            return
        self.sel = None
        if not await self.bridge.go(item["pane"], zoom=self.cfg["zoom"]):
            self.flash(f"The terminal in {item['path']} is gone.")

    async def pick_folder(self, item=None):
        """Enter on a free terminal, or n: choose the folder of a new Claude
        session in it. Typing searches the folders (see folders.search)."""
        item = self._free_terminal(item)
        if not item:
            return
        self.folders = await asyncio.get_event_loop().run_in_executor(
            None, folders.candidates, self.cfg["project_roots"])
        self.pick, self.mode, self.buf, self.hits = {"term": item, "sel": 0}, "folders", "", []
        self._search()

    def _search(self):
        """The matching folders, then (one row more, selected when nothing
        matches) the new folder that what the user typed would make, then the
        past sessions that match it (_search_sessions, when it ends)."""
        self.matches = folders.search(self.folders, self.buf, short_path)
        self.new_folder = folders.new_folder(self.buf, self.cfg["project_roots"])
        self.pick["sel"] = 0
        self.hits = []
        self.hit_seq += 1
        if len(self.buf.strip()) >= 2:
            asyncio.ensure_future(self._search_sessions(self.buf, self.hit_seq))

    async def _search_sessions(self, query, seq):
        """The past sessions that match what the user typed (history.search,
        up to about 0.3 s), unless they typed on meanwhile."""
        try:
            hits = await asyncio.get_event_loop().run_in_executor(None, history.search, query)
        except Exception as ex:  # a broken index must not break the picker
            store.log(f"session search error: {ex!r}")
            return
        if seq == self.hit_seq and self.mode == "folders":
            self.hits = hits
            # No folder matches: the first past session is selected, not the
            # new folder, so Enter after words from a session never makes a
            # folder of them. ↑ reaches the new folder.
            if hits and not self.matches and self.pick["sel"] == 0:
                self.pick["sel"] = bool(self.new_folder)
            self.wake.set()

    def _picker_rows(self):
        """How many rows the picker can select: folders, the new folder, sessions."""
        return len(self.matches) + bool(self.new_folder) + len(self.hits)

    def _creating(self):
        """True while the picker's selection is the new-folder row."""
        return bool(self.new_folder) and self.pick["sel"] == len(self.matches)

    def _hit(self):
        """The selected past session, or None while a folder is selected."""
        n = self.pick["sel"] - len(self.matches) - bool(self.new_folder)
        return self.hits[n] if 0 <= n < len(self.hits) else None

    async def resume_hit(self, term, hit):
        """Enter on a past session: resume it in the free terminal
        (`cd <folder> && claude --resume <id>`). One that runs now is not
        started twice: Enter goes to its pane."""
        running = next((s for s in self.sessions if s["sessionId"] == hit["session"]), None)
        if running and running.get("asleep"):
            self.mode = "main"
            ok, why = await self.wake_asleep(running, go=True)
            if not ok:
                self.flash(f"{running.get('name')}: not woken, {why}.")
            return
        if running:
            pane = self.pane_of(running)
            if pane and await self.bridge.go(pane, zoom=self.cfg["zoom"]):
                self.mode, self.sel = "main", None
            else:
                self.flash(f"{hit['label']} runs now, without a {self.bridge.label} pane.")
            return
        if not os.path.isdir(hit["cwd"]):
            self.flash(f"Its folder is gone: {short_path(hit['cwd'])}.")
            return
        self.mode = "main"
        await self.start_session(term, hit["cwd"], flags=f" --resume {hit['session']}")

    async def _continue_running(self, term, path):
        """c on a folder whose last session runs (or sleeps): go to it (or wake
        it) instead of `claude --continue`, which would start a second
        process on the same conversation. Both wrote to one transcript
        (a cashflow session, 2026-11-17). False: it does not run."""
        sid = folders.last_session_id(path)
        s = next((x for x in self.sessions if x["sessionId"] == sid), None) if sid else None
        if not s:
            return False
        await self.resume_hit(term, {"session": sid, "cwd": path, "label": s.get("name") or sid[:8]})
        self.flash(f"{s.get('name')}, the last session here, runs already: "
                   + ("woken in its pane." if s.get("asleep") else "here it is, not started twice."), 8)
        store.log(f"continue in {short_path(path)}: {s.get('name')} runs already, not started twice")
        return True

    async def choose_start(self, term, path):
        """A folder is picked. Where Claude Code ran before, ask how to start
        (START_KINDS: a new session, --continue or --resume); else start a
        new session at once."""
        past = await asyncio.get_event_loop().run_in_executor(None, folders.past_sessions, path)
        if not past[0]:
            self.mode = "main"
            await self.start_session(term, path)
            return
        self.pick.update(path=path, past=past, kind=0)
        self.mode = "start"

    async def start_session(self, term, path, create=False, flags=""):
        """Type `cd <folder> && claude` into a free terminal (with create,
        `mkdir -p <folder> && ` first; flags such as " --continue" after the
        command), give it the session profile (iTerm2), and go there. Only
        into a pane that is still at a bare shell; Ctrl-U first clears
        anything typed at its prompt. PowerShell and cmd.exe get their own
        syntax (terminal.start_command)."""
        term = await self._open_new(term)
        if not term:
            return
        info = {sid: (profile, job) for sid, _, profile, _, job in await self.bridge.pane_info()}
        profile, job = info.get(term["pane"], (None, None))
        line = start_command(job, path, self.cfg["new_session_command"] + flags, create)
        if line is None or not await self.bridge.send_text(term["pane"], line):
            self.flash(f"The terminal {term['tty']} is not at a shell prompt any more: nothing started.")
            return
        if self.bridge.profiles and profile == self.cfg["free_profile"]:
            await self.bridge.set_profile(term["pane"], self.cfg["session_profile"])
        store.log(f"new session{flags} in {'a new folder ' if create else ''}{short_path(path)} ({term['tty']})")
        self.sel = None
        await self.bridge.go(term["pane"], zoom=self.cfg["zoom"])

    def theme_step(self, step):
        """t and T: the screen shows the next theme of look.THEMES (or the
        one before) at once. Enter keeps it; Esc goes back to the theme from
        before the first t (keep_theme)."""
        if self.mode != "themes":
            self.mode, self.theme_was = "themes", self.cfg["theme"]
        names, now = list(look.THEMES), self.cfg["theme"]
        name = names[(names.index(now) + step) % len(names)] if now in names else names[0]
        self.cfg["theme"] = name
        self.pal = look.palette(self.appearance, name)

    def keep_theme(self, keep):
        """End the theme preview: keep the theme shown (in the config), or go back."""
        self.mode = "main"
        if not keep:
            self.cfg["theme"] = self.theme_was
            self.pal = look.palette(self.appearance, self.theme_was)
            return
        store.ensure()
        store._write(store.CONFIG, dict(store._read(store.CONFIG, {}), theme=self.cfg["theme"]))
        self.flash(f"Theme: {self.cfg['theme']}. t shows the others.")

    def change_setting(self):
        """Enter on the settings screen: a switch turns over, a choice moves
        to the next one, a text opens for typing (save_setting)."""
        key, kind, _ = SETTINGS[self.set_sel]
        value = self.cfg.get(key)
        if kind is str:
            self.set_edit, self.buf = True, value or ""
            return
        if kind is bool:
            new = not value
        else:
            choices = list(look.THEMES) if kind == "themes" else kind
            new = choices[(choices.index(value) + 1) % len(choices)] if value in choices else choices[0]
        self.save_setting(key, new)

    def next_view(self):
        """v: all sessions, then the work ones, then the personal ones."""
        view = realm.next_view(self.cfg.get("view"))
        store.set_config("view", view)
        self.cfg["view"], self.cfg_mtime, self.sel = view, store.config_mtime(), None
        n = sum(len(self.in_view().get(sec) or []) for sec, _ in SECTIONS if sec != "terminals")
        self.flash(f"View: {realm.LABEL[view]} ({n} sessions). v: the next view.")
        store.log(f"view {view}")

    def toggle_deep(self):
        """l: show the rows in deep snooze under DEEP SNOOZE, or hide them again."""
        days, n = self.cfg.get("deep_after_days") or 0, len(self.deep_rows())
        if not self.show_deep and not n:
            self.flash(f"Nothing in deep snooze: no wait or snooze ends more than {days} days from now."
                       if days else "Deep snooze is off (setting deep_after_days, i).")
            return
        self.show_deep = not self.show_deep
        if self.show_deep:
            self.flash(f"Deep snooze: {n} session{'s' if n != 1 else ''} back more than {days} days from now. "
                       "l hides them.")
        else:
            self.flash("Deep snooze hidden again. l shows it.")
            if any(i["s"]["key"] == self.sel and i.get("deep") for i in (self.view or {}).get("pending") or []):
                self.sel = None

    def _deep_line(self, rows, w):
        """The one dim line for the hidden rows in deep snooze, under PENDING."""
        first, n = rows[0], len(rows)
        name = first["s"].get("name") or "?"
        what = (f"{name} until {fmt_when(first['back'])}" if n == 1
                else f"the first back: {name}, {fmt_when(first['back'])}")
        return f"  {fg(self.pal['faint'])}┄ {n} in deep snooze: {what} · l shows {'it' if n == 1 else 'them'}{R}"

    def set_realm(self, item):
        """w: the selected session is work, then personal, then the model's
        choice again (realm.next_choice). The choice holds for its folder too."""
        s = item["s"]
        new = realm.next_choice(store.load_state(), s)
        store.update_state(lambda st: realm.set_choice(st, s, new))
        state = store.load_state()
        item["realm"], item["realm_by"] = r, _ = realm.of(state, s)
        if new:
            nxt = realm.next_choice(state, s)
            where = short_path(s.get("cwd")) if s.get("cwd") else "its folder"
            self.flash(f"{s.get('name')}: {realm.LABEL[new]} (your choice, also for the sessions in {where}). "
                       f"w again: {realm.LABEL[nxt] if nxt else 'the model chooses'}.")
        else:
            self.flash(f"{s.get('name')}: the model chooses again ({realm.LABEL[r] if r else 'not sorted yet'}).")
        store.log(f"realm of {s.get('name')}: {new or 'the model'} (set by the user, also for {s.get('cwd')})")
        self.poll_now.set()

    def save_setting(self, key, value):
        """A setting into config.json and into use at once; the service reads
        the changed file at its next poll."""
        store.set_config(key, value)
        self.cfg[key], self.cfg_mtime = value, store.config_mtime()
        if key == "theme":
            self.pal = look.palette(self.appearance, value)
        note = {"hotkeys": " It applies when this screen opens again (q, then claude-focus).",
                "scorer": " jev needs a TypeSafe or OpenRouter key (README, Scoring)." if value == "jev" else ""}
        shown = "on" if value is True else "off" if value in (False, "") else value
        self.flash(f"{key}: {shown}.{note.get(key, '')}")
        store.log(f"setting {key} = {value!r}")

    def _update_selected(self, fn, done_text):
        sec, item = self.selected()
        if not item:
            return
        s = item["s"]
        store.update_state(lambda st: fn(st, st["sessions"].setdefault(s["key"], {}), s))
        self.flash(done_text.format(name=s.get("name")))
        store.log("key: " + done_text.format(name=s.get("name")))

    def snooze(self, until, note):
        def fn(st, e, s):
            e.update(snooze_until=int(until.timestamp() * 1000), snooze_stamp=s["statusSince"],
                     snooze_note=note, skips=e.get("skips", 0) + 1)
        self._update_selected(fn, "{name} snoozed until " + until.strftime("%a %H:%M") + ".")

    def set_priority(self, value):
        self._update_selected(lambda st, e, s: e.__setitem__("manual_priority", value or None),
                              "{name}: priority " + str(value or "back to automatic") + ".")

    async def ask_close(self, item):
        """x: end the selected session (close_session), after y when config
        "confirm_close" is on (the default)."""
        s = item["s"]
        if s.get("asleep"):
            self.forget_asleep(s, "closed with x")
            self.flash(f"Closed {s.get('name')}: it was asleep, so it only leaves the list. Its conversation "
                       "stays: a free terminal finds it again.", 10)
            return
        why = ("it is working; close it when its turn has ended" if s["status"] == "busy" else
               "it asks you a question; answer it first" if s["status"] == "waiting" else
               "its background shells still run" if s["status"] == "shell" else
               "it runs in Claude Desktop; archive it there" if self.desktop_of(s) else
               f"it has no {self.bridge.label} pane" if not self.pane_of(s) else None)
        if why:
            self.flash(f"{s.get('name')}: not closed, {why}.")
        elif self.cfg["confirm_close"]:
            self.closing, self.mode = s, "close"
        else:
            await self.close_session(s)

    async def close_session(self, s):
        """x, then y: end a session by typing /exit into its prompt. Its
        conversation stays: a free terminal's picker finds it again by words
        from it (history.py) and resumes it. Only into an empty prompt, never
        over a draft (bridge.send_prompt)."""
        ok, why = await self.bridge.send_prompt(self.pane_of(s), "/exit")
        if not ok:
            self.flash(f"{s.get('name')}: not closed, {why}.")
            return
        store.log(f"closed {s.get('name')} with /exit")
        self.flash(f"Closed {s.get('name')}. To open it again, Enter on a free terminal and type words from it.", 10)

    def dismiss(self):
        sec, item = self.selected()
        if item and item["s"]["status"] == "waiting":
            self.flash(f"{item['s'].get('name')} asks you a question. Answer it, or snooze it (s).")
            return
        if item and item.get("ask_q"):  # answered some other way: the question leaves the queue
            asks.clear(item["s"]["sessionId"], "the user removed it (d)")
            text = f"{item['s'].get('name')}: question {item['ask_q']['id']} removed (the session is not told)."
            self.flash(text)
            store.log("key: " + text)
            return
        if item and item.get("needs"):  # the user did their part; the session still waits
            sid, name = item["s"]["sessionId"], item["s"].get("name")

            def fn(st):
                rec = st.get("pending", {}).get(sid)
                if rec:
                    rec["needs_done"] = True
                (st.get("needs_since") or {}).pop(sid, None)
            store.update_state(fn)
            text = f"{name}: your part is done. It still waits for: {item.get('why')}."
            self.flash(text)
            store.log("key: " + text)
            return
        self._update_selected(lambda st, e, s: e.__setitem__("dismissed_stamp", s["statusSince"]),
                              "{name} marked done. It comes back when it changes.")

    def unwait(self):
        def fn(st, e, s):
            for k in ("snooze_until", "snooze_stamp", "snooze_note", "dismissed_stamp", "woke"):
                e.pop(k, None)
            st.get("pending", {}).pop(s["sessionId"], None)
        self._update_selected(fn, "{name}: wait cleared, back in the queue.")

    def rescore(self):
        sec, item = self.selected()
        if not item:
            return
        key = item["s"]["key"]
        if not self.engine:  # the engine (service) picks the request up on its next poll
            store.update_state(lambda st: st.setdefault("rescore", []).append(key))
            self.flash("Rescore requested.")
        elif key not in self.scoring:
            self.scoring.add(key)
            self._spawn(self._score(item["s"]))
            self.flash("Rescoring...")

    def restore_plan(self):
        """(windows, skipped) of the previous iTerm2 run that are closed now,
        or None: nothing to open, or the user already answered for that layout."""
        snap = self.prev_layout
        if not self.polled or not snap or self.restore_handled == snap["at"]:
            return None
        windows, skipped = restore.plan(snap, {s["sessionId"] for s in self.sessions}, focus_running=True)
        return (windows, skipped) if windows else None

    def _restore_answered(self):
        at = self.prev_layout["at"]
        store.update_state(lambda st: st.__setitem__("restore_handled", at))
        self.restore_handled = at

    async def show_focus_window(self):
        """Hotkey: bring the focus window to the front, or open one."""
        if not self.headless:
            await self.bridge.activate_own()
            return
        await show_focus(self.bridge)

    def _set_focused(self, focused):
        if focused != self.focused:
            self.focused = focused
            self.wake.set()

    def flash(self, text, seconds=6):
        self.msg, self.msg_until = text, time.time() + seconds
        self.wake.set()

    # ---- keys -------------------------------------------------------------

    async def on_key(self, key):
        sec, item = self.selected()
        if self.mode == "main":
            if key in ("\r", "\n"):
                await self.go_selected()
            elif key in ("\x1b[A", "\x1bOA", "k"):
                self.move(-1)
            elif key in ("\x1b[B", "\x1bOB", "j"):
                self.move(1)
            elif key == "\x1b":
                self.sel = None
            elif key == "n":
                await self.pick_folder()
            elif key in ("t", "T"):
                self.theme_step(1 if key == "t" else -1)
            elif key == "i":
                self.mode, self.set_edit = "settings", False
            elif key == "v":
                self.next_view()
            elif key == "l":
                self.toggle_deep()
            elif key == "w" and item and sec != "terminals":
                self.set_realm(item)
            elif sec == "terminals" and key in ("s", "p", "d", "u", "r", "x", "w"):
                self.flash("A free terminal: Enter starts a new session in it.")
            elif key == "x" and item:
                await self.ask_close(item)
            elif key == "/":
                self.mode, self.query = "find", ""
            elif key == "z" and item:
                await self.sleep_or_wake(item)
            elif key == "Z" and item:
                self.keep_awake(item)
            elif key == "s" and item:
                if sec == "working":
                    self.flash("It is working now; nothing to snooze.")
                else:
                    self.mode = "snooze"
            elif key == "p" and item:
                self.mode, self.buf = "priority", ""
            elif key == "d" and item:
                self.dismiss()
            elif key == "u" and item:
                self.unwait()
            elif key == "r":
                self.rescore()
            elif key == "R":
                p = self.restore_plan()
                if p:
                    self.mode, self.restore_lines = "restore", restore.describe(self.prev_layout, *p)
                elif not self.bridge.restores:
                    self.flash(f"{self.bridge.label} keeps its own layout and sessions: nothing to restore here.")
                else:
                    self.flash("Nothing to restore: no session of the last iTerm2 run is closed.")
            elif key == "U":
                await self.run_update()
            elif key == "a":
                self.save_setting("only_reachable", not self.cfg.get("only_reachable"))
            elif key == "q":
                raise SystemExit
        elif self.mode == "find":
            if key in ("\r", "\n"):
                self.mode, self.query = "main", ""
                await self.go_selected()
            elif key == "\x1b":
                self.mode, self.query = "main", ""  # the selection stays on the match: s, x, z act on it
            elif key in ("\x1b[A", "\x1bOA", "\x1b[B", "\x1bOB", "\t"):
                self.move(-1 if key[-1] == "A" else 1)
            elif key in ("\x7f", "\b", "\x15"):
                self.query = "" if key == "\x15" else self.query[:-1]
                self.find_first()
            elif key.isprintable():
                self.query += key
                self.find_first()
        elif self.mode == "close":
            s, self.closing, self.mode = self.closing, None, "main"
            if key == "y" and s:
                await self.close_session(s)
        elif self.mode == "restore":
            if key == "y":
                p = self.restore_plan()
                self._restore_answered()
                self.mode = "main"
                if p:
                    self._spawn(self._guard("restore", restore.run(self.bridge.conn, p[0], self.flash)))
            elif key == "n":
                self._restore_answered()
                self.mode = "main"
                self.flash("This layout will not be offered again (claude-focus restore still opens it).")
            elif key.startswith("\x1b"):
                self.mode = "main"
        elif self.mode == "snooze":
            now = dt.datetime.now()
            presets = {k: (label, when) for k, label, when in q.snooze_presets(now)}
            if key in presets:
                label, when = presets[key]
                self.snooze(when, f"snoozed ({label})")
                self.mode = "main"
            elif key == "t":
                self.mode, self.buf = "snooze_time", ""
            elif key.startswith("\x1b"):
                self.mode = "main"
        elif self.mode in ("snooze_time", "priority"):
            if key.startswith("\x1b"):
                self.mode = "main"
            elif key in ("\r", "\n"):
                if self.mode == "priority":
                    try:
                        self.set_priority(max(0, min(100, int(self.buf or 0))))
                    except ValueError:
                        self.flash("Type a number from 1 to 100 (0 = automatic).")
                else:
                    when = q.parse_when(self.buf, dt.datetime.now())
                    if when and when > dt.datetime.now():
                        self.snooze(when, lang.text("snoozed_until", self.cfg, when=self.buf))
                    else:
                        self.flash("Use HH:MM, +2h, +30m, +1d, +2w or YYYY-MM-DD HH:MM.")
                self.mode = "main"
            elif key in ("\x7f", "\b"):
                self.buf = self.buf[:-1]
            elif key.isprintable():
                self.buf += key
        elif self.mode == "folders":
            # Every letter goes into the search, n and q too; only Esc leaves.
            term, n = self.pick["term"], self._picker_rows()
            if key == "\x1b":
                self.mode = "main"
            elif key in ("\x1b[A", "\x1bOA", "\x1b[B", "\x1bOB") and n:
                self.pick["sel"] = (self.pick["sel"] + (-1 if key[-1] == "A" else 1)) % n
            elif key in ("\r", "\n") and n:
                if self._hit():
                    await self.resume_hit(term, self._hit())
                elif self._creating():
                    self.mode = "main"
                    await self.start_session(term, self.new_folder, create=True)
                else:
                    await self.choose_start(term, self.matches[self.pick["sel"]][0])
            elif key == "\t":
                self.mode = "main"
                await self.go_terminal(term)
            elif key in ("\x7f", "\b", "\x15"):
                self.buf = "" if key == "\x15" else self.buf[:-1]
                self._search()
            elif key.isprintable():
                self.buf += key
                self._search()
        elif self.mode == "start":
            term, letters = self.pick["term"], [k for k, _, _ in START_KINDS]
            if key == "\x1b":
                self.mode = "folders"  # back to the folder list, with the search
            elif key in ("\x1b[A", "\x1bOA", "\x1b[B", "\x1bOB"):
                self.pick["kind"] = (self.pick["kind"] + (-1 if key[-1] == "A" else 1)) % len(START_KINDS)
            elif key in ("\r", "\n") or key in letters:
                kind = START_KINDS[letters.index(key) if key in letters else self.pick["kind"]]
                self.mode = "main"
                if kind[0] == "c" and await self._continue_running(term, self.pick["path"]):
                    return
                await self.start_session(term, self.pick["path"], flags=kind[2])
            elif key == "\t":
                self.mode = "main"
                await self.go_terminal(term)
        elif self.mode == "settings" and self.set_edit:
            if key == "\x1b":
                self.set_edit = False
            elif key in ("\r", "\n"):
                self.set_edit = False
                self.save_setting(SETTINGS[self.set_sel][0], self.buf.strip())
            elif key in ("\x7f", "\b", "\x15"):
                self.buf = "" if key == "\x15" else self.buf[:-1]
            elif key.isprintable():
                self.buf += key
        elif self.mode == "settings":
            if key in ("\x1b", "i", "q"):
                self.mode = "main"
            elif key in ("\x1b[A", "\x1bOA", "k", "\x1b[B", "\x1bOB", "j"):
                self.set_sel = (self.set_sel + (-1 if key in ("\x1b[A", "\x1bOA", "k") else 1)) % len(SETTINGS)
            elif key in ("\r", "\n", " "):
                self.change_setting()
        elif self.mode == "themes":
            if key in ("t", "j", "\x1b[B", "\x1bOB", "\x1b[C", "\x1bOC"):
                self.theme_step(1)
            elif key in ("T", "k", "\x1b[A", "\x1bOA", "\x1b[D", "\x1bOD"):
                self.theme_step(-1)
            else:  # Esc goes back; Enter, or any other key, keeps the theme
                self.keep_theme(key != "\x1b")
        self.wake.set()

    # ---- render -----------------------------------------------------------
    #
    # One grid for every section, so the eye finds each column in the same
    # place: a marker (▌ on the selected row), a lead (the priority as a
    # number and a bar, the wake time, or a sign), an age (how long it
    # waits, works or sleeps), the name, a kind and the text. Color marks
    # what matters: the section, a high priority, and alerts (a wake-up that
    # was not typed, a duplicate, no pane). The rest is grey.

    def _cols(self, w):
        # The folder column is as wide as the longest folder on the screen, and
        # only on a wide screen; on a narrow one WORKING shows it as its text.
        wide = w >= 110
        paths = [self._path(sec, i) for sec, _ in SECTIONS for i in (self.view or {}).get(sec) or []] if wide else []
        return {"lead": 13, "age": 9, "name": 28 if wide else 20,
                "path": min(PATH_CELLS, max(map(len, paths), default=0)), "kind": 9 if w >= 100 else 0}

    @staticmethod
    def _path(sec, item):
        """The folder of a row: the session's cwd, or a free terminal's path."""
        if sec == "terminals":
            return item["path"]
        return short_path(item["s"]["cwd"]) if item["s"].get("cwd") else ""

    # How bright a row's name and text are: what needs the user stands out, what
    # waits or works is softer, and FREE is grey.
    TONE = {"need": ("text", "text"), "todo": ("text", "text"), "pending": ("soft", "soft"),
            "working": ("soft", "soft"), "free": ("dim", "dim"), "terminals": ("text", "dim")}

    def _row_parts(self, sec, item, path_col=False):
        """(lead, age, kind, tags, text) of one row; the lead, tags and text can carry color.
        path_col: the row has a folder column, so the text need not name the folder."""
        P, s, sc = self.pal, item["s"], item["fresh"] or {}
        acc, dim, alert = P[sec], fg(P["dim"]), fg(P["alert"])
        now_ms = time.time() * 1000
        since = fmt_wait(max(0, now_ms - s["statusSince"]) / 3.6e6) if "statusSince" in s else ""
        tags, text = [], ""
        if sec == "terminals":
            where = "" if path_col or item["path"] == item["s"]["name"] else item["path"] + "  "
            return f"{fg(acc)}❯{R}", "", item["job"], [], where + item["tty"]
        if sec == "need":
            eff = item["eff"]
            level = P["high"] if eff >= HIGH else P["mid"] if eff >= MID else P["low"]
            lead = f"{fg(level)}{B}{eff:>3.0f}{R} " + look.bar(eff, PRIORITY_CELLS, level, P["track"])
            age, kind = fmt_wait(item["waited_h"]), KIND_LABEL.get(sc.get("kind"), sc.get("kind") or "")
            text = sc.get("ask") or f"{dim}scoring...{R}"
            if item.get("woke"):
                wk = item["woke"]
                tags.append(f"{alert}{B}WAKE-UP{R}{alert} {wk['reason']}, not sent: {wk['why_not']}{R}")
            if item.get("woke_failed"):
                tags.append(f"{alert}{B}WAKE-UP{R}{alert} {item['woke_failed']['why']}{R}")
            if s["status"] == "waiting":  # an open dialog: the session can do nothing until it is answered
                tags.append(f"{dim}◆ dialog open {since}{R}")
            if sc.get("deadline"):
                tags.append(f"{alert}due {sc['deadline']}{R}")
            if sc.get("effort_min") is not None:
                text += f"{dim}  ~{sc['effort_min']} min{R}"
        elif sec == "todo" and item.get("ask_q"):  # a question queued with claude-focus ask
            a = item["ask_q"]
            lead, age, kind = f"{fg(acc)}?{R}", fmt_wait(item["waited_h"]), "question"
            more = len(a["questions"]) - 1
            text = item["needs"] + (f"{dim} (+{more} more){R}" if more else "")
            if a.get("default"):
                text += f"{dim}  ·  meanwhile: {a['default']}{R}"
            if item.get("pending"):
                text += f"{dim}  ·  it also waits for: {item.get('why', '')}{R}"
            if a.get("costly_after"):
                tags.append(f"{alert}{B}costly since {fmt_when(a['costly_after'])}{R}" if q.overdue(item, now_ms)
                            else f"{dim}costly from {fmt_when(a['costly_after'])}{R}")
        elif sec == "todo":
            lead, age, kind = f"{fg(acc)}☐{R}", fmt_wait(item["waited_h"]), "your task"
            text = item["needs"] + f"{dim}  ·  then waiting for: {item.get('why', '')} "\
                                   f"(wakes {fmt_when(item['wake'])}){R}"
        elif sec == "pending":
            p, e = item.get("pending"), item["e"]
            at = item["back"] if item.get("deep") else item["wake"]  # deep snooze: when it is back for sure
            left = at - now_ms
            lead = f"{fg(acc)}{fmt_when(at)}{R}"
            age = f"in {fmt_wait(left / 3.6e6)}" if left > 60000 else "now"
            snoozed = e.get("snooze_stamp") == s["statusSince"] and (e.get("snooze_until") or 0) > now_ms
            kind = ("snoozed" if snoozed else "re-send" if item.get("woke_failed") else "check" if p and p.get("check")
                    else "wait" if p else "later")
            text = item.get("why", "")
            if item.get("task_later"):  # pending --needs-from: the user's task comes at its time
                at, task = item["task_later"]
                text = f"your task from {fmt_when(at)}: {task}{dim}  ·  it waits for: {text}{R}"
        elif sec == "working":
            glyph, kind = (("◐", "scoring") if item.get("scoring")  # its turn ended; the score comes
                           else ("◌", "shells") if s["status"] == "shell" else ("●", "busy"))
            lead, age = f"{fg(acc)}{glyph}{R}", since
            text = "" if path_col else short_path(s.get("cwd"))
        else:  # free
            done = item["e"].get("dismissed_stamp") == s["statusSince"]
            lead, age, kind = f"{fg(acc)}○{R}", since, "done" if done else "seen" if item.get("seen") else "nothing"
            text = sc.get("ask") or item.get("why", "")
        if sec != "working" and s["status"] == "shell":
            tags.append(f"{dim}◌ shells{R}")  # it asks the user while its background shells run
        if s.get("dup"):
            tags.append(f"{alert}{B}DUPLICATE ×{s['dup']}{R}")
        if item["e"].get("skips"):
            tags.append(f"{alert}snoozed {item['e']['skips']}×{R}")
        if s.get("asleep"):
            tags.append(f"{dim}☾ waking{R}" if s["asleep"].get("waking") else f"{dim}☾ asleep{R}")
        elif not self.pane_of(s):
            tags.append(f"{dim}desktop, not running{R}" if s.get("dormant")  # Enter opens it, which starts it
                        else f"{dim}desktop{R}" if self.desktop_of(s)  # Enter opens it in Claude Desktop
                        else f"{dim}background session{R}" if s.get("jobId") or s.get("id")
                        else f"{alert}no pane{R}")
        if item["e"].get("keep_awake"):
            tags.append(f"{dim}☀ kept awake{R}")
        r, by = item.get("realm"), item.get("realm_by")
        if r and (by == "you" or (r == "personal" and self.cfg.get("view") not in realm.REALMS)):
            tags.append(f"{dim}{'✎ ' if by == 'you' else ''}{r}{R}")  # personal in All; your choice in every view
        return lead, age, kind, tags, text

    def row(self, sec, item, w, selected=False):
        P, cols = self.pal, self._cols(w)
        lead, age, kind, tags, text = self._row_parts(sec, item, path_col=bool(cols["path"]))
        name_tone, text_tone = ("text", "text") if selected else self.TONE[sec]
        find = self.finding()
        name = look.highlight(look.cut(item["s"].get("name") or "?", cols["name"]), find)
        name = f"{fg(P[name_tone])}{B if name_tone != 'dim' else ''}{name}{R}"
        mark = f"{fg(P[sec])}{P.get('marker', '▌')}{R} " if selected else "  "
        line = (mark + look.pad(lead, cols["lead"]) + look.pad(f"{fg(P['dim'])}{age}{R}", cols["age"], right=True)
                + "  " + look.pad(name, cols["name"]) + "  ")
        if cols["path"]:
            path = look.highlight(look.cut_left(self._path(sec, item), cols["path"]), find)
            line += look.pad(f"{fg(P['dim'])}{path}{R}", cols["path"]) + "  "
        if cols["kind"]:
            line += look.pad(f"{fg(mix(P[sec], P['bg'], 0.8))}{look.cut(kind, cols['kind'])}{R}", cols["kind"]) + " "
        line += "".join(t + "  " for t in tags) + fg(P[text_tone]) + look.highlight(text, find) + R
        if not selected:
            return fit(line, w)
        out = self._on(line, P[sec], w)
        # A theme with "select" draws the selected row in one color, without the marks: mark it again.
        return look.highlight(out, find) if P.get("select") and find else out

    def _on(self, line, color, w):
        """The selected row: on a tint of its section's color; in a theme with
        "select", all in one color, on its bar (or none)."""
        P = self.pal
        if P.get("select"):
            text, back = P["select"]
            plain = fg(text) + look.ANSI.sub("", line)
            return look.on(plain, back, w) if back else look.pad(fit(plain, w), w) + R
        return look.on(line, mix(color, P["bg"], 0.16), w)

    def section_title(self, sec, title, n, w):
        P, acc, rule = self.pal, self.pal[sec], self.pal.get("rule", "─")
        count = f" {fg(acc)}{n}{R}" if n != "" else ""  # "": a title without a count (the start step)
        if P.get("frame"):  # a divider of the frame: ╟─ NEED YOU 3 ───╢ (see _framed)
            head = f"{fg(P['frame'])}{rule} {fg(acc)}{B}{title}{R}{count} "
            return head + fg(P["frame"]) + rule * max(0, w - width(head)) + R
        head = f" {bg(mix(acc, P['bg'], 0.24))}{fg(acc)}{B} {title} {R}{count} "
        return head + fg(P["faint"]) + rule * max(0, w - width(head)) + R

    def _framed(self, line, inner):
        """A line of the list inside the theme's frame. A section title (it
        starts with the theme's rule, ─) joins the frame as a divider."""
        box, fc = self.pal.get("box") or themes.DOUBLE, fg(self.pal["frame"])
        side = box[6:8] if look.ANSI.sub("", line).startswith(self.pal.get("rule", "─")) else box[3] * 2
        return f"{fc}{side[0]}{R}" + look.pad(fit(line, inner), inner) + f"{fc}{side[1]}{R}"

    def _border(self, inner, top):
        """The top or the bottom line of the theme's frame; the top one can
        carry the theme's title in its middle."""
        P = self.pal
        box, fc = P.get("box") or themes.DOUBLE, fg(P["frame"])
        left, right = (box[0], box[2]) if top else (box[4], box[5])
        text, tf, tb = (P.get("title") if top else None) or ("", None, None)
        if not text:
            return f"{fc}{left}{box[1] * inner}{right}{R}"
        text = look.cut(f" {text} ", inner)
        a = (inner - len(text)) // 2
        return (f"{fc}{left}{box[1] * a}{R}{fg(tf)}{bg(tb) if tb else ''}{text}{R}"
                f"{fc}{box[1] * (inner - a - len(text))}{right}{R}")

    def _title_line(self, v, w, now):
        P = self.pal
        counts = [(sec, len(v.get(sec, []))) for sec, _ in SECTIONS]
        extra = []
        if self.elsewhere:
            extra.append(f"{self.elsewhere} elsewhere (a)")
        if self.scoring_now():
            extra.append(f"scoring {len(self.scoring_now())}")
        if not self.engine:
            extra.append("service" if self.remote.get("mode") == "service" else "engine in another window")
        clock = now.strftime("%H:%M")
        view = self.cfg.get("view")
        title = "CLAUDE FOCUS" + (f" · {realm.LABEL[view].upper()}" if view in realm.REALMS else "")
        if self.focused:  # a full-width green bar: this window gets the keys
            right = "   ".join([f"{n} {COUNT_LABEL[sec]}" for sec, n in counts] + extra + [clock])
            gap = " " * max(1, w - len(title) - 2 - len(right))
            bar = fg(P["bar"][0]) + bg(P["bar"][1]) + B if P.get("bar") else FOCUS_BAR
            return f"{bar} {title}{gap}{right} {R}"
        parts = [f"{fg(P[sec]) if n else fg(P['faint'])}{B}{n}{R} {fg(P['dim'])}{COUNT_LABEL[sec]}{R}"
                 for sec, n in counts]
        right = "   ".join(parts + [f"{fg(P['dim'])}{x}{R}" for x in extra] + [f"{fg(P['text'])}{clock}{R}"])
        left = f" {fg(P['text'])}{B}{title}{R}"
        return left + " " * max(1, w - width(left) - width(right) - 1) + right + " "

    def _folder_lines(self, w, room):
        """The folder picker: what the user typed, then the matching folders
        with the matched letters bright, and when a session last ran there.
        The list scrolls to keep the selected folder in view. Below it, the
        new folder that what the user typed would make (always in view)."""
        P, acc, term = self.pal, self.pal["terminals"], self.pick["term"]
        dim = fg(P["dim"])
        lines = [self.section_title("terminals", f"NEW SESSION IN {term['tty']}", len(self.matches), w)]
        hint = "" if self.buf else (f"   {dim}type to search: a folder name, its first letters, a new name, "
                                    f"or words from a past session{R}")
        lines.append(f"  {fg(acc)}{B}›{R} {fg(P['text'])}{self.buf}{R}{fg(acc)}█{R}{hint}")
        new = []
        if self.new_folder:
            on = self._creating()
            line = (f"{fg(acc)}{P.get('marker', '▌')}{R} " if on else "  ") + f"{fg(acc)}{B}+ new folder{R} " \
                f"{fg(P['text'] if on else P['soft'])}{look.cut_left(short_path(self.new_folder), w - 20)}{R}"
            new = [self._on(line, acc, w) if on else line]
        new += self._hit_lines(w, max(3, (room - len(lines) - len(new)) // 2))
        if not self.matches:
            return lines + [f"  {dim}No folder matches.{R}"] + new
        sel = self.pick["sel"] if self.pick["sel"] < len(self.matches) else \
            len(self.matches) - 1 if self._creating() else 0  # a past session selected: the folders from the top
        show = max(1, room - len(lines) - len(new))
        start = sel - show + 1 if sel >= show else 0
        shown = self.matches[start:start + show]
        texts = [short_path(p) for p, _, _ in shown]
        pw = min(max(map(len, texts)), w - 20)
        now = time.time()
        for n, ((_, when, used), text) in enumerate(zip(shown, texts)):
            selected = start + n == self.pick["sel"]
            text = look.cut_left(text, pw)
            hit, tone = folders.marks(text, self.buf), fg(P["text"] if selected else P["soft"])
            body = "".join(f"{fg(acc)}{B}{c}{R}" if i in hit else f"{tone}{c}{R}" for i, c in enumerate(text))
            age = f"{dim}{ago(when)}{R}" if used else f"{fg(P['faint'])}no recent session{R}"
            line = (f"{fg(acc)}{P.get('marker', '▌')}{R} " if selected else "  ") + look.pad(body, pw) \
                + f"  {age}"
            lines.append(self._on(line, acc, w) if selected else line)
        return lines + new

    def _hit_lines(self, w, room):
        """Below the folders: the past sessions that match what the user typed,
        in two groups under their own headings (history.search: the name,
        description or folder match, then only the conversation), each with
        what it is about (history.label), its folder, last activity, and the
        words found in it, else its last prompt. At most room rows; the list
        scrolls to keep the selection in view, and says how many sessions are
        above and below it."""
        if not self.hits:
            return []
        # The sessions in the to-do color, apart from the green folders; what
        # matched the typed words in green, as in the folders above.
        P, acc, sacc = self.pal, self.pal["terminals"], self.pal["todo"]
        dim, soft, faint, match = fg(P["dim"]), fg(P["soft"]), fg(P["faint"]), fg(acc) + B
        words = [x for x in self.buf.lower().split() if x]
        hit = self._hit()
        heads = {"named": "in the name, description or folder", "talk": "found in the conversation"}
        items = []  # a group heading (its text) or a session (its dict), in screen order
        for group, title in heads.items():
            found = [h for h in self.hits if h.get("group", "named") == group]
            if found:
                items += [f"  {fg(sacc)}{B}{title}{R} {faint}{len(found)}{R}"] + found
        at = next((n for n, x in enumerate(items) if x is hit), 0)
        show = max(1, room - 1)
        if len(items) > show:
            show = max(1, show - 2)  # room for the "more" lines
        start = at - show + 1 if at >= show else 0
        end = start + show
        heading = next((x for x in reversed(items[:start]) if isinstance(x, str)), None)
        sticky = heading if heading and isinstance(items[start], dict) and show > 1 else None
        if sticky:
            start += 1  # the first row makes room for the heading of its group
        above = sum(1 for x in items[:start] if isinstance(x, dict))
        below = sum(1 for x in items[end:] if isinstance(x, dict))
        visible = ([sticky] if sticky else []) + items[start:end]
        lines = [self.section_title("todo", "PAST SESSIONS", len(self.hits), w)]
        if above:
            lines.append(f"    {faint}↑ {above} more{R}")
        lw = min(max(30, w // 2 - 24), max(len(h["label"]) for h in self.hits))
        now = time.time()
        for h in visible:
            if isinstance(h, str):
                lines.append(h)
                continue
            on = h is hit
            path = look.cut_left(short_path(h["cwd"]), 24)
            head, _, name = path.rpartition("/")
            where = (f"{dim}{head}/{R}" if head else "") + f"{soft}{name}{R}"  # the folder's own name brighter
            when = f"{soft if now - (h['last_at'] or 0) < 86400 else dim}{ago(h['last_at'] or 0)}{R}"
            snip = (h["snippet"] or "").replace("\x01", f"{R}{match}").replace("\x02", f"{R}{dim}")
            snip = f"{dim}{snip}{R}" if snip else ""
            if not snip and h.get("last") and h["last"] not in h["label"]:
                snip = f"{faint}last prompt:{R} {dim}{h['last']}{R}"
            line = ((f"{fg(sacc)}{P.get('marker', '▌')}{R} " if on else "  ")
                    + look.pad(marked(look.cut(h["label"], lw), words, fg(P["text"]), match), lw)
                    + "  " + look.pad(where, 24) + "  " + look.pad(when, 9) + (f"  {snip}" if snip else ""))
            line = fit(line, w)
            lines.append(self._on(line, sacc, w) if on else line)
        if below:
            lines.append(f"    {faint}↓ {below} more{R}")
        return lines

    def _settings_lines(self, w):
        """The settings screen (i): each setting, its value (on in green, off
        faint) and what it does; the selected one highlighted, or open for
        typing."""
        P, acc = self.pal, self.pal["todo"]
        dim, faint = fg(P["dim"]), fg(P["faint"])
        lines = [self.section_title("todo", "SETTINGS", "", w), ""]
        kw = max(len(k) for k, _, _ in SETTINGS)
        for n, (key, kind, about) in enumerate(SETTINGS):
            on = n == self.set_sel
            value = self.cfg.get(key)
            if on and self.set_edit:
                shown = f"{fg(P['text'])}{self.buf}{R}{fg(acc)}█{R}"
            elif value is True:
                shown = f"{fg(P['terminals'])}{B}on{R}"
            elif value in (False, "", None):
                shown = f"{dim}off{R}"
            else:
                shown = f"{fg(P['text'])}{look.cut(str(value), 30)}{R}"
            line = ((f"{fg(acc)}{P.get('marker', '▌')}{R} " if on else "  ")
                    + f"{fg(P['text'] if on else P['soft'])}{look.pad(key, kw)}{R}  "
                    + look.pad(shown, 32) + f"  {dim}{about}{R}")
            line = fit(line, w)
            lines.append(self._on(line, acc, w) if on else line)
        lines += ["", f"  {faint}Saved in {short_path(store.CONFIG)}; the rest of the settings are in that "
                      f"file (README, Configuration).{R}"]
        return lines

    def _start_lines(self, w):
        """The step after the folder picker, in a folder where Claude Code ran
        before: a new session, the last one continued, or an earlier one
        resumed from Claude Code's own list. Each row shows its command."""
        P, acc, term, path = self.pal, self.pal["terminals"], self.pick["term"], self.pick["path"]
        dim = fg(P["dim"])
        n, last = self.pick["past"]
        about = f"{n} session{'s' if n != 1 else ''} here, the last {ago(last)}"
        running = sum(1 for s in self.sessions if s.get("cwd") == path)
        if running:
            about += f"; {running} of them run{'s' if running == 1 else ''} now"
        lines = [self.section_title("terminals", f"NEW SESSION IN {term['tty']}", "", w),
                 f"  {fg(P['text'])}{B}{look.cut_left(short_path(path), w - 4)}{R}   {dim}{about}{R}", ""]
        lw = max(len(label) for _, label, _ in START_KINDS)  # the commands in one column
        last = folders.last_session_id(path)
        last_s = next((s for s in self.sessions if s["sessionId"] == last), None) if last else None
        for i, (key, label, flags) in enumerate(START_KINDS):
            on = i == self.pick["kind"]
            what = f"{self.cfg['new_session_command']}{flags}"
            if key == "c" and last_s:
                what = (f"it runs already ({last_s.get('name')}): "
                        + ("wake it in its pane" if last_s.get("asleep") else "go there"))
            line = ((f"{fg(acc)}{P.get('marker', '▌')}{R} " if on else "  ") + f"{fg(acc)}{B}{key}{R}  "
                    f"{fg(P['text'] if on else P['soft'])}{look.pad(label, lw)}{R}"
                    f"   {dim}{what}{R}")
            lines.append(self._on(line, acc, w) if on else line)
        return lines

    def render(self):
        cols, rows_n = shutil.get_terminal_size((100, 40))
        w = max(50, cols - 1)
        P = self.pal
        v = self.view or {"need": [], "todo": [], "working": [], "pending": [], "free": [], "terminals": []}
        now = dt.datetime.now()
        top_lines = [self._title_line(self.in_view() if self.view else v, w, now)]  # the view's counts, also while / filters
        v = dict(v, **self.shown()) if self.view else v
        trouble = self.scorer_error()
        said = health.line(trouble) if isinstance(trouble, dict) else (
            (True, f"Scorer error: {trouble}") if trouble else None)  # an older service writes text
        if said:
            red, text = said
            top_lines.append(f"  {fg(P['alert'] if red else P['todo'])}{text}{R}")
        if self.update_v:
            top_lines.append(f"  {fg(P['todo'])}claude-focus {self.update_v} is out (this is {__version__}): "
                             f"{B}U{R}{fg(P['todo'])} installs it{R}")
        plan = self.restore_plan() if self.mode == "main" else None
        if plan:
            n = sum(len(x["panes"]) for x in plan[0])
            when = fmt_when(self.prev_layout["at"])
            top_lines.append(f"  {fg(P['pending'])}{B}{n} window{'s' if n != 1 else ''} from before the iTerm2 "
                             f"restart {'are' if n != 1 else 'is'} closed (layout saved {when}). "
                             f"Press R to restore them.{R}")
        frame = P.get("frame")  # a theme that frames the list (Norton Commander): two columns less inside
        inner = w - 2 if frame else w
        top_lines.append(self._border(inner, top=True) if frame else "")

        # The keys are the last line of the screen, the flash just above the rule.
        bottom_lines = [f"  {fg(P['working'])}{self.msg}{R}" if self.msg and time.time() < self.msg_until else "",
                        self._border(inner, top=False) if frame else fg(P["faint"]) + P.get("rule", "─") * w + R]
        if self.mode == "restore" and self.restore_lines:
            bottom_lines += [f"  {fg(P['pending'])}{B}{self.restore_lines[0]}{R}"]
            bottom_lines += [f"  {fg(P['text'])}{line}{R}" for line in self.restore_lines[1:]] + [""]
        keys = self._keys_line(now)
        status = P.get("status")  # a theme's own text at the right of the key line; the keys give way
        if status and w >= len(status) + 40:
            keys = look.pad(fit(keys, w - len(status) - 3), w - len(status) - 1) + f"{fg(P['soft'])}{status}{R}"
        bottom_lines.append(keys)

        room = max(3, rows_n - len(top_lines) - len(bottom_lines))
        # The rows keep their places: the selection changes only the highlight.
        sec, item = self.selected()
        list_lines, sel_line = [], None
        if self.mode == "folders":
            list_lines = self._folder_lines(inner, room)
        elif self.mode == "start":
            list_lines = self._start_lines(inner)
        elif self.mode == "settings":
            list_lines = self._settings_lines(inner)
        elif self.finding() and not self.rows():
            list_lines += [f"  {fg(P['dim'])}No session has “{self.finding()}” in its name, folder or text.{R}"]
        elif self.finding():
            pass  # a filtered list: whether something needs the user is not the question here
        elif not self.rows():
            list_lines += [f"  {fg(P['dim'])}No Claude sessions and no free terminal.{R}"]
        elif not v.get("need") and not v.get("todo"):
            list_lines += [f"  {fg(P['terminals'])}{B}✓ Nothing needs you now.{R}"]
        for key, title in SECTIONS if self.mode not in ("folders", "start", "settings") else ():
            groups = [(title, v.get(key) or [])]
            if key == "pending":  # deep snooze last (queue.classify), under its own title
                groups = [(title, [i for i in groups[0][1] if not i.get("deep")]),
                          ("DEEP SNOOZE", [i for i in groups[0][1] if i.get("deep")])]
            for head, items in groups:
                if not items:
                    continue
                if list_lines:
                    list_lines.append("")
                list_lines.append(self.section_title(key, head, len(items), inner))
                for i in items:
                    if i is item:
                        sel_line = len(list_lines)
                    list_lines.append(self.row(key, i, inner, selected=i is item))
            if key == "pending" and not self.show_deep and not self.finding():
                deep = self.deep_rows()
                if deep:
                    if list_lines and not groups[0][1]:
                        list_lines.append("")
                    list_lines.append(self._deep_line(deep, inner))
        start = 0
        if len(list_lines) > room and sel_line is not None and sel_line >= room - 1:
            start = min(sel_line - room + 2, len(list_lines) - room)
        shown = list_lines[start:start + room]
        if start + room < len(list_lines):
            shown[-1] = f"  {fg(P['dim'])}… {len(list_lines) - start - room + 1} more lines (↓){R}"
        shown += [""] * (room - len(shown))  # a short list: blank lines push the keys down
        if frame:
            shown = [self._framed(x, inner) for x in shown]
            bottom_lines[0] = self._framed(bottom_lines[0], inner)
        lines = [fit(x, w) for x in top_lines + shown + bottom_lines]
        if P.get("upper"):
            lines = [look.upper(x) for x in lines]
        if P.get("paint"):  # every line on the theme's background, the keys on theirs; \033[K fills the rest
            keys_bg = (P.get("keys") or {}).get("bg") or P["bg"]
            lines = [look.on(x, keys_bg if n == len(lines) - 1 else P["bg"], w)[:-len(R)]
                     for n, x in enumerate(lines)]
        frame = "\n".join(lines)
        if frame == self.last_frame:
            return
        self.last_frame = frame
        # Synchronized update + overwrite in place (no full clear): no flicker.
        body = "\033[K\n".join(lines)
        sys.stdout.write("\033[?2026h\033[H" + body + "\033[K\033[J" + R + "\033[?2026l")
        sys.stdout.flush()

    def _key(self, cap, label):
        P = self.pal
        k = P.get("keys")
        if k:  # the theme's key line: the key, then its label, each in its own colors and format
            (cap_fg, cap_bg), (label_fg, label_bg) = k["cap"], k["label"]
            return (f"{bg(cap_bg) if cap_bg else ''}{fg(cap_fg)}{B}{k['fmt'][0].format(cap)}{R}"
                    f"{bg(label_bg) if label_bg else ''}{fg(label_fg)}{k['fmt'][1].format(label)}{R}")
        return f"{bg(P['key'])}{fg(P['text'])}{B} {cap} {R} {fg(P['dim'])}{label}{R}"

    def _sep(self):
        """What stands between two keys of the key line."""
        return (self.pal.get("keys") or {}).get("sep", "   ")

    def _keys_line(self, now):
        P = self.pal
        if self.mode == "restore":
            return "  " + self._sep().join([self._key("y", "open them"), self._key("n", "no, do not offer this layout again"),
                                     self._key("esc", "back")])
        if self.mode == "find":
            n, total = len(self.rows()), sum(len(self.in_view().get(sec) or []) for sec, _ in SECTIONS)
            count = (f"{n} of {total}" if self.query else "name, folder or text; case does not matter")
            return (f"  {fg(P['text'])}{B}/{R}{fg(P['text'])}{self.query}█{R}  {fg(P['dim'])}{count}{R}   "
                    + self._sep().join([self._key("↑↓", "select"), self._key("⏎", "go"),
                                        self._key("esc", "done")]))
        if self.mode == "close":
            name = (self.closing or {}).get("name") or "this session"
            return (f"  {fg(P['need'])}{B}Close {name} with /exit?{R} {fg(P['dim'])}Its conversation stays: "
                    f"a free terminal finds it again.{R}   " + self._sep().join(
                        [self._key("y", "close it"), self._key("esc", "cancel")]))
        if self.mode == "snooze":
            opts = [self._key(k, label) for k, label, _ in q.snooze_presets(now)]
            return (f"  {fg(P['pending'])}{B}Snooze until{R}   " + self._sep().join(
                opts + [self._key("t", "type a time"), self._key("esc", "cancel")]))
        if self.mode == "snooze_time":
            return (f"  {fg(P['pending'])}{B}Snooze until{R} {fg(P['dim'])}(HH:MM, +2h, +1d, +2w, "
                    f"YYYY-MM-DD HH:MM){R}  {fg(P['text'])}{self.buf}█{R}")
        if self.mode == "priority":
            return f"  {fg(P['need'])}{B}Priority{R} {fg(P['dim'])}1-100 (0 = automatic){R}  {fg(P['text'])}{self.buf}█{R}"
        if self.mode == "themes":
            names, name = list(look.THEMES), self.cfg["theme"]
            n = names.index(name) + 1 if name in names else 0
            return (f"  {fg(P['text'])}{B}Theme {n}/{len(names)}: {name}{R}  {fg(P['dim'])}"
                    f"{themes.ABOUT.get(name, '')}{R}   " + self._sep().join([
                        self._key("↑↓", "other theme"), self._key("⏎", "keep it"),
                        self._key("esc", f"back to {self.theme_was}")]))
        if self.mode == "settings":
            if self.set_edit:
                return "  " + self._sep().join([self._key("⏎", "save"), self._key("esc", "cancel")])
            kind = SETTINGS[self.set_sel][1]
            what = "switch it" if kind is bool else "type it" if kind is str else "next choice"
            return "  " + self._sep().join([self._key("⏎", what), self._key("↑↓", "select"),
                                            self._key("esc", "back")])
        if self.mode == "start":
            return "  " + self._sep().join([self._key("⏎", "start"), self._key("↑↓", "select"),
                                     self._key("tab", "just go to the terminal"), self._key("esc", "back to the folders")])
        if self.mode == "folders":
            match = self.matches[self.pick["sel"]] if self.pick["sel"] < len(self.matches) else None
            hit = self._hit()
            running = hit and any(s["sessionId"] == hit["session"] for s in self.sessions)
            what = ("go to it: it runs now" if running else "resume this session here" if hit else
                    f"make it, cd there and run {self.cfg['new_session_command']}" if self._creating() else
                    "start there: new, continue or resume" if match and match[2] else
                    f"cd there and run {self.cfg['new_session_command']}")
            return "  " + self._sep().join([self._key("⏎", what),
                                     self._key("↑↓", "select"), self._key("tab", "just go to the terminal"),
                                     self._key("esc", "cancel")])
        keys = [("⏎", "go"), ("↑↓", "select"), ("esc", "top"), ("/", "find"),
                ("v", f"view: {realm.LABEL.get(self.cfg.get('view'), 'All')}"), ("w", "work/personal"),
                ("n", "new session"), ("s", "snooze"),
                *([("l", "hide deep" if self.show_deep else "deep")] if self.deep_rows() else []),  # a narrow bar keeps the last word
                ("u", "unwait"), ("p", "priority"), ("d", "done"), ("x", "close"), ("z", "sleep/wake"),
                ("r", "rescore"), ("t", "theme"), ("i", "settings"), ("q", "quit")]
        if self.update_v:
            keys.insert(-1, ("U", f"update to {self.update_v}"))
        if self.cfg.get("hotkeys"):
            hk = self.cfg["hotkey_go"].replace("ctrl", "⌃").replace("option", "⌥").replace("+", "").upper()
            keys.insert(3, (hk, "go to top"))
        wide = "  " + self._sep().join(self._key(c, label) for c, label in keys)
        status = P.get("status")  # it goes at the right end (render): the keys leave room for it
        if width(wide) <= shutil.get_terminal_size((100, 40)).columns - 1 - (len(status) + 3 if status else 0):
            return wide
        if P.get("keys"):  # the key bar keeps its fields, with one-word labels
            sep = self._sep() if self._sep().strip() else " "
            return " " + sep.join(self._key(c, label.split()[-1]) for c, label in keys)
        return "  " + "  ".join(f"{fg(P['text'])}{B}{c}{R} {fg(P['dim'])}{label.split()[-1]}{R}" for c, label in keys)

    # ---- loops ------------------------------------------------------------

    async def poll_loop(self):
        while True:
            # Cleared before the poll, so a change during it polls again at
            # once. Cleared after it, such a change waited for poll_seconds:
            # an answer's busy status came 3.5 s late on 2026-11-03.
            self.poll_now.clear()
            try:
                await self.poll()
            except Exception as ex:  # keep the screen alive; details in the log
                store.log(f"poll error: {ex!r}")
            self.wake.set()
            try:
                await asyncio.wait_for(self.poll_now.wait(), timeout=self.cfg["poll_seconds"])
                await asyncio.sleep(EVENT_PAUSE)
            except asyncio.TimeoutError:
                pass

    async def render_loop(self):
        while True:
            try:
                self.render()
            except Exception as ex:
                store.log(f"render error: {ex!r}")
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=10)
            except asyncio.TimeoutError:
                pass

    def _spawn(self, coro):
        """asyncio.ensure_future, with the task kept until it ends. The loop
        keeps only weak references to tasks, and asyncio's stream protocol
        only a weak one to its reader: a task that waits for herdr's events
        could be collected while it waited ("Task was destroyed but it is
        pending!", every engine start on Windows, 2026-11-09)."""
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _guard(self, name, coro):
        try:
            await coro
        except Exception as ex:
            store.log(f"{name} stopped: {ex!r}")
            self.flash(f"{name} stopped: {ex!r} (see ~/.claude-focus/focus.log)", 60)

    async def _watch_terminal(self):
        """The service: when detection picks the other terminal now (the
        sessions run there, see terminal.detect), exit, and launchd starts
        the service again on that one."""
        while True:
            await asyncio.sleep(TERMINAL_CHECK_DESKTOP if self.bridge.name == terminal.DESKTOP else TERMINAL_CHECK)
            kind = await asyncio.get_event_loop().run_in_executor(
                None, lambda: terminal.detect(current=self.bridge.name))
            if kind and kind != self.bridge.name:
                store.log(f"service: the sessions run in {kind} now, not {self.bridge.name}: restarting")
                raise SystemExit(0)

    async def run_headless(self):
        store.ensure()
        with open(pend.SERVICE_PID, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        await self.bridge.start()
        store.log(f"service connected to {self.bridge.label} (pid {os.getpid()})")
        self._spawn(self._guard("terminal watch", self._watch_terminal()))
        self._spawn(self._guard("events", self.bridge.watch_events(self.poll_now.set)))
        self._start_watch()
        await self.poll_loop()

    def _start_watch(self, folders=()):
        """Poll at once when a session file or one of folders changes (watch.py).
        The engine leaves out ~/.claude-focus: it writes there itself."""
        loop = asyncio.get_event_loop()

        def changed(path):
            if not (path == store.DIR and self.engine) and not loop.is_closed():
                loop.call_soon_threadsafe(self.poll_now.set)
        watch.start(changed, sessions_mod.SESSIONS_DIR, folders)

    async def run(self):
        store.ensure()
        own = self.bridge.own_pane()
        with open(TUI_FILE, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "session": own}, f)
        await self.bridge.start()
        self.focused = await self.bridge.has_focus(own)
        self._spawn(self._guard("focus watch", self.bridge.watch_focus(own, self._set_focused)))
        if hasattr(self.bridge, "watch_return"):
            self._spawn(self._guard("cmd-tab watch", self.bridge.watch_return(self._home_on_return)))
        self._spawn(self._guard("events", self.bridge.watch_events(self.poll_now.set)))
        self._start_watch((store.DIR,))  # the service writes the scores there
        loop = asyncio.get_event_loop()
        if self.bridge.restores:
            self.prev_layout = await loop.run_in_executor(
                None, lambda: restore.previous_layout(restore.read_history(), restore.iterm_run()))
        keyq = asyncio.Queue()
        if system.WINDOWS:
            threading.Thread(target=_read_keys_windows, args=(loop, keyq), daemon=True).start()
        else:
            fd = sys.stdin.fileno()
            loop.add_reader(fd, lambda: keyq.put_nowait(os.read(fd, 64).decode("utf-8", "ignore")))
        self._spawn(self.poll_loop())
        self._spawn(self.render_loop())
        self._start_hotkeys()
        while True:
            data = await keyq.get()
            for key in tokens(data):
                try:
                    await self.on_key(key)
                except SystemExit:
                    return


async def show_focus(bridge):
    """Bring the open focus screen to the front, or open one."""
    pane = restore.focus_pane()
    if not (pane and await bridge.go(pane, zoom=False)):
        await bridge.open_window([BIN])


def _windows_console():
    """Let the Windows console act on escape sequences (colors, cursor
    moves, the alternate screen): ENABLE_VIRTUAL_TERMINAL_PROCESSING."""
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
    mode = ctypes.c_uint32()
    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)


def main():
    kind = terminal.detect()
    if kind is None:
        sys.exit(terminal.NOT_RUNNING)
    if system.WINDOWS:
        _windows_console()
        restore_tty = lambda: None  # noqa: E731  (msvcrt reads keys without a mode change)
    else:
        import termios
        import tty as ttymod
        fd = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        ttymod.setcbreak(fd)
        restore_tty = lambda: termios.tcsetattr(fd, termios.TCSADRAIN, old)  # noqa: E731
    sys.stdout.write("\033[?1049h\033[?25l\033]0;claude-focus\007\033[2J")
    try:
        terminal.run(lambda bridge: App(bridge).run(), kind)
    except KeyboardInterrupt:
        pass
    finally:
        restore_tty()
        sys.stdout.write("\033[?25h\033[?1049l")
        sys.stdout.flush()

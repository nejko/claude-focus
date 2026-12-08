"""iTerm2 bridge (Python API): find a Claude session's pane by tty, read its
screen, bring it to the front with its pane maximized, and catch hotkeys.
herdr.py has the same methods for herdr."""
import asyncio
import ctypes
import json
import os
import pwd
import re
import shlex
import subprocess
import time

import iterm2

from . import store
from .terminal import SHELLS
from .screen import EMPTY, clean, prompt_state, since_start, without_suggestion

MAXIMIZE = iterm2.MainMenu.View.MAXIMIZE_ACTIVE_PANE.value.identifier

# proc_pidinfo(PROC_PIDVNODEPATHINFO) fills a struct proc_vnodepathinfo: the
# current folder first, as a 152-byte struct vnode_info and a 1024-byte path.
PROC_PIDVNODEPATHINFO, VNODE_INFO, MAXPATHLEN = 9, 152, 1024
_libproc = None


def proc_cwd(pid):
    """The working folder of a process, from the kernel, or None. iTerm2's
    path variable can stay behind: after Claude Code ended in a pane and the
    user typed cd in its shell, it still named the project (2026-11-01)."""
    global _libproc
    try:
        if _libproc is None:
            _libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
        size = 2 * (VNODE_INFO + MAXPATHLEN)
        buf = ctypes.create_string_buffer(size)
        if _libproc.proc_pidinfo(int(pid), PROC_PIDVNODEPATHINFO, ctypes.c_uint64(0), buf, size) != size:
            return None  # the process ended, or is not ours
    except (OSError, TypeError, ValueError):
        return None
    return buf.raw[VNODE_INFO:VNODE_INFO + MAXPATHLEN].split(b"\0", 1)[0].decode(errors="replace") or None


async def with_session_profile(create, **kwargs):
    """create(profile=..., **kwargs) with the session profile (config
    session_profile), else with iTerm2's default. The default can be the green
    free profile, so that every Cmd+N window is a free terminal (2026-11-07);
    the focus screen and restored sessions are no free terminals."""
    try:
        return await create(profile=store.load_config()["session_profile"], **kwargs)
    except Exception:  # no profile of that name
        return await create(**kwargs)


def own_pane():
    """The iTerm2 session id of the pane this process runs in ("" outside iTerm2)."""
    return os.environ.get("ITERM_SESSION_ID", "").split(":")[-1]


GO_WAIT_S = 1.5      # go waits this long for the tab's window to be in front
GO_AGAIN_EVERY = 3   # polls of 0.1 s: then it orders the tab front again
WENT_FILE = os.path.join(store.DIR, ".went")  # touched when claude-focus brings a window front
OWN_GO_S = 3.0       # an activation this soon after that is claude-focus's, not the user's return
CLICK_S = 1.0        # an activation this soon after a mouse press came from a click


def note_went():
    """claude-focus brings an iTerm2 window front (any process: the service,
    a focus window, `claude-focus go`): the activation that follows is not
    the user coming back with ⌘Tab (keyboard_return)."""
    try:
        with open(WENT_FILE, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except OSError:
        pass


def since_went():
    try:
        return time.time() - os.path.getmtime(WENT_FILE)
    except OSError:
        return None


_since_event = None


def since_click():
    """Seconds since the last press of a mouse button anywhere on this Mac
    (CoreGraphics, which needs no permission for this); None when unknown."""
    global _since_event
    try:
        if _since_event is None:
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            f = cg.CGEventSourceSecondsSinceLastEventType
            f.restype, f.argtypes = ctypes.c_double, [ctypes.c_int32, ctypes.c_uint32]
            _since_event = f
        return min(_since_event(0, kind) for kind in (1, 3, 25))  # left, right, other button down
    except (OSError, AttributeError):
        return None


def keyboard_return(went_s, click_s):
    """iTerm2 became the active app from the keyboard (⌘Tab, Spotlight):
    not right after claude-focus's own go (went_s), and not with a click on
    a window or on the Dock (click_s). Unknown click time: not."""
    if went_s is not None and went_s < OWN_GO_S:
        return False
    return click_s is not None and click_s >= CLICK_S


class Bridge:
    name, label = "iterm", "iTerm2"
    profiles = restores = hotkeys = True  # colored profiles, window restore (restore.py), global hotkeys
    sidebar = False                       # no place for the queue but the focus screen (report)

    def __init__(self, connection):
        self.conn = connection
        self.app = None
        # iterm session_id -> {"tty", "tab_id", "session"}. A maximized pane
        # hides the other panes of its tab from the API, so panes are
        # remembered after the first time they are seen.
        self._known = {}
        self.panes = {}  # tty -> iterm session id (the last refresh)
        self.ttys = {}   # (pid, session id) -> tty, so ps runs once for each process

    async def start(self):
        self.app = await iterm2.async_get_app(self.conn)

    def own_pane(self):
        return own_pane()

    async def refresh(self):
        self.panes = await self.pane_map()

    def tty_of(self, s):
        if "tty" not in s:
            proc = (s["pid"], s["sessionId"])  # a process keeps its tty
            if proc not in self.ttys:
                try:
                    tty = subprocess.run(["ps", "-o", "tty=", "-p", str(s["pid"])],
                                         capture_output=True, text=True).stdout.strip()
                except OSError:
                    tty = ""
                if not tty:
                    s["tty"] = ""
                    return ""
                self.ttys[proc] = tty
            s["tty"] = self.ttys[proc]
        return s["tty"]

    def pane_of(self, s):
        """The pane of a session: the one with the tty of its process."""
        return self.panes.get(self.tty_of(s))

    def user_pane(self):
        """The active pane of the front iTerm window, while iTerm2 is the active app."""
        app = self.app
        w = app.current_window if app else None
        if not w or app.app_active is False or not w.current_tab:
            return None
        cur = w.current_tab.current_session
        return cur.session_id if cur is not None else None

    @staticmethod
    def is_free(profile, job, cfg):
        """A free terminal: a pane that shows the green profile (config "free_profile")."""
        return profile == cfg["free_profile"]

    def _visible(self):
        for w in self.app.terminal_windows:
            for t in w.tabs:
                for s in t.sessions:
                    yield t, s

    async def pane_map(self):
        """tty ('ttys004') -> iterm session_id, for every pane, hidden ones too."""
        seen = set()
        for t, s in self._visible():
            seen.add(s.session_id)
            k = self._known.get(s.session_id)
            if k is None:
                try:
                    tty = (await s.async_get_variable("tty") or "").replace("/dev/", "")
                except Exception:  # pane closing while we ask
                    continue
                k = self._known[s.session_id] = {"tty": tty}
            k["tab_id"], k["session"] = t.tab_id, s
        # A maximized pane hides the other panes of its tab from the app model;
        # the raw session list still names them (minimized_sessions).
        try:
            raw = await iterm2.rpc.async_list_sessions(self.conn)
            for win in raw.list_sessions_response.windows:
                for tab in win.tabs:
                    for ms in tab.minimized_sessions:
                        sid = ms.unique_identifier
                        seen.add(sid)
                        k = self._known.get(sid)
                        if k is None:
                            s = self.app.get_session_by_id(sid)
                            if s is None:
                                continue
                            tty = (await s.async_get_variable("tty") or "").replace("/dev/", "")
                            k = self._known[sid] = {"tty": tty, "session": s}
                        k["tab_id"] = tab.tab_id
        except Exception as ex:  # never let discovery break the poll
            store.log(f"hidden pane discovery failed: {ex!r}")
        for sid in list(self._known):
            if sid in seen:
                continue
            k = self._known[sid]
            alive = self.app.get_tab_by_id(k.get("tab_id")) is not None
            if alive:
                try:
                    alive = bool(await k["session"].async_get_variable("tty"))
                except Exception:
                    alive = False
            if not alive:
                del self._known[sid]
        return {k["tty"]: sid for sid, k in self._known.items() if k["tty"]}

    def known_panes(self):
        """(iterm session_id, tty, tab_id) for every pane of the last pane_map()."""
        return [(sid, k["tty"], k.get("tab_id")) for sid, k in self._known.items() if k["tty"]]

    async def pane_info(self):
        """(iterm session_id, tty, profile name, folder, program) for every pane
        of the last pane_map(), oldest pane (lowest tty) first. One request per
        pane, all at once: about 2 ms for 24 panes. The profile is the one the
        pane shows now (after a "Change profile" key), which the profile
        object of the API does not say. The folder is the foreground
        process's own (proc_cwd), iTerm2's path only when that fails."""
        names = ["profileName", "path", "jobName", "jobPid"]
        panes = self.known_panes()
        replies = await asyncio.gather(*[iterm2.rpc.async_variable(self.conn, sid, [], names)
                                         for sid, _, _ in panes], return_exceptions=True)
        out = []
        for (sid, tty, _), reply in zip(panes, replies):
            try:
                values = [json.loads(v) for v in reply.variable_response.values]
            except (AttributeError, TypeError, ValueError):
                continue  # the pane closed while we asked
            if len(values) == len(names):
                profile, path, job, job_pid = values
                out.append((sid, tty, profile, proc_cwd(job_pid) or path, job))
        out.sort(key=lambda p: int(re.sub(r"\D", "", p[1]) or 0))
        return out

    async def set_profile(self, sid, name):
        """Switch a pane to the profile `name`, as a "Change profile" key binding
        do. Session.async_set_profile copies every property and iTerm2 refuses
        it (REQUEST_MALFORMED), so this sends iTerm2's SetProfile escape as
        program output: nothing shows on the screen."""
        s = self.session(sid)
        if s is None:
            return False
        await s.async_inject(f"\033]1337;SetProfile={name}\a".encode())
        return True

    def session(self, sid):
        k = self._known.get(sid)
        return k["session"] if k else None

    async def new_terminal(self, label=None):
        """A new window at a bare shell, as Cmd+N gives, for a new session
        when no terminal is free; in the session profile, since the session
        starts in it at once. Its pane id once the shell runs, or None."""
        note_went()
        try:
            win = await with_session_profile(lambda **k: iterm2.Window.async_create(self.conn, **k))
            tab = win.current_tab or win.tabs[0]
            s = tab.current_session or tab.sessions[0]
        except Exception:  # iTerm2 made no window
            return None
        # Type once the user's shell runs: before that, its startup may eat the
        # keys. iTerm2 starts it through bash (login), which is a shell too.
        try:  # the login shell, also in the service, whose environment may have no $SHELL
            mine = os.path.basename(pwd.getpwuid(os.getuid()).pw_shell)
        except (KeyError, OSError):
            mine = os.path.basename(os.environ.get("SHELL", ""))
        want = {mine} if mine in SHELLS else SHELLS
        for _ in range(40):
            if ((await s.async_get_variable("jobName")) or "").lstrip("-") in want:
                break
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.3)
        tty = ((await s.async_get_variable("tty")) or "").replace("/dev/", "")  # set once the shell runs
        self._known[s.session_id] = {"tty": tty, "tab_id": tab.tab_id, "session": s}
        return s.session_id

    async def screen_text(self, sid, max_lines=45):
        s = self.session(sid)
        if s is None:
            return ""
        try:
            contents = await s.async_get_screen_contents()
        except Exception:
            return ""
        lines = [clean(contents.line(i).string) for i in range(contents.number_of_lines)]
        cur, first = contents.cursor_coord, contents.windowed_coord_range.coordRange.start.y
        lines = since_start(without_suggestion("\n".join(lines), cursor=(cur.x, cur.y - first))).split("\n")
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines[-max_lines:])

    async def prompt_state(self, sid):
        s = self.session(sid)
        try:
            c = await s.async_get_screen_contents()
        except Exception:
            return "other"
        lines = [clean(c.line(i).string) for i in range(c.number_of_lines)]
        # The cursor's line counts the scrollback too (65081 in a long
        # session whose screen starts at line 65023); make it a screen line.
        cur, first = c.cursor_coord, c.windowed_coord_range.coordRange.start.y
        return prompt_state("\n".join(lines), cursor=(cur.x, cur.y - first))

    async def send_prompt(self, sid, text):
        """Type one line into an idle Claude Code prompt and submit it.
        Returns (True, "") or (False, why). Types only into an EMPTY input box:
        never over a draft, never into an open question."""
        s = self.session(sid)
        if s is None:
            return False, "no iTerm pane"
        state = await self.prompt_state(sid)
        if state != EMPTY:
            return False, "the prompt has a draft" if state == "draft" else "the screen shows no empty prompt"
        text = " ".join(text.split())  # one line: a newline would submit early
        await s.async_send_text(text)
        await asyncio.sleep(0.6)
        await s.async_send_text("\r")
        return True, ""

    async def send_text(self, sid, text):
        """Type text as it is: control characters (\\x15, \\r) act as keys."""
        s = self.session(sid)
        if s is None:
            return False
        await s.async_send_text(text)
        return True

    async def open_window(self, command):
        """A new iTerm2 window running command (a line, or an argv list)."""
        if not isinstance(command, str):
            command = " ".join(shlex.quote(a) for a in command)
        note_went()
        await with_session_profile(lambda **k: iterm2.Window.async_create(self.conn, **k), command=command)
        return True

    async def _maximized(self):
        state = await iterm2.MainMenu.async_get_menu_item_state(self.conn, MAXIMIZE)
        return state.checked

    async def _toggle_maximize(self):
        await iterm2.MainMenu.async_select_menu_item(self.conn, MAXIMIZE)
        await asyncio.sleep(0.2)

    async def go(self, sid, zoom=True):
        """Bring the pane to the front. With zoom, the pane fills its window
        (iTerm's Maximize Active Pane); another maximized pane in the same
        tab is restored first."""
        k = self._known.get(sid)
        if not k:
            return False
        tab = self.app.get_tab_by_id(k["tab_id"])
        if tab is None:
            return False
        await self._bring(tab)
        if zoom and await self._maximized() and tab.current_session.session_id != sid:
            await self._toggle_maximize()
        s = self.app.get_session_by_id(sid) or k["session"]
        await s.async_activate(select_tab=True, order_window_front=True)
        await asyncio.sleep(0.15)
        if zoom and len(tab.sessions) > 1 and not await self._maximized():
            await self._toggle_maximize()
        return True

    async def _bring(self, tab):
        """iTerm2 active with this tab's window in front. The tab first, then
        the app: activating iTerm2 raises its key window, and macOS finishes
        that only after the call returns. From another app (a card in Claude
        Desktop) the window that was key before could stay in front: the
        first click showed another window, the second the right one
        (2026-11-26, 25 windows). So the tab is ordered front again until it
        is (at most GO_WAIT_S)."""
        note_went()
        await tab.async_activate(order_window_front=True)
        await self.app.async_activate(raise_all_windows=False, ignoring_other_apps=True)
        for n in range(int(GO_WAIT_S / 0.1)):
            await asyncio.sleep(0.1)
            await self.app.async_refresh_focus()
            w = self.app.current_window
            if self.app.app_active and w is not None and w.current_tab is not None \
                    and w.current_tab.tab_id == tab.tab_id:
                if n >= GO_AGAIN_EVERY:
                    store.log(f"go: iTerm2 showed another window first; its tab came to the front after {n / 10:.1f} s")
                return True
            if n % GO_AGAIN_EVERY == GO_AGAIN_EVERY - 1:
                await tab.async_activate(order_window_front=True)
                await self.app.async_activate(raise_all_windows=False, ignoring_other_apps=True)
        store.log(f"go: the tab {tab.tab_id} was not in front after {GO_WAIT_S} s")
        return False

    async def theme(self):
        """iTerm2's theme now: "dark", "light", or with more words ("light highContrast")."""
        try:
            return await self.app.async_get_variable("effectiveTheme") or ""
        except Exception:
            return ""

    async def has_focus(self, sid):
        """True when iTerm2 is the active app and the pane gets the keys."""
        await self.app.async_refresh_focus()
        w = self.app.current_window
        s = w.current_tab.current_session if w and w.current_tab else None
        return bool(self.app.app_active) and s is not None and s.session_id == sid

    async def activate_own(self):
        """Bring the window that runs claude-focus to the front."""
        sid = own_pane()
        s = self.app.get_session_by_id(sid) if sid else None
        if s:
            _, tab = self.app.get_window_and_tab_for_session(s)
            if tab is not None:
                await self._bring(tab)
            await s.async_activate(select_tab=True, order_window_front=True)

    async def watch_focus(self, sid, on_change):
        await watch_focus(self.conn, self, sid, on_change)

    async def watch_hotkeys(self, bindings):
        await watch_hotkeys(self.conn, bindings)

    async def watch_return(self, on_return):
        """Call on_return() each time iTerm2 becomes the active app from the
        keyboard (keyboard_return), as with ⌘Tab."""
        async with iterm2.FocusMonitor(self.conn) as mon:
            while True:
                update = await mon.async_get_next_update()
                active = update.application_active
                if active is not None and active.application_active and keyboard_return(since_went(), since_click()):
                    await on_return()

    async def watch_events(self, on_change):
        """Nothing to watch: the poll finds new and closed panes."""

    async def report(self, marks):
        """iTerm2 has no place for the queue but the focus screen."""

    async def notify(self, text):
        """The caller prints text: `claude-focus go` runs in a terminal here."""


async def watch_focus(conn, bridge, sid, on_change):
    """Call on_change(True or False) on every focus change of iTerm2: does
    the pane `sid` get the keys now?"""
    async with iterm2.FocusMonitor(conn) as mon:
        while True:
            await mon.async_get_next_update()
            on_change(await bridge.has_focus(sid))


def parse_hotkey(spec):
    """'ctrl+option+n' -> KeystrokePattern."""
    mods = {"ctrl": iterm2.Modifier.CONTROL, "control": iterm2.Modifier.CONTROL,
            "option": iterm2.Modifier.OPTION, "alt": iterm2.Modifier.OPTION,
            "cmd": iterm2.Modifier.COMMAND, "command": iterm2.Modifier.COMMAND,
            "shift": iterm2.Modifier.SHIFT}
    parts = [p.strip().lower() for p in spec.split("+")]
    key = parts[-1]
    keycode = {"space": iterm2.Keycode.SPACE, "return": iterm2.Keycode.RETURN,
               "enter": iterm2.Keycode.RETURN}.get(key) or getattr(iterm2.Keycode, "ANSI_" + key.upper())
    p = iterm2.KeystrokePattern()
    p.required_modifiers = [mods[m] for m in parts[:-1]]
    p.keycodes = [keycode]
    return p, set(p.required_modifiers), keycode


async def watch_hotkeys(conn, bindings):
    """bindings: {spec: async callback}. Swallows the keys in every session."""
    parsed = [(parse_hotkey(spec), cb) for spec, cb in bindings.items()]
    patterns = [p for (p, _, _), _ in parsed]
    async with iterm2.KeystrokeFilter(conn, patterns):
        async with iterm2.KeystrokeMonitor(conn) as mon:
            while True:
                ks = await mon.async_get()
                mods = set(ks.modifiers) - {iterm2.Modifier.FUNCTION, iterm2.Modifier.NUMPAD}
                for spec, ((_, need, keycode), cb) in zip(bindings, parsed):
                    if ks.keycode == keycode and mods == need:
                        store.log(f"hotkey {spec}")
                        asyncio.ensure_future(cb())

"""Claude Desktop (its Code tab) as the place a session runs in.

A session that Claude Desktop hosts has no terminal pane. Claude Code names
it in its row of ~/.claude/sessions/<pid>.json: entrypoint "claude-desktop",
and hostSessionId, Desktop's own id of the session ("local_<uuid>"; for a
session that began in Desktop it is not the session id). The rest of the row
is as for a terminal session (status, waitingFor, name), so the queue, the
scorer and the waits need nothing new. Seen on macOS with Claude Desktop
6.6395 and its Claude Code 2.1.326, 2026-11-25.

Going to such a session is a link that Desktop opens:
claude://code/continue?session=<its id>. Desktop's own Dock menu uses links
of this kind; they are not documented, so a Desktop update can change them.

What Desktop does not give: the session's screen, and a way to type into its
prompt. The claude-focus mod (mod/) fills the second gap: running inside the
session, it writes a heartbeat, ~/.claude-focus/mod/<session id>.json, every
few seconds, and submits the text of ~/.claude-focus/mod/inbox/<session
id>.txt as a prompt of its own when that file comes (send). A wake-up for a
session without the mod is not sent; it shows in NEED YOU as one that could
not be sent.

Bridge is the terminal of a computer where no terminal runs the sessions
(terminal.DESKTOP): it has no panes. With iTerm2 or herdr as the terminal, a
session in Desktop is one without a pane, and Enter still goes to it.
"""
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

from . import sessions, store, system
from .screen import OTHER

ENTRYPOINT = sessions.DESKTOP_ENTRYPOINT
ID = re.compile(r"^local_[A-Za-z0-9-]{1,64}$")  # the ids that Desktop's link handler takes
SESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")  # a Claude Code session id, safe as a file name
NO_TYPING = "Claude Desktop takes no typed message, and the claude-focus mod does not run in it"
MOD_FRESH = 20  # seconds: a heartbeat this new says the mod runs in the session (it writes one every 3 s)


def hosted(s):
    """True for a session that Claude Desktop hosts."""
    return (s or {}).get("entrypoint") == ENTRYPOINT


def session_id(s):
    """Desktop's id of the session, or None: not Desktop's, or an id that its
    link handler would not take."""
    host = (s or {}).get("hostSessionId")
    return host if hosted(s) and isinstance(host, str) and ID.match(host) else None


def link(local_id):
    """The link that opens this session in Claude Desktop."""
    return "claude://code/continue?" + urllib.parse.urlencode({"session": local_id})


def new_session_link(folder=None, prompt=None):
    """The link to Desktop's new-session page, in a folder and with a prompt
    typed in (Desktop never sends the prompt by itself)."""
    params = [(k, v) for k, v in (("folder", folder), ("q", prompt)) if v]
    return "claude://code/new" + ("?" + urllib.parse.urlencode(params) if params else "")


def open_link(url):
    """Hand a link to the system, which gives it to the app registered for
    claude://. (True, "") or (False, why)."""
    try:
        if system.WINDOWS:
            os.startfile(url)  # the shell's "open": the app that registered the scheme
            return True, ""
        r = subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", url],
                           capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as ex:
        return False, f"the link did not open ({ex})"
    if r.returncode:
        return False, ((r.stderr or "").strip().splitlines() or ["the link did not open"])[-1]
    return True, ""


def go(local_id):
    """Bring the session to the front in Claude Desktop. (True, "") or (False, why)."""
    if not local_id or not ID.match(local_id):
        return False, "Claude Desktop gave it no id that a link can name"
    return open_link(link(local_id))


def app_open():
    """Is the Claude Desktop app itself open (not only a Claude Code process
    of it)? On Windows its claude.exe lives in its app folder (WindowsApps,
    or AnthropicClaude for the installer's app), the sessions' claude.exe in
    Claude-Data; on macOS the app's process is "Claude"."""
    if system.WINDOWS:
        try:
            import psutil
            for p in psutil.process_iter(["name", "exe"]):
                exe = (p.info.get("exe") or "").lower()
                if (p.info.get("name") or "").lower() == "claude.exe" and "claude-code" not in exe \
                        and ("windowsapps" in exe or "anthropicclaude" in exe):
                    return True
        except Exception:
            return False
        return False
    try:
        return subprocess.run(["pgrep", "-x", "Claude"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def running():
    """Does Claude Desktop host a Claude Code process now? A session, or one
    of the processes it keeps ready for the next one."""
    return any(r.get("entrypoint") == ENTRYPOINT for r in sessions.registry() or [])


# Claude Desktop keeps a record of each session of its Code tab, with the time
# the session was last in front (lastFocusedAt, Unix ms): it changes when the
# user opens the session in the app, by hand or for a link; and the session's
# title in the app's sidebar (title, "" until the app or the user names it).
# The records are not documented, so an update of the app can move them or
# change their fields; then focused_at and titles find none, only going there
# from the queue counts as seeing a session, and a row shows its folder's
# name. Seen with Claude Desktop 6.6395 on macOS and 6.28899 on Windows
# (MSIX), 2026-11-25.
RECORDS = os.path.join("claude-code-sessions", "*", "*", "local_*.json")  # <account>/<org>/local_<id>.json
_records = {}  # path -> (mtime_ns, the record as _read_record gives it, or None)
DORMANT_DAYS = 7  # a session that does not run shows for a score this new (dormant_rows)


def app_folders():
    """The folders where Claude Desktop keeps its data on this computer
    ($CLAUDE_FOCUS_DESKTOP_DATA in its place: the tests' scratch folder)."""
    if os.environ.get("CLAUDE_FOCUS_DESKTOP_DATA"):
        return [os.environ["CLAUDE_FOCUS_DESKTOP_DATA"]]
    if system.WINDOWS:
        local, roaming = os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")
        # The Store (MSIX) app keeps it in its own folder; an installer's app in AppData\Roaming.
        return ((glob.glob(os.path.join(local, "Claude-Data", "claude_*")) if local else [])
                + ([os.path.join(roaming, "Claude")] if roaming else []))
    if sys.platform == "darwin":
        return [os.path.expanduser("~/Library/Application Support/Claude")]
    return []


def _read_record(path):
    """One record: {"local": Desktop's id of the session, "at": lastFocusedAt,
    "title", "cli": the Claude Code session id, "cwd", "archived"}, a field
    None where the record does not hold it; None when it cannot be read or
    names no id that a link can take."""
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        sid, at, title = rec.get("sessionId"), rec.get("lastFocusedAt"), rec.get("title")
        cli, cwd = rec.get("cliSessionId"), rec.get("cwd")
        archived = rec.get("isArchived") is True
    except (OSError, ValueError, AttributeError):  # gone, half written, not an object
        return None
    if not (isinstance(sid, str) and ID.match(sid)):
        return None
    return {"local": sid,
            "at": int(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None,
            "title": " ".join(title.split()) if isinstance(title, str) and title.strip() else None,
            "cli": cli if isinstance(cli, str) and SESSION_ID.match(cli) else None,
            "cwd": cwd if isinstance(cwd, str) else None, "archived": archived}


def _scan():
    """Every record of Desktop's sessions (_read_record). A record is read
    again only when its file changed, so a poll stays cheap; one that cannot
    be read counts as none."""
    found, paths = [], set()
    for folder in app_folders():
        for path in glob.glob(os.path.join(glob.escape(folder), RECORDS)):
            paths.add(path)
            try:
                mtime = os.stat(path).st_mtime_ns
            except OSError:
                continue
            cached = _records.get(path)
            if cached is None or cached[0] != mtime:
                cached = _records[path] = (mtime, _read_record(path))
            if cached[1]:
                found.append(cached[1])
    for path in set(_records) - paths:
        del _records[path]
    return found


def focused_at():
    """Desktop's id of each session ("local_...") -> when the user last had
    it in front, Unix ms."""
    found = {}
    for rec in _scan():
        if rec["at"] and rec["at"] > found.get(rec["local"], 0):
            found[rec["local"]] = rec["at"]
    return found


def front_session():
    """Desktop's id of the session the app shows now: the one it had in front
    last (the newest lastFocusedAt of its records), or None. The app writes
    the time when the user opens a session, not while it stays shown, so the
    one shown keeps the newest time. A page of the app that is no session
    (a new session's page, settings) leaves it as it was."""
    focused = focused_at()
    return max(focused, key=focused.get) if focused else None


def titles():
    """Desktop's id of each session -> the title its sidebar shows, for the
    sessions that have one."""
    return {rec["local"]: rec["title"] for rec in _scan() if rec["title"]}


def sidebar_name(local_id, folder, named=None):
    """The name Claude Desktop shows for a session in its sidebar: its
    title, else the name of its folder, as the app shows an untitled one.
    named: titles(), read once for many rows."""
    title = (titles() if named is None else named).get(local_id)
    return title or re.split(r"[\\/]", (folder or "").rstrip("\\/"))[-1]


def dormant_rows(state, live, now_ms=None):
    """A row for each session of Claude Desktop that does not run now and
    still matters: a wait or a queued question of its own, a wake-up that
    was not sent, or a score of the last DORMANT_DAYS that needs the user.
    Claude Desktop 18 starts a session's process only when it is opened or
    typed into, so after the app or the computer started again its sessions
    do not run; claude-focus took them for closed, dropped their waits, and
    they left the queue (the twin's test, 2026-12-03). Such a row has no pid
    ("dormant"); going to it opens it, which starts it, and its wait wakes
    it the same way (App._wake_dormant)."""
    from . import queue as q
    now_ms = now_ms or time.time() * 1000
    running = {s["sessionId"] for s in live}
    pending, asks = state.get("pending") or {}, state.get("asks") or {}
    entries = state.get("sessions") or {}
    rows, seen = [], set()
    for rec in _scan():
        cli = rec["cli"]
        if not cli or rec["archived"] or cli in running or cli in seen:
            continue
        e = entries.get(cli) or {}
        sc, wk = e.get("score") or {}, e.get("woke") or {}
        late = wk and not wk.get("delivered")
        needs = (sc and not q.nothing_needed(sc) and now_ms - (sc.get("scored_at") or 0) < DORMANT_DAYS * 86_400_000
                 and e.get("dismissed_stamp") != sc.get("scored_for"))
        if not (cli in pending or cli in asks or late or needs):
            continue
        seen.add(cli)
        since = (wk.get("stamp") if late else None) or sc.get("scored_for") or \
            (pending.get(cli) or {}).get("set_at") or rec["at"] or 0
        rows.append({"sessionId": cli, "key": cli, "pid": None, "cwd": rec["cwd"] or "",
                     "name": sidebar_name(rec["local"], rec["cwd"]), "nameSource": "desktop",
                     "status": "idle", "statusSince": since, "kind": "interactive",
                     "entrypoint": ENTRYPOINT, "hostSessionId": rec["local"], "dormant": True})
    return rows


def mod_dir():
    return os.path.join(store.DIR, "mod")


def inbox_path(session_id):
    return os.path.join(mod_dir(), "inbox", f"{session_id}.txt")


def mod_alive(session_id, now_ms=None):
    """Does the claude-focus mod run in this session now? Its heartbeat
    file names the session and is at most MOD_FRESH seconds old."""
    if not session_id or not SESSION_ID.match(session_id):
        return False
    beat = None
    for attempt in range(2):  # the mod writes the file in place: a read can catch half of it
        try:
            with open(os.path.join(mod_dir(), f"{session_id}.json"), encoding="utf-8") as f:
                beat = json.load(f)
            break
        except OSError:
            return False
        except ValueError:
            time.sleep(0.05)
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    return (isinstance(beat, dict) and beat.get("session") == session_id
            and isinstance(beat.get("at"), (int, float)) and now_ms - beat["at"] < MOD_FRESH * 1000)


def send(session_id, text):
    """Hand text to the claude-focus mod in that session: it submits it as a
    prompt of its own on its next tick, once the session is idle. Never over
    a message it has not taken yet. (True, "") or (False, why)."""
    if not mod_alive(session_id):
        return False, NO_TYPING
    path = inbox_path(session_id)
    if os.path.exists(path) and os.path.getsize(path):  # an empty one is taken: the mod empties it where it cannot move it
        return False, "the mod has not taken the last message for it yet"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"  # the mod reads <id>.txt alone, so it never sees half a message
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        system.replace(tmp, path)
    except OSError as ex:
        return False, f"the message for the mod was not written ({ex})"
    return True, ""


HEARTBEAT_KEEP_H = 24  # a heartbeat this old is of a session that ended (a /clear starts a new one)
TAKEN_KEEP_H = 1       # a message the mod took (inbox/<id>.taken) or emptied, left behind by a crash


def prune(now=None):
    """Remove what the mod leaves behind: heartbeats of ended sessions and
    taken messages. Returns how many files went."""
    now = time.time() if now is None else now
    gone = 0
    for folder, keep_h, old in ((mod_dir(), HEARTBEAT_KEEP_H, lambda n, size: n.endswith(".json")),
                                (os.path.join(mod_dir(), "inbox"), TAKEN_KEEP_H,
                                 lambda n, size: n.endswith(".taken") or (n.endswith(".txt") and not size))):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for n in names:
            path = os.path.join(folder, n)
            try:
                st = os.stat(path)
                if os.path.isfile(path) and old(n, st.st_size) and now - st.st_mtime > keep_h * 3600:
                    os.remove(path)
                    gone += 1
            except OSError:
                continue
    return gone


class Bridge:
    """The terminal of a computer whose sessions all run in Claude Desktop:
    no panes, nothing to read and nothing to type into. The focus screen and
    the service work with it as with iterm.Bridge and herdr.Bridge."""
    name, label = "desktop", "Claude Desktop"
    profiles = restores = hotkeys = sidebar = False
    conn = None

    def __init__(self):
        self.dark = (0, "dark")

    async def start(self):
        pass

    async def refresh(self):
        pass

    def own_pane(self):
        return ""

    def pane_of(self, s):
        return None

    def user_pane(self):
        return None

    @staticmethod
    def is_free(profile, job, cfg):
        return False

    async def pane_info(self):
        return []

    async def set_profile(self, pane, profile):
        return False

    async def screen_text(self, pane, max_lines=45):
        return ""

    async def prompt_state(self, pane):
        return OTHER

    async def send_prompt(self, pane, text):
        return False, NO_TYPING

    async def send_text(self, pane, text):
        return False

    async def go(self, pane, zoom=True):
        return False

    async def open_window(self, command):
        return False

    async def has_focus(self, pane):
        """The focus screen runs in a terminal that this bridge knows nothing
        of: its own window ("") counts as the one with the keys."""
        return not pane

    async def activate_own(self):
        pass

    async def theme(self):
        import asyncio
        import time

        from .herdr import THEME_SECONDS, appearance
        when, theme = self.dark
        if time.time() - when > THEME_SECONDS:
            theme = await asyncio.get_event_loop().run_in_executor(None, appearance)
            self.dark = (time.time(), theme)
        return theme

    async def watch_focus(self, pane, on_change):
        pass

    async def watch_hotkeys(self, bindings):
        pass

    async def watch_events(self, on_change):
        pass

    async def report(self, marks):
        pass

    async def notify(self, text):
        pass

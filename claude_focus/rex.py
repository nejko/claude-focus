"""Rex bridge (https://www.superlogical.com/rex): find a Claude session's
pane, read its screen, type into it and bring it to the front. The same
methods as herdr.Bridge.

Rex has one server that owns every terminal; the Rex app is a client that
draws them. A session holds windows (tabs), a window holds blocks (panes).
A pane id here is Rex's block id ("block:<uuid>"), which never changes.

The server is reached through the `rex` command: `rex do -e <Lua> --json`
runs a short Lua script against the server's API and prints its result, so
one process answers one request, however many API calls it takes (all panes
of 9 sessions with their processes: about 40 ms, measured 2026-12-11 with
Rex 1.0.1, API revision 31).

Two things Rex does not tell (API revision 31):
  - which session the app shows. The pane that gets the user's keys is the
    focused pane of the session that claude-focus last went to, else of the
    session the focus screen runs in; where neither is known, no pane.
  - a pane's own metadata for the sidebar, so the queue shows only in the
    focus screen (sidebar is False).
Going to a pane in another session asks the app to show that session
(its action session.select), which the app does only with Remote Control on
(its Settings, under General)."""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import unquote

from . import store
from .screen import EMPTY, OTHER, clean, prompt_state, since_start, strip_ansi, without_suggestion
from .terminal import command_line, shell_name

API = 31                  # the API revision this was written for (Rex 1.0.1)
TIMEOUT = 10              # seconds for one request
GONE_AFTER = 10           # failed refreshes in a row before the bridge gives up (the server stopped)
FRONT_SECONDS = 1.0       # how long the answer "is the Rex app the front app" is kept
THEME_SECONDS = 30
SHOWN_SECONDS = 600       # how long "the app shows this session" is believed after a jump or a key
NEW_ROW_SECONDS = 10      # how long a tab that was just made is kept while Rex does not list it
KEY_ENV = "CLAUDE_FOCUS_REX_KEY"  # set by the Rex keys (keys_block): the user pressed a key in $REX_BLOCK
TREE_SECONDS = 30        # how long the process tree is kept when no process is new
FOCUS_RECHECK = 2.0      # seconds between two looks at the focus: Rex sends no event for it
SHELL_WAIT = 5.0          # seconds a new tab may take to start its shell
TAIL_BYTES = 32000        # how much of a pane's screen (with its colors) is read, from the end
TERMINAL = "com.superlogical.terminal"
SHELL_FLAVOR = TERMINAL + ".shell"
APP_SUPPORT = os.path.expanduser("~/Library/Application Support")
BUNDLED = os.path.join(APP_SUPPORT, "com.superlogical.rex", "RexServer", "Versions", "Current", "Rex Server.app",
                       "Contents", "MacOS", "rex")
DEFAULT_SOCKET = os.path.join(APP_SUPPORT, "rex", "server.sock")
CURSOR_FORWARD = re.compile(r"\x1b\[(\d*)C")  # Rex draws a run of blank cells as one cursor move

# Every terminal pane of every session, with its processes. A script is
# attached to one session only, so it attaches to each before it asks.
PANES = """
local out = { panes = {}, apps = {} }
for _, c in ipairs((rex.call("client.list") or {}).clients or {}) do
  if c.info and c.info.kind == "app" and c.connection_state == "connected" then
    out.apps[#out.apps + 1] = { client_id = c.client_id, pid = c.principal and c.principal.pid }
  end
end
for _, s in ipairs(rex.call("session.list").sessions) do
  rex.call("session.attach", { session_id = s.session_id })
  local v = rex.call("session.view", { session_id = s.session_id })
  for wi, w in ipairs(v and v.windows or {}) do
    local n = 0
    for _, l in ipairs(w.layers or {}) do n = n + #(l.blocks or {}) end
    for _, l in ipairs(w.layers or {}) do
      for _, b in ipairs(l.blocks or {}) do
        if b.creator_name == "com.superlogical.terminal" then
          local p = rex.call("com.superlogical.terminal.process", { session_id = s.session_id, block_id = b.block_id })
          out.panes[#out.panes + 1] = {
            pane_id = b.block_id, session_id = s.session_id, session = s.label, window_id = w.window_id,
            window = w.label, window_index = wi, panes_in_window = n,
            focused = v.active_window_id == w.window_id and w.focused_block_id == b.block_id,
            child = p and p.child, foreground = p and p.foreground,
          }
        end
      end
    end
  end
end
return out
"""

# The end of a pane's screen and scrollback, with its colors.
TAIL = """
local a = rex.args
rex.call("session.attach", { session_id = a.session })
local f, err = rex.call("com.superlogical.terminal.format",
  { session_id = a.session, block_id = a.block, args = { format = "vt", max_bytes = a.bytes } })
if not f then return { error = tostring(err) } end
if not f.id then return { text = f.content } end
local r, err2 = rex.call("com.superlogical.terminal.blob_read", { session_id = a.session, block_id = a.block,
  args = { id = f.id, offset = math.max(0, (f.total or 0) - a.bytes), max_bytes = a.bytes } })
if not r then return { error = tostring(err2) } end
return { text = r.data, cut = (f.total or 0) > a.bytes }
"""

# The focused pane of a session's active tab.
FOCUS = """
local a = rex.args
rex.call("session.attach", { session_id = a.session })
local v = rex.call("session.view", { session_id = a.session })
for _, w in ipairs(v and v.windows or {}) do
  if w.window_id == v.active_window_id then return { focused = w.focused_block_id } end
end
return {}
"""

# Go to a pane: each app shows its session and tab, the pane takes the focus, and fills its tab.
GO = """
local a = rex.args
local out = { shown = false, refused = nil }
for _, client in ipairs(a.apps) do
  local _, err = rex.call("client.perform", { client_id = client, action = "session.select", origin = "api",
    args = { session_id = a.session, window_id = a.window } })
  if err then out.refused = tostring(err) else out.shown = true end
end
rex.call("session.attach", { session_id = a.session })
local _, err = rex.call("session.focus_block", { session_id = a.session, block_id = a.block })
if err then out.error = tostring(err) return out end
if a.zoom then rex.call("session.zoom_block", { session_id = a.session, block_id = a.block, zoom = true }) end
out.focused = true
return out
"""

# One API call in a session: {result} or {error}.
CALL = """
local a = rex.args
if a.session then rex.call("session.attach", { session_id = a.session }) end
local r, err = rex.call(a.method, a.params)
if err then return { error = tostring(err) } end
return { result = r or {} }
"""


class Error(Exception):
    """Rex refused a request, or no server answered."""


def command(cfg=None):
    """The `rex` command: config "rex_command", else the one on PATH, else
    the one inside the Rex app's server (the background service has no Rex
    pane's PATH)."""
    cfg = cfg or store.load_config()
    return os.path.expanduser(cfg.get("rex_command") or "") or shutil.which("rex") or BUNDLED


def server(cfg=None):
    """The server's address for `rex -S`: config "rex_server", else
    $REX_SERVER (set in every Rex pane), else "" (the local server)."""
    cfg = cfg or store.load_config()
    return cfg.get("rex_server") or os.environ.get("REX_SERVER") or ""


def socket_path(cfg=None):
    """The local server's socket, for "does a Rex server run" without
    starting one. None when the server is not a Unix socket (another host)."""
    address = server(cfg)
    if not address:
        return DEFAULT_SOCKET
    return unquote(address[len("unix://"):]) if address.startswith("unix://") else None


def run_now(args, cfg=None, timeout=TIMEOUT):
    """Run `rex <args>` and return what it printed. Never starts a server."""
    argv = [command(cfg), "--autostart=false"]
    if server(cfg):
        argv += ["-S", server(cfg)]
    try:
        done = subprocess.run(argv + args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as ex:
        raise Error(f"rex {args[0]}: {type(ex).__name__}") from None
    if done.returncode != 0:
        raise Error(f"rex {args[0]}: {(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout


def lua_now(code, args=None, cfg=None, timeout=TIMEOUT):
    """Run a Lua script against the server and return its result. Blocking."""
    out = run_now(["do", "-e", code, "--json", "--args", json.dumps(args or {})], cfg, timeout)
    try:
        return json.loads(out) if out.strip() else {}
    except ValueError:
        raise Error("rex do: no JSON answer") from None


def call_now(method, params=None, session=None, cfg=None):
    """One API call (in a session when it needs one): its result. Blocking."""
    reply = lua_now(CALL, {"method": method, "params": params or {}, "session": session}, cfg)
    if not isinstance(reply, dict) or "error" in reply:
        raise Error(f"rex {method}: {reply.get('error') if isinstance(reply, dict) else reply}")
    return reply.get("result") or {}


def ping(cfg=None, timeout=2.0):
    """The server's answer to whoami ({"rex_version", "api_revision", ...}), or
    None when no server runs. Blocking: for detection and setup. A local
    server is asked only when its socket is there."""
    path = socket_path(cfg)
    if path is not None and not os.path.exists(path):
        return None
    try:
        return json.loads(run_now(["whoami", "--json"], cfg, timeout))
    except (Error, ValueError):
        return None


def remote_control(cfg=None):
    """Does the Rex app take actions from other programs (Remote Control in
    its Settings, under General)? Going to a pane in another session needs
    it. Asks each app for a harmless action ("Refresh Sessions"): True, False
    when an app refused, None when no app is connected or Rex did not answer."""
    try:
        apps = lua_now(PANES, None, cfg).get("apps") or []
    except (Error, AttributeError):
        return None
    if not apps:
        return None
    for app in apps:
        try:
            call_now("client.perform", {"client_id": app["client_id"], "action": "session.refresh", "origin": "api"},
                     cfg=cfg)
        except Error:
            return False
    return True


def config_path():
    """Rex's config file, as Rex finds it: $REX_CONFIG, else rex/init.lua
    under $XDG_CONFIG_HOME or ~/.config."""
    return os.path.expanduser(os.environ.get("REX_CONFIG") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or "~/.config", "rex", "init.lua"))


def lua_string(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def keys_block(command, go, show, start, end):
    """The block that setup adds to Rex's init.lua: two actions that run
    claude-focus, each on a key. The server runs an action without a pane's
    variables, so REX_BLOCK goes along: it says that the terminal is Rex,
    and which pane (so which session) the user was in."""
    def action(name, title, key, arg):
        return (f"rex.action({{ name = {lua_string(name)}, title = {lua_string(title)}, run = function()\n"
                f"  return rex.exec({{ \"/usr/bin/env\", \"{KEY_ENV}=1\", \"REX_BLOCK=\" .. (rex.block_id or \"\"), "
                f"{lua_string(command)}, {lua_string(arg)} }})\nend }})\n"
                f"rex.bind({lua_string(key)}, {lua_string(name)})\n")
    return (f"{start}\n" + action("claude_focus_go", "claude-focus: Go to the Session That Needs You", go, "go")
            + action("claude_focus_show", "claude-focus: Show the Focus Screen", show, "show") + f"{end}\n")


def front_pid():
    """The pid of the front app (macOS), or None."""
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=2).stdout.strip()
        info = subprocess.run(["lsappinfo", "info", "-only", "pid", asn], capture_output=True, text=True,
                              timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\bpid\"?\s*=\s*(\d+)", info)
    return int(m.group(1)) if m else None


def parents(ps_out=None):
    """{pid: parent pid} of every process, from ps."""
    if ps_out is None:
        try:
            ps_out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return {}
    out = {}
    for line in ps_out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            out[int(parts[0])] = int(parts[1])
    return out


def plain(vt):
    """A screen with its colors, as lines: Rex ends a line with CR LF and
    draws blank cells with a cursor move, which would join two words."""
    return CURSOR_FORWARD.sub(lambda m: " " * int(m.group(1) or 1), vt).replace("\r\n", "\n").replace("\r", "\n")


def job_of(row):
    """The program in a pane's foreground ("claude", "-zsh"): the name it was
    started by, since Claude Code's process is named by its version."""
    fg = row.get("foreground") or row.get("child") or {}
    return os.path.basename(fg.get("argv0") or "") or fg.get("name") or ""


class Bridge:
    name, label = "rex", "Rex"
    profiles = restores = hotkeys = False  # iTerm2's: colored profiles, window restore, global hotkeys
    sidebar = False                        # Rex has no pane metadata to show the queue in

    def __init__(self, cfg=None):
        self.cfg = cfg or store.load_config()
        self.version = None
        self.panes = {}         # pane id -> row of PANES
        self.by_pid = {}        # pid of a process between a pane's program and its foreground -> pane id
        self.tree = {}          # pid -> parent pid of every process, as of tree_at
        self.tree_at = 0
        self.tree_stale = True  # a pid was asked for that the tree does not hold: read it at the next refresh
        self.apps = []          # the Rex apps connected to the server: {"client_id", "pid"}
        self.failures = 0
        self.front = (0, None)  # (Unix s, is a Rex app the front app)
        self.dark = (0, "dark")
        self.shown = None       # the session the app shows, as far as claude-focus knows (see the module's text)
        self.shown_at = 0       # the time of the file that self.shown was read from (shown_file)
        self.shown_time = 0     # when the app was last known to show self.shown
        self.refreshed = 0      # when the last refresh ended
        self.refreshing = None  # the refresh that runs now: a second caller waits for it
        self.new_rows = {}      # pane id -> row of the tabs that _new_tab made and a refresh has not listed yet
        self.made_tabs = {}     # pane id -> window id of the tabs that new_terminal made
        self.told_remote = False

    async def _do(self, fn, *args):
        return await asyncio.get_event_loop().run_in_executor(None, fn, *args)

    async def call(self, method, params=None, session=None):
        return await self._do(call_now, method, params, session, self.cfg)

    async def start(self):
        """Connect: a first refresh, which also says whether a server answers.
        In a Rex pane (the focus screen, or a Rex key, which passes the pane
        the user was in), the app shows that pane's session."""
        try:
            await self.refresh()
        except (KeyError, TypeError):
            raise Error("no Rex server answers") from None
        own = self.panes.get(self.own_pane())
        if own:
            self.shown, self.shown_time = own["session_id"], time.time()
            # Written down for the service only where the user is surely there: the focus screen
            # (a terminal) or a Rex key. `claude-focus list` that a Claude session runs has the
            # pane's REX_BLOCK too, in a session the app may not show.
            if os.environ.get(KEY_ENV) or sys.stdout.isatty():
                self._remember(own["session_id"])

    def own_pane(self):
        """The Rex pane this process runs in ("" outside Rex)."""
        return os.environ.get("REX_BLOCK", "")

    # ---- the session the app shows ---------------------------------------
    # Rex does not tell it, so the process that learns it (a jump, a Rex key, the focus screen
    # at its start) writes it down for the others: the background service types wake-ups and
    # must know which pane the user is in.

    @staticmethod
    def shown_file():
        return os.path.join(store.DIR, "rex_shown.json")

    def _remember(self, session):
        self.shown, self.shown_time = session, time.time()
        try:
            os.makedirs(store.DIR, exist_ok=True)
            tmp = self.shown_file() + f".{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"session": session, "at": time.time()}, f)
            os.replace(tmp, self.shown_file())
            self.shown_at = os.path.getmtime(self.shown_file())
        except OSError:
            pass

    def _recall(self):
        """Take the shown session that another process wrote down since, and
        forget one that is older than SHOWN_SECONDS: the user changes the
        session in Rex by hand, and Rex does not say so."""
        try:
            at = os.path.getmtime(self.shown_file())
            if at > self.shown_at:
                with open(self.shown_file(), encoding="utf-8") as f:
                    rec = json.load(f)
                self.shown, self.shown_at, self.shown_time = rec.get("session"), at, float(rec.get("at") or 0)
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        if self.shown and time.time() - self.shown_time > SHOWN_SECONDS:
            self.shown = None

    async def refresh(self, max_age=0.3):
        """Learn every pane and its processes; a refresh that ended less than
        max_age seconds ago stands, and one that runs now is waited for.
        After GONE_AFTER failures in a row, the server has stopped:
        SystemExit, and launchd starts the service again, which waits for a
        terminal."""
        if self.refreshing is not None:
            return await asyncio.shield(self.refreshing)
        if time.time() - self.refreshed < max_age:
            return
        task = self.refreshing = asyncio.ensure_future(self._refresh())
        # Cleared when the refresh ends, not when this caller does: cancelled, it would let a
        # second refresh start beside the first.
        task.add_done_callback(lambda t: setattr(self, "refreshing", None) if self.refreshing is t else None)
        await asyncio.shield(task)

    async def _refresh(self):
        try:
            found = await self._do(lua_now, PANES, None, self.cfg)
            rows = found["panes"] or []
        except (Error, KeyError, TypeError):
            self.failures += 1
            if self.failures >= GONE_AFTER:
                raise SystemExit("the Rex server does not answer")
            raise
        self.failures = 0
        panes = {r["pane_id"]: r for r in rows}
        for pane in [p for p, r in self.new_rows.items()
                     if p in panes or time.time() - r.get("made_at", 0) > NEW_ROW_SECONDS]:
            del self.new_rows[pane]  # listed now, or closed before Rex ever listed it
        panes.update(self.new_rows)  # a tab made a moment ago, which this answer was too early for
        # `ps` costs as much as the request to Rex, so only when a process is new (or seldom).
        pids = [(r.get(k) or {}).get("pid") for r in panes.values() for k in ("child", "foreground")]
        if self.tree_stale or time.time() - self.tree_at > TREE_SECONDS or any(p and p not in self.tree for p in pids):
            self.tree, self.tree_at, self.tree_stale = await self._do(parents), time.time(), False
        self.panes, self.apps = panes, found.get("apps") or []
        self.by_pid = self._chains(panes, self.tree)
        self._recall()
        await self._front()  # after the apps are known: the front app is one of them, or not
        self.refreshed = time.time()

    @staticmethod
    def _chains(panes, tree):
        """{pid: pane id} of every process from a pane's foreground up to
        the pane's program (claude, its shell, login)."""
        out = {}
        for pane, r in panes.items():
            top = (r.get("child") or {}).get("pid")
            pid = (r.get("foreground") or {}).get("pid") or top
            for _ in range(64):  # a process tree is never this deep; a cycle never ends
                if not pid or pid <= 1:
                    break
                out[pid] = pane
                if pid == top:
                    break
                pid = tree.get(pid, 1)
            if top:
                out[top] = pane
        return out

    def pane_of(self, s, tree=None):
        """The pane that runs the session's process: in the pane's
        foreground, between it and the pane's shell (a wrapper), or below the
        foreground. A process that only shares the pane's shell (Claude Code
        suspended with Ctrl-Z) has the pane while the shell is in front, and
        none while another program is: what is typed there would reach that
        program (a wake-up of the suspended session, typed into the session
        that runs in front)."""
        pid = s.get("pid")
        if not pid:
            return None
        # The tree of the last refresh: the focus screen asks for every row at every key, and one
        # `ps` each took the keys more than a second with 27 sessions outside Rex (2026-12-11).
        if tree is None:
            tree = self.tree
            if pid not in tree:
                self.tree_stale = True
        if pid in self.by_pid:
            return self.by_pid[pid]
        for _ in range(64):  # a process tree is never this deep; a cycle never ends
            pid, before = tree.get(pid, 1), pid
            pane = self.by_pid.get(pid)
            if pane:
                row = self.panes.get(pane) or {}
                front = (row.get("foreground") or {}).get("pid")
                # Not "or a shell is in front": a wrapper script that a shell runs is in front as
                # bash, with another Claude session below it.
                return pane if pid == front else None
            if pid <= 1 or pid == before:
                return None
        return None

    async def _front(self, fresh=False):
        when, front = self.front
        if fresh or time.time() - when > FRONT_SECONDS:
            pid = await self._do(front_pid)
            front = None if pid is None else pid in {a.get("pid") for a in self.apps} if self.apps else None
            self.front = (time.time(), front)
        return front

    def user_pane(self):
        """The pane that gets the user's keys, as far as it is known: the
        focused pane of the session the app shows (self.shown), while a Rex
        app is the front app (as of the last refresh)."""
        if self.front[1] is False or not self.shown:
            return None
        return next((p for p, r in self.panes.items() if r.get("focused") and r["session_id"] == self.shown), None)

    async def has_focus(self, pane):
        """True when a Rex app is the front app and the pane is the focused
        one of the session the app shows."""
        row = self.panes.get(pane)
        if not row:
            return False
        if await self._front(fresh=True) is False:
            return False  # another app is in front: nothing to ask Rex
        self._recall()
        if self.shown not in (None, row["session_id"]):
            return False
        try:  # the one session's focus: no processes, no ps (the focus screen asks every 2 s)
            got = await self._do(lua_now, FOCUS, {"session": row["session_id"]}, self.cfg)
        except Error:
            return False
        return isinstance(got, dict) and got.get("focused") == pane

    async def pane_info(self):
        """(pane id, where, profile, folder, program) for every pane of the last
        refresh(), in Rex's order. `where` is session:tab, plus .n when the
        tab has more panes ("Orbico:2.1"). Rex has no profiles (None)."""
        per_tab, out = {}, []
        for r in self.panes.values():
            per_tab.setdefault(r["window_id"], []).append(r["pane_id"])
        for pane, r in self.panes.items():
            where = f"{r.get('session') or '?'}:{r.get('window_index') or '?'}"
            if (r.get("panes_in_window") or 1) > 1:
                where += f".{per_tab[r['window_id']].index(pane) + 1}"
            fg = r.get("foreground") or r.get("child") or {}
            out.append((pane, where, None, fg.get("cwd") or "", job_of(r)))
        return out

    @staticmethod
    def is_free(profile, job, cfg):
        """A free terminal: a pane at a bare shell."""
        return shell_name(job) is not None

    async def _screen(self, pane):
        """The end of the pane's screen with its colors, as lines; "" when
        the pane is gone."""
        row = self.panes.get(pane)
        if not row:
            return ""
        try:
            read = await self._do(lua_now, TAIL, {"session": row["session_id"], "block": pane, "bytes": TAIL_BYTES},
                                  self.cfg)
        except Error:
            return ""
        text = plain(read.get("text") or "")
        return text.split("\n", 1)[-1] if read.get("cut") else text  # a cut first line is half a line

    async def screen_text(self, pane, max_lines=45):
        ansi = await self._screen(pane)
        text = since_start(without_suggestion(strip_ansi(ansi), ansi=ansi))
        lines = [clean(x) for x in text.splitlines()]
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines[-max_lines:])

    async def prompt_state(self, pane):
        ansi = await self._screen(pane)
        return prompt_state(strip_ansi(ansi), ansi=ansi) if ansi else OTHER

    async def _write(self, pane, data):
        row = self.panes.get(pane)
        session = row["session_id"] if row else None
        if not session:
            raise Error("no Rex pane")
        await self.call(TERMINAL + ".write", {"session_id": session, "block_id": pane, "args": {"data": data}},
                        session)

    async def send_prompt(self, pane, text):
        """Type one line into an idle Claude Code prompt and submit it.
        Returns (True, "") or (False, why). Types only into an EMPTY input box:
        never over a draft, never into an open question."""
        if pane not in self.panes:
            return False, "no Rex pane"
        state = await self.prompt_state(pane)
        if state != EMPTY:
            return False, "the prompt has a draft" if state == "draft" else "the screen shows no empty prompt"
        text = " ".join(text.split())  # one line: a newline would submit early
        try:
            await self._write(pane, text)
            await asyncio.sleep(0.6)
            await self._write(pane, "\r")
        except Error as ex:
            return False, str(ex)
        return True, ""

    async def send_text(self, pane, text):
        """Type text as it is: control characters (\\x15, \\r) act as keys."""
        try:
            await self._write(pane, text)
            return True
        except Error as ex:
            store.log(f"Rex: typing into {pane} failed: {ex}")
            return False

    async def go(self, pane, zoom=True):
        """Bring the pane to the front, in whatever session and tab: the app
        shows its session and tab, the pane takes the focus, and the app
        comes in front of other apps. With zoom, the pane fills its tab."""
        row = self.panes.get(pane)
        if not row:
            try:
                await self.refresh()
            except (Error, KeyError, TypeError):
                pass
            row = self.panes.get(pane)
        if not row:
            store.log(f"Rex: go to {pane} failed: no such pane")
            return False
        session = row["session_id"]
        try:  # one request for the three calls: Enter waits for it
            got = await self._do(lua_now, GO, {
                "apps": [a["client_id"] for a in self.apps], "session": session, "window": row["window_id"],
                "block": pane, "zoom": bool(zoom and (row.get("panes_in_window") or 1) > 1)}, self.cfg)
        except Error as ex:
            got = {"error": str(ex)}
        if not isinstance(got, dict) or not got.get("focused"):
            store.log(f"Rex: go to {pane} failed: {got.get('error') if isinstance(got, dict) else got}")
            return False
        if got.get("shown"):
            self._remember(session)
        elif self.apps and not self._told_remote():
            # The pane has the focus in its session, but the app still shows another one.
            store.log(f"Rex: the app did not show the session of {pane}: {got.get('refused')}")
            await self.notify("Rex did not switch to the session. Turn on Remote Control in Rex's Settings, "
                              "under General.")
        if await self._front(fresh=True) is False:
            await self._do(self._activate)
        return True

    def _told_remote(self):
        """Was the user told today that Remote Control is off? Says no once
        a day, across processes: each Rex key is a new one."""
        if self.told_remote:
            return True
        self.told_remote = True
        mark = os.path.join(store.DIR, "rex_remote_told")
        try:
            if time.time() - os.path.getmtime(mark) < 86400:
                return True
        except OSError:
            pass
        try:
            os.makedirs(store.DIR, exist_ok=True)
            with open(mark, "w", encoding="utf-8"):
                pass
        except OSError:
            pass
        return False

    def _activate(self):
        """Bring the Rex app in front of the other apps (macOS)."""
        for app in self.apps:
            try:
                path = subprocess.run(["ps", "-o", "comm=", "-p", str(app.get("pid"))], capture_output=True,
                                      text=True, timeout=5).stdout.strip()
                bundle = path.split(".app/")[0] + ".app" if ".app/" in path else ""
                if bundle and subprocess.run(["open", bundle], timeout=5).returncode == 0:
                    return
            except (OSError, subprocess.SubprocessError):
                continue

    async def activate_own(self):
        """Bring the pane that runs claude-focus to the front."""
        own = self.own_pane()
        if own:
            await self.go(own, zoom=False)

    async def theme(self):
        """Rex's theme is the app's own: macOS's appearance stands in."""
        when, theme = self.dark
        if time.time() - when > THEME_SECONDS:
            from .herdr import appearance
            theme = await self._do(appearance)
            self.dark = (time.time(), theme)
        return theme

    def active_workspace(self):
        """The session a new tab goes to: the one the app shows, else the one
        claude-focus runs in, else the first; None when there is none."""
        if self.shown and any(r["session_id"] == self.shown for r in self.panes.values()):
            return self.shown
        own = self.panes.get(self.own_pane())
        return own["session_id"] if own else next((r["session_id"] for r in self.panes.values()), None)

    async def _new_tab(self, label=None):
        """A new tab at a shell in the active session: (pane id, window id)
        once the shell runs. Raises Error."""
        session = self.active_workspace()
        if not session:
            await self.refresh()
            session = self.active_workspace()
        if not session:
            raise Error("no Rex session to open a tab in")
        params = {"session_id": session, "layout": {"block": {"flavor": SHELL_FLAVOR, "label": "shell"}}}
        if label:
            params["window_label"] = label
        made = await self.call("session.new_window", params, session)
        pane, window = made["block_ids"][0], made.get("window_id")
        # The row is this function's own: a refresh that runs meanwhile replaces self.panes, and
        # keeps the row (new_rows) until Rex's answer lists the pane.
        row = {"pane_id": pane, "session_id": session, "window_id": window, "panes_in_window": 1,
               "made_at": time.time()}
        self.new_rows[pane] = self.panes[pane] = row
        end = time.time() + SHELL_WAIT
        while time.time() < end:  # type once the shell runs: before that, its startup may eat the keys
            info = await self.call(TERMINAL + ".process", {"session_id": session, "block_id": pane}, session)
            row["foreground"] = info.get("foreground")
            if shell_name(job_of(row)):
                break
            await asyncio.sleep(0.2)
        await asyncio.sleep(0.3)
        self.panes.setdefault(pane, row)
        return pane, window

    async def new_terminal(self, label=None):
        """A new tab at a bare shell, for a new session when no pane is free;
        its pane id once the shell runs, or None. label: the tab's name."""
        try:
            pane, window = await self._new_tab(label)
        except (Error, KeyError, IndexError) as ex:
            store.log(f"Rex: no new tab: {ex!r}")
            return None
        self.made_tabs[pane] = window
        return pane

    def tab_of(self, pane):
        """The window id of a pane: from the last refresh, or from new_terminal."""
        return (self.panes.get(pane) or {}).get("window_id") or self.made_tabs.get(pane)

    def tab_panes(self, tab):
        """The panes of a tab, as of the last refresh."""
        return [p for p, r in self.panes.items() if r.get("window_id") == tab]

    async def tab_labels(self, workspace=None):
        """{window id: label} of one session's tabs (None: every tab), as of
        a look no older than 2 s (the engine asks right after its poll's own
        refresh); {} when Rex does not answer."""
        try:
            await self.refresh(max_age=2.0)
        except (Error, KeyError, TypeError):
            return {}
        return {r["window_id"]: r.get("window") or "" for r in self.panes.values()
                if workspace in (None, r["session_id"])}

    async def rename_tab(self, tab, label):
        """Give a tab a new name; False when Rex refuses."""
        session = next((r["session_id"] for r in self.panes.values() if r.get("window_id") == tab), None)
        if not session:
            return False
        try:
            await self.call("session.set_window_label", {"session_id": session, "window_id": tab, "label": label},
                            session)
            return True
        except Error:
            return False

    async def open_window(self, command):
        """A new tab in the active session, running command (an argv list,
        quoted for the tab's shell), shown by the app."""
        try:
            pane, _ = await self._new_tab()
            if not isinstance(command, str):
                command = command_line(job_of(self.panes.get(pane) or self.new_rows.get(pane) or {}), command)
            await self._write(pane, command + "\r")
            await self.go(pane, zoom=False)
            return True
        except (Error, KeyError, IndexError) as ex:
            store.log(f"Rex: no new tab for {command!r}: {ex!r}")
            return False

    async def notify(self, text):
        """A macOS notification: a Rex key runs `claude-focus go` where a
        printed line reaches no one."""
        script = f"display notification {json.dumps(text)} with title \"claude-focus\""
        try:
            await self._do(lambda: subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5))
        except (OSError, subprocess.SubprocessError):
            pass

    async def watch_focus(self, pane, on_change):
        """Call on_change(True or False) every FOCUS_RECHECK s: Rex sends no
        event when the focus moves or the user changes the app."""
        while True:
            await asyncio.sleep(FOCUS_RECHECK)
            on_change(await self.has_focus(pane))

    async def watch_events(self, on_change):
        """Call on_change() when a session or one of its panes changes, so
        the queue follows at once instead of at the next poll. Clients that
        come and go are left out: every request of this bridge is one."""
        argv = [command(self.cfg), "--autostart=false"] + (["-S", server(self.cfg)] if server(self.cfg) else [])
        proc = await asyncio.create_subprocess_exec(*argv, "events", "--all", "--json", limit=1 << 20,
                                                    stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
        try:
            while True:
                try:
                    line = await proc.stdout.readline()
                except ValueError:  # a line longer than the limit: not one this watch waits for
                    continue
                if not line:
                    raise Error("Rex closed the event stream")
                if worth_a_look(line):
                    on_change()
        finally:
            if proc.returncode is None:
                proc.kill()


def worth_a_look(line):
    """Does this line of `rex events --all --json` say that panes or sessions
    changed? Not the events about clients (each request connects one), and
    of what a pane's block reports only its program's status (a program
    started, ended, or waits): its open ports changed every few seconds and
    made both the service and the focus screen poll each time (2026-12-11)."""
    try:
        event = json.loads(line)
    except ValueError:
        return False
    if not isinstance(event, dict):
        return False
    kind = event.get("type") or ""
    if kind == "session_event":
        kind = ((event.get("payload") or {}).get("event") or {}).get("type") or ""
    if kind == "block_event":
        text = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
        return "program_status_changed" in text or "child_exited" in text
    return bool(kind) and not kind.startswith("client_")

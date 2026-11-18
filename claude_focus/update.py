"""A new release of claude-focus: the engine looks on PyPI once a day
(CHECK_HOURS), the focus screen says when one is out, and U (or
`claude-focus update`) installs it the way this copy was installed, then
runs setup, which restarts the service on the new code. By default nothing
updates by itself (the user's choice, 2026-11-10); with config
"auto_update" the engine installs a new version by itself (auto_due,
start_auto), at night or right after it started, never while a session
works. A copy that runs from a git checkout is never offered one: its
owner pulls."""
import json
import os
import shlex
import shutil
import subprocess
import time
import urllib.request

from . import __version__, store, system

PYPI = "https://pypi.org/pypi/claude-focus/json"
CHECK_HOURS = 24
# How each kind of install upgrades itself (install_kind), one command after
# the other. Tested from 0.1.4 to 0.1.5 on 2026-11-10: `brew upgrade` alone
# saw no new formula (Homebrew refreshes its taps only now and then), and
# `uv tool upgrade` keeps an install made with a version pin where it is.
COMMANDS = {
    "brew": [["brew", "update"], ["brew", "upgrade", "claude-focus"]],
    "uv": [["uv", "tool", "install", "claude-focus@latest"]],
    "pipx": [["pipx", "upgrade", "claude-focus"]],
}
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(store.DIR, "update.log")
AUTO_HOURS = (1, 5)        # local hours [from, to) in which auto_update installs
AUTO_AFTER_START_S = 900   # ... or within this long after the engine started (a PC that is off at night)
AUTO_RETRY_H = 6           # a failed automatic update is tried again after this long
RELAUNCH_WITHIN_S = 900    # the new engine opens the focus screen again if the update was this recent
# A test install can come from elsewhere: a wheel file, or a git URL.
SOURCE_ENV = "CLAUDE_FOCUS_UPDATE_FROM"


def commands(kind):
    """The update commands of this kind of install (COMMANDS); with
    $CLAUDE_FOCUS_UPDATE_FROM, uv installs from there (a test)."""
    source = os.environ.get(SOURCE_ENV)
    if kind == "uv" and source:
        return [["uv", "tool", "install", "--force", source]]
    return COMMANDS.get(kind)


def install_kind(here=HERE):
    """"checkout" (a git checkout: never updated), "brew", "uv", "pipx", or
    "pip" (another install, which the user upgrades by hand)."""
    parent = os.path.dirname(here)
    if parent and os.path.exists(os.path.join(parent, ".git")):
        return "checkout"
    path = here.replace("\\", "/").lower()  # Windows: C:\Users\a\AppData\Roaming\uv\tools\claude-focus\...
    for kind, mark in (("brew", "/cellar/claude-focus/"), ("uv", "/uv/tools/claude-focus/"),
                       ("pipx", "/pipx/venvs/claude-focus/")):
        if mark in path:
            return kind
    return "pip"


def version_tuple(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except (AttributeError, ValueError):
        return ()


def newer(latest, current=__version__):
    return version_tuple(latest) > version_tuple(current)


def latest(url=PYPI, timeout=10):
    """The newest version on PyPI, or None (offline, or PyPI changed)."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.load(r)["info"]["version"]
    except (OSError, ValueError, KeyError):
        return None


def due(state, now=None):
    """True when the last look at PyPI is CHECK_HOURS old (or never was)."""
    last = (state.get("update") or {}).get("checked_at") or 0
    return ((now or time.time()) * 1000 - last) > CHECK_HOURS * 3.6e6


def check(kind=None):
    """Look at PyPI and keep the answer in the state (update.latest), for
    the focus screen. Not for a checkout. Returns the newest version or None."""
    if (kind or install_kind()) == "checkout":
        return None
    v = latest()
    if v:
        store.update_state(lambda st: st.__setitem__(
            "update", {"latest": v, "checked_at": int(time.time() * 1000)}))
        if newer(v):
            store.log(f"update: claude-focus {v} is out (this is {__version__})")
    return v


def available(state, kind=None):
    """The newer version the focus screen offers, or None."""
    v = (state.get("update") or {}).get("latest")
    return v if v and newer(v) and (kind or install_kind()) != "checkout" else None


def installed():
    """The version that `claude-focus` on PATH is now, or None."""
    try:
        out = subprocess.run(["claude-focus", "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.split()[-1] if out.strip() else None


def run(kind=None, setup=True, say=print):
    """Upgrade with the command of this install, then `claude-focus setup
    --yes`, which restarts the service on the new code. Returns (ok, text)."""
    kind = kind or install_kind()
    cmds = commands(kind)
    if not cmds:
        return False, ("this copy runs from a git checkout: pull it" if kind == "checkout"
                       else "upgrade it the way you installed it, for example pip install -U claude-focus")
    for cmd in cmds:
        say(f"Updating: {' '.join(cmd)}")
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as ex:
            return False, f"{' '.join(cmd)} failed: {ex}"
        if r.returncode:
            return False, f"{' '.join(cmd)} failed: {(r.stderr or r.stdout).strip()[-200:]}"
    now = installed()
    if not newer(now or ""):
        # The Homebrew formula follows a PyPI release by hand, so brew can have nothing newer yet.
        return False, f"found nothing newer than {now or __version__} yet; try again later"
    store.log(f"update: {kind} installed {now}")
    if setup:
        say("Running claude-focus setup --yes")
        try:
            s = subprocess.run(["claude-focus", "setup", "--yes"], capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as ex:
            return False, f"setup failed: {ex}"
        if s.returncode:
            return False, f"setup failed: {(s.stderr or s.stdout).strip()[-200:]}"
    return True, "updated: press q and open claude-focus again for the new version"


# ---- automatic updates (config "auto_update") --------------------------------

def auto_due(state, v, kind, busy, hour, engine_age_s, now_ms=None):
    """True when the engine should install version v by itself now: it is
    newer, this kind of install can update itself, no session works, and it
    is night (AUTO_HOURS) or the engine has only just started (a laptop that
    is off at night updates after the next logon). A try for the same
    version waits AUTO_RETRY_H."""
    if not v or not newer(v) or not commands(kind) or busy:
        return False
    tried = state.get("update") or {}
    now_ms = now_ms or time.time() * 1000
    if tried.get("auto_version") == v and now_ms - (tried.get("auto_at") or 0) < AUTO_RETRY_H * 3.6e6:
        return False
    return AUTO_HOURS[0] <= hour < AUTO_HOURS[1] or engine_age_s < AUTO_AFTER_START_S


def script(kind, setup_cmd):
    """The commands that install the new version and run setup, as one
    script for a shell outside this Python: on Windows the install replaces
    the whole environment that this process runs from, which Windows refuses
    while a program in it runs (PowerShell, three tries). Elsewhere sh."""
    cmds = [[shutil.which(c[0]) or c[0], *c[1:]] for c in commands(kind)]
    # setup --yes runs also when the install failed: it starts the service
    # again (on the old version), which tries again after AUTO_RETRY_H.
    if system.WINDOWS:
        q = lambda a: "'" + str(a).replace("'", "''") + "'"  # noqa: E731
        steps = "; ".join(
            "if ($ok) { $ok = $false; for ($i = 0; $i -lt 5 -and -not $ok; $i++) { Start-Sleep 6; & "
            + " ".join(q(a) for a in c) + "; $ok = ($LASTEXITCODE -eq 0) } }"
            for c in cmds)
        # Out-File -Encoding utf8: Windows PowerShell 5.1 writes *>> in UTF-16, which mixed the log's
        # encodings; "$_" writes a native program's stderr as its text, not as a PowerShell error.
        return (f"& {{ $ok = $true; {steps}; if (-not $ok) {{ 'install failed: the service starts again "
                f"on the old version' }}; & {' '.join(q(a) for a in setup_cmd)} }} *>&1 | "
                f"ForEach-Object {{ \"$_\" }} | Out-File -FilePath {q(LOG)} -Append -Encoding utf8")
    run = " && ".join(" ".join(shlex.quote(a) for a in c) for c in cmds)
    setup = " ".join(shlex.quote(a) for a in setup_cmd)
    return f"( sleep 3; {run} || echo 'install failed: the service starts again on the old version'; {setup} ) " \
           f">> {shlex.quote(LOG)} 2>&1"


def spawn(kind):
    """Start the update script detached from this process, so that it
    outlives the service, which it restarts (setup --yes)."""
    setup_cmd = [shutil.which("claude-focus") or "claude-focus", "setup", "--yes"]
    store.ensure()
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} automatic update from {__version__} ({kind})\n")
    text = script(kind, setup_cmd)
    if system.WINDOWS:
        # A hidden console, not none: powershell.exe started with DETACHED_PROCESS
        # ended at once and did nothing (Windows 11 test PC, 2026-11-18).
        flags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
                 | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0))
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-Command", text]
        try:
            subprocess.Popen(argv, creationflags=flags, close_fds=True, cwd=store.DIR,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:  # breakaway refused
            subprocess.Popen(argv, creationflags=flags & ~getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0),
                             close_fds=True, cwd=store.DIR, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["/bin/sh", "-c", text], start_new_session=True, close_fds=True, cwd=store.DIR,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return text


def relaunch_due(state, now_ms=None):
    """The pane where the focus screen ran before an automatic update, when
    the new engine should open it there again; else None."""
    rec = (state.get("update") or {}).get("relaunch")
    now_ms = now_ms or time.time() * 1000
    if rec and rec.get("pane") and now_ms - (rec.get("at") or 0) < RELAUNCH_WITHIN_S * 1000:
        return rec["pane"]
    return None


def close_focus_screen(timeout=5.0):
    """Ask an open focus screen to quit (Esc, then q) through herdr's API, for
    a command line that has no bridge (claude-focus update on Windows). Its
    pane once it quit, else None (none open, or not in herdr)."""
    import json as _json
    try:
        with open(os.path.join(store.DIR, "tui.json"), encoding="utf-8") as f:
            tui = _json.load(f)
        pid, pane = tui.get("pid"), tui.get("session")
    except (OSError, ValueError, AttributeError):
        return None
    if not pid or not pane or not system.pid_alive(pid):
        return None
    from . import herdr
    try:
        path = herdr.socket_path()
        for key in ("\x1b", "q"):
            herdr.request_now(path, "pane.send_text", {"pane_id": pane, "text": key})
            time.sleep(0.4)
    except Exception:  # not in herdr, or herdr does not answer
        return None
    end = time.time() + timeout
    while system.pid_alive(pid) and time.time() < end:
        time.sleep(0.2)
    return pane


def update_detached(kind, relaunch_pane=None):
    """Install in a script of its own (spawn), as auto_update does, and on
    Windows stop the service, whose files the install replaces; the script's
    setup --yes starts it again, and the new service opens the focus screen
    again in relaunch_pane."""
    if relaunch_pane:
        now_ms = int(time.time() * 1000)
        store.update_state(lambda st: st.setdefault("update", {}).__setitem__(
            "relaunch", {"pane": relaunch_pane, "at": now_ms}))
    spawn(kind)
    if system.WINDOWS:
        from . import winservice
        winservice.stop()

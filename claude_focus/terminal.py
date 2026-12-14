"""The terminal that the Claude sessions run in: iTerm2 (iterm.py) or herdr
(herdr.py). Both bridges have the same methods, so the focus screen, the
waker and the service work the same in either. detect() picks one. Where no
terminal runs and Claude Desktop hosts the sessions, the bridge is
desktop.Bridge, which has no panes (desktop.py)."""
import asyncio
import os
import shlex
import subprocess
import sys

from . import store, system

ITERM, HERDR, REX, DESKTOP = "iterm", "herdr", "rex", "desktop"
SHELLS = {"zsh", "bash", "fish", "sh", "tcsh", "ksh", "nu", "powershell", "pwsh", "cmd"}
POWERSHELL = {"powershell", "pwsh"}
DEFAULT_SHELL = "powershell" if system.WINDOWS else "sh"  # a new pane's shell when its program is not known


def shell_name(job):
    """The shell a pane's program is ("zsh" for "-zsh", "powershell" for
    "powershell.exe" or its full path), or None when it is no shell."""
    name = os.path.basename((job or "").replace("\\", "/")).lstrip("-").lower()
    name = name[:-4] if name.endswith(".exe") else name
    return name if name in SHELLS else None


def _ps_quote(path):
    return "'" + path.replace("'", "''") + "'"


def command_line(job, argv):
    """argv as a line for the shell `job` to run: `& 'C:\\x y\\a.exe' b` in
    PowerShell (a quoted path alone is only a string there), cmd.exe's
    quoting in cmd.exe, else POSIX quoting."""
    shell = shell_name(job)
    if shell in POWERSHELL:
        return "& " + " ".join(_ps_quote(a) for a in argv)
    if shell == "cmd":
        return subprocess.list2cmdline(argv)
    return " ".join(shlex.quote(a) for a in argv)


def start_command(job, path, command, create=False):
    """The line to type into a pane at a bare shell (its program `job`) that
    starts `command` in the folder `path`; with create, it makes the folder
    first. It begins with the key that clears what is typed at the prompt:
    Ctrl-U in a Unix shell, Esc in PowerShell (Windows edit mode) and
    cmd.exe. Windows PowerShell 5.1 has no `&&`. None for an unknown shell."""
    shell = shell_name(job)
    if shell in POWERSHELL:
        where = _ps_quote(path)
        mkdir = f"New-Item -ItemType Directory -Force -Path {where} | Out-Null; " if create else ""
        return f"\x1b{mkdir}Set-Location -LiteralPath {where}; if ($?) {{ {command} }}\r"
    if shell == "cmd":
        where = '"' + path + '"'
        mkdir = f"(if not exist {where} mkdir {where}) && " if create else ""
        return f"\x1b{mkdir}cd /d {where} && {command}\r"
    if shell:
        where = shlex.quote(path)
        mkdir = f"mkdir -p {where} && " if create else ""
        return f"\x15{mkdir}cd {where} && {command}\r"
    return None
NOT_RUNNING = ("claude-focus: neither herdr nor iTerm2 runs, and Claude Desktop hosts no session. Start the "
               "one your Claude sessions run in (or set \"terminal\" in ~/.claude-focus/config.json).")


def iterm_running():
    """From ps (pgrep sees no processes in some sandboxes). Never on Windows."""
    if system.WINDOWS:
        return False
    out = subprocess.run(["ps", "-axo", "comm"], capture_output=True, text=True).stdout
    return any(line.rstrip().endswith("/MacOS/iTerm2") for line in out.splitlines())


def where_sessions_run(pids, ps_out=None):
    """{"herdr": n, "iterm": m, "rex": k}: how many of these processes run in a
    herdr pane, an iTerm2 pane and a Rex pane, from their parent processes (a
    pane's shell is a child of the herdr server, of iTerm2, or of the Rex
    server). Needs no API and no permission."""
    parent, comm = {}, {}
    if ps_out is None and system.WINDOWS:
        for pid, (ppid, name, _) in system.processes().items():
            parent[pid], comm[pid] = ppid, name[:-4] if name.lower().endswith(".exe") else name
    else:
        if ps_out is None:
            ps_out = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True).stdout
        for line in ps_out.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
                parent[int(parts[0])], comm[int(parts[0])] = int(parts[1]), parts[2].strip()
    counts = {HERDR: 0, ITERM: 0, REX: 0}
    for pid in pids:
        for _ in range(64):  # a process tree is never this deep; a cycle never ends
            name = comm.get(pid, "")
            if os.path.basename(name) == "herdr":
                counts[HERDR] += 1
                break
            if os.path.basename(name) == "rex":  # the Rex server: .../Rex Server.app/Contents/MacOS/rex
                counts[REX] += 1
                break
            if "iTerm" in name:
                counts[ITERM] += 1
                break
            pid, before = parent.get(pid, 1), pid
            if pid <= 1 or pid == before:
                break
    return counts


def detect(cfg=None, current=None):
    """Which terminal to drive. Config "terminal" when it names one; else the
    one this process runs in (a herdr pane or key binding, an iTerm2 pane);
    else, for the service, the one that runs most of the live Claude
    sessions, by their process tree, when both run (on a tie the one it
    drives now, `current`, else herdr); else whichever runs. With neither,
    "desktop" while Claude Desktop hosts Claude Code processes: the sessions
    are there, and no terminal is needed.
    None: nothing runs."""
    cfg = cfg or store.load_config()
    choice = cfg.get("terminal") or "auto"
    if choice in (ITERM, HERDR, REX, DESKTOP):
        return choice
    # herdr first: its panes can inherit ITERM_SESSION_ID from the terminal that started its server.
    # Then Rex, for the same reason (a Rex server that an iTerm2 pane started).
    if os.environ.get("HERDR_PANE_ID") or os.environ.get("HERDR_SOCKET_PATH"):
        return HERDR
    if os.environ.get("REX_BLOCK"):
        return REX
    if os.environ.get("ITERM_SESSION_ID"):
        return ITERM
    from . import herdr, rex
    # The order breaks a tie: iTerm2 before Rex, whose server runs on after its app has quit
    # (2026-12-14: Rex's server ran without its app, all 14 sessions in iTerm2). With no session
    # yet (after a logon) the service took Rex, and typed no wake-up until it moved (TERMINAL_CHECK).
    up = [kind for kind, runs in ((HERDR, herdr.ping(herdr.socket_path(cfg)) is not None),
                                  (ITERM, iterm_running()), (REX, rex.ping(cfg) is not None)) if runs]
    if len(up) > 1:
        from . import sessions as sessions_mod
        n = where_sessions_run([s["pid"] for s in sessions_mod.list_sessions() or []])
        most = max(n.get(kind, 0) for kind in up)
        best = [kind for kind in up if n.get(kind, 0) == most]
        if len(best) > 1 and current in best:
            return current  # a tie (0 and 0 too) never moves the service
        return best[0]      # on a tie without one: herdr, then iTerm2, then Rex
    if up:
        return up[0]
    from . import desktop
    return DESKTOP if desktop.running() else None


def describe(kind, cfg=None):
    """One line for `claude-focus status` and setup."""
    cfg = cfg or store.load_config()
    how = "set in config.json" if cfg.get("terminal") in (ITERM, HERDR, REX, DESKTOP) else "detected"
    if kind == REX:
        from . import rex
        pong = rex.ping(cfg)
        return f"Rex {pong.get('rex_version')} ({how})" if pong else f"Rex (not answering) ({how})"
    if kind == HERDR:
        from . import herdr
        path = herdr.socket_path(cfg)
        pong = herdr.ping(path)
        state = f"herdr {pong.get('version')}" if pong else "herdr (not answering)"
        return f"{state} at {path} ({how})"
    if kind == ITERM:
        return f"iTerm2 ({how})"
    if kind == DESKTOP:
        return f"none; the sessions run in Claude Desktop ({how})"
    return "none: neither herdr nor iTerm2 runs, and Claude Desktop hosts no session"


def run(fn, kind=None):
    """Run the coroutine function fn(bridge) against the terminal (detect()
    when kind is None) and return its result."""
    kind = kind or detect()
    if kind == HERDR:
        from .herdr import Bridge
        return asyncio.run(fn(Bridge()))
    if kind == REX:
        from .rex import Bridge
        return asyncio.run(fn(Bridge()))
    if kind == ITERM:
        import iterm2

        from .iterm import Bridge
        return iterm2.run_until_complete(lambda conn: fn(Bridge(conn)))
    if kind == DESKTOP:
        from .desktop import Bridge
        return asyncio.run(fn(Bridge()))
    sys.exit(NOT_RUNNING)

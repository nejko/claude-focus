"""State and config under ~/.claude-focus/ (atomic JSON writes, a file lock)."""
import contextlib
import json
import os
import shutil

from . import system

# CLAUDE_FOCUS_DIR points tests at a scratch folder instead of the real state.
DIR = os.path.normpath(os.environ.get("CLAUDE_FOCUS_DIR") or os.path.expanduser("~/.claude-focus"))
STATE = os.path.join(DIR, "state.json")
CONFIG = os.path.join(DIR, "config.json")
PRIORITIES = os.path.join(DIR, "priorities.md")
LOG = os.path.join(DIR, "focus.log")
LOCK = os.path.join(DIR, ".lock")
TEMPLATE = os.path.join(os.path.dirname(__file__), "priorities.template.md")

DEFAULT_CONFIG = {
    "user_name": "the user",            # how messages to sessions and the scorer name you, e.g. "Ana"
    "user_role": "",                    # optional, for the scorer: "the CEO of two companies"
    "language": "en",                   # "en" or "sl": messages into sessions, wake-up reasons, the scorer's line (lang.py)
    "companies": {},                    # folder name prefix -> company label, e.g. {"acme": "Acme"}
    "scorer": "claude",                 # "claude" (your Claude Code login) or "jev" (TypeSafe or OpenRouter key)
    "jev_model": "jev-latest",
    "scorer_model": "claude-sonnet-5-5",  # used only when scorer is "claude"
    "ask_model": "claude-haiku-5-5",    # with jev: writes the one-line request ("" = only ask.extract)
    "history_model": "claude-haiku-5-5",  # describes past sessions for the picker's search ("" = no descriptions)
    "realm_model": "claude-haiku-5-5",  # sorts sessions into work and personal (realm.py; "" = not sorted)
    "view": "all",                      # the focus screen shows all, work or personal sessions (key v)
    "deep_after_days": 7,               # a wait or snooze further away leaves PENDING (deep snooze, key l)
    "check_updates": True,              # look on PyPI once a day for a new version (U installs it)
    "ask_nudge": False,                 # type a reminder into a session whose text left a decision, not a question
    "confirm_close": True,              # x asks y before it types /exit into the session (false: x closes at once)
    "scorer_parallel": 4,
    "poll_seconds": 3,
    "aging_points_per_hour": 0.15,
    "aging_max": 10,
    "terminal": "auto",                 # "auto", "herdr", "rex" or "iterm": where the sessions run (terminal.detect)
    "rex_command": "",                  # Rex's command line; "" = `rex` on PATH, else the one inside the Rex app
    "rex_server": "",                   # the Rex server (`rex -S`); "" = $REX_SERVER, else the local server
    "rex_key_go": "ctrl+alt+n",         # the Rex keys that setup adds to init.lua: go to the top of the queue,
    "rex_key_focus_window": "ctrl+alt+f",  # and show the focus screen
    "herdr_socket": "",                 # herdr's API socket; "" = $HERDR_SOCKET_PATH, else ~/.config/herdr/herdr.sock
    "herdr_sidebar": True,              # put each session's place in the queue into herdr's pane metadata
    "herdr_key_go": "prefix+a",         # the herdr keys that setup adds: go to the top of the queue,
    "herdr_key_focus_window": "prefix+f",  # and show the focus screen
    "hotkeys": False,                   # iTerm2: only in a focus window; not in the service
    "hotkey_go": "ctrl+option+n",
    "hotkey_focus_window": "ctrl+option+f",
    "cmd_tab_home": False,              # iTerm2: ⌘Tab to iTerm2 opens the focus screen (App._home_on_return)
    "theme": "default",                 # the focus screen's look (look.THEMES, themes.py); keys t and T switch
    "zoom": True,
    "only_reachable": False,            # list only the sessions Enter can go to: a pane of this terminal, Claude
                                        # Desktop, asleep or in the background (a toggles it; setup turns it on
                                        # for Rex). The others keep their to-dos and waits, and are not scored.
    "return_after_answer": True,        # after Enter on a question: come back when it is answered
    "free_profile": "Available",        # the iTerm2 profile (the green one) of a free terminal
    "session_profile": "Default",       # the profile a free terminal gets when a Claude session starts in it
    "auto_profiles": False,             # switch those two profiles by itself (App._recolor_panes)
    "new_session_command": "claude",    # what Enter in the folder picker types after `cd <folder> && `
    "project_roots": ["~/Projects", "~/projects", "~/code", "~/src", "~/dev", "~/Developer",
                      "~/repos", "~/git", "~/work"],  # their subfolders are offered too (folders.candidates)
    "wake_check_output": False,         # put a check's output into the wake-up message (see pending.wake_message)
    "claude_md_notice": True,           # tell a running session, with its next prompt, that ~/.claude/CLAUDE.md changed
    "sleep_after_min": 0,               # end a PENDING or FREE session idle this long to free memory, resume it when needed (0 = off)
    "sleep_sections": ["pending", "free"],  # the sections whose sessions may fall asleep (sleep.py)
    "sleep_wake_on_visit": True,        # going to an asleep session's pane resumes it there
    "auto_update": False,               # install a new version by itself: at night or after logon, never while a session works
    "tab_names": True,                  # herdr: a tab that n opens gets a number, then a name from its first prompt
}


def ensure():
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    os.chmod(DIR, 0o700)  # state, logs and screen text are for this user only
    if not os.path.exists(PRIORITIES) and os.path.exists(TEMPLATE):
        shutil.copy(TEMPLATE, PRIORITIES)


@contextlib.contextmanager
def locked():
    ensure()
    with open(LOCK, "w") as f:
        system.lock(f)
        try:
            yield
        finally:
            system.unlock(f)


def _read(path, default):
    """JSON from a file, also with a byte order mark: Notepad and Windows
    PowerShell 5.1 (Set-Content -Encoding UTF8) write one, and json then
    refused the whole config.json, so every setting fell back to its default."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    system.replace(tmp, path)


def load_state():
    st = _read(STATE, {})
    st.setdefault("sessions", {})
    return st


def update_state(fn):
    """Read-modify-write under the lock. fn(state) mutates in place."""
    with locked():
        st = load_state()
        fn(st)
        _write(STATE, st)
        return st


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(_read(CONFIG, {}))
    return cfg


def set_config(key, value):
    """Change one setting in config.json, keeping the others as they are."""
    ensure()
    cfg = _read(CONFIG, {})
    cfg[key] = value
    _write(CONFIG, cfg)


def config_mtime():
    try:
        return os.stat(CONFIG).st_mtime
    except OSError:
        return 0


def user(cap=False):
    """The user's name for messages (config "user_name"); cap=True for the
    start of a sentence ("The user")."""
    name = load_config()["user_name"] or "the user"
    return name[:1].upper() + name[1:] if cap else name


def say(text):
    """Text for a session or the scorer, with {user} and {User} replaced by
    the user's name. Plain replace, so other braces in the text stay."""
    return text.replace("{User}", user(cap=True)).replace("{user}", user())


def local_zone():
    """The local time zone's name, such as Europe/Berlin (from
    /etc/localtime), else its abbreviation (CEST)."""
    path = os.path.realpath("/etc/localtime")
    if "zoneinfo/" in path:
        return path.split("zoneinfo/", 1)[1]
    import time
    return time.tzname[time.daylight and time.localtime().tm_isdst > 0]


def priorities_text():
    try:
        with open(PRIORITIES, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def log(msg):
    import time
    ensure()
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")

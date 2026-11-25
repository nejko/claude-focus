"""Sleeping sessions: a session that only waits (PENDING) or needs nothing
(FREE) for a while is ended with /exit to free its memory, and resumed
(`claude --resume <id>`) in the same pane when its wait wakes it, when the
user presses Enter on it, or when they go to its pane.

A Claude Code session took 340 MB on average, its MCP servers more; 23 of them
used 9.4 GB on a 32 GB Mac, with swap almost full (2026-11-12). A resume costs
no more tokens than staying open: the prompt cache is on the server, and a
resumed session with the same model read 92 to 100 % of its context from it in
10 of 11 resumes within the cache's hour (transcripts, 2026-11-12). With
another model it reads nothing, so a resume keeps the session's model.

The state lives in state.json, "asleep": session id -> record (record()).
A record names the pane that is kept for the session: it is not offered as a
free terminal, and the session wakes in it. The waits and questions of the
session stay keyed to its id, with pid None, so they outlive the process.

What a /exit would lose keeps a session awake: background shells, Monitor and
background agents (Claude Code's status is then "shell", not "idle"), and from
the transcript (keeps_awake): cron jobs (CronCreate is session-only), a /loop
wake-up (ScheduleWakeup), and a recent conversation with another session,
whose messages would find no socket."""
import datetime as dt
import json
import re
import shlex
import time

from . import sessions as sessions_mod
from . import wakefail

SECTIONS = ("pending", "free")  # where a session may fall asleep (config "sleep_sections")
EXIT_GRACE_MS = 30_000    # a session that still runs this long after /exit did not end
WAKE_TIMEOUT_MS = 90_000  # a resume that has not started in this long failed
MIN_LEAD_MS = 5 * 60_000  # a wait that wakes in less than this keeps its session awake
PEER_HOURS = 24           # a conversation with another session this recent keeps it awake
CRON_DAYS = 7             # Claude Code deletes a recurring cron job after 7 days
LOOK_BACK_MS = CRON_DAYS * 86_400_000
AWAKE_RECHECK_S = 300     # how long the transcript's answer (keeps_awake) holds
AGENT_ID = re.compile(r"a?[0-9a-f]{15,20}")  # SendMessage to an in-process agent, not to a session
# The entry's own time follows its uuid; a "timestamp" inside a message is escaped (\\").
TIMESTAMP = re.compile(rb'"uuid":"[0-9a-f-]{36}","timestamp":"([^"]+)"')
WORDS = (b"CronCreate", b"CronDelete", b"ScheduleWakeup", b"SendMessage", b'"peer"')
ASLEEP_NOTE = (" (claude-focus ended this session's process while it waited, to free memory, and resumed it "
               "now: background tasks, cron jobs and MCP connections of the old process are gone, and "
               "browser tab ids may have changed.)")


def record(s, pane, tty, flags, turn, now_ms):
    """The asleep record of a live session about to get /exit. turn: the
    model and effort of its last answer (last_turn)."""
    return {"sessionId": s["sessionId"], "name": s.get("name"), "cwd": s.get("cwd"),
            "pid": s["pid"], "stamp": s["statusSince"], "startedAt": s.get("startedAt"),
            "pane": pane, "tty": tty, "flags": flags, "model": turn.get("model"),
            "effort": turn.get("effort"), "at": int(now_ms)}


def rows(state, live):
    """A row like a live session's for each asleep session that runs in no
    process (list_sessions gives the live ones). It keeps its status stamp,
    so its score, wait and question stay where they were."""
    running = {r["sessionId"] for r in live}
    out = []
    for sid, rec in (state.get("asleep") or {}).items():
        if sid in running:
            continue  # /exit not done yet, or it runs again (App._sleep_bookkeeping)
        out.append({"sessionId": sid, "key": sid, "pid": None, "cwd": rec.get("cwd"), "status": "idle",
                    "statusSince": rec.get("stamp") or rec.get("at"), "name": rec.get("name"),
                    "startedAt": rec.get("startedAt"), "kind": "interactive", "asleep": rec})
    return out


def keep_names(state, live):
    """A session that Claude Code named after its folder ("derived") gets a
    new random suffix in each process: bgtest-89 woke as bgtest-77 (live
    test, 2026-11-12). One that woke keeps the name it had (state "names",
    App._sleep_bookkeeping), so its row does not seem to change."""
    names = state.get("names") or {}
    for r in live:
        if r.get("nameSource") == "derived" and r.get("sessionId") in names:
            r["name"] = names[r["sessionId"]]


def reserved_panes(state):
    """The panes kept for asleep sessions."""
    return {rec["pane"] for rec in (state.get("asleep") or {}).values() if rec.get("pane")}


def resume_line(rec, message=None):
    """The shell line that resumes an asleep session: in its folder (elsewhere
    Claude Code first asks whether to trust the folder), with the flags of
    its command (restore.keep_flags) and the model and effort of its last
    turn, which /model and /effort may have changed since it started.
    Another model would read nothing from the prompt cache."""
    cmd = " ".join(shlex.quote(a) for a in resume_argv(rec, message))
    where = f"cd {shlex.quote(rec['cwd'])} && " if rec.get("cwd") else ""
    return where + cmd


def resume_argv(rec, message=None):
    """The resume command as words, for terminal.command_line, which quotes
    them for the pane's shell (PowerShell on Windows). `claude --resume <id>
    "<prompt>"` sends the prompt as the first message."""
    argv = ["claude", *resume_flags(rec), "--resume", rec["sessionId"]]
    return argv + [" ".join(message.split())] if message else argv


def resume_flags(rec):
    """The flags of the command (restore.keep_flags) with the model and effort
    of the last turn in place of the command's own."""
    flags = list(rec.get("flags") or [])
    for flag, value in (("--model", rec.get("model")), ("--effort", rec.get("effort"))):
        if not value:
            continue
        if flag in flags:
            i = flags.index(flag)
            old = flags[i + 1] if i + 1 < len(flags) else ""
            suffix = old[old.index("["):] if flag == "--model" and "[" in old else ""  # [1m]: its context window
            flags[i:i + 2] = [flag, value + (suffix if suffix not in value else "")]
        else:
            flags += [flag, value]
    return flags


def last_turn(cwd, session_id):
    """The model and effort of the session's last answer, as Claude Code
    records them ({"model": "claude-opus-5-5", "effort": "xhigh"}); {} when
    there is none."""
    path = sessions_mod.transcript_path(cwd, session_id)
    if not path:
        return {}
    try:
        for line in sessions_mod._lines_back(path):
            if b'"assistant"' not in line or b'"model"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") != "assistant" or e.get("isSidechain"):
                continue
            model = e.get("requestedModel") or (e.get("message") or {}).get("model") or ""
            if model and not model.startswith("<"):  # <synthetic>: Claude Code's own messages
                return {"model": model, "effort": e.get("perTurnEffort") or e.get("effort")}
    except OSError:
        return {}
    return {}


def _cron_fire(expr, made_ms):
    """When a one-shot cron job ("30 14 28 2 *", minute to month pinned)
    fires, as Unix ms; None when the expression does not pin a time."""
    parts = (expr or "").split()
    if len(parts) != 5 or not all(p.isdigit() for p in parts[:4]):
        return None
    minute, hour, day, month = map(int, parts[:4])
    made = dt.datetime.fromtimestamp(made_ms / 1000)
    for year in (made.year, made.year + 1):
        try:
            t = dt.datetime(year, month, day, hour, minute)
        except ValueError:
            return None
        if t.timestamp() * 1000 >= made_ms - 60_000:
            return t.timestamp() * 1000
    return None


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(_text(c.get("content")) if c.get("type") == "tool_result" else c.get("text", "")
                        for c in content if isinstance(c, dict))
    return ""


def keeps_awake(cwd, session_id, since_ms, now_ms=None):
    """Why the session's process must keep running, from its transcript since
    the process started (since_ms): a cron job, a /loop wake-up, or a recent
    conversation with another session. None when nothing in it would be lost."""
    now_ms = now_ms or time.time() * 1000
    path = sessions_mod.transcript_path(cwd, session_id)
    if not path:
        return None
    floor = max(since_ms or 0, now_ms - LOOK_BACK_MS) - sessions_mod.CLOCK_SLACK_MS
    crons, results, deleted, wakeup = {}, {}, set(), None
    peer = None
    try:
        # A week of a busy session is a lot of JSON: only the lines with one of
        # the words are parsed, and the time of the others comes from a regex.
        # Lines come last first, so a CronDelete is known before the result of
        # its CronCreate, and only results that name a deleted job are parsed.
        for line in sessions_mod._lines_back(path):
            m = TIMESTAMP.search(line)
            if m:
                t = sessions_mod._ms({"timestamp": m.group(1).decode()})
                if t is not None and t < floor:
                    break
            if not any(k in line for k in WORDS) and not (
                    b"tool_result" in line and any(j.encode() in line for j in deleted)):
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            t = sessions_mod._ms(e)
            if t is None or t < floor or e.get("isSidechain"):
                continue
            content = (e.get("message") or {}).get("content")
            if e.get("type") == "assistant" and isinstance(content, list):
                for b in content:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    name, inp = b.get("name"), b.get("input") or {}
                    if name == "CronCreate":
                        crons[b.get("id")] = (t, inp)
                    elif name == "CronDelete" and inp.get("id"):
                        deleted.add(str(inp["id"]))
                    elif name == "ScheduleWakeup" and wakeup is None:
                        wakeup = (t, inp)  # the newest one: lines come last first
                    elif name == "SendMessage" and peer is None and now_ms - t < PEER_HOURS * 3.6e6:
                        to = str(inp.get("to") or "")
                        if to and not AGENT_ID.fullmatch(to):
                            peer = f"it talks with another session ({to})"
            elif e.get("type") == "user":
                origin = e.get("origin") or {}
                if (isinstance(origin, dict) and origin.get("kind") == "peer" and peer is None
                        and str(origin.get("from", "")).startswith("uds:") and now_ms - t < PEER_HOURS * 3.6e6):
                    peer = "another session talks with it"
                if isinstance(content, list):
                    for c in content:
                        if isinstance(c, dict) and c.get("type") == "tool_result":
                            results[c.get("tool_use_id")] = (_text(c.get("content")), bool(c.get("is_error")))
    except OSError:
        return None
    for use_id, (t, inp) in crons.items():
        text, error = results.get(use_id, ("", False))
        if error or any(job and job in text for job in deleted):
            continue
        if inp.get("recurring", True):
            if now_ms - t < CRON_DAYS * 86_400_000:
                return "it has a cron job (CronCreate)"
            continue
        fire = _cron_fire(inp.get("cron"), t)
        if fire is None or fire > now_ms - 60_000:
            return "it has a one-time cron job (CronCreate) that has not run yet"
    if wakeup and not wakeup[1].get("stop"):
        due = wakeup[0] + float(wakeup[1].get("delaySeconds") or 0) * 1000
        if due > now_ms - 60_000:
            return "it loops (/loop) and wakes itself"
    return peer


def why_awake(s, item, state, cfg, now_ms, user_in=False, has_pane=True):
    """The quick reasons why a session in a sleep section stays awake (the
    transcript is read only after these, keeps_awake). None: it may sleep."""
    after = (cfg.get("sleep_after_min") or 0) * 60_000
    e = state.get("sessions", {}).get(s["key"], {})
    if s.get("asleep"):
        return "it sleeps"
    if e.get("keep_awake"):
        return "you keep it awake (Z)"
    if s["status"] != "idle":
        return {"shell": "its background tasks run", "waiting": "it asks a question"}.get(
            s["status"], "it works")
    if s.get("dup"):
        return "two processes run it"
    if s.get("jobId") or s.get("kind") in ("bg", "background"):
        return "a background session (no pane)"
    if not has_pane:
        return "no pane"
    if user_in:
        return "you are in its pane"
    seen = (state.get("seen") or {}).get(s["sessionId"]) or 0
    if now_ms - max(s["statusSince"], seen) < after:
        return "not idle long enough"
    wake = item.get("wake")
    if wake and (item.get("pending") or {}).get("until") == wake and wake - now_ms < MIN_LEAD_MS:
        return "its wait wakes it soon"
    woke = e.get("woke")
    if woke and not woke.get("delivered") and woke.get("stamp") == s["statusSince"]:
        return "a wake-up waits for it"
    failed = wakefail.applies(woke, s["statusSince"])
    if failed:  # its process must be there for the re-send (2026-11-25: it slept, 4 hours lost)
        return "its wake-up failed: it needs you" if failed.get("gave_up") else "its wake-up is sent again"
    return None

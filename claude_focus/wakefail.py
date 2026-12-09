"""A wake-up whose turn ended with an API error is sent again.

On 2026-11-25 at 05:52 a check woke a session; Claude Code retried the
request for 86 s and then ended the turn with "API Error: 529 Overloaded".
The model never ran, so the session did not act on the wake-up and set no
new wait. The wake-up had used up the old one, so nothing woke it again: it
was scored "nothing", fell asleep after 10 idle minutes, and waited four
hours for the user, with a release and ten alerts.

Claude Code's own retries (CLAUDE_CODE_RETRY_WATCHDOG, up to an hour per
request) are the first layer; this is the second. After a delivered
wake-up, when the session is at its prompt again, the engine reads how the
turn ended (tail). When its last row is an API error and the model never
ran after the wake-up message, the message is typed again after growing
pauses (PAUSES_MIN), for an outage (health.SERVER, health.NETWORK) only. A
refused key or a used-up limit, or the last try, puts the session under
NEED YOU with the reason. The record lives in the session's "woke" record
as "failed": {tries, first, error, kind, next, stamp, sent_at, gave_up, why}.
"""
import json
import re

from . import health, store
from . import sessions as sessions_mod

PAUSES_MIN = (1, 2, 5, 10, 10, 10)  # before the 1st, 2nd, ... re-send
MAX_TRIES = len(PAUSES_MIN)
WINDOW_MS = 60 * 60_000  # no new re-send this long after the first failure
RETRY_KINDS = (health.SERVER, health.NETWORK)
# Claude Code's error types (the StopFailure hook's "error"; the same value is
# in the transcript row's "error").
TYPES = {"rate_limit": health.LIMIT, "billing_error": health.LIMIT, "account_on_hold": health.LIMIT,
         "authentication_failed": health.AUTH, "oauth_org_not_allowed": health.AUTH,
         "cloud_credential_error": health.AUTH, "server_error": health.SERVER,
         "invalid_request": health.OTHER, "model_not_found": health.OTHER, "max_output_tokens": health.OTHER}
WAKE_TEXT = re.compile(r"\s*(<pasted_content[^>]*>\s*)?\[claude-focus wake-up\]")
# A session that began on another account: Claude Code sends nothing and asks
# for a message, then which account to use (branch.py). Typing "continue" only
# opens that choice (2026-12-08).
OTHER_ACCOUNT = re.compile(r"belongs to another account|can.t continue on your current sign-in", re.I)
# Claude Code's question which account a session goes on with (2.1.340): Exit
# Claude Code, Change login, "Copy to B and continue" (a new session; the old
# one stays with A), "Continue, and don't ask again for A → B" (the same session
# goes on on B, and Claude Code remembers the pair). Nejc's choice of
# 2026-12-09: claude-focus advises Continue, not Copy.
ACCOUNT_DIALOG = "This session belongs to another account"
DIALOG_END = "Enter to confirm"
CONTINUE_OPTION = re.compile(r"^[\s❯>]*(Continue\b.*?)\s*$", re.M)
WHO = re.compile(r"^\s*(Started as|Logged in as)\s+(\S+)", re.M)
LOCAL = ("<command-name>", "<command-message>", "<local-command-")  # a slash command run locally, not a prompt
LOOK_BACK = 4 << 20  # bytes: how far back tail looks for the turn's prompt


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def short(text):
    """'API Error: 529 Overloaded. This is a server-side issue, ...' -> '529 Overloaded'."""
    t = " ".join((text or "").split())
    t = re.sub(r"^API Error:?\s*", "", t)
    first = re.split(r"(?<=[.!?])\s", t, maxsplit=1)[0].rstrip(".")
    return first[:120] or "unknown error"


def tail(cwd, session_id):
    """How the session's last turn ended, from its transcript: None when its
    last row is no API error; else {"error": text, "type", "status", "at",
    "model_ran", "prompt", "wake"}: model_ran says whether a real answer of
    the model (not Claude Code's own <synthetic> rows) came after the prompt,
    and wake whether that prompt was a claude-focus wake-up."""
    path = sessions_mod.transcript_path(cwd, session_id)
    if not path:
        return None
    out, read = None, 0
    try:
        for line in sessions_mod._lines_back(path):
            read += len(line) + 1
            if read > LOOK_BACK:
                break
            if out and sessions_mod._is_turn_end(line):
                break
            if b'"user"' not in line and b'"assistant"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") not in ("user", "assistant") or e.get("isSidechain") or e.get("isMeta"):
                continue
            msg = e.get("message") or {}
            if e["type"] == "assistant":
                real = not str(msg.get("model") or "").startswith("<")
                if out is None:
                    if not e.get("isApiErrorMessage"):
                        return None  # it ended with an answer
                    out = {"error": _text(msg.get("content")) or "API Error", "type": e.get("error"),
                           "status": e.get("apiErrorStatus"), "at": sessions_mod._ms(e),
                           "model_ran": False, "prompt": None, "wake": False}
                elif real:
                    out["model_ran"] = True
                continue
            content = msg.get("content")
            if isinstance(content, list) and any(isinstance(c, dict) and c.get("type") == "tool_result"
                                                 for c in content):
                if out:
                    out["model_ran"] = True  # a tool ran: the model had answered
                continue
            text = _text(content)
            if text.lstrip().startswith(LOCAL):
                continue
            if out is None:
                return None  # a prompt after everything: no turn ended with an error
            out["prompt"], out["wake"] = text[:300], bool(WAKE_TEXT.match(text))
            return out
    except OSError:
        return None
    return out


def kind_of(t):
    """health's kind of the error in a tail."""
    return TYPES.get(t.get("type") or "") or health.kind_of(f"{t.get('status') or ''} {short(t['error'])}")


def sent_at(woke):
    return woke.get("sent_at") or woke.get("delivered_at") or woke.get("at") or 0


def to_examine(woke, s):
    """True when the turn after a delivered wake-up (or a re-send) has ended
    and that state was not read yet."""
    return bool(woke and woke.get("delivered") and not woke.get("settled")
                and s.get("status") in ("idle", "shell") and woke.get("checked") != s["statusSince"]
                and s["statusSince"] > sent_at(woke))


def applies(woke, stamp):
    """The failed record when it belongs to the session's state now, else None."""
    f = (woke or {}).get("failed")
    return f if f and f.get("stamp") == stamp else None


def decide(failed, t, stamp, now_ms):
    """After the turn that a wake-up started: (failed record or None, log
    line or None, settled). settled: nothing more to read for this wake-up."""
    if not t:
        return None, ("the re-sent wake-up went through" if failed else None), True
    what = short(t["error"])
    if not t["wake"]:
        return None, None, True  # the user's own turn ended with the error: the scorer shows it
    if t["model_ran"]:
        return None, f"the turn ended with an API error ({what}) after the session had worked; not sent again", True
    kind = kind_of(t)
    tries = (failed or {}).get("tries", 0)
    at = t.get("at") or stamp
    first = (failed or {}).get("first") or at
    rec = {"tries": tries, "first": first, "error": what, "kind": kind, "stamp": stamp}
    late = now_ms - at > WINDOW_MS  # seen long after (the engine was off): too old to type again
    if kind in RETRY_KINDS and tries < MAX_TRIES and at - first < WINDOW_MS and not late:
        nxt = int(max(at + PAUSES_MIN[tries] * 60_000, now_ms))
        rec["next"] = nxt
        return rec, (f"the turn ended with an API error ({what}); sent again in "
                     f"{round((nxt - now_ms) / 1000)} s (try {tries + 1} of {MAX_TRIES})"), False
    fails = tries + 1
    if kind not in RETRY_KINDS:
        why = f"wake-up failed: API Error {what} ({kind}: a retry does not help)"
    elif late and fails == 1:
        from . import pending as pend
        why = f"wake-up failed at {pend.fmt_ms(at)}: API Error {what}; too long ago to send it again"
    else:
        why = f"wake-up failed {fails} times in {round((at - first) / 60_000)} min: API Error {what}"
    rec.update(gave_up=True, why=why)
    return rec, f"{why}; it waits under NEED YOU", True


def message(woke, failed):
    """The wake-up typed again, with a short prefix that says why."""
    from . import pending as pend
    from . import sleep as sleeping
    original = (woke.get("message") or "").replace(sleeping.ASLEEP_NOTE, "")
    rest = WAKE_TEXT.sub("", original, count=1).strip() or f"Your claude-focus wait ended: {woke.get('reason')}."
    return (f"{pend.WAKE_PREFIX} (Sent again, try {failed['tries'] + 1} of {MAX_TRIES}: the turn of this wake-up "
            f"ended with an API error, {failed['error']}, before you could act.) {rest}")


def pending_why(failed):
    from . import pending as pend
    if failed.get("next"):
        return (f"its wake-up ended with an API error ({failed['error']}): sent again at "
                f"{pend.fmt_ms(failed['next'])}, try {failed['tries'] + 1} of {MAX_TRIES}")
    return f"its wake-up ended with an API error ({failed['error']}): sent again, waits for the turn"


def account_dialog(screen):
    """{"started", "signed_in", "option"} while a session's screen shows
    Claude Code's account question with a Continue option (its label as
    shown), else None."""
    if not screen or ACCOUNT_DIALOG not in screen:
        return None
    dialog = screen[screen.index(ACCOUNT_DIALOG):]
    dialog = dialog.split(DIALOG_END, 1)[0]
    m = CONTINUE_OPTION.search(dialog)
    if not m:
        return None
    who = dict(WHO.findall(dialog))
    return {"started": who.get("Started as", ""), "signed_in": who.get("Logged in as", ""),
            "option": " ".join(m.group(1).split())}


def account_score(s, info, now_ms):
    """The score of a session that waits in the account question: Continue,
    the same session on the account signed in now (no scorer call; the
    scorer advised Copy, which makes a new session)."""
    accounts = f" (started as {info['started']}, signed in as {info['signed_in']})" \
        if info["started"] and info["signed_in"] else ""
    on = f" on {info['signed_in']}" if info["signed_in"] else " on the account signed in now"
    return {"priority": 60, "kind": "action",
            "ask": f"Claude Code asks which account it goes on with{accounts}: choose \"{info['option']}\". "
                   f"The same session goes on{on}, without a copy.",
            "effort_min": 1, "deadline": "", "pending_until": "", "level": 3, "level_p": 1.0, "company": "",
            "confidence": 1.0, "cost_usd": None, "model": "none", "account_dialog": True,
            "scored_for": s["statusSince"], "scored_at": int(now_ms)}


def score(s, t, now_ms):
    """The score of a session whose last row is an API error: never
    "nothing", whatever its screen says (the scorer read the 2026-11-25 one
    as nothing to do), and no scorer call."""
    kind, what = kind_of(t), short(t["error"])
    todo = {health.AUTH: "Log in again (/login), then type continue.",
            health.LIMIT: "A usage limit: type continue when it resets."}.get(kind, "Type continue to try again.")
    if OTHER_ACCOUNT.search(t.get("error") or ""):
        todo = ("It began on another account: send it a message, then choose \"Continue, and don't ask "
                "again\": the same session goes on on the account signed in now.")
    return {"priority": 70 if kind in (health.AUTH, health.LIMIT) else 60,
            "kind": "login" if kind == health.AUTH else "action",
            "ask": store.say(f"Its turn ended with an API error ({what}). {todo}"),
            "effort_min": 1, "deadline": "", "pending_until": "", "level": 3, "level_p": 1.0, "company": "",
            "confidence": 1.0, "cost_usd": None, "model": "none", "api_error": kind,
            "scored_for": s["statusSince"], "scored_at": int(now_ms)}

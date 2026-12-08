"""One scorer for all sessions, so the scores can be compared. Default
(config "scorer": "claude"): a headless `claude -p` call on your own Claude
Code login, which also writes the ask and the reason, about $0.010 per call on
Sonnet 5.5. Alternative ("scorer": "jev"): jev (jev.py, a TypeSafe or
OpenRouter key, about $0.0001 per call); then a small Claude model
("ask_model", Haiku 5.5) writes the one-line request for the sessions that
need the user (write_ask)."""
import asyncio
import datetime as dt
import json
import time
import os

from . import ask, lang, store
from .system import HIDDEN, program

SCHEMA = {
    "type": "object",
    "properties": {
        "priority": {"type": "integer", "minimum": 1, "maximum": 100},
        "kind": {"type": "string",
                 "enum": ["decision", "action", "login", "review", "info", "nothing"]},
        "ask": {"type": "string"},
        "effort_min": {"type": "integer", "minimum": 0},
        "deadline": {"type": "string"},
        "pending_until": {"type": "string"},
        "reason": {"type": "string"},
        "company": {"type": "string"},
    },
    "required": ["priority", "kind", "ask", "effort_min", "deadline",
                 "pending_until", "reason", "company"],
    "additionalProperties": False,
}

SYSTEM = """You are the triage scorer for {who}. \
{User} runs many Claude Code sessions in parallel and can attend to one at a time. \
For ONE session you read what it last said and what is on its screen, and you rate \
how important it is that {user} attends to it NOW, compared with all their other work.

Scale (scores must be comparable across sessions, do not inflate):
- 90-100: drop everything. Live security or data exposure, production broken for \
clients, a legal, tax or customs deadline today or tomorrow.
- 70-89: today. A client-facing message that is ready and only waits for a send, a \
deadline within 3 days, another person (colleague or client) blocked by {user}.
- 40-69: this week. Decisions that unblock multi-step work, internal launches.
- 1-39: whenever. Reports with no action, optional improvements, personal admin \
with no deadline.
Judge the business consequence of NOT acting, not the tone of the session. A long \
report is not urgent by itself. {User}'s own priority rules below override this scale.

Fields:
- kind: decision ({user} must choose), action ({user} must do something themselves: \
send, sign, ship, click, pay), login ({user} must log in or authenticate somewhere), \
review (read and approve), info (report only), nothing (the session is done, says \
that nothing is needed from {user}, or only waits for its own background work).
- ask: what {user} must do now, imperative, max 100 characters, {ask_language}. Name what \
must be decided or done; do not quote option labels or say which option is \
recommended.
- effort_min: realistic minutes {user} needs for the ask.
- deadline: YYYY-MM-DD of a real deadline that the text states, else "".
- pending_until: ONLY when the session says that nothing is needed from {user} until a \
specific time (for example "Next: the launch check on 1 October at 09:00. Nothing \
needs your input before then."), that time as YYYY-MM-DDTHH:MM in {user}'s local time \
(convert a time in another time zone to the local time). Else "".
- reason: why this score, max 90 characters{reason_language}.
- company: the company or area, one or two words."""


def system_prompt():
    """SYSTEM for this user: their name and role, and the language (config
    "language") in which the scorer writes the ask and the reason."""
    cfg = store.load_config()
    role = cfg["user_role"]
    text = SYSTEM.replace("{who}", "{user}" + (f", {role}" if role else ""))
    text = text.replace("{ask_language}", lang.text("score_ask_language", cfg))
    return store.say(text.replace("{reason_language}", lang.text("score_reason_language", cfg)))


def state_text(sess):
    """The session's status for the scorers, with what a shell session is."""
    text = f"{sess['status']} {sess.get('waitingFor', '')}".strip()
    if sess["status"] == "shell":
        text += (" (its turn has ended, but background shells it started still run, for example a "
                 "server, a watcher or a wait loop; when one ends, the session continues by itself)")
    return text


def build_prompt(sess, screen, last_text, now):
    # No waiting time here: the queue adds its own bonus for waiting, and
    # the scorer would count it twice.
    tz = dt.datetime.now().astimezone().strftime("%Z, UTC%z")
    parts = [
        f"NOW: {now.strftime('%A %Y-%m-%d %H:%M')} ({store.user()}'s local time, {store.local_zone()}, {tz})",
        f"SESSION: {sess.get('name', '')}  (folder {sess['cwd']})",
        f"STATE: {state_text(sess)}",
        "",
        "=== WHAT IS ON ITS SCREEN NOW (bottom of the terminal) ===",
        screen.strip() or "(not available)",
        "",
        "=== ITS LAST MESSAGE (from the transcript) ===",
        last_text.strip() or "(none)",
        "",
        "=== THE USER'S PRIORITY RULES ===",
        store.priorities_text().strip() or "(none)",
    ]
    return "\n".join(parts)


last_error = None  # health.failed record of the failures in a row, or None (health.py)


def _failed(text):
    """Count one more failure of the scoring call (health.failed)."""
    global last_error
    from . import health
    first = last_error is None
    last_error = health.failed(last_error, text)
    if first or last_error["fails"] in (2, 5, 10) or last_error["fails"] % 50 == 0:
        store.log(f"scorer trouble ({last_error['kind']}, {last_error['fails']} in a row): {last_error['text']}")


def endpoint(cfg):
    """The URL the scoring call goes to, for health.reach."""
    if cfg.get("scorer") != "jev":
        return "https://api.anthropic.com"
    from . import jev
    _, base = jev.api_key()
    if base:
        return base
    try:
        from typesafe_sdk.constants import DEFAULT_BASE_URL
    except ImportError:
        DEFAULT_BASE_URL = "https://api.typesafe.ai"
    return os.environ.get("TYPESAFE_BASE_URL") or DEFAULT_BASE_URL


async def probe(cfg):
    """After a network outage's pause, with no session to score: is the
    scorer's host reachable again? It clears the trouble, or counts one more
    failure (a longer pause, and the next try later on the screen)."""
    from . import health
    err = await asyncio.get_event_loop().run_in_executor(None, health.reach, endpoint(cfg))
    if err:
        _failed(err)
    else:
        _worked()


def _worked():
    """A scoring call worked: the trouble, if any, is over."""
    global last_error
    if last_error:
        store.log(f"scorer works again after {int(time.time() - last_error['since'])} s "
                  f"and {last_error['fails']} failures ({last_error['kind']})")
    last_error = None


async def score(sess, screen, last_text, cfg, now=None):
    """Returns the score dict, or None on failure (logged, and kept in
    last_error so the focus window shows it)."""
    now = now or dt.datetime.now()
    if cfg.get("scorer") != "jev":
        return await score_claude(sess, screen, last_text, cfg, now)
    from . import jev
    try:
        result = await jev.score(sess, screen, last_text, cfg, now)
    except Exception as ex:  # network, credit, API change: never crash the engine
        _failed(f"jev: {ex!r}")
        return None
    _worked()
    result["scored_for"] = sess["statusSince"]
    result["scored_at"] = int(now.timestamp() * 1000)
    # jev writes no text. When the session needs the user and asks no open
    # question (whose own text is best), a small Claude model writes the line.
    if cfg.get("ask_model") and result["kind"] not in ("info", "nothing") \
            and not ask.open_question(screen, last_text, sess["status"]):
        line, cost, needed = await write_ask(sess, screen, last_text, cfg)
        if line:
            result.update(ask=line, ask_model=cfg["ask_model"], ask_cost_usd=cost)
        if needed is not None:
            result["ask_needed_now"] = needed  # its second opinion (queue.shell_asks_user)
    return result


ASK_SCHEMA = {"type": "object", "properties": {"ask": {"type": "string"}, "needed_now": {"type": "boolean"}},
              "required": ["ask", "needed_now"], "additionalProperties": False}

ASK_SYSTEM = """You write one line in {user}'s queue of Claude Code sessions: what {user} \
must do in this session NOW, so that {user} can act without reading the session first.

- Write the immediate next step that waits on {user}. It is usually the explicit request \
near the end of the last message (often under a heading such as "Needed from you", \
"Next", "One step for you" or "What you need to do"), or the "recap:" line on the screen.
- Not what the session did, not work that it or another session will do, and not \
decisions that it only lists for later.
- Imperative, at most 100 characters, in {ask_language}.
- Name the concrete thing: the page, file, button, command or person.
- needed_now: false when nothing waits on {user} now, because the session only waits for \
its own work (a background task, an agent, a build, a result it reads itself) and goes on \
by itself; the line then says what it waits for. true when {user} must decide, act, \
review or answer now."""


def ask_prompt(sess, screen, last_text):
    return "\n".join([
        f"SESSION: {sess.get('name', '')}",
        "",
        "=== WHAT IS ON ITS SCREEN NOW (bottom of the terminal) ===",
        screen.strip() or "(not available)",
        "",
        "=== ITS LAST MESSAGE ===",
        last_text.strip() or "(none)",
    ])


def ask_system():
    """ASK_SYSTEM for this user; with config "language" "sl" the line is Slovenian."""
    return store.say(ASK_SYSTEM.replace("{ask_language}", lang.text("ask_line_language")))


async def write_ask(sess, screen, last_text, cfg):
    """(line, cost in USD, needed now: True, False or None) from
    cfg["ask_model"]; ("", cost, None) on failure, and the row keeps the
    line that ask.extract found."""
    data = await _claude(ask_prompt(sess, screen, last_text), ask_system(), ASK_SCHEMA,
                         cfg["ask_model"], sess.get("name"), scoring=False)
    out = (data or {}).get("structured_output") or {}
    line, needed = out.get("ask", ""), out.get("needed_now")
    return (ask.tidy(line) if line else "", (data or {}).get("total_cost_usd") or 0,
            needed if isinstance(needed, bool) else None)


async def _claude(prompt, system, schema, model, name, scoring=True):
    """One headless `claude -p` call with a JSON schema: Claude Code's JSON
    output, or None on failure (logged; last_error says why)."""
    # scoring: the call scores a session, so its failure counts as the
    # scorer's trouble (health.py); the request line and other uses only log.
    args = [
        program("claude"), "-p", "--model", model,
        "--output-format", "json", "--no-session-persistence",
        "--tools", "", "--settings", '{"disableAllHooks":true}',
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--system-prompt", system, "--json-schema", json.dumps(schema),
    ]
    # The scorer needs no thinking, MCP servers, CLAUDE.md or memory: without
    # them a call has about 3.5k input tokens instead of about 10.5k. Each
    # prompt is unique, so a 5-minute cache write (1.25x input price) is used
    # instead of Claude Code's default 1-hour write (2x). Measured: about
    # $0.010 per call on Sonnet 5.5, down from about $0.038.
    env = dict(os.environ, MAX_THINKING_TOKENS="0", CLAUDE_CODE_DISABLE_CLAUDE_MDS="1",
               CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", FORCE_PROMPT_CACHING_5M="1")
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=store.DIR, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **HIDDEN,
        )
        out, err = await asyncio.wait_for(proc.communicate(prompt.encode()), timeout=180)
        data = json.loads(out.decode() or "{}")
        if data.get("is_error") or not isinstance(data.get("structured_output"), dict):
            # Claude Code's own message is in "result", e.g. "You've hit your
            # weekly limit · resets 3pm" (2026-11-04). The focus window showed
            # the first 160 characters of the raw JSON instead, without it.
            why = data.get("result") if isinstance(data.get("result"), str) else ""
            why = why.strip() or (err.decode() or out.decode()).strip()
            store.log(f"{model} failed {name}: {why[:300]}")
            if scoring:
                _failed(f"{model}: {why[:160]}")
            return None
        if scoring:
            _worked()
        return data
    except (asyncio.TimeoutError, OSError, ValueError) as ex:  # e.g. no `claude` on PATH
        store.log(f"{model} error {name}: {ex!r}")
        if scoring:
            _failed(f"claude: {ex!r}")
        return None


async def score_claude(sess, screen, last_text, cfg, now=None):
    """Returns the score dict, or None on failure (logged, and kept in
    last_error so the focus window shows it)."""
    now = now or dt.datetime.now()
    data = await _claude(build_prompt(sess, screen, last_text, now), system_prompt(), SCHEMA,
                         cfg["scorer_model"], sess.get("name"), scoring=True)
    if data is None:
        return None
    result = data["structured_output"]
    result["scored_for"] = sess["statusSince"]
    result["cost_usd"] = data.get("total_cost_usd")
    result["model"] = cfg["scorer_model"]
    result["scored_at"] = int(now.timestamp() * 1000)
    return result

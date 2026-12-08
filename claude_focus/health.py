"""How the scorer is doing, so that a failure is handled by its kind
(scorer.last_error is the record of the failures in a row, or None).

A network outage or a provider's trouble is transient: scoring pauses for
every session at once with a growing pause (one probe at a time after it),
and the focus screen says nothing for the first minutes and then names it
calmly. A refused key or a used-up limit needs the user: it shows at once,
in red, with what to do. Before this, every failure showed in red as a raw
exception, a DNS hiccup looked like a broken key, and each session tried
again every 30 s (2026-11-24, 08:00 to 08:30: "nodename nor servname
provided" while the Mac's network came back)."""
import datetime as dt
import re
import socket
import time
from urllib.parse import urlsplit

NETWORK, SERVER, AUTH, LIMIT, OTHER = "network", "server", "auth", "limit", "other"
PATTERNS = [
    (AUTH, r"\b401\b|\b403\b|unauthori[sz]ed|invalid.{0,20}(api )?key|authenticat|not logged in|/login|"
           r"no jev key|permission denied"),
    (LIMIT, r"\b429\b|rate.?limit|usage limit|weekly limit|hit your|quota|credit|insufficient|billing"),
    (NETWORK, r"nodename nor servname|name or service not known|temporary failure in name resolution|"
              r"getaddrinfo|connection (error|refused|reset|aborted)|network is unreachable|timed? ?out|"
              r"timeouterror|apiconnectionerror|connecterror|no route to host|ssl"),
    (SERVER, r"\b5\d\d\b|overloaded|internal server error|service unavailable|bad gateway"),
]
QUIET_S = 180                 # a network or server outage shows only after this long
PAUSE_S = (30, 60, 120, 300)  # the pause after the 1st, 2nd, 3rd, later failure in a row
NEEDS_USER_PAUSE_S = 600      # a refused key or a used-up limit: try again after this long


def kind_of(text):
    low = (text or "").lower()
    for kind, pattern in PATTERNS:
        if re.search(pattern, low):
            return kind
    return OTHER


def failed(record, text, now_s=None):
    """The record after one more failure: its kind, since when, how many in
    a row, and when the next try may go."""
    now_s = now_s or time.time()
    kind = kind_of(text)
    fails = (record or {}).get("fails", 0) + 1
    pause = NEEDS_USER_PAUSE_S if kind in (AUTH, LIMIT) else PAUSE_S[min(fails, len(PAUSE_S)) - 1]
    return {"kind": kind, "text": " ".join(str(text).split())[:200], "fails": fails,
            "since": (record or {}).get("since") or int(now_s), "next": int(now_s + pause)}


def blocked(record, now_s=None):
    """True while scoring pauses after a failure."""
    return bool(record) and (now_s or time.time()) < record.get("next", 0)


def probe_due(record, now_s=None):
    """True when a network outage's pause is over: with no session to score,
    the engine then checks the connection itself (reach). Without it the
    line stayed until some session changed: on 2026-12-08 the Mac slept with
    its lid closed and failed in a dark wake at 15:02; at 15:20, awake with
    its network back, the screen still said "unreachable since 13:43. Next
    try 15:03"."""
    return bool(record) and record.get("kind") == NETWORK and not blocked(record, now_s)


def reach(url, timeout_s=5):
    """None when a connection to the host of url opens, else the error's text."""
    parts = urlsplit(url)
    try:
        socket.create_connection((parts.hostname, parts.port or 443), timeout=timeout_s).close()
        return None
    except OSError as ex:
        return f"probe {parts.hostname}: {ex!r}"


def line(record, now_s=None):
    """(red, text) for the focus screen, or None while there is nothing to say."""
    if not record:
        return None
    now_s = now_s or time.time()
    since = dt.datetime.fromtimestamp(record["since"]).strftime("%H:%M")
    # Never a time that has passed (the Mac slept, or no session needed a score since).
    nxt = (dt.datetime.fromtimestamp(record["next"]).strftime("%H:%M") if record["next"] > now_s
           else "with the next score")
    kind = record["kind"]
    if kind == AUTH:
        return True, (f"The scorer refuses the login since {since}: {record['text'][:120]}. Check the key in "
                      "~/.config/claude-focus/credentials (jev), or run claude and /login (claude scorer).")
    if kind == LIMIT:
        return True, (f"The scorer hit a usage limit at {since}: {record['text'][:120]}. "
                      f"Next try {nxt}; sessions keep their last scores.")
    if now_s - record["since"] < QUIET_S:
        return None  # most outages end within a minute or two
    if kind == NETWORK:
        return False, (f"The scorer is unreachable since {since} (no connection: network or DNS). "
                       f"Next try {nxt}; sessions keep their last scores.")
    if kind == SERVER:
        return False, (f"The scorer's service has trouble since {since} ({record['text'][:80]}). "
                       f"Next try {nxt}; sessions keep their last scores.")
    return True, f"Scorer error since {since}: {record['text'][:160]}"

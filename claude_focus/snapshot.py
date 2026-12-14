"""The queue as a file, for a view that is not this program.

The engine writes ~/.claude-focus/queue.json after every poll in which the
queue changed, and at least every HEARTBEAT seconds, so a reader can tell a
running engine from one that stopped (stale). A pane in Claude Desktop or a
script reads the file and shows the same queue as the focus screen. It acts
through the commands `claude-focus go | done | snooze <session>`.

The file is the whole contract with such a view. VERSION goes up when a field
goes away or changes its meaning. A new field does not change it, so a reader
ignores the fields it does not know. Times are Unix ms; text has no colors.

    {"version": 1, "at": ms, "engine": {"pid", "mode", "terminal"},
     "counts": {section: n}, "top": session or null,
     "sections": {"need": [row], "todo": [row], "pending": [row],
                  "deep": [row], "working": [row], "free": [row]}}

"deep" holds the waits in deep snooze (queue.deep): they come back more than
"deep_after_days" from now, so a view shows them only on request.

"top" is the session that `claude-focus go` goes to. Every row has:

    session   the session id: what go, done and snooze take
    name, folder, status (Claude Code's: idle, waiting, busy, shell), since
    host      "terminal", "desktop", "background", "asleep" or "none"
    link      host "desktop" only: the link that opens it in Claude Desktop
    title     host "desktop" only: the name Claude Desktop shows in its sidebar
              (the session's title there, else its folder's name)
    kind      what the row is, as the focus screen names it
    text      its one line: the request, the task, or what it waits for

and, where they apply: priority, base, waiting_since, reason, deadline,
effort_min, dialog, scored, wake_up {reason, why_not} (NEED YOU); question
{id, more, default, costly_after, overdue}, waits_for, wake (YOUR TO-DOS);
wake, task_later {at, task} (PENDING); back, as wake, when it is back for
sure (deep snooze); duplicate, snoozed_times.
"""
import json
import os
import time

from . import desktop, queue as q, store, system

VERSION = 1
FILE = os.path.join(store.DIR, "queue.json")
SECTIONS = ("need", "todo", "pending", "deep", "working", "free")
HEARTBEAT = 30   # seconds: the file is written at least this often while the engine runs
STALE = 120      # seconds: an older file is of an engine that stopped


def _put(row, **fields):
    row.update({k: v for k, v in fields.items() if v not in (None, "", False)})


def row(sec, item, host, now_ms, named=None):
    """One row of a section. host: (where the session runs, Desktop's id of it
    or None); named: Desktop's titles (desktop.titles), read once per build."""
    s, e, sc = item["s"], item.get("e") or {}, item.get("fresh") or {}
    where, desk = host
    out = {"session": s["sessionId"], "name": s.get("name") or "?", "folder": s.get("cwd") or "",
           "status": s["status"], "since": s["statusSince"], "host": where, "kind": "", "text": ""}
    if desk:
        out["link"] = desktop.link(desk)
        out["title"] = desktop.sidebar_name(desk, s.get("cwd"), named or {})
    _put(out, dormant=s.get("dormant"))  # a Claude Desktop session that does not run now (desktop.dormant_rows)
    if sec == "need":
        out.update(kind=sc.get("kind") or "", text=sc.get("ask") or "", priority=round(item["eff"], 1),
                   base=item["base"], waiting_since=s["statusSince"], scored=bool(sc))
        _put(out, reason=sc.get("reason"), deadline=sc.get("deadline"), effort_min=sc.get("effort_min"),
             dialog=s["status"] == "waiting")
        if item.get("woke"):
            out["wake_up"] = {"reason": item["woke"].get("reason"), "why_not": item["woke"].get("why_not")}
    elif sec == "todo":
        a = item.get("ask_q")
        out.update(kind="question" if a else "your task", text=item.get("needs") or "",
                   waiting_since=a["at"] if a else s["statusSince"])
        if a:
            out["question"] = {"id": a.get("id"), "more": len(a["questions"]) - 1}
            _put(out["question"], default=a.get("default"), costly_after=a.get("costly_after"),
                 overdue=q.overdue(item, now_ms))
        if item.get("pending") or not a:
            _put(out, waits_for=item.get("why"), wake=int(item["wake"]) if item.get("wake") else None)
    elif sec in ("pending", "deep"):
        p = item.get("pending")
        snoozed = e.get("snooze_stamp") == s["statusSince"] and (e.get("snooze_until") or 0) > now_ms
        out.update(kind="snoozed" if snoozed else "check" if p and p.get("check") else "wait" if p else "later",
                   text=item.get("why") or "", wake=int(item["wake"]))
        if item.get("task_later"):
            out["task_later"] = {"at": item["task_later"][0], "task": item["task_later"][1]}
        if sec == "deep":
            out["back"] = int(item["back"])
    elif sec == "working":
        out["kind"] = "scoring" if item.get("scoring") else "shells" if s["status"] == "shell" else "busy"
    else:  # free
        done = e.get("dismissed_stamp") == s["statusSince"]
        out.update(kind="done" if done else "seen" if item.get("seen") else "nothing",
                   text=sc.get("ask") or item.get("why") or "")
    _put(out, duplicate=s.get("dup"), snoozed_times=e.get("skips"))
    return out


def build(view, host_of, engine, now_ms=None, named=None):
    """The file's content for a classified queue (queue.classify).
    host_of(session) -> (where it runs, Desktop's id or None); engine: what
    runs the queue; named: Desktop's titles, read here when a row runs there."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    pend = (view or {}).get("pending") or []  # deep snooze (queue.deep) in its own section
    view = dict(view or {}, pending=[i for i in pend if not i.get("deep")], deep=[i for i in pend if i.get("deep")])
    hosts = {sec: [(i, host_of(i["s"])) for i in (view or {}).get(sec) or []] for sec in SECTIONS}
    if named is None and any(desk for rows in hosts.values() for _, (_, desk) in rows):
        named = desktop.titles()
    sections = {sec: [row(sec, i, host, now_ms, named) for i, host in rows] for sec, rows in hosts.items()}
    top = next((rows[0]["session"] for rows in (sections["need"], sections["todo"]) if rows), None)
    return {"version": VERSION, "at": now_ms, "engine": engine,
            "counts": {sec: len(rows) for sec, rows in sections.items()}, "top": top, "sections": sections}


def changed(doc, last):
    """Does doc say something that last (the content written before) does not?
    The time of writing alone is no change."""
    return last is None or dict(doc, at=0) != dict(last, at=0)


def write(doc, path=None):
    path = path or FILE
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    system.replace(tmp, path)


def read(path=None):
    """The file's content, or None: no file, or one that cannot be read."""
    try:
        with open(path or FILE, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def stale(doc, now_ms=None):
    """True when no engine keeps the file: there is none, or it is too old."""
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    return not doc or now_ms - (doc.get("at") or 0) > STALE * 1000

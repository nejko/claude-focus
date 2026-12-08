"""Branches that Claude Code makes when the account changes.

A conversation that began on one account cannot go on as it is after the
user signs in to another one. When it gets its next message, Claude Code
asks which account to use, and on the account signed in now it goes on as a
branch: a new session whose transcript starts with entries copied from the
old one (each carries forkedFrom), owned by the new account (a session-owner
entry), and named after the old one's first prompt plus " (Branch)". The name
the user gave the old session (/rename) stays behind with it, and so did
claude-focus's wait for it: on 2026-12-08 a session named notes became "remind me
about this at 5 pm (Branch)" and its wait was dropped as "session
closed".

origin() finds such a branch's old session and the name the user gave it.
sessions.list_sessions shows that name at once; the engine moves the wait and
the queued question over and types /rename into the branch
(App._follow_branches)."""
import json
import os
import re

TITLE = re.compile(r" \(Branch(?: \d+)?\)$")  # Claude Code's name for a branch
HOPS = 4  # a branch of a branch: how far back origin() looks for the user's name

_origins = {}  # branch session id -> origin() result, once it is known for sure
_scans = {}    # transcript path -> (size, scan): an old transcript can be long


def is_title(name):
    """True for the name Claude Code gives a branch: "<first prompt> (Branch)"."""
    return bool(name and TITLE.search(name))


def _scan(path):
    """What a transcript says about where it came from: the session it was
    copied from (forkedFrom), its first and last owning account
    (session-owner), and the names it got (custom-title, in order). None
    when it cannot be read or holds no entries yet."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    hit = _scans.get(path)
    if hit and hit[0] == size:
        return hit[1]
    out = {"forked": None, "first_owner": None, "last_owner": None, "titles": []}
    entries = 0
    try:
        with open(path, "rb") as f:
            for line in f:
                entries += 1
                if b"forkedFrom" not in line and b"session-owner" not in line and b"custom-title" not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                kind = e.get("type")
                if kind == "session-owner" and e.get("accountUuid"):
                    out["first_owner"] = out["first_owner"] or e["accountUuid"]
                    out["last_owner"] = e["accountUuid"]
                elif kind == "custom-title" and isinstance(e.get("customTitle"), str):
                    out["titles"].append(" ".join(e["customTitle"].split()))
                fork = e.get("forkedFrom")
                if not out["forked"] and isinstance(fork, dict) and isinstance(fork.get("sessionId"), str):
                    out["forked"] = fork["sessionId"]
    except OSError:
        return None
    if not entries:
        return None
    _scans[path] = (size, out)
    return out


def _user_name(cwd, sid, path_of, hops=HOPS):
    """The name the user gave session sid: its last custom title, unless that
    is a branch's own title, then the name of the session that one was
    copied from. None when the user named none of them."""
    path = path_of(cwd, sid)
    scan = _scan(path) if path else None
    if not scan:
        return None
    if scan["titles"] and not is_title(scan["titles"][-1]):
        return scan["titles"][-1]
    if scan["forked"] and hops > 0:
        return _user_name(cwd, scan["forked"], path_of, hops - 1)
    return None


def origin(cwd, sid, path_of):
    """For a session that Claude Code made as a branch on another account:
    {"from": the old session's id, "name": the name the user gave it, or None}.
    None for any other session, also for a branch the user made in the same
    account (/branch), and while its transcript is not written yet."""
    if sid in _origins:
        return _origins[sid]
    path = path_of(cwd, sid)
    scan = _scan(path) if path else None
    if scan is None:
        return None  # not written yet: the next poll looks again
    old = scan["forked"]
    old_path = path_of(cwd, old) if old else None
    old_scan = _scan(old_path) if old_path else None
    if not old or old_scan is None:
        _origins[sid] = None
        return None
    mine, theirs = scan["first_owner"], old_scan["last_owner"]
    if not (mine and theirs and mine != theirs):
        _origins[sid] = None
        return None
    out = {"from": old, "name": _user_name(cwd, old, path_of)}
    _origins[sid] = out
    return out

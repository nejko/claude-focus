"""Work and personal sessions (Nejc's wish of 2026-12-11). The focus screen
shows all sessions, only the work ones or only the personal ones (key v,
config "view"); the view holds for the go to the top too (Enter on nothing
selected, the hotkey, `claude-focus go`).

A model sorts each session once (classify, config "realm_model"), from its
name, folder, first prompt and last answer. The user's choice (key w) wins:
it holds for the session and for every session in its folder, the new ones
too. A session that is not sorted yet shows in every view, so that none is
lost."""

import os

from . import sessions as sessions_mod
from . import store, tabname

REALMS = ("work", "personal")
VIEWS = ("all",) + REALMS
LABEL = {"all": "All", "work": "Work", "personal": "Personal"}
RETRY_S = 180  # a session with no text yet, or a failed call: tried again after this long

SCHEMA = {"type": "object", "properties": {"realm": {"type": "string", "enum": list(REALMS)}},
          "required": ["realm"], "additionalProperties": False}

SYSTEM = """You sort {user}'s Claude Code sessions into work and personal. \
{User} is {role}.

- work: anything for a company, a client, a product, a colleague or a business \
partner: {user}'s own companies and their accounting, taxes, contracts, tools, \
releases and sales.
- personal: {user}'s private life: home and house, family, health, hobbies, \
private finance and personal taxes, church or community, private errands.

Judge what the session is about, from its name, folder, first prompt and last \
answer. When it is unclear, choose work."""


def folder(cwd):
    return os.path.normpath(os.path.expanduser(cwd)) if cwd else ""


def model_realm(state, s):
    r = (state.get("sessions") or {}).get(s["key"], {}).get("realm")
    return r if r in REALMS else None


def of(state, s):
    """(realm, by) of a session: the user's choice for it, then for its
    folder (by "you"), then the model's (by "model"); (None, None) while it
    is not sorted."""
    o = state.get("realms") or {}
    for r in ((o.get("sessions") or {}).get(s["key"]), (o.get("folders") or {}).get(folder(s.get("cwd")))):
        if r in REALMS:
            return r, "you"
    r = model_realm(state, s)
    return (r, "model") if r else (None, None)


def shows(realm, view):
    """A row with this realm is in the view (one that is not sorted is in all)."""
    return view not in REALMS or realm is None or realm == view


def next_view(view):
    return VIEWS[(VIEWS.index(view) + 1) % len(VIEWS)] if view in VIEWS else VIEWS[1]


def other(realm):
    return "personal" if realm == "work" else "work"


def next_choice(state, s):
    """What w makes of a session: from the model's choice to the other realm,
    then to the model's realm as the user's own (it then holds for the
    folder), then back to the model (None)."""
    realm, by = of(state, s)
    m = model_realm(state, s)
    first = other(m) if m else "work"  # the first press: away from the model's choice
    if by != "you":
        return first
    if realm == first:
        return other(first)
    return None


def set_choice(st, s, realm):
    """The user's choice into the state st (in store.update_state): for the
    session and its folder; None takes both back to the model."""
    o = st.setdefault("realms", {})
    sess, folders = o.setdefault("sessions", {}), o.setdefault("folders", {})
    f = folder(s.get("cwd"))
    if realm in REALMS:
        sess[s["key"]] = realm
        if f:
            folders[f] = realm
    else:
        sess.pop(s["key"], None)
        if f:
            folders.pop(f, None)


def prompt(s):
    """The text the model sorts by, or None while the session has none."""
    cwd, sid = s.get("cwd"), s.get("sessionId")
    if not cwd or not sid:
        return None
    first = tabname.first_prompt(cwd, sid, max_chars=1200) or ""
    last = sessions_mod.last_assistant_text(cwd, sid, max_chars=1200) or ""
    if not first and not last:
        return None
    return (f"Session name: {s.get('name') or ''}\nFolder: {cwd}\n\nFirst prompt:\n{first}\n\n"
            f"Last answer:\n{last}")


def system_prompt(cfg):
    role = cfg.get("user_role") or "a person who works with Claude Code"
    return store.say(SYSTEM.replace("{role}", role))


async def classify(s, cfg):
    """work or personal by the model (config "realm_model"), or None: no
    model, no text yet, or the call failed (logged by scorer._claude)."""
    from . import scorer
    model = cfg.get("realm_model")
    text = prompt(s) if model else None
    if not text:
        return None
    data = await scorer._claude(text, system_prompt(cfg), SCHEMA, model, s.get("name") or s["key"], scoring=False)
    r = ((data or {}).get("structured_output") or {}).get("realm")
    return r if r in REALMS else None

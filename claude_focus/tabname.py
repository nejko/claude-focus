"""Names of the herdr tabs that claude-focus opens (n with no free terminal):
the next free number at first, then 1 to 3 words about the task the session
was started with, from its first prompt (config "tab_names"). A name that the
user gave the session (/rename) wins; a tab that the user renamed is left as
it is."""
import json
import re

from . import costs, scorer, sessions as sessions_mod

MAX = 20  # characters of a tab label: the tab bar is narrow
SYSTEM = ("You name a terminal tab after the task that a Claude Code session was started with. "
          "Reply with 1 to 3 words, at most 20 characters, in the language of the request, that name its "
          "topic, for example: Bančni izpiski, Invoice import, Hotel guide, Vaje Pilates. No quotes, no "
          "punctuation at the end, no generic words like Task or Session.")
SCHEMA = {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"],
          "additionalProperties": False}
WORD = re.compile(r"[\w][\w.+-]*", re.UNICODE)


def next_number(labels):
    """The smallest number from 1 up that no tab is labelled with."""
    taken = {str(x).strip() for x in labels}
    n = 1
    while str(n) in taken:
        n += 1
    return str(n)


def tidy(label):
    """One line, no quotes or end punctuation, at most MAX characters, cut at a word."""
    text = " ".join(str(label or "").split()).strip(" \"'`«»„“”.,:;!?")
    if len(text) <= MAX:
        return text
    cut = text[:MAX + 1].rsplit(" ", 1)[0]
    return (cut if 0 < len(cut) <= MAX else text[:MAX]).rstrip(" ,.:;-")


def fallback(prompt):
    """Without a model: the first three words of the prompt."""
    return tidy(" ".join(WORD.findall(prompt or "")[:3]))


def first_prompt(cwd, session_id, max_chars=1500):
    """The first prompt that the user typed into the session, or None while
    there is none (a new session before its first message)."""
    path = sessions_mod.transcript_path(cwd, session_id)
    if not path:
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"user"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not sessions_mod._typed_by_user(e):
                    continue
                content = (e.get("message") or {}).get("content")
                text = content if isinstance(content, str) else " ".join(
                    c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")
                text = text.strip()
                if text and not text.startswith("/"):  # a slash command names no task
                    return text[:max_chars]
    except OSError:
        return None
    return None


async def label_for(prompt, model, name):
    """1 to 3 words for the tab from the prompt, by the model (history_model);
    the first words of the prompt when there is no model or the call fails.
    A failure here is not the scorer's: its error line stays as it was."""
    if model:
        was = scorer.last_error
        data = await scorer._claude(prompt, SYSTEM, SCHEMA, model, f"tab {name}")
        scorer.last_error = was
        if data:
            costs.record(f"tab {name}", model, data.get("total_cost_usd"))
            label = tidy((data.get("structured_output") or {}).get("label"))
            if label:
                return label
    return fallback(prompt)

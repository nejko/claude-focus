"""The language of what the user reads (lang.py, config "language").

With the default "en" every text is, byte for byte, what claude-focus wrote
before the setting came (GOLDEN: printed by the code of 2026-11-25, with
{when} where the time goes). With "sl" the texts are Slovenian, and the
machine prefixes that the prompt hook and the transcript reader look for
stay as they are."""
import datetime as dt
import os
import tempfile
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import asks, desktop, jev, lang, restore, scorer, sessions, store  # noqa: E402
from claude_focus import pending as pend  # noqa: E402
from claude_focus import queue as q  # noqa: E402
from claude_focus import sleep as sleeping  # noqa: E402
from claude_focus.app import NUDGE_TEXT  # noqa: E402

MS = 1795612011575
WHEN = dt.datetime.fromtimestamp(MS / 1000).strftime("%a %d %b %H:%M")

GOLDEN = {
    'wake_time': (
        '[claude-focus wake-up] The time you set has come ({when}). Check the current state now and'
        ' do the next step you planned. Before any irreversible or outward-facing step (send, deplo'
        'y, publish, pay, delete), ask Ana, unless they already approved exactly that step. If you '
        'must wait again, run claude-focus pending again.'
    ),
    'wake_time_check': (
        '[claude-focus wake-up] Your check did not succeed by {when} (last exit code 1). Check the '
        'current state now and do the next step you planned. Before any irreversible or outward-fac'
        'ing step (send, deploy, publish, pay, delete), ask Ana, unless they already approved exact'
        'ly that step. If you must wait again, run claude-focus pending again.'
    ),
    'wake_check': (
        '[claude-focus wake-up] Your check succeeded: `test -f x`. Check the current state now and '
        'do the next step you planned. Before any irreversible or outward-facing step (send, deploy'
        ', publish, pay, delete), ask Ana, unless they already approved exactly that step. If you m'
        'ust wait again, run claude-focus pending again.'
    ),
    'wake_note_auto': (
        '[claude-focus wake-up] The time you set has come ({when}). You set this wait for: "the rep'
        'ly". Ana has not looked at your last answer yet. Check the current state now and do the ne'
        'xt step you planned. Before any irreversible or outward-facing step (send, deploy, publish'
        ', pay, delete), ask Ana, unless they already approved exactly that step. If you must wait '
        'again, run claude-focus pending again.'
    ),
    'wake_needs': (
        '[claude-focus wake-up] The time you set has come ({when}). You set this wait for: "the rep'
        'ly". Ana has not marked your request done yet: "Send the offer". Check the current state n'
        'ow and do the next step you planned. Before any irreversible or outward-facing step (send,'
        ' deploy, publish, pay, delete), ask Ana, unless they already approved exactly that step. I'
        'f you must wait again, run claude-focus pending again.'
    ),
    'wake_check_output': (
        '[claude-focus wake-up] Your check succeeded: `test -f x` (output: line one line two). Chec'
        'k the current state now and do the next step you planned. Before any irreversible or outwa'
        'rd-facing step (send, deploy, publish, pay, delete), ask Ana, unless they already approved'
        ' exactly that step. If you must wait again, run claude-focus pending again.'
    ),
    'late_saved': (
        '[claude-focus wake-up] X. (This wake-up is late: it is from {when}.)'
    ),
    'late_old': (
        '[claude-focus wake-up] Your claude-focus wait ended at {when}: the time came. Check the cu'
        'rrent state now and do the next step you planned. Before any irreversible or outward-facin'
        'g step (send, deploy, publish, pay, delete), ask Ana, unless they already approved exactly'
        ' that step. If you must wait again, run claude-focus pending again.'
    ),
    'here_one': (
        '[claude-focus ask] Ana is here for your question q3: "Merge now?". Ask it now with AskUser'
        'Question, with the questions and options you queued (`claude-focus ask --show` prints them'
        '). The queued copy is gone; if you cannot ask now, queue it again with claude-focus ask.'
    ),
    'here_more': (
        '[claude-focus ask] Ana is here for your question q4: "Merge now?" (and 2 more). Ask it now'
        ' with AskUserQuestion, with the questions and options you queued (`claude-focus ask --show'
        '` prints them). The queued copy is gone; if you cannot ask now, queue it again with claude'
        '-focus ask.'
    ),
    'nudge': (
        '[claude-focus reminder] Your last message leaves Ana a decision or a step, but you did not'
        ' ask with AskUserQuestion. Ask it now with AskUserQuestion: one question per decision, eac'
        'h option a concrete action. If nothing is needed from Ana, say so in one line.'
    ),
    'restore_busy': (
        "cd /w/x && claude --resume abc '[claude-focus restore] Ana restarted the computer, and thi"
        's session was stopped while it worked. Check the current state now and continue the task y'
        'ou were doing. Before any irreversible or outward-facing step (send, deploy, publish, pay,'
        " delete), ask Ana, unless they already approved exactly that step.'"
    ),
    'restore_shell': (
        "cd /w/x && claude --resume abc '[claude-focus restore] Ana restarted the computer, and the"
        ' background shells of this session ended. Check what they did, start again what must still'
        ' run, and continue the task you were doing. Before any irreversible or outward-facing step'
        ' (send, deploy, publish, pay, delete), ask Ana, unless they already approved exactly that '
        "step.'"
    ),
    'restore_waiting': (
        "cd /w/x && claude --resume abc '[claude-focus restore] Ana restarted the computer while yo"
        'u waited for their answer, so your open question (or permission prompt) was closed. Show i'
        't to them again now: ask the same question again, or retry the step that needed their perm'
        "ission.'"
    ),
    'asleep_note': (
        " (claude-focus ended this session's process while it waited, to free memory, and resumed i"
        't now: background tasks, cron jobs and MCP connections of the old process are gone, and br'
        'owser tab ids may have changed.)'
    ),
    'scorer_system': (
        'You are the triage scorer for Ana, the CEO. Ana runs many Claude Code sessions in parallel'
        ' and can attend to one at a time. For ONE session you read what it last said and what is o'
        'n its screen, and you rate how important it is that Ana attends to it NOW, compared with a'
        'll their other work.\n\nScale (scores must be comparable across sessions, do not inflate):\n-'
        ' 90-100: drop everything. Live security or data exposure, production broken for clients, a'
        ' legal, tax or customs deadline today or tomorrow.\n- 70-89: today. A client-facing message'
        ' that is ready and only waits for a send, a deadline within 3 days, another person (collea'
        'gue or client) blocked by Ana.\n- 40-69: this week. Decisions that unblock multi-step work,'
        ' internal launches.\n- 1-39: whenever. Reports with no action, optional improvements, perso'
        'nal admin with no deadline.\nJudge the business consequence of NOT acting, not the tone of '
        "the session. A long report is not urgent by itself. Ana's own priority rules below overrid"
        'e this scale.\n\nFields:\n- kind: decision (Ana must choose), action (Ana must do something t'
        'hemselves: send, sign, ship, click, pay), login (Ana must log in or authenticate somewhere'
        '), review (read and approve), info (report only), nothing (the session is done, says that '
        'nothing is needed from Ana, or only waits for its own background work).\n- ask: what Ana mu'
        'st do now, imperative, max 100 characters, English. Name what must be decided or done; do '
        'not quote option labels or say which option is recommended.\n- effort_min: realistic minute'
        's Ana needs for the ask.\n- deadline: YYYY-MM-DD of a real deadline that the text states, e'
        'lse "".\n- pending_until: ONLY when the session says that nothing is needed from Ana until '
        'a specific time (for example "Next: the launch check on 1 October at 09:00. Nothing needs '
        'your input before then."), that time as YYYY-MM-DDTHH:MM in Ana\'s local time (convert a ti'
        'me in another time zone to the local time). Else "".\n- reason: why this score, max 90 char'
        'acters.\n- company: the company or area, one or two words.'
    ),
    'ask_system': (
        "You write one line in Ana's queue of Claude Code sessions: what Ana must do in this sessio"
        'n NOW, so that Ana can act without reading the session first.\n\n- Write the immediate next '
        'step that waits on Ana. It is usually the explicit request near the end of the last messag'
        'e (often under a heading such as "Needed from you", "Next", "One step for you" or "What yo'
        'u need to do"), or the "recap:" line on the screen.\n- Not what the session did, not work t'
        'hat it or another session will do, and not decisions that it only lists for later.\n- Imper'
        'ative, at most 100 characters, in the language of the last message.\n- Name the concrete th'
        'ing: the page, file, button, command or person.\n- needed_now: false when nothing waits on An'
        'a now, because the session only waits for its own work (a background task, an agent, a bui'
        'ld, a result it reads itself) and goes on by itself; the line then says what it waits for.'
        ' true when Ana must decide, act, review or answer now.'
    ),
    'jev_reason': (
        'jev: this week (60%), confidence 0.81'
    ),
    'jev_ask_fallback': (
        'Ana must read and approve something'
    ),
    'read_answer': (
        'Read its answer to your message'
    ),
}

ANSWERS = {"priority": {"score": 2.4, "probabilities": {"0": 0.1, "1": 0.2, "2": 0.6, "3": 0.1, "4": 0.0},
                        "confidence": 0.81},
           "kind": {"choice": "review"}, "effort": {"choice": "5"}}
Q1 = {"id": "q3", "questions": [{"question": "Merge now?"}]}
Q2 = {"id": "q4", "questions": [{"question": "Merge now?"}, {"question": "Deploy?"}, {"question": "Tag?"}]}


def scratch(test, **cfg):
    """State, config and log of the test's own, with the user Ana."""
    d = tempfile.mkdtemp()
    for name, value in {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
                        "LOG": os.path.join(d, "focus.log"), "CONFIG": os.path.join(d, "config.json"),
                        "PRIORITIES": os.path.join(d, "p.md")}.items():
        p = mock.patch.object(store, name, value)
        p.start()
        test.addCleanup(p.stop)
    store._write(store.CONFIG, dict({"user_name": "Ana", "user_role": "the CEO"}, **cfg))


def set_config(**more):
    store._write(store.CONFIG, dict(store._read(store.CONFIG, {}), **more))


def texts():
    """Each text of GOLDEN, as the code makes it now."""
    out = {}
    base = {"until": MS, "check": None, "note": "", "needs": None}
    out["wake_time"] = pend.wake_message(dict(base), "time")
    out["wake_time_check"] = pend.wake_message(dict(base, check="test -f x", last_rc=1), "time")
    out["wake_check"] = pend.wake_message(dict(base, check="test -f x"), "check", "some output")
    out["wake_note_auto"] = pend.wake_message(dict(base, note="the reply", needs=pend.READ_ANSWER, needs_auto=True),
                                              "time")
    out["wake_needs"] = pend.wake_message(dict(base, note="the reply", needs="Send the offer"), "time")
    set_config(wake_check_output=True)
    out["wake_check_output"] = pend.wake_message(dict(base, check="test -f x"), "check", "line one\nline two")
    set_config(wake_check_output=False)
    out["late_saved"] = pend.late_wake_message({"message": "[claude-focus wake-up] X.", "at": MS})
    out["late_old"] = pend.late_wake_message({"at": MS, "reason": "the time came"})
    out["here_one"] = asks.here_message(Q1)
    out["here_more"] = asks.here_message(Q2)
    out["nudge"] = store.say(lang.text("nudge"))
    for status in ("busy", "shell", "waiting"):
        out["restore_" + status] = restore.shell_line({"kind": "claude", "sessionId": "abc", "cwd": "/w/x",
                                                       "status": status, "flags": []})
    out["asleep_note"] = sleeping.asleep_note()
    out["scorer_system"] = scorer.system_prompt()
    out["ask_system"] = scorer.ask_system()
    r = jev.to_result(ANSWERS, {"status": "idle", "cwd": "/w/x"}, "", "", 1000, "jev-1")
    out["jev_reason"], out["jev_ask_fallback"] = r["reason"], r["ask"]
    out["read_answer"] = lang.text("read_answer")
    return out


class EnglishTest(unittest.TestCase):
    """The default stays English: nothing changes where the setting is not set."""

    def check(self, **cfg):
        scratch(self, **cfg)
        got = texts()
        for key, expected in GOLDEN.items():
            self.assertEqual(got[key], expected.replace("{when}", WHEN), key)

    def test_every_text_is_as_before(self):
        self.check()

    def test_en_set_by_hand_and_an_unknown_language(self):
        self.check(language="en")
        self.check(language="de")

    def test_the_constants_are_the_english_texts(self):
        scratch(self)
        self.assertEqual(NUDGE_TEXT, lang.text("nudge"))
        self.assertEqual(sleeping.ASLEEP_NOTE, sleeping.asleep_note())
        self.assertEqual(pend.READ_ANSWER, GOLDEN["read_answer"])
        self.assertEqual(store.say(restore.RESUME_MESSAGES["waiting"]), store.say(lang.text("restore_waiting")))

    def test_what_other_modules_make_stays_english(self):
        scratch(self)
        for text in ("the time came", "the check succeeded", desktop.NO_TYPING, "the session waits on a question",
                     "notes marked done. It comes back when it changes.", "notes snoozed until Wed 15:13.",
                     "no session 'zz' in the queue", "Nothing needs you now.", ""):
            self.assertEqual(lang.render(text), text)
        for key, english in (("waits_check", "waits for a check"), ("waits", "waits"), ("snoozed", "snoozed"),
                             ("marked_done", "you marked it done"), ("waits_until_then", "waits until then"),
                             ("nothing_needed", "nothing needed"), ("report_seen", "you have seen its report")):
            self.assertEqual(lang.text(key, {}), english)
        self.assertEqual(lang.text("snoozed_until", when="+1h"), "snoozed until +1h")
        self.assertEqual(lang.when(MS), WHEN)


class SlovenianTest(unittest.TestCase):
    def setUp(self):
        scratch(self, language="sl")
        self.when = lang.when(MS)

    def test_the_time_in_a_message(self):
        self.assertRegex(self.when, r"^(pon|tor|sre|čet|pet|sob|ned) \d{1,2}\. \d{1,2}\. ob \d\d:\d\d$")
        at = dt.datetime.fromtimestamp(MS / 1000)
        self.assertTrue(self.when.endswith(f"{at.day}. {at.month}. ob {at:%H:%M}"))

    def test_wake_up_messages(self):
        p = {"until": MS, "note": "odgovor stranke", "needs": "x", "needs_auto": True}
        m = pend.wake_message(p, "time")
        self.assertTrue(m.startswith(f"[claude-focus wake-up] Nastavljeni čas je tu ({self.when})."), m)
        self.assertIn('To čakanje je za: "odgovor stranke". Tvoj zadnji odgovor še čaka, da ga Ana prebere.', m)
        self.assertIn("naj ga Ana najprej potrdi", m)
        self.assertTrue(m.endswith("Če moraš spet čakati, znova zaženi claude-focus pending."), m)
        self.assertNotIn("{", m)
        check = pend.wake_message({"until": MS, "check": "test -f {x}"}, "check")
        self.assertIn("Tvoje preverjanje je uspelo: `test -f {x}`.", check)  # braces of a value stay
        timed_out = pend.wake_message({"until": MS, "check": "true", "last_rc": 1}, "time")
        self.assertIn(f"Tvoje preverjanje do {self.when} ni uspelo (zadnja izhodna koda 1).", timed_out)
        needs = pend.wake_message({"until": MS, "needs": "Pošlji ponudbo"}, "time")
        self.assertIn('Tvoja prošnja še ni označena kot opravljena: "Pošlji ponudbo".', needs)
        self.assertEqual(pend.late_wake_message({"message": m, "at": MS}),
                         f"{m} (To bujenje prihaja pozno: nastalo je {self.when}.)")
        old = pend.late_wake_message({"at": MS, "reason": "prišel je čas"})
        self.assertTrue(old.startswith(f"[claude-focus wake-up] Tvoje čakanje claude-focus se je končalo "
                                       f"{self.when}: prišel je čas. Zdaj preveri"), old)

    def test_the_other_messages_into_a_session(self):
        self.assertTrue(asks.here_message(Q2).startswith(
            '[claude-focus ask] Ana je tu zaradi tvojega vprašanja q4: "Merge now?" (in še 2). Zdaj ga postavi'))
        self.assertTrue(store.say(lang.text("nudge")).startswith(
            "[claude-focus reminder] Tvoje zadnje sporočilo pušča odločitev ali korak, ki ga mora narediti Ana"))
        line = restore.shell_line({"kind": "claude", "sessionId": "abc", "cwd": "/w/x", "status": "busy", "flags": []})
        self.assertIn("[claude-focus restore] Računalnik je bil znova zagnan in ta seja je bila ustavljena", line)
        self.assertTrue(sleeping.asleep_note().startswith(" (claude-focus je med čakanjem končal proces te seje"))

    def test_the_prefixes_stay_so_the_hook_and_the_transcript_reader_know_them(self):
        messages = [pend.wake_message({"until": MS, "note": "x"}, "time"),
                    pend.late_wake_message({"at": MS, "reason": "prišel je čas"}),
                    asks.here_message(Q1), store.say(lang.text("nudge"))]
        messages += [store.say(lang.text("restore_" + st)) for st in ("busy", "shell", "waiting")]
        for m in messages:
            self.assertTrue(m.startswith(("[claude-focus wake-up] ", "[claude-focus ask] ",
                                          "[claude-focus reminder] ", "[claude-focus restore] ")), m)
            entry = {"type": "user", "origin": {"kind": "human"}, "message": {"content": m}}
            self.assertFalse(sessions._typed_by_user(entry), m)
        # The prompt hook keeps the wait of a session that gets a Slovenian wake-up.
        pend.set_pending({"sessionId": "s1", "pid": 7, "cwd": "/w", "name": "x"}, MS, None, 5, "x")
        with mock.patch.object(pend, "own_session", return_value=None):
            self.assertIsNone(pend.on_prompt({"session_id": "s1", "prompt": messages[0]}))
        self.assertIn("s1", store.load_state()["pending"])

    def test_what_the_queue_says_of_a_row(self):
        cfg = dict(store.DEFAULT_CONFIG, language="sl")
        self.assertEqual(lang.text("read_answer", cfg), "Preberi njen odgovor na tvoje sporočilo")
        now = dt.datetime.now()
        s = {"sessionId": "s1", "key": "s1", "pid": 7, "name": "x", "cwd": "/w", "status": "idle",
             "statusSince": int(now.timestamp() * 1000) - 60000}
        state = {"sessions": {}, "pending": {"s1": {"pid": 7, "until": MS * 2, "check": "true", "note": ""}}}
        view = q.classify([s], state, now, cfg)
        self.assertEqual(view["pending"][0]["why"], "čaka na preverjanje")
        state = {"sessions": {"s1": {"dismissed_stamp": s["statusSince"]}}, "pending": {}}
        self.assertEqual(q.classify([s], state, now, cfg)["free"][0]["why"], "označeno kot opravljeno")
        self.assertEqual(lang.text("snoozed_until", when="+1h"), "odloženo do +1h")

    def test_what_go_done_and_snooze_print(self):
        for english, slovenian in (
                ("notes marked done. It comes back when it changes.", "notes: opravljeno. Vrne se, ko se spremeni."),
                ("notes snoozed until Wed 15:13.", "notes: odloženo do sre 15:13."),
                ("notes asks you a question. Answer it, or snooze it (s).", "notes te nekaj sprašuje. Odgovori ali odloži."),
                ("notes: question q3 removed (the session is not told).",
                 "notes: vprašanje q3 je odstranjeno (seja tega ne izve)."),
                ("notes: your part is done. It still waits for: the export.",
                 "notes: tvoj del je opravljen. Še vedno čaka na: the export."),
                ("Nothing needs you now.", "Zdaj nič ne čaka nate."),
                ("no session 'zz' in the queue", "seje 'zz' ni v vrsti"),
                ("something new", "something new")):
            self.assertEqual(lang.render(english), slovenian)

    def test_the_reasons_of_a_wake_up(self):
        for english, slovenian in (
                ("the time came", "prišel je čas"), ("the check succeeded", "preverjanje je uspelo"),
                ("the check did not succeed in time", "preverjanje ni uspelo pravočasno"),
                (desktop.NO_TYPING, "Claude Desktop ne sprejme vtipkanega sporočila, mod claude-focus pa v tej seji ne teče"),
                ("the session waits on a question", "seja čaka na odgovor na vprašanje"),
                ("the session is not at its prompt (status busy)", "seja ni pri pozivu (stanje busy)"),
                ("the mod has not taken the last message for it yet", "mod še ni prevzel prejšnjega sporočila zanjo"),
                ("the prompt has a draft", "v pozivu je osnutek"), ("no herdr pane", "ni podokna v herdr"),
                ("", "")):
            self.assertEqual(lang.render(english), slovenian)

    def test_the_scorers_write_slovenian(self):
        system = scorer.system_prompt()
        self.assertIn("imperative, max 100 characters, Slovenian.", system)
        self.assertIn("- reason: why this score, max 90 characters, in Slovenian.", system)
        self.assertNotIn("{", system.replace("{user}", ""))
        self.assertIn("- Imperative, at most 100 characters, in Slovenian.", scorer.ask_system())
        r = jev.to_result(ANSWERS, {"status": "idle", "cwd": "/w/x"}, "", "", 1000, "jev-1")
        self.assertEqual((r["reason"], r["ask"], r["kind"]), ("jev: ta teden (60%), zanesljivost 0.81",
                                                               "Preberi in potrdi", "review"))


class TableTest(unittest.TestCase):
    def test_every_text_has_both_forms_with_the_same_fields(self):
        for key, forms in lang.TEXTS.items():
            self.assertTrue(forms.get("sl"), key)
            if key.startswith("jev_ask_"):
                continue  # their English is jev.KINDS
            self.assertIn("en", forms, key)
            # {user} and {User} are store.say's: a sentence may name the user in one language only.
            fields = [set(lang.FIELD.findall(forms[x])) - {"user", "User"} for x in ("en", "sl")]
            self.assertEqual(fields[0], fields[1], key)
        self.assertEqual({k[len("jev_ask_"):] for k in lang.TEXTS if k.startswith("jev_ask_")}, set(jev.KINDS))


if __name__ == "__main__":
    unittest.main()

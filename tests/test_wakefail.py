"""A wake-up whose turn ended with an API error before the model ran is
typed again (wakefail.py). The replay is the morning of 2026-11-25: a check
woke a session at 05:52:47, Claude Code gave up on "529 Overloaded" at
05:54:15, and the session was put to sleep at 06:04:18 with nothing to wake
it again."""
import asyncio
import datetime as dt
import json
import os
import tempfile
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import health, store, wakefail  # noqa: E402
from claude_focus import pending as pend  # noqa: E402
from claude_focus import queue as q  # noqa: E402
from claude_focus import sessions as sessions_mod  # noqa: E402
from claude_focus import sleep as sleeping  # noqa: E402
from claude_focus.screen import EMPTY  # noqa: E402


def ms(text):
    return int(dt.datetime.fromisoformat(text).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)


def iso(t):
    return dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


WAKE = ms("2026-11-25T04:52:47")       # 05:52:47 local
PROMPT = ms("2026-11-25T04:52:49.199")
ERROR = ms("2026-11-25T04:54:15.038")  # 05:54:15
IDLE = ms("2026-11-25T04:54:15.300")   # status busy -> idle
WAKE_TEXT = "[claude-focus wake-up] Your check succeeded: `true`. You set this wait for: \"release\"."
CFG = {"aging_points_per_hour": 0, "aging_max": 0, "sleep_after_min": 10}


def user(text, t, **kw):
    return dict({"type": "user", "isSidechain": False, "timestamp": iso(t), "origin": {"kind": "human"},
                 "message": {"role": "user", "content": text}}, **kw)


def answer(t, text="On it.", tool=False):
    content = [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}] if tool else [{"type": "text", "text": text}]
    return {"type": "assistant", "isSidechain": False, "timestamp": iso(t),
            "message": {"model": "claude-opus-5-5", "content": content}}


def api_error(t, kind="server_error", status=529, text="API Error: 529 Overloaded. This is a server-side issue, "
                                                         "usually temporary — try again in a moment."):
    return {"type": "assistant", "isSidechain": False, "timestamp": iso(t), "isApiErrorMessage": True,
            "error": kind, "apiErrorStatus": status,
            "message": {"model": "<synthetic>", "content": [{"type": "text", "text": text}]}}


NOISE = [{"type": "attachment", "timestamp": iso(PROMPT)}, {"type": "api-request", "timestamp": iso(PROMPT)},
         {"type": "system", "subtype": "informational", "level": "warning", "isSidechain": False,
          "timestamp": iso(PROMPT)}]
BEFORE = [user("ship the release", WAKE - 3600_000), answer(WAKE - 3500_000, "Waiting for the pipeline."),
          {"type": "system", "subtype": "turn_duration", "isSidechain": False, "timestamp": iso(WAKE - 3500_000)}]
EXIT = [user("<local-command-caveat>The command below was run directly", ERROR + 600_000, isMeta=True),
        user("<command-name>/exit</command-name>", ERROR + 600_000),
        user("<local-command-stdout>See ya!</local-command-stdout>", ERROR + 600_000)]


def log():
    with open(store.LOG, encoding="utf-8") as f:
        return f.read()


class Transcript(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "t.jsonl")
        p = mock.patch.object(sessions_mod, "transcript_path", return_value=self.path)
        p.start()
        self.addCleanup(p.stop)

    def write(self, rows):
        with open(self.path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def tail(self, rows):
        self.write(rows)
        return wakefail.tail("/w/web", "sid")


class TailTest(Transcript):
    def test_the_api_error_after_a_wakeup(self):
        t = self.tail(BEFORE + [user(WAKE_TEXT, PROMPT)] + NOISE + [api_error(ERROR)])
        self.assertEqual((t["type"], t["status"], t["wake"], t["model_ran"], t["at"]),
                         ("server_error", 529, True, False, ERROR))
        self.assertEqual(wakefail.short(t["error"]), "529 Overloaded")
        self.assertEqual(wakefail.kind_of(t), health.SERVER)

    def test_a_local_exit_after_it_changes_nothing(self):
        t = self.tail(BEFORE + [user(WAKE_TEXT, PROMPT), api_error(ERROR)] + EXIT)
        self.assertTrue(t and t["wake"])

    def test_a_real_answer_after_the_wakeup_is_no_failure(self):
        self.assertIsNone(self.tail(BEFORE + [user(WAKE_TEXT, PROMPT), answer(ERROR)]))
        self.assertIsNone(self.tail(BEFORE + [user(WAKE_TEXT, PROMPT), api_error(ERROR), answer(ERROR + 9000)]))

    def test_the_model_ran_before_the_error(self):
        t = self.tail(BEFORE + [user(WAKE_TEXT, PROMPT), answer(PROMPT + 2000, tool=True),
                                user([{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}], PROMPT + 3000),
                                api_error(ERROR)])
        self.assertTrue(t["model_ran"])
        failed, line, settled = wakefail.decide(None, t, IDLE, IDLE + 6000)
        self.assertIsNone(failed)  # it acted on the wake-up: no re-send, the scorer shows the error
        self.assertTrue(settled)
        self.assertIn("not sent again", line)

    def test_the_users_own_turn_is_not_sent_again(self):
        t = self.tail(BEFORE + [user("deploy it", PROMPT), api_error(ERROR)])
        self.assertFalse(t["wake"])
        self.assertEqual(wakefail.decide(None, t, IDLE, IDLE + 6000)[:2], (None, None))


class DecideTest(unittest.TestCase):
    def t(self, at, kind="server_error", status=529, text="API Error: 529 Overloaded."):
        return {"error": text, "type": kind, "status": status, "at": at, "model_ran": False,
                "prompt": WAKE_TEXT, "wake": True}

    def test_the_pauses_grow_then_it_gives_up(self):
        failed, at, waits = None, ERROR, []
        for n in range(wakefail.MAX_TRIES):
            failed, line, settled = wakefail.decide(failed, self.t(at), at + 300, at + 1000)
            self.assertFalse(settled)
            self.assertIn(f"(try {n + 1} of 6)", line)
            waits.append((failed["next"] - at) // 60_000)
            failed = dict(failed, tries=failed["tries"] + 1, next=None)  # the engine sent it
            at = failed.get("first") + sum(w for w in waits) * 60_000 + (n + 1) * 90_000  # each try fails after 90 s
        self.assertEqual(waits, [1, 2, 5, 10, 10, 10])
        failed, line, settled = wakefail.decide(failed, self.t(at), at + 300, at + 1000)
        self.assertTrue(failed["gave_up"] and settled)
        self.assertIn("wake-up failed 7 times", failed["why"])
        self.assertIn("529 Overloaded", failed["why"])

    def test_no_new_try_an_hour_after_the_first_failure(self):
        failed = {"tries": 2, "first": ERROR}
        later = ERROR + 61 * 60_000
        failed, _, _ = wakefail.decide(failed, self.t(later), later, later + 1000)
        self.assertTrue(failed["gave_up"])

    def test_a_failure_found_hours_later_is_not_typed_again(self):
        # An old wake-up record, read when the engine starts again: no stale re-send.
        failed, _, _ = wakefail.decide(None, self.t(ERROR), IDLE, ERROR + 3 * 3600_000)
        self.assertTrue(failed["gave_up"])
        self.assertIn("too long ago", failed["why"])

    def test_a_limit_or_a_refused_key_goes_to_need_you_at_once(self):
        for kind, status in (("rate_limit", 429), ("authentication_failed", 401)):
            failed, line, _ = wakefail.decide(None, self.t(ERROR, kind, status, f"API Error: {status} no."),
                                              IDLE, IDLE + 6000)
            self.assertTrue(failed["gave_up"], kind)
            self.assertEqual(failed["tries"], 0)
            self.assertIn("a retry does not help", failed["why"])

    def test_a_lost_connection_is_retried(self):
        failed, _, _ = wakefail.decide(None, self.t(ERROR, "unknown", None, "API Error: Connection error."),
                                       IDLE, IDLE + 6000)
        self.assertEqual(failed["kind"], health.NETWORK)
        self.assertFalse(failed.get("gave_up"))

    def test_the_message_says_why_it_comes_again(self):
        woke = {"message": WAKE_TEXT + sleeping.ASLEEP_NOTE, "reason": "the check succeeded"}
        text = wakefail.message(woke, {"tries": 0, "error": "529 Overloaded"})
        self.assertTrue(text.startswith(pend.WAKE_PREFIX))  # the prompt hook leaves it alone
        self.assertIn("Sent again, try 1 of 6", text)
        self.assertIn("529 Overloaded", text)
        self.assertIn("You set this wait for", text)
        self.assertNotIn(sleeping.ASLEEP_NOTE.strip(), text)


def row(status="idle", since=IDLE):
    return {"key": "sid", "sessionId": "sid", "pid": 7, "name": "web", "cwd": "/w/web",
            "status": status, "statusSince": since}


class QueueTest(unittest.TestCase):
    def view(self, woke, now=IDLE + 60_000, **e):
        state = {"sessions": {"sid": dict({"woke": woke}, **e)}}
        return q.classify([row()], state, dt.datetime.fromtimestamp(now / 1000), CFG)

    def test_pending_while_it_is_sent_again_then_need_you(self):
        failed = {"tries": 0, "first": ERROR, "error": "529 Overloaded", "kind": "server", "stamp": IDLE,
                  "next": ERROR + 60_000}
        [item] = self.view({"delivered": True, "failed": failed})["pending"]
        self.assertEqual(item["wake"], ERROR + 60_000)
        self.assertIn("sent again at", item["why"])
        failed.update(gave_up=True, why="wake-up failed 7 times in 50 min: API Error 529 Overloaded")
        [item] = self.view({"delivered": True, "failed": failed})["need"]
        self.assertGreaterEqual(item["eff"], q.WOKE_MIN_PRIORITY)
        self.assertIn("failed 7 times", item["woke_failed"]["why"])

    def test_done_by_the_user_wins(self):
        failed = {"tries": 0, "error": "x", "stamp": IDLE, "next": ERROR + 60_000}
        self.assertEqual(len(self.view({"delivered": True, "failed": failed}, dismissed_stamp=IDLE)["free"]), 1)

    def test_an_api_error_is_never_nothing(self):
        t = {"error": "API Error: 529 Overloaded.", "type": "server_error", "status": 529}
        sc = wakefail.score(row(), t, IDLE + 5000)
        self.assertFalse(q.nothing_needed(sc))
        state = {"sessions": {"sid": {"score": sc}}}
        self.assertEqual(len(q.classify([row()], state, dt.datetime.fromtimestamp((IDLE + 60_000) / 1000),
                                        CFG)["need"]), 1)
        self.assertEqual(wakefail.score(row(), dict(t, type="authentication_failed"), 0)["kind"], "login")

    def test_another_account_says_what_happens(self):
        # 2026-12-08: the advice was "Type continue to try again", which only opens Claude Code's choice
        t = {"error": "This session belongs to another account, so nothing was sent. Send a message to choose "
                      "which account to use.", "type": None, "status": None}
        ask = wakefail.score(row(), t, 0)["ask"]
        self.assertIn("began on another account", ask)
        self.assertNotIn("Type continue", ask)
        self.assertIn("Continue, and don't ask again", ask)  # Nejc, 2026-12-09: not Copy
        self.assertNotIn("branch", ask)


SCREEN = """  Waiting for 2 background agents to finish
────────────────────────────────────────────────
  This session belongs to another account

  Started as    a@example.com
  Logged in as  b@example.com

  ❯ Exit Claude Code
    Change login
    Copy to b@example.com and continue
    Continue, and don't ask again for a@example.com → b@example.com

  Enter to confirm · Esc to exit
────────────────────────────────────────────────
Background update waiting while this panel is open"""


class AccountDialogTest(unittest.TestCase):
    """2026-12-09: the scorer read this dialog and advised Copy, which makes a
    new session; Nejc wants the same session to go on (Continue)."""

    def test_it_reads_the_dialog(self):
        self.assertEqual(wakefail.account_dialog(SCREEN), {
            "started": "a@example.com", "signed_in": "b@example.com",
            "option": "Continue, and don't ask again for a@example.com → b@example.com"})

    def test_the_score_advises_continue(self):
        sc = wakefail.account_score(row(), wakefail.account_dialog(SCREEN), 0)
        self.assertIn('choose "Continue, and don\'t ask again for a@example.com → b@example.com"', sc["ask"])
        self.assertIn("The same session goes on on b@example.com", sc["ask"])
        self.assertNotIn("Copy", sc["ask"])
        self.assertEqual((sc["kind"], sc["priority"]), ("action", 60))

    def test_the_selected_option_too(self):
        screen = SCREEN.replace("  ❯ Exit Claude Code", "    Exit Claude Code").replace(
            "    Continue, and", "  ❯ Continue, and")
        self.assertTrue(wakefail.account_dialog(screen)["option"].startswith("Continue, and don't ask again"))

    def test_the_engine_scores_it_without_the_scorer(self):
        app = appmod.App(None)
        app.bridge = mock.Mock(pane_of=lambda s: "p1", user_pane=lambda: None,
                               screen_text=mock.AsyncMock(return_value=SCREEN))
        app.pane_of = lambda s: "p1"
        s = dict(row("waiting"), key="acct", sessionId="acct")
        never = mock.AsyncMock(side_effect=AssertionError("the scorer was called"))
        with mock.patch.object(appmod.scorer, "score", never), \
                mock.patch.object(appmod.sessions_mod, "transcript_path", return_value="/x/t.jsonl"), \
                mock.patch.object(appmod.wakefail, "tail", return_value=None):
            asyncio.run(app._score(s))
        sc = store.load_state()["sessions"]["acct"]["score"]
        self.assertTrue(sc["account_dialog"])
        self.assertIn("Continue, and don't ask again", sc["ask"])

    def test_nothing_without_the_dialog_or_a_continue_option(self):
        self.assertIsNone(wakefail.account_dialog("❯ \n  Continue here once you're done in your browser."))
        self.assertIsNone(wakefail.account_dialog(SCREEN.replace(
            "    Continue, and don't ask again for a@example.com → b@example.com\n", "")))
        self.assertIsNone(wakefail.account_dialog(""))


class FakeBridge:
    def __init__(self):
        self.sent = []

    async def prompt_state(self, pane):
        return EMPTY

    async def send_prompt(self, pane, text):
        self.sent.append(text)
        return True, ""


class ReplayTest(Transcript):
    """05:52:47 wake-up, 05:54:15 API error: a re-send at about 05:55:15,
    and no /exit at 06:04:18."""
    def setUp(self):
        super().setUp()
        store.update_state(lambda st: st.__setitem__("sessions", {"sid": {"woke": {
            "at": WAKE, "reason": "the check succeeded", "delivered": True, "why_not": "",
            "stamp": WAKE - 600_000, "message": WAKE_TEXT + sleeping.ASLEEP_NOTE}}}))
        self.write(BEFORE + [user(WAKE_TEXT, PROMPT)] + NOISE + [api_error(ERROR)])
        self.app = appmod.App(None)
        self.app.bridge = FakeBridge()
        self.app.sessions = [row()]
        self.app.pane_of = lambda s: "pane"
        self.app._user_in = lambda s: False

    def at(self, t):
        with mock.patch("time.time", return_value=t / 1000):
            asyncio.run(self.app.wake_failures(store.load_state()))
        return store.load_state()["sessions"]["sid"]["woke"]

    def test_the_morning_of_2026_11_25(self):
        woke = self.at(IDLE + 6000)  # the engine's next poll after the turn ended
        self.assertEqual(self.app.bridge.sent, [])
        self.assertEqual(woke["failed"]["next"], ERROR + 60_000)  # 05:55:15
        self.assertIn("(529 Overloaded); sent again in 54 s (try 1 of 6)", log())

        self.at(ERROR + 30_000)
        self.assertEqual(self.app.bridge.sent, [])  # not yet
        woke = self.at(ERROR + 61_000)
        [text] = self.app.bridge.sent
        self.assertTrue(text.startswith(pend.WAKE_PREFIX))
        self.assertEqual((woke["failed"]["tries"], woke["failed"]["next"]), (1, None))
        self.at(ERROR + 90_000)
        self.assertEqual(len(self.app.bridge.sent), 1)  # never twice for one try

        # 06:04:18: it would have been put to sleep. Not while its wake-up is sent again.
        state, now = store.load_state(), ms("2026-11-25T05:04:18")
        view = q.classify([row()], state, dt.datetime.fromtimestamp(now / 1000), CFG)
        [item] = view["pending"]
        self.assertEqual(sleeping.why_awake(row(), item, state, CFG, now), "its wake-up is sent again")

    def test_the_resent_turn_worked(self):
        self.at(IDLE + 6000)
        self.at(ERROR + 61_000)
        sent = ERROR + 61_000
        self.write(BEFORE + [user(WAKE_TEXT, PROMPT), api_error(ERROR), user(self.app.bridge.sent[0], sent + 500),
                             answer(sent + 4000, "Release is out.")])
        self.app.sessions = [row(since=sent + 5000)]
        woke = self.at(sent + 9000)
        self.assertNotIn("failed", woke)
        self.assertTrue(woke["settled"])
        self.assertIn("the re-sent wake-up went through", log())

    def test_never_into_a_working_session(self):
        # Claude Code may retry one request for an hour: the session is busy all that time.
        self.at(IDLE + 6000)
        self.app.sessions = [row(status="busy")]
        self.at(ERROR + 3600_000)
        self.assertEqual(self.app.bridge.sent, [])

    def test_a_real_answer_gives_no_resend(self):
        self.write(BEFORE + [user(WAKE_TEXT, PROMPT), answer(ERROR)])
        woke = self.at(IDLE + 6000)
        self.at(ERROR + 61_000)
        self.assertEqual(self.app.bridge.sent, [])
        self.assertTrue(woke["settled"])
        self.assertNotIn("failed", woke)

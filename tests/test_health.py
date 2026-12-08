"""A scorer failure is handled by its kind (health.py): an outage pauses
scoring quietly and then calmly; a refused key or a used-up limit shows at
once, in red."""
import asyncio
import contextlib
import io
import os
import time
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import health, scorer  # noqa: E402

DNS = "jev: TypeSafeAPIConnectionError('Connection error: [Errno 8] nodename nor servname provided, or not known')"


class KindTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(health.kind_of(DNS), health.NETWORK)
        self.assertEqual(health.kind_of("claude: TimeoutError()"), health.NETWORK)
        self.assertEqual(health.kind_of("claude-haiku-5-5: Not logged in · Please run /login"), health.AUTH)
        self.assertEqual(health.kind_of("jev: AuthenticationError('401 invalid api key')"), health.AUTH)
        self.assertEqual(health.kind_of("claude-haiku-5-5: You've hit your weekly limit · resets 3pm"), health.LIMIT)
        self.assertEqual(health.kind_of("jev: APIStatusError('503 Service Unavailable')"), health.SERVER)
        self.assertEqual(health.kind_of("jev: KeyError('priority')"), health.OTHER)


class RecordTest(unittest.TestCase):
    def test_an_outage_pauses_longer_and_shows_late_and_calm(self):
        t = 1_000_000
        r = health.failed(None, DNS, t)
        self.assertEqual((r["kind"], r["fails"], r["next"] - t), ("network", 1, 30))
        self.assertTrue(health.blocked(r, t + 10))
        self.assertFalse(health.blocked(r, t + 31))
        self.assertIsNone(health.line(r, t + 60))  # the first minutes: nothing on the screen
        for n in range(5):
            r = health.failed(r, DNS, t + 100 * (n + 1))
        self.assertEqual(r["next"] - (t + 500), 300)  # at most 5 minutes
        self.assertEqual(r["since"], t)
        red, text = health.line(r, t + 600)
        self.assertFalse(red)
        self.assertIn("unreachable since", text)
        self.assertIn("sessions keep their last scores", text)

    def test_a_refused_key_shows_at_once_in_red(self):
        r = health.failed(None, "jev: AuthenticationError('401 invalid api key')", 1_000_000)
        red, text = health.line(r, 1_000_001)
        self.assertTrue(red)
        self.assertIn("credentials", text)
        self.assertEqual(r["next"] - 1_000_000, health.NEEDS_USER_PAUSE_S)


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.app = appmod.App(None)
        self.app.engine = True
        self.app.pane_of = lambda s: None
        self.app._user_in = lambda s: False
        self.started = []
        self.app._score = lambda s: self.started.append(s["key"]) or asyncio.sleep(0)
        now = time.time() * 1000
        self.sessions = [{"key": k, "sessionId": k, "pid": 1, "name": k, "status": "idle",
                          "statusSince": now - 60_000} for k in ("a", "b", "c")]
        self.app.sessions = self.sessions
        self.addCleanup(setattr, scorer, "last_error", None)

    def schedule(self, wait_s=0):
        async def run():
            self.app._schedule_scores({"sessions": {}, "pending": {}})
            await asyncio.sleep(wait_s)
        asyncio.run(run())

    def test_scoring_pauses_after_a_failure_then_one_probe_goes(self):
        scorer.last_error = health.failed(None, DNS)
        self.schedule()
        self.assertEqual(self.started, [])  # paused for every session
        scorer.last_error["next"] = time.time() - 1
        self.schedule()
        self.assertEqual(len(self.started), 1)  # one probe, not all three
        scorer.last_error = None
        self.started.clear()
        self.app.scoring.clear()
        self.schedule()
        self.assertEqual(len(self.started), 3)

    def test_with_nothing_to_score_it_checks_the_connection(self):
        """2026-12-08: the Mac slept and failed in a dark wake at 15:02; at
        15:20, awake, the line still said "Next try 15:03". Now the engine
        checks the connection when no session needs a score."""
        self.app.sessions = []
        scorer.last_error = dict(health.failed(None, DNS), next=time.time() - 1)
        with mock.patch.object(health, "reach", return_value=None) as reach:
            self.schedule(0.3)
        reach.assert_called_once()
        self.assertIsNone(scorer.last_error)  # the network is back: the line goes
        self.assertFalse(self.app.probing)

    def test_a_failed_check_moves_the_next_try_on(self):
        self.app.sessions = []
        scorer.last_error = dict(health.failed(None, DNS), next=time.time() - 1)
        with mock.patch.object(health, "reach", return_value="probe api.typesafe.ai: gaierror(8, 'nodename nor servname provided')"):
            self.schedule(0.3)
        self.assertEqual(scorer.last_error["fails"], 2)
        self.assertTrue(health.blocked(scorer.last_error))

    def test_no_check_for_a_refused_key_or_while_paused(self):
        self.app.sessions = []
        with mock.patch.object(health, "reach") as reach:
            scorer.last_error = health.failed(None, DNS)  # paused
            self.schedule()
            scorer.last_error = dict(health.failed(None, "jev: AuthenticationError('401 invalid api key')"),
                                     next=time.time() - 1)
            self.schedule()
        reach.assert_not_called()

    def test_the_line_never_shows_a_time_that_has_passed(self):
        r = health.failed(None, DNS, 1_000_000)
        _, text = health.line(r, 1_000_000 + 1200)
        self.assertIn("Next try with the next score", text)
        _, text = health.line(dict(r, next=1_000_000 + 1500), 1_000_000 + 1200)
        self.assertNotIn("with the next score", text)

    def test_reach(self):
        self.assertIn("probe 127.0.0.1", health.reach("https://127.0.0.1:9", timeout_s=1))

    def test_the_endpoint(self):
        self.assertEqual(scorer.endpoint({"scorer": "claude"}), "https://api.anthropic.com")
        with mock.patch("claude_focus.jev.api_key", return_value=("k", "https://openrouter.ai/api")):
            self.assertEqual(scorer.endpoint({"scorer": "jev"}), "https://openrouter.ai/api")
        with mock.patch("claude_focus.jev.api_key", return_value=("k", None)), \
                mock.patch.dict(os.environ, {"TYPESAFE_BASE_URL": ""}):
            self.assertTrue(scorer.endpoint({"scorer": "jev"}).startswith("https://"))

    def test_the_screen_line(self):
        out = io.StringIO()
        self.app.engine = None
        self.app.remote = {"error": dict(health.failed(None, DNS), since=int(time.time()) - 600)}
        self.app.view = {"need": [], "todo": [], "working": [], "pending": [], "free": [], "terminals": []}
        with mock.patch.dict(os.environ, {"COLUMNS": "160", "LINES": "20"}), contextlib.redirect_stdout(out):
            self.app.render()
        self.assertIn("The scorer is unreachable since", out.getvalue())
        self.assertNotIn("Scorer error:", out.getvalue())


if __name__ == "__main__":
    unittest.main()

"""pending --needs-from: a task for the user at a later time waits under
PENDING until then ("upload the statements on Thursday morning" came under
YOUR TO-DOS a day early, 2026-11-18)."""
import contextlib
import datetime as dt
import io
import os
import tempfile
import time
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import cli  # noqa: E402
from claude_focus import pending as pend  # noqa: E402
from claude_focus import queue as q  # noqa: E402
from claude_focus import store  # noqa: E402

NOW = dt.datetime(2026, 11, 18, 9, 30)
NOW_MS = NOW.timestamp() * 1000
STAMP = int(NOW_MS) - 600_000
SESS = {"pid": 7, "sessionId": "s1", "key": "s1", "name": "cashflow", "cwd": "/x", "status": "idle",
        "statusSince": STAMP}


class NeedsFromTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        names = {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
                 "LOG": os.path.join(d, "focus.log"), "PRIORITIES": os.path.join(d, "p.md"),
                 "CONFIG": os.path.join(d, "config.json")}
        for name, value in names.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)

    def view(self, now=NOW):
        return q.classify([SESS], store.load_state(), now, dict(store.DEFAULT_CONFIG))

    def test_the_task_waits_under_pending_until_its_time(self):
        thursday = dt.datetime(2026, 11, 19, 7, 30)
        wake = dt.datetime(2026, 11, 19, 8, 0)
        pend.set_pending(SESS, int(wake.timestamp() * 1000), None, 60, "the payments",
                         "Upload the bank statements", needs_from=int(thursday.timestamp() * 1000))
        store.update_state(lambda st: st["pending"]["s1"].__setitem__("armed_stamp", STAMP))
        v = self.view()
        self.assertEqual(v["todo"], [])
        (item,) = v["pending"]
        self.assertEqual(item["wake"], thursday.timestamp() * 1000)  # it comes back at the task's time
        self.assertEqual(item["task_later"][1], "Upload the bank statements")
        v = self.view(now=dt.datetime(2026, 11, 19, 7, 31))
        self.assertEqual([i["needs"] for i in v["todo"]], ["Upload the bank statements"])

    def test_without_it_the_task_shows_at_once(self):
        pend.set_pending(SESS, int(NOW_MS) + 86_400_000, None, 60, "the payments", "Send the draft")
        self.assertEqual([i["needs"] for i in self.view()["todo"]], ["Send the draft"])

    def test_a_request_set_again_keeps_its_age(self):
        # 2026-11-27: a session set its wait again after each turn with the same
        # request, and the user's typing ended the wait once; the to-do open since
        # 09:01 showed 1h30m at 17:35.
        until = int(NOW_MS) + 86_400_000
        first = NOW_MS - 8 * 3.6e6
        with mock.patch("time.time", return_value=first / 1000):
            pend.set_pending(SESS, until, None, 60, "the import", "Pick the edition")
        store.update_state(lambda st: st["pending"].pop("s1"))  # the user typed: the wait ended
        pend.set_pending(SESS, until, None, 60, "the import", "Pick the edition of the series")
        (item,) = self.view()["todo"]
        self.assertGreater(item["waited_h"], 7.9)
        pend.set_pending(SESS, until, None, 60, "the import")  # no request any more: the age ends
        pend.set_pending(SESS, until, None, 60, "the import", "Send the draft")
        (item,) = self.view()["todo"]
        self.assertLess(item["waited_h"], 1)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(pend, "own_session", return_value=dict(SESS)), \
                mock.patch.object(pend, "app_running", return_value=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                cli.cmd_pending(list(args))
            except SystemExit as ex:
                return f"exit {ex.code}: {err.getvalue()}"
        return out.getvalue()

    def test_the_command(self):
        out = self.run_cli("--until", "+1d", "--note", "the payments", "--needs", "Upload the statements",
                           "--needs-from", "+20h")
        self.assertIn("stays under PENDING until", out)
        p = store.load_state()["pending"]["s1"]
        self.assertAlmostEqual(p["needs_from"] / 1000, time.time() + 20 * 3600, delta=60)
        self.assertIn("goes with --needs", self.run_cli("--until", "+1d", "--needs-from", "+2h"))
        self.assertIn("future time", self.run_cli("--until", "+1d", "--needs", "x", "--needs-from", "soon"))

    def test_the_sections_by_the_names_the_user_reads(self):
        # 2026-11-30: with "language": "sl" a session translated YOUR TO-DOS by itself
        # ("VAŠE OBVEZNOSTI") while the pane says TVOJE NALOGE.
        self.assertIn("shows under YOUR TO-DOS", self.run_cli("--until", "+1d", "--needs", "Send the draft"))
        with mock.patch.dict(store.DEFAULT_CONFIG, {"language": "sl"}):
            out = self.run_cli("--until", "+1d", "--needs", "Pošlji osnutek", "--needs-from", "+2h")
        self.assertIn("stays under ČAKAJO until", out)
        self.assertIn("then shows under TVOJE NALOGE", out)


if __name__ == "__main__":
    unittest.main()

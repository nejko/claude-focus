"""The commands a view outside claude-focus acts with: go, done and snooze <session> (cli.py)."""
import contextlib
import io
import os
import tempfile
import time
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import cli, desktop, sessions, store, terminal  # noqa: E402

LOCAL = "local_b971f8e6-4050-4e6d-8ca4-19ecd728959d"


class ActionTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        for name, value in {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
                            "LOG": os.path.join(d, "focus.log"), "CONFIG": os.path.join(d, "config.json"),
                            "PRIORITIES": os.path.join(d, "p.md")}.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.stamp = int(time.time() * 1000) - 3600000  # idle for an hour: past the wait for a score
        self.rows = [self.row("8eee6b5d-e2a6-4337-8243-b28a9f44595b", "inbox", 1),
                     self.row("c83afe48-6fc4-4699-9d10-f0165c83c787", "report", 2, status="waiting")]
        for target, value in ((sessions, {"list_sessions": lambda: [dict(r) for r in self.rows]}),
                              (terminal, {"detect": lambda *a, **k: terminal.DESKTOP})):
            for name, fn in value.items():
                p = mock.patch.object(target, name, fn)
                p.start()
                self.addCleanup(p.stop)

    def row(self, sid, name, pid, status="idle"):
        return {"sessionId": sid, "key": sid, "name": name, "pid": pid, "cwd": "/home/ana/notes", "status": status,
                "statusSince": self.stamp, "kind": "interactive", "entrypoint": "claude-desktop",
                "hostSessionId": LOCAL if name == "inbox" else "local_other"}

    def run_cli(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            fn(*args)
        return stop.exception.code, out.getvalue().strip()

    def entry(self, sid):
        return store.load_state()["sessions"].get(sid, {})

    def test_done_marks_the_session_done(self):
        code, out = self.run_cli(cli.cmd_mark, "done", ["8eee6b5d"])
        self.assertEqual((code, out), (0, "inbox marked done. It comes back when it changes."))
        self.assertEqual(self.entry(self.rows[0]["sessionId"])["dismissed_stamp"], self.stamp)

    def test_done_never_hides_an_open_question(self):
        code, out = self.run_cli(cli.cmd_mark, "done", ["report"])
        self.assertEqual(code, 0)
        self.assertIn("report asks you a question", out)
        self.assertNotIn("dismissed_stamp", self.entry(self.rows[1]["sessionId"]))

    def test_snooze_until_a_time_with_a_note(self):
        before = time.time() * 1000
        code, out = self.run_cli(cli.cmd_mark, "snooze", ["inbox", "+2h", "after", "the", "call"])
        e = self.entry(self.rows[0]["sessionId"])
        self.assertEqual(code, 0)
        self.assertIn("inbox snoozed until", out)
        self.assertAlmostEqual(e["snooze_until"], before + 7200000, delta=5000)
        self.assertEqual((e["snooze_stamp"], e["snooze_note"]), (self.stamp, "after the call"))
        code, _ = self.run_cli(cli.cmd_mark, "snooze", ["report", "+1d"])
        self.assertEqual(self.entry(self.rows[1]["sessionId"])["snooze_note"], "snoozed until +1d")

    def test_an_unknown_session_or_time_changes_nothing(self):
        code, out = self.run_cli(cli.cmd_mark, "done", ["nobody"])
        self.assertEqual((code, out), (1, "no session 'nobody' in the queue"))
        code, _ = self.run_cli(cli.cmd_mark, "snooze", ["inbox", "soon"])
        self.assertIn("cannot read a future time from 'soon'", code)
        code, _ = self.run_cli(cli.cmd_mark, "snooze", ["inbox"])
        self.assertIn("usage: claude-focus snooze <session>", code)
        self.assertEqual(store.load_state()["sessions"], {})

    def test_go_opens_the_named_session_in_desktop(self):
        with mock.patch.object(desktop, "go", return_value=(True, "")) as went:
            code, out = self.run_cli(cli.cmd_go, "inbox")
        self.assertEqual((code, out), (0, ""))
        went.assert_called_once_with(LOCAL)

    def test_go_to_the_top_of_the_queue(self):
        store.update_state(lambda st: st["sessions"].__setitem__(self.rows[1]["sessionId"], {"manual_priority": 90}))
        with mock.patch.object(desktop, "go", return_value=(True, "")) as went:
            code, _ = self.run_cli(cli.cmd_go)
        self.assertEqual(code, 0)
        went.assert_called_once_with("local_other")  # report leads the queue

    def test_go_to_an_unknown_session(self):
        with mock.patch.object(desktop, "go") as went:
            code, out = self.run_cli(cli.cmd_go, "nobody")
        self.assertEqual((code, out), (1, "no session 'nobody' in the queue"))
        went.assert_not_called()


if __name__ == "__main__":
    unittest.main()

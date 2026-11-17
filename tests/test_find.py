"""/ on the focus screen: type, and every row's text marks what it finds
(case does not matter); the selection goes to the first match."""
import asyncio
import contextlib
import io
import os
import re
import tempfile
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import look  # noqa: E402
from claude_focus.look import MARK_OFF, MARK_ON  # noqa: E402

STAMP = 1790915096936
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class HighlightTest(unittest.TestCase):
    def test_marks_every_match_ignoring_case(self):
        self.assertEqual(look.highlight("LinkCheck and linkcheck", "linkc"),
                         f"{MARK_ON}LinkC{MARK_OFF}heck and {MARK_ON}linkc{MARK_OFF}heck")

    def test_keeps_the_colors_and_marks_across_them(self):
        line = "\x1b[1mab\x1b[0mcd"
        out = look.highlight(line, "bc")
        self.assertEqual(ANSI.sub("", out), "abcd")  # the text is the same
        self.assertEqual(out, f"\x1b[1ma{MARK_ON}b\x1b[0m{MARK_ON}c{MARK_OFF}d")  # a reset does not end the mark

    def test_no_query_or_no_match_leaves_the_line(self):
        self.assertEqual(look.highlight("abc", ""), "abc")
        self.assertEqual(look.highlight("abc", "x"), "abc")
        self.assertTrue(look.contains("\x1b[1mŠtrateški\x1b[0m svet", "štra"))
        self.assertFalse(look.contains("abc", ""))


def row(name, ask, cwd="/x"):
    s = {"sessionId": name, "key": name, "name": name, "pid": 1, "status": "idle", "statusSince": STAMP, "cwd": cwd}
    sc = {"priority": 50, "kind": "decision", "ask": ask, "effort_min": 1}
    return {"s": s, "e": {}, "score": sc, "fresh": sc, "eff": 50.0, "base": 50, "waited_h": 1.0}


class FindTest(unittest.TestCase):
    def setUp(self):
        self.app = appmod.App(None)
        self.app.pane_of = lambda s: "pane"
        self.rows = [row("orbit", "Send the Orbit invoice?"), row("linkcheck", "Merge the PR?"),
                     row("rainbow", "Pay the LinkCheck bill?", cwd="/Users/n/Projects/rainbow")]
        self.app.view = {"need": self.rows, "todo": [], "working": [], "pending": [], "free": [], "terminals": []}

    def keys(self, *keys):
        for k in keys:
            asyncio.run(self.app.on_key(k))

    def selected(self):
        return self.app.selected()[1]["s"]["name"]

    def names(self):
        return [i["s"]["name"] for _, i in self.app.rows()]

    def screen(self):
        self.app.last_frame = None
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "140", "LINES": "30"}), contextlib.redirect_stdout(out):
            self.app.render()
        return out.getvalue()

    def test_typing_leaves_only_the_matching_sessions(self):
        self.keys("/", "L", "i", "n", "k")
        self.assertEqual(self.app.mode, "find")
        self.assertEqual(self.names(), ["linkcheck", "rainbow"])  # by name, and by text (the LinkCheck bill)
        self.assertEqual(self.selected(), "linkcheck")
        self.keys("\x1b[B")
        self.assertEqual(self.selected(), "rainbow")
        self.keys("\x1b[B")
        self.assertEqual(self.selected(), "linkcheck")  # round, among the matches only
        self.keys("\x15", "p", "r", "o", "j")  # the folder: /Users/n/Projects/rainbow
        self.assertEqual(self.names(), ["rainbow"])

    def test_not_by_kind_or_tags(self):
        self.keys("/", "d", "e", "c", "i", "s", "i", "o", "n")  # every row's kind is "decision"
        self.assertEqual(self.names(), [])
        screen = ANSI.sub("", self.screen())
        self.assertIn("No session has “decision”", screen)
        self.assertIn("0 of 3", screen)

    def test_the_screen_shows_only_the_matches_marked(self):
        self.keys("/", "o", "r", "b")
        screen = self.screen()
        self.assertIn(f"{MARK_ON}orb{MARK_OFF}it", screen)
        self.assertIn(f"{MARK_ON}Orb{MARK_OFF}it invoice", screen)
        plain = ANSI.sub("", screen)
        self.assertNotIn("linkcheck", plain)
        self.assertIn("1 of 3", plain)
        self.assertIn("3 need you", plain)  # the title still counts all
        self.keys("\x1b")  # done: the whole list again, the selection stays on the match
        self.assertEqual(self.app.mode, "main")
        self.assertNotIn(MARK_ON, self.screen())
        self.assertEqual(self.names(), ["orbit", "linkcheck", "rainbow"])
        self.assertEqual(self.selected(), "orbit")

    def test_backspace_and_letters(self):
        self.keys("/", "a", "i", "n")
        self.assertEqual(self.selected(), "rainbow")
        self.keys("\x7f", "\x15")
        self.assertEqual(self.app.query, "")
        self.assertEqual(len(self.names()), 3)  # nothing typed: all rows
        self.keys("q")  # a letter to find, not quit
        self.assertEqual(self.app.query, "q")

    def test_enter_goes_to_the_match(self):
        self.app.go_selected = mock.AsyncMock()
        self.keys("/", "m", "e", "r", "g", "e", "\r")
        self.assertEqual(self.app.mode, "main")
        self.app.go_selected.assert_awaited_once()
        self.assertEqual(self.app.sel, "linkcheck")


class ContinueTest(unittest.TestCase):
    """c in a folder whose last session runs goes to it, not to a second process."""

    def test_c_goes_to_the_running_last_session(self):
        from claude_focus import folders
        d = tempfile.mkdtemp()
        folder = os.path.join(d, folders._encoded("/Users/n/Projects/cashflow"))
        os.makedirs(folder)
        for name, t in (("old", 100), ("newest", 200)):
            path = os.path.join(folder, name + ".jsonl")
            open(path, "w").close()
            os.utime(path, (t, t))
        self.assertEqual(folders.last_session_id("/Users/n/Projects/cashflow", d), "newest")
        app = appmod.App(None)
        app.sessions = [{"sessionId": "newest", "key": "newest", "name": "cashflow", "pid": 7, "status": "idle",
                         "statusSince": STAMP, "cwd": "/Users/n/Projects/cashflow"}]
        app.resume_hit = mock.AsyncMock()
        with mock.patch.object(folders, "last_session_id", return_value="newest"):
            self.assertTrue(asyncio.run(app._continue_running({"tty": "ttys001"}, "/Users/n/Projects/cashflow")))
        app.resume_hit.assert_awaited_once()
        with mock.patch.object(folders, "last_session_id", return_value="old"):
            self.assertFalse(asyncio.run(app._continue_running({"tty": "ttys001"}, "/Users/n/Projects/cashflow")))


if __name__ == "__main__":
    unittest.main()

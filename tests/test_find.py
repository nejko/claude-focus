"""/ on the focus screen: type, and every row's text marks what it finds
(case does not matter); the selection goes to the first match."""
import asyncio
import contextlib
import io
import os
import re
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

    def screen(self):
        self.app.last_frame = None
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "140", "LINES": "30"}), contextlib.redirect_stdout(out):
            self.app.render()
        return out.getvalue()

    def test_typing_selects_the_first_match_and_arrows_go_round_the_matches(self):
        self.keys("/", "L", "i", "n", "k")
        self.assertEqual(self.app.mode, "find")
        self.assertEqual([i["s"]["name"] for _, i in self.app.find_matches()], ["linkcheck", "rainbow"])
        self.assertEqual(self.selected(), "linkcheck")
        self.keys("\x1b[B")
        self.assertEqual(self.selected(), "rainbow")
        self.keys("\x1b[B")
        self.assertEqual(self.selected(), "linkcheck")  # round
        self.keys("\x1b[A")
        self.assertEqual(self.selected(), "rainbow")

    def test_the_screen_marks_the_matches_and_says_how_many(self):
        self.keys("/", "o", "r", "b")
        screen = self.screen()
        self.assertIn(f"{MARK_ON}orb{MARK_OFF}it", screen)
        self.assertIn(f"{MARK_ON}Orb{MARK_OFF}it invoice", screen)
        self.assertIn("1 match", ANSI.sub("", screen))
        self.keys("\x1b")  # done: no marks, the selection stays on the match
        self.assertEqual(self.app.mode, "main")
        self.assertNotIn(MARK_ON, self.screen())
        self.assertEqual(self.selected(), "orbit")

    def test_backspace_and_no_match(self):
        self.keys("/", "a", "i", "n")
        self.assertEqual(self.selected(), "rainbow")
        self.keys("x")  # no match: the selection stays
        self.assertEqual(self.selected(), "rainbow")
        self.keys("\x7f", "\x15")
        self.assertEqual(self.app.query, "")
        self.keys("q")  # a letter to find, not quit
        self.assertEqual(self.app.query, "q")

    def test_enter_goes_to_the_match(self):
        self.app.go_selected = mock.AsyncMock()
        self.keys("/", "m", "e", "r", "g", "e", "\r")
        self.assertEqual(self.app.mode, "main")
        self.app.go_selected.assert_awaited_once()
        self.assertEqual(self.app.sel, "linkcheck")


if __name__ == "__main__":
    unittest.main()

"""Config "only_reachable" (key a): the list leaves out the sessions Enter
cannot go to. The engine's view keeps them, with their to-dos and waits."""
import asyncio
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import desktop  # noqa: E402

STAMP = 1790915096936


def row(name, **more):
    s = dict({"sessionId": name, "key": name, "name": name, "pid": 1, "status": "idle", "statusSince": STAMP,
              "cwd": "/x"}, **more)
    sc = {"priority": 50, "kind": "decision", "ask": "Merge?", "effort_min": 1}
    return {"s": s, "e": {}, "score": sc, "fresh": sc, "eff": 50.0, "base": 50, "waited_h": 1.0}


class ReachableTest(unittest.TestCase):
    def setUp(self):
        self.app = appmod.App(None)
        self.app.pane_of = lambda s: "pane" if s["name"].startswith("here") else None
        self.app.cfg["only_reachable"] = True
        self.app.view = {"need": [row("here-1"), row("tmux-1"), row("bg-1", jobId="j1")],
                         "todo": [row("tmux-todo")], "pending": [row("tmux-wait")],
                         "working": [row("tmux-2")], "free": [row("here-2"), row("asleep-1", asleep=True)],
                         "terminals": []}

    def names(self):
        return [i["s"]["name"] for _, i in self.app.rows()]

    def test_the_list_leaves_out_what_enter_cannot_open(self):
        self.assertEqual(self.names(), ["here-1", "bg-1", "tmux-todo", "tmux-wait", "here-2", "asleep-1"])
        self.assertEqual(self.app.elsewhere, 2)
        self.assertEqual(len(self.app.view["need"]), 3)  # the engine's view keeps every session

    def test_a_todo_and_a_wait_of_a_session_without_a_pane_stay(self):
        self.assertIn("tmux-todo", self.names())  # a wake-up that could not be typed is such a to-do
        self.assertIn("tmux-wait", self.names())

    def test_off_shows_all(self):
        with mock.patch.object(appmod.store, "set_config"), mock.patch.object(appmod.store, "log"):
            asyncio.run(self.app.on_key("a"))
        self.assertFalse(self.app.cfg["only_reachable"])
        self.assertEqual(len(self.names()), 8)
        self.assertEqual(self.app.elsewhere, 0)

    def test_a_named_session_is_found_and_shown(self):
        # `claude-focus done tmux-1` names a row that the list leaves out.
        self.assertIsNone(self.app.select("tmux-1"))
        self.assertEqual(self.app.selected()[1]["s"]["name"], "tmux-1")

    def test_never_with_the_bridge_without_panes(self):
        # done and snooze run with desktop.Bridge, where no session has a pane.
        self.app.bridge = desktop.Bridge()
        self.assertEqual(len(self.names()), 8)


if __name__ == "__main__":
    unittest.main()

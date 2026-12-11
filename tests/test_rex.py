"""The Rex bridge against a fake `rex` command: the Lua scripts are not run,
their answers have the shapes that Rex 1.0.1 (API revision 31) gave on
2026-12-11."""
import asyncio
import json
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import rex  # noqa: E402
from claude_focus.screen import DRAFT, EMPTY  # noqa: E402

RULE = "\x1b[0m\x1b[38;2;136;136;136m" + "─" * 60 + "\x1b[0m"
# Rex draws the blank after ❯ as a cursor move, and ends a line with CR LF.
SUGGESTION = f"done.\r\n{RULE}\r\n❯\x1b[1C\x1b[0m\x1b[2mTry \"fix typecheck errors\"\x1b[0m\r\n{RULE}\r\n  ⏵⏵ auto mode on"
TYPED = f"done.\r\n{RULE}\r\n❯\x1b[1Chello\x1b[1Cdraft\r\n{RULE}\r\n  ⏵⏵ auto mode on"
S1, S2 = "session:1", "session:2"


def proc(pid, argv0, cwd="/Users/ana/Projects/api"):
    return {"pid": pid, "argv0": argv0, "name": "2.1.337" if argv0.endswith("claude") else argv0.lstrip("-"),
            "cwd": cwd}


def pane(pane_id, session, label, window, index, child, foreground, focused=False, n=1):
    return {"pane_id": pane_id, "session_id": session, "session": label, "window_id": window, "window": f"Window {window}",
            "window_index": index, "panes_in_window": n, "focused": focused, "child": child, "foreground": foreground}


PANES = [
    pane("block:a", S1, "api", "window:1", 1, proc(10, "/usr/bin/login"), proc(12, "/Users/ana/.local/bin/claude"),
         focused=True),
    pane("block:b", S2, "docs", "window:2", 1, proc(20, "/usr/bin/login"), proc(21, "-zsh"), focused=True, n=2),
    pane("block:c", S2, "docs", "window:2", 1, proc(30, "/usr/bin/login"), proc(32, "claude"), n=2),
]


class FakeRex:
    """Stands in for rex.lua_now: answers the bridge's three scripts and
    keeps the API calls."""

    def __init__(self, screens=None):
        self.screens = screens or {}
        self.calls = []
        self.fail = set()

    def __call__(self, code, args=None, cfg=None, timeout=None):
        if code is rex.PANES:
            return {"panes": PANES, "apps": [{"client_id": "client:app", "pid": 500}]}
        if code is rex.TAIL:
            return {"text": self.screens.get(args["block"], "")}
        self.calls.append((args["method"], args["params"]))
        if args["method"] in self.fail:
            return {"error": "refused"}
        if args["method"] == "session.new_window":
            return {"result": {"window_id": "window:9", "block_ids": ["block:new"]}}
        if args["method"].endswith(".process"):
            return {"result": {"foreground": proc(90, "-zsh")}}
        return {"result": {}}


class RexTest(unittest.TestCase):
    def bridge(self, fake, front=500):
        patches = [mock.patch.object(rex, "lua_now", fake), mock.patch.object(rex, "front_pid", return_value=front),
                   mock.patch.object(rex.asyncio, "sleep", mock.AsyncMock())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        b = rex.Bridge({})
        asyncio.run(b.refresh())
        return b

    def test_plain(self):
        self.assertEqual(rex.plain("a\x1b[3Cb\r\n❯\x1b[Cc"), "a   b\n❯ c")

    def test_events_worth_a_look(self):
        self.assertTrue(rex.worth_a_look(json.dumps({"type": "session_created"})))
        self.assertFalse(rex.worth_a_look(json.dumps({"type": "client_joined"})))
        self.assertFalse(rex.worth_a_look(json.dumps(
            {"type": "session_event", "payload": {"event": {"type": "client_connected"}}})))
        self.assertTrue(rex.worth_a_look(json.dumps(
            {"type": "session_event", "payload": {"event": {"type": "layout_changed"}}})))
        self.assertFalse(rex.worth_a_look(b"not json"))

    def test_a_sessions_pane(self):
        b = self.bridge(FakeRex())
        self.assertEqual(b.pane_of({"pid": 12}), "block:a")            # in the foreground
        self.assertEqual(b.pane_of({"pid": 20}), "block:b")            # the pane's program
        self.assertEqual(b.pane_of({"pid": 77}, {77: 31, 31: 30, 30: 1}), "block:c")  # a descendant of it
        self.assertIsNone(b.pane_of({"pid": 78}, {78: 1}))
        self.assertIsNone(b.pane_of({}))

    def test_pane_info_and_free_terminals(self):
        b = self.bridge(FakeRex())
        info = asyncio.run(b.pane_info())
        self.assertEqual([(p[0], p[1], p[4]) for p in info],
                         [("block:a", "api:1", "claude"), ("block:b", "docs:1.1", "-zsh"),
                          ("block:c", "docs:1.2", "claude")])
        self.assertEqual([b.is_free(None, p[4], {}) for p in info], [False, True, False])

    def test_prompt_and_screen(self):
        b = self.bridge(FakeRex({"block:a": SUGGESTION, "block:c": TYPED}))
        self.assertEqual(asyncio.run(b.prompt_state("block:a")), EMPTY)  # grey suggestion text is no draft
        self.assertEqual(asyncio.run(b.prompt_state("block:c")), DRAFT)
        self.assertIn("❯ hello draft", asyncio.run(b.screen_text("block:c")))
        self.assertNotIn("Try", asyncio.run(b.screen_text("block:a")))

    def test_send_prompt_only_into_an_empty_prompt(self):
        fake = FakeRex({"block:a": SUGGESTION, "block:c": TYPED})
        b = self.bridge(fake)
        self.assertEqual(asyncio.run(b.send_prompt("block:c", "wake up")), (False, "the prompt has a draft"))
        self.assertEqual(asyncio.run(b.send_prompt("block:x", "wake up")), (False, "no Rex pane"))
        self.assertEqual(fake.calls, [])
        self.assertEqual(asyncio.run(b.send_prompt("block:a", "wake\nup")), (True, ""))
        write = rex.TERMINAL + ".write"
        self.assertEqual(fake.calls, [
            (write, {"session_id": S1, "block_id": "block:a", "args": {"data": "wake up"}}),
            (write, {"session_id": S1, "block_id": "block:a", "args": {"data": "\r"}})])

    def test_go_shows_the_session_and_focuses_the_pane(self):
        fake = FakeRex()
        b = self.bridge(fake)
        self.assertTrue(asyncio.run(b.go("block:c")))
        self.assertEqual([c[0] for c in fake.calls], ["client.perform", "session.focus_block", "session.zoom_block"])
        self.assertEqual(fake.calls[0][1]["args"], {"session_id": S2, "window_id": "window:2"})
        self.assertEqual(b.shown, S2)
        fake.calls.clear()
        self.assertTrue(asyncio.run(b.go("block:a")))  # alone in its tab: no zoom
        self.assertEqual([c[0] for c in fake.calls], ["client.perform", "session.focus_block"])

    def test_go_without_remote_control(self):
        fake = FakeRex()
        fake.fail.add("client.perform")  # the app refuses actions
        b = self.bridge(fake)
        self.assertFalse(asyncio.run(b.go("block:c")))
        self.assertIsNone(b.shown)

    def test_the_users_pane(self):
        b = self.bridge(FakeRex())
        self.assertIsNone(b.user_pane())  # which session the app shows is not known yet
        asyncio.run(b.go("block:c", zoom=False))
        asyncio.run(b.refresh())
        self.assertEqual(b.user_pane(), "block:b")  # the focused pane of the session it went to (as of PANES)
        self.assertTrue(asyncio.run(b.has_focus("block:b")))
        self.assertFalse(asyncio.run(b.has_focus("block:a")))  # focused, but in a session the app does not show
        other = self.bridge(FakeRex(), front=7)  # another app is in front
        other.shown = S1
        asyncio.run(other.refresh())
        self.assertIsNone(other.user_pane())

    def test_a_new_tab(self):
        fake = FakeRex()
        b = self.bridge(fake)
        b.shown = S2
        self.assertEqual(asyncio.run(b.new_terminal(label="3")), "block:new")
        self.assertEqual(fake.calls[0], ("session.new_window", {
            "session_id": S2, "window_label": "3", "layout": {"block": {"flavor": rex.SHELL_FLAVOR, "label": "shell"}}}))
        self.assertEqual(b.tab_of("block:new"), "window:9")
        self.assertTrue(asyncio.run(b.send_text("block:new", "\x15cd /x && claude\r")))


if __name__ == "__main__":
    unittest.main()

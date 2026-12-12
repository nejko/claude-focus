"""The Rex bridge against a fake `rex` command: the Lua scripts are not run,
their answers have the shapes that Rex 1.0.1 (API revision 31) gave on
2026-12-11."""
import asyncio
import json
import os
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
# pid -> parent: login 10 > zsh 11 > claude 12 > its child 13; login 20 > zsh 21 > a suspended claude 22;
# login 30 > zsh 31 > claude 32 (in front) and claude 33 (suspended); 78 runs elsewhere.
TREE = {10: 1, 11: 10, 12: 11, 13: 12, 20: 1, 21: 20, 22: 21, 30: 1, 31: 30, 32: 31, 33: 31, 78: 1}


class FakeRex:
    """Stands in for rex.lua_now: answers the bridge's three scripts and
    keeps the API calls."""

    def __init__(self, screens=None, panes=None):
        self.screens = screens or {}
        self.panes = PANES if panes is None else panes
        self.calls = []
        self.fail = set()
        self.refreshes = 0

    def __call__(self, code, args=None, cfg=None, timeout=None):
        if code is rex.PANES:
            self.refreshes += 1
            return {"panes": self.panes, "apps": [{"client_id": "client:app", "pid": 500}]}
        if code is rex.TAIL:
            return {"text": self.screens.get(args["block"], "")}
        if code is rex.FOCUS:
            return {"focused": next((p["pane_id"] for p in self.panes
                                     if p["focused"] and p["session_id"] == args["session"]), None)}
        if code is rex.GO:
            self.calls.append(("go", args))
            refused = "client.perform" in self.fail
            return {"shown": not refused, "refused": "refused" if refused else None, "focused": True}
        self.calls.append((args["method"], args["params"]))
        if args["method"] in self.fail:
            return {"error": "refused"}
        if args["method"] == "session.new_window":
            return {"result": {"window_id": "window:9", "block_ids": ["block:new"]}}
        if args["method"].endswith(".process"):
            return {"result": {"foreground": proc(90, "-zsh")}}
        return {"result": {}}


class RexTest(unittest.TestCase):
    def bridge(self, fake, front=500, tree=None):
        self.ps = mock.Mock(return_value=TREE if tree is None else tree)
        patches = [mock.patch.object(rex, "lua_now", fake), mock.patch.object(rex, "front_pid", return_value=front),
                   mock.patch.object(rex, "parents", self.ps),
                   mock.patch.object(rex.asyncio, "sleep", mock.AsyncMock()),
                   mock.patch.object(rex.Bridge, "notify", mock.AsyncMock())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        if os.path.exists(rex.Bridge.shown_file()):
            os.remove(rex.Bridge.shown_file())  # what another test's jump wrote down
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

        self.assertFalse(rex.worth_a_look(json.dumps({"type": "session_event", "payload": {"event": {
            "type": "block_event", "payload": {"name": "ports_changed"}}}})))
        self.assertTrue(rex.worth_a_look(json.dumps({"type": "session_event", "payload": {"event": {
            "type": "block_event", "payload": {"name": "program_status_changed"}}}})))

    def test_a_sessions_pane(self):
        b = self.bridge(FakeRex())
        self.assertEqual(b.pane_of({"pid": 12}), "block:a")            # in the foreground
        self.assertEqual(b.pane_of({"pid": 11}), "block:a")            # a wrapper between the shell and the foreground
        self.assertEqual(b.pane_of({"pid": 13}), "block:a")            # below the foreground
        self.assertEqual(b.pane_of({"pid": 22}), "block:b")            # suspended, and its shell is in front
        self.assertIsNone(b.pane_of({"pid": 78}))
        self.assertIsNone(b.pane_of({}))

    def test_a_suspended_session_never_gets_the_pane_of_the_one_in_front(self):
        # Session 33 was suspended with Ctrl-Z, and session 32 runs in the same shell now: a
        # wake-up for 33 would be typed into 32's prompt.
        b = self.bridge(FakeRex())
        self.assertEqual(b.pane_of({"pid": 32}), "block:c")
        self.assertIsNone(b.pane_of({"pid": 33}))

    def test_nor_when_a_wrapper_script_is_in_front(self):
        # login 40 > zsh 41 > claude 42 (suspended); zsh 41 > a bash wrapper 43 (in front) > claude 44.
        # The pane's foreground is a shell by name, and still not the suspended session's shell.
        panes = [pane("block:w", S1, "api", "window:1", 1, proc(40, "/usr/bin/login"), proc(43, "/bin/bash"),
                      focused=True)]
        b = self.bridge(FakeRex(panes=panes), tree={40: 1, 41: 40, 42: 41, 43: 41, 44: 43})
        self.assertEqual(b.pane_of({"pid": 44}), "block:w")
        self.assertIsNone(b.pane_of({"pid": 42}))

    def test_where_the_user_is_expires(self):
        b = self.bridge(FakeRex())
        asyncio.run(b.go("block:c", zoom=False))
        asyncio.run(b.refresh(max_age=0))
        self.assertEqual(b.user_pane(), "block:b")
        with mock.patch.object(rex.time, "time", return_value=rex.time.time() + rex.SHOWN_SECONDS + 5):
            asyncio.run(b.refresh(max_age=0))
            self.assertIsNone(b.user_pane())  # the user may have changed the session in Rex since

    def test_a_command_in_a_pane_does_not_say_where_the_user_is(self):
        # `claude-focus list` that a Claude session runs has REX_BLOCK too.
        b = self.bridge(FakeRex())
        with mock.patch.dict(os.environ, {"REX_BLOCK": "block:c"}), \
                mock.patch.object(rex.sys.stdout, "isatty", return_value=False):
            os.environ.pop(rex.KEY_ENV, None)
            asyncio.run(b.start())
            self.assertFalse(os.path.exists(b.shown_file()))
            with mock.patch.dict(os.environ, {rex.KEY_ENV: "1"}):  # a Rex key
                asyncio.run(b.start())
            self.assertTrue(os.path.exists(b.shown_file()))

    def test_a_tab_that_closed_before_rex_listed_it_is_forgotten(self):
        b = self.bridge(FakeRex())
        b.shown, b.shown_time = S2, rex.time.time()
        pane = asyncio.run(b.new_terminal())
        b.new_rows[pane]["made_at"] -= rex.NEW_ROW_SECONDS + 1
        asyncio.run(b.refresh(max_age=0))
        self.assertNotIn(pane, b.panes)

    def test_a_key_runs_no_process(self):
        # The focus screen asks for every row's pane at every key (1.3 s a key with one ps each).
        b = self.bridge(FakeRex())
        self.ps.reset_mock()
        with mock.patch.object(rex.subprocess, "run", side_effect=AssertionError("a process")):
            for pid in list(range(1, 200)):
                b.pane_of({"pid": pid})
        self.ps.assert_not_called()

    def test_the_process_tree_is_read_when_a_process_is_new(self):
        fake = FakeRex()
        b = self.bridge(fake)
        self.assertEqual(self.ps.call_count, 1)
        asyncio.run(b.refresh(max_age=0))
        self.assertEqual(self.ps.call_count, 1)   # nothing new: the tree stands
        b.pane_of({"pid": 4242})                  # a session the tree does not hold
        asyncio.run(b.refresh(max_age=0))
        self.assertEqual(self.ps.call_count, 2)

    def test_a_refresh_just_done_stands(self):
        fake = FakeRex()
        b = self.bridge(fake)
        b.refreshed = rex.time.time()  # just now, whatever the machine's load
        asyncio.run(b.refresh())
        asyncio.run(b.tab_labels())
        self.assertEqual(fake.refreshes, 1)
        asyncio.run(b.refresh(max_age=0))
        self.assertEqual(fake.refreshes, 2)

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
        self.assertEqual(fake.calls, [("go", {"apps": ["client:app"], "session": S2, "window": "window:2",
                                              "block": "block:c", "zoom": True})])
        self.assertEqual(b.shown, S2)
        fake.calls.clear()
        self.assertTrue(asyncio.run(b.go("block:a")))  # alone in its tab: no zoom
        self.assertFalse(fake.calls[0][1]["zoom"])

    def test_go_without_remote_control(self):
        # The pane has the focus in its session, so go succeeded: a False made `claude-focus
        # show` open one more focus screen at every key.
        fake = FakeRex()
        fake.fail.add("client.perform")  # the app refuses actions
        b = self.bridge(fake)
        self.assertTrue(asyncio.run(b.go("block:c")))
        self.assertIsNone(b.shown)
        self.assertEqual(rex.Bridge.notify.await_count, 1)
        asyncio.run(b.go("block:c"))
        self.assertEqual(rex.Bridge.notify.await_count, 1)  # said once

    def test_the_service_learns_where_the_user_is(self):
        focus_screen, service = self.bridge(FakeRex()), rex.Bridge({})
        asyncio.run(service.refresh())
        self.assertIsNone(service.user_pane())
        asyncio.run(focus_screen.go("block:c", zoom=False))  # written down for the other process
        asyncio.run(service.refresh(max_age=0))
        self.assertEqual(service.user_pane(), "block:b")

    def test_the_users_pane(self):
        b = self.bridge(FakeRex())
        self.assertIsNone(b.user_pane())  # which session the app shows is not known yet
        asyncio.run(b.go("block:c", zoom=False))
        asyncio.run(b.refresh(max_age=0))
        self.assertEqual(b.user_pane(), "block:b")  # the focused pane of the session it went to (as of PANES)
        self.assertTrue(asyncio.run(b.has_focus("block:b")))
        self.assertFalse(asyncio.run(b.has_focus("block:a")))  # focused, but in a session the app does not show
        other = self.bridge(FakeRex(), front=7)  # another app is in front
        other.shown = S1
        asyncio.run(other.refresh(max_age=0))
        self.assertIsNone(other.user_pane())

    def test_a_refresh_keeps_a_tab_that_was_just_made(self):
        fake = FakeRex()
        b = self.bridge(fake)
        b.shown = S2
        pane = asyncio.run(b.new_terminal())
        asyncio.run(b.refresh(max_age=0))  # Rex's answer does not list the tab yet
        self.assertIn(pane, b.panes)
        self.assertTrue(asyncio.run(b.send_text(pane, "x")))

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

"""Sessions that Claude Desktop hosts (desktop.py): which rows are Desktop's,
the link that opens one, and the focus screen's Enter, tag and wake-up for it."""
import asyncio
import datetime as dt
import io
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import asks, desktop, sessions, store, system  # noqa: E402
from claude_focus import pending as pend  # noqa: E402
from claude_focus import queue as q  # noqa: E402
from claude_focus.screen import OTHER  # noqa: E402

STAMP = 1790915096936
LOCAL = "local_b971f8e6-4050-4e6d-8ca4-19ecd728959d"


def row(sid="a", pid=1, status="idle", host=LOCAL, **more):
    """A session row as list_sessions returns it; host: Desktop's id of it, or None for a terminal session."""
    r = {"sessionId": sid, "key": sid, "name": f"notes-{sid}", "pid": pid, "cwd": "/home/ana/notes",
         "status": status, "statusSince": STAMP, "kind": "interactive", "entrypoint": "cli"}
    if host:
        r.update(entrypoint="claude-desktop", hostSessionId=host)
    r.update(more)
    return r


def scratch_store(test):
    d = tempfile.mkdtemp()
    names = {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
             "LOG": os.path.join(d, "focus.log"), "PRIORITIES": os.path.join(d, "p.md")}
    for name, value in names.items():
        p = mock.patch.object(store, name, value)
        p.start()
        test.addCleanup(p.stop)
    return d


class RowTest(unittest.TestCase):
    def test_a_desktop_row_names_its_session_there(self):
        self.assertTrue(desktop.hosted(row()))
        self.assertEqual(desktop.session_id(row()), LOCAL)

    def test_a_terminal_row_is_not_desktops(self):
        self.assertFalse(desktop.hosted(row(host=None)))
        self.assertIsNone(desktop.session_id(row(host=None)))
        self.assertIsNone(desktop.session_id(row(host=None, hostSessionId=LOCAL)))  # another host's id
        self.assertIsNone(desktop.session_id(None))

    def test_an_id_that_desktops_link_handler_refuses_is_no_id(self):
        for bad in ("", "b971f8e6", "local_", "local_a b", "local_a&x=1", "local_" + "a" * 65, 7, None):
            self.assertIsNone(desktop.session_id(row(host=None, entrypoint="claude-desktop", hostSessionId=bad)), bad)


class LinkTest(unittest.TestCase):
    def test_the_link_to_a_session(self):
        self.assertEqual(desktop.link(LOCAL), "claude://code/continue?session=" + LOCAL)

    def test_the_link_to_a_new_session(self):
        self.assertEqual(desktop.new_session_link(), "claude://code/new")
        self.assertEqual(desktop.new_session_link("/home/ana/my notes", "Sort the inbox & reply"),
                         "claude://code/new?folder=%2Fhome%2Fana%2Fmy+notes&q=Sort+the+inbox+%26+reply")

    def test_go_opens_the_link(self):
        with mock.patch.object(desktop, "open_link", return_value=(True, "")) as opened:
            self.assertEqual(desktop.go(LOCAL), (True, ""))
        opened.assert_called_once_with("claude://code/continue?session=" + LOCAL)

    def test_go_never_opens_a_link_for_another_kind_of_id(self):
        with mock.patch.object(desktop, "open_link") as opened:
            for bad in (None, "", "b971f8e6", "local_x&q=rm"):
                ok, why = desktop.go(bad)
                self.assertFalse(ok)
                self.assertIn("no id", why)
        opened.assert_not_called()

    def test_macos_hands_the_link_to_open(self):
        done = mock.Mock(returncode=0, stderr="")
        with mock.patch.object(system, "WINDOWS", False), mock.patch.object(desktop.sys, "platform", "darwin"), \
                mock.patch.object(desktop.subprocess, "run", return_value=done) as run:
            self.assertEqual(desktop.open_link("claude://code/new"), (True, ""))
        self.assertEqual(run.call_args[0][0], ["open", "claude://code/new"])

    def test_windows_hands_the_link_to_the_shell(self):
        with mock.patch.object(system, "WINDOWS", True), \
                mock.patch.object(desktop.os, "startfile", create=True) as startfile:
            self.assertEqual(desktop.open_link("claude://code/new"), (True, ""))
        startfile.assert_called_once_with("claude://code/new")

    def test_a_link_that_does_not_open_says_why(self):
        failed = mock.Mock(returncode=1, stderr="LSOpenURLsWithRole() failed\nNo application knows how to open URL\n")
        with mock.patch.object(system, "WINDOWS", False), \
                mock.patch.object(desktop.subprocess, "run", return_value=failed):
            self.assertEqual(desktop.open_link("claude://code/new"), (False, "No application knows how to open URL"))
        with mock.patch.object(system, "WINDOWS", True), \
                mock.patch.object(desktop.os, "startfile", create=True, side_effect=OSError("no app")):
            ok, why = desktop.open_link("claude://code/new")
        self.assertFalse(ok)
        self.assertIn("no app", why)


class RegistryTest(unittest.TestCase):
    """~/.claude/sessions with a session in Desktop and the process that Desktop keeps ready."""

    def setUp(self):
        d = tempfile.mkdtemp()
        p = mock.patch.object(sessions, "SESSIONS_DIR", d)
        p.start()
        self.addCleanup(p.stop)
        self.dir = d

    def put(self, pid, **fields):
        base = {"pid": pid, "sessionId": f"s{pid}", "cwd": "/home/ana", "status": "idle", "kind": "interactive",
                "entrypoint": "claude-desktop", "name": "ana-2d", "statusUpdatedAt": STAMP}
        with open(os.path.join(self.dir, f"{pid}.json"), "w", encoding="utf-8") as f:
            json.dump(dict(base, **fields), f)

    def test_the_process_that_desktop_keeps_ready_is_no_session(self):
        self.put(os.getpid())                            # ready for the next session: Desktop gave it no id
        self.put(os.getppid(), hostSessionId=LOCAL, name="Sort the inbox")
        rows = sessions.list_sessions()
        self.assertEqual([r["name"] for r in rows], ["Sort the inbox"])
        self.assertEqual(desktop.session_id(rows[0]), LOCAL)

    def test_desktop_runs_while_it_hosts_a_process(self):
        self.assertFalse(desktop.running())
        self.put(os.getpid(), entrypoint="cli")
        self.assertFalse(desktop.running())
        self.put(os.getppid())                           # the ready process alone: Desktop is open
        self.assertTrue(desktop.running())


class BridgeTest(unittest.TestCase):
    def test_no_panes_and_nothing_typed(self):
        b = desktop.Bridge()
        self.assertEqual((b.name, b.label), ("desktop", "Claude Desktop"))
        self.assertFalse(b.profiles or b.restores or b.hotkeys or b.sidebar)
        self.assertIsNone(b.pane_of(row()))
        self.assertIsNone(b.user_pane())
        run = asyncio.run
        self.assertEqual(run(b.pane_info()), [])
        self.assertEqual(run(b.send_prompt(None, "hello")), (False, desktop.NO_TYPING))
        self.assertEqual(run(b.prompt_state(None)), OTHER)
        self.assertEqual(run(b.screen_text(None)), "")
        self.assertFalse(run(b.go(None)))
        self.assertTrue(run(b.has_focus(b.own_pane())))  # the focus screen's own window


class TerminalBridge:
    """A terminal with one pane, for the session "t"."""
    name, label = "herdr", "herdr"
    profiles = restores = hotkeys = sidebar = False

    def __init__(self):
        self.opened, self.went = [], []

    def pane_of(self, s):
        return "w1:p1" if s["sessionId"] == "t" else None

    def user_pane(self):
        return None

    async def open_window(self, command):
        self.opened.append(command)

    async def go(self, pane, zoom=True):
        self.went.append(pane)
        return True


class FocusScreenTest(unittest.TestCase):
    def setUp(self):
        scratch_store(self)
        self.app = appmod.App(TerminalBridge(), passive=True)
        self.app.cfg["return_after_answer"] = False
        self.go = mock.patch.object(desktop, "go", return_value=(True, ""))
        self.went = self.go.start()
        self.addCleanup(self.go.stop)

    def show(self, *rows):
        """Put the sessions into the queue as a poll would: unscored ones, long idle, need the user."""
        self.app.sessions = list(rows)
        self.app.view = q.classify(self.app.sessions, store.load_state(), dt.datetime.now(), self.app.cfg)
        self.app.view["terminals"] = []

    def test_enter_opens_the_session_in_desktop(self):
        self.show(row("d"))
        asyncio.run(self.app.go_selected())
        self.went.assert_called_once_with(LOCAL)
        self.assertEqual((self.app.bridge.opened, self.app.bridge.went), ([], []))
        self.assertEqual(self.app.msg, "")

    def test_going_there_counts_as_seeing_it(self):
        self.show(row("d"))
        asyncio.run(self.app.go_selected())
        self.assertGreater(store.load_state()["seen"]["d"], STAMP)

    def test_going_there_ends_the_task_to_read_its_answer(self):
        store.update_state(lambda st: st.setdefault("pending", {}).__setitem__(
            "d", {"until": STAMP * 2, "needs": "Read its answer to your message", "needs_auto": True}))
        self.show(row("d"))
        self.assertEqual([i["s"]["sessionId"] for i in self.app.view["todo"]], ["d"])
        asyncio.run(self.app.go_selected())
        self.assertTrue(store.load_state()["pending"]["d"]["needs_done"])

    def test_a_link_that_does_not_open_is_said_and_nothing_counts_as_seen(self):
        self.went.return_value = (False, "No application knows how to open URL")
        self.show(row("d"))
        asyncio.run(self.app.go_selected())
        self.assertIn("Claude Desktop did not open it (No application knows how to open URL)", self.app.msg)
        self.assertNotIn("d", store.load_state().get("seen", {}))

    def test_a_session_in_a_pane_goes_to_its_pane(self):
        self.show(row("t", host=None))
        asyncio.run(self.app.go_selected())
        self.assertEqual(self.app.bridge.went, ["w1:p1"])
        self.went.assert_not_called()

    def test_a_desktop_session_without_a_usable_id_has_no_pane(self):
        self.show(row("d", host=None, entrypoint="claude-desktop", hostSessionId="local_a b"))
        asyncio.run(self.app.go_selected())
        self.went.assert_not_called()
        self.assertIn("no herdr pane", self.app.msg)

    def test_the_row_says_desktop_not_no_pane(self):
        self.show(row("d"), row("x", pid=2, host=None))
        tags = {i["s"]["sessionId"]: " ".join(self.app._row_parts("need", i)[3]) for i in self.app.view["need"]}
        self.assertIn("desktop", tags["d"])
        self.assertNotIn("no pane", tags["d"])
        self.assertIn("no pane", tags["x"])

    def test_where_each_session_runs(self):
        self.assertEqual(self.app.host_of(row("d")), ("desktop", LOCAL))
        self.assertEqual(self.app.host_of(row("t", host=None)), ("terminal", None))
        self.assertEqual(self.app.host_of(row("b", host=None, jobId="71600eb0")), ("background", None))
        self.assertEqual(self.app.host_of(row("x", host=None)), ("none", None))
        self.assertEqual(self.app.host_of(row("z", asleep={"at": STAMP})), ("asleep", None))

    def test_a_wake_up_is_not_typed_and_shows_in_need_you(self):
        s = row("d")
        self.show(s)
        asyncio.run(self.app.fire(s, {"until": STAMP, "note": "the reply"}, "time"))
        woke = store.load_state()["sessions"]["d"]["woke"]
        self.assertEqual((woke["delivered"], woke["why_not"]), (False, desktop.NO_TYPING))
        self.show(s)
        self.assertEqual(self.app.view["need"][0]["woke"]["why_not"], desktop.NO_TYPING)

    def test_it_is_not_closed_from_the_queue(self):
        self.show(row("d"))
        asyncio.run(self.app.ask_close(self.app.view["need"][0]))
        self.assertIn("it runs in Claude Desktop; archive it there", self.app.msg)


def beat(sid, age_s=1, **more):
    """A heartbeat of the claude-focus mod in session sid, age_s seconds old."""
    os.makedirs(desktop.mod_dir(), exist_ok=True)
    with open(os.path.join(desktop.mod_dir(), f"{sid}.json"), "w", encoding="utf-8") as f:
        json.dump(dict({"session": sid, "at": int((time.time() - age_s) * 1000), "surface": "desktop"}, **more), f)


def inbox(sid):
    try:
        with open(desktop.inbox_path(sid), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


class ModTest(unittest.TestCase):
    """The mailbox of the claude-focus mod (desktop.send)."""

    def setUp(self):
        scratch_store(self)

    def test_the_mod_runs_while_its_heartbeat_is_fresh(self):
        self.assertFalse(desktop.mod_alive("d"))
        beat("d")
        self.assertTrue(desktop.mod_alive("d"))
        beat("d", age_s=desktop.MOD_FRESH + 1)
        self.assertFalse(desktop.mod_alive("d"))
        beat("d", session="other")
        self.assertFalse(desktop.mod_alive("d"))
        for bad in (None, "", "..", "a/b", "a\\b", "x" * 65):
            self.assertFalse(desktop.mod_alive(bad), bad)

    def test_without_the_mod_nothing_is_written(self):
        self.assertEqual(desktop.send("d", "hello"), (False, desktop.NO_TYPING))
        self.assertIsNone(inbox("d"))

    def test_a_message_goes_into_the_inbox_once(self):
        beat("d")
        self.assertEqual(desktop.send("d", "[claude-focus wake-up] go on"), (True, ""))
        self.assertEqual(inbox("d"), "[claude-focus wake-up] go on")
        ok, why = desktop.send("d", "a second one")
        self.assertFalse(ok)
        self.assertIn("not taken the last message", why)
        self.assertEqual(inbox("d"), "[claude-focus wake-up] go on")
        self.assertEqual(sorted(os.listdir(os.path.dirname(desktop.inbox_path("d")))), ["d.txt"])

    def test_an_emptied_message_counts_as_taken(self):
        # Where the mod cannot move the file away, it reads it and empties it.
        beat("d")
        desktop.send("d", "first")
        open(desktop.inbox_path("d"), "w").close()
        self.assertEqual(desktop.send("d", "second"), (True, ""))
        self.assertEqual(inbox("d"), "second")

    def test_a_half_written_heartbeat_is_read_again(self):
        beat("d")
        good = open(os.path.join(desktop.mod_dir(), "d.json")).read()
        reads = iter([good[:10], good])
        real_load = json.load
        with mock.patch.object(desktop.json, "load", side_effect=lambda f: real_load(io.StringIO(next(reads)))):
            self.assertTrue(desktop.mod_alive("d"))

    def test_old_files_of_the_mod_are_removed(self):
        beat("old")
        beat("new")
        inbox_dir = os.path.dirname(desktop.inbox_path("x"))
        os.makedirs(inbox_dir)
        for name, text in (("old.taken", "x"), ("empty.txt", ""), ("waiting.txt", "a message")):
            with open(os.path.join(inbox_dir, name), "w") as f:
                f.write(text)
        day_ago = time.time() - 25 * 3600
        for path in (os.path.join(desktop.mod_dir(), "old.json"), os.path.join(inbox_dir, "old.taken"),
                     os.path.join(inbox_dir, "empty.txt"), os.path.join(inbox_dir, "waiting.txt")):
            os.utime(path, (day_ago, day_ago))
        self.assertEqual(desktop.prune(), 3)
        self.assertEqual(sorted(os.listdir(desktop.mod_dir())), ["inbox", "new.json"])
        self.assertEqual(os.listdir(inbox_dir), ["waiting.txt"])  # a message not taken stays


class ModWakeTest(unittest.TestCase):
    """Wake-ups and queued questions reach a session in Claude Desktop through the mod."""

    def setUp(self):
        scratch_store(self)
        self.app = appmod.App(desktop.Bridge(), passive=True)
        self.s = row("d")
        self.app.sessions = [self.s]
        p = mock.patch.object(desktop, "go", return_value=(True, ""))
        p.start()
        self.addCleanup(p.stop)

    def test_a_wake_up_is_sent_through_the_mod(self):
        beat("d")
        asyncio.run(self.app.fire(self.s, {"until": STAMP, "note": "the reply"}, "time"))
        self.assertTrue(store.load_state()["sessions"]["d"]["woke"]["delivered"])
        self.assertTrue(inbox("d").startswith(pend.WAKE_PREFIX))

    def test_not_while_a_dialog_is_open(self):
        beat("d")
        s = row("d", status="waiting")
        asyncio.run(self.app.fire(s, {"until": STAMP, "note": "the reply"}, "time"))
        woke = store.load_state()["sessions"]["d"]["woke"]
        # A Windows test, 2026-11-25: the reason said that the mod does not run there, while it did
        self.assertEqual((woke["delivered"], woke["why_not"]), (False, "the session waits on a question"))
        self.assertIsNone(inbox("d"))

    def test_a_late_wake_up_goes_once_the_mod_runs(self):
        woke = {"at": STAMP + 60000, "reason": "the time came", "delivered": False, "stamp": STAMP,
                "why_not": desktop.NO_TYPING}
        store.update_state(lambda st: st["sessions"].__setitem__("d", {"woke": woke}))
        asyncio.run(self.app.retry_wakeups(store.load_state()))
        self.assertIsNone(inbox("d"))                     # no mod yet: it waits
        beat("d")
        asyncio.run(self.app.retry_wakeups(store.load_state()))
        self.assertTrue(inbox("d").startswith(pend.WAKE_PREFIX))
        self.assertTrue(store.load_state()["sessions"]["d"]["woke"]["delivered"])

    def test_a_queued_question_is_passed_on_after_enter(self):
        rec = {"id": "q7", "at": STAMP, "pid": 1, "questions": [{"question": "Which plan?"}]}
        store.update_state(lambda st: st.setdefault("asks", {}).__setitem__("d", rec))
        beat("d")
        self.app.view = q.classify(self.app.sessions, store.load_state(), dt.datetime.now(), self.app.cfg)
        self.app.view["terminals"] = []
        asyncio.run(self.app.go_selected())
        self.assertTrue(inbox("d").startswith(asks.PREFIX))
        self.assertNotIn("d", store.load_state().get("asks") or {})


class SelectTest(unittest.TestCase):
    def setUp(self):
        scratch_store(self)
        self.app = appmod.App(desktop.Bridge(), passive=True)
        rows = [row("8eee6b5d-e2a6-4337", name="inbox"), row("8eee6b5d-ffff-0000", pid=2, name="report"),
                row("c83afe48-6fc4-4699", pid=3, name="inbox")]
        self.app.sessions = rows
        self.app.view = q.classify(rows, store.load_state(), dt.datetime.now(), self.app.cfg)
        self.app.view["terminals"] = []

    def test_by_id_its_start_or_name(self):
        for ref, key in (("c83afe48-6fc4-4699", "c83afe48-6fc4-4699"), ("c83afe", "c83afe48-6fc4-4699"),
                         ("8eee6b5d-f", "8eee6b5d-ffff-0000"), ("report", "8eee6b5d-ffff-0000")):
            self.app.sel = None
            self.assertIsNone(self.app.select(ref), ref)
            self.assertEqual(self.app.sel, key)

    def test_not_by_a_short_start_an_unknown_or_a_shared_name(self):
        self.assertIn("no session 'c83a'", self.app.select("c83a"))
        self.assertIn("no session 'nobody'", self.app.select("nobody"))
        self.assertIn("2 sessions match '8eee6b5d'", self.app.select("8eee6b5d"))
        self.assertIn("2 sessions match 'inbox'", self.app.select("inbox"))
        self.assertIsNone(self.app.sel)


if __name__ == "__main__":
    unittest.main()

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

    def test_a_wake_up_that_ended_with_an_api_error_is_sent_again_through_the_mod(self):
        # wakefail: the wake-up went, its turn ended with an API error before the
        # model ran, and its pause is over. In Claude Desktop it goes again through the mod.
        now = int(time.time() * 1000)
        woke = {"at": STAMP - 60000, "reason": "the time came", "delivered": True, "stamp": STAMP - 60000,
                "message": pend.WAKE_PREFIX + " The time you set has come.", "sent_at": STAMP - 50000,
                "checked": STAMP, "settled": False,
                "failed": {"tries": 1, "first": STAMP - 40000, "error": "Overloaded", "kind": "server",
                           "next": now - 1000, "stamp": STAMP, "gave_up": False}}
        store.update_state(lambda st: st["sessions"].__setitem__("d", {"woke": woke}))
        asyncio.run(self.app.wake_failures(store.load_state()))
        self.assertIsNone(inbox("d"))                     # no mod: nothing to send it through
        beat("d")
        asyncio.run(self.app.wake_failures(store.load_state()))
        self.assertTrue(inbox("d").startswith(pend.WAKE_PREFIX + " (Sent again, try 2"))
        self.assertEqual(store.load_state()["sessions"]["d"]["woke"]["failed"]["tries"], 2)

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

    def test_a_desktop_session_that_needs_nothing_is_found_too(self):
        # It is in no section of the list (queue.free_or_hidden), but go names it.
        quiet = row("9a9a9a9a-0000-1111", pid=4, name="quiet")
        stamp = quiet["statusSince"]
        store.update_state(lambda st: st.setdefault("sessions", {}).__setitem__(
            quiet["key"], {"score": {"priority": 3, "kind": "nothing", "ask": "", "scored_for": stamp}}))
        self.app.sessions = self.app.sessions + [quiet]
        self.app.view = q.classify(self.app.sessions, store.load_state(), dt.datetime.now(), self.app.cfg)
        self.app.view["terminals"] = []
        self.assertEqual([i["s"]["name"] for i in self.app.view["hidden"]], ["quiet"])
        self.assertIsNone(self.app.select("quiet"))
        sec, item = self.app.selected()
        self.assertEqual((sec, item["s"]["name"]), ("free", "quiet"))

    def test_not_by_a_short_start_an_unknown_or_a_shared_name(self):
        self.assertIn("no session 'c83a'", self.app.select("c83a"))
        self.assertIn("no session 'nobody'", self.app.select("nobody"))
        self.assertIn("2 sessions match '8eee6b5d'", self.app.select("8eee6b5d"))
        self.assertIn("2 sessions match 'inbox'", self.app.select("inbox"))
        self.assertIsNone(self.app.sel)


class PaneBridge(TerminalBridge):
    """A terminal whose pane "w1:p1" (session "t") is at an empty prompt and takes what is typed."""

    def __init__(self):
        super().__init__()
        self.typed, self.user = [], None

    def user_pane(self):
        return self.user

    async def prompt_state(self, pane):
        from claude_focus.screen import EMPTY
        return EMPTY

    async def send_prompt(self, pane, text):
        self.typed.append(text)
        return True, ""


class DialogWakeTest(unittest.TestCase):
    """A wake-up that an open dialog held back goes, once, when the turn that
    answering the dialog started has ended (App.retry_wakeups)."""

    def setUp(self):
        scratch_store(self)
        self.app = appmod.App(desktop.Bridge(), passive=True)
        beat("d")

    def fire_in_dialog(self, app=None, sid="d"):
        app = app or self.app
        s = row(sid, status="waiting", host=None if sid == "t" else LOCAL)
        app.sessions = [s]
        asyncio.run(app.fire(s, {"until": STAMP, "note": "the reply"}, "time"))
        return store.load_state()["sessions"][sid]["woke"]

    def later(self, status="idle", since=STAMP + 60000, app=None, sid="d"):
        """The dialog was answered: the session works, then is at its prompt, in a new state."""
        app = app or self.app
        app.sessions = [row(sid, status=status, statusSince=since, host=None if sid == "t" else LOCAL)]
        asyncio.run(app.retry_wakeups(store.load_state()))

    def woke(self, sid="d"):
        return store.load_state()["sessions"].get(sid, {}).get("woke")

    def test_it_is_marked_when_a_dialog_holds_it_back(self):
        woke = self.fire_in_dialog()
        self.assertEqual((woke["delivered"], woke.get("blocked_by_dialog")), (False, True))
        self.assertIsNone(inbox("d"))

    def test_it_goes_once_after_the_turn_that_the_answer_started(self):
        self.fire_in_dialog()
        self.later(status="busy")
        self.assertIsNone(inbox("d"))  # not while the turn runs
        self.later()
        self.assertTrue(inbox("d").startswith(pend.WAKE_PREFIX))
        self.assertIn("This wake-up is late", inbox("d"))
        self.assertTrue(self.woke()["delivered"])
        os.remove(desktop.inbox_path("d"))
        self.later(since=STAMP + 120000)
        self.assertIsNone(inbox("d"))  # once

    def test_a_newer_wait_drops_it(self):
        woke = self.fire_in_dialog()
        store.update_state(lambda st: st.setdefault("pending", {}).__setitem__(
            "d", {"pid": 1, "until": STAMP * 2, "set_at": woke["at"] + 1000}))
        self.later()
        self.assertIsNone(inbox("d"))
        self.assertIsNone(self.woke())

    def test_done_drops_it(self):
        self.fire_in_dialog()
        store.update_state(lambda st: st["sessions"]["d"].__setitem__("dismissed_stamp", STAMP + 60000))
        self.later()
        self.assertIsNone(inbox("d"))
        self.assertIsNone(self.woke())

    def test_after_a_day_it_is_dropped(self):
        self.fire_in_dialog()
        day_ago = int((time.time() - appmod.BLOCKED_KEEP_H * 3600 - 60) * 1000)
        store.update_state(lambda st: st["sessions"]["d"]["woke"].__setitem__("at", day_ago))
        self.later()
        self.assertIsNone(inbox("d"))
        self.assertIsNone(self.woke())

    def test_a_wake_up_that_no_dialog_held_back_stays_with_its_state(self):
        s = row("d", status="busy")
        self.app.sessions = [s]
        asyncio.run(self.app.fire(s, {"until": STAMP, "note": "the reply"}, "time"))
        self.assertNotIn("blocked_by_dialog", self.woke())
        self.later()
        self.assertIsNone(inbox("d"))
        self.assertFalse(self.woke()["delivered"])

    def test_in_a_terminal_too_but_not_while_the_user_is_in_the_pane(self):
        bridge = PaneBridge()
        app = appmod.App(bridge, passive=True)
        self.assertTrue(self.fire_in_dialog(app, "t")["blocked_by_dialog"])
        self.assertEqual(bridge.typed, [])
        bridge.user = "w1:p1"
        self.later(app=app, sid="t")
        self.assertEqual(bridge.typed, [])  # they may type there: it waits, and is not dropped
        self.assertIsNotNone(self.woke("t"))
        bridge.user = None
        self.later(app=app, sid="t")
        self.assertEqual(len(bridge.typed), 1)
        self.assertTrue(bridge.typed[0].startswith(pend.WAKE_PREFIX))


class WakeLanguageTest(unittest.TestCase):
    """The reasons of a wake-up are kept in the user's language (config "language")."""

    def setUp(self):
        d = scratch_store(self)
        p = mock.patch.object(store, "CONFIG", os.path.join(d, "config.json"))
        p.start()
        self.addCleanup(p.stop)

    def fire(self, language):
        store._write(store.CONFIG, {"language": language})
        app = appmod.App(desktop.Bridge(), passive=True)
        s = row("d", status="waiting")
        app.sessions = [s]
        asyncio.run(app.fire(s, {"until": STAMP, "note": "x"}, "time"))
        return store.load_state()["sessions"]["d"]["woke"]

    def test_slovenian(self):
        woke = self.fire("sl")
        self.assertEqual((woke["reason"], woke["why_not"]), ("prišel je čas", "seja čaka na odgovor na vprašanje"))
        self.assertTrue(woke["message"].startswith("[claude-focus wake-up] Nastavljeni čas je tu"))

    def test_english(self):
        woke = self.fire("en")
        self.assertEqual((woke["reason"], woke["why_not"]), ("the time came", "the session waits on a question"))


class DesktopRecordsTest(unittest.TestCase):
    """Claude Desktop's own session records: when each session was last in front (desktop.focused_at)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        p = mock.patch.object(desktop, "app_folders", return_value=[self.dir])
        p.start()
        self.addCleanup(p.stop)
        desktop._records.clear()
        self.addCleanup(desktop._records.clear)

    def write(self, account, org, local, record):
        folder = os.path.join(self.dir, "claude-code-sessions", account, org)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{local}.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(record if isinstance(record, str) else json.dumps(record))
        return path

    def test_every_account_and_org(self):
        self.write("acc1", "org1", "local_a", {"sessionId": "local_a", "lastFocusedAt": 1000})
        self.write("acc2", "org9", "local_b", {"sessionId": "local_b", "lastFocusedAt": 2000, "cwd": "/w"})
        self.assertEqual(desktop.focused_at(), {"local_a": 1000, "local_b": 2000})

    def test_a_bad_record_is_left_out(self):
        self.write("a", "o", "local_ok", {"sessionId": "local_ok", "lastFocusedAt": 5})
        self.write("a", "o", "local_half", '{"sessionId": "local_half", "lastFoc')
        self.write("a", "o", "local_never", {"sessionId": "local_never", "lastFocusedAt": None})
        self.write("a", "o", "local_bool", {"sessionId": "local_bool", "lastFocusedAt": True})
        self.write("a", "o", "local_list", "[1, 2]")
        self.write("a", "o", "local_id", {"sessionId": "not a local id", "lastFocusedAt": 7})
        self.assertEqual(desktop.focused_at(), {"local_ok": 5})

    def test_the_title_its_sidebar_shows(self):
        self.write("a", "o", "local_t", {"sessionId": "local_t", "title": "  Late  check-out\n", "lastFocusedAt": None})
        self.write("a", "o", "local_u", {"sessionId": "local_u", "title": "", "lastFocusedAt": 5})
        self.write("a", "o", "local_n", {"sessionId": "local_n", "title": 7})
        self.assertEqual(desktop.titles(), {"local_t": "Late check-out"})
        self.assertEqual(desktop.focused_at(), {"local_u": 5})  # a title without a focus time counts for titles only
        self.assertEqual(desktop.sidebar_name("local_t", "/w/front-desk"), "Late check-out")
        self.assertEqual(desktop.sidebar_name("local_u", "/w/front-desk"), "front-desk")

    def test_a_record_is_read_again_only_when_it_changed(self):
        path = self.write("a", "o", "local_a", {"sessionId": "local_a", "lastFocusedAt": 1000})
        real = desktop._read_record
        with mock.patch.object(desktop, "_read_record", side_effect=real) as read:
            desktop.focused_at()
            desktop.focused_at()
            self.assertEqual(read.call_count, 1)
            self.write("a", "o", "local_a", {"sessionId": "local_a", "lastFocusedAt": 3000})
            st = os.stat(path)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
            self.assertEqual(desktop.focused_at(), {"local_a": 3000})
            self.assertEqual(read.call_count, 2)
        os.remove(path)
        self.assertEqual(desktop.focused_at(), {})
        self.assertEqual(desktop._records, {})

    real_folders = staticmethod(desktop.app_folders)  # setUp replaces it

    def real(self):
        """The real folders: without the tests' scratch folder (_env)."""
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_FOCUS_DESKTOP_DATA"}
        with mock.patch.dict(os.environ, env, clear=True):
            return type(self).real_folders()

    def test_where_the_app_keeps_them_on_windows(self):
        # The Store (MSIX) app's folder, and an installer's app's folder.
        local, roaming = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.makedirs(os.path.join(local, "Claude-Data", "claude_pzs8sxrjxfjjc"))
        with mock.patch.object(system, "WINDOWS", True), \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": local, "APPDATA": roaming}):
            self.assertEqual(self.real(),
                             [os.path.join(local, "Claude-Data", "claude_pzs8sxrjxfjjc"), os.path.join(roaming, "Claude")])

    def test_where_the_app_keeps_them_on_a_mac(self):
        with mock.patch.object(system, "WINDOWS", False), mock.patch.object(desktop.sys, "platform", "darwin"):
            self.assertEqual(self.real(), [os.path.expanduser("~/Library/Application Support/Claude")])
        with mock.patch.object(system, "WINDOWS", False), mock.patch.object(desktop.sys, "platform", "linux"):
            self.assertEqual(self.real(), [])


class DesktopSeenTest(unittest.TestCase):
    """Opening a session in Claude Desktop by hand counts as seeing it (App._note_seen, _answer_seen)."""

    def setUp(self):
        scratch_store(self)
        self.app = appmod.App(desktop.Bridge(), passive=True)
        self.focus = {}
        p = mock.patch.object(desktop, "focused_at", side_effect=lambda: dict(self.focus))
        p.start()
        self.addCleanup(p.stop)

    def test_the_apps_focus_time_is_written_as_seen(self):
        self.app.sessions = [row("d"), row("t", pid=2, host=None)]
        self.focus = {LOCAL: STAMP + 5000}
        self.app._note_seen()
        st = store.load_state()
        self.assertEqual(st["seen"]["d"], STAMP + 5000)
        self.assertIn("seen_since", st)
        self.assertNotIn("t", st["seen"])  # a terminal session: its keys count, not the app
        with mock.patch.object(store, "update_state") as write:
            self.app._note_seen()
            write.assert_not_called()  # nothing new: no write
        store.update_state(lambda st: st["seen"].__setitem__("d", STAMP + 9000))  # went there from the queue
        self.focus = {LOCAL: STAMP + 7000}
        self.app._note_seen()
        self.assertEqual(store.load_state()["seen"]["d"], STAMP + 9000)  # an older focus does not go back

    def test_read_its_answer_is_done_when_the_app_had_it_in_front_after_the_turn(self):
        p = {"pid": 1, "until": STAMP * 2, "needs": pend.READ_ANSWER, "needs_auto": True, "needs_done": False}
        store.update_state(lambda st: st.setdefault("pending", {}).__setitem__("d", dict(p)))
        s = row("d")
        # In front before the turn ended, then the user opened another session: not seen.
        self.focus = {LOCAL: STAMP - 1000, "local_other": STAMP - 500}
        self.app._answer_seen(s, "d", p)
        self.assertFalse(store.load_state()["pending"]["d"]["needs_done"])
        self.focus = {LOCAL: STAMP + 1000, "local_other": STAMP - 500}  # opened after it
        self.app._answer_seen(s, "d", p)
        self.assertTrue(store.load_state()["pending"]["d"]["needs_done"])

    def test_read_its_answer_is_done_while_the_app_shows_it(self):
        # The twin's test, 2026-11-30: the user watched the answer come in the session
        # the app showed, and the to-do stayed until they went elsewhere and back.
        p = {"pid": 1, "until": STAMP * 2, "needs": pend.READ_ANSWER, "needs_auto": True, "needs_done": False}
        store.update_state(lambda st: st.setdefault("pending", {}).__setitem__("d", dict(p)))
        self.focus = {LOCAL: STAMP - 1000, "local_other": STAMP - 5000}  # shown since before the turn ended
        self.app._answer_seen(row("d"), "d", p)
        self.assertTrue(store.load_state()["pending"]["d"]["needs_done"])

    def test_the_session_the_app_shows(self):
        self.focus = {"local_a": 1000, "local_b": 2000}
        self.assertEqual(desktop.front_session(), "local_b")
        self.focus = {}
        self.assertIsNone(desktop.front_session())


class DormantTest(unittest.TestCase):
    """Claude Desktop 18 starts a session's process only when it is opened or
    typed into. After the app or the computer started again its sessions did
    not run, and claude-focus dropped their waits and lost them from the queue
    (the twin's test, 2026-12-03). Now such a session stays as a row without a
    process (desktop.dormant_rows), keeps its wait, and its wake-up opens it."""

    def setUp(self):
        scratch_store(self)
        self.dir = tempfile.mkdtemp()
        p = mock.patch.object(desktop, "app_folders", return_value=[self.dir])
        p.start()
        self.addCleanup(p.stop)
        desktop._records.clear()
        self.addCleanup(desktop._records.clear)
        self.app = appmod.App(desktop.Bridge(), passive=True)
        sleep = mock.patch.object(appmod.asyncio, "sleep", mock.AsyncMock())
        sleep.start()
        self.addCleanup(sleep.stop)

    def log(self):
        with open(store.LOG, encoding="utf-8") as f:
            return f.read()

    def record(self, cli, local, title="", archived=False, cwd="C:/w/razno"):
        folder = os.path.join(self.dir, "claude-code-sessions", "acc", "org")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{local}.json"), "w", encoding="utf-8") as f:
            json.dump({"sessionId": local, "cliSessionId": cli, "title": title, "cwd": cwd,
                       "lastFocusedAt": STAMP, "isArchived": archived}, f)

    def test_the_rows_of_sessions_that_do_not_run(self):
        now = STAMP + 3600_000
        need = {"priority": 60, "kind": "decision", "ask": "Fiddler?", "scored_for": STAMP - 5, "scored_at": now - 1000}
        old = dict(need, scored_at=now - 9 * 86_400_000)
        nothing = dict(need, kind="nothing")
        self.record("waits-1", "local_w1", "Waits")
        self.record("needs-1", "local_n1", "Analiza vsebine diska")
        self.record("runs-1", "local_r1")
        self.record("arch-1", "local_a1", archived=True)
        self.record("old-1", "local_o1")
        self.record("free-1", "local_f1")
        self.record("done-1", "local_d1")
        store.update_state(lambda st: (
            st.setdefault("pending", {}).update({"waits-1": {"pid": None, "until": now, "set_at": STAMP},
                                                 "arch-1": {"pid": None, "until": now}}),
            st["sessions"].update({"needs-1": {"score": need}, "old-1": {"score": old}, "free-1": {"score": nothing},
                                   "done-1": {"score": need, "dismissed_stamp": STAMP - 5}})))
        rows = desktop.dormant_rows(store.load_state(), [row("runs-1")], now)
        by = {r["sessionId"]: r for r in rows}
        self.assertEqual(sorted(by), ["needs-1", "waits-1"])
        self.assertEqual((by["needs-1"]["name"], by["needs-1"]["hostSessionId"], by["needs-1"]["statusSince"]),
                         ("Analiza vsebine diska", "local_n1", STAMP - 5))  # its score still applies
        self.assertTrue(by["waits-1"]["dormant"] and by["waits-1"]["pid"] is None)
        self.assertEqual(by["waits-1"]["name"], "Waits")
        # In the queue: the one that needs the user under NEED YOU, the waiting one under PENDING.
        state = store.load_state()
        v = q.classify(rows, state, dt.datetime.fromtimestamp(now / 1000), self.app.cfg)
        self.assertEqual([i["s"]["sessionId"] for i in v["need"]], ["needs-1"])
        self.assertEqual([i["s"]["sessionId"] for i in v["pending"]], ["waits-1"])

    def test_its_wait_and_question_are_kept(self):
        self.record("d", LOCAL, "notes")
        store.update_state(lambda st: (
            st.setdefault("pending", {}).__setitem__("d", {"pid": 4242, "until": STAMP * 2, "note": "perm"}),
            st.setdefault("asks", {}).__setitem__("d", {"id": "q1", "pid": 4242, "questions": [{"question": "X?"}]})))
        self.app.sessions = desktop.dormant_rows(store.load_state(), [])
        with mock.patch.object(appmod, "_pid_alive", return_value=False):
            asyncio.run(self.app.pending_tick(store.load_state()))
        st = store.load_state()
        self.assertEqual((st["pending"]["d"]["pid"], st["asks"]["d"]["pid"]), (None, None))  # the next process takes them
        self.assertIn("kept: it does not run in Claude Desktop", self.log())
        # The process that runs it next has the wait.
        self.app.sessions = [row("d", pid=777)]
        with mock.patch.object(appmod, "_pid_alive", return_value=False):
            asyncio.run(self.app.pending_tick(store.load_state()))
        self.assertIn("d", store.load_state()["pending"])

    def wake(self, alive_after=1, app_open=True, front="local_other"):
        self.record("d", LOCAL, "notes")
        s = desktop.dormant_rows(store.load_state() | {"pending": {"d": {"until": 1}}}, [])[0]
        calls = {"n": 0}

        def alive(sid, now_ms=None):
            calls["n"] += 1
            if calls["n"] >= alive_after:
                beat("d")
                return True
            return False
        with mock.patch.object(desktop, "go", return_value=(True, "")) as go, \
                mock.patch.object(desktop, "app_open", return_value=app_open), \
                mock.patch.object(desktop, "front_session", return_value=front), \
                mock.patch.object(desktop, "mod_alive", side_effect=alive):
            asyncio.run(self.app._wake_dormant(s, {"until": STAMP, "note": "perm"}, "time"))
        return go, store.load_state()["sessions"]["d"]["woke"]

    def test_its_wake_up_opens_it_and_goes_back(self):
        go, woke = self.wake(alive_after=3)
        self.assertEqual([c.args[0] for c in go.call_args_list], [LOCAL, "local_other"])  # opened, then back
        self.assertTrue(woke["delivered"] and woke["dormant"])
        self.assertTrue(inbox("d").startswith(pend.WAKE_PREFIX))
        self.assertIn("so it was opened; message sent; the session that was in front is open again", self.log())

    def test_with_the_app_closed_it_stays_on_the_woken_session(self):
        go, woke = self.wake(app_open=False)
        self.assertEqual([c.args[0] for c in go.call_args_list], [LOCAL])

    def test_a_session_that_does_not_start_shows_its_wake_up_as_not_sent(self):
        go, woke = self.wake(alive_after=10_000)
        self.assertFalse(woke["delivered"])
        self.assertIn("did not start in Claude Desktop", woke["why_not"])
        self.assertIsNone(inbox("d"))
        # Once it runs (the user opened it), the late wake-up goes.
        beat("d")
        self.app.sessions = [row("d", statusSince=STAMP + 999_999)]
        asyncio.run(self.app.retry_wakeups(store.load_state()))
        self.assertTrue(inbox("d").startswith(pend.WAKE_PREFIX))
        self.assertTrue(store.load_state()["sessions"]["d"]["woke"]["delivered"])

    def test_fire_takes_the_wait_and_wakes_it_in_the_background(self):
        self.record("d", LOCAL, "notes")
        store.update_state(lambda st: st.setdefault("pending", {}).__setitem__("d", {"pid": None, "until": 1}))
        s = desktop.dormant_rows(store.load_state(), [])[0]
        with mock.patch.object(self.app, "_spawn") as spawn, \
                mock.patch.object(self.app, "_guard", side_effect=lambda name, coro: coro):
            asyncio.run(self.app.fire(s, {"until": 1, "note": "perm"}, "time"))
        spawn.assert_called_once()
        spawn.call_args.args[0].close()  # the coroutine that would run
        self.assertNotIn("d", store.load_state().get("pending") or {})  # no second wake-up on the next poll

    def test_a_question_goes_once_the_session_runs(self):
        self.record("d", LOCAL, "notes")
        rec = asks.put({"sessionId": "d", "pid": None, "name": "notes"}, [{"question": "Ena ali dva?", "options": []}])
        s = desktop.dormant_rows(store.load_state(), [])[0]
        with mock.patch.object(desktop, "go", return_value=(True, "")):
            asyncio.run(self.app.go_desktop(s, LOCAL, rec))
        self.assertIn("pass_on", store.load_state()["asks"]["d"])
        self.assertIsNone(inbox("d"))
        beat("d")
        self.app.sessions = [row("d")]
        self.app._pass_on_asks(store.load_state())
        self.assertIn("Ena ali dva?", inbox("d"))
        self.assertNotIn("d", store.load_state().get("asks") or {})


if __name__ == "__main__":
    unittest.main()

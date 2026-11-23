"""Sleeping sessions (sleep.py): a session that waits or needs nothing is
ended with /exit to free its memory and resumed in its pane when needed."""
import asyncio
import datetime as dt
import json
import os
import tempfile
import time
import unittest
import uuid
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import asks  # noqa: E402
from claude_focus import pending as pend  # noqa: E402
from claude_focus import queue as q  # noqa: E402
from claude_focus import sleep  # noqa: E402
from claude_focus import store  # noqa: E402

NOW = int(time.time() // 60 * 60_000)  # now, to the minute: the engine reads the clock too
MIN = 60_000
STAMP = NOW - 30 * MIN  # the turn ended half an hour ago
STARTED = NOW - 5 * 3600_000  # the process started five hours ago


def iso(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def entry(kind, ms, **extra):
    """A transcript line: its uuid comes right before its timestamp, as Claude Code writes them."""
    return dict({"type": kind, "uuid": str(uuid.uuid4()), "timestamp": iso(ms)}, **extra)


def tool_use(ms, name, inp, use_id="toolu_1"):
    return entry("assistant", ms, message={"content": [{"type": "tool_use", "id": use_id, "name": name,
                                                         "input": inp}]})


def tool_result(ms, use_id, text):
    return entry("user", ms, message={"content": [{"type": "tool_result", "tool_use_id": use_id, "content": text}]})


class TranscriptTest(unittest.TestCase):
    def awake(self, *entries, since=STARTED, now=NOW):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "t.jsonl")
        with open(path, "w") as f:
            for e in entries:
                f.write(json.dumps(e, separators=(",", ":")) + "\n")
        with mock.patch.object(sleep.sessions_mod, "transcript_path", return_value=path):
            return sleep.keeps_awake("/x", "s1", since, now)

    def test_a_plain_conversation_keeps_nothing_awake(self):
        self.assertIsNone(self.awake(entry("user", NOW - 40 * MIN, message={"content": "hi"}),
                                     entry("assistant", NOW - 39 * MIN, message={"content": [{"type": "text", "text": "ok"}]})))

    def test_a_recurring_cron_job_keeps_it_awake_until_deleted(self):
        made = tool_use(NOW - 2 * 3600_000, "CronCreate", {"cron": "*/5 * * * *", "prompt": "poll"})
        result = tool_result(NOW - 2 * 3600_000 + 500, "toolu_1", "Scheduled job 4f2a (every 5 minutes)")
        self.assertIn("cron job", self.awake(made, result))
        gone = tool_use(NOW - 3600_000, "CronDelete", {"id": "4f2a"}, use_id="toolu_2")
        self.assertIsNone(self.awake(made, result, gone))

    def test_a_cron_job_of_an_earlier_process_died_with_it(self):
        made = tool_use(STARTED - 3600_000, "CronCreate", {"cron": "*/5 * * * *", "prompt": "poll"})
        self.assertIsNone(self.awake(made))

    def test_a_one_time_cron_job_until_it_runs(self):
        fire = dt.datetime.fromtimestamp((NOW + 20 * MIN) / 1000)
        expr = f"{fire.minute} {fire.hour} {fire.day} {fire.month} *"
        made = tool_use(NOW - 10 * MIN, "CronCreate", {"cron": expr, "prompt": "say hi", "recurring": False})
        self.assertIn("one-time", self.awake(made))
        self.assertIsNone(self.awake(made, now=NOW + 30 * MIN))

    def test_a_loop_wakeup_in_the_future(self):
        wake = tool_use(NOW - 10 * MIN, "ScheduleWakeup", {"delaySeconds": 1800, "prompt": "/loop x"})
        self.assertIn("loops", self.awake(wake))
        self.assertIsNone(self.awake(wake, now=NOW + 30 * MIN))
        stop = tool_use(NOW - 5 * MIN, "ScheduleWakeup", {"stop": True}, use_id="toolu_2")
        self.assertIsNone(self.awake(wake, stop))

    def test_a_recent_conversation_with_another_session(self):
        to_session = tool_use(NOW - 3600_000, "SendMessage", {"to": "api-tests", "message": "done?"})
        self.assertIn("api-tests", self.awake(to_session))
        to_agent = tool_use(NOW - 3600_000, "SendMessage", {"to": "af2aec083d581830d", "message": "go on"})
        self.assertIsNone(self.awake(to_agent))  # an agent of its own: it ended (the status is idle)
        heard = entry("user", NOW - 3600_000, origin={"kind": "peer", "from": "uds:/tmp/cc-socks/40061.sock"},
                      message={"content": "Another Claude session sent a message: ..."})
        self.assertIn("another session", self.awake(heard))
        self.assertIsNone(self.awake(heard, now=NOW + sleep.PEER_HOURS * 3600_000))

    def test_last_turn_reads_model_and_effort(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "t.jsonl")
        lines = [entry("assistant", NOW - 3 * MIN, requestedModel="claude-fable-5-2", perTurnEffort="high",
                       message={"model": "claude-fable-5-2", "content": []}),
                 entry("assistant", NOW - 2 * MIN, isSidechain=True, message={"model": "claude-haiku-5-5"}),
                 entry("assistant", NOW - MIN, message={"model": "<synthetic>", "content": []})]
        with open(path, "w") as f:
            f.write("\n".join(json.dumps(e) for e in lines) + "\n")
        with mock.patch.object(sleep.sessions_mod, "transcript_path", return_value=path):
            self.assertEqual(sleep.last_turn("/x", "s1"), {"model": "claude-fable-5-2", "effort": "high"})


class PureTest(unittest.TestCase):
    def test_resume_line_keeps_the_flags_model_and_effort(self):
        rec = {"sessionId": "abc", "cwd": "/Users/a/My Project", "model": "claude-fable-5-2", "effort": "high",
               "flags": ["--dangerously-skip-permissions", "--model", "opus[1m]", "--effort", "low"]}
        self.assertEqual(sleep.resume_line(rec, "Wake up.\nNow"),
                         "cd '/Users/a/My Project' && claude --dangerously-skip-permissions "
                         "--model 'claude-fable-5-2[1m]' --effort high --resume abc 'Wake up. Now'")
        rec = {"sessionId": "abc", "cwd": "/x", "flags": [], "model": "claude-opus-5-5"}
        self.assertEqual(sleep.resume_line(rec), "cd /x && claude --model claude-opus-5-5 --resume abc")

    def test_an_asleep_session_is_a_row_until_it_runs_again(self):
        st = {"asleep": {"s1": {"name": "linkcheck", "cwd": "/x", "stamp": STAMP, "pane": "p1"}}}
        (row,) = sleep.rows(st, [])
        self.assertEqual((row["status"], row["pid"], row["statusSince"], row["key"]), ("idle", None, STAMP, "s1"))
        self.assertEqual(sleep.rows(st, [{"sessionId": "s1", "pid": 9}]), [])
        self.assertEqual(sleep.reserved_panes(st), {"p1"})

    def why(self, status="idle", idle_min=30, seen_min=None, keep=False, wake_in_min=None, user_in=False):
        s = {"sessionId": "s1", "key": "s1", "status": status, "statusSince": NOW - idle_min * MIN, "pid": 7}
        st = {"sessions": {"s1": {"keep_awake": keep}}, "seen": {}}
        if seen_min is not None:
            st["seen"]["s1"] = NOW - seen_min * MIN
        item = {"s": s}
        if wake_in_min is not None:
            item.update(wake=NOW + wake_in_min * MIN, pending={"until": NOW + wake_in_min * MIN})
        return sleep.why_awake(s, item, st, {"sleep_after_min": 10}, NOW, user_in=user_in)

    def test_why_a_session_stays_awake(self):
        self.assertIsNone(self.why())
        self.assertIn("background", self.why(status="shell"))
        self.assertIn("question", self.why(status="waiting"))
        self.assertEqual(self.why(idle_min=5), "not idle long enough")
        self.assertEqual(self.why(seen_min=3), "not idle long enough")  # the user was in its pane
        self.assertIn("Z", self.why(keep=True))
        self.assertIn("soon", self.why(wake_in_min=2))
        self.assertIsNone(self.why(wake_in_min=60))
        self.assertIn("pane", self.why(user_in=True))

    def test_waits_and_questions_of_an_asleep_session_stay_in_the_queue(self):
        st = {"sessions": {}, "pending": {"s1": {"pid": None, "until": NOW + 3600_000, "note": "the reply",
                                                 "armed_stamp": STAMP}},
              "asleep": {"s1": {"name": "linkcheck", "cwd": "/x", "stamp": STAMP}}}
        view = q.classify(sleep.rows(st, []), st, dt.datetime.fromtimestamp(NOW / 1000),
                          dict(store.DEFAULT_CONFIG))
        self.assertEqual([i["s"]["name"] for i in view["pending"]], ["linkcheck"])


class FakeBridge:
    label, profiles = "iTerm2", True

    def __init__(self):
        self.sent, self.typed, self.went, self.profiles_set = [], [], [], []
        self.panes = {"p1": "zsh"}
        self.opened = []

    async def pane_info(self):
        return [(sid, "ttys001", "Default", "/x", job) for sid, job in self.panes.items()]

    async def send_prompt(self, pane, text):
        self.sent.append((pane, text))
        return True, ""

    async def prompt_state(self, pane):
        return "empty"

    async def send_text(self, pane, text):
        self.typed.append((pane, text))
        return True

    async def new_terminal(self):
        self.panes["p9"] = "zsh"
        self.opened.append("p9")
        return "p9"

    async def go(self, pane, zoom=True):
        self.went.append(pane)
        return True

    async def set_profile(self, pane, name):
        self.profiles_set.append((pane, name))
        return True

    def user_pane(self):
        return None


class AppTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        names = {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
                 "LOG": os.path.join(d, "focus.log"), "PRIORITIES": os.path.join(d, "p.md")}
        for name, value in names.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.app = appmod.App(None)
        self.app.bridge = FakeBridge()
        self.app.cfg = dict(store.DEFAULT_CONFIG, sleep_after_min=10, auto_profiles=True)
        self.s = {"sessionId": "s1", "key": "s1", "name": "linkcheck", "pid": 4242, "cwd": "/x",
                  "status": "idle", "statusSince": STAMP, "startedAt": STARTED}
        self.app.live = [self.s]
        self.app.sessions = [self.s]
        self.app.bridge.pane_of = lambda s: "p1"
        self.app._user_in = lambda s: False
        for target, value in ((appmod.sessions_mod, {"status_of": mock.Mock(return_value=("idle", STAMP))}),
                              (appmod.restore, {"_proc_info": mock.Mock(return_value={
                                  4242: ("ttys001", "claude --dangerously-skip-permissions --continue")})}),
                              (appmod.sleeping, {"last_turn": mock.Mock(return_value={"model": "claude-opus-5-5",
                                                                                        "effort": "xhigh"}),
                                                 "keeps_awake": mock.Mock(return_value=None)})):
            p = mock.patch.multiple(target, **value)
            p.start()
            self.addCleanup(p.stop)

    def run_(self, coro):
        return asyncio.run(coro)

    def asleep_row(self):
        (row,) = sleep.rows(store.load_state(), [])
        return row

    def test_sleep_tick_ends_an_idle_waiting_session_and_keeps_its_wait(self):
        pend.set_pending(self.s, NOW + 3600_000, None, 5, "the reply")
        store.update_state(lambda st: st["pending"]["s1"].__setitem__("armed_stamp", STAMP))
        state = store.load_state()
        self.app.view = q.classify(self.app.sessions, state, dt.datetime.fromtimestamp(NOW / 1000), self.app.cfg)
        with mock.patch.object(appmod.time, "time", return_value=NOW / 1000):
            self.run_(self.app._sleep_tick(state))
        self.assertEqual(self.app.bridge.sent, [("p1", "/exit")])
        st = store.load_state()
        rec = st["asleep"]["s1"]
        self.assertEqual((rec["pane"], rec["flags"], rec["model"], rec["stamp"]),
                         ("p1", ["--dangerously-skip-permissions"], "claude-opus-5-5", STAMP))
        self.assertIsNone(st["pending"]["s1"]["pid"])
        # The process is gone: the wait stays, under PENDING, with the asleep row.
        self.app.live = []
        self.app.sessions = sleep.rows(st, [])
        self.run_(self.app.pending_tick(st))
        self.assertIn("s1", store.load_state()["pending"])

    def test_not_while_the_session_must_stay_awake(self):
        appmod.sleeping.keeps_awake.return_value = "it has a cron job (CronCreate)"
        state = store.load_state()
        self.app.view = {"pending": [], "free": [{"s": self.s, "e": {}}]}
        self.run_(self.app._sleep_tick(state))
        self.assertEqual(self.app.bridge.sent, [])
        self.assertNotIn("s1", store.load_state().get("asleep", {}))

    def test_a_draft_in_the_prompt_keeps_it_awake(self):
        async def draft(pane, text):
            return False, "the prompt has a draft"
        self.app.bridge.send_prompt = draft
        ok, why = self.run_(self.app.sleep_session(self.s, "test"))
        self.assertFalse(ok)
        self.assertNotIn("s1", store.load_state().get("asleep", {}))

    def sleep_now(self):
        self.assertEqual(self.run_(self.app.sleep_session(self.s, "test")), (True, ""))
        self.app.live = []
        self.app.sessions = sleep.rows(store.load_state(), [])

    def test_its_wait_resumes_it_in_its_pane(self):
        pend.set_pending(self.s, NOW - MIN, None, 5, "the reply")
        self.sleep_now()
        row = self.asleep_row()
        self.run_(self.app.fire(row, store.load_state()["pending"]["s1"], "time"))
        ((pane, line),) = self.app.bridge.typed
        self.assertEqual(pane, "p1")
        self.assertTrue(line.startswith("\x15cd /x && claude --dangerously-skip-permissions --model claude-opus-5-5 "
                                        "--effort xhigh --resume s1 "))
        self.assertIn("[claude-focus", line)
        self.assertIn("resumed it now", line)
        st = store.load_state()
        self.assertNotIn("s1", st.get("pending", {}))
        self.assertTrue(st["sessions"]["s1"]["woke"]["delivered"])
        self.assertTrue(st["asleep"]["s1"]["waking"])

    def test_a_closed_pane_wakes_it_in_a_new_window(self):
        self.sleep_now()
        del self.app.bridge.panes["p1"]
        self.assertEqual(self.run_(self.app.wake_asleep(self.asleep_row(), go=True)), (True, ""))
        self.assertEqual(self.app.bridge.opened, ["p9"])
        self.assertEqual(self.app.bridge.typed[0][0], "p9")
        self.assertEqual(self.app.bridge.went, ["p9"])

    def test_enter_on_its_queued_question_resumes_it_with_the_question(self):
        self.sleep_now()
        rec = asks.put({"sessionId": "s1", "pid": None, "name": "linkcheck"},
                       [{"question": "Merge now?", "header": "Merge", "options": [
                           {"label": "Merge", "description": "now"}, {"label": "Wait", "description": "later"}]}])
        item = {"s": self.asleep_row(), "e": {}, "ask_q": rec}
        self.run_(self.app.wake_selected("todo", item))
        self.assertIn("Merge now?", self.app.bridge.typed[0][1])
        self.assertIsNone(asks.get("s1"))
        self.assertEqual(self.app.bridge.went, ["p1"])

    def test_bookkeeping(self):
        self.sleep_now()
        # Still running 40 s after /exit: it did not end.
        self.app.live = [self.s]
        with mock.patch.object(appmod.time, "time", return_value=store.load_state()["asleep"]["s1"]["at"] / 1000 + 40):
            self.run_(self.app._sleep_bookkeeping(store.load_state()))
        self.assertNotIn("s1", store.load_state()["asleep"])
        # Asleep, then it runs again in a new process: forgotten, its pane is its own again.
        self.app.live = [self.s]
        self.sleep_now()
        self.app.live = [dict(self.s, pid=5555)]
        self.run_(self.app._sleep_bookkeeping(store.load_state()))
        self.assertNotIn("s1", store.load_state()["asleep"])

    def test_a_closed_pane_drops_only_a_session_that_waits_for_nothing(self):
        self.sleep_now()
        del self.app.bridge.panes["p1"]
        pend.set_pending(dict(self.s, pid=None), NOW + 3600_000, None, 5, "the reply")
        self.run_(self.app._sleep_bookkeeping(store.load_state()))
        self.assertIn("s1", store.load_state()["asleep"])
        pend.clear_pending("s1")
        self.run_(self.app._sleep_bookkeeping(store.load_state()))
        self.assertNotIn("s1", store.load_state()["asleep"])

    def test_a_derived_name_stays_after_it_wakes(self):
        self.s.update(name="bgtest-89", nameSource="derived")
        self.sleep_now()
        woke = dict(self.s, pid=5555, name="bgtest-77")
        self.app.live = [woke]
        self.run_(self.app._sleep_bookkeeping(store.load_state()))
        rows = [dict(woke, name="bgtest-d5")]  # the next poll: Claude Code's name of the new process
        sleep.keep_names(store.load_state(), rows)
        self.assertEqual(rows[0]["name"], "bgtest-89")
        named = [dict(woke, name="linkcheck", nameSource="user")]
        sleep.keep_names(store.load_state(), named)
        self.assertEqual(named[0]["name"], "linkcheck")  # a name the user gave wins

    def test_its_pane_is_not_a_free_terminal(self):
        self.sleep_now()
        self.app.bridge.is_free = lambda profile, job, cfg: True
        self.app.bridge.own_pane = lambda: None
        self.assertEqual(self.run_(self.app._free_terminals()), [])
        self.app.claude_panes = {"p1": ("linkcheck", 0)}
        self.run_(self.app._recolor_panes())
        self.assertEqual(self.app.bridge.profiles_set, [])  # not turned green
        self.assertEqual(self.app.pane_of(self.asleep_row()), None)  # nothing types a prompt into its shell

    def test_x_forgets_an_asleep_session(self):
        self.sleep_now()
        pend.set_pending(dict(self.s, pid=None), NOW + 3600_000, None, 5, "the reply")
        self.run_(self.app.ask_close({"s": self.asleep_row(), "e": {}}))
        st = store.load_state()
        self.assertNotIn("s1", st["asleep"])
        self.assertNotIn("s1", st["pending"])
        self.assertEqual(self.app.bridge.sent, [("p1", "/exit")])  # only the /exit of sleep_now

    def test_going_to_its_pane_wakes_it(self):
        self.sleep_now()
        self.app.bridge.user_pane = lambda: "p1"
        self.run_(self.app._wake_on_visit())
        self.assertEqual(len(self.app.bridge.typed), 1)
        self.app.sessions = sleep.rows(store.load_state(), [])
        self.run_(self.app._wake_on_visit())  # waking already: not typed twice
        self.assertEqual(len(self.app.bridge.typed), 1)

    def test_a_restore_does_not_wake_the_sessions_whose_panes_it_opens(self):
        # 2026-11-20: each window the restore opened was the active pane for a
        # moment, and 11 of 19 asleep sessions woke as if the user went there.
        from claude_focus import restore
        self.sleep_now()
        self.app.bridge.user_pane = lambda: "p1"
        restore.mark_restoring(60_000)
        self.run_(self.app._wake_on_visit())
        self.assertEqual(self.app.bridge.typed, [])
        restore.mark_restoring(-1)  # the restore and its grace are over
        self.run_(self.app._wake_on_visit())
        self.assertEqual(len(self.app.bridge.typed), 1)

    def test_a_wake_up_waits_for_a_shell_that_is_starting(self):
        self.sleep_now()
        jobs = iter(["login", "login", "zsh"])
        self.app.bridge.panes["p1"] = "login"

        async def info():
            self.app.bridge.panes["p1"] = next(jobs, "zsh")
            return [("p1", "ttys001", "Default", "/x", self.app.bridge.panes["p1"])]
        self.app.bridge.pane_info = info
        with mock.patch.object(appmod.asyncio, "sleep", mock.AsyncMock()):
            self.assertEqual(self.run_(self.app.wake_asleep(self.asleep_row())), (True, ""))
        self.assertEqual(self.app.bridge.opened, [])  # no new window
        self.assertEqual(self.app.bridge.typed[0][0], "p1")

    def test_z_and_Z(self):
        item = {"s": self.s, "e": {}}
        self.app.keep_awake(item)
        self.assertTrue(store.load_state()["sessions"]["s1"]["keep_awake"])
        self.run_(self.app.sleep_or_wake({"s": self.s, "e": store.load_state()["sessions"]["s1"]}))
        self.assertIn("s1", store.load_state()["asleep"])  # z is the user's own choice
        self.app.sessions = sleep.rows(store.load_state(), [])
        self.run_(self.app.sleep_or_wake({"s": self.asleep_row(), "e": {}}))
        self.assertEqual(len(self.app.bridge.typed), 1)
        self.assertEqual(self.app.bridge.went, [])  # z wakes it where it is


class FakeFrame:
    class origin:
        x, y = 0, 0

    class size:
        width, height = 800, 600


class FakeWindow:
    def __init__(self, tab_ids):
        self.tabs = [type("Tab", (), {"tab_id": t}) for t in tab_ids]

    async def async_get_frame(self):
        return FakeFrame

    async def async_get_fullscreen(self):
        return False


class RestartTest(unittest.TestCase):
    """A restart (claude-focus reboot, or a crash) brings an asleep session's
    pane back as a shell, with the session still asleep in it."""

    def setUp(self):
        d = tempfile.mkdtemp()
        names = {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
                 "LOG": os.path.join(d, "focus.log"), "PRIORITIES": os.path.join(d, "p.md")}
        for name, value in names.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_the_layout_keeps_an_asleep_session_in_its_pane(self):
        from claude_focus import restore
        rec = {"sessionId": "s1", "name": "linkcheck", "cwd": "/x", "pid": None, "stamp": STAMP, "pane": "p2",
               "flags": ["--dangerously-skip-permissions"], "model": "claude-opus-5-5", "effort": "xhigh"}
        state = {"asleep": {"s1": rec}, "pending": {"s1": {"pid": None, "until": NOW, "note": "the reply"}}}
        bridge = mock.Mock()
        bridge.known_panes = lambda: [("p2", "ttys002", "t1")]
        bridge.app.terminal_windows = [FakeWindow(["t1"])]
        with mock.patch.object(restore, "focus_pane", return_value=None):
            snap = asyncio.run(restore.take(bridge, [], state, with_status=True))
        (pane,) = snap["windows"][0]["panes"]
        self.assertEqual((pane["sessionId"], pane["asleep"], pane["status"], pane["pending"]["note"]),
                         ("s1", True, "asleep", "the reply"))
        self.assertEqual(pane["flags"], ["--dangerously-skip-permissions", "--model", "claude-opus-5-5",
                                         "--effort", "xhigh"])
        # After the restart: the new pane is kept for it, and its wait is there.
        store.update_state(lambda st: st.clear())
        restore._keep_asleep(pane, "p9")
        st = store.load_state()
        self.assertEqual((st["asleep"]["s1"]["pane"], st["asleep"]["s1"]["stamp"]), ("p9", STAMP))
        self.assertIsNone(st["pending"]["s1"]["pid"])
        self.assertEqual(sleep.resume_line(st["asleep"]["s1"]),
                         "cd /x && claude --dangerously-skip-permissions --model claude-opus-5-5 --effort xhigh "
                         "--resume s1")


if __name__ == "__main__":
    unittest.main()

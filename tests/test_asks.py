"""claude-focus ask: a session queues a question instead of opening a dialog
that would block it; the question waits under YOUR TO-DOS, the session's
wait still runs, and Enter on the to-do tells the session to ask it now."""
import asyncio
import datetime as dt
import json
import time
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import asks, cli, pending, store  # noqa: E402
from claude_focus import queue as q  # noqa: E402

SESS = {"sessionId": "sid", "pid": 7, "name": "ultima-rebuild", "cwd": "/w/ultima2"}
CFG = {"aging_points_per_hour": 0, "aging_max": 0}


def row(status="idle", since=1000):
    return {"key": "sid", "sessionId": "sid", "pid": 7, "name": "ultima-rebuild", "cwd": "/w/ultima2",
            "status": status, "statusSince": since}


class AskTest(unittest.TestCase):
    def setUp(self):
        store.update_state(lambda st: (st.__setitem__("asks", {}), st.__setitem__("pending", {}),
                                       st.__setitem__("sessions", {})))

    def ask(self, *argv):
        with mock.patch.object(pending, "own_session", return_value=SESS), \
                mock.patch.object(pending, "app_running", return_value=True), \
                mock.patch("builtins.print") as out:
            cli.cmd_ask(list(argv))
        return " ".join(str(c.args[0]) for c in out.call_args_list)

    def test_one_question_from_flags(self):
        said = self.ask("--question", "Merge MR !412 now?", "--option", "Merge now::it passed review",
                        "--option", "Wait::after the demo", "--default", "the MR stays paused",
                        "--costly-after", "+2h")
        rec = asks.get("sid")
        self.assertEqual(rec["questions"][0]["options"][0], {"label": "Merge now", "description": "it passed review"})
        self.assertEqual(rec["default"], "the MR stays paused")
        self.assertGreater(rec["costly_after"], time.time() * 1000)
        self.assertIn("YOUR TO-DOS", said)
        self.assertEqual(json.loads(self.ask("--show"))["questions"][0]["question"], "Merge MR !412 now?")

    def test_up_to_four_from_json(self):
        qs = [{"question": f"Q{n}?", "options": [{"label": "a"}, {"label": "b"}]} for n in range(4)]
        self.ask("--json", json.dumps({"questions": qs}))
        self.assertEqual(len(asks.get("sid")["questions"]), 4)

    def test_a_turn_the_user_typed_asks_at_once(self):
        # 2026-11-23: Nejc typed three messages in a row, and the
        # session queued its questions instead of asking him there.
        two = ["--question", "Render it now?", "--option", "Now::yes", "--option", "Later::no"]
        with mock.patch("claude_focus.sessions.typed_in_turn_ms", return_value=time.time() * 1000 - 60_000):
            with self.assertRaises(SystemExit) as ex:
                self.ask(*two)
            self.assertIn("AskUserQuestion", str(ex.exception))
            self.assertIsNone(asks.get("sid"))
            self.ask(*two, "--away")  # they said they are leaving
            self.assertEqual(asks.get("sid")["questions"][0]["question"], "Render it now?")
        asks.clear("sid")
        with mock.patch("claude_focus.sessions.typed_in_turn_ms", return_value=time.time() * 1000 - 3_600_000):
            self.ask(*two)  # typed an hour ago: they may be away
        self.assertIsNotNone(asks.get("sid"))

    def test_a_queued_question_is_not_dropped_by_the_next_one(self):
        self.ask("--question", "First?", "--option", "a", "--option", "b")
        first = asks.get("sid")["id"]
        with self.assertRaises(SystemExit) as ex:
            self.ask("--question", "Second?", "--option", "a", "--option", "b")
        self.assertIn(first, str(ex.exception))
        self.assertEqual(asks.get("sid")["id"], first)
        said = self.ask("--question", "Second?", "--option", "a", "--option", "b", "--replace")
        self.assertIn(f"{first} is dropped", said)
        self.assertEqual(asks.get("sid")["questions"][0]["question"], "Second?")

    def test_clear_by_id(self):
        self.ask("--question", "First?", "--option", "a", "--option", "b")
        qid = asks.get("sid")["id"]
        self.assertIn("is not queued", self.ask("--clear", "q999"))
        self.assertIsNotNone(asks.get("sid"))
        self.assertIn(f"Question {qid} removed", self.ask("--clear", qid))
        self.assertIsNone(asks.get("sid"))
        self.assertIn("No question queued", self.ask("--clear"))

    def test_what_is_refused(self):
        for argv in (["--question", "Only one option?", "--option", "a"],
                     ["--json", json.dumps({"questions": []})],
                     ["--option", "a", "--option", "b"]):
            with self.assertRaises(SystemExit):
                with mock.patch("sys.stderr"):
                    self.ask(*argv)
        self.assertIsNone(asks.get("sid"))

    def test_clear(self):
        self.ask("--question", "X?", "--option", "a", "--option", "b")
        self.assertIn("removed", self.ask("--clear"))
        self.assertIsNone(asks.get("sid"))


class QueueTest(unittest.TestCase):
    def classify(self, state, *rows):
        # Not near 1970: on Windows, timestamp() of a naive time in its first day fails (OSError 22).
        return q.classify(list(rows), state, dt.datetime.fromtimestamp(200_000), CFG)

    def rec(self, sid="sid", at=1000, costly=None):
        return {"id": "q1", "pid": 7, "questions": [{"question": f"Q of {sid}?", "options": []}],
                "default": "paused", "costly_after": costly, "at": at}

    def test_a_queued_question_is_a_to_do_even_while_it_works_or_waits(self):
        for status in ("idle", "busy", "shell"):
            st = {"sessions": {}, "asks": {"sid": self.rec()}}
            v = self.classify(st, row(status))
            self.assertEqual([i["needs"] for i in v["todo"]], ["Q of sid?"], status)
        st = {"sessions": {}, "asks": {"sid": self.rec()},
              "pending": {"sid": {"pid": 7, "check": "true", "every_min": 5, "note": "MR !412 pipeline"}}}
        [item] = self.classify(st, row("idle"))["todo"]
        self.assertEqual(item["why"], "MR !412 pipeline")  # the wait runs on beside the question

    def test_an_open_dialog_stays_in_need_you(self):
        st = {"sessions": {}, "asks": {"sid": self.rec()}}
        self.assertEqual(self.classify(st, row("waiting"))["todo"], [])

    def test_a_question_of_another_process_is_not_shown(self):
        st = {"sessions": {}, "asks": {"sid": dict(self.rec(), pid=99)}}
        self.assertEqual(self.classify(st, row("busy"))["todo"], [])

    def test_costly_questions_come_first(self):
        other = dict(row("busy"), key="o", sessionId="o")
        st = {"sessions": {}, "asks": {"sid": self.rec(at=1000), "o": dict(self.rec("o", at=3000), costly_after=4000)}}
        v = self.classify(st, row("busy"), other)
        self.assertEqual([i["s"]["key"] for i in v["todo"]], ["o", "sid"])  # older, but not yet costly


class EnterTest(unittest.TestCase):
    def setUp(self):
        store.update_state(lambda st: st.__setitem__("asks", {}))
        self.app = appmod.App(None)
        self.app.bridge = mock.Mock(send_prompt=mock.AsyncMock(return_value=(True, "")))
        self.rec = asks.put(SESS, [{"question": "Merge now?", "options": [{"label": "a"}, {"label": "b"}]}])

    def test_enter_tells_the_session_to_ask_now(self):
        asyncio.run(self.app.deliver_ask(row(), "p1", self.rec))
        pane, text = self.app.bridge.send_prompt.await_args.args
        self.assertEqual(pane, "p1")
        self.assertTrue(text.startswith("[claude-focus ask]"))  # the prompt hook ignores it
        self.assertIn("Merge now?", text)
        self.assertIn("AskUserQuestion", text)
        self.assertIsNone(asks.get("sid"))  # passed on: it leaves the queue

    def test_a_draft_keeps_it(self):
        self.app.bridge.send_prompt = mock.AsyncMock(return_value=(False, "the prompt has a draft"))
        asyncio.run(self.app.deliver_ask(row(), "p1", self.rec))
        self.assertIsNotNone(asks.get("sid"))
        self.assertIn("draft", self.app.msg)

    def test_no_reminder_for_a_queued_question(self):
        self.app.cfg = dict(self.app.cfg, ask_nudge=True)
        self.app.bridge.pane_of = lambda s: "p1"
        self.app.bridge.user_pane = lambda: None
        with mock.patch.object(appmod.sessions_mod, "status_of", return_value=("idle", 1000)):
            asyncio.run(self.app._nudge(row(), {"kind": "decision", "level": 2, "level_p": 0.8}))
        self.app.bridge.send_prompt.assert_not_awaited()

    def test_show_prints_a_question_that_was_passed_on(self):
        # The message that passes it on says --show prints it: so it must.
        asyncio.run(self.app.deliver_ask(row(), "p1", self.rec))
        with mock.patch.object(pending, "own_session", return_value=SESS), mock.patch("builtins.print") as out:
            cli.cmd_ask(["--show"])
        said = " ".join(str(c.args[0]) for c in out.call_args_list)
        self.assertIn("left the queue", said)
        self.assertIn("Merge now?", said)


class TypedTest(unittest.TestCase):
    """Nejc typed into a session while its question q102 waited under YOUR
    TO-DOS; it stayed there, and Enter on it typed a stale "is here for your
    question" into the working session (2026-11-25 18:22)."""
    def setUp(self):
        store.update_state(lambda st: (st.__setitem__("asks", {}), st.__setitem__("pending", {})))
        self.rec = asks.put(SESS, [{"question": "Merge now?", "options": [{"label": "a"}, {"label": "b"}]},
                                   {"question": "Which language?", "options": [{"label": "sl"}, {"label": "en"}]}])

    def prompt(self, text, own=SESS):
        with mock.patch.object(pending, "own_session", return_value=own):
            return pending.on_prompt({"session_id": "sid", "prompt": text})

    def test_typing_takes_the_question_out_of_the_queue(self):
        text = self.prompt("merge it, and write in Slovenian")
        self.assertIsNone(asks.get("sid"))
        self.assertIn("AskUserQuestion", text)
        self.assertIn("Merge now?", text)
        self.assertIn("Which language?", text)
        self.assertIn("--away", text)  # when the user said they are leaving
        self.assertIn("typed", asks.gone("sid")["why"])
        sessions = [{"key": "sid", **row()}]
        self.assertEqual(q.classify(sessions, store.load_state(), dt.datetime.now(), CFG)["todo"], [])

    def test_with_a_wait_both_are_said(self):
        store.update_state(lambda st: st.__setitem__("pending", {"sid": {"pid": 7, "until": 9, "note": "release"}}))
        text = self.prompt("ok")
        self.assertIn("wait", text)
        self.assertIn("Merge now?", text)
        self.assertIsNone(asks.get("sid"))

    def test_not_typed_by_the_user_it_stays(self):
        self.assertIsNone(self.prompt("[claude-focus wake-up] x"))
        self.assertIsNone(self.prompt("<task-notification> done"))
        self.assertIsNotNone(asks.get("sid"))

    def test_a_duplicate_window_leaves_it(self):
        self.assertIsNone(self.prompt("hi", own=dict(SESS, pid=8)))
        self.assertIsNotNone(asks.get("sid"))


class ParkedTest(unittest.TestCase):
    """A session moved to the background goes on under another id: its wait
    and question follow it (the 09:00 reminder of 2026-11-12 stayed behind)."""
    def test_the_wait_and_question_follow(self):
        store.update_state(lambda st: (st.__setitem__("pending", {"old": {"pid": 70177, "until": 9, "note": "TKDIS"}}),
                                       st.__setitem__("asks", {"old": {"id": "q1", "pid": 70177, "questions": []}})))
        app = appmod.App(None)
        app.sessions = [{"sessionId": "new", "pid": 89533, "name": "sellestial-cashflow-40", "parked_from": "old",
                         "jobId": "259bb86c"}]
        app._follow_parked()
        st = store.load_state()
        self.assertEqual((st["pending"]["new"]["pid"], st["pending"]["new"]["note"]), (89533, "TKDIS"))
        self.assertEqual(st["asks"]["new"]["pid"], 89533)
        self.assertNotIn("old", st["pending"])


class BackgroundWakeTest(unittest.TestCase):
    """A background session has no pane: its wake-up opens a window that runs
    claude --resume <id> "<message>" (the user's choice, 2026-11-12)."""
    def test_resumed_in_a_new_window(self):
        app = appmod.App(None)
        app.bridge = mock.Mock(pane_of=lambda s: None, label="iTerm2", new_terminal=mock.AsyncMock(return_value="pnew"),
                               send_text=mock.AsyncMock(return_value=True))
        s = {"key": "k", "sessionId": "259bb86c-f4d9", "pid": 89533, "name": "sellestial-cashflow-40",
             "status": "idle", "statusSince": 5, "jobId": "259bb86c", "kind": "bg", "cwd": "/w/sellestial-cashflow"}
        with mock.patch.object(appmod.terminal, "DEFAULT_SHELL", "sh"):  # a new pane: the platform's shell
            asyncio.run(app.fire(s, {"note": "TKDIS it's due", "until": 1}, "time"))
        pane, line = app.bridge.send_text.await_args.args
        self.assertEqual(pane, "pnew")
        self.assertTrue(line.startswith("\x15cd /w/sellestial-cashflow && "))  # its folder: no trust question
        self.assertIn(" --resume 259bb86c-f4d9 '", line)
        self.assertIn("TKDIS it'\"'\"'s due", line)  # quoted for the shell
        self.assertNotIn("dangerously", line)  # such a flag makes Claude Code refuse a running background session
        self.assertTrue(store.load_state()["sessions"]["k"]["woke"]["delivered"])

    def test_powershell_gets_its_own_syntax(self):
        """Windows: no `&&` in Windows PowerShell 5.1, and a quoted path alone is only a string."""
        app = appmod.App(None)
        app.bridge = mock.Mock(pane_of=lambda s: None, label="herdr", new_terminal=mock.AsyncMock(return_value="w1:p9"),
                               send_text=mock.AsyncMock(return_value=True),
                               pane_info=mock.AsyncMock(return_value=[("w1:p9", "api:2", None, "C:\\x", "powershell")]))
        s = {"key": "k2", "sessionId": "259bb86c-f4d9", "pid": 1, "name": "cashflow", "status": "idle",
             "statusSince": 5, "jobId": "259bb86c", "kind": "bg", "cwd": "C:\\Users\\ana\\cashflow"}
        asyncio.run(app.fire(s, {"note": "it's due", "until": 1}, "time"))
        _, line = app.bridge.send_text.await_args.args
        self.assertTrue(line.startswith("\x1bSet-Location -LiteralPath 'C:\\Users\\ana\\cashflow'; if ($?) { & "))
        self.assertIn("'--resume' '259bb86c-f4d9' '", line)
        self.assertIn("it''s due", line)  # PowerShell doubles a quote in a quoted string


if __name__ == "__main__":
    unittest.main()

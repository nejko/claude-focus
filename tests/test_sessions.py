import json
import os
import tempfile
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import sessions  # noqa: E402


def entry(kind, content):
    return json.dumps({"type": kind, "message": {"content": content}})


class LastTextTest(unittest.TestCase):
    def run_lines(self, lines):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(lines))
        with mock.patch.object(sessions, "transcript_path", return_value=f.name):
            return sessions.last_assistant_text("/x", "id")

    def ask(self, tid):
        return entry("assistant", [{"type": "tool_use", "id": tid, "name": "AskUserQuestion",
                                    "input": {"questions": [{"question": "Send it?", "options": [{"label": "Yes"}]}]}}])

    def test_open_question_is_listed(self):
        out = self.run_lines([entry("assistant", [{"type": "text", "text": "Report."}]), self.ask("t1")])
        self.assertIn("OPEN QUESTIONS:\n- Send it? [Yes]", out)

    def test_question_answered_in_dialog_is_closed(self):
        out = self.run_lines([self.ask("t1"),
                              entry("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "Yes"}]),
                              entry("assistant", [{"type": "text", "text": "Sent."}])])
        self.assertEqual(out, "Sent.")

    def test_short_last_reply_falls_back_to_last_report(self):
        report = "Report.\n\n## Still open\n\n- You: ship the return by 6 October."
        out = self.run_lines([entry("assistant", [{"type": "text", "text": report}]),
                              entry("user", "renamed"),
                              entry("assistant", [{"type": "text", "text": "No response requested."}])])
        self.assertTrue(out.startswith(report))
        self.assertTrue(out.endswith("(Latest reply: No response requested.)"))

    def test_other_tool_result_keeps_question_open(self):
        out = self.run_lines([self.ask("t1"),
                              entry("user", [{"type": "tool_result", "tool_use_id": "t9", "content": "x"}])])
        self.assertIn("OPEN QUESTIONS", out)


class LastQuestionTest(unittest.TestCase):
    def outcome(self, lines):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(lines))
        with mock.patch.object(sessions, "transcript_path", return_value=f.name):
            return sessions.last_question("/x", "id")

    def ask(self, tid):
        return entry("assistant", [{"type": "tool_use", "id": tid, "name": "AskUserQuestion", "input": {}}])

    def result(self, tid, is_error=None):
        r = {"type": "tool_result", "tool_use_id": tid, "content": "x"}
        if is_error is not None:
            r["is_error"] = is_error
        return entry("user", [r])

    def test_submitted_answers(self):
        self.assertEqual(self.outcome([self.ask("t1"), self.result("t1")]), ("t1", "answered"))

    def test_esc_or_chat_about_this_is_declined(self):
        self.assertEqual(self.outcome([self.ask("t1"), self.result("t1", True)]), ("t1", "declined"))

    def test_the_last_question_counts(self):
        out = self.outcome([self.ask("t1"), self.result("t1"), self.ask("t2"), self.result("t2", True)])
        self.assertEqual(out, ("t2", "declined"))

    def test_no_question(self):
        self.assertEqual(self.outcome([entry("assistant", [{"type": "text", "text": "Hi."}])]), (None, None))


class TurnHasUserMessageTest(unittest.TestCase):
    """Entry shapes as Claude Code 2.1 writes them (seen 2026-10-14)."""

    def has(self, lines):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps(e) for e in lines))
        with mock.patch.object(sessions, "transcript_path", return_value=f.name):
            return sessions.turn_has_user_message("/x", "id")

    def prompt(self, text, kind="human"):
        return {"type": "user", "origin": {"kind": kind}, "message": {"content": text}}

    END = {"type": "system", "subtype": "turn_duration"}
    WORK = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t", "name": "Bash"}]}}
    RESULT = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t"}]}}

    def test_turn_that_the_user_started(self):
        # A session on 2026-10-14 06:26: the user's question, then work, then the wait
        self.assertTrue(self.has([self.END, self.prompt("why did you miss it?"), self.WORK, self.RESULT]))

    def test_the_users_message_is_from_an_earlier_turn(self):
        self.assertFalse(self.has([self.prompt("why?"), self.WORK, self.END]))

    def test_task_notification_or_peer_message_starts_the_turn(self):
        self.assertFalse(self.has([self.END, self.prompt("<task-notification>...", "task-notification")]))
        self.assertFalse(self.has([self.END, self.prompt("Another Claude session sent a message", "peer")]))

    def test_task_notification_later_in_the_users_turn(self):
        self.assertTrue(self.has([self.END, self.prompt("check it"), self.WORK, self.RESULT,
                                  self.prompt("<task-notification>...", "task-notification")]))

    def test_claude_focus_messages_are_not_the_users(self):
        self.assertFalse(self.has([self.END, self.prompt("[claude-focus wake-up] Your check succeeded.")]))
        self.assertFalse(self.has([self.END, self.prompt('<pasted_content id="b0bc"> [claude-focus wake-up] x')]))
        self.assertFalse(self.has([self.END, self.prompt("[claude-focus restore] The user restarted the computer")]))

    def test_prompt_with_screenshots_is_one_long_line(self):
        # claude-focus-74, 2026-10-14 06:40: "why [Image #5] [Image #6]" was a
        # line of several MB, and a fixed tail cut it.
        shot = {"type": "image", "source": {"type": "base64", "data": "A" * 5000}}
        big = {"type": "user", "origin": {"kind": "human"},
               "message": {"content": [{"type": "text", "text": "why [Image #5]"}, shot]}}
        quoted = {"type": "assistant", "message": {"content": [
            {"type": "text", "text": 'a line with "subtype":"turn_duration" in it'}]}}
        lines = [self.prompt("old"), self.END, big, quoted, self.WORK, self.RESULT]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps(e) for e in lines))
        for chunk in (64, 1000, 1 << 20):
            turn = sessions.current_turn(f.name, chunk=chunk)
            self.assertEqual([json.loads(x)["type"] for x in turn], ["user", "assistant", "assistant", "user"], chunk)
        self.assertTrue(self.has(lines))

    def test_no_turn_end_in_the_file(self):
        self.assertTrue(self.has([self.prompt("first message"), self.WORK]))

    def test_without_origin_field(self):
        self.assertTrue(self.has([self.END, {"type": "user", "message": {"content": "hi"}}]))
        self.assertFalse(self.has([self.END, {"type": "user", "message": {"content": "<command-name>/exit"}}]))


class DesktopTurnEndTest(unittest.TestCase):
    """A session in Claude Desktop writes no turn_duration; the summary of the
    Stop hooks ends each of its turns. Entry shapes as Claude Code 2.1.330 in
    Claude Desktop 6.28899 wrote them on a Windows 11 test PC (2026-11-25)."""

    def at(self, minute, entrypoint="claude-desktop", **fields):
        return dict(fields, timestamp=f"2026-11-25T13:{minute:02d}:00.000Z", entrypoint=entrypoint)

    def ms(self, minute):
        import datetime as dt
        return dt.datetime(2026, 11, 25, 13, minute, tzinfo=dt.timezone.utc).timestamp() * 1000

    def prompt(self, minute, text, kind, entrypoint="claude-desktop"):
        return self.at(minute, entrypoint, type="user", origin={"kind": kind}, message={"content": text})

    def answer(self, minute, entrypoint="claude-desktop"):
        return self.at(minute, entrypoint, type="assistant", message={"content": [{"type": "text", "text": "ok"}]})

    def stop_hooks(self, minute, entrypoint="claude-desktop"):
        return self.at(minute, entrypoint, type="system", subtype="stop_hook_summary", hookCount=2,
                       hookInfos=[{"command": "callback"}, {"command": "callback"}], preventedContinuation=False)

    def run_on(self, *entries):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps(e) for e in entries))
        with mock.patch.object(sessions, "transcript_path", return_value=f.name):
            return (sessions.last_user_answer("/x", "id"), sessions.typed_in_turn_ms("/x", "id"),
                    sessions.turn_has_user_message("/x", "id"))

    def test_a_turn_that_the_mod_started_does_not_answer_her_message(self):
        # A wake-up that the mod submits: before the fix, her message of minute 1
        # counted as the one this turn answers, so a wait set again after a wake-up
        # got the to-do "Read its answer to your message", and `claude-focus ask`
        # refused for 15 minutes after she typed.
        wake = "The focus-queue plugin sent a message: [claude-focus wake-up] The time you set has come."
        answer, typed, running = self.run_on(self.prompt(1, "check it every ten minutes", "human"),
                                             self.answer(2), self.stop_hooks(2), self.prompt(9, wake, "plugin"))
        self.assertEqual(answer, self.ms(2))
        self.assertIsNone(typed)
        self.assertFalse(running)

    def test_her_own_turn(self):
        answer, typed, running = self.run_on(self.stop_hooks(0), self.prompt(1, "naredi to", "human"),
                                             self.answer(2))
        self.assertEqual(answer, "running")
        self.assertEqual(typed, self.ms(1))
        self.assertTrue(running)

    def test_in_the_terminal_only_turn_duration_ends_a_turn(self):
        # There a Stop hook that makes Claude go on writes its summary inside the turn.
        answer, typed, running = self.run_on(self.prompt(1, "naredi to", "human", "cli"), self.stop_hooks(2, "cli"),
                                             self.answer(3, "cli"))
        self.assertEqual((answer, typed, running), ("running", self.ms(1), True))
        end = self.at(4, "cli", type="system", subtype="turn_duration")
        answer, typed, running = self.run_on(self.prompt(1, "naredi to", "human", "cli"), self.stop_hooks(2, "cli"),
                                             self.answer(3, "cli"), self.stop_hooks(4, "cli"), end)
        self.assertEqual((answer, typed, running), (self.ms(4), None, False))


class ListSessionsTest(unittest.TestCase):
    def test_headless_runs_are_skipped(self):
        rows = [{"pid": 1, "sessionId": "a", "status": "busy", "entrypoint": "cli", "statusUpdatedAt": 1},
                {"pid": 2, "sessionId": "b", "status": "busy", "entrypoint": "sdk-cli", "statusUpdatedAt": 1},
                {"pid": 3, "sessionId": "c", "status": "busy", "entrypoint": "sdk-py", "statusUpdatedAt": 1},
                {"pid": 4, "sessionId": "d", "status": "busy", "statusUpdatedAt": 1}]
        with mock.patch.object(sessions, "_from_files", return_value=rows):
            live = sessions.list_sessions()
        self.assertEqual([r["sessionId"] for r in live], ["a", "d"])


class BackgroundNameTest(unittest.TestCase):
    def names(self, *rows):
        with mock.patch.object(sessions, "_from_files", return_value=[dict(r) for r in rows]):
            return [r["name"] for r in sessions.list_sessions()]

    def test_an_unnamed_background_session_gets_its_folder(self):
        bg = {"pid": 1, "sessionId": "71600eb0-8739", "status": "idle", "statusUpdatedAt": 1, "kind": "bg",
              "jobId": "71600eb0", "name": "71600eb0", "cwd": "/w/sellestial-cashflow"}
        named = dict(bg, pid=2, sessionId="259bb86c-f4d9", jobId="259bb86c", name="bančne izpiske", nameSource="auto")
        term = {"pid": 3, "sessionId": "10ac89d4", "status": "idle", "statusUpdatedAt": 1, "name": "proposal-skill-2a",
                "nameSource": "derived", "cwd": "/w/proposal-skill"}
        self.assertEqual(self.names(bg, named, term), ["sellestial-cashflow-71", "bančne izpiske", "proposal-skill-2a"])


class ParkedTest(unittest.TestCase):
    def test_the_background_job_keeps_the_parked_name(self):
        parked = {"pid": 70177, "sessionId": "9b462866", "status": "busy", "statusUpdatedAt": 1,
                  "name": "sellestial-cashflow-40", "nameSource": "derived", "parkedJobId": "259bb86c", "cwd": "/w/c"}
        job = {"pid": 89533, "sessionId": "259bb86c-f4d9", "status": "idle", "statusUpdatedAt": 2, "kind": "bg",
               "jobId": "259bb86c", "name": "bančne izpiske cache ažuriranje", "nameSource": "auto", "cwd": "/w/c"}
        with mock.patch.object(sessions, "_from_files", return_value=[parked, job]):
            [row] = sessions.list_sessions()
        self.assertEqual((row["name"], row["parked_from"]), ("sellestial-cashflow-40", "9b462866"))


class FromFilesTest(unittest.TestCase):
    def files(self, *rows):
        d = tempfile.mkdtemp()
        for i, r in enumerate(rows):
            with open(f"{d}/{i}.json", "w") as f:
                json.dump(dict(r, pid=os.getpid()), f)
        with mock.patch.object(sessions, "SESSIONS_DIR", d):
            return sessions._from_files()

    def test_a_starting_session_is_skipped(self):
        # A headless run's first write, before its status: the poll stays on
        # the files instead of the CLI, which shows headless runs.
        rows = self.files({"sessionId": "a", "status": "shell", "entrypoint": "cli"},
                          {"sessionId": "b", "entrypoint": "sdk-cli"})
        self.assertEqual([r["sessionId"] for r in rows], ["a"])

    def test_a_format_without_status_is_unfamiliar(self):
        self.assertIsNone(self.files({"sessionId": "a", "state": "busy"}))


if __name__ == "__main__":
    unittest.main()

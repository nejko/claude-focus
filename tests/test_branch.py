"""Claude Code goes on with a conversation from another account as a branch
named "<first prompt> (Branch)" (branch.py). claude-focus gives it back the
name the user gave the old session and moves the old session's wait and
question to it (2026-12-08: notes became "remind me about this
at 5 pm (Branch)", and its wait was dropped)."""
import asyncio
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import branch, sessions, store  # noqa: E402

CWD = "/w/personal-misc"
OLD, NEW = "f647dabf-e73d-4056-befd-a8ff16ecac25", "73cff8f9-af43-4191-8ac3-3bbfb76d89ef"
ME, OTHER = "account-now", "account-before"
TITLE = "remind me about this at 5 pm (Branch)"


class Transcripts:
    """Transcripts in a scratch projects folder, as Claude Code writes them."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        p = mock.patch.object(sessions, "PROJECTS", self.dir)
        p.start()
        self.addCleanup(p.stop)
        for cache in (branch._origins, branch._scans):
            cache.clear()
            self.addCleanup(cache.clear)

    def write(self, sid, *entries, cwd=CWD):
        folder = os.path.join(self.dir, sessions.re.sub(r"[^A-Za-z0-9]", "-", cwd))
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, f"{sid}.jsonl"), "a", encoding="utf-8") as f:
            for e in entries:
                f.write(json.dumps(dict(e, sessionId=sid)) + "\n")

    def old(self, sid=OLD, owner=OTHER, *titles, forked=None):
        rows = [{"type": "user", "message": {"content": "remind me about this at 5 pm"}},
                {"type": "session-owner", "accountUuid": owner}]
        rows += [{"type": "custom-title", "customTitle": t} for t in titles]
        if forked:
            rows[0]["forkedFrom"] = {"sessionId": forked, "messageUuid": "m0"}
        self.write(sid, *rows)

    def branched(self, sid=NEW, frm=OLD, owner=ME, title=TITLE):
        self.write(sid, {"type": "session-owner", "accountUuid": owner},
                   {"type": "system", "subtype": "compact_boundary", "forkedFrom": {"sessionId": frm, "messageUuid": "m1"}},
                   {"type": "custom-title", "customTitle": title})

    def origin(self, sid=NEW):
        return branch.origin(CWD, sid, sessions.transcript_path)


class OriginTest(Transcripts, unittest.TestCase):
    def test_a_branch_on_another_account_finds_the_users_name(self):
        self.old(OLD, OTHER, "notes")
        self.branched()
        self.assertEqual(self.origin(), {"from": OLD, "name": "notes"})

    def test_the_last_name_counts(self):
        self.old(OLD, OTHER, "draft", "notes")
        self.branched()
        self.assertEqual(self.origin()["name"], "notes")

    def test_a_branch_the_user_made_on_the_same_account_is_left_alone(self):
        self.old(OLD, ME, "notes")  # /branch: the same owner
        self.branched()
        self.assertIsNone(self.origin())

    def test_an_old_session_without_a_name(self):
        self.old(OLD, OTHER)
        self.branched()
        self.assertEqual(self.origin(), {"from": OLD, "name": None})

    def test_a_branch_of_a_branch_finds_the_name_further_back(self):
        self.old("first", OTHER, "garden")
        self.old(OLD, OTHER, "rad bi (Branch)", forked="first")
        self.branched()
        self.assertEqual(self.origin()["name"], "garden")

    def test_until_the_transcript_is_written_it_looks_again(self):
        self.old(OLD, OTHER, "notes")
        self.assertIsNone(self.origin())
        self.branched()
        self.assertEqual(self.origin()["name"], "notes")

    def test_the_title_claude_code_gives_a_branch(self):
        self.assertTrue(branch.is_title(TITLE))
        self.assertTrue(branch.is_title("Branched session (Branch 2)"))
        self.assertFalse(branch.is_title("notes"))
        self.assertFalse(branch.is_title("Branch"))


class ListTest(Transcripts, unittest.TestCase):
    def rows(self, name=TITLE):
        row = {"pid": 42597, "sessionId": NEW, "status": "idle", "statusUpdatedAt": 1, "cwd": CWD,
               "name": name, "nameSource": "user"}
        with mock.patch.object(sessions, "_from_files", return_value=[row]):
            return sessions.list_sessions()

    def test_the_branch_shows_the_users_name(self):
        self.old(OLD, OTHER, "notes")
        self.branched()
        [r] = self.rows()
        self.assertEqual((r["name"], r["branch_name"], r["branched_from"], r["claude_name"]),
                         ("notes", "notes", OLD, TITLE))

    def test_without_a_users_name_it_goes_by_its_folder_as_before(self):
        self.old(OLD, OTHER)
        self.branched()
        [r] = self.rows()
        self.assertEqual((r["name"], r["nameSource"], r.get("branch_name")), ("personal-misc-73", "auto", None))

    def test_once_renamed_it_is_an_ordinary_session(self):
        self.old(OLD, OTHER, "notes")
        self.branched()
        [r] = self.rows("notes")
        self.assertNotIn("branched_from", r)


class Bridge:
    label, profiles = "iTerm2", False

    def __init__(self, prompt="empty"):
        self.sent, self.prompt = [], prompt

    def pane_of(self, s):
        return None if s.get("desktop") else "p1"

    async def prompt_state(self, pane):
        return self.prompt

    async def send_prompt(self, pane, text):
        if self.prompt != "empty":
            return False, "the prompt has a draft"
        self.sent.append((pane, text))
        return True, ""


class FollowTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for name, value in {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
                            "LOG": os.path.join(d, "focus.log")}.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.bridge = Bridge()
        self.app = appmod.App(self.bridge, passive=True)

    def branch_row(self, **more):
        return dict({"sessionId": NEW, "pid": 42597, "status": "idle", "statusSince": 1, "key": NEW,
                     "name": "notes", "branch_name": "notes", "branched_from": OLD,
                     "claude_name": TITLE}, **more)

    def follow(self, **more):
        self.app.sessions = [self.branch_row(**more)]
        asyncio.run(self.app._follow_branches())

    def test_the_wait_and_question_follow_and_it_is_renamed(self):
        store.update_state(lambda st: (
            st.__setitem__("pending", {OLD: {"pid": None, "until": 9, "note": "po 17h", "armed_stamp": 5}}),
            st.__setitem__("asks", {OLD: {"id": "q1", "pid": None, "questions": []}})))
        self.follow()
        st = store.load_state()
        self.assertEqual((st["pending"][NEW]["pid"], st["pending"][NEW]["note"]), (42597, "po 17h"))
        self.assertNotIn("armed_stamp", st["pending"][NEW])  # the branch's own turn arms it
        self.assertEqual(st["asks"][NEW]["pid"], 42597)
        self.assertNotIn(OLD, st["pending"])
        self.assertEqual(self.bridge.sent, [("p1", "/rename notes")])
        with open(store.LOG, encoding="utf-8") as f:
            log = f.read()
        self.assertIn("wait of notes follows it into its branch on another account", log)
        self.assertIn(f"branch {TITLE!r} renamed back to 'notes' (/rename)", log)

    def test_not_during_a_turn(self):
        self.follow(status="busy")
        self.assertEqual(self.bridge.sent, [])

    def test_not_over_a_draft_and_it_tries_again_later(self):
        self.bridge.prompt = "draft"
        self.follow()
        self.follow()
        self.assertEqual(self.bridge.sent, [])
        self.bridge.prompt = "empty"
        self.follow()
        self.assertEqual(self.bridge.sent, [])  # not before BRANCH_RENAME_EVERY_S
        sid_time, why = self.app.branch_tries[NEW]
        self.app.branch_tries[NEW] = (sid_time - appmod.BRANCH_RENAME_EVERY_S - 1, why)
        self.follow()
        self.assertEqual(self.bridge.sent, [("p1", "/rename notes")])

    def test_no_pane_nothing_typed(self):
        self.follow(desktop=True)
        self.assertEqual(self.bridge.sent, [])

    def test_without_a_users_name_nothing_typed(self):
        self.follow(branch_name=None, name="personal-misc-73")
        self.assertEqual(self.bridge.sent, [])

    def test_a_wait_the_branch_has_already_is_kept(self):
        store.update_state(lambda st: st.__setitem__("pending", {OLD: {"until": 1}, NEW: {"until": 2, "pid": 42597}}))
        self.follow()
        self.assertEqual(store.load_state()["pending"][NEW]["until"], 2)


if __name__ == "__main__":
    unittest.main()

"""queue.json: the queue as a view outside claude-focus reads it (snapshot.py)."""
import datetime as dt
import json
import os
import tempfile
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import desktop, snapshot, store  # noqa: E402
from claude_focus import queue as q  # noqa: E402

STAMP = 1790915096936
NOW_MS = STAMP + 2 * 3600000  # two hours after every session's last change
NOW = dt.datetime.fromtimestamp(NOW_MS / 1000)
LOCAL = "local_b971f8e6-4050-4e6d-8ca4-19ecd728959d"
CFG = {"aging_points_per_hour": 0.15, "aging_max": 10}
ENGINE = {"pid": 4242, "mode": "service", "terminal": "desktop"}


def sess(sid, status="idle", **more):
    return dict({"sessionId": sid, "key": sid, "name": f"name-{sid}", "pid": 1, "cwd": f"/home/ana/{sid}",
                 "status": status, "statusSince": STAMP}, **more)


def score(priority, kind, ask, **more):
    return {"score": dict({"scored_for": STAMP, "priority": priority, "kind": kind, "ask": ask}, **more)}


def host_of(s):
    return ("desktop", LOCAL) if s.get("hostSessionId") else ("terminal", None)


def queue():
    """One session of every kind that the queue knows."""
    sessions = [
        sess("decide", hostSessionId=LOCAL),
        sess("dialog", "waiting"),
        sess("woke"),
        sess("task"),
        sess("asks", "busy"),
        sess("waits"),
        sess("later"),
        sess("busy", "busy"),
        sess("shells", "shell"),
        sess("done", dup=2),
        sess("report"),
    ]
    state = {
        "sessions": {
            "decide": score(70, "decision", "Send the offer?", reason="The client waits.", deadline="2026-12-01",
                            effort_min=2),
            "dialog": score(40, "action", "Allow the command?"),
            "woke": {"woke": {"at": STAMP + 60000, "reason": "the time came", "delivered": False,
                              "why_not": desktop.NO_TYPING, "stamp": STAMP}},
            "later": dict(score(30, "info", "Report is ready"), snooze_until=NOW_MS + 3600000, snooze_stamp=STAMP,
                          snooze_note="snoozed (1 hour)", skips=2),
            "done": dict(score(50, "review", "Read the draft"), dismissed_stamp=STAMP),
            "report": score(20, "info", "Summary of the week"),
        },
        "pending": {
            "task": {"until": NOW_MS + 7200000, "note": "the reply", "needs": "Send the draft"},
            "waits": {"check": "true", "every_min": 5, "last_check": NOW_MS, "until": NOW_MS + 86400000,
                      "note": "the release tag"},
        },
        "asks": {"asks": {"id": "q7", "at": STAMP + 1000, "questions": [{"question": "Which plan?"},
                                                                        {"question": "Which date?"}],
                          "default": "I go on with plan A", "costly_after": NOW_MS - 1000}},
        "seen": {"report": STAMP + 5000},
    }
    return q.classify(sessions, state, NOW, CFG)


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.doc = snapshot.build(queue(), host_of, ENGINE, NOW_MS)
        self.rows = {r["session"]: r for rows in self.doc["sections"].values() for r in rows}

    def test_the_head(self):
        d = self.doc
        self.assertEqual((d["version"], d["at"], d["engine"]), (1, NOW_MS, ENGINE))
        self.assertEqual(d["counts"], {"need": 3, "todo": 2, "pending": 2, "deep": 0, "working": 2, "free": 2})
        self.assertEqual(d["top"], "decide")  # where `claude-focus go` goes
        self.assertEqual([r["session"] for r in d["sections"]["need"]], ["decide", "woke", "dialog"])
        json.dumps(d)  # plain values only

    def test_every_row_names_its_session_and_where_it_runs(self):
        for r in self.rows.values():
            for field in ("session", "name", "folder", "status", "since", "host", "kind", "text"):
                self.assertIn(field, r, r)
        self.assertEqual(self.rows["decide"]["host"], "desktop")
        self.assertEqual(self.rows["decide"]["link"], "claude://code/continue?session=" + LOCAL)
        self.assertEqual(self.rows["dialog"]["host"], "terminal")
        self.assertNotIn("link", self.rows["dialog"])

    def test_a_desktop_row_has_the_name_desktop_shows(self):
        # Its title in Desktop's sidebar, else its folder's name, as Desktop shows an untitled one.
        named = {LOCAL: "Answer the guest about a late check-out"}
        d = snapshot.build(queue(), host_of, ENGINE, NOW_MS, named=named)
        rows = {r["session"]: r for rows in d["sections"].values() for r in rows}
        self.assertEqual(rows["decide"]["title"], "Answer the guest about a late check-out")
        self.assertNotIn("title", rows["dialog"])  # a terminal session's name is its own
        d = snapshot.build(queue(), host_of, ENGINE, NOW_MS, named={})
        self.assertEqual(d["sections"]["need"][0]["title"], "decide")
        self.assertEqual(desktop.sidebar_name(LOCAL, "C:\\Users\\ana\\front-desk\\", {}), "front-desk")

    def test_desktops_titles_are_read_once_and_only_for_a_desktop_row(self):
        with mock.patch.object(desktop, "titles", return_value={}) as titles:
            snapshot.build(queue(), host_of, ENGINE, NOW_MS)
            self.assertEqual(titles.call_count, 1)
            snapshot.build(queue(), lambda s: ("terminal", None), ENGINE, NOW_MS)
            self.assertEqual(titles.call_count, 1)

    def test_a_session_that_needs_the_user(self):
        r = self.rows["decide"]
        self.assertEqual((r["kind"], r["text"], r["base"], r["priority"]), ("decision", "Send the offer?", 70, 70.3))
        self.assertEqual((r["reason"], r["deadline"], r["effort_min"]), ("The client waits.", "2026-12-01", 2))
        self.assertEqual((r["waiting_since"], r["scored"]), (STAMP, True))
        self.assertNotIn("dialog", r)
        self.assertTrue(self.rows["dialog"]["dialog"])

    def test_a_wake_up_that_could_not_be_sent(self):
        r = self.rows["woke"]
        self.assertEqual(r["wake_up"], {"reason": "the time came", "why_not": desktop.NO_TYPING})
        self.assertEqual((r["scored"], r["text"]), (False, ""))

    def test_the_users_tasks(self):
        task, asks = self.rows["task"], self.rows["asks"]
        self.assertEqual((task["kind"], task["text"], task["waits_for"], task["wake"]),
                         ("your task", "Send the draft", "the reply", NOW_MS + 7200000))
        self.assertEqual((asks["kind"], asks["text"], asks["waiting_since"]), ("question", "Which plan?", STAMP + 1000))
        self.assertEqual(asks["question"], {"id": "q7", "more": 1, "default": "I go on with plan A",
                                            "costly_after": NOW_MS - 1000, "overdue": True})
        self.assertEqual(self.doc["sections"]["todo"][0]["session"], "asks")  # a costly question first

    def test_waits(self):
        waits, later = self.rows["waits"], self.rows["later"]
        self.assertEqual((waits["kind"], waits["text"], waits["wake"]), ("check", "the release tag", NOW_MS + 300000))
        self.assertEqual((later["kind"], later["text"], later["wake"], later["snoozed_times"]),
                         ("snoozed", "snoozed (1 hour)", NOW_MS + 3600000, 2))

    def test_working_and_free(self):
        self.assertEqual((self.rows["busy"]["kind"], self.rows["shells"]["kind"]), ("busy", "shells"))
        self.assertEqual((self.rows["done"]["kind"], self.rows["done"]["duplicate"]), ("done", 2))
        self.assertEqual((self.rows["report"]["kind"], self.rows["report"]["text"]), ("seen", "Summary of the week"))

    def test_an_empty_queue(self):
        d = snapshot.build(q.classify([], {"sessions": {}}, NOW, CFG), host_of, ENGINE, NOW_MS)
        self.assertEqual((d["top"], set(d["counts"].values())), (None, {0}))


class FileTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "queue.json")
        self.doc = snapshot.build(queue(), host_of, ENGINE, NOW_MS)

    def test_written_and_read_back(self):
        snapshot.write(self.doc, self.path)
        self.assertEqual(snapshot.read(self.path), self.doc)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["queue.json"])  # no half-written file stays

    def test_no_file_or_a_broken_one_reads_as_none(self):
        self.assertIsNone(snapshot.read(self.path))
        with open(self.path, "w", encoding="utf-8") as f:
            f.write('{"version": 1, "sect')
        self.assertIsNone(snapshot.read(self.path))

    def test_the_time_alone_is_no_change(self):
        later = snapshot.build(queue(), host_of, ENGINE, NOW_MS + 3000)
        self.assertFalse(snapshot.changed(later, self.doc))
        self.assertTrue(snapshot.changed(self.doc, None))
        moved = json.loads(json.dumps(self.doc))
        moved["sections"]["need"][0]["text"] = "Another request"
        self.assertTrue(snapshot.changed(moved, self.doc))

    def test_stale_without_a_running_engine(self):
        self.assertTrue(snapshot.stale(None))
        self.assertFalse(snapshot.stale(self.doc, NOW_MS + 60000))
        self.assertTrue(snapshot.stale(self.doc, NOW_MS + (snapshot.STALE + 1) * 1000))


class EngineWritesTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        for name, value in {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
                            "LOG": os.path.join(d, "focus.log")}.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.path = os.path.join(d, "queue.json")
        p = mock.patch.object(snapshot, "FILE", self.path)
        p.start()
        self.addCleanup(p.stop)
        self.app = appmod.App(desktop.Bridge(), headless=True)
        self.app.engine = object()  # this process runs the queue
        self.app.view = q.classify([sess("a", "waiting", entrypoint="claude-desktop", hostSessionId=LOCAL)],
                                   store.load_state(), dt.datetime.now(), self.app.cfg)

    def written(self):
        return os.path.getmtime(self.path), snapshot.read(self.path)

    def test_the_engine_writes_the_queue_when_it_changed_and_as_a_heartbeat(self):
        self.app._write_queue()
        first = snapshot.read(self.path)
        self.assertEqual(first["engine"], {"pid": os.getpid(), "mode": "service", "terminal": "desktop"})
        self.assertEqual(first["sections"]["need"][0]["link"], "claude://code/continue?session=" + LOCAL)
        self.assertEqual(first["top"], "a")
        os.remove(self.path)
        self.app._write_queue()                      # nothing changed: not written again
        self.assertFalse(os.path.exists(self.path))
        self.app.view["need"][0]["s"]["name"] = "renamed"
        self.app._write_queue()                      # a change: written at once
        self.assertEqual(snapshot.read(self.path)["sections"]["need"][0]["name"], "renamed")
        os.remove(self.path)
        self.app.last_queue["at"] -= (snapshot.HEARTBEAT + 1) * 1000
        self.app._write_queue()                      # the heartbeat: written although nothing changed
        self.assertTrue(os.path.exists(self.path))

    def test_a_write_that_fails_is_logged_once_and_tried_again(self):
        with mock.patch.object(snapshot, "write", side_effect=PermissionError("in use")) as write:
            self.app._write_queue()
            self.app._write_queue()
        self.assertEqual(write.call_count, 2)
        with open(store.LOG, encoding="utf-8") as f:
            self.assertEqual(f.read().count("queue.json not written"), 1)
        self.app._write_queue()
        self.assertEqual(snapshot.read(self.path)["top"], "a")

    def test_a_view_names_the_engine_it_reads(self):
        self.app.engine, self.app.remote = None, {"pid": 77, "mode": "service", "scoring": []}
        self.assertEqual(self.app.queue_doc()["engine"], {"pid": 77, "mode": "service", "terminal": "desktop"})


if __name__ == "__main__":
    unittest.main()

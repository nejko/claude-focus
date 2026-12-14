"""Deep snooze (Nejc's wish of 2026-12-14): a wait or a snooze that ends more
than "deep_after_days" from now leaves PENDING. The list shows one dim line
for it, l shows the rows under DEEP SNOOZE; in its last days it is in
PENDING again."""
import contextlib
import datetime as dt
import io
import os
import re
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import queue as q  # noqa: E402
from claude_focus import snapshot  # noqa: E402
from claude_focus.store import DEFAULT_CONFIG  # noqa: E402

DAY = 864e5
H = 3.6e6


def sess(sid, status="idle", pid=7):
    now = dt.datetime.now().timestamp() * 1000
    return {"sessionId": sid, "key": sid, "name": sid, "status": status, "cwd": "/x", "pid": pid,
            "statusSince": now - H}


def wait(days, check=False, **more):
    now = dt.datetime.now().timestamp() * 1000
    p = {"pid": 7, "until": now + days * DAY, "note": f"waits {days} days", "set_at": now}
    if check:
        p.update(check="true", every_min=60, last_check=now)
    p.update(more)
    return p


def classify(sessions, state, cfg=None):
    return q.classify(sessions, dict({"sessions": {}}, **state), dt.datetime.now(), cfg or DEFAULT_CONFIG)


class RulesTest(unittest.TestCase):
    def test_a_wait_of_more_than_a_week_is_deep_the_others_not(self):
        s = [sess("month"), sess("days"), sess("week")]
        v = classify(s, {"pending": {"month": wait(21, check=True), "days": wait(4, check=True),
                                     "week": wait(6.9)}})
        deep = {i["s"]["name"]: i["deep"] for i in v["pending"]}
        self.assertEqual(deep, {"month": True, "days": False, "week": False})
        self.assertEqual([i["s"]["name"] for i in v["pending"]][-1], "month")  # deep snooze last

    def test_a_check_wait_counts_by_its_deadline_not_its_next_check(self):
        v = classify([sess("a")], {"pending": {"a": wait(21, check=True)}})
        i = v["pending"][0]
        self.assertTrue(i["deep"])
        self.assertLess(i["wake"], i["back"])  # its next check is in an hour; it still checks

    def test_in_its_last_days_it_is_in_pending_again(self):
        self.assertFalse(classify([sess("a")], {"pending": {"a": wait(6)}})["pending"][0]["deep"])

    def test_your_own_long_snooze_is_deep(self):
        now = dt.datetime.now().timestamp() * 1000
        s = sess("a")
        e = {"snooze_until": now + 14 * DAY, "snooze_stamp": s["statusSince"], "snooze_note": "snoozed (in a month)"}
        v = classify([s], {"sessions": {"a": e}})
        self.assertTrue(v["pending"][0]["deep"])

    def test_a_snoozed_task_comes_back_at_the_snooze(self):
        now = dt.datetime.now().timestamp() * 1000
        s = sess("a")
        e = {"snooze_until": now + 2 * DAY, "snooze_stamp": s["statusSince"]}
        v = classify([s], {"sessions": {"a": e}, "pending": {"a": wait(30, needs="send the draft")}})
        i = v["pending"][0]
        self.assertFalse(i["deep"])  # its task is back in 2 days, though the wait runs 30
        self.assertAlmostEqual(i["back"], now + 2 * DAY, delta=1000)

    def test_a_task_for_later_comes_back_at_its_time(self):
        now = dt.datetime.now().timestamp() * 1000
        v = classify([sess("a")], {"pending": {"a": wait(30, needs="upload", needs_from=now + 10 * DAY)}})
        self.assertTrue(v["pending"][0]["deep"])
        self.assertAlmostEqual(v["pending"][0]["back"], now + 10 * DAY, delta=1000)

    def test_a_wait_without_a_deadline_is_never_deep(self):
        p = wait(1, check=True)
        p.pop("until")
        self.assertFalse(classify([sess("a")], {"pending": {"a": p}})["pending"][0]["deep"])

    def test_off(self):
        v = classify([sess("a")], {"pending": {"a": wait(60)}}, dict(DEFAULT_CONFIG, deep_after_days=0))
        self.assertFalse(v["pending"][0]["deep"])

    def test_the_setting_moves_the_line(self):
        v = classify([sess("a")], {"pending": {"a": wait(4)}}, dict(DEFAULT_CONFIG, deep_after_days=3))
        self.assertTrue(v["pending"][0]["deep"])


class ScreenTest(unittest.TestCase):
    def setUp(self):
        self.app = appmod.App(None)
        self.app.pane_of = lambda s: "p"
        self.app.cfg = dict(self.app.cfg, view="all", deep_after_days=7)
        self.sessions = [sess("soon"), sess("report"), sess("audit")]
        self.state = {"sessions": {}, "asks": {},
                      "pending": {"soon": wait(2), "report": wait(21, check=True), "audit": wait(40)}}
        self.app.sessions = self.sessions
        self.app.view = q.classify(self.sessions, self.state, dt.datetime.now(), self.app.cfg)
        self.app.view["terminals"] = []

    def names(self):
        return [i["s"]["name"] for sec, i in self.app.rows()]

    def screen(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "160", "LINES": "30"}), contextlib.redirect_stdout(out):
            self.app.render()
        return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out.getvalue())

    def test_pending_shows_only_the_near_wait_and_one_line_for_the_rest(self):
        self.assertEqual(self.names(), ["soon"])
        text = self.screen()
        self.assertRegex(text, r"PENDING\s+1 ")
        self.assertIn("┄ 2 in deep snooze: the first back: report", text)
        self.assertIn("l shows them", text)
        self.assertNotIn("DEEP SNOOZE", text)
        self.assertIn("1 pending", text)  # the title counts what the list shows
        self.assertRegex(self.app._keys_line(dt.datetime.now()), r"l\S*\s+\S*deep")

    def test_l_shows_them_under_their_own_title_and_hides_them_again(self):
        self.app.toggle_deep()
        self.assertEqual(self.names(), ["soon", "report", "audit"])  # the soonest back first
        text = self.screen()
        self.assertRegex(text, r"DEEP SNOOZE\s+2 ")
        self.assertNotIn("┄", text)
        self.assertRegex(text, r"in 2\dd\s+report")  # back in about 21 days, not at its next check
        self.app.sel = "report"
        self.app.toggle_deep()
        self.assertEqual(self.names(), ["soon"])
        self.assertIsNone(self.app.sel)  # the selection does not stay on a hidden row

    def test_l_with_nothing_in_deep_snooze_says_so(self):
        self.app.view["pending"] = [i for i in self.app.view["pending"] if not i["deep"]]
        self.app.toggle_deep()
        self.assertFalse(self.app.show_deep)
        self.assertIn("Nothing in deep snooze", self.app.msg)
        self.assertNotIn("deep", self.app._keys_line(dt.datetime.now()))

    def test_a_find_also_searches_deep_snooze(self):
        self.app.mode, self.app.query = "find", "aud"
        self.assertEqual(self.names(), ["audit"])

    def test_a_session_named_in_deep_snooze_is_shown(self):
        self.assertIsNone(self.app.select("audit"))  # claude-focus go | done | snooze audit
        self.assertTrue(self.app.show_deep)
        self.assertEqual(self.app.selected()[1]["s"]["name"], "audit")

    def test_one_deep_row_is_named_with_its_time(self):
        self.app.view["pending"] = [i for i in self.app.view["pending"] if i["s"]["name"] != "audit"]
        self.assertIn("┄ 1 in deep snooze: report until ", self.screen())

    def test_the_snapshot_keeps_them_out_of_pending(self):
        doc = snapshot.build(self.app.view, lambda s: ("terminal", None), {"pid": 1})
        self.assertEqual([r["name"] for r in doc["sections"]["pending"]], ["soon"])
        self.assertEqual([r["name"] for r in doc["sections"]["deep"]], ["report", "audit"])
        self.assertEqual((doc["counts"]["pending"], doc["counts"]["deep"]), (1, 2))
        row = doc["sections"]["deep"][0]
        self.assertEqual(row["kind"], "check")
        self.assertGreater(row["back"], row["wake"])


class PresetsTest(unittest.TestCase):
    def test_a_week_and_a_month(self):
        now = dt.datetime(2026, 12, 14, 10, 30)
        p = {k: (label, when) for k, label, when in q.snooze_presets(now)}
        self.assertEqual(p["5"], ("in a week", dt.datetime(2026, 12, 21, 9, 0)))
        self.assertEqual(p["6"], ("in a month", dt.datetime(2027, 1, 14, 9, 0)))

    def test_a_month_from_the_31st(self):
        self.assertEqual(q.next_month(dt.datetime(2027, 1, 31, 8, 0)), dt.datetime(2027, 2, 28, 8, 0))
        self.assertEqual(q.next_month(dt.datetime(2028, 1, 31, 8, 0)), dt.datetime(2028, 2, 29, 8, 0))
        self.assertEqual(q.next_month(dt.datetime(2026, 11, 30, 8, 0)), dt.datetime(2026, 12, 30, 8, 0))

    def test_weeks_typed(self):
        now = dt.datetime(2026, 12, 14, 10, 30)
        self.assertEqual(q.parse_when("+2w", now), now + dt.timedelta(weeks=2))


if __name__ == "__main__":
    unittest.main()

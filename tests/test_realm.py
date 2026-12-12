"""Work and personal sessions (Nejc's wish of 2026-12-11): the views All,
Work and Personal (key v), the model's sorting, and the user's choice (key w),
which holds for the session and its folder."""
import asyncio
import contextlib
import datetime as dt
import io
import os
import re
import time
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import queue as q  # noqa: E402
from claude_focus import realm, scorer, store  # noqa: E402

NOW_MS = time.time() * 1000


def sess(key, cwd, status="idle", ago_s=600):
    return {"key": key, "sessionId": key, "pid": 1, "name": key, "cwd": cwd, "status": status,
            "statusSince": NOW_MS - ago_s * 1000}


def score(priority=60):
    return {"priority": priority, "kind": "decision", "ask": "Choose one.", "effort_min": 2, "deadline": "",
            "pending_until": "", "level": 3, "level_p": 1.0, "company": "", "confidence": 1.0, "model": "jev"}


class RulesTest(unittest.TestCase):
    def test_the_users_choice_wins_then_the_folder_then_the_model(self):
        s = sess("a", "/w/home")
        state = {"sessions": {"a": {"realm": "work"}}}
        self.assertEqual(realm.of(state, s), ("work", "model"))
        state["realms"] = {"folders": {realm.folder("/w/home"): "personal"}}  # \w\home on Windows
        self.assertEqual(realm.of(state, s), ("personal", "you"))
        state["realms"]["sessions"] = {"a": "work"}
        self.assertEqual(realm.of(state, s), ("work", "you"))
        self.assertEqual(realm.of({"sessions": {}}, s), (None, None))

    def test_w_goes_away_from_the_model_then_the_other_then_back(self):
        s = sess("a", "/w/web")
        for model, cycle in (("work", ["personal", "work", None]), (None, ["work", "personal", None])):
            state = {"sessions": {"a": {"realm": model}} if model else {}}
            seen = []
            for _ in range(3):
                new = realm.next_choice(state, s)
                realm.set_choice(state, s, new)
                seen.append(new)
            self.assertEqual(seen, cycle, model)
            self.assertEqual(state["realms"], {"sessions": {}, "folders": {}})

    def test_the_choice_holds_for_the_folder(self):
        state = {"sessions": {}}
        realm.set_choice(state, sess("a", "/w/home/"), "personal")
        self.assertEqual(realm.of(state, sess("new", "/w/home")), ("personal", "you"))  # a new session there

    def test_views(self):
        self.assertTrue(realm.shows("work", "work"))
        self.assertFalse(realm.shows("personal", "work"))
        self.assertTrue(realm.shows(None, "personal"))  # not sorted yet: in every view
        self.assertTrue(realm.shows("personal", "all"))
        self.assertEqual([realm.next_view(v) for v in realm.VIEWS], ["work", "personal", "all"])


class ViewTest(unittest.TestCase):
    def setUp(self):
        self.app = appmod.App(None)
        self.app.pane_of = lambda s: "p"
        self.app.cfg = dict(self.app.cfg, view="all")
        self.sessions = [sess("job", "/w/client", ago_s=900), sess("house", "/w/home", ago_s=800),
                         sess("new", "/w/other", ago_s=700)]
        self.state = {"sessions": {"job": {"score": score(80), "realm": "work"},
                                   "house": {"score": score(70), "realm": "personal"},
                                   "new": {"score": score(60)}},
                      "pending": {}, "asks": {}}
        for k in ("job", "house", "new"):
            self.state["sessions"][k]["score"]["scored_for"] = next(s for s in self.sessions if s["key"] == k)["statusSince"]
        self.build()

    def build(self):
        self.app.sessions = self.sessions
        self.app.view = q.classify(self.sessions, self.state, dt.datetime.now(), self.app.cfg)
        self.app.view["terminals"] = [{"s": {"key": "pane:1", "name": "~"}, "e": {}, "score": None, "fresh": None,
                                       "pane": "1", "tty": "ttys001", "path": "~", "job": "zsh"}]

    def names(self):
        return [i["s"]["name"] for sec, i in self.app.rows()]

    def test_all_work_personal(self):
        self.assertEqual(self.names(), ["job", "house", "new", "~"])
        self.app.cfg["view"] = "work"
        self.assertEqual(self.names(), ["job", "new", "~"])  # new: not sorted yet, so in both
        self.app.cfg["view"] = "personal"
        self.assertEqual(self.names(), ["house", "new", "~"])

    def test_the_top_follows_the_view(self):
        self.app.cfg["view"] = "personal"
        self.assertEqual(self.app.selected()[1]["s"]["name"], "house")  # go to top, the hotkey, claude-focus go

    def test_a_session_named_outside_the_view_is_found(self):
        self.app.cfg["view"] = "work"
        self.assertIsNone(self.app.select("house"))
        self.assertEqual(self.app.selected()[1]["s"]["name"], "house")

    def test_the_tags(self):
        rows = {i["s"]["name"]: self.app._row_parts(sec, i)[3] for sec, i in self.app.rows() if sec != "terminals"}
        self.assertTrue(any("personal" in t for t in rows["house"]))
        self.assertFalse(any("work" in t for t in rows["job"]))  # work is the usual: no tag
        self.state["realms"] = {"sessions": {"job": "work"}}
        self.build()
        rows = {i["s"]["name"]: self.app._row_parts(sec, i)[3] for sec, i in self.app.rows() if sec != "terminals"}
        self.assertTrue(any("✎ work" in t for t in rows["job"]))

    def test_the_title_names_the_view_and_counts_it(self):
        self.app.cfg["view"] = "work"
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "160", "LINES": "30"}), contextlib.redirect_stdout(out):
            self.app.render()
        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out.getvalue())
        self.assertIn("CLAUDE FOCUS · WORK", text)
        self.assertIn("2 need you", text)  # job and new; house is personal


class KeysTest(unittest.TestCase):
    def setUp(self):
        store.ensure()
        store.update_state(lambda st: st.update(sessions={}, realms={}))
        self.app = appmod.App(None)
        self.app.cfg = dict(self.app.cfg, view="all")

    def test_v_steps_through_the_views_and_keeps_it(self):
        self.app.next_view()
        self.assertEqual((self.app.cfg["view"], store.load_config()["view"]), ("work", "work"))
        self.assertIn("View: Work", self.app.msg)
        self.app.next_view()
        self.app.next_view()
        self.assertEqual(store.load_config()["view"], "all")

    def test_w_sets_the_session_and_its_folder(self):
        store.update_state(lambda st: st["sessions"].__setitem__("a", {"realm": "work"}))
        item = {"s": sess("a", "/w/home")}
        self.app.set_realm(item)
        st = store.load_state()
        self.assertEqual(st["realms"], {"sessions": {"a": "personal"}, "folders": {realm.folder("/w/home"): "personal"}})
        self.assertEqual((item["realm"], item["realm_by"]), ("personal", "you"))
        self.assertIn("also for the sessions in", self.app.msg)
        self.app.set_realm(item)
        self.app.set_realm(item)
        self.assertEqual(store.load_state()["realms"], {"sessions": {}, "folders": {}})
        self.assertIn("the model chooses again (Work)", self.app.msg)


class SortTest(unittest.TestCase):
    def setUp(self):
        store.ensure()
        store.update_state(lambda st: st.update(sessions={}, realms={}))
        self.app = appmod.App(None)
        self.app.engine = True
        self.app.cfg = dict(self.app.cfg, realm_model="claude-haiku-5-5")
        self.app.sessions = [sess("a", "/w/home")]

    def run_once(self, answer):
        async def go():
            with mock.patch.object(realm, "classify", mock.AsyncMock(return_value=answer)) as c:
                self.app._schedule_realm(store.load_state())
                await asyncio.sleep(0.05)
                return c
        return asyncio.run(go())

    def test_the_model_sorts_a_session_once(self):
        c = self.run_once("personal")
        c.assert_called_once()
        self.assertEqual(store.load_state()["sessions"]["a"]["realm"], "personal")
        self.assertFalse(self.app.sorting)
        self.run_once("work").assert_not_called()  # sorted: not again

    def test_no_text_yet_tries_again_later(self):
        self.run_once(None)
        self.assertNotIn("realm", store.load_state()["sessions"].get("a", {}))
        self.run_once("work").assert_not_called()  # within realm.RETRY_S
        self.app.realm_tried["a"] -= realm.RETRY_S + 1
        self.run_once("work").assert_called_once()

    def test_a_choice_of_the_user_needs_no_model(self):
        store.update_state(lambda st: realm.set_choice(st, sess("x", "/w/home"), "work"))
        self.run_once("personal").assert_not_called()

    def test_no_model_no_sorting(self):
        self.app.cfg["realm_model"] = ""
        self.run_once("personal").assert_not_called()

    def test_classify_asks_the_model_with_the_text(self):
        s = sess("a", "/w/home")
        calls = []

        async def fake(prompt, system, schema, model, name, scoring=True):
            calls.append((prompt, system, model, scoring))
            return {"structured_output": {"realm": "personal"}}
        with mock.patch.object(realm.tabname, "first_prompt", return_value="Fix the heating timer"), \
                mock.patch.object(realm.sessions_mod, "last_assistant_text", return_value="Done."), \
                mock.patch.object(scorer, "_claude", fake):
            self.assertEqual(asyncio.run(realm.classify(s, {"realm_model": "m", "user_role": "a CEO"})), "personal")
        prompt, system, model, scoring = calls[0]
        self.assertIn("Fix the heating timer", prompt)
        self.assertIn("/w/home", prompt)
        self.assertIn("a CEO", system)
        self.assertEqual((model, scoring), ("m", False))  # a failure is not the scorer's trouble
        with mock.patch.object(realm.tabname, "first_prompt", return_value=None), \
                mock.patch.object(realm.sessions_mod, "last_assistant_text", return_value=""), \
                mock.patch.object(scorer, "_claude", fake):
            self.assertIsNone(asyncio.run(realm.classify(s, {"realm_model": "m"})))
        self.assertEqual(len(calls), 1)  # no text: no call


if __name__ == "__main__":
    unittest.main()

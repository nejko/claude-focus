"""herdr tabs that n opens: a number at first, then a name from the
session's first prompt (tabname.py, App._name_tabs)."""
import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import store, tabname  # noqa: E402


class PureTest(unittest.TestCase):
    def test_next_number(self):
        self.assertEqual(tabname.next_number([]), "1")
        self.assertEqual(tabname.next_number(["1", "2", "api", "4"]), "3")
        self.assertEqual(tabname.next_number(["Bančni izpiski", "1"]), "2")

    def test_tidy_and_fallback(self):
        self.assertEqual(tabname.tidy('  "Bančni izpiski."  '), "Bančni izpiski")
        self.assertEqual(tabname.tidy("Draft translation rights agreement"), "Draft translation")
        self.assertLessEqual(len(tabname.tidy("x" * 40)), tabname.MAX)
        self.assertEqual(tabname.fallback("preveri, ali sta obe stranki plačali"), "preveri ali sta")

    def test_first_prompt_is_the_users_own(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "s1.jsonl")
        lines = [{"type": "user", "isMeta": True, "message": {"content": "<local-command-caveat>…"}},
                 {"type": "user", "origin": {"kind": "human"}, "message": {"content": "/model opus"}},
                 {"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "<task-notification>"}},
                 {"type": "user", "origin": {"kind": "human"},
                  "message": {"content": [{"type": "text", "text": "Uvozi bančne izpiske za november"}]}},
                 {"type": "user", "origin": {"kind": "human"}, "message": {"content": "in še oktober"}}]
        with open(path, "w") as f:
            f.write("\n".join(json.dumps(x) for x in lines) + "\n")
        with mock.patch.object(tabname.sessions_mod, "transcript_path", return_value=path):
            self.assertEqual(tabname.first_prompt("/x", "s1"), "Uvozi bančne izpiske za november")
        with mock.patch.object(tabname.sessions_mod, "transcript_path", return_value=None):
            self.assertIsNone(tabname.first_prompt("/x", "s1"))

    def test_label_from_the_model_or_the_first_words(self):
        reply = {"structured_output": {"label": "Bančni izpiski"}, "total_cost_usd": 0.0003}
        with mock.patch.object(tabname.scorer, "_claude", mock.AsyncMock(return_value=reply)), \
                mock.patch.object(tabname.costs, "record"):
            self.assertEqual(asyncio.run(tabname.label_for("Uvozi bančne izpiske", "claude-haiku-5-5", "x")),
                             "Bančni izpiski")
        tabname.scorer.last_error = "jev: timeout"
        with mock.patch.object(tabname.scorer, "_claude", mock.AsyncMock(return_value=None)):
            self.assertEqual(asyncio.run(tabname.label_for("Uvozi bančne izpiske", "claude-haiku-5-5", "x")),
                             "Uvozi bančne izpiske")
        self.assertEqual(tabname.scorer.last_error, "jev: timeout")  # not the scorer's error
        tabname.scorer.last_error = None
        self.assertEqual(asyncio.run(tabname.label_for("Uvozi bančne izpiske", "", "x")), "Uvozi bančne izpiske")


class FakeHerdr:
    """The parts of the herdr bridge that tab names use."""
    label, profiles = "herdr", False

    def __init__(self):
        self.labels = {"w1:t1": "1"}
        self.panes = {"w1:p1": {"tab_id": "w1:t1", "workspace_id": "w1", "focused": True}}
        self.renamed, self.created = [], []

    async def tab_labels(self, workspace=None):
        return dict(self.labels)

    def active_workspace(self):
        return "w1"

    async def new_terminal(self, label=None):
        self.created.append(label)
        self.labels["w1:t2"] = label
        self.panes["w1:p9"] = {"tab_id": "w1:t2", "workspace_id": "w1"}
        return "w1:p9"

    def tab_of(self, pane):
        return self.panes[pane]["tab_id"]

    def tab_panes(self, tab):
        return [p for p, r in self.panes.items() if r["tab_id"] == tab]

    async def rename_tab(self, tab, label):
        self.renamed.append((tab, label))
        self.labels[tab] = label
        return True

    def pane_of(self, s):
        return s.get("pane")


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
        self.app.bridge = FakeHerdr()
        self.app.cfg = dict(store.DEFAULT_CONFIG)

    def open_tab(self):
        term = {"new": True, "pane": None, "tty": "a new tab", "path": "~", "job": "",
                "s": {"key": "pane:new", "name": "a new tab"}}
        return asyncio.run(self.app._open_new(term))

    def name_tabs(self):
        async def run():
            await self.app._name_tabs(store.load_state())
            await asyncio.sleep(0.05)  # the naming runs as its own task
        asyncio.run(run())

    def test_n_opens_a_numbered_tab_and_names_it_after_the_first_prompt(self):
        term = self.open_tab()
        self.assertEqual(term["pane"], "w1:p9")
        self.assertEqual(self.app.bridge.created, ["2"])  # tab 1 exists
        self.assertEqual(store.load_state()["tab_names"]["w1:t2"]["label"], "2")
        self.name_tabs()  # no session in it yet: nothing
        self.assertEqual(self.app.bridge.renamed, [])
        self.app.live = [{"sessionId": "s1", "key": "s1", "pid": 5, "cwd": "/x", "name": "x-3c",
                          "nameSource": "derived", "pane": "w1:p9"}]
        with mock.patch.object(tabname, "first_prompt", return_value=None):
            self.name_tabs()  # a session, but no prompt yet
        self.assertEqual(self.app.bridge.renamed, [])
        with mock.patch.object(tabname, "first_prompt", return_value="Uvozi bančne izpiske za november"), \
                mock.patch.object(tabname, "label_for", mock.AsyncMock(return_value="Bančni izpiski")):
            self.name_tabs()
        self.assertEqual(self.app.bridge.renamed, [("w1:t2", "Bančni izpiski")])
        self.assertNotIn("w1:t2", store.load_state()["tab_names"])  # done: never renamed again

    def test_the_name_the_user_gave_the_session_wins(self):
        self.open_tab()
        self.app.live = [{"sessionId": "s1", "key": "s1", "pid": 5, "cwd": "/x", "name": "cashflow-report",
                          "nameSource": "user", "pane": "w1:p9"}]
        self.name_tabs()
        self.assertEqual(self.app.bridge.renamed, [("w1:t2", "cashflow-report")])

    def test_a_tab_the_user_renamed_or_closed_is_left_alone(self):
        self.open_tab()
        self.app.bridge.labels["w1:t2"] = "moj tab"
        self.app.live = [{"sessionId": "s1", "key": "s1", "pid": 5, "cwd": "/x", "name": "x", "pane": "w1:p9"}]
        self.name_tabs()
        self.assertEqual(self.app.bridge.renamed, [])
        self.assertNotIn("w1:t2", store.load_state()["tab_names"])
        self.open_tab()
        del self.app.bridge.labels["w1:t2"]  # closed
        self.name_tabs()
        self.assertEqual(store.load_state()["tab_names"], {})

    def test_off_and_on_iterm(self):
        self.app.cfg["tab_names"] = False
        self.open_tab()
        self.assertEqual(self.app.bridge.created, [None])
        self.assertEqual(store.load_state().get("tab_names") or {}, {})


if __name__ == "__main__":
    unittest.main()

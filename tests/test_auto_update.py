"""auto_update: the engine installs a new version by itself, at night or
right after it started, never while a session works (update.auto_due,
App._auto_update), and the new engine opens the focus screen again."""
import asyncio
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import store, update  # noqa: E402

NOW_MS = time.time() * 1000


class DueTest(unittest.TestCase):
    def due(self, v="9.0.0", kind="uv", busy=False, hour=3, age=3600, state=None):
        return update.auto_due(state or {}, v, kind, busy, hour, age, NOW_MS)

    def test_when(self):
        self.assertTrue(self.due())                   # at night
        self.assertFalse(self.due(hour=14))           # in the day ...
        self.assertTrue(self.due(hour=14, age=60))    # ... unless the engine has just started (a logon)
        self.assertFalse(self.due(busy=True))         # never while a session works
        self.assertFalse(self.due(kind="checkout"))   # a checkout pulls
        self.assertFalse(self.due(kind="pip"))        # no command to update it with
        self.assertFalse(self.due(v=update.__version__))  # nothing newer

    def test_a_failed_try_waits(self):
        st = {"update": {"auto_version": "9.0.0", "auto_at": NOW_MS - 3600_000}}
        self.assertFalse(self.due(state=st))
        st["update"]["auto_at"] = NOW_MS - (update.AUTO_RETRY_H + 1) * 3.6e6
        self.assertTrue(self.due(state=st))
        self.assertTrue(self.due(v="9.0.1", state={"update": {"auto_version": "9.0.0", "auto_at": NOW_MS}}))

    def test_relaunch_only_soon_after(self):
        self.assertEqual(update.relaunch_due({"update": {"relaunch": {"pane": "w1:p3", "at": NOW_MS - 60_000}}},
                                             NOW_MS), "w1:p3")
        self.assertIsNone(update.relaunch_due({"update": {"relaunch": {"pane": "w1:p3", "at": 1}}}, NOW_MS))
        self.assertIsNone(update.relaunch_due({}, NOW_MS))


class ScriptTest(unittest.TestCase):
    def test_posix(self):
        with mock.patch.object(update.system, "WINDOWS", False), \
                mock.patch.object(update.shutil, "which", lambda c: "/bin/" + c):
            text = update.script("uv", ["/bin/claude-focus", "setup", "--yes"])
        self.assertIn("/bin/uv tool install claude-focus@latest || echo 'install failed", text)
        self.assertIn("; /bin/claude-focus setup --yes )", text)  # setup also after a failed install
        self.assertIn(">> ", text)

    def test_windows_retries_and_logs(self):
        with mock.patch.object(update.system, "WINDOWS", True), \
                mock.patch.object(update.shutil, "which", lambda c: "C:\\Users\\ana\\.local\\bin\\" + c + ".exe"):
            text = update.script("uv", ["C:\\Users\\ana\\.local\\bin\\claude-focus.exe", "setup", "--yes"])
        self.assertIn("for ($i = 0; $i -lt 5 -and -not $ok; $i++) { Start-Sleep 6; & "
                      "'C:\\Users\\ana\\.local\\bin\\uv.exe' 'tool' 'install' 'claude-focus@latest'", text)
        self.assertIn("old version' }; & 'C:\\Users\\ana\\.local\\bin\\claude-focus.exe' 'setup' '--yes'",
                      text)  # setup also after a failed install
        self.assertTrue(text.rstrip().endswith("update.log' -Append -Encoding utf8"))

    def test_a_test_source(self):
        with mock.patch.dict(os.environ, {update.SOURCE_ENV: "C:\\w\\claude_focus-0.2.0-py3-none-any.whl"}):
            self.assertEqual(update.commands("uv"),
                             [["uv", "tool", "install", "--force", "C:\\w\\claude_focus-0.2.0-py3-none-any.whl"]])
        self.assertEqual(update.commands("uv"), update.COMMANDS["uv"])


class ConfigBomTest(unittest.TestCase):
    def test_a_config_with_a_byte_order_mark_is_read(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "config.json")
        with open(path, "w", encoding="utf-8-sig") as f:  # as Windows PowerShell 5.1 writes it
            json.dump({"auto_update": True, "user_name": "Ana"}, f)
        self.assertEqual(store._read(path, {}), {"auto_update": True, "user_name": "Ana"})


class EngineTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        names = {"DIR": d, "STATE": os.path.join(d, "state.json"), "LOCK": os.path.join(d, ".lock"),
                 "LOG": os.path.join(d, "focus.log"), "PRIORITIES": os.path.join(d, "p.md")}
        for name, value in names.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.tui = os.path.join(d, "tui.json")
        p = mock.patch.object(appmod, "TUI_FILE", self.tui)
        p.start()
        self.addCleanup(p.stop)
        self.app = appmod.App(None, headless=True)  # the service
        self.app.cfg = dict(store.DEFAULT_CONFIG, auto_update=True)
        self.app.install, self.app.update_v, self.app.live = "uv", "9.0.0", []
        self.app.bridge = mock.Mock(send_text=mock.AsyncMock(return_value=True),
                                    pane_info=mock.AsyncMock(return_value=[("w1:p3", "api:1", None, "~", "powershell")]))
        self.spawn = mock.patch.object(appmod.update, "spawn").start()
        self.addCleanup(mock.patch.stopall)

    def test_installs_closes_the_focus_screen_and_ends_on_windows(self):
        with open(self.tui, "w") as f:
            json.dump({"pid": 4242, "session": "w1:p3"}, f)
        alive = iter([True, False])
        windows = mock.Mock(WINDOWS=True, pid_alive=lambda pid: next(alive, False))  # app's view only
        with mock.patch.object(appmod, "system", windows), \
                mock.patch("claude_focus.winservice.stop_supervisor") as stop, \
                mock.patch.object(appmod.update, "auto_due", return_value=True):
            with self.assertRaises(SystemExit):
                asyncio.run(self.app._auto_update(store.load_state()))
        stop.assert_called_once()
        self.spawn.assert_called_once_with("uv")
        sent = [c.args[1] for c in self.app.bridge.send_text.await_args_list]
        self.assertEqual(sent, ["\x1b", "q"])
        rec = store.load_state()["update"]
        self.assertEqual((rec["auto_version"], rec["relaunch"]["pane"]), ("9.0.0", "w1:p3"))

    def test_never_from_a_focus_window(self):
        self.app.headless = False
        with mock.patch.object(appmod.update, "auto_due", return_value=True):
            asyncio.run(self.app._auto_update(store.load_state()))
        self.spawn.assert_not_called()

    def test_not_while_a_session_works_or_when_off(self):
        self.app.live = [{"status": "busy"}]
        with mock.patch.object(appmod.dt, "datetime") as fake_dt:
            fake_dt.now.return_value = mock.Mock(hour=3)
            asyncio.run(self.app._auto_update(store.load_state()))
        self.spawn.assert_not_called()
        self.app.live, self.app.cfg["auto_update"] = [], False
        asyncio.run(self.app._auto_update(store.load_state()))
        self.spawn.assert_not_called()

    def test_setup_does_not_open_a_second_focus_screen_after_an_update(self):
        from claude_focus import setup
        store.update_state(lambda st: st.__setitem__("update", {"relaunch": {"pane": "w1:p3",
                                                                             "at": int(time.time() * 1000)}}))
        s = setup.Setup(yes=True)
        with mock.patch.object(setup, "_open_focus_window") as opened, mock.patch("builtins.print"):
            s.focus_window("herdr", True, {})
        opened.assert_not_called()

    def test_u_on_windows_installs_in_the_background_and_quits(self):
        self.app.update_v = "9.0.0"
        self.app.bridge.own_pane = lambda: "w1:p3"
        with mock.patch.object(appmod, "system", mock.Mock(WINDOWS=True)), \
                mock.patch.object(appmod.update, "update_detached") as detached:
            with self.assertRaises(SystemExit):  # this screen quits; the new service opens it again
                asyncio.run(self.app.run_update())
        detached.assert_called_once_with("uv", "w1:p3")

    def test_update_detached_keeps_the_pane_and_stops_the_service_on_windows(self):
        with mock.patch.object(update, "system", mock.Mock(WINDOWS=True)), \
                mock.patch("claude_focus.winservice.stop") as stop:
            update.update_detached("uv", "w1:p3")
        self.spawn.assert_called_once_with("uv")
        stop.assert_called_once()
        self.assertEqual(store.load_state()["update"]["relaunch"]["pane"], "w1:p3")

    def test_the_new_engine_opens_the_focus_screen_again(self):
        store.update_state(lambda st: st.__setitem__("update", {"relaunch": {"pane": "w1:p3",
                                                                             "at": int(time.time() * 1000)}}))
        asyncio.run(self.app._relaunch_focus(store.load_state()))
        (pane, line), = [c.args for c in self.app.bridge.send_text.await_args_list]
        self.assertEqual(pane, "w1:p3")
        self.assertTrue(line.startswith("\x1bSet-Location") and "claude-focus" in line)  # PowerShell
        self.assertNotIn("relaunch", store.load_state()["update"])
        asyncio.run(self.app._relaunch_focus(store.load_state()))  # once
        self.assertEqual(len(self.app.bridge.send_text.await_args_list), 1)


if __name__ == "__main__":
    unittest.main()

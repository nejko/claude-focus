"""⌘Tab to iTerm2 opens the focus screen, not the window that was in front
last (config "cmd_tab_home", Nejc's wish of 2026-12-08). A click on a window
or the Dock, and claude-focus's own go, are left as they are."""
import asyncio
import os
import time
import unittest

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402

try:
    from claude_focus import iterm  # noqa: E402
except ImportError:  # iterm2 is a macOS dependency
    iterm = None


@unittest.skipIf(iterm is None, "iterm2 is a macOS dependency")
class KeyboardReturnTest(unittest.TestCase):
    def test_from_the_keyboard(self):
        self.assertTrue(iterm.keyboard_return(None, 40.0))
        self.assertTrue(iterm.keyboard_return(60.0, 2.0))

    def test_a_click_on_a_window_or_the_dock(self):
        self.assertFalse(iterm.keyboard_return(None, 0.2))

    def test_right_after_claude_focus_brought_a_window(self):
        self.assertFalse(iterm.keyboard_return(0.5, 40.0))

    def test_unknown_click_time_leaves_it(self):
        self.assertFalse(iterm.keyboard_return(None, None))

    def test_go_marks_its_own_activation(self):
        iterm.note_went()
        self.assertLess(iterm.since_went(), 1.0)
        old = time.time() - 60
        os.utime(iterm.WENT_FILE, (old, old))
        self.assertGreater(iterm.since_went(), 59)

    def test_the_click_time_reads(self):
        t = iterm.since_click()
        self.assertTrue(t is None or t >= 0)


class Bridge:
    def __init__(self, focused):
        self.focused, self.brought = focused, 0

    def own_pane(self):
        return "own"

    async def has_focus(self, sid):
        return self.focused

    async def activate_own(self):
        self.brought += 1


class HomeTest(unittest.TestCase):
    def home(self, on=True, focused=False):
        bridge = Bridge(focused)
        app = appmod.App(bridge, passive=True)
        app.cfg["cmd_tab_home"] = on
        asyncio.run(app._home_on_return())
        return bridge.brought

    def test_it_brings_the_focus_screen(self):
        self.assertEqual(self.home(), 1)

    def test_not_when_it_is_in_front_already(self):
        self.assertEqual(self.home(focused=True), 0)

    def test_off_by_default_and_when_turned_off(self):
        from claude_focus import store
        self.assertIs(store.DEFAULT_CONFIG["cmd_tab_home"], False)
        self.assertEqual(self.home(on=False), 0)


if __name__ == "__main__":
    unittest.main()

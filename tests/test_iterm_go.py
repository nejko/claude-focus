"""go from another app: iTerm2 finishes its activation only after the call
returns and then raises the window that was key before. A card clicked in
Claude Desktop showed another window first, the second click the right one
(2026-11-26). go now checks that the tab's window is in front, and orders it
front again until it is."""
import asyncio
import unittest

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

try:
    from claude_focus import iterm  # noqa: E402
except ImportError:  # iterm2 is a macOS dependency
    iterm = None


class Window:
    def __init__(self, wid):
        self.window_id, self.current_tab = wid, None


class Tab:
    def __init__(self, app, tid, window):
        self.app, self.tab_id, self.window, self.sessions = app, tid, window, []
        window.current_tab = self
        self.current_session = None

    async def async_activate(self, order_window_front=True):
        self.app.order(self.window)


class Session:
    def __init__(self, tab, sid):
        self.tab, self.session_id = tab, sid
        tab.sessions.append(self)
        tab.current_session = self

    async def async_activate(self, select_tab=True, order_window_front=True):
        self.tab.app.order(self.tab.window)


class App:
    """An app that is not active: ordering a window front changes nothing
    on the screen and not its key window; an activation completes at the next
    refresh and raises the key window it has then."""
    def __init__(self):
        self.old, self.target = Window("w-old"), Window("w-target")
        self.key = self.current_window = self.old
        self.app_active, self.activating = False, False
        Tab(self, "t-old", self.old)
        self.tab = Tab(self, "t-target", self.target)
        self.session = Session(self.tab, "s-target")

    def order(self, window):
        if self.app_active:
            self.key = self.current_window = window

    async def async_activate(self, raise_all_windows=False, ignoring_other_apps=True):
        self.activating = True

    async def async_refresh_focus(self):
        if self.activating:
            self.activating, self.app_active, self.current_window = False, True, self.key

    def get_tab_by_id(self, tid):
        return self.tab if tid == "t-target" else None

    def get_session_by_id(self, sid):
        return self.session if sid == "s-target" else None

    def get_window_and_tab_for_session(self, s):
        return s.tab.window, s.tab


@unittest.skipIf(iterm is None, "iterm2 is not installed (macOS only)")
class GoTest(unittest.TestCase):
    def bridge(self):
        b = iterm.Bridge(None)
        b.app = App()
        b._known = {"s-target": {"tab_id": "t-target", "session": b.app.session}}

        async def not_maximized():
            return False
        b._maximized = not_maximized
        return b

    def test_the_target_window_ends_in_front(self):
        b = self.bridge()
        self.assertTrue(asyncio.run(b.go("s-target")))
        asyncio.run(b.app.async_refresh_focus())
        self.assertTrue(b.app.app_active)
        self.assertEqual(b.app.current_window.window_id, "w-target")

    def test_the_focus_window_comes_back_the_same_way(self):
        b = self.bridge()
        orig = iterm.own_pane
        iterm.own_pane = lambda: "s-target"
        try:
            asyncio.run(b.activate_own())
        finally:
            iterm.own_pane = orig
        self.assertEqual(b.app.current_window.window_id, "w-target")

import asyncio
import contextlib
import io
import os
import re
import shlex
import shutil
import tempfile
import time
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import app as appmod  # noqa: E402
from claude_focus import look  # noqa: E402

try:
    from claude_focus import iterm  # noqa: E402
except ImportError:  # Windows: no iTerm2
    iterm = None
from claude_focus.themes import NORTON  # noqa: E402

STAMP = 1790915096936
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def need(name, ask, reason="", eff=50.0):
    s = {"sessionId": name, "key": name, "name": name, "pid": 1, "status": "idle", "statusSince": STAMP}
    sc = {"priority": 50, "kind": "decision", "ask": ask, "effort_min": 1, "reason": reason}
    return {"s": s, "e": {}, "score": sc, "fresh": sc, "eff": eff, "base": 50, "waited_h": 1.0}


def pending(name, note):
    s = {"sessionId": name, "key": name, "name": name, "pid": 1, "status": "idle", "statusSince": STAMP}
    p = {"until": STAMP + 3600000, "check": "curl -s https://example.com/status | grep -q done", "every_min": 10,
         "last_check": STAMP, "last_rc": 1, "note": note}
    return {"s": s, "e": {}, "score": None, "fresh": None, "pending": p, "wake": STAMP + 600000, "why": note}


def terminal(sid, tty, path="~"):
    return {"s": {"key": "pane:" + sid, "name": os.path.basename(path)}, "e": {}, "score": None,
            "fresh": None, "pane": sid, "tty": tty, "path": path, "job": "zsh"}


class LayoutTest(unittest.TestCase):
    def setUp(self):
        self.app = appmod.App(None)
        self.app.pane_of = lambda s: "pane"
        self.short = need("short", "Send it?")
        self.long = pending("long", "a very long note " * 30)

    def screen(self, items=(), selected=None, lines=40, terminals=(), raw=False):
        self.app.view = {"need": [i for i in items if "pending" not in i], "todo": [], "working": [],
                         "pending": [i for i in items if "pending" in i], "free": [], "terminals": list(terminals)}
        self.app.sel, self.app.last_frame = selected, None
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "120", "LINES": str(lines)}), \
                contextlib.redirect_stdout(out):
            self.app.render()
        lines = out.getvalue().replace("\033[K", "").split("\n")
        return lines if raw else [ANSI.sub("", x) for x in lines]

    def rows_at(self, screen, names):
        """The line of each name's row."""
        found = {}
        for i, line in enumerate(screen):
            for n in names:
                if f" {n} " in line[:60]:
                    found.setdefault(n, i)
        return found

    def test_rows_stay_in_place_when_the_selection_changes(self):
        items = [self.short, self.long]
        a, b = self.screen(items, "short"), self.screen(items, "long")
        self.assertEqual(self.rows_at(a, ["short", "long"]), self.rows_at(b, ["short", "long"]))
        self.assertEqual(len(a), len(b))

    def test_no_card_under_the_list(self):
        # The card between the two rules went unread; the list is all.
        screen = self.screen([self.short], "short")
        self.assertEqual(sum("Send it?" in x for x in screen), 1)
        self.assertEqual(sum(x.startswith("─") for x in screen), 1)  # one rule, above the keys

    def test_a_long_scrolled_list_keeps_its_rows_too(self):
        items = [need(f"s{n:02}", "Short?") for n in range(30)] + [self.long]
        a, b = self.screen(items, "s05", lines=30), self.screen(items, "s06", lines=30)
        self.assertEqual(self.rows_at(a, ["s00", "s05"]), self.rows_at(b, ["s00", "s05"]))

    def test_a_long_list_scrolls_to_the_selected_row(self):
        items = [need(f"s{n:02}", "Short?") for n in range(40)]
        screen = self.screen(items, "s39", lines=30)
        self.assertIn("s39", self.rows_at(screen, ["s39"]))
        self.assertTrue(any("more lines" in x for x in self.screen(items, "s00", lines=30)))

    def test_the_keys_are_the_last_line_of_the_screen(self):
        for items in ([self.short], [need(f"s{n:02}", "Short?") for n in range(40)]):
            screen = self.screen(items, lines=30)
            self.assertEqual(len(screen), 30)
            self.assertIn("go", screen[-1])
            self.assertIn("select", screen[-1])
            self.assertTrue(screen[-2].startswith("─"))

    def test_a_score_of_an_earlier_state_is_not_shown(self):
        # claude-focus-f3, 2026-10-13 10:28: the score named the question the user
        # had answered at 10:27:31; the new state was not scored yet.
        item = dict(need("f3", "The focus window needs a restart for this.", reason="r"), fresh=None)
        screen = self.screen([item], "f3")
        self.assertFalse(any("needs a restart" in x for x in screen))
        self.assertIn("scoring...", screen[self.rows_at(screen, ["f3"])["f3"]])

    def test_a_shell_session_in_need_you_says_so(self):
        item = need("pick", "Pick a design on the page")
        item["s"]["status"] = "shell"
        screen = self.screen([item, self.short], "pick")
        rows = self.rows_at(screen, ["pick", "short"])
        self.assertIn("◌ shells  Pick a design on the page", screen[rows["pick"]])
        self.assertNotIn("shells", screen[rows["short"]])

    def test_a_session_being_scored_says_scoring(self):
        item = dict(need("fresh", "old ask"), scoring=True)
        self.app.view = {"need": [], "todo": [], "working": [item], "pending": [], "free": [], "terminals": []}
        self.app.sel, self.app.last_frame = None, None
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "120", "LINES": "30"}), contextlib.redirect_stdout(out):
            self.app.render()
        screen = [ANSI.sub("", x) for x in out.getvalue().replace("\033[K", "").split("\n")]
        row = screen[self.rows_at(screen, ["fresh"])["fresh"]]
        self.assertIn("◐", row)
        self.assertIn("scoring", row)
        self.assertNotIn("old ask", row)

    def test_a_seen_report_says_seen(self):
        item = dict(need("rep", "Deployed; the site is live"), seen=True, why="Deployed; the site is live")
        self.app.view = {"need": [], "todo": [], "working": [], "pending": [], "free": [item], "terminals": []}
        self.app.sel, self.app.last_frame = None, None
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "120", "LINES": "30"}), contextlib.redirect_stdout(out):
            self.app.render()
        screen = [ANSI.sub("", x) for x in out.getvalue().replace("\033[K", "").split("\n")]
        self.assertIn("seen", screen[self.rows_at(screen, ["rep"])["rep"]])

    def test_green_title_bar_only_while_the_window_has_the_keys(self):
        for focused in (True, False):
            self.app.focused = focused
            title = self.screen([self.short], raw=True)[0]
            self.assertEqual(appmod.FOCUS_BAR in title, focused)
            if focused:  # the bar fills the whole line (the screen is 119 columns wide)
                self.assertEqual(len(ANSI.sub("", title)), 119)

    def test_todo_row_shows_the_task_and_the_wait(self):
        item = dict(need("vendor-mail", "x"), needs="Review and send the draft", pending={"until": STAMP},
                    wake=STAMP, why="the CSV export")
        line = ANSI.sub("", self.app.row("todo", item, 300))
        self.assertIn("vendor-mail", line)
        self.assertIn("Review and send the draft", line)
        self.assertIn("then it waits for: the CSV export", line)

    def test_todos_have_their_own_section_and_are_selected_only_after_need_you(self):
        todo = dict(need("partner-call", "x"), needs="Accept the invitation", pending={"until": STAMP},
                    wake=STAMP, why="call on Friday")
        self.app.view = {"need": [self.short], "todo": [todo], "working": [], "pending": [], "free": []}
        self.app.sel = None
        self.assertEqual(self.app.selected()[0], "need")
        self.app.view["need"] = []
        self.assertEqual(self.app.selected(), ("todo", todo))
        self.app.view["need"] = [self.short]
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "120", "LINES": "40"}), contextlib.redirect_stdout(out):
            self.app.last_frame = None
            self.app.render()
        screen = [ANSI.sub("", x).strip() for x in out.getvalue().replace("\033[K", "").split("\n")]
        heads = [n for n, x in enumerate(screen) if x.startswith(("NEED YOU", "YOUR TO-DOS"))]
        self.assertEqual([screen[n].split()[0] for n in heads], ["NEED", "YOUR"])
        self.assertTrue(any("partner-call" in x and "Accept the invitation" in x for x in screen))

    def test_every_line_fits_the_width(self):
        woke = dict(need("w", "word " * 80), woke={"reason": "the time came", "why_not": "a draft", "at": STAMP})
        screen = self.screen([woke, self.long, need("x" * 60, "y")], "w", terminals=[terminal("a", "ttys002")])
        self.assertTrue(all(len(x) <= 119 for x in screen))

    def test_selected_row_is_highlighted_over_the_full_width(self):
        raw = self.screen([self.short, need("other", "Other?")], "other", raw=True)
        line = next(x for x in raw if " other " in ANSI.sub("", x))
        self.assertTrue(line.startswith("\033[48;2;"))  # a background color from the first column
        self.assertEqual(len(ANSI.sub("", line)), 119)
        self.assertTrue(ANSI.sub("", line).startswith("▌"))

    def test_priority_bar_length_follows_the_priority(self):
        for eff, cells in ((100, "████████"), (50, "████"), (0, "")):
            line = ANSI.sub("", self.app.row("need", need("n", "?", eff=eff), 200))
            self.assertIn(f"{eff:>3} {cells:<8}", line)

    def test_free_terminals_have_their_own_section_at_the_end(self):
        terms = [terminal("a", "ttys002"), terminal("b", "ttys009", "~/Projects/hotel-website")]
        screen = [x.strip() for x in self.screen([self.short, self.long], terminals=terms)]
        heads = [x.split()[0] for x in screen if x.startswith(("NEED", "PENDING", "AVAILABLE"))]
        self.assertEqual(heads, ["NEED", "PENDING", "AVAILABLE"])
        row = next(x for x in screen if "ttys009" in x)
        self.assertIn("hotel-website", row)
        self.assertIn("~/Projects/hotel-website", row)

    def test_every_row_shows_its_folder_in_one_column(self):
        a, b = need("api", "Deploy?"), pending("docs", "the tag")
        a["s"]["cwd"] = os.path.expanduser("~/code/api")
        b["s"]["cwd"] = "/srv/docs-site"
        screen = self.screen([a, b], terminals=[terminal("t", "ttys002", "~/code/web")])
        rows = [next(x for x in screen if f" {n} " in x[:60]) for n in ("api", "docs", "web")]
        cols = [x.index(p) for x, p in zip(rows, ("~/code/api", "/srv/docs-site", "~/code/web"))]
        self.assertEqual(len(set(cols)), 1)  # one column, after the name
        self.assertLess(rows[0].index("api"), cols[0])
        self.assertEqual(rows[2].count("~/code/web"), 1)  # not again in the text

    def test_working_row_names_its_folder_once(self):
        w = need("builder", "x")
        w["s"].update(status="busy", cwd=os.path.expanduser("~/code/builder"))
        self.app.view = {"working": [w]}
        wide = ANSI.sub("", self.app.row("working", w, 200))
        self.assertEqual(wide.count("~/code/builder"), 1)
        narrow = ANSI.sub("", self.app.row("working", w, 90))  # no folder column: the text names it
        self.assertEqual(narrow.count("~/code/builder"), 1)

    def test_a_long_folder_keeps_its_end(self):
        item = need("deep", "?")
        item["s"]["cwd"] = "/very/long/" + "x" * 60 + "/the-project"
        self.app.view = {"need": [item]}
        line = ANSI.sub("", self.app.row("need", item, 300))
        self.assertIn("…" + ("x" * 60 + "/the-project")[-(appmod.PATH_CELLS - 1):] + "  ", line)

    def test_nothing_needs_you(self):
        screen = self.screen([self.long], terminals=[terminal("a", "ttys002")])
        self.assertTrue(any("Nothing needs you now." in x for x in screen))
        self.assertFalse(any("Nothing needs you now." in x for x in self.screen([self.short])))

    def test_restore_list_shows_above_the_keys(self):
        self.app.mode = "restore"
        self.app.restore_lines = ["Last layout before iTerm2 restarted: 2 to open.", "  open  backend"]
        screen = self.screen([self.short])
        keys = next(n for n, x in enumerate(screen) if "open them" in x)
        self.assertEqual(screen[keys - 3:keys - 1], ["  Last layout before iTerm2 restarted: 2 to open.",
                                                     "    open  backend"])

    def test_light_theme_has_its_own_colors(self):
        self.app.pal = look.palette("light highContrast")
        raw = "\n".join(self.screen([self.short], "short", raw=True))
        self.assertIn(look.bg(look.mix(look.LIGHT["need"], look.LIGHT["bg"], 0.16)), raw)


class ThemeTest(unittest.TestCase):
    """Themes (config "theme", key t): the default one, and Norton Commander."""

    setUp, screen = LayoutTest.setUp, LayoutTest.screen

    def test_palettes(self):
        self.assertIs(look.palette("dark"), look.DARK)
        self.assertIs(look.palette("light", "default"), look.LIGHT)
        self.assertIs(look.palette("light", "norton"), NORTON)  # blue in a light terminal too
        self.assertIs(look.palette("dark", "no-such-theme"), look.DARK)

    def keys(self, *keys):
        for k in keys:
            asyncio.run(self.app.on_key(k))

    def test_t_shows_the_next_theme_and_enter_keeps_it(self):
        self.app.flash = mock.Mock()
        self.assertEqual(self.app.cfg["theme"], "default")
        self.keys("t")
        self.assertEqual((self.app.mode, self.app.cfg["theme"], self.app.pal), ("themes", "norton", NORTON))
        self.assertEqual(appmod.store.load_config()["theme"], "default")  # only shown so far
        screen = self.screen([self.short], "short", lines=30)
        self.assertIn(f"Theme 2/{len(look.THEMES)}: norton", screen[-1])
        self.assertIn("back to default", screen[-1])
        self.keys("t", "\x1b[A", "\r")  # the next one, back again, keep
        self.assertEqual((self.app.mode, appmod.store.load_config()["theme"]), ("main", "norton"))
        self.assertIn("norton", self.app.flash.call_args[0][0])

    def test_esc_goes_back_to_the_theme_before(self):
        self.keys("T")  # round: the last theme
        self.assertEqual(self.app.cfg["theme"], list(look.THEMES)[-1])
        self.keys("T", "\x1b")
        self.assertEqual((self.app.mode, self.app.cfg["theme"], self.app.pal), ("main", "default", look.DARK))
        self.assertEqual(appmod.store.load_config()["theme"], "default")

    def test_upper(self):
        line = look.fg((1, 2, 3)) + "ready." + look.R + " ~/x"
        self.assertEqual(look.upper(line), look.fg((1, 2, 3)) + "READY." + look.R + " ~/X")

    def test_norton_commander(self):
        self.app.pal = NORTON
        raw = self.screen([self.short, self.long], "short", lines=30, raw=True)
        screen = [ANSI.sub("", x) for x in raw]
        self.assertEqual(len(screen), 30)
        self.assertTrue(all(len(x) == 119 for x in screen))  # every line painted to the full width
        self.assertTrue(all(x.startswith(look.bg(NORTON["bg"])) for x in raw[1:-1]))  # raw[0]: \033[H first
        self.assertTrue(raw[-1].startswith(look.bg(NORTON["keys"]["bg"])))  # the key bar
        self.assertTrue(screen[1].startswith("╔═") and screen[1].endswith("═╗"))
        self.assertTrue(screen[-2].startswith("╚═") and screen[-2].endswith("═╝"))
        self.assertTrue(all(x[0] in "║╟" and x[-1] in "║╢" for x in screen[2:-2]))
        self.assertTrue(any(x.startswith("╟─ NEED YOU 1 ─") for x in screen))
        row = next(x for x in raw if "short" in ANSI.sub("", x))
        self.assertIn(look.bg((0, 170, 170)) + look.fg((0, 0, 0)), row)  # the selection bar: black on cyan
        self.assertIn("go", screen[-1])

    def test_every_theme_draws_whole_lines(self):
        for name in look.THEMES:
            for appearance in ("dark", "light"):
                with self.subTest(theme=name, appearance=appearance):
                    P = self.app.pal = look.palette(appearance, name)
                    self.assertTrue(all(k in P for k in look.DARK), "a palette has every color of the default")
                    screen = self.screen([self.short, self.long], "short", lines=30)
                    self.assertEqual(len(screen), 30)
                    self.assertTrue(all(len(x) <= 119 for x in screen))
                    if P.get("frame"):
                        box = P.get("box") or "╔═╗║╚╝╟╢"
                        self.assertTrue(screen[1].startswith(box[0]) and screen[1].endswith(box[2]))
                        self.assertTrue(screen[-2].startswith(box[4]) and screen[-2].endswith(box[5]))
                        self.assertTrue(all(len(x) == 119 and x[0] in box[3] + box[6] for x in screen[2:-2]))
                    self.assertIn("go", screen[-1].lower())

    def test_the_default_theme_has_no_frame_and_no_paint(self):
        raw = self.screen([self.short], "short", lines=30, raw=True)
        self.assertFalse(any("║" in x or "╔" in x for x in raw))
        self.assertNotIn(look.bg(look.DARK["bg"]), "".join(raw))


class FormatTest(unittest.TestCase):
    def test_wait_fits_six_columns(self):
        for h, text in ((0.5, "30m"), (5.34, "5h20m"), (23.99, "23h59m"), (46.7, "1.9d"), (300, "12d")):
            self.assertEqual(appmod.fmt_wait(h), text)

    def test_fit_cuts_with_an_ellipsis_and_keeps_colors(self):
        line = look.fg((1, 2, 3)) + "abcdefghij" + look.R
        self.assertEqual(ANSI.sub("", look.fit(line, 5)), "abcd…")
        self.assertEqual(look.fit(line, 10), line)

    def test_bar_in_eighths(self):
        for value, cells in ((50, "█ "), (56.25, "█▏"), (75, "█▌"), (100, "██"), (0, "  ")):
            self.assertEqual(ANSI.sub("", look.bar(value, 2, (0, 0, 0), (9, 9, 9))), cells)


@unittest.skipIf(iterm is None, "iTerm2 bridge: macOS only")
class TerminalTest(unittest.TestCase):
    """Free terminals: panes that the user switched to the green profile (Available)."""

    def setUp(self):
        self.app = appmod.App(None)
        self.app.bridge = iterm.Bridge(None)
        self.app.bridge.go = mock.AsyncMock(return_value=True)
        self.app.flash = mock.Mock()
        self.panes = [("own", "ttys000", "Available", "/Users/ana", "Python"),  # as pane_info sorts them
                      ("p2", "ttys002", "Available", os.path.expanduser("~/Projects/x"), "zsh"),
                      ("todo", "ttys004", "TODO", "/x", "zsh"),
                      ("p9", "ttys009", "Available", os.path.expanduser("~"), "zsh"),
                      ("taken", "ttys012", "Available", "/y", "2.1.304")]
        self.app.bridge.pane_info = mock.AsyncMock(return_value=self.panes)
        self.app.bridge.panes = {"ttys012": "taken"}
        self.app.bridge.set_profile = mock.AsyncMock()
        self.app.bridge.send_text = mock.AsyncMock(return_value=True)
        now = time.time()
        found = [("/Users/ana/quantum notes", now - 7200, True), ("/Users/ana/Projects/api", now - 86400, False)]
        patcher = mock.patch.object(appmod.folders, "candidates", return_value=found)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.past = mock.patch.object(appmod.folders, "past_sessions", return_value=(0, 0)).start()
        self.addCleanup(mock.patch.stopall)
        self.app.sessions = [{"pid": 7, "sessionId": "c", "key": "c", "tty": "ttys012"},
                             {"pid": 8, "sessionId": "bg", "key": "bg", "tty": ""}]
        self.root = tempfile.mkdtemp()  # the project folder that a new folder goes into
        self.addCleanup(shutil.rmtree, self.root)
        os.makedirs(os.path.join(self.root, "api"))
        self.app.cfg = dict(self.app.cfg, project_roots=[self.root])

    def free(self):
        import asyncio
        with mock.patch.object(iterm, "own_pane", return_value="own"):
            return asyncio.run(self.app._free_terminals())

    def test_only_green_panes_without_a_claude_session(self):
        terms = self.free()
        self.assertEqual([t["pane"] for t in terms], ["p2", "p9"])  # oldest tty first
        self.assertEqual([(t["s"]["name"], t["path"]) for t in terms], [("x", "~/Projects/x"), ("~", "~")])

    def test_another_profile_name_in_the_config(self):
        self.app.cfg = dict(self.app.cfg, free_profile="TODO")
        self.assertEqual([t["pane"] for t in self.free()], ["todo"])

    def keys(self, *keys, sel=None):
        import asyncio
        self.app.view = {"need": [need("a", "?")], "todo": [], "working": [], "pending": [], "free": [],
                         "terminals": self.free()}
        self.app.sel = sel

        async def run():
            for k in keys:
                await self.app.on_key(k)
        asyncio.run(run())

    def test_enter_on_a_terminal_row_opens_the_folder_picker(self):
        self.keys("\r", sel="pane:p9")
        self.assertEqual((self.app.mode, self.app.pick["term"]["pane"]), ("folders", "p9"))
        self.app.bridge.go.assert_not_awaited()

    def test_n_opens_the_picker_for_the_first_free_terminal(self):
        self.keys("n")
        self.assertEqual((self.app.mode, self.app.pick["term"]["pane"]), ("folders", "p2"))

    def test_tab_in_the_picker_just_goes_to_the_terminal(self):
        self.keys("\r", "\t", sel="pane:p9")
        self.app.bridge.go.assert_awaited_once_with("p9", zoom=True)
        self.assertEqual(self.app.mode, "main")
        self.app.bridge.send_text.assert_not_awaited()

    def test_typing_searches_and_enter_starts_claude_in_that_folder(self):
        # n and q are letters of the search here, not keys.
        self.keys("n", "q", "n", "\r")
        self.app.bridge.send_text.assert_awaited_once_with("p2", "\x15cd '/Users/ana/quantum notes' && claude\r")
        self.app.bridge.set_profile.assert_awaited_once_with("p2", "Default")
        self.app.bridge.go.assert_awaited_once_with("p2", zoom=True)
        self.assertEqual(self.app.mode, "main")

    def test_the_command_comes_from_the_config(self):
        self.app.cfg = dict(self.app.cfg, new_session_command="claude --model opus")
        self.keys("n", "\x1b[B", "\r")  # ↓: the second folder
        self.app.bridge.send_text.assert_awaited_once_with(
            "p2", "\x15cd /Users/ana/Projects/api && claude --model opus\r")

    def test_nothing_is_typed_when_the_pane_is_no_longer_at_a_shell(self):
        self.keys("n")
        self.app.bridge.pane_info = mock.AsyncMock(return_value=[("p2", "ttys002", "Available", "/x", "vim")])
        self.keys("\r")
        self.app.bridge.send_text.assert_not_awaited()
        self.app.bridge.go.assert_not_awaited()
        self.assertIn("not at a shell prompt", self.app.flash.call_args[0][0])

    def typed_new_folder(self, name):
        path = shlex.quote(os.path.join(self.root, name))
        self.app.bridge.send_text.assert_awaited_once_with(
            "p2", f"\x15mkdir -p {path} && cd {path} && claude\r")
        self.assertFalse(os.path.exists(os.path.join(self.root, name)))  # the shell makes it, not this process

    def test_a_new_name_offers_a_new_folder(self):
        self.keys("n", "z", "z")
        self.assertEqual((self.app.matches, self.app.new_folder), ([], os.path.join(self.root, "zz")))
        self.assertTrue(self.app._creating())  # nothing matches: the new folder is selected
        self.keys("\r")
        self.typed_new_folder("zz")
        self.app.bridge.go.assert_awaited_once_with("p2", zoom=True)

    def test_up_from_the_top_selects_the_new_folder(self):
        self.keys("n", "a")
        self.assertEqual(len(self.app.matches), 2)
        self.assertFalse(self.app._creating())  # Enter still takes the best match
        self.keys("\x1b[A")  # the list wraps: the row below the last folder
        self.assertTrue(self.app._creating())
        self.keys("\r")
        self.typed_new_folder("a")

    def test_no_new_folder_for_one_that_exists(self):
        self.keys("n", "a", "p", "i")
        self.assertIsNone(self.app.new_folder)
        self.keys("\x1b[A")
        self.assertFalse(self.app._creating())

    def test_new_folder_row_on_the_screen(self):
        self.keys("n", "q", "x")
        screen = self.picker_screen()
        self.assertTrue(any("No folder matches." in x for x in screen))
        self.assertTrue(any(x.startswith("▌ + new folder") and x.rstrip().endswith("/qx") for x in screen))
        self.assertTrue(any("make it, cd there and run claude" in x for x in screen))

    def test_a_folder_without_sessions_starts_at_once(self):
        self.keys("n", "\x1b[B", "\r")  # ~/Projects/api: no Claude session ran there
        self.app.bridge.send_text.assert_awaited_once_with("p2", "\x15cd /Users/ana/Projects/api && claude\r")
        self.assertEqual(self.app.mode, "main")

    def start_step(self, *keys):
        self.past.return_value = (3, time.time() - 7200)
        self.keys("n", "q", "n", "\r", *keys)

    def test_where_claude_ran_before_enter_asks_how_to_start(self):
        self.start_step()
        self.assertEqual((self.app.mode, self.app.pick["path"]), ("start", "/Users/ana/quantum notes"))
        self.app.bridge.send_text.assert_not_awaited()

    def test_the_three_ways_to_start(self):
        for keys, flags in ((("\r",), ""), (("n",), ""), (("c",), " --continue"), (("r",), " --resume"),
                            (("\x1b[B", "\r"), " --continue"), (("\x1b[A", "\r"), " --resume")):
            self.app.bridge.send_text.reset_mock()
            self.start_step(*keys)
            self.app.bridge.send_text.assert_awaited_once_with(
                "p2", f"\x15cd '/Users/ana/quantum notes' && claude{flags}\r")
            self.assertEqual(self.app.mode, "main")

    def test_the_flags_follow_the_configured_command(self):
        self.app.cfg = dict(self.app.cfg, new_session_command="claude --dangerously-skip-permissions")
        self.start_step("c")
        self.app.bridge.send_text.assert_awaited_once_with(
            "p2", "\x15cd '/Users/ana/quantum notes' && claude --dangerously-skip-permissions --continue\r")

    def test_esc_goes_back_to_the_folders_and_tab_to_the_terminal(self):
        self.start_step("\x1b")
        self.assertEqual((self.app.mode, self.app.buf), ("folders", "qn"))
        self.keys("\r", "\t")
        self.app.bridge.go.assert_awaited_once_with("p2", zoom=True)
        self.app.bridge.send_text.assert_not_awaited()

    def test_start_step_screen(self):
        self.app.sessions.append({"pid": 9, "sessionId": "q", "key": "q", "cwd": "/Users/ana/quantum notes"})
        self.start_step("\x1b[B")
        screen = self.picker_screen()
        self.assertTrue(any("/Users/ana/quantum notes" in x and "3 sessions here, the last 2h00m ago; "
                            "1 of them runs now" in x for x in screen))
        self.assertTrue(any(x.startswith("  n  New session") and x.rstrip().endswith("claude") for x in screen))
        self.assertTrue(any(x.startswith("▌ c  Continue the last session") and "claude --continue" in x
                            for x in screen))
        self.assertTrue(any(x.startswith("  r  Resume an earlier session") and "claude --resume" in x
                            for x in screen))
        self.assertTrue(any("back to the folders" in x for x in screen))
        self.assertTrue(all(len(x) <= 119 for x in screen))

    def test_backspace_ctrl_u_and_esc(self):
        self.keys("n", "q", "x")
        self.assertEqual(self.app.matches, [])
        self.keys("\x7f")
        self.assertEqual([p for p, _, _ in self.app.matches], ["/Users/ana/quantum notes"])
        self.keys("\x15")
        self.assertEqual((self.app.buf, len(self.app.matches)), ("", 2))
        self.keys("\x1b")
        self.assertEqual(self.app.mode, "main")

    def picker_screen(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COLUMNS": "120", "LINES": "30"}), contextlib.redirect_stdout(out):
            self.app.last_frame = None
            self.app.render()
        return [ANSI.sub("", x) for x in out.getvalue().replace("\033[K", "").split("\n")]

    def test_picker_screen(self):
        self.keys("n", "q", "n")
        screen = self.picker_screen()
        self.assertTrue(any("NEW SESSION IN ttys002" in x for x in screen))
        self.assertTrue(any(x.startswith("▌ /Users/ana/quantum notes") and "ago" in x for x in screen))
        self.assertTrue(any("› qn" in x for x in screen))
        self.assertTrue(any("start there: new, continue or resume" in x for x in screen))  # it ran there
        self.assertTrue(any(x.startswith("  + new folder") for x in screen))  # below the list, not selected
        self.assertFalse(any("NEED YOU" in x for x in screen))
        self.assertTrue(all(len(x) <= 119 for x in screen))

    def test_n_without_a_free_terminal_opens_a_new_window(self):
        # As Cmd+N would; before, n only said that no terminal was free.
        self.app.bridge.pane_info = mock.AsyncMock(return_value=[])
        self.keys("n")
        self.assertEqual((self.app.mode, self.app.pick["term"]["tty"]), ("folders", "a new window"))
        self.app.bridge.go.assert_not_awaited()  # nothing opens before a folder is picked
        opened = [("pnew", "ttys030", "Default", "/Users/ana", "zsh")]

        async def new_terminal():
            self.app.bridge.pane_info = mock.AsyncMock(return_value=opened)
            return "pnew"
        self.app.bridge.new_terminal = new_terminal
        self.keys("\r")
        self.assertEqual(self.app.bridge.send_text.await_args.args[0], "pnew")
        self.assertIn("cd '/Users/ana/quantum notes' && claude", self.app.bridge.send_text.await_args.args[1])
        self.app.bridge.go.assert_awaited()

    def test_session_keys_do_nothing_on_a_terminal(self):
        with mock.patch.object(appmod.store, "update_state") as write:
            self.keys("s", "d", "u", "p", "r", sel="pane:p9")
        write.assert_not_called()
        self.assertEqual(self.app.mode, "main")


if __name__ == "__main__":
    unittest.main()

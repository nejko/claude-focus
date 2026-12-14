import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import _env  # noqa: E402,F401  (first: a scratch CLAUDE_FOCUS_DIR)

from claude_focus import cli  # noqa: E402
from claude_focus import setup as su  # noqa: E402
from claude_focus import store  # noqa: E402

RULE = "# Waiting on something external: claude-focus pending\n\nRun claude-focus pending ...\n"


class HookTest(unittest.TestCase):
    def test_add_once(self):
        settings = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say hi"}]}]}}
        self.assertTrue(su.add_hook(settings, "/bin/claude-focus hook prompt-submit"))
        self.assertFalse(su.add_hook(settings, "/other/claude-focus hook prompt-submit"))
        groups = settings["hooks"]["UserPromptSubmit"]
        self.assertEqual(groups, [{"hooks": [{"type": "command", "command": "/bin/claude-focus hook prompt-submit",
                                              "timeout": 10}]}])
        self.assertIn("Stop", settings["hooks"])

    def test_remove_keeps_other_hooks(self):
        settings = {"hooks": {"UserPromptSubmit": [
            {"hooks": [{"type": "command", "command": "log-prompt"},
                       {"type": "command", "command": "/x/claude-focus hook prompt-submit"}]}]}}
        self.assertTrue(su.remove_hook(settings))
        self.assertEqual(settings["hooks"]["UserPromptSubmit"], [{"hooks": [{"type": "command", "command": "log-prompt"}]}])
        self.assertFalse(su.remove_hook(settings))

    def test_remove_the_only_hook_leaves_no_empty_keys(self):
        settings = {"model": "x"}
        su.add_hook(settings, "claude-focus hook prompt-submit")
        su.remove_hook(settings)
        self.assertEqual(settings, {"model": "x"})


class RuleTest(unittest.TestCase):
    def test_add_and_remove_restore_the_text(self):
        text = "# My rules\n\nBe brief.\n"
        added, changed = su.add_rule(text, RULE)
        self.assertTrue(changed)
        self.assertIn(su.MARK_START, added)
        self.assertEqual(su.add_rule(added, RULE), (added, False))
        self.assertEqual(su.remove_rule(added), (text, True))

    def test_an_older_block_gets_the_new_rule(self):
        old, _ = su.add_rule("# Mine\n", "Run `claude-focus pending` when you wait.")
        new, changed = su.add_rule(old + "\n## Later\n", RULE)
        self.assertTrue(changed)
        self.assertIn(RULE.strip(), new)
        self.assertNotIn("Run `claude-focus pending` when you wait.", new)
        self.assertTrue(new.startswith("# Mine\n") and new.endswith("\n## Later\n"))
        self.assertEqual(su.add_rule(new, RULE), (new, False))

    def test_an_own_rule_is_kept(self):
        own = "Run `claude-focus pending --until` when you wait.\n"
        self.assertEqual(su.add_rule(own, RULE), (own, False))
        self.assertEqual(su.remove_rule(own), (own, False))

    def test_empty_file(self):
        added, _ = su.add_rule("", RULE)
        self.assertTrue(added.startswith(su.MARK_START))
        self.assertEqual(su.remove_rule(added), ("", True))

    def test_block_in_the_middle(self):
        added, _ = su.add_rule("top\n", RULE)
        text = added + "\n## Later rules\n"
        self.assertEqual(su.remove_rule(text)[0], "top\n\n## Later rules\n")


class LastingPathTest(unittest.TestCase):
    def test_a_cellar_path_becomes_the_opt_link(self):
        with tempfile.TemporaryDirectory() as brew:
            os.makedirs(f"{brew}/Cellar/claude-focus/0.1.0/libexec/bin")
            os.makedirs(f"{brew}/opt")
            os.symlink(f"{brew}/Cellar/claude-focus/0.1.0", f"{brew}/opt/claude-focus")
            self.assertEqual(cli.lasting(f"{brew}/Cellar/claude-focus/0.1.0/libexec/bin/python"),
                             f"{brew}/opt/claude-focus/libexec/bin/python")

    def test_other_paths_stay(self):
        for path in ("/Users/me/.local/share/uv/tools/claude-focus/bin/python",
                     "/nowhere/Cellar/claude-focus/0.1.0/libexec/bin/python",  # no opt link there
                     "/opt/homebrew/Cellar/claude-focus"):
            self.assertEqual(cli.lasting(path), path)


class ProfileTest(unittest.TestCase):
    def test_green_profile_with_both_themes(self):
        p = su.profile_plist("Available")["Profiles"][0]
        self.assertEqual((p["Name"], p["Guid"]), ("Available", su.PROFILE_GUID))
        dark = p["Background Color (Dark)"]
        self.assertGreater(dark["Green Component"], dark["Red Component"])
        self.assertIn("Background Color (Light)", p)
        self.assertNotIn("Dynamic Profile Parent Name", p)  # inherits the default profile


class SetupStepsTest(unittest.TestCase):
    """The steps with every path in a scratch folder and no iTerm2 or launchd."""

    def setUp(self):
        d = tempfile.mkdtemp()
        self.d = d
        paths = {"SETTINGS": os.path.join(d, "claude", "settings.json"),
                 "CLAUDE_MD": os.path.join(d, "claude", "CLAUDE.md"),
                 "PROFILE_FILE": os.path.join(d, "DynamicProfiles", "claude-focus.json"),
                 "HERDR_CONFIG": os.path.join(d, "herdr", "config.toml"),
                 "REX_CONFIG": os.path.join(d, "rex", "init.lua")}
        for name, value in paths.items():
            p = mock.patch.object(su, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name, value in {"CONFIG": os.path.join(d, "config.json"), "DIR": d}.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(su, "command_path", return_value="/bin/claude-focus")
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(su, "_wait_for_profile", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(su, "_run", return_value=None)  # never a real `claude plugin` command
        p.start()
        self.addCleanup(p.stop)
        os.makedirs(os.path.join(d, "claude"))
        with open(su.SETTINGS, "w") as f:
            json.dump({"model": "opus"}, f)
        with open(su.CLAUDE_MD, "w") as f:
            f.write("# Mine\n")

    def run_steps(self, dry_run=False, profiles=()):
        s = su.Setup(yes=True, dry_run=dry_run)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            s.config()
            s.hook()
            s.rule()
            s.free_terminals({"profiles": list(profiles), "default_profile": "Main"})
        return out.getvalue()

    def files(self):
        out = {}
        for path in (su.SETTINGS, su.CLAUDE_MD, su.PROFILE_FILE, store.CONFIG):
            out[path] = open(path).read() if os.path.exists(path) else None
        return out

    def test_setup_then_again_changes_nothing(self):
        with mock.patch.object(su, "first_name", return_value="Ana"):
            self.run_steps()
        first = self.files()
        self.assertEqual(json.loads(first[store.CONFIG]),
                         {"user_name": "Ana", "auto_profiles": True, "session_profile": "Main"})
        hook = json.loads(first[su.SETTINGS])["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
        self.assertRegex(hook, su.HOOK_RE)
        self.assertIn("claude-focus pending", first[su.CLAUDE_MD])
        self.assertEqual(json.loads(first[su.PROFILE_FILE])["Profiles"][0]["Name"], "Available")
        self.assertTrue(os.path.exists(su.SETTINGS + su.BACKUP))
        out = self.run_steps(profiles=["Available"])
        self.assertEqual(self.files(), first)
        self.assertNotIn("+ ", out)

    def test_dry_run_writes_nothing(self):
        before = self.files()
        out = self.run_steps(dry_run=True)
        self.assertEqual(self.files(), before)
        self.assertIn("would add the prompt hook", out)

    def test_an_existing_profile_is_not_replaced(self):
        self.run_steps(profiles=["Available"])
        self.assertIsNone(self.files()[su.PROFILE_FILE])

    def test_uninstall_removes_what_setup_added(self):
        self.run_steps()
        with mock.patch.object(cli, "cmd_uninstall_daemon"), contextlib.redirect_stdout(io.StringIO()):
            su.uninstall()
        files = self.files()
        self.assertEqual(json.loads(files[su.SETTINGS]), {"model": "opus"})
        self.assertEqual(files[su.CLAUDE_MD], "# Mine\n")
        self.assertIsNone(files[su.PROFILE_FILE])
        self.assertIsNotNone(files[store.CONFIG])  # kept without --purge

    def herdr_keys(self, answers=None):
        s = su.Setup(yes=True)
        out = io.StringIO()
        reply = lambda path, method, params=None: answers or {}  # noqa: E731
        with mock.patch.object(su.herdr, "call", side_effect=reply) as call, contextlib.redirect_stdout(out), \
                mock.patch.object(su.system, "WINDOWS", False):  # POSIX quoting (Windows: test_windows)
            s.herdr_keys("/x/herdr.sock")
        return out.getvalue(), [c.args[1] for c in call.call_args_list]

    def test_herdr_keys_then_again_then_uninstall(self):
        os.makedirs(os.path.dirname(su.HERDR_CONFIG))
        mine = '[ui]\naccent = "#eb3f6c"\n\n[keys]\ndetach = ["prefix+q", "prefix+d"]\n'
        with open(su.HERDR_CONFIG, "w") as f:
            f.write(mine)
        out, calls = self.herdr_keys()
        self.assertEqual(calls, ["server.reload_config"])
        text = open(su.HERDR_CONFIG).read()
        self.assertTrue(text.startswith(mine))
        self.assertIn('key = "prefix+a"\ntype = "shell"\ncommand = "/bin/claude-focus go"', text)
        self.assertIn('key = "prefix+f"\ntype = "shell"\ncommand = "/bin/claude-focus show"', text)
        out, calls = self.herdr_keys()
        self.assertEqual((open(su.HERDR_CONFIG).read(), calls), (text, []))
        self.assertIn("✓ herdr keys", out)
        with mock.patch.object(cli, "cmd_uninstall_daemon"), mock.patch.object(su.herdr, "call"), \
                contextlib.redirect_stdout(io.StringIO()):
            su.uninstall()
        self.assertEqual(open(su.HERDR_CONFIG).read(), mine)

    def rex_keys(self):
        out = io.StringIO()
        with mock.patch.object(su.rex, "run_now") as run, contextlib.redirect_stdout(out):
            su.Setup(yes=True).rex_keys()
        return out.getvalue(), [c.args[0] for c in run.call_args_list]

    def test_rex_keys_then_again_then_uninstall(self):
        os.makedirs(os.path.dirname(su.REX_CONFIG))
        mine = '-- my Rex config\nrex.bind("cmd+d", "pane.split")\n'
        with open(su.REX_CONFIG, "w") as f:
            f.write(mine)
        out, calls = self.rex_keys()
        self.assertEqual(calls, [["config", "reload"]])
        text = open(su.REX_CONFIG).read()
        self.assertTrue(text.startswith(mine))
        self.assertIn('rex.bind("ctrl+alt+n", "claude_focus_go")', text)
        self.assertIn('rex.bind("ctrl+alt+f", "claude_focus_show")', text)
        self.assertIn('"REX_BLOCK=" .. (rex.block_id or ""), "/bin/claude-focus", "go" })', text)
        out, calls = self.rex_keys()
        self.assertEqual((open(su.REX_CONFIG).read(), calls), (text, []))
        self.assertIn("✓ Rex keys", out)
        with mock.patch.object(cli, "cmd_uninstall_daemon"), mock.patch.object(su.herdr, "call"), \
                mock.patch.object(su.rex, "run_now"), contextlib.redirect_stdout(io.StringIO()):
            su.uninstall()
        self.assertEqual(open(su.REX_CONFIG).read(), mine)

    def test_rex_keys_never_take_a_bound_key(self):
        os.makedirs(os.path.dirname(su.REX_CONFIG))
        mine = 'rex.bind("ctrl+alt+n", "session.new")\n'
        with open(su.REX_CONFIG, "w") as f:
            f.write(mine)
        out, calls = self.rex_keys()
        self.assertIn("ctrl+alt+n already bound", out)
        self.assertEqual((open(su.REX_CONFIG).read(), calls), (mine, []))

    def test_rex_api_says_when_remote_control_is_off(self):
        s, out = su.Setup(yes=True), io.StringIO()
        with mock.patch.object(su.rex, "ping", return_value={"rex_version": "1.0.1", "api_revision": su.rex.API}), \
                mock.patch.object(su.rex, "remote_control", return_value=False), contextlib.redirect_stdout(out):
            self.assertTrue(s.rex_api())
        self.assertIn("Remote Control is off", out.getvalue())
        self.assertEqual(len(s.todo), 1)

    def test_a_linked_herdr_config_is_not_replaced(self):
        os.makedirs(os.path.dirname(su.HERDR_CONFIG))
        real = os.path.join(self.d, "dotfiles.toml")
        with open(real, "w") as f:
            f.write("[ui]\n")
        os.symlink(real, su.HERDR_CONFIG)
        out, calls = self.herdr_keys()
        self.assertTrue(os.path.islink(su.HERDR_CONFIG))
        self.assertEqual((open(real).read(), calls), ("[ui]\n", []))
        self.assertIn('command = "/bin/claude-focus go"', out)

    def test_herdr_keys_never_take_a_bound_key(self):
        os.makedirs(os.path.dirname(su.HERDR_CONFIG))
        with open(su.HERDR_CONFIG, "w") as f:
            f.write('[keys]\nnew_tab = "prefix+a"\n')
        out, calls = self.herdr_keys()
        self.assertIn("prefix+a already bound", out)
        self.assertEqual(open(su.HERDR_CONFIG).read(), '[keys]\nnew_tab = "prefix+a"\n')

    def test_herdr_integration_is_installed_once(self):
        s = su.Setup(yes=True)
        states = {"integrations": [{"target": "claude", "state": "not_installed"}]}
        with mock.patch.object(su.herdr, "call", return_value=states) as call, \
                contextlib.redirect_stdout(io.StringIO()):
            s.herdr_integration("/x/herdr.sock")
        self.assertEqual(call.call_args_list[-1].args[1:], ("integration.install", {"target": "claude"}))
        states["integrations"][0]["state"] = "current"
        with mock.patch.object(su.herdr, "call", return_value=states) as call, \
                contextlib.redirect_stdout(io.StringIO()):
            s.herdr_integration("/x/herdr.sock")
        self.assertEqual([c.args[1] for c in call.call_args_list], ["integration.list"])


class DesktopSetupTest(unittest.TestCase):
    """setup --desktop: no terminal, config "terminal": "desktop", the mod installed in Claude Code.
    The same scratch folder as SetupStepsTest, without its tests."""
    files = SetupStepsTest.files

    def setUp(self):
        SetupStepsTest.setUp(self)
        self.mod = os.path.join(self.d, "pkg", "mod")
        os.makedirs(os.path.join(self.mod, ".claude-plugin"))
        with open(os.path.join(self.mod, ".claude-plugin", "plugin.json"), "w") as f:
            json.dump({"name": "focus-queue"}, f)
        for target, name, value in ((su, "mod_dir", lambda: self.mod),
                                    (su.shutil, "which", lambda name: f"/bin/{name}"),
                                    (su.Setup, "service", lambda self, kind: None),
                                    (su, "first_name", lambda: "Ana")):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.calls, self.installed, self.install_fails = [], [], False

    def fake_run(self, argv, timeout=120):
        self.calls.append(argv[1:])
        if argv[1:3] == ["plugin", "list"]:
            return mock.Mock(returncode=0, stdout=json.dumps(self.installed), stderr="")
        if self.install_fails and argv[1:3] == ["plugin", "install"]:
            return mock.Mock(returncode=1, stdout="", stderr="Marketplace file not found at x\n")
        return mock.Mock(returncode=0, stdout="{}", stderr="")

    def setup_desktop(self, flag=True):
        s = su.Setup(yes=True, desktop=flag)
        out = io.StringIO()
        with mock.patch.object(su, "_run", side_effect=self.fake_run), contextlib.redirect_stdout(out):
            s.run()
        return s, out.getvalue()

    def test_desktop_setup_installs_the_mod(self):
        s, out = self.setup_desktop()
        self.assertEqual(json.loads(self.files()[store.CONFIG]), {"terminal": "desktop", "user_name": "Ana"})
        self.assertIn(["plugin", "install", "focus-queue", "--marketplace", self.mod, "--scope", "user", "--json"],
                      self.calls)
        self.assertIn("claude-focus pending", self.files()[su.CLAUDE_MD])
        self.assertIn("terminal: none; the sessions run in Claude Desktop", out)
        self.assertIn("/claude-focus opens it", out)
        self.assertEqual(s.todo, [])

    def test_again_changes_nothing(self):
        self.setup_desktop()
        first = self.files()
        self.installed = [{"id": "focus-queue@claude-focus", "scope": "user", "enabled": True}]
        self.calls = []
        _, out = self.setup_desktop(flag=False)  # the config says "desktop" now
        self.assertEqual(self.files(), first)
        self.assertNotIn("install", [c[1] for c in self.calls])
        self.assertIn("the claude-focus mod is installed in Claude Code", out)
        self.assertNotIn("+ ", out)

    def test_a_failed_install_is_left_as_a_task(self):
        self.install_fails = True
        s, out = self.setup_desktop()
        self.assertIn("the mod was not installed: Marketplace file not found at x", out)
        self.assertEqual(s.todo, [f'Install the mod: claude plugin install focus-queue --marketplace "{self.mod}"'])

    def test_uninstall_removes_the_mod(self):
        self.setup_desktop()
        self.installed = [{"id": "focus-queue@claude-focus", "scope": "user", "enabled": True}]
        self.calls = []
        with mock.patch.object(su, "_run", side_effect=self.fake_run), \
                mock.patch.object(cli, "cmd_uninstall_daemon"), contextlib.redirect_stdout(io.StringIO()):
            su.uninstall()
        self.assertIn(["plugin", "uninstall", "focus-queue@claude-focus", "--json"], self.calls)
        self.assertIn(["plugin", "marketplace", "remove", "claude-focus", "--json"], self.calls)


class HerdrKeysTest(unittest.TestCase):
    def test_a_path_with_a_space_is_quoted(self):
        with mock.patch.object(su.system, "WINDOWS", False):
            block = su.herdr_keys("/Users/ana/My Tools/claude-focus", "prefix+a", "prefix+f")
        self.assertIn("command = \"'/Users/ana/My Tools/claude-focus' go\"", block)

    def test_windows_quotes_for_cmd(self):
        """herdr runs a key's command with `cmd /d /c` on Windows: double quotes."""
        with mock.patch.object(su.system, "WINDOWS", True):
            block = su.herdr_keys(r"C:\Users\ana\.local\bin\claude-focus.exe", "prefix+a", "prefix+f")
        self.assertIn(r'command = "\"C:\\Users\\ana\\.local\\bin\\claude-focus.exe\" go"', block)

    def test_add_and_remove_restore_the_text(self):
        block = su.herdr_keys("/bin/claude-focus", "prefix+a", "prefix+f")
        for text in ("", "[ui]\naccent = \"cyan\"\n"):
            added, changed = su.add_herdr_keys(text, block)
            self.assertTrue(changed)
            self.assertEqual(su.add_herdr_keys(added, block), (added, False))
            self.assertEqual(su.remove_herdr_keys(added), (text, True))


if __name__ == "__main__":
    unittest.main()

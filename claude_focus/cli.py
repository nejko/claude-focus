"""Entry point. `claude-focus` opens the focus screen; `claude-focus list`
prints the queue once (it scores sessions that have no fresh score first)."""
import json
import os
import subprocess
import sys
import time

from . import lang, store, system, terminal


def print_queue(app):
    from .app import fmt_wait, fmt_when
    v = app.view
    print(f"NEED YOU ({len(v['need'])})")
    for i in v["need"]:
        sc = i["fresh"] or {}
        dup = " [DUPLICATE window]" if i["s"].get("dup") else ""
        print(f"  {i['eff']:>5.1f}  base {i['base']:>3}  {i['s'].get('name', '?'):<32} "
              f"{fmt_wait(i['waited_h']):>7}  {sc.get('kind', '?'):<8} {sc.get('ask', '(no score)')}{dup}")
        if sc.get("reason"):
            print(f"{'':>16}why: {sc['reason']}" + (f"  deadline {sc['deadline']}" if sc.get("deadline") else ""))
    print(f"YOUR TO-DOS ({len(v['todo'])})")
    for i in v["todo"]:
        print(f"  {fmt_wait(i['waited_h']):>7}  {i['s'].get('name', '?'):<32} {i['needs']}")
    for title, deep in (("PENDING", False), ("DEEP SNOOZE", True)):
        rows = [i for i in v["pending"] if bool(i.get("deep")) == deep]
        if rows or not deep:
            print(f"{title} ({len(rows)})")
        for i in rows:
            print(f"  {fmt_when(i['back'] if deep else i['wake']):>9}  {i['s'].get('name', '?'):<32} {i.get('why', '')}")
    print(f"FREE ({len(v['free'])})")
    for i in v["free"]:
        print(f"  {i['s'].get('name', '?'):<32} {i.get('why', '')}")
    print(f"WORKING ({len(v['working'])}): " + ", ".join(i["s"].get("name", "?") for i in v["working"]))


def cmd_list(as_json=False):
    """Print the queue once; with --json, as queue.json holds it (snapshot.py)."""
    import asyncio

    from .app import App

    async def run(bridge):
        app = App(bridge)
        store.ensure()
        await app.bridge.start()
        await app.poll()
        for _ in range(150):  # wait at most 150 s for scores
            if not app.scoring:
                break
            await asyncio.sleep(1)
        await app.poll()
        if as_json:
            print(json.dumps(app.queue_doc(), ensure_ascii=False, indent=2))
        else:
            print_queue(app)

    terminal.run(run)


def cmd_go(ref=None):
    """Go to the session at the top of the queue (a herdr key runs this; in
    iTerm2, the hotkey "hotkey_go" of a focus window does the same), or to
    the session that ref names (App.select). Exit status 1: no such session."""
    from .app import App

    found = []

    async def run(bridge):
        app = App(bridge, passive=True)
        app.cfg["return_after_answer"] = False  # this process ends at once; the focus window watches
        store.ensure()
        await bridge.start()
        await app.poll()
        missing = app.select(ref) if ref else None
        found.append(not missing)
        if missing:
            app.flash(missing)
        elif app.selected() == (None, None):
            app.flash("Nothing needs you now.")
        elif ref:
            await app.go_selected()
        else:
            await app.go_top()
        if app.msg:
            print(lang.render(app.msg))  # the pane in Claude Desktop shows it
            await bridge.notify(app.msg)

    terminal.run(run)
    sys.exit(0 if found == [True] else 1)


def cmd_mark(action, argv):
    """done <session> and snooze <session> <when> [note]: what the keys d and
    s do in the focus screen, for a view outside it (the pane in Claude
    Desktop). They change only the state, so they need no terminal.
    Exit status 1: no such session, or a time that cannot be read."""
    import asyncio
    import datetime as dt

    from . import desktop
    from . import queue as q
    from .app import App

    usage = (f"usage: claude-focus {action} <session>" + (" <HH:MM | +2h | YYYY-MM-DD HH:MM> [note]"
                                                          if action == "snooze" else "")
             + "\n<session>: a session id (or its first 6 characters or more), or a session's name")
    if len(argv) < (2 if action == "snooze" else 1) or (action == "done" and len(argv) > 1):
        sys.exit(usage)
    when = None
    if action == "snooze":
        when = q.parse_when(argv[1], dt.datetime.now())
        if not when or when <= dt.datetime.now():
            sys.exit(f"claude-focus snooze: cannot read a future time from {argv[1]!r}\n{usage}")

    async def run():
        app = App(desktop.Bridge(), passive=True)
        store.ensure()
        await app.poll()
        missing = app.select(argv[0])
        if missing:
            app.flash(missing)
        elif action == "done":
            app.dismiss()
        else:
            app.snooze(when, " ".join(argv[2:]) or lang.text("snoozed_until", when=argv[1]))
        print(lang.render(app.msg))  # the pane in Claude Desktop shows it
        return 1 if missing else 0

    sys.exit(asyncio.run(run()))


def cmd_show():
    """Bring the focus screen to the front, or open one."""
    from .app import show_focus

    async def run(bridge):
        if bridge.name == terminal.DESKTOP:
            print("No terminal runs the sessions, so there is no window to bring to the front: "
                  "run `claude-focus` in any terminal.")
            return
        await bridge.start()
        await bridge.refresh()
        await show_focus(bridge)

    terminal.run(run)


def _herdr_keeps_layout(command):
    """True (and says so) when the sessions run in herdr or Rex: its server
    keeps every pane and resumes the Claude sessions in them after a restart."""
    kind = terminal.detect()
    if kind not in (terminal.HERDR, terminal.REX):
        return False
    name = "Rex" if kind == terminal.REX else "herdr"
    print(f"claude-focus {command}: your sessions run in {name}, which keeps its layout and resumes "
          "the Claude sessions in it after a restart. Nothing to do here.")
    return True


PENDING_HELP = """claude-focus pending: wait for something external without {user}.

Run it from inside a Claude Code session (its Bash tool). The session leaves
{user}'s queue. When the time comes, or when the check command exits 0, the
focus app types a wake-up message into the session so it continues by itself.

  claude-focus pending --until 09:00 --note "launch check"
  claude-focus pending --check 'git ls-remote origin refs/tags/v2.0 | grep -q .' --every 10 \\
                       --until "2026-10-02 18:00" --note "the v2.0 release tag"
  claude-focus pending --show | --clear

If {user} must also do something meanwhile (review and send a draft, sign,
pay), add --needs "<what they must do>". The session then shows under YOUR
TO-DOS with that request until they mark it done (d), and the wait still
wakes it. A task for later ("upload the statements on Thursday morning")
takes --needs-from "<HH:MM | +2h | YYYY-MM-DD HH:MM>": until then the
session stays under PENDING, and the task comes at that time. Without --needs, a wait set before {user} saw the answer to their
last message (in the turn that answers it, or in a later turn that a
background task started) shows under YOUR TO-DOS as "Read its answer to
your message" until they look at the session.

WHEN: HH:MM (next time it comes), +30m, +2h, +1d, or "YYYY-MM-DD HH:MM".
--until with --check is the latest time: the session wakes then even if the
check never succeeds. The wait ends early when {user} types into the session;
a background task notification, a message from another session, the answer
to a question and an idle compaction keep it."""


ASK_HELP = """Queue a question for {user} instead of opening the AskUserQuestion dialog now.

An open dialog blocks this session until {user} answers: wake-ups, Monitor
events and background results wait. A queued question shows under YOUR
TO-DOS in {user}'s queue; you work on, or end your turn (a pending wait still
wakes you). When {user} comes to it, claude-focus types into this session
that they are here, and you ask the question with AskUserQuestion then.

Only on a turn that a wake-up, a background result or another session
started, when {user} may be away. On a turn that {user} started by typing,
they are at the keyboard: ask with AskUserQuestion at once (this command
refuses then; --away queues anyway, when they said they are leaving).
A session has one queued record of up to four questions: a new one needs
--replace, or all of them in one --json call.

One question:   claude-focus ask --question "Merge MR !412 now?" \\
                  --option "Merge now::it passed review" --option "Wait::after the demo" \\
                  --default "the MR stays paused" --costly-after "+2h"
Up to four:     claude-focus ask --json '{"questions": [<as for AskUserQuestion>]}'
"""


TYPED_AT_KEYBOARD_MIN = 15  # the user typed this turn's message this recently: they are at the keyboard


def cmd_ask(argv):
    import argparse
    import datetime as dt
    import time

    from . import asks
    from . import pending as pend
    from . import queue as q
    from . import sessions as sessions_mod

    ap = argparse.ArgumentParser(prog="claude-focus ask", description=store.say(ASK_HELP),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--question", help="the question, standing alone")
    ap.add_argument("--header", default="", help="a short label for it (at most 12 characters)")
    ap.add_argument("--option", action="append", default=[],
                    help='"label::description", 2 to 4 times, the recommended one first')
    ap.add_argument("--multi", action="store_true", help="the options are not exclusive")
    ap.add_argument("--json", help='{"questions": [...]} as for AskUserQuestion, for up to four questions')
    ap.add_argument("--default", default="", help=store.say("what you do meanwhile, until {user} answers"))
    ap.add_argument("--costly-after", help="from when waiting costs something (HH:MM, +2h, YYYY-MM-DD HH:MM): "
                                           "the question then comes first among the to-dos")
    ap.add_argument("--show", action="store_true", help="print the queued question, for AskUserQuestion")
    ap.add_argument("--clear", nargs="?", const="", metavar="ID",
                    help="remove the queued question (with its id, only that one)")
    ap.add_argument("--replace", action="store_true", help="queue this in place of the question queued now")
    ap.add_argument("--away", action="store_true",
                    help=store.say("queue it although {user} typed this turn's message (they said they are leaving)"))
    a = ap.parse_args(argv)

    sess = pend.own_session()
    if not sess:
        sys.exit("claude-focus ask: run this from inside a Claude Code session.")
    sid = sess["sessionId"]
    if a.clear is not None:
        rec = asks.get(sid)
        if not rec:
            print("No question queued.")
        elif a.clear and a.clear != rec["id"]:
            print(f"{a.clear} is not queued; {rec['id']} is, and it stays: \"{rec['questions'][0]['question'][:120]}\"")
        else:
            asks.clear(sid, "the session cleared it")
            print(f"Question {rec['id']} removed: \"{rec['questions'][0]['question'][:120]}\"")
        return
    if a.show:
        rec, left = asks.get(sid), asks.gone(sid)
        if rec:
            print(asks.show(rec))
        elif left:  # passed on: the message that says so points here
            when = dt.datetime.fromtimestamp(left["gone_at"] / 1000).strftime("%a %H:%M")
            print(f"No question queued. {left['id']} left the queue on {when} ({left.get('why')}); "
                  f"these were its questions:")
            print(asks.show(left))
        else:
            print("No question queued.")
        return
    typed = None if a.away else sessions_mod.typed_in_turn_ms(sess.get("cwd"), sid)
    if typed and time.time() * 1000 - typed < TYPED_AT_KEYBOARD_MIN * 60000:
        # 2026-11-23: while Nejc typed three messages in a row, the
        # session queued its questions, and he never saw them in the session.
        sys.exit(store.say(
            "claude-focus ask: {User} typed the message that this turn answers, so they are at the keyboard "
            "now. Ask with AskUserQuestion in this turn instead, and set your wait again after their answer "
            "(claude-focus pending). claude-focus ask is for a turn that a wake-up, a background result or "
            "another session started, when {user} may be away. Nothing queued. (--away queues it anyway, "
            "only when {user} said they are leaving.)"))
    old = asks.get(sid)
    if old and not a.replace:
        sys.exit(f"claude-focus ask: {old['id']} is queued already: \"{old['questions'][0]['question'][:160]}\". "
                 "Queue all your questions in one call (--json, up to four), or add --replace to drop "
                 f"{old['id']} (claude-focus ask --show prints it). Nothing queued.")
    if a.json:
        try:
            questions = json.loads(a.json).get("questions")
        except (ValueError, AttributeError):
            ap.error("--json: not a JSON object with \"questions\"")
    elif a.question:
        questions = [{"question": a.question.strip(), "header": a.header[:12], "multiSelect": a.multi,
                      "options": [asks.option(o) for o in a.option]}]
    else:
        ap.error("give --question with --option, or --json")
    why = asks.validate(questions)
    if why:
        ap.error(why)
    costly = None
    if a.costly_after:
        when = q.parse_when(a.costly_after, dt.datetime.now())
        if not when:
            ap.error(f"--costly-after: cannot read a time from {a.costly_after!r}")
        costly = int(when.timestamp() * 1000)
    rec = asks.put(sess, questions, a.default.strip(), costly)
    user = store.user()
    if old:
        print(f"{old['id']} is dropped: \"{old['questions'][0]['question'][:120]}\"")
    print(f"Queued {rec['id']}: it shows under {lang.text('sec_todo')} in {user}'s queue"
          + (", first among them from " + pend.fmt_ms(costly) if costly else "")
          + ". Work on, or end your turn; a pending wait still wakes you. When "
          f"{user} comes to it, claude-focus types {asks.PREFIX} into this session: then ask it with "
          "AskUserQuestion (claude-focus ask --show prints it). Say in your final message that the question "
          "is queued and what you do meanwhile.")
    if not pend.app_running():
        print(f"WARNING: neither the claude-focus service nor a focus screen runs now. Tell {user}.")


def cmd_pending(argv):
    import argparse
    import datetime as dt

    from . import pending as pend
    from . import queue as q
    from . import sessions as sessions_mod

    ap = argparse.ArgumentParser(prog="claude-focus pending", description=store.say(PENDING_HELP),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--until", help="wake at this time (with --check: the latest time)")
    ap.add_argument("--check", help="shell command; exit 0 means the event happened")
    ap.add_argument("--every", type=int, default=5, help="minutes between checks (default 5)")
    ap.add_argument("--note", default="", help="what the session waits for")
    ap.add_argument("--needs", default="", help=store.say("what {user} must do meanwhile (the session "
                                                          "stays in their queue)"))
    ap.add_argument("--needs-from", help=store.say("with --needs: from when {user} should do it (HH:MM, +2h, "
                                                   "YYYY-MM-DD HH:MM); until then the session stays under PENDING"))
    ap.add_argument("--clear", action="store_true", help="end this session's wait")
    ap.add_argument("--show", action="store_true", help="show this session's wait")
    a = ap.parse_args(argv)

    sess = pend.own_session()
    if not sess:
        sys.exit("claude-focus pending: run this from inside a Claude Code session.")
    sid = sess["sessionId"]
    if a.clear:
        pend.clear_pending(sid)
        print(f"Wait cleared for {sess.get('name')}.")
        return
    if a.show:
        p = store.load_state().get("pending", {}).get(sid)
        print(p if p else "No wait set.")
        return
    if not a.until and not a.check:
        ap.error("give --until, --check, or both")
    until_ms = None
    if a.until:
        when = q.parse_when(a.until, dt.datetime.now())
        if not when or when <= dt.datetime.now():
            ap.error(f"--until: cannot read a future time from {a.until!r}")
        until_ms = int(when.timestamp() * 1000)
    needs_from = None
    if a.needs_from:
        if not a.needs:
            ap.error("--needs-from goes with --needs: the task it puts off")
        when = q.parse_when(a.needs_from, dt.datetime.now())
        if not when or when <= dt.datetime.now():
            ap.error(f"--needs-from: cannot read a future time from {a.needs_from!r}")
        needs_from = int(when.timestamp() * 1000)
    every = max(1, a.every)
    if a.check and pend.try_check(a.check, sess.get("cwd")) == 0:
        sys.exit("claude-focus pending: the check succeeds already now (exit 0), so this wait would wake "
                 "you at once. No wait is set. If the event has happened, continue now. If the check "
                 "tests a state that stays true (a count since a fixed date, mail or alerts not yet "
                 "marked as read), make it succeed only on something new, for example compare with a "
                 "count or time that you save now, and set the wait again.")
    needs, why = a.needs, None
    if not needs:  # the answer to the user's message must reach them
        why = pend.read_answer_reason(store.load_state(), sess,
                                      sessions_mod.last_user_answer(sess.get("cwd"), sid))
        needs = lang.text("read_answer") if why else ""  # pend.READ_ANSWER, in the user's language
    auto = bool(why)
    pend.set_pending(sess, until_ms, a.check, every, a.note, needs, needs_auto=auto, needs_from=needs_from)
    parts = []
    if until_ms:
        parts.append(("at the latest at " if a.check else "at ") + pend.fmt_ms(until_ms))
    if a.check:
        parts.insert(0, f"when the check succeeds (checked every {every} min)")
    user = store.user()
    if auto:
        print(f"Pending: {why}, so {sess.get('name')} shows under "
              f"{lang.text('sec_todo')} in their queue ({needs!r}) until they look at the session; then it leaves "
              "their queue. claude-focus wakes it " + " or ".join(parts) + ", with a message in its prompt.")
    elif a.needs:
        todo = lang.text("sec_todo")
        when = (f"stays under {lang.text('sec_pending')} until {pend.fmt_ms(needs_from)}, then shows under {todo}"
                if needs_from else f"shows under {todo}")
        print(f"Pending: {sess.get('name')} {when} in {user}'s queue with your "
              f"request ({a.needs!r}) until they mark it done. claude-focus wakes it "
              + " or ".join(parts) + ", with a message in its prompt. Say this request in your final "
              f"message as the step that waits on {user}; do not write that nothing is needed from them.")
    else:
        print(f"Pending: {sess.get('name')} leaves {user}'s queue. claude-focus wakes it "
              + " or ".join(parts) + ", with a message in its prompt.")
    if not pend.app_running():
        print("WARNING: neither the claude-focus service nor a focus screen runs now, so no "
              f"one wakes this session. Tell {user}.")


def cmd_restore(argv):
    """Open the last layout of the previous iTerm2 run again (after a crash)."""
    import argparse

    import iterm2

    from . import restore
    from . import sessions as sessions_mod

    ap = argparse.ArgumentParser(prog="claude-focus restore", description=restore.__doc__)
    ap.add_argument("--dry-run", action="store_true", help="only show what it would open")
    ap.add_argument("--yes", action="store_true", help="do not ask before opening")
    a = ap.parse_args(argv)
    if _herdr_keeps_layout("restore"):
        return
    snap = restore.previous_layout(restore.read_history(), restore.iterm_run())
    if not snap:
        print("No saved layout of an earlier iTerm2 run.")
        return
    rows = sessions_mod.list_sessions()
    if rows is None:
        sys.exit("claude-focus restore: cannot read the running Claude sessions.")
    windows, skipped = restore.plan(snap, {r["sessionId"] for r in rows}, bool(restore.focus_pane()))
    print("\n".join(restore.describe(snap, windows, skipped)))
    if not windows or a.dry_run:
        return
    if not a.yes and input("Open them now? [y/N] ").strip().lower() != "y":
        return
    store.update_state(lambda st: st.__setitem__("restore_handled", snap["at"]))
    iterm2.run_until_complete(lambda conn: restore.run(conn, windows, print))


AFTER_REBOOT = """
Saved. Now:
  1. Restart the Mac (Apple menu > Restart). In the dialog, untick "Reopen windows
     when logging back in". If iTerm2 asks about running sessions, close them.
  2. After you log in, open iTerm2. The claude-focus service then opens every
     window by itself (after about 10 s, then one window every 2 s), on the same
     displays and full screen as before. Do not type in iTerm2 while it works.
  3. Working sessions continue by themselves, sessions that asked you something
     ask again, and waits are set again.
If no window opens within 2 minutes, run: claude-focus restore
If you restart more than 30 minutes from now, run claude-focus reboot again."""


def cmd_reboot(argv):
    """Before a planned restart: save the layout with each session's status,
    stop the working sessions, and print what to do. After the restart, the
    service opens the layout by itself."""
    import argparse

    import iterm2

    from . import restore
    from . import sessions as sessions_mod
    from .iterm import Bridge

    ap = argparse.ArgumentParser(prog="claude-focus reboot", description=cmd_reboot.__doc__)
    ap.add_argument("--dry-run", action="store_true", help="only show what it would save")
    ap.add_argument("--yes", action="store_true", help="do not ask")
    a = ap.parse_args(argv)
    if _herdr_keeps_layout("reboot"):
        return

    async def run(conn):
        bridge = Bridge(conn)
        await bridge.start()
        await bridge.pane_map()
        rows = sessions_mod.list_sessions()
        if rows is None:
            sys.exit("claude-focus reboot: cannot read the running Claude sessions.")
        snap = await restore.take(bridge, rows, store.load_state(), with_status=True)
        print("\n".join(restore.describe_save(snap, rows)))
        if a.dry_run or not snap["windows"]:
            return
        working = [p for w in snap["windows"] for p in w["panes"] if p.get("status") == "busy"]
        stop = f" and stop the {len(working)} working session(s)" if working else ""
        if not a.yes and input(f"Save this layout{stop}? [y/N] ").strip().lower() != "y":
            print("Nothing saved.")
            return
        restore.save(snap, restore.iterm_run())
        if working:
            print("Stopping the working sessions:")
            await restore.stop_working(bridge, working, print)
        print(AFTER_REBOOT)

    iterm2.run_until_complete(run)


def cmd_hook(argv):
    """Claude Code hooks (~/.claude/settings.json). `hook prompt-submit` is
    the UserPromptSubmit hook: it ends the wait of a session that the user types
    into and tells Claude so, and tells a session that started before the last
    change of ~/.claude/CLAUDE.md to read it again. It never blocks a prompt."""
    import json

    from . import claudemd, pending as pend

    try:
        if argv[:1] == ["prompt-submit"]:
            hook = json.load(sys.stdin)
            context = "\n\n".join(x for x in (pend.on_prompt(hook), claudemd.notice(hook)) if x)
            if context:
                print(json.dumps({"hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit", "additionalContext": context}}))
    except Exception as ex:  # a broken hook must not stop the user's prompt
        store.log(f"hook error {argv}: {ex!r}")


LABEL = "com.claude-focus.service"
PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")


iterm_running = terminal.iterm_running


def cmd_daemon():
    """The background service (launchd runs this). It waits for a terminal
    (terminal.detect: herdr or iTerm2; without either, for Claude Desktop to
    host a session), then runs the engine: scoring, waker, hotkeys. When that
    terminal quits, or the sessions move to the other one, it exits and
    launchd starts it again."""
    from .app import App

    store.ensure()
    while not (kind := terminal.detect()):  # never let AppleScript start iTerm2
        time.sleep(20)
    store.log(f"service start in {kind} (pid {os.getpid()})")
    try:
        terminal.run(lambda bridge: App(bridge, headless=True).run_headless(), kind)
    finally:
        store.log(f"service stop (pid {os.getpid()})")


def _launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def lasting(path):
    """A path in Homebrew's Cellar (<prefix>/Cellar/claude-focus/0.1.0/...)
    as the same path under brew's opt link (<prefix>/opt/claude-focus/...),
    which brew keeps across upgrades; the Cellar folder goes away. Any other
    path as it is."""
    head, sep, tail = path.partition("/Cellar/")
    name, _, rest = tail.partition("/")
    rest = rest.partition("/")[2]
    if sep and rest and os.path.isdir(f"{head}/opt/{name}"):
        return f"{head}/opt/{name}/{rest}"
    return path


def cmd_install_daemon():
    if system.WINDOWS:
        from . import winservice
        winservice.install()
        print(f"Installed and started {winservice.LABEL}. Log: {winservice.LOG}")
        return
    import plistlib

    store.ensure()
    # The Python that runs this command (a venv's, or the one pip installed
    # into), with the folder that holds the package on PYTHONPATH, so the
    # service also runs from a checkout that is not installed.
    root = lasting(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    plist = {
        "Label": LABEL,
        "ProgramArguments": [lasting(sys.executable), "-m", "claude_focus", "daemon"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "ProcessType": "Interactive",
        "StandardOutPath": os.path.join(store.DIR, "service.log"),
        "StandardErrorPath": os.path.join(store.DIR, "service.log"),
        # The PATH of the shell that installs the service, so the scorer
        # finds `claude` and check commands find the tools they call.
        "EnvironmentVariables": {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": root},
    }
    os.makedirs(os.path.dirname(PLIST), exist_ok=True)
    with open(PLIST, "wb") as f:
        plistlib.dump(plist, f)
    domain = f"gui/{os.getuid()}"
    _stop_service(domain)
    # A bootstrap right after a bootout can fail with "5: Input/output
    # error" (seen 2026-10-21, while the old service was still going away).
    for attempt in range(5):
        r = _launchctl("bootstrap", domain, PLIST)
        if r.returncode == 0:
            break
        time.sleep(1 + attempt)
    else:
        sys.exit(f"launchctl bootstrap failed: {r.stderr.strip()}")
    print(f"Installed and started {LABEL}. Log: {plist['StandardOutPath']}")


def _stop_service(domain, seconds=10):
    """Boot the service out and wait until launchd no longer knows it:
    bootout returns before the old process is gone."""
    _launchctl("bootout", f"{domain}/{LABEL}")
    deadline = time.time() + seconds
    while time.time() < deadline and _launchctl("print", f"{domain}/{LABEL}").returncode == 0:
        time.sleep(0.3)


def cmd_uninstall_daemon():
    if system.WINDOWS:
        from . import winservice
        winservice.uninstall()
        print(f"Stopped and removed {winservice.LABEL}.")
        return
    _stop_service(f"gui/{os.getuid()}")
    if os.path.exists(PLIST):
        os.remove(PLIST)
    print(f"Stopped and removed {LABEL}.")


def cmd_service_status():
    from . import __version__, update
    kind = update.install_kind()
    print(f"claude-focus {__version__} ({'a git checkout' if kind == 'checkout' else kind})")
    newer = update.available(store.load_state(), kind)
    if newer:
        print(f"claude-focus {newer} is out: claude-focus update")
    print(f"terminal: {terminal.describe(terminal.detect())}")
    from . import desktop, sessions
    hosted = [r for r in sessions.list_sessions() or [] if desktop.hosted(r)]
    if hosted:
        alive = sum(desktop.mod_alive(r["sessionId"]) for r in hosted)
        print(f"Claude Desktop: {len(hosted)} session(s), the claude-focus mod runs in {alive}"
              + ("" if alive == len(hosted) else " (a session loads it at its next start)"))
    if system.WINDOWS:
        from . import winservice
        print("\n".join(winservice.status()))
        return
    r = _launchctl("print", f"gui/{os.getuid()}/{LABEL}")
    if r.returncode != 0:
        print("Service not installed.")
        return
    for line in r.stdout.splitlines():
        if line.strip().startswith(("state =", "pid =", "last exit code")):
            print(line.strip())


def cmd_search(query):
    """Past sessions that match the words (history.search), each with the
    command that resumes it."""
    from . import history
    from .app import ago, short_path
    if not os.path.exists(history.DB):
        sys.exit("claude-focus search: no index yet. The service builds it within a minute "
                 "(or run `claude-focus index`).")
    hits = history.search(query)
    if not hits:
        print(f"No past session matches {query!r}.")
    for h in hits:
        print(f"{h['label']}  ({short_path(h['cwd'])}, {ago(h['last_at'])})")
        if h["snippet"]:
            print("    " + h["snippet"].replace("\x01", "").replace("\x02", "")[:160])
        shell = "powershell" if system.WINDOWS else "zsh"
        print("    " + terminal.start_command(shell, h["cwd"], terminal.command_line(
            shell, ["claude", "--resume", h["session"]])).strip("\x15\x1b\r"))


def main():
    system.utf8_stdio()
    args = sys.argv[1:]
    if not args:
        from .app import main as tui
        tui()
    elif args[0] in ("--version", "-V"):
        from . import __version__
        print(f"claude-focus {__version__}")
    elif args[0] == "list" and args[1:] in ([], ["--json"]):
        cmd_list(as_json=bool(args[1:]))
    elif args[0] == "go" and len(args) <= 2:
        cmd_go(args[1] if args[1:] else None)
    elif args[0] in ("done", "snooze"):
        cmd_mark(args[0], args[1:])
    elif args[0] == "show":
        cmd_show()
    elif args[0] == "pending":
        cmd_pending(args[1:])
    elif args[0] == "ask":
        cmd_ask(args[1:])
    elif args[0] == "hook":
        cmd_hook(args[1:])
    elif args[0] == "restore":
        cmd_restore(args[1:])
    elif args[0] == "reboot":
        cmd_reboot(args[1:])
    elif args[0] == "daemon":
        if system.WINDOWS and args[1:] != ["--run"]:
            from . import winservice
            winservice.supervise()  # the Run key starts this; it runs `daemon --run`
        else:
            cmd_daemon()
    elif args[0] == "install-daemon":
        cmd_install_daemon()
    elif args[0] == "uninstall-daemon":
        cmd_uninstall_daemon()
    elif args[0] == "status":
        cmd_service_status()
    elif args[0] == "cost":
        from . import costs
        print(costs.report())
    elif args[0] == "index" and len(args) == 1:
        from . import history
        history.run()
    elif args[0] == "update" and len(args) == 1 and not system.WINDOWS:
        from . import update
        ok, text = update.run()
        print(text)
        sys.exit(0 if ok else 1)
    elif args[0] == "update" and args[1:] in ([], ["--detached"]):
        # What auto_update does, now: the focus screen quits, the install runs in
        # a script of its own, which starts the service again, and the service
        # opens the focus screen again. Always so on Windows, where uv cannot
        # replace the files of a running claude-focus.
        from . import update
        kind = update.install_kind()
        if not update.commands(kind):
            sys.exit(f"claude-focus update: a {kind} install does not update itself")
        update.update_detached(kind, update.close_focus_screen())
        print(f"The update runs in the background (about a minute); its output goes to {update.LOG}. "
              "The focus screen opens again by itself.")
    elif args[0] == "search" and len(args) > 1:
        cmd_search(" ".join(args[1:]))
    elif args[0] == "setup" and set(args[1:]) <= {"--yes", "--dry-run", "--desktop"}:
        from . import setup
        setup.Setup(yes="--yes" in args, dry_run="--dry-run" in args, desktop="--desktop" in args).run()
    elif args[0] == "uninstall" and set(args[1:]) <= {"--purge"}:
        from . import setup
        setup.uninstall(purge="--purge" in args)
    else:
        print("usage: claude-focus [setup [--yes] [--dry-run] [--desktop] | uninstall [--purge] | list [--json] | go [<session>] | "
              "done <session> | snooze <session> <when> [note] | show | "
              "pending --help | ask --help | search <words> | index | update [--detached] | restore [--dry-run] | reboot [--dry-run] | cost | "
              "status | install-daemon | uninstall-daemon | --version]")
        sys.exit(2)

# The claude-focus queue inside Claude Code

This plugin shows the queue of [claude-focus](https://github.com/nejko/claude-focus)
inside a Claude Code session: in the Code tab of the Claude desktop app, and in
the terminal. It is for a person who works in Claude Desktop and has no focus
screen in a terminal. The plugin's name is `focus-queue`, because Claude Code
keeps names that start with `claude-` for Anthropic's own plugins.

The claude-focus engine must run on the same computer: the plugin only reads
the queue that the engine writes, and acts through the `claude-focus`
command.

## What it shows

**The pane.** The sections of the focus screen, short:

- NEED YOU: a card for each session. Its first line holds the priority as a
  bar (grey, in the accent colour when it is high or a dialog is open), the
  session's name as Claude Desktop's sidebar shows it, how long it has waited,
  and two small buttons: ✓ (done) and +1 h (snooze for an hour). Under it, the
  request, on up to two lines; then what kind of request it is, an open dialog,
  a wake-up that could not be sent, and "this session". A card that needs you
  most has a border in the accent colour.
- YOUR TO-DOS: a card each, as above, without the bar and without +1 h; its
  caption says what the session waits for meanwhile.
- PENDING: one line each: when it wakes (the time today, else the day), the
  name, which goes there, and what it waits for.
- WORKING and FREE: one line with their counts and names.

In the desktop app a click anywhere on a card, but on ✓ and +1 h, goes to
its session (`claude-focus go <session>`), and the card is tinted while the
pointer is over it: the card's body is a `Client` (hooks/card.tsx) that
posts `{ go: <session> }` to the plugin. Where a pane draws no `Client` (VS
Code, the phone) and on the terminal, whose pane is used with the keys, each
card ends in a button "Go →" instead. A pending session's name goes there
too. ✓ and +1 h run `claude-focus done` and `snooze <session> +1h`. What the
command prints shows for a few seconds. The buttons always show: hiding them
until the pointer is over a card is not possible in Claude Desktop 6.28899,
which does not apply a Box's `hover`.

Type `/claude-focus` (or `/queue`) to open the pane. (`/focus` is a command of
Claude Code's own.) In the desktop app, where a pane opens beside the
conversation, the plugin opens it by itself once per session. It starts
small, as a widget that shows how many sessions need you and which one is
next; expand it to see the rows and their buttons. A terminal session never
opens it by itself: the terminal has the claude-focus screen. Opened there
with `/claude-focus`, the pane takes the keys: 1 to 9 go to the first nine
cards (NEED YOU, then YOUR TO-DOS), Tab and the arrows move, Enter presses,
Esc goes back to the prompt, and ctrl+x tab or a click takes the keys into
the pane again. A line under the pane says so.

**The row above the prompt.** While another session needs you, one line
names it, with a button that goes there:

    claude-focus · 2 need you · next: notes: Send the offer?   [ go ]

There is no row when no session needs you, when this session is the next one,
or when the engine does not run.

When the engine does not run (no queue file, or none written in the last two
minutes), the pane says "claude-focus is not running" and shows no rows.

## Options

Set them when you install the plugin, or later in `/config`.

- `command` (default `claude-focus`): the program that the buttons run. It is
  split into words at spaces; put a path with spaces in double quotes. Words
  after the program go before `go`, `done` or `snooze`, so a wrapper works:
  `uvx claude-focus`, or `"C:\Program Files\focus\claude-focus.exe"`. With the
  default, the plugin first looks for the program where uv and Homebrew put
  it (`~/.local/bin`, `/opt/homebrew/bin`, `/usr/local/bin`; on Windows
  `%USERPROFILE%\.local\bin\claude-focus.exe`), because a session that the
  desktop app starts may not have those folders on its PATH.
- `language`: `en` (English, the default) or `sl` (Slovenian): the pane's own
  words, and the kinds of rows (`decision` shows as "odločitev"). A row's
  line and a wake-up's reason come from the engine: claude-focus's own
  setting `"language"` in its `config.json` puts those into Slovenian.
- `band`: where the row above the prompt shows, which names the session that
  needs you most, with its button `go`: `desktop` (the default) only in the
  Claude desktop app, since a terminal has the claude-focus screen; `all`
  also in terminal sessions; `off` nowhere, the queue only in the pane
  (`/claude-focus`).

A change through `claude plugin configure` reloads the plugin in the sessions
that run, which write one line about it into their conversation.

## Files

All are in `~/.claude-focus` (on Windows `%USERPROFILE%\.claude-focus`), or in
`$CLAUDE_FOCUS_DIR` when that is set, as for the engine.

- `queue.json`: read every 3 seconds. The engine writes it; the docstring of
  `claude_focus/snapshot.py` describes every field.
- `mod/<session id>.json`: written every 3 seconds, so the engine knows that
  the plugin runs in that session:
  `{"session": "<id>", "at": <Unix ms>, "surface": "desktop", "version": "0.1.0"}`.
  `surface` is where the plugin last drew (`terminal`, `desktop`, ...), or
  `null` before it has drawn. Claude Code gives a plugin no way to rename a
  file, so the file is written in place: a reader that finds it half written
  reads it again later.
- `mod/inbox/<session id>.txt`: a message for that session. The plugin moves
  it to `mod/inbox/<session id>.taken` (with `mv`, on Windows `move`), reads
  it, removes it, and sends its text to the session as a prompt. Moving it
  first means that a message is never sent twice. While the session works,
  the prompt waits for the end of that turn.

## Install

`claude-focus setup --desktop` installs it from the claude-focus package. By
hand, from the installed package's folder:

    claude plugin install focus-queue --marketplace <the claude_focus/mod folder>

From the repository, at the prompt of a terminal session:

    /plugin install focus-queue --marketplace nejko/claude-focus

From a shell:

    claude plugin install focus-queue --marketplace nejko/claude-focus

In the desktop app: click + next to the prompt box, then Plugins, Add
marketplace with `nejko/claude-focus`, then Add plugin.

## Development

The plugin is the folder `claude_focus/mod` of the claude-focus repository (it
ships inside the Python package, so `claude-focus setup --desktop` installs it
from there): a manifest
(`.claude-plugin/plugin.json`), one hooks module (`hooks/register.tsx`, with
`hooks/queue.ts` and `hooks/text.ts`), and the types of what it keeps
(`types/index.d.ts`).

    claude plugin validate claude_focus/mod   # what the engine will load, and what it refuses
    claude plugin test claude_focus/mod       # the tests in hooks/*.test.ts(x)

To run it from the folder:

- For one terminal session: `claude --plugin-dir /path/to/claude-focus/claude_focus/mod`.
  An interactive session loads the module again when you save a file.
- As an installed plugin that is read from the folder:
  `claude plugin marketplace add /path/to/claude-focus`, then
  `claude plugin install focus-queue@claude-focus`. After an edit, run
  `/reload-plugins` in the session. The folder of the mod is a marketplace of
  its own too (`.claude-plugin/marketplace.json` beside the manifest), so
  `claude plugin install focus-queue --marketplace /path/to/mod` works
  where the mod is copied without the rest of the repository.
- For sessions that the desktop app starts, where no flag can be given: put
  the folder in `CLAUDE_CODE_PLUGIN_DIRS`, in the `env` block of
  `~/.claude/settings.json`. Several folders are separated by `:` (on Windows
  `;`). Add `"CLAUDE_CODE_PLUGIN_DIR_WATCH": "1"` there too to load the
  module again when you save a file.

Run Claude Code with `--debug` to see why a part did not load or a hook was
skipped; the plugin writes its own failures there too, each once.

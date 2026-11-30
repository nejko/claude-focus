"""The language of what the user reads, config "language": "en" (the
default) or "sl" (Slovenian).

It covers what reaches the user outside the focus screen: the messages that
claude-focus types or submits into sessions (Claude Desktop shows them in
its chat), the reasons of wake-ups as they are stored, the queue's own row
texts, what go, done and snooze print (the pane in Claude Desktop shows it),
and the language in which the scorer writes its request and reason. The
focus screen, the logs and the messages for Claude in hooks stay English.

The machine prefixes ([claude-focus wake-up], [claude-focus ask],
[claude-focus reminder], [claude-focus restore]) are the same in every
language: the prompt hook and the transcript reader recognise claude-focus's
own messages by them (pending.on_prompt, sessions._typed_by_user).

A text keeps its English form, word for word, under "en": with the default
language every message is as it was before this module."""
import datetime as dt
import re

from . import store

LANGUAGES = ("en", "sl")
FIELD = re.compile(r"\{(\w+)\}")
DAYS_SL = ("pon", "tor", "sre", "čet", "pet", "sob", "ned")  # Monday first, as datetime.weekday counts
DAYS_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

SAFE_STEP_SL = (" Pred vsakim nepovratnim korakom ali korakom navzven (pošiljanje, uvedba, objava, plačilo, "
                "brisanje) naj ga {User} najprej potrdi, razen če je točno ta korak že potrjen.")

# Every text by key: its English and its Slovenian form. {name} is a field
# that the caller fills in (fill); {user} and {User} are left for store.say.
TEXTS = {
    # pending.wake_message, pending.late_wake_message
    "wake_time": {"en": "The time you set has come ({when})",
                  "sl": "Nastavljeni čas je tu ({when})"},
    "wake_time_check": {"en": "Your check did not succeed by {when} (last exit code {rc})",
                        "sl": "Tvoje preverjanje do {when} ni uspelo (zadnja izhodna koda {rc})"},
    "wake_check": {"en": "Your check succeeded: `{check}`",
                   "sl": "Tvoje preverjanje je uspelo: `{check}`"},
    "wake_output": {"en": " (output: {output})", "sl": " (izpis: {output})"},
    "wake_note": {"en": ' You set this wait for: "{note}".', "sl": ' To čakanje je za: "{note}".'},
    "wake_not_seen": {"en": " {User} has not looked at your last answer yet.",
                      "sl": " Tvoj zadnji odgovor še čaka, da ga {User} prebere."},
    "wake_needs": {"en": ' {User} has not marked your request done yet: "{needs}".',
                   "sl": ' Tvoja prošnja še ni označena kot opravljena: "{needs}".'},
    "wake_tail": {"en": (" Check the current state now and do the next step you planned. Before any "
                         "irreversible or outward-facing step (send, deploy, publish, pay, delete), ask "
                         "{user}, unless they already approved exactly that step. If you must wait again, run "
                         "claude-focus pending again."),
                  "sl": (" Zdaj preveri trenutno stanje in naredi naslednji načrtovani korak." + SAFE_STEP_SL
                         + " Če moraš spet čakati, znova zaženi claude-focus pending.")},
    "wake_late": {"en": "{message} (This wake-up is late: it is from {when}.)",
                  "sl": "{message} (To bujenje prihaja pozno: nastalo je {when}.)"},
    "wake_ended": {"en": "{prefix} Your claude-focus wait ended at {when}: {reason}.{tail}",
                   "sl": "{prefix} Tvoje čakanje claude-focus se je končalo {when}: {reason}.{tail}"},
    "it_ended": {"en": "it ended", "sl": "končalo se je"},
    # asks.here_message
    "here": {"en": ('{prefix} {User} is here for your question {id}: "{question}"{more}. Ask it now with '
                    "AskUserQuestion, with the questions and options you queued (`claude-focus ask --show` "
                    "prints them). The queued copy is gone; if you cannot ask now, queue it again with "
                    "claude-focus ask."),
             "sl": ('{prefix} {User} je tu zaradi tvojega vprašanja {id}: "{question}"{more}. Zdaj ga postavi z '
                    "AskUserQuestion, z vprašanji in možnostmi, ki si jih dal v vrsto (`claude-focus ask --show` "
                    "jih izpiše). Kopije v vrsti ni več; če zdaj ne moreš vprašati, ga znova daj v vrsto s "
                    "claude-focus ask.")},
    "here_more": {"en": " (and {n} more)", "sl": " (in še {n})"},
    # app.NUDGE_TEXT
    "nudge": {"en": ("[claude-focus reminder] Your last message leaves {user} a decision or a step, but you did "
                     "not ask with AskUserQuestion. Ask it now with AskUserQuestion: one question per decision, "
                     "each option a concrete action. If nothing is needed from {user}, say so in one line."),
              "sl": ("[claude-focus reminder] Tvoje zadnje sporočilo pušča odločitev ali korak, ki ga mora narediti "
                     "{User}, a nisi vprašal z AskUserQuestion. Vprašaj zdaj z AskUserQuestion: eno vprašanje za "
                     "vsako odločitev, vsaka možnost naj bo konkreten korak. Če ni potrebno nič, to povej v eni "
                     "vrstici.")},
    # restore.RESUME_MESSAGES (iTerm2): the first message of a resumed session, by its saved status
    "restore_busy": {"en": ("[claude-focus restore] {User} restarted the computer, and this session was stopped "
                            "while it worked. Check the current state now and continue the task you were doing. "
                            "Before any irreversible or outward-facing step (send, deploy, publish, pay, delete), "
                            "ask {user}, unless they already approved exactly that step."),
                     "sl": ("[claude-focus restore] Računalnik je bil znova zagnan in ta seja je bila ustavljena "
                            "med delom. Zdaj preveri trenutno stanje in nadaljuj nalogo, ki si jo delal."
                            + SAFE_STEP_SL)},
    "restore_shell": {"en": ("[claude-focus restore] {User} restarted the computer, and the background shells of "
                             "this session ended. Check what they did, start again what must still run, and "
                             "continue the task you were doing. Before any irreversible or outward-facing step "
                             "(send, deploy, publish, pay, delete), ask {user}, unless they already approved "
                             "exactly that step."),
                      "sl": ("[claude-focus restore] Računalnik je bil znova zagnan in ukazi te seje v ozadju so se "
                             "končali. Preveri, kaj so naredili, znova zaženi, kar mora še teči, in nadaljuj "
                             "nalogo, ki si jo delal." + SAFE_STEP_SL)},
    "restore_waiting": {"en": ("[claude-focus restore] {User} restarted the computer while you waited for their "
                               "answer, so your open question (or permission prompt) was closed. Show it to them "
                               "again now: ask the same question again, or retry the step that needed their "
                               "permission."),
                        "sl": ("[claude-focus restore] Računalnik je bil znova zagnan, medtem ko si čakal na "
                               "odgovor, zato se je tvoje odprto vprašanje (ali prošnja za dovoljenje) zaprlo. Zdaj "
                               "ga pokaži znova: postavi isto vprašanje ali ponovi korak, ki je potreboval "
                               "dovoljenje.")},
    # sleep.ASLEEP_NOTE
    "asleep_note": {"en": (" (claude-focus ended this session's process while it waited, to free memory, and "
                           "resumed it now: background tasks, cron jobs and MCP connections of the old process are "
                           "gone, and browser tab ids may have changed.)"),
                    "sl": (" (claude-focus je med čakanjem končal proces te seje, da sprosti pomnilnik, in ga zdaj "
                           "znova zagnal: opravila v ozadju, opravila cron in povezave MCP starega procesa so "
                           "izginili, oznake zavihkov brskalnika so se morda spremenile.)")},
    # the queue's own row texts (queue.classify, pending.READ_ANSWER, snooze notes)
    "read_answer": {"en": "Read its answer to your message", "sl": "Preberi njen odgovor na tvoje sporočilo"},
    "snoozed_until": {"en": "snoozed until {when}", "sl": "odloženo do {when}"},
    "waits_check": {"en": "waits for a check", "sl": "čaka na preverjanje"},
    "waits": {"en": "waits", "sl": "čaka"},
    # the queue's sections as the user reads them (the mod's pane, text.ts), in what
    # claude-focus pending and ask print: a session that names them uses these words
    "sec_need": {"en": "NEED YOU", "sl": "ČAKAJO NATE"},
    "sec_todo": {"en": "YOUR TO-DOS", "sl": "TVOJE NALOGE"},
    "sec_pending": {"en": "PENDING", "sl": "ČAKAJO"},
    "snoozed": {"en": "snoozed", "sl": "odloženo"},
    "marked_done": {"en": "you marked it done", "sl": "označeno kot opravljeno"},
    "waits_until_then": {"en": "waits until then", "sl": "čaka do takrat"},
    "nothing_needed": {"en": "nothing needed", "sl": "nič ni potrebno"},
    "report_seen": {"en": "you have seen its report", "sl": "poročilo je videno"},
    # the scorers (scorer.py, jev.py): the language of the request and of the reason
    "score_ask_language": {"en": "English", "sl": "Slovenian"},
    "score_reason_language": {"en": "", "sl": ", in Slovenian"},
    "ask_line_language": {"en": "the language of the last message", "sl": "Slovenian"},
    "jev_reason": {"en": "jev: {level} ({share}), confidence {confidence}",
                   "sl": "jev: {level} ({share}), zanesljivost {confidence}"},
    "jev_level_0": {"en": "nothing needed", "sl": "nič ni potrebno"},
    "jev_level_1": {"en": "whenever", "sl": "kadar koli"},
    "jev_level_2": {"en": "this week", "sl": "ta teden"},
    "jev_level_3": {"en": "today", "sl": "danes"},
    "jev_level_4": {"en": "drop everything", "sl": "takoj"},
    # jev's line when the session's own text gives none (English: jev.KINDS)
    "jev_ask_decision": {"sl": "Izberi med možnostmi ali odgovori na vprašanje"},
    "jev_ask_action": {"sl": "Naredi korak sam: pošlji, podpiši, izdaj, klikni ali plačaj"},
    "jev_ask_login": {"sl": "Prijavi se, kjer seja to zahteva"},
    "jev_ask_review": {"sl": "Preberi in potrdi"},
    "jev_ask_info": {"sl": "Seja samo poroča: preberi jo"},
    "jev_ask_nothing": {"sl": "Seja je končana; nič ni potrebno"},
}

# English texts that other modules make (why a wake-up was not sent, the
# reason of a wake-up, what go, done and snooze print) and their Slovenian
# form. A pattern matches the whole text; the form is a template whose {1},
# {2} ... are the pattern's groups, or a function of the match.
RENDER_SL = [
    (r"the time came", "prišel je čas"),
    (r"the check succeeded", "preverjanje je uspelo"),
    (r"the check did not succeed in time", "preverjanje ni uspelo pravočasno"),
    (r"Claude Desktop takes no typed message, and the claude-focus mod does not run in it",
     "Claude Desktop ne sprejme vtipkanega sporočila, mod claude-focus pa v tej seji ne teče"),
    (r"the session waits on a question", "seja čaka na odgovor na vprašanje"),
    (r"the session is not at its prompt \(status (.+)\)", "seja ni pri pozivu (stanje {1})"),
    (r"the mod has not taken the last message for it yet", "mod še ni prevzel prejšnjega sporočila zanjo"),
    (r"the message for the mod was not written \((.*)\)", "sporočilo za mod ni bilo zapisano ({1})"),
    (r"the prompt has a draft", "v pozivu je osnutek"),
    (r"the screen shows no empty prompt", "na zaslonu ni praznega poziva"),
    (r"no (.+) pane", "ni podokna v {1}"),
    (r"its (.+) pane is gone", "njenega podokna v {1} ni več"),
    (r"(.+) opened no window for it", "{1} zanjo ni odprl okna"),
    (r"the new window took no text", "novo okno ni sprejelo besedila"),
    (r"its pane took no text", "njeno podokno ni sprejelo besedila"),
    # go, done and snooze (cli.cmd_go, cli.cmd_mark): the pane shows what they print
    (r"(.+) marked done\. It comes back when it changes\.", "{1}: opravljeno. Vrne se, ko se spremeni."),
    (r"(.+) snoozed until (\w{3}) (\d\d:\d\d)\.",
     lambda m: f"{m[1]}: odloženo do {day_sl(m[2])} {m[3]}."),
    (r"(.+) asks you a question\. Answer it, or snooze it \(s\)\.", "{1} te nekaj sprašuje. Odgovori ali odloži."),
    (r"(.+): question (\S+) removed \(the session is not told\)\.",
     "{1}: vprašanje {2} je odstranjeno (seja tega ne izve)."),
    (r"(.+): your part is done\. It still waits for: (.*)\.", "{1}: tvoj del je opravljen. Še vedno čaka na: {2}."),
    (r"(.+): Claude Desktop did not open it \((.*)\)\.", "{1}: Claude Desktop je ni odprl ({2})."),
    (r"Nothing needs you now\.", "Zdaj nič ne čaka nate."),
    (r"no session (.+) in the queue", "seje {1} ni v vrsti"),
    (r"(\d+) sessions match (.+): name it by its session id", "{1} sej ustreza {2}: navedi id seje"),
]
RENDER = {"sl": [(re.compile(p, re.S), form) for p, form in RENDER_SL]}


def current(cfg=None):
    """The configured language: "en" or "sl" (anything else counts as "en")."""
    language = (cfg if cfg is not None else store.load_config()).get("language") or "en"
    return language if language in LANGUAGES else "en"


def fill(template, fields):
    """The template with its {name} fields filled in. In one pass, so braces
    in a value stay as they are; a field that is not given ({user}) stays."""
    return FIELD.sub(lambda m: str(fields[m[1]]) if m[1] in fields else m[0], template)


def text(key, cfg=None, **fields):
    """The text of key in the configured language (English where it has no
    form in that language), with its fields filled in."""
    forms = TEXTS[key]
    return fill(forms.get(current(cfg)) or forms.get("en", ""), fields)


def render(english, cfg=None):
    """An English text that another module made (RENDER_SL), in the
    configured language; a text it does not know stays English."""
    for pattern, form in RENDER.get(current(cfg), ()):
        m = pattern.fullmatch(english or "")
        if m:
            return form(m) if callable(form) else fill(form, {str(i): g for i, g in enumerate(m.groups(), 1)})
    return english


def day_sl(day):
    """An English short day name (Wed) as the Slovenian one (sre)."""
    return DAYS_SL[DAYS_EN.index(day)] if day in DAYS_EN else day


def when(ms, cfg=None):
    """Unix ms as local time, for a message: "Wed 25 Nov 14:06" (as
    pending.fmt_ms), in Slovenian "sre 25. 11. ob 14:06"."""
    at = dt.datetime.fromtimestamp(ms / 1000)
    if current(cfg) == "sl":
        return f"{DAYS_SL[at.weekday()]} {at.day}. {at.month}. ob {at:%H:%M}"
    return at.strftime("%a %d %b %H:%M")

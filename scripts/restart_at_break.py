#!/usr/bin/env python3
"""Pit Stop, part 2: the pit stop itself (fleet mode, optional, Linux/macOS + tmux).

Claude Code downloads updates by itself, but a running session keeps its old
version until it restarts, and only a /restart TYPED at its prompt does that.
This helper types into a session's tmux pane ONLY when that is cheap and
safe, so every session moves to the newest version at a break.

  restart_at_break.py                dry run: print decisions, change nothing
  restart_at_break.py --live         act (run it every 2-10 minutes from a
                                     systemd user timer, launchd or cron;
                                     /pit-stop setup installs one)
  restart_at_break.py --only NAME    look at one session only (a canary)

WHAT IT COSTS. A restart by itself is free: no turn starts. A new version
does rebuild the prompt cache from the top at the session's next turn, so the
cost of a restart grows with the context. Anything TYPED with Enter starts a
turn. So the helper restarts when the context is small or the cache is cold
anyway, and never types a note into a big session whose cache has gone cold.

A session behind the newest version is handled like this (first match):
  1. WORKING (Claude Code does not report it idle, text in the input box, a
     dialog or work on screen): skipped.
  2. BACKGROUND JOBS (Claude Code refuses /restart while they run): the helper
     leaves an ask for the session. The plugin's Stop hook hands it over at
     the end of the session's next turn; Claude sorts its jobs, writes the
     ones it will start again into a file, stops them, and goes idle. A
     session that has not loaded the plugin's hooks gets the same ask typed
     once, only while its cache is warm or its context small. Asked again
     after ask_again seconds (12 h).
  3. AT A BREAK, which is ONE of:
       (a) it COMPACTED in the last compact_window seconds (1800) and has been
           idle >= min_idle_after_compact (60): the context is as small as it
           will get;
       (b) small context (< ctx_max, 100K) and idle >= min_idle (300);
       (c) idle >= cold_idle (3600): the cache is cold anyway, and since no
           note is typed the restart costs nothing until its next turn;
       (d) it wrote its re-arm list and stopped its jobs (step 2), idle >= 60 s;
       (e) a newer Claude Code has been here for behind_after (7200) and it is
           idle >= behind_idle (600), whatever its context: a session that a
           message wakes every quarter of an hour never reaches (c)
     -> /restart. Then it confirms the SAME session id on the newest version.
     Only if the session listed jobs to start again does it type one note
     saying so. With no list nothing is typed.
  4. BIG AND WARM (context >= ctx_max, no compaction lately, idle between
     min_idle_before_compact (300) and 80% of cache_ttl (3600), so the cache
     still holds): the helper types /compact. Summarizing from a warm cache is
     cheap, and the next run finds the session at break (a) and restarts it on
     a small context. compact_before_restart: false switches this off; then
     big sessions wait for their own compaction or for (c).
  5. Anything else: skipped, with the reason in the log.
THE QUIET-SESSION PIT STOP (idle_compact_after, seconds, off by default; 2400
is a good value). A session that has been quiet that long, over its idle
point (from /pit-stop optimize; else Claude Code's default, 200K), with its
cache still warm, gets /compact typed, whether or not it is on the newest
version and whether or not it has background jobs. Claude Code does this by
itself shortly before the cache expires (about 53 minutes with the 1-hour
cache), but on the fleet this was measured on it reached only about a third
of the big quiet sessions: in 7 days 422 wake-ups of 200K or more paid for
the whole context again. Otherwise a session on the newest version is left
alone.

Typing is checked: the helper presses Enter only if the input box holds
exactly what it typed; otherwise it clears the line and backs off that
session (30 min, doubling, at most 12 h). At most max_per_run restarts and
max_per_run compactions per run (default 1 each). After a /restart (done,
refused or not confirmed) a session is left alone for restart_cooldown
seconds (6 h). A session that did not restart when asked is not typed into
again and again: where its screen shows "Unknown command: /restart" there is
no second try while the same process runs, and where nothing confirmed the
restart there is one. Its agent is not asked again to stop its jobs, and the
needs-you list names it at once. A refusal ("Can't restart") can pass, so it
is tried again after restart_cooldown, at most four refusals in a row. A session that stopped its jobs for a restart the helper then
could not do is told, after consent_timeout (30 min), to start them again.

RELOAD (reload_plugins: true; off by default). A session loads a plugin's
hooks when its process starts, and a session already on the newest Claude
Code is never restarted. The helper types /reload-plugins (a local command:
no turn starts) into a session whose Pit Stop hooks are MISSING or WRONG: it
started before the plugin was installed and has none; or the version folder
its hooks run from has been removed; or the plugin's hook generation
(hooks/generation.json, raised only when a running session must reload) is
not the installed one. A session that merely runs an older release's hooks
of the same generation is left alone. It is typed at a break, when that is
cheap: right after a compaction, on a small context, or when the cache has
gone cold. A reload can make the session's next turn write its context to the
prompt cache again, so a big session with a warm cache waits (reload_warm:
true lifts that). reload_only_names, if set, limits it to those names (for a
staged roll-out). It is confirmed by the "Reloaded:" line on screen; at most
max_per_run per run; a try is not repeated for reload_retry seconds (6 h).
A session the helper restarts in the same run is not also reloaded.

Config (optional) ~/.claude/pit-stop/restart.json:
  {"tmux_socket": null,            # tmux -L name; null = default server
   "not_first": [],                # names or patterns never tried first after a hold on all restarts (G4.105)
   "herdr": null,                  # null or not there: a session in no tmux pane is looked for in Herdr too (G4.154);
                                   # false: never; true or a path: Herdr's panes also by the session id it names
   "allow_names": [],              # if set, ONLY these session names
   "deny_names": [], "deny_name_globs": [], "deny_paths": [],
   "ctx_max": 100000, "min_idle": 300, "max_per_run": 1,
   "compact_window": 1800, "min_idle_after_compact": 60, "cold_idle": 3600,
   "behind_after": 7200, "behind_idle": 600,
   "compact_before_restart": true, "min_idle_before_compact": 300,
   "cache_ttl": 3600, "compact_retry": 21600, "idle_compact_after": null,
   "ask_again": 43200, "ask_fallback_after": 1800, "consent_timeout": 1800,
   "restart_cooldown": 21600,
   "jobs_escalate_days": 3,        # behind this many days because background jobs never stop: the ask says to stop
                                   # ALL of them at the next point where nothing is lost, real work too (0 = never)
   "plugin_updates": "off",        # "pit-stop": keep this plugin up to date; "all": every plugin installed for the
                                   # user; with Claude Code's own commands, before restarting anyone (see update_plugins)
   "plugin_update_every": 86400,
   "answer_home_trust": false,     # true, only at your own word (setup.py --home-folder on): should Claude Code ask its
                                   # folder question after this helper restarted a session in your home folder, it gets
                                   # Yes, for that one start; no other question, no other folder
   "claude_updates": "off",        # "auto": when this machine's Claude Code is behind the newest release, run the
                                   # one update its install method allows (claude update, brew, mise; never sudo,
                                   # never a project's pin, never against hold_claude_version in config.json or a
                                   # switched-off updater), then restart sessions onto it at a break as usual
   "claude_update_after": 7200,    # wait this long after Pit Stop first sees a release (Claude Code's own updater first)
   "claude_update_retry": 21600,   # after a try, at most one more per release this often
   "off_list_reasons": {},         # {"Session name": "why it is kept off"}: shown in needs-you.md and the weekly notice
   "reload_plugins": false, "reload_only_names": [], "reload_warm": false,
   "reload_retry": 21600,
   "needs_you": true,              # keep ~/.claude/pit-stop/needs-you.md (hourly) and tell notify_command when it changes
   "fleet_tune": true,             # when tuning is on (config.json "auto_tune"): tune the folder of every
                                   # running session the helper may touch once a day ("tune_every_days"), one folder per run, in the
                                   # background, and not while the machine is busy (see start_tune)
   "mismatch_backoff": 1800, "mismatch_backoff_max": 43200,
   "redraw_box": true,             # an input box that cannot be read (a message lies over it): have that screen drawn
                                   # again once, its window one row lower and back; false: never resize a window
   "notify_command": null}         # e.g. ["notify-send", "pit-stop"]; gets the message as last arg
Sessions come from Claude Code's local registry (~/.claude/sessions/*.json,
not a public interface); if it gives nothing usable the documented
`claude agents --json` listing is used. A session it cannot read is skipped.
"""
import sys
if sys.version_info < (3, 9):   # row P66: the floor, read before anything else; the file parses on 3.6
    sys.exit("Pit Stop: this Python is %d.%d.%d, and Pit Stop needs 3.9 or newer; it did nothing." % sys.version_info[:3])
import calendar
import fnmatch
import json
import os
import re
import subprocess
sys.dont_write_bytecode = True   # rule 23: no __pycache__ beside the plugin's code (G12.9)
os.umask(os.umask(0) | 0o022)   # rule 28: nothing we make has group or other write (G12.12)
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pitstop_common as pc  # noqa: E402
import hold as holdfile  # noqa: E402  (the Windstorm hold file, G4.106; copied byte for byte)

LIVE = "--live" in sys.argv
ONLY = None
if "--only" in sys.argv:
    _i = sys.argv.index("--only")
    ONLY = sys.argv[_i + 1].strip() if _i + 1 < len(sys.argv) else ""
    if not ONLY or ONLY.startswith("--"):
        sys.exit("--only needs a session name (nothing was done)")  # never fall back to the whole fleet
CFG = {"tmux_socket": None, "herdr": None, "allow_names": [], "deny_names": [], "deny_name_globs": [], "deny_paths": [],
       "ctx_max": 100000, "min_idle": 300, "max_per_run": 1, "notify_command": None,
       "compact_window": 1800, "min_idle_after_compact": 60, "cold_idle": 3600,
       "behind_after": 7200, "behind_idle": 600, "compact_before_restart": True, "min_idle_before_compact": 300, "cache_ttl": 3600,
       "compact_retry": 21600, "idle_compact_after": None,
       "ask_again": 43200, "ask_fallback_after": 1800, "consent_timeout": 1800, "restart_cooldown": 21600,
       "jobs_escalate_days": 3, "plugin_updates": "off", "plugin_update_every": 86400,
       "claude_updates": "off", "claude_update_after": 7200, "claude_update_retry": 21600,
       "reload_plugins": False, "reload_only_names": [], "reload_warm": False, "reload_retry": 21600,
       "needs_you": True, "fleet_tune": True,
       "mismatch_backoff": 1800, "mismatch_backoff_max": 43200, "run_every_min": None, "redraw_box": True, "not_first": [],
       "answer_home_trust": False}
_DEFAULTS = dict(CFG)
RESTART_JSON = os.path.join(pc.STATE_DIR, "restart.json")


def read_settings(path):
    """G4.46: (settings, stop) for restart.json. Not there: ({}, None), today's defaults. There and one JSON object:
    (it, None). There and not read (it cannot be opened, it is empty, its JSON stops, it is not UTF-8, it is not a
    JSON object): ({}, the one line that stops the helper's run), naming the file, where the read stopped (line and
    column, the error's class, or the kind wanted) and the one next step; never a value or a byte of it, and its
    settings are never taken for the defaults."""
    import shlex
    if not os.path.lexists(path):
        return {}, None
    shown = "~/" + shlex.quote(path[len(pc.HOME) + 1:]) if path.startswith(pc.HOME + os.sep) else shlex.quote(path)
    look = f"to see where it stops: {pc.PY_SHOWN} -m json.tool {shown}"
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        why, step = f"it could not be opened ({type(e).__name__})", (
            f"to let the helper read it: chmod u+r {shown}" if isinstance(e, PermissionError) else f"to see it: ls -ld {shown}")
    else:
        try:
            data = json.loads(raw.decode("utf-8")) if raw else None
            why = "it is empty (0 bytes)" if not raw else None if isinstance(data, dict) else (
                "it holds a JSON " + {list: "list", str: "string", bool: "true or false", type(None): "null"}.get(
                    type(data), "number") + " where one JSON object ({ ... }) is wanted")
            step = "write its settings back into it as one JSON object ({ ... })"
        except UnicodeDecodeError as e:
            why, step = f"it is not UTF-8 text (byte {e.start + 1} of {len(raw)})", look
        except json.JSONDecodeError as e:
            why, step = f"its JSON stops at line {e.lineno}, column {e.colno} ({e.msg})", look
        if why is None:
            return data, None
    return {}, (f"restart.json could not be read ({path.replace(pc.HOME, '~', 1)}): {why}. The helper did nothing this "
                f"run: no session was typed into, restarted, compacted or reloaded, no plugin or Claude Code update and "
                f"no tune was started; its lists are never taken for the defaults. The one next step, {step}; the next "
                f"run reads it again.")


_user, CFG_STOP = read_settings(RESTART_JSON)
CFG.update(_user)
CFG_WARNINGS = []


def _check_numbers(cfg, defaults, warnings):
    """A number in restart.json must be a number. `true` would count as 1 second
    and "2400" would raise on every session, so a value of the wrong kind goes
    back to its default (for idle_compact_after: off) and the run says so."""
    for k, dv in list(defaults.items()) + [("idle_compact_after", None)]:
        if k != "idle_compact_after" and (isinstance(dv, bool) or not isinstance(dv, (int, float))):
            continue
        v = cfg.get(k)
        if (v is None and dv is None) or (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0):
            continue
        warnings.append(f"restart.json: \"{k}\" must be a number of seconds or tokens (found {v!r}); using {dv!r}")
        cfg[k] = dv


_check_numbers(CFG, _DEFAULTS, CFG_WARNINGS)
BASE = os.path.join(pc.STATE_DIR, "restart")
LOG = os.path.join(BASE, "restart.log")
EVENTS = os.path.join(BASE, "events.log")   # only what was done, typed, refused or asked: small, so it lasts
QUIET = (" skip: ", " wait: ", " at a break: ", "run limit reached", "--not-before: ")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
DIM_SEG = re.compile(r"\x1b\[2m.*?(?=\x1b\[(?:0|22)?m|$)")
PROMPT = "❯"
WARM_SHARE = 0.8        # the cache counts as warm for this share of cache_ttl
COMPACT_WAIT = 600      # after typing /compact, give the summary this long before doing anything else
NOTE_MAX = 560          # the longest note ever typed: Claude Code folds longer typed text into a "[Pasted text]"
                        # block, the box then no longer shows our text, and the note is (safely) never sent
KEY_NAME_MAX = 40       # letters of a session's name kept in its state key (the key is in a path that is typed)
REARM_MAX_AGE = 7200    # a re-arm list older than this is history, not a session waiting to be told
# G4.88 (row P220): Claude Code's account screen ("belongs to another account", its options under an indented cursor, a
# foot in lower case) is a dialog by each of its signs; Enter there picks "Exit Claude Code". The slash-command
# list's cursor row is indented too and is not a dialog.
DIALOG = re.compile(r"Do you want|" + PROMPT + r" \d+\.|(?i:enter to confirm)|\(y/n\)|belongs to another account|"
                    r"^[ \t]+" + PROMPT + r" (?!/)\S", re.M)
SEARCH = re.compile(r"\s*search prompts:")   # Claude Code's search of earlier prompts (G4.66): its row under the box
TRUST_WORDS = ("Yes, I trust this folder", "Do you trust the files in this folder")   # Claude Code's folder-trust question
TRUST_SAID = "waiting at Claude Code's folder-trust question: the person's choice"     # G4.51 (row P101), word for word


def ts():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log(msg):
    """Print the line; a live run also keeps it in restart.log (a dry run writes nothing)."""
    print(f"{ts()} {msg}")
    if not LIVE:
        return
    os.makedirs(BASE, exist_ok=True)
    if os.path.exists(LOG) and os.path.getsize(LOG) > 5_000_000:
        os.replace(LOG, LOG + ".1")  # keep one old log; never grow without bound
    with open(LOG, "a") as f:
        f.write(f"{ts()} {msg}\n")
    # restart.log gets one line per session every run (about 20,000 lines in 31
    # hours on a 95-session machine), so it rotates within days and the
    # restarts scroll away with it. Everything that is not a skip is kept here too.
    if not any(q in msg for q in QUIET):
        pc.append_log(EVENTS, msg)


TYPED = set()   # panes typed into during this run: never two commands into one session in one run
PLANNED = set()  # panes the restart path wants this run (a restart, a compaction, a note), typed or waiting its turn


TMUX_LIMIT = 15     # seconds one tmux call may take before it is said as not answering (G4.43)
TMUX_SILENT = []    # G4.43 (row P52): the tmux command that got no answer this run; then no other session is read
NO_SERVER = ("no server running on", "Connection refused", "No such file or directory")   # tmux's words: not running


class TmuxUnasked(subprocess.SubprocessError):
    """G4.43 (row P52): tmux was found and asked, and answered with an error; the text is what it answered."""


def tmux_said(e):
    """G4.43 (row P52): what happened when the helper asked tmux, by what happened. None only when tmux was not found
    (the PATH line is then true). Never "tmux is missing" for a tmux that was found, and never a tmux command as the
    next step: a server that does not answer one command does not answer the next."""
    server = CFG.get("tmux_socket") or "the default server"
    if isinstance(e, subprocess.TimeoutExpired):
        return f"tmux did not answer in {TMUX_LIMIT} s (its server: {server})"
    if isinstance(e, TmuxUnasked):
        return f"tmux could not be asked: it {e} (its server: {server})"
    if isinstance(e, FileNotFoundError):
        return None
    return f"tmux could not be started ({type(e).__name__}: {str(e)[:80]})"


class TmuxSilent(subprocess.TimeoutExpired):
    """G4.92 (row P230): a tmux call not made at all, because an earlier call of this run got no answer. Handled as no
    answer (whatever was marked stays marked, nothing is said as sent or cleared); never logged as an answer."""


def tmux(*args):
    """Every call carries -u (rule 30, A NAME IS READ WHOLE): a tmux client with no UTF-8 language setting prints
    "_" for each non-ASCII letter of a NAME and for a TAB (tmux 3.4, seen), as the helper's own tmux child does
    when the helper was started under LC_ALL=C or POSIX (with no language variable at all, Python hands tmux UTF-8);
    the screen from capture-pane came out whole from such a client on 3.4 (seen); -u is carried on every call all
    the same. It is on the helper's own calls only; nothing in tmux's server changes."""
    base = ["tmux", "-u"] + (["-L", CFG["tmux_socket"]] if CFG["tmux_socket"] else [])
    # G4.85 (row P211): inside a tmux session plain tmux reaches the server named in $TMUX; the default server is
    # asked without it, as the timer (outside tmux) asks it
    env = None if CFG["tmux_socket"] else {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
    if TMUX_SILENT:   # G4.92 (row P230): after a call with no answer, no further read or key in that run, in any step
        raise TmuxSilent(base + list(args), 0)
    try:
        return subprocess.run(pc.by_full_path(base + list(args)), capture_output=True, text=True, timeout=TMUX_LIMIT, env=env)
    except subprocess.TimeoutExpired:   # G4.43: kept for the run, so no other session is read or typed into
        TMUX_SILENT.append(args[0] if args else "tmux")
        raise


KEY_LATE = 2   # seconds after the read of the box that decided it, past which a key is dropped, not pressed (G4.91)
LATE_WORD = "pit-stop-key-dropped-as-late"


class KeyLate(Exception):
    """G4.91 (row P229): tmux answered, but too late after the box was read: the key was dropped, not pressed."""


def tmux_key(target, key, read_at):
    """G4.91 (row P229): press KEY (a key name, such as C-u or Enter) in TARGET only if tmux does it within about
    KEY_LATE seconds of READ_AT, the time of the read of the box that decided it. A tmux server that answers nothing
    for a while (stopped, or busy) keeps what it was handed and does it when it goes on, after the keys a person typed
    meanwhile: a Ctrl-U then wipes their words, an Enter sends their half-typed words with our note (seen on tmux
    3.4, 2026-12-13). So the key goes in inside if-shell, whose test the server runs when it runs the command; past
    the deadline it presses nothing and prints LATE_WORD, read here as KeyLate. date counts whole seconds, so the
    deadline is about KEY_LATE seconds, up to one more. The call's own TMUX_LIMIT stays as it is. Three answers:
    pressed (returns), dropped as late (KeyLate), no answer (subprocess.TimeoutExpired)."""
    deadline = int(read_at) + KEY_LATE
    r = tmux("if-shell", f'[ "$(date +%s)" -le {deadline} ]', f"send-keys -t {target} {key}",
             f"display-message -p {LATE_WORD}")
    if LATE_WORD in (getattr(r, "stdout", "") or ""):
        raise KeyLate(f"{key} dropped: tmux ran it more than about {KEY_LATE} s after the box was read")
    return r


def server_empty_said(n):
    """G4.85 (row P211): the line for a tmux server that holds none of the N running sessions."""
    return (f"the tmux server restart.json names ({CFG.get('tmux_socket') or 'the default server'}) holds none of the "
            f"{n} running session(s), and no Herdr pane reaches them: nothing is restarted or typed. To mend it, set "
            f"\"tmux_socket\" in {RESTART_JSON.replace(pc.HOME, '~', 1)} to the server they run in, by hand "
            f"(/pit-stop setup --fleet names it)")


def say_server_empty(sessions, tty_map, hmap, now):
    """G4.85: once a day in the log (each dry run says it), when no running session has a pane the helper reaches."""
    have = [s for s in sessions if s.get("pid")]
    if not have or any(tty_map.get(pid_tty(s.get("pid")) or "") or hmap.get(s.get("sessionId") or "") for s in have):
        return
    stamp = os.path.join(BASE, "state", "no-session-in-server")
    try:
        if LIVE and now - os.path.getmtime(stamp) < 86400:
            return
    except OSError:
        pass
    log(server_empty_said(len(have)))
    if LIVE:
        try:
            os.makedirs(os.path.dirname(stamp), exist_ok=True)
            with open(stamp, "w"):
                pass
        except OSError:
            pass


def alone_why(s, target, judge):
    """G4.119: why the run passes this session by without a line of its own, or None. Pure but for allowed()."""
    if not s.get("name"):
        return "no name, so nothing to tell it by (give it one with /rename)"
    if not s.get("version") or not s.get("sessionId"):
        return "its version or its id could not be read"
    if not target:
        return f"in no pane of the tmux server the helper reads ({CFG.get('tmux_socket') or 'the default server'})"
    if not allowed(s["name"], s.get("cwd") or "", CFG):
        return "left out by restart.json (allow_names, deny_names, deny_name_globs or deny_paths)"
    if not judge:
        return "which Claude Code a new session starts here could not be told, so none is known to be behind"
    if pc.vkey(s["version"]) >= pc.vkey(judge):
        return f"not behind {judge}, the Claude Code a new session starts here"
    return None


def say_left_alone(sessions, tty_map, hmap, judge, now):
    """G4.119 (row P365): once a day in the log (each dry run says it), every session the run passes by without a line,
    by its reason. A session that is behind gets its own line in each run."""
    if ONLY is not None:
        return
    saidf = os.path.join(BASE, "state", "left-alone")
    age = age_of(saidf, now)
    if LIVE and age is not None and 0 <= age < 86400:
        return
    why = {}
    for s in sessions:
        w = alone_why(s, tty_map.get(pid_tty(s.get("pid")) or "") or hmap.get(s.get("sessionId") or ""), judge)
        if w:
            why.setdefault(w, []).append(f"{s.get('name') or '?'} ({s.get('version') or '?'})")
    for w, names in why.items():
        log(f"left alone, {len(names)} session(s): {w}: {', '.join(names[:12])}" + (f" and {len(names) - 12} more" if len(names) > 12 else ""))
    if LIVE and why:
        os.makedirs(os.path.dirname(saidf), exist_ok=True)
        stamp(saidf, now)


def panes():
    """{terminal: pane id}. A pane is addressed by its id ("%N": the same text in every environment, one pane only),
    never by a session's name, which can come out changed and also matches by prefix (rule 30)."""
    r = tmux("list-panes", "-a", "-F", "#{pane_tty}\t#{pane_id}")
    if getattr(r, "returncode", 0):   # G4.43 (row P52): an error is never read as no panes; a server not running is
        err = (getattr(r, "stderr", "") or "").strip()
        if not any(w in err for w in NO_SERVER):
            first = (err.splitlines() or [""])[0][:160]
            raise TmuxUnasked(f"answered exit {r.returncode}" + (f": \"{first}\"" if first else ""))
    return dict(l.split("\t") for l in r.stdout.splitlines() if "\t" in l)


# Herdr (a terminal multiplexer for agents, often run inside a tmux pane) gives its panes their own terminals,
# so a Claude there has no tmux pane. Fleet mode, switched on, looks there by itself for a session in no tmux pane
# (G4.154, row P372); "herdr": false in restart.json keeps it out (G4.35 to G4.38). Targets are "herdr://<pane id>".
HERDR = "herdr://"
HERDR_BIN = None    # set by herdr_targets() for this run
HERDR_NO_ID = []    # the panes of this run's list with a Claude Code but no session id (G4.152)
HERDR_ASK = 20      # seconds a run asks Herdr for the processes of such panes
HERDR_PLACES = ("~/.local/bin", "/opt/homebrew/bin", "/home/linuxbrew/.linuxbrew/bin")   # beside PATH, which has /usr/local/bin


def is_herdr(target):
    return isinstance(target, str) and target.startswith(HERDR)


def herdr_bin(cfg):
    """The herdr command, or None: its path in restart.json, else looked for; false (or anything else) is off."""
    v = cfg.get("herdr")
    if isinstance(v, str) and v.strip():
        return os.path.expanduser(v.strip())
    if v is not True and v is not None:
        return None
    return pc.on_path("herdr") or next((f for f in (os.path.join(os.path.expanduser(d), "herdr") for d in HERDR_PLACES)
                                        if os.path.isfile(f) and os.access(f, os.X_OK)), None)


def herdr_panes(agents):
    """{session id: "herdr://<pane id>"} for each Claude agent Herdr names by its session id. An agent without
    one may be a view of a tmux pane (the tmux path owns it), and an id two agents claim is left out."""
    seen = {}
    for a in agents if isinstance(agents, list) else []:
        if not isinstance(a, dict) or a.get("agent") != "claude" or not isinstance(a.get("pane_id"), str):
            continue
        sess = a.get("agent_session")
        sid = sess.get("value") if isinstance(sess, dict) else None
        if isinstance(sid, str) and sid and a["pane_id"]:
            seen.setdefault(sid, []).append(HERDR + a["pane_id"])
    return {sid: t[0] for sid, t in seen.items() if len(t) == 1}


def herdr_targets(cfg):
    """Run `herdr agent list` once. {} when off, missing, failing, slow or not JSON. With no "herdr" in restart.json
    (G4.154) no pane is taken by the session id alone: each is asked for its process, and a Herdr that is not running
    is no line in the log."""
    global HERDR_BIN
    HERDR_BIN = None
    HERDR_NO_ID.clear()
    b, by_itself = herdr_bin(cfg), cfg.get("herdr") is None
    if not b:
        return {}
    say = (lambda m: None) if by_itself else log
    try:
        r = subprocess.run(pc.by_full_path([b, "agent", "list"]), capture_output=True, text=True, timeout=20,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
        d = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        say(f"herdr: cannot list agents ({type(e).__name__}); no Herdr panes this run")
        return {}
    if not isinstance(d, dict):
        say("herdr: agent list failed or is not JSON; no Herdr panes this run")
        return {}
    HERDR_BIN = b
    agents = (d.get("result") or {}).get("agents") if isinstance(d.get("result"), dict) else d.get("agents")
    for a in agents if isinstance(agents, list) else []:
        if isinstance(a, dict) and a.get("agent") == "claude" and a.get("pane_id") and isinstance(a["pane_id"], str):
            said = a.get("agent_session")
            if by_itself or not (said.get("value") if isinstance(said, dict) else said):
                HERDR_NO_ID.append(a["pane_id"])
    return {} if by_itself else herdr_panes(agents)


def mine_and_claude(pid):
    """Whether process PID is a Claude Code program of this very user. What cannot be read is a no."""
    try:
        if os.path.isdir("/proc/self"):
            uid = os.stat(f"/proc/{int(pid)}").st_uid
        else:
            uid = int(subprocess.run(pc.by_full_path(["ps", "-o", "uid=", "-p", str(int(pid))]), capture_output=True, text=True, timeout=10,
                                     encoding="utf-8", errors="replace").stdout)
        import install_method
        return uid == os.getuid() and install_method.program_of(int(pid)) is not None
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        return False


def herdr_by_process(hmap, sessions, tty_map):
    """HMAP and the sessions Herdr gives no session id for (G4.152): a pane is a session's where one process in its foreground has the number
    of that session's own record and is a Claude Code of this user. Two panes with one number, or two sessions in one pane: neither. Asked
    only for a session with no tmux pane and no Herdr pane yet, HERDR_ASK seconds in all; what is not found stays named as before."""
    if not HERDR_BIN or not HERDR_NO_ID:
        return hmap
    want = {}
    for s in sessions:
        if type(s.get("pid")) is int and s.get("sessionId") and s["sessionId"] not in hmap and not tty_map.get(pid_tty(s["pid"]) or ""):
            want.setdefault(s["pid"], []).append(s["sessionId"])
    found, end = {}, time.time() + HERDR_ASK
    for pane in HERDR_NO_ID if want else ():
        if time.time() > end:
            log(f"herdr: not every pane was asked for its process in {HERDR_ASK} s; the others at the next run")
            break
        try:
            d = json.loads(herdr("pane", "process-info", "--pane", pane).stdout)
            rows = d["result"]["process_info"]["foreground_processes"]
            pids = {r["pid"] for r in rows if type(r.get("pid")) is int and r["pid"] in want}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if len(pids) == 1:
            found.setdefault(pids.pop(), []).append(HERDR + pane)
    return dict(hmap, **{want[p][0]: panes_[0] for p, panes_ in found.items()
                         if len(panes_) == 1 and len(want[p]) == 1 and mine_and_claude(p)})


def herdr_map(cfg, sessions, tty_map):
    """{session id: Herdr pane} for the sessions in no tmux pane. With no "herdr" in restart.json Herdr is asked only
    where there is such a session (G4.154)."""
    if cfg.get("herdr") is None and all(tty_map.get(pid_tty(s.get("pid")) or "") for s in sessions):
        return {}
    return herdr_by_process(herdr_targets(cfg), sessions, tty_map)


def herdr_found(sessions, hmap, now):
    """G4.154: the first live run that finds sessions in Herdr by itself logs it and leaves pc.HERDR_FOUND, which the Stop
    hook of the next turn that ends says once in the chat, with the line that keeps Pit Stop out of Herdr."""
    n = sum(1 for s in sessions if s.get("name") and hmap.get(s.get("sessionId") or "") and allowed(s["name"], s.get("cwd") or "", CFG))
    if not LIVE or not n or CFG.get("herdr") is not None or os.path.lexists(pc.HERDR_FOUND):
        return
    try:
        pc.write_json_atomic(pc.HERDR_FOUND, {"at": int(now), "sessions": n, "told": None})
    except OSError as e:
        log(f"herdr: {os.path.basename(pc.HERDR_FOUND)} could not be written ({type(e).__name__}); said again at the next run")
    log(f"herdr: {n} session(s) found in Herdr panes; they are kept on the newest Claude Code too (\"herdr\": false in restart.json keeps Pit Stop out)")


def herdr(*args):
    return subprocess.run(pc.by_full_path([HERDR_BIN or "herdr"] + list(args)), capture_output=True, text=True,
                          timeout=15, stdin=subprocess.DEVNULL)


def pid_tty(pid):
    try:
        return os.readlink(f"/proc/{pid}/fd/0")
    except OSError:
        r = subprocess.run(pc.by_full_path(["ps", "-o", "tty=", "-p", str(pid)]), capture_output=True, text=True)
        t = r.stdout.strip()
        return f"/dev/{t}" if t and t != "??" else None


CURSOR_MARK = "pit-stop-cursor "


class Rows(list):
    """A tmux screen's rows with the cursor: CURSOR is the index of the row it stands on, None when it could not be read
    or stands on an empty row. A plain list (Herdr, which gives no cursor) is judged by its rows alone (G4.103)."""
    cursor = None


def screen(target, escapes=False):
    if is_herdr(target):
        out = herdr("pane", "read", target[len(HERDR):], "--lines", "60", *(["--ansi"] if escapes else [])).stdout
        return [l for l in out.splitlines() if ANSI.sub("", l).strip()][-40:]
    if not escapes:
        out = tmux("capture-pane", "-p", "-t", target).stdout
        return [l for l in out.splitlines() if ANSI.sub("", l).strip()][-40:]
    # G4.103: the box is judged with the terminal's cursor, read in the same tmux command, on the row it stands on
    out = tmux("capture-pane", "-p", "-e", "-t", target, ";", "display-message", "-p", "-t", target,
               CURSOR_MARK + "#{cursor_y}").stdout
    lines, at = out.splitlines(), None
    if lines and lines[-1].startswith(CURSOR_MARK):
        said = lines.pop()[len(CURSOR_MARK):]
        at = int(said) if said.isdigit() else None
    kept = [(i, l) for i, l in enumerate(lines) if ANSI.sub("", l).strip()][-40:]
    rows = Rows(l for _, l in kept)
    rows.cursor = next((n for n, (i, _) in enumerate(kept) if i == at), None)
    return rows


def only_a_suggestion(row):
    """True when an input box row, with its styles, holds Claude Code's own suggestion and nothing else (G4.65): after
    the prompt mark one reversed cell (the cursor, on the suggestion's first letter), then dim cells to the end. Read
    cell by cell from the SGR numbers. Any other number or sequence, a cell that is neither, or no dim cell: not told,
    so False, and the box counts as text. A person's own text is not dim; what is not read as drawn is not guessed.
    Pure, for tests."""
    m = re.fullmatch(r"((?:\x1b\[39m|\x1b\[0?m)*)" + PROMPT + r"[ \u00a0]([^\n]*)", row.rstrip())
    if not m:
        return False
    cells, dim, rev, rest = [], False, False, m.group(2)
    while rest:
        e = re.match(r"\x1b\[([0-9;]*)m", rest)
        if e:
            for n in (e.group(1) or "0").split(";"):
                if n == "0":
                    dim = rev = False
                elif n == "2":
                    dim = True
                elif n == "22":
                    dim = False
                elif n == "7":
                    rev = True
                elif n == "27":
                    rev = False
                elif n not in ("39", "49"):
                    return False        # a colour, a form not read as drawn
            rest = rest[e.end():]
            continue
        c, rest = rest[0], rest[1:]
        if c == "\x1b":
            return False
        cells.append((c, dim, rev))
    while cells and cells[-1][0].isspace() and not cells[-1][2]:
        cells.pop()
    return (len(cells) > 1 and cells[0][2] and not cells[0][1] and not cells[0][0].isspace()
            and all(d and not v for _, d, v in cells[1:]))


def box_kind(rows):
    """G4.103 (row P273): can the input box on a tmux screen be read? "ok"; "covered" (no prompt row, or its bottom
    border is not whole: another program's message lies over it, and what stands under the prompt row is not the box);
    "cursor" (a whole border, and the terminal's cursor on no row of the box: what is typed shows elsewhere). Pure."""
    rows, at = [ANSI.sub("", l).rstrip() for l in rows], getattr(rows, "cursor", None)
    starts = [i for i, l in enumerate(rows) if l.startswith(PROMPT)]
    if not starts:
        return "covered"
    end = next((i for i in range(starts[-1] + 1, len(rows)) if "\u2500" * 4 in rows[i] or "\u2501" * 4 in rows[i]), None)
    if end is None or not re.fullmatch(r"[\u2500\u2501]{10,}", rows[end]):
        return "covered"
    return "ok" if at is not None and starts[-1] <= at < end else "cursor"


def input_box_text(rows):
    """The text in the input box: from the last prompt row down to the box's
    bottom border, dimmed suggestion text removed, as one string. A box of one row that holds only Claude Code's own
    suggestion reads as empty. None: the box could not be read (G4.103), whatever its prompt row shows."""
    if isinstance(rows, Rows) and box_kind(rows) != "ok":
        return None
    raw = list(rows)
    rows = [ANSI.sub("", DIM_SEG.sub("", l.replace("\u00a0", " ").replace("\u202f", " "))) for l in rows]
    starts = [i for i, l in enumerate(rows) if l.startswith(PROMPT)]
    if not starts:
        return None
    out = []
    for l in rows[starts[-1]:]:
        if out and re.fullmatch(r"\s*[\u2500\u2501-]{10,}.*", l):
            break
        out.append(l)
    if len(out) == 1 and only_a_suggestion(raw[starts[-1]]):
        return ""
    return " ".join(out)[len(PROMPT):].strip()


OURS_MIN = len("[AUTOMATEDpit-stop")   # letters (spaces aside) a beginning of our note needs to count as ours (G4.84)


def is_ours(got, text, least=OURS_MIN):
    """G4.84 (row P207): the box holds a note of ours alone only when its letters, spaces
    aside, are the whole of TEXT or a beginning of it at least OURS_MIN letters long. A part of ours is always its
    beginning: send-keys types in order, Ctrl-U takes lines off the end, and the box is read from its prompt row
    down, so a long note that wraps shows its beginning first (no prompt row: "the input box could not be read", left alone).
    Letters found anywhere in the note are not enough: a person's "no" stands in "note". In doubt, not ours: a
    note left is an annoyance, a person's draft taken is a loss. LEAST is 1 only inside clear_ours, right after the box
    was read as ours: what Ctrl-U leaves of it is a shorter beginning of the same note."""
    if got is None:
        return False
    g, t = "".join(got.split()), "".join(text.split())
    return bool(g) and (g == t or (len(g) >= least and t.startswith(g)))


SHORT_OURS = "a beginning of the helper's text, too short to tell from a person's typing"   # G4.90 (row P226)


def same_text(a, b):
    """Equal once wrapping and spacing are ignored (the pane wraps long lines)."""
    return a is not None and "".join(a.split()) == "".join(b.split())


BOX_WORDS = {"unread": "the input box could not be read", "text": "text in the input box"}
BOX_SEEN = {}         # {target: "empty", "text" or "unread"}: what input_empty read last, for the log and the record
REDRAW_STOP = []      # why no more screens are drawn again in this run
REDRAW_SLOW = 2       # seconds: a tmux call that takes longer ends the redraws of this run
TARGETS = []          # the panes of this run's sessions (for the look at all of them, box_changed)
BOX_CHANGED = {}      # {"n": sessions} once a run finds a whole border and no cursor in the box on every screen


def input_empty(target):
    """True only for a box read as empty. A box that could not be read is drawn again once, then read again (G4.103)."""
    rows = screen(target, escapes=True)
    got = input_box_text(rows)
    if got is None and isinstance(rows, Rows) and redraw(target):
        rows = screen(target, escapes=True)
        got = input_box_text(rows)
        if got is None and box_kind(rows) == "cursor" and len(TARGETS) == 1:   # the only session, and a fresh screen
            BOX_CHANGED["n"] = 1
    if got is not None:
        forget_redraw(target)
    BOX_SEEN[target] = "empty" if got == "" else "unread" if got is None else "text"
    return got == ""


def redraw_file(target):
    return os.path.join(BASE, "state", "redrawn", re.sub(r"[^A-Za-z0-9_.-]", "_", target) + ".json")


def forget_redraw(target):
    """The box was read: a later cover may be drawn again once more."""
    f = redraw_file(target)
    if LIVE and os.path.exists(f) and (pc.read_json(f, None) or {}).get("done"):
        os.remove(f)


def timed_tmux(*args):
    """One tmux call for a redraw: its answer, or None when tmux said no. A slow answer ends this run's redraws."""
    began = time.time()
    r = tmux(*args)
    if time.time() - began > REDRAW_SLOW and not REDRAW_STOP:
        REDRAW_STOP.append(f"tmux took more than {REDRAW_SLOW} s to answer")
        log(f"no more screens are drawn again this run: {REDRAW_STOP[0]}")
    return None if getattr(r, "returncode", 0) else r.stdout.rstrip("\n")


def box_changed(target):
    """G4.103: True when Claude Code changed, not a session: every screen this run could read has a whole border and no
    cursor in its box. Read once a run, and with one session only after its own redraw did not help."""
    if "n" not in BOX_CHANGED:
        kinds = [box_kind(screen(t, escapes=True)) for t in TARGETS if not is_herdr(t)]
        BOX_CHANGED["n"] = len(kinds) if len(kinds) > 1 and set(kinds) == {"cursor"} else 0
        if BOX_CHANGED["n"]:
            log(f"no session's input box can be read ({len(kinds)} read: a whole border, the cursor in none): nothing "
                f"is typed and no screen is drawn again; this is for Pit Stop to cure")
    return bool(BOX_CHANGED["n"])


def redraw(target):
    """G4.103: have the program in TARGET draw its screen again: its window one row lower and back, never narrower or
    wider, no key sent. Once per cover (the mark goes when the box is read again). The window's own window-size option,
    which a resize writes over, is read first and left as found. Written down before it starts, so a run cut off in the
    middle is put right by the next (mend_redraws). True when it was done."""
    if not LIVE or not CFG.get("redraw_box", True) or is_herdr(target) or REDRAW_STOP or os.path.exists(redraw_file(target)):
        return False
    if box_changed(target):
        return False
    got = timed_tmux("display-message", "-p", "-t", target, "#{window_id} #{window_width} #{window_height} #{pane_in_mode}")
    m = re.fullmatch(r"(@\d+) (\d+) (\d+) 0", got or "")
    if not m or int(m[3]) < 3 or REDRAW_STOP:
        return False                          # the size could not be read, or the pane is in copy mode
    own = timed_tmux("show-options", "-w", "-t", m[1], "window-size")
    if own is None or not re.fullmatch(r"(window-size (largest|smallest|manual|latest))?", own) or REDRAW_STOP:
        return False
    d = {"target": target, "window": m[1], "width": int(m[2]), "height": int(m[3]), "own": own[len("window-size "):], "at": time.time()}
    os.makedirs(os.path.dirname(redraw_file(target)), exist_ok=True)
    pc.write_json_atomic(redraw_file(target), d)
    try:
        timed_tmux("resize-window", "-t", d["window"], "-x", str(d["width"]), "-y", str(d["height"] - 1))
        time.sleep(0.5)
    finally:
        put_back(d)
    time.sleep(1)                             # the program draws; also the pause before the next window
    log(f"{target}: the input box could not be read; its screen was drawn again (one row lower and back, no key sent)")
    return True


def put_back(d):
    """The window's height and its own window-size option as they were before a redraw."""
    timed_tmux("resize-window", "-t", d["window"], "-x", str(d["width"]), "-y", str(d["height"]))
    if d["own"]:
        timed_tmux("set-option", "-w", "-t", d["window"], "window-size", d["own"])
    else:
        timed_tmux("set-option", "-w", "-u", "-t", d["window"], "window-size")
    pc.write_json_atomic(redraw_file(d["target"]), dict(d, done=True))


def mend_redraws(targets):
    """A redraw an earlier run did not finish is finished first; a mark whose pane is gone is put away."""
    folder = os.path.dirname(redraw_file("x"))
    for n in sorted(os.listdir(folder)) if LIVE and os.path.isdir(folder) else []:
        f = os.path.join(folder, n)
        d = pc.read_json(f, None)
        if not isinstance(d, dict) or d.get("target") not in targets:
            os.remove(f)
        elif not d.get("done"):
            put_back(d)
            log(f"{d['target']}: a redraw an earlier run did not finish: its window is put back as it was")


def box_file(sid):
    return os.path.join(BASE, "state", str(sid) + ".box")


def box_skip(sid, target, now):
    """The words for a session skipped for its input box, kept with since when (needs-you.md names it after a day)."""
    why = BOX_SEEN.get(target) if BOX_SEEN.get(target) in BOX_WORDS else "text"
    if LIVE and sid:
        old = pc.read_json(box_file(sid), None)
        since = old["since"] if isinstance(old, dict) and old.get("why") == why and isinstance(old.get("since"), (int, float)) else now
        os.makedirs(os.path.dirname(box_file(sid)), exist_ok=True)
        pc.write_json_atomic(box_file(sid), {"why": why, "since": since, "at": now,
                                             "changed": BOX_CHANGED.get("n", 0) if why == "unread" else 0})
    return BOX_WORDS[why]


def box_free(sid):
    """Its box was read as empty, or it is no longer behind: no wait for its box is on record."""
    if LIVE and sid and os.path.exists(box_file(sid)):
        os.remove(box_file(sid))


def trust_words(rows):
    """True when the folder-trust question's words are on any row with no input box below them (a reply that
    only quotes them has the input box under it). Enough to send no key there. Pure, for tests."""
    rows = [ANSI.sub("", l.replace("\u00a0", " ").replace("\u202f", " ")) for l in rows]
    at = [i for i, l in enumerate(rows) if any(w in l for w in TRUST_WORDS)]
    return bool(at) and not any(l.startswith(PROMPT) for l in rows[at[-1] + 1:])


def trust_question(rows):
    """True when Claude Code's folder-trust question is the last thing on the screen: its words, and the
    question's own last row at the bottom. A shell prompt under it means the session has ended. Pure, for tests."""
    rows = [l for l in (ANSI.sub("", r) for r in rows) if l.strip()]
    return trust_words(rows) and ("enter to confirm" in rows[-1].lower() or any(w in rows[-1] for w in TRUST_WORDS))


HOME_ONCE = "This is your home folder, so Yes lasts for this session only."   # seen on 2.1.341 (Linux) and 2.1.358 (Linux, macOS)
HOME_HEADS = ("Accessing workspace:", "Trust this folder?")                   # the question's first row, on each of the two
HOME_READS = 9        # more reads of that screen, a second apart: a busy machine draws the moved cursor late


def home_question(rows):
    """"yes" or "no", where the cursor stands, when ROWS end in Claude Code's folder question for the person's own home
    folder and nothing else: that folder on a row of its own, the sentence that a Yes is for this session only, the two
    answers, the row that says how to confirm. None for every other screen. Pure, for tests."""
    rows = [" ".join(ANSI.sub("", r).replace("\u00a0", " ").replace("\u202f", " ").split()) for r in rows]
    rows = [r for r in rows if r]
    at = max((i for i, r in enumerate(rows) if r in HOME_HEADS), default=None)
    if at is None or len(rows) < at + 6 or not trust_question(rows):
        return None
    ask, (no, yes, end) = rows[at + 1:], rows[-3:]
    if ask[0] not in (pc.HOME, os.path.realpath(pc.HOME)) or HOME_ONCE not in " ".join(ask):
        return None
    if not end.lower().startswith("enter to confirm"):
        return None
    return {("❯ No, exit", "Yes, I trust this folder"): "no", ("No, exit", "❯ Yes, I trust this folder"): "yes"}.get((no, yes))


def answer_home(name, target):
    """G4.118 (row P363): only with "answer_home_trust" true, which only the person's own word sets, and only for the
    session this run restarted a moment ago: choose Yes at the folder question for the home folder. One Down at the most;
    a busy machine draws it late, so the screen is only read again until the cursor stands on Yes, and only then Enter
    goes in. Any other screen, and a pane in copy mode, gets no key. True when Enter was pressed."""
    down, why = False, "its screen is not the question for your home folder"
    try:
        for left in range(HOME_READS, -1, -1):
            read_at = time.time()
            if pane_in_mode(target):
                why = "its pane is in tmux copy mode"
                break
            at = home_question(screen(target))
            if pc.read_hold(time.time()) is not None:
                why = "the hold file is there"
                break
            if at is None and not down:
                break
            if at == "yes" or (at == "no" and not down):
                word = "Enter" if at == "yes" else "Down"
                if is_herdr(target):
                    herdr("pane", "send-keys", target[len(HERDR):], word.lower())
                else:
                    tmux_key(target, word, read_at)      # dropped, not pressed, when tmux does it late (G4.91)
                if at == "yes":
                    log(f"{name}: answered Yes to Claude Code's folder question for your home folder, for this start only "
                        f"(you switched this on: answer_home_trust in restart.json)")
                    return True
                down, why = True, "after one Down the cursor was not seen on Yes, so no Enter was pressed"
            if left:
                time.sleep(1)
    except (subprocess.SubprocessError, OSError, KeyLate) as e:
        why = f"the terminal gave no answer in time ({type(e).__name__})"
    log(f"{name}: the folder question was not answered: {why}")
    return False


def rows_busy(rows):
    """True when the screen shows work in progress or a dialog. The whole screen is read (G4.51): the
    folder-trust question anywhere on it, and with no input box every row. With an input box, only the
    rows around it count: a question in Claude's last reply ("Do you want me to...?") further up is not
    a dialog. Pure, for tests."""
    if trust_words(rows):
        return True
    rows = [ANSI.sub("", l.replace("\u00a0", " ").replace("\u202f", " ")) for l in rows]
    starts = [i for i, l in enumerate(rows) if l.startswith(PROMPT)]
    if not starts:  # no input box at all: something else owns the screen
        whole = "\n".join(rows)
        return "esc to interrupt" in whole or bool(DIALOG.search(whole))
    i = starts[-1]
    if any(SEARCH.match(r) for r in rows[i:]):    # G4.66: the box shows empty or an earlier prompt; keys go to the search
        return True
    return "esc to interrupt" in "\n".join(rows[max(0, i - 4):]) or bool(DIALOG.search("\n".join(rows[i:])))


def pane_in_mode(target):
    """True when the pane is in tmux copy mode: the screen reads as usual but keys would go to tmux."""
    if is_herdr(target):
        return False
    return tmux("display-message", "-p", "-t", target, "#{pane_in_mode}").stdout.strip() not in ("", "0")


def screen_busy(target):
    return pane_in_mode(target) or rows_busy(screen(target))


def type_line(target, text):
    """Type TEXT and press Enter. Returns (sent, why): why is "busy" when the box
    was not empty or a dialog showed, "mismatch" when the box did not hold
    exactly our text after typing (then it is cleared and no Enter is pressed),
    "too-long" when TEXT is over NOTE_MAX (then nothing is typed at all)."""
    if len(text) > NOTE_MAX:
        log(f"{target}: a note of {len(text)} chars is over the {NOTE_MAX} that Claude Code shows as typed text; not typed")
        return False, "too-long"
    if not input_empty(target) or screen_busy(target):
        log(f"{target}: input not empty or busy at send time; skipped")
        return False, "busy"
    TYPED.add(target)   # typed into (or would be, in a dry run) during this run
    if not LIVE:   # G4.77 (row P172): a third answer, so no caller takes a dry run for typed
        log(f"DRY would type into {target}: {text[:90]}")
        return False, "dry"
    try:
        if is_herdr(target):
            herdr("pane", "send-text", target[len(HERDR):], text)
        else:
            tmux("send-keys", "-t", target, "-l", text)
        time.sleep(1)
        # Someone may have typed in that second: press Enter only if the box holds
        # EXACTLY our text; otherwise clear the line and skip.
        read_at = time.time()   # G4.91: a key decided by this read is dropped if done more than about 2 s later
        got = input_box_text(screen(target, escapes=True))
    except subprocess.TimeoutExpired:
        return stalled(target, text)
    if not same_text(got, text):
        read = "the input box could not be read" if got is None else f"read {len(''.join(got.split()))} chars"
        why = f"input box did not match the typed text ({read}, typed {len(''.join(text.split()))})"
        # G4.90 (row P226): no key on a box not read as ours. Nothing of ours to tell by yet (no box, an empty box, a
        # beginning of ours too short to tell from a person's typing, drawn late on a slow machine): marked, so the
        # next run reads it again, as after a stall. A person's text, alone or with ours: left, the person told.
        if got is None or got == "" or (not is_ours(got, text) and is_ours(got, text, least=1)):
            log(f"{target}: {why}; no key: nothing of the helper's to tell by yet; the next run reads it again")
            mark_stalled(target, text, "mismatch", time.time())
            return False, "mismatch"
        if not is_ours(got, text):
            log(f"{target}: {why}; the box holds text that is not the helper's: left as it is, no key, no Enter")
            notify(f"pit-stop: {target}: after the helper typed, the input box holds text that is not the helper's, "
                   f"so it pressed no key. Look before pressing Enter; Ctrl-U clears it, one line at a press.")
            return False, "mismatch"
        try:
            cleared = clear_ours(target, text, read_at)
        except subprocess.TimeoutExpired:
            return stalled(target, text)
        except KeyLate:   # G4.91: nothing said as cleared; the box is read again at the next run
            log(f"{target}: {why}; the terminal answered late, so its Ctrl-U was dropped, not pressed; no Enter; "
                f"the next run reads the box again")
            mark_stalled(target, text, "late", time.time())
            return False, "late"
        if cleared and not same_text(got, text):   # only a beginning was there: the rest may be drawn later
            mark_stalled(target, text, "mismatch", time.time())
        if cleared:
            log(f"{target}: {why}; cleared it, skipped, no Enter")
        else:
            log(f"{target}: {why}; COULD NOT CLEAR it: text is left in the input box, no Enter; "
                f"nothing more is typed there until the box is empty")
            notify(f"pit-stop: {target}: the input box may still hold text the helper typed (its check before "
                   f"Enter failed and clearing did not empty it). Look before pressing Enter; "
                   f"Ctrl-U clears it, one line at a press.")
        return False, "mismatch"
    try:
        if is_herdr(target):
            herdr("pane", "send-keys", target[len(HERDR):], "enter")
        else:
            tmux_key(target, "Enter", read_at)   # G4.91: dropped, not pressed, if tmux does it late
    except subprocess.TimeoutExpired:   # G4.69: it may or may not have gone in; never said sent, never typed twice
        log(f"{target}: no answer to the Enter; not known whether it went in")
        mark_stalled(target, text, "enter", time.time())
        return True, "unknown"   # True: never typed twice in this run; G4.91: tmux presses no Enter late, so the next
        # run's read of the box decides (read_again); tell_rearm keeps the put-away list's name in the mark
    except KeyLate:   # G4.91: tmux answered too late after the read: the Enter was dropped, so nothing was sent
        log(f"{target}: the terminal answered late, so the Enter was dropped, not pressed; our text is left in the "
            f"input box; the next run reads it again")
        mark_stalled(target, text, "late", time.time())
        return False, "late"
    return True, ""


STALL_WAIT = 5   # seconds to wait after the terminal stopped answering, before its screen is read again (G4.69)


def stalled(target, text):
    """G4.69 (row P121): the terminal gave no answer while the helper typed TEXT, before its Enter. Our text may
    still reach the box later, so the screen is read again: text of ours is cleared with no Enter; anything else,
    or a screen that cannot be read, is left alone and the person is told. Never presses Enter. (False, "stall").
    A box read empty here is marked (mark_stalled), as is a session whose Enter got no answer: the next run reads
    its box again (read_again), so text of ours that lands later is cleared then and the person is told."""
    head = f"{target}: the terminal stopped answering while the helper typed; no Enter"
    got, read = None, "read again: "
    if not is_herdr(target) and TMUX_SILENT:   # G4.92 (row P230): no read after a tmux call with no answer
        mark_stalled(target, text, "unread", time.time())
        read, seen = "", "its screen is not read again this run, after a tmux call with no answer; the next run reads it"
    else:
        time.sleep(STALL_WAIT)
        read_at = time.time()   # G4.91: a Ctrl-U decided by this read is dropped if done more than about 2 s later
        try:
            got = input_box_text(screen(target, escapes=True))
        except subprocess.TimeoutExpired:   # P121 (ruled 2026-12-13): marked, so the next run that can read it looks
            mark_stalled(target, text, "unread", time.time())
            seen = "its screen gives no answer either; the next run reads it again"
        else:
            seen = ("the input box could not be read" if got is None else
                    "the input box holds " + SHORT_OURS if is_ours(got, text, least=1) else   # G4.90: never "not the helper's"
                    "the input box holds text that is not the helper's")
    if got == "":
        log(f"{head}; read again: the input box is empty, nothing of ours is left; the next run reads it again")
        mark_stalled(target, text, "empty", time.time())
        return False, "stall"
    if is_ours(got, text):
        try:
            if clear_ours(target, text, read_at):
                log(f"{head}; read again: our text was in the input box and is cleared")
                return False, "stall"
            seen = "our text is in the input box and clearing did not empty it"
        except subprocess.TimeoutExpired:   # P121 (ruled 2026-12-13): marked, so the next run reads it again
            mark_stalled(target, text, "unread", time.time())
            seen = "it stopped answering again while our text was cleared; the next run reads it again"
        except KeyLate:   # G4.91: the Ctrl-U was dropped as late, nothing cleared; the next run reads it again
            mark_stalled(target, text, "late", time.time())
            seen = ("our text is in the input box; the terminal answered late, so its Ctrl-U was dropped, not "
                    "pressed; the next run reads it again")
    log(f"{head}; {read}{seen}; left as it is")
    what = "its text" if text.startswith("/") else "a note"   # G4.90 widened: "a note" only for a note
    notify(f"pit-stop: {target}: the terminal stopped answering while the helper typed {what}, so it pressed no "
           f"Enter; {seen}. Look at its input box before pressing Enter; Ctrl-U clears it, one line at a press.")
    return False, "stall"


def stall_dir():
    return os.path.join(BASE, "state", "stalled")


def mark_stalled(target, text, why, now, **extra):
    """G4.69: mark TARGET for a second read at the next run (WHY: "enter", no answer to the Enter; "empty", the box
    read empty after a stall; "unread", a box not read after a stall; "mismatch" (G4.90), a box not read as the
    helper's after typing; "late" (G4.91), a key dropped as late), with the text typed, so only that text is ever
    cleared. EXTRA (G4.91): "list" and "okf", the put-away list of jobs a note with no answer to its Enter named, and
    the file it came from; "told", the person was told once."""
    if not LIVE:
        return
    os.makedirs(stall_dir(), exist_ok=True)
    with open(os.path.join(stall_dir(), re.sub(r"[^A-Za-z0-9_.-]", "_", target) + ".json"), "w") as f:
        json.dump({"target": target, "text": text, "why": why, "at": now, **extra}, f)


STALL_WHYS = ("enter", "empty", "unread", "late")   # "late" (G4.91): a key dropped as late


def said_as(why, text):
    """G4.90 (widened, the maintainer's ruling of 2026-12-13): the words for a mark at the next run: what happened, as
    WHY says (a stall or a typing mismatch; nothing named for a mark with no why, from an older helper), and "note" only
    for a note, "text" for a command such as /restart. Returns (what happened, the noun, the same with its article)."""
    happened = ("after a stall" if why in STALL_WHYS else "after a typing mismatch" if why == "mismatch" else "")
    return (happened, "text", "text") if text.startswith("/") else (happened, "note", "a note")


def read_again(targets, now):
    """G4.69 (row P121), at the start of a run: each session marked after a stall (or, G4.90, after a typing mismatch)
    has its box read again, said as what happened (said_as). Text of ours alone, whole or in part, is cleared and
    said as not sent; anything else is left as it is; in both the person is told. An empty box is said. A gone pane puts the mark away; a screen still giving no answer, or a dry run,
    keeps it for the next run. TARGETS: the panes alive this run.
    G4.91 (row P229): a mark after a note's Enter got no answer carries the list of jobs the note named, put away. The
    read decides: our note still in the box is cleared and the list is back, so the note is typed again; an empty box
    is taken as sent, and the list stays away (also where a person cleared the note themselves); anything else (other text, no box, a screen with no answer, a gone
    pane) keeps the list where it is and tells the person once, with the file's name."""
    try:
        names = sorted(os.listdir(stall_dir()))
    except OSError:
        return
    for n in names:
        f = os.path.join(stall_dir(), n)
        m = pc.read_json(f, None)
        if not isinstance(m, dict) or not isinstance(m.get("target"), str) or not isinstance(m.get("text"), str):
            log(f"a mark after a stall ({n}) could not be read; put away")
            if LIVE:
                os.remove(f)
            continue
        t, text, why = m["target"], m["text"], m.get("why")
        happened, noun, a_noun = said_as(why, text)
        after = (" " + happened) if happened else ""
        jobs = m.get("list") if isinstance(m.get("list"), str) else None   # G4.91: a put-away list rides on the mark
        kept = (f" The list of jobs it named is kept in {jobs}; the session was not told to start them again."
                if jobs and os.path.isfile(jobs) else "")
        if not LIVE:
            log(f"DRY would read {t} again{after}")
            continue
        if t not in targets:
            log(f"{t}: marked{after or ' for a second read'}, its pane is gone; the mark is put away"
                + (f"; its list of jobs is kept in {jobs}" if kept else ""))
            os.remove(f)
            if kept:
                notify(f"pit-stop: {t}: its pane is gone before the helper could tell whether its note went in.{kept}")
            continue
        if TMUX_SILENT:   # G4.92 (row P230): no read or key after a tmux call that got no answer; marks kept
            log(f"tmux did not answer in {TMUX_LIMIT} s ({TMUX_SILENT[0]}): no other box is read again this run; "
                f"its mark is kept for the next run")
            return
        head = f"{t}: read again{after}"
        try:
            input_empty(t)   # G4.103: a covered box is drawn again once before it is judged
            read_at = time.time()
            got = input_box_text(screen(t, escapes=True))
        except subprocess.TimeoutExpired:
            log(f"{head}: the terminal gives no answer; the next run reads it again")
            if kept and not m.get("told"):   # G4.91: told once; the mark stays, so a later read still decides
                mark_stalled(t, text, why, m.get("at", time.time()), **{k: m[k] for k in ("list", "okf") if k in m},
                             told=True)
                notify(f"pit-stop: {t}: the terminal gives no answer, so the helper cannot tell whether its note "
                       f"went in.{kept}")
            continue
        os.remove(f)
        if got == "":
            log(f"{head}: the input box is empty" + (f"; the note is taken as sent, its list stays put away ({jobs})"
                                                     if jobs else ""))
            continue
        if is_ours(got, text):
            try:
                cleared = clear_ours(t, text, read_at)
            except (subprocess.TimeoutExpired, KeyLate) as e:   # P121 (ruled 2026-12-13), G4.91: marked again
                mark_stalled(t, text, why, time.time(), **{k: m[k] for k in ("list", "okf", "told") if k in m})
                happened_now = ("the terminal answered late, so its Ctrl-U was dropped, not pressed"
                                if isinstance(e, KeyLate) else "the terminal stopped answering while it was cleared")
                log(f"{head}: our {noun} was still in the box; {happened_now}; the next run reads it again")
                notify(f"pit-stop: {t}: {a_noun} the helper typed is in the input box and {happened_now}; it was "
                       f"not sent. Look at its input box before pressing Enter; Ctrl-U clears it, one line at a press.")
                continue
            if cleared:
                back = ""
                if kept and isinstance(m.get("okf"), str) and not os.path.exists(m["okf"]):
                    os.replace(jobs, m["okf"])   # G4.91: not sent, so its list is back and the note goes again
                    back, kept = "; its list of jobs is back, so the note is typed again", ""
                log(f"{head}: our {noun} was still in the box: not sent; cleared it, no Enter{back}")
                notify(f"pit-stop: {t}: {a_noun} the helper typed was still in the input box at its next run, so it "
                       f"was not sent; the helper cleared it" + (" and types it again." if back else ".") + kept)
                continue
            seen = f"our {noun} was still in the box: not sent; clearing did not empty it"
        else:
            seen = ("the input box could not be read" if got is None else
                    "the input box holds " + SHORT_OURS if is_ours(got, text, least=1) else   # G4.90
                    "the input box holds text that is not the helper's")
        log(f"{head}: {seen}; left as it is" + (f"; its list of jobs is kept in {jobs}" if kept else ""))
        lead = {"after a stall": "after the terminal stopped answering while the helper typed",
                "after a typing mismatch": "after the helper typed and the input box did not hold its text"}.get(
                    happened, "after the helper typed")
        notify(f"pit-stop: {t}: {lead}, {seen}. Look at its "
               f"input box before pressing Enter; Ctrl-U clears it, one line at a press.{kept}")

CLEAR_TRIES = 6   # Ctrl-U presses at most, after a mismatch (each can take one wrapped line of a long note)


def clear_ours(target, text, read_at):
    """After a typing mismatch: press Ctrl-U, and keep pressing it only while what is
    left in the box is part of our own text, never someone else's. True when the box
    ends empty. (0.1.4 pressed Ctrl-U once and never looked: a long note stayed.)
    READ_AT: the time of the read that found our text (G4.91); each later press goes by the read before it. A press
    tmux does too late raises KeyLate (nothing said as cleared)."""
    for _ in range(CLEAR_TRIES):
        if is_herdr(target):
            herdr("pane", "send-keys", target[len(HERDR):], "ctrl+u")
        else:
            tmux_key(target, "C-u", read_at)   # G4.91: dropped, not pressed, if tmux does it late
        time.sleep(0.5)
        read_at = time.time()
        left = input_box_text(screen(target, escapes=True))
        if left == "":
            return True
        if not is_ours(left, text, least=1):
            return False   # no box to read, or text that is not a beginning of ours (G4.84): leave it alone
    return False


RESTART = "/restart"


def clear_left_restart(target):
    """G4.93 (row P263): after a /restart the helper typed was not confirmed, the input box is read once more, with its
    styles. Our own "/restart" still there in the normal colour means its Enter was lost: it is cleared by
    clear_ours' rule, never sent, so no later Enter (a person's, a notice's) sends it at an hour nobody chose. Any
    other text is never touched. Dim text is Claude Code's own suggestion, which input_box_text reads as no text (read
    in code; not seen in a signed-in session). Returns (the log's words, the notice's words or None)."""
    if TMUX_SILENT:
        return ("tmux gave no answer earlier this run, so its input box is not read again",
                "tmux gave no answer, so the helper did not read whether /restart is still in its input box; "
                "look before pressing Enter there")
    read_at = time.time()
    try:
        got = input_box_text(screen(target, escapes=True))
    except (subprocess.TimeoutExpired, TmuxSilent):
        return ("its input box gives no answer, so whether /restart is still in it is not known",
                "its input box gives no answer, so the helper cannot tell whether /restart is still in it; "
                "look before pressing Enter there")
    if got == "":
        return "its input box is empty", None
    if same_text(got, RESTART):
        try:
            cleared = clear_ours(target, RESTART, read_at)
        except (subprocess.TimeoutExpired, KeyLate, TmuxSilent):
            cleared = False
        if cleared:
            return ("its /restart was still in the input box: not sent; cleared it, no Enter",
                    "its /restart was still in the input box, not sent; the helper cleared it")
        return ("its /restart was still in the input box: not sent; clearing did not empty it",
                "its /restart is still in the input box, not sent, and clearing did not empty it; "
                "Ctrl-U clears it, one line at a press, before anyone presses Enter there")
    seen = "the input box could not be read" if got is None else "the box holds text the helper did not leave"
    return f"{seen}; left as it is", f"{seen}; it was left as it is. Look at its input box before pressing Enter there"


def mismatch_wait(n, cfg):
    """Seconds to leave a session alone after N typing mismatches in a row."""
    return min(cfg["mismatch_backoff"] * 2 ** max(n - 1, 0), cfg["mismatch_backoff_max"])


TYPED_WHY = {"mismatch": "the input box read back other text; Enter not pressed", "busy": "the session was busy",
             "too-long": "too long for the input box", "stall": "the terminal stopped answering while it was typed",
             "late": "the terminal answered late, so its key was dropped, not pressed"}


def typed_said(note, sent, how):
    """G4.77 (row P172): the one log line after a typed note, saying whether it went in."""
    if how == "unknown":   # G4.69: the Enter got no answer
        return f"{note}: not known whether it went in (no answer to the Enter)"
    if how == "dry":
        return f"{note}: not typed (dry run)"
    return f"{note}: went in" if sent else f"{note}: did not go in ({TYPED_WHY.get(how, how or 'not sent')})"


def note_typing(mmf, sent, why, now):
    """Keep the mismatch count for one session: +1 on a mismatch or (G4.91) a key dropped as late, cleared on a send.
    A machine whose tmux always answers late then backs off as after mismatches, never typing every run."""
    if not LIVE:
        return
    if sent:
        if os.path.exists(mmf):
            os.remove(mmf)
    elif why in ("mismatch", "late"):
        n = (pc.read_json(mmf, {}) or {}).get("n", 0) + 1
        with open(mmf, "w") as f:
            json.dump({"n": n, "at": now}, f)


def notify(msg):
    if CFG["notify_command"] and LIVE:
        subprocess.run(pc.by_full_path(list(CFG["notify_command"]) + [msg]), timeout=30)


def transcript_path(s):
    return os.path.join(pc.project_dir(s.get("cwd") or ""), (s.get("sessionId") or "") + ".jsonl")


CALL_AGE = {}   # session id -> seconds since its last model call, filled by ctx_and_idle (None if no call was seen)


def call_age_of(s, idle):
    """Seconds since this session's last MODEL CALL: what the prompt cache's
    age follows. Quiet time (idle) is not the same thing: /restart,
    /reload-plugins, /model and the away summary all write dated rows without
    calling the model, so a session can look quiet for 20 minutes while its
    cache has been cold for hours. Falls back to idle when the transcript read
    saw no call (and in tests that replace ctx_and_idle)."""
    v = CALL_AGE.get(s.get("sessionId"))
    return idle if v is None else max(v, idle)


def ctx_and_idle(s):
    p = transcript_path(s)
    if not os.path.exists(p):
        return None, -1
    # Idle is counted from the newest entry that carries a time, not from the
    # file's modification time: on a quiet lane the file's time was seen moving
    # about once an hour with nothing appended (a fleet machine, 2026-11-11), which reset
    # the idle clock and kept the hour-idle rule from ever applying.
    ctx, newest, last_call = None, None, None
    for e in pc.iter_entries(p, tail_bytes=3_000_000):
        t = utc_ts(e.get("timestamp") or "")
        if t and (newest is None or t > newest):
            newest = t
        if pc.is_compact_boundary(e):
            ctx = 0
            last_call = t or last_call      # a compaction is a model call too: it leaves a fresh cache entry
        elif e.get("type") == "assistant" and not e.get("isSidechain") and pc.usage_total(e):
            ctx = pc.usage_total(e)
            last_call = t or last_call
    now = time.time()
    idle = now - newest if newest is not None else now - os.path.getmtime(p)
    CALL_AGE[s.get("sessionId")] = None if last_call is None else max(0.0, now - last_call)
    return ctx, max(0.0, idle)


def utc_ts(s):
    """'2026-11-10T12:38:07.398Z' -> epoch seconds, as UTC (no local-time or DST guess)."""
    try:
        return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return None


LIMIT_TRANSCRIPTS = 20     # G4.82: at most this many transcripts are read for a usage-limit stop, the newest written
LIMIT_TAIL = 1_000_000     # and of each only its last bytes: a session waiting out a limit has the stop near its end
LIMIT_NAMES = {"five_hour": "5-hour limit", "seven_day": "weekly limit",
               "seven_day_overage_included": "weekly limit for one model"}
LIMIT_WAIT = re.compile(r"Usage limit reached|set to continue automatically|Stop and wait for limit to reset")
REPLY_ROW = re.compile(r"^\s*[\u25cf\u23fa] ")    # a reply's first row on Claude Code's screen
LIMIT_HOLD = None          # what usage_limit said this run when it was not "not at a limit": no session is restarted
NO_LIMIT_READ = "could not tell whether the account is at a usage limit"


def stop_reset(d):
    """(reset, kind) of a usage-limit stop line: apiErrorParams.rate_limit_info, else quotaLimits (Claude Code 2.1.280
    writes its reset only there, seen 2026-12-10), else (None, the kind if either names one)."""
    a = (d.get("apiErrorParams") or {}).get("rate_limit_info") or {}
    q = d.get("quotaLimits") or {}
    for info in (a, q):
        if isinstance(info, dict) and isinstance(info.get("resetsAt"), (int, float)):
            return info["resetsAt"], info.get("rateLimitType")
    return None, (a.get("rateLimitType") if isinstance(a, dict) else None) or (q.get("rateLimitType") if isinstance(q, dict) else None)


def usage_limit(now):
    """G4.82: the newest usage-limit stop in this machine's newest transcripts, in three answers: ("at a limit", said),
    its reset still ahead; ("not at a limit", said); ("could not tell", said). A stop is the entry Claude Code
    2.1.337, 2.1.340 and 2.1.341 were seen to write (2026-12-10): error "rate_limit" with its reset (epoch seconds) in
    apiErrorParams.rate_limit_info, or in quotaLimits (2.1.280). A stop is cleared by any ordinary assistant reply later
    by its timestamp in any transcript read here (the same Claude config folder: one login at a time; a session stuck
    at its limit never writes again). Ordered by timestamps, never by file order; a line with no readable time is
    skipped and counted in the reason. Reads at most LIMIT_TRANSCRIPTS files, the newest written, and of each its last
    LIMIT_TAIL bytes."""
    root = pc.PROJECTS
    try:
        dirs = [os.path.join(root, d) for d in os.listdir(root)]
        files = [os.path.join(d, f) for d in dirs if os.path.isdir(d) for f in os.listdir(d) if f.endswith(".jsonl")]
    except FileNotFoundError:
        return "not at a limit", "no transcripts"
    except OSError as e:
        return "could not tell", f"{NO_LIMIT_READ} (its transcripts could not be listed: {type(e).__name__})"

    def written(p):
        try:
            return os.path.getmtime(p)
        except OSError:
            return 0
    stops, replied, untimed = [], None, 0
    for p in sorted(files, key=written, reverse=True)[:LIMIT_TRANSCRIPTS]:
        try:
            with open(p, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - LIMIT_TAIL))
                tail = f.read()
        except OSError as e:
            return "could not tell", f"{NO_LIMIT_READ} (a transcript could not be read: {type(e).__name__})"
        newest_reply = None      # this file's newest ordinary reply: read from its end, one is enough
        for line in reversed(tail.splitlines()):
            stop = b'"rate_limit"' in line
            if not stop and (newest_reply is not None or b'"assistant"' not in line):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("type") != "assistant":
                continue
            at = utc_ts(d.get("timestamp") or "")
            if d.get("error") == "rate_limit":
                if at is None:
                    untimed += 1
                    continue
                reset, kind = stop_reset(d)
                stops.append((at, reset, kind))
            elif not (d.get("error") or d.get("isApiErrorMessage")) and newest_reply is None:
                if at is None:
                    untimed += 1
                    continue
                newest_reply = at
        if newest_reply is not None and (replied is None or newest_reply > replied):
            replied = newest_reply
    skipped = f"; {untimed} line{'s' if untimed != 1 else ''} with no readable time skipped" if untimed else ""
    if not stops:
        return "not at a limit", "no usage-limit stop in the newest transcripts" + skipped
    stops.sort(key=lambda x: x[0], reverse=True)
    if replied is not None and replied > stops[0][0]:
        return "not at a limit", "the account answered after its newest usage-limit stop" + skipped
    if stops[0][1] is None:
        return "could not tell", f"{NO_LIMIT_READ} (its newest stop gives no reset Pit Stop can read){skipped}"
    ahead = [x for x in stops if x[1] is not None and x[1] > now and (replied is None or x[0] >= replied)]
    if not ahead:
        return "not at a limit", "the newest usage-limit stop has reset" + skipped
    at, reset, kind = ahead[0]
    name = LIMIT_NAMES.get(kind) or f"usage limit ({kind or 'kind not given'})"
    return "at a limit", (f"the account is at its {name}, which resets {time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime(reset))}"
                          f" (Claude Code's own record of a stop, {int(max(0, now - at) // 60)} min ago){skipped}")


def zone_name():
    """This machine's time zone by its name (America/New_York), as Claude Code names it in a stop; else its short form."""
    z = os.environ.get("TZ") or ""
    if not z:
        try:
            z = os.path.realpath("/etc/localtime").split("zoneinfo/", 1)[1]
        except (OSError, IndexError):
            z = ""
    return z.lstrip(":") or time.strftime("%Z")


def local_said(epoch):
    """A reset in this machine's local time with the zone's name, the way a stop says it: "Dec 10, 5am
    (America/New_York)". Built from the number alone (G4.82: nothing a session says or shows is read out)."""
    t = time.localtime(epoch)
    hour = f"{t.tm_hour % 12 or 12}" + (f":{t.tm_min:02d}" if t.tm_min else "") + ("am" if t.tm_hour < 12 else "pm")
    return f"{time.strftime('%b', t)} {t.tm_mday}, {hour} ({zone_name()})"


SETTINGS_DIALOG = re.compile(r"Autocompact now defaults to \S+ tokens")
SETTINGS_STEP = "open the session and answer it yourself"


def settings_dialog(rows):
    """G4.80 (row P176): the title of Claude Code's dialog whose Enter applies a change to the person's own settings
    ("Autocompact now defaults to 400k tokens": Apply / Keep), as it stands on the screen, or None. Pure, for tests."""
    for r in rows or []:
        m = SETTINGS_DIALOG.search(ANSI.sub("", r))
        if m:
            return m.group(0)
    return None


def settings_dialog_said(title):
    return (f"Claude Code's dialog \"{title}\" is on its screen, and Enter there applies a change to your settings; "
            f"nothing typed: {SETTINGS_STEP}")


def mark_settings_dialog(st_dir, key, name, title, now):
    if LIVE:
        pc.write_json_atomic(os.path.join(st_dir, key + ".dialog"), {"name": name, "title": title, "at": now})


UNREAD = "unread"


def dialog_seen(target):
    """G4.80, three answers: ("on", title) when the screen shows the settings dialog, ("gone", None) when the screen
    was read and does not, ("unread", why) when it could not be read (the read failed, or it came back empty: a
    session's screen is never blank)."""
    try:
        rows = screen(target)
    except (subprocess.SubprocessError, OSError) as e:
        return UNREAD, type(e).__name__
    if not rows:
        return UNREAD, "an empty capture"
    title = settings_dialog(rows)
    return ("on", title) if title else ("gone", None)


def dialog_now(st_dir, key, name, target, now, want):
    """G4.80: read the screen when this run wants to type into it (want) or a dialog is on record. The dialog's title
    when it is on screen; None when it is not (a record is removed: the needs-you line goes with the dialog); UNREAD
    when a dialog is on record and the screen could not be read: the record stays, marked with when the read failed,
    and nothing is typed (whether the dialog is still there is not known). With nothing on record, an unread screen
    is None: the other reads of the screen decide as before."""
    f = os.path.join(st_dir, key + ".dialog")
    known = os.path.exists(f)
    if not (want or known):
        return None
    seen, what = dialog_seen(target)
    if seen == "on":
        return what
    if seen == UNREAD and known:
        if LIVE:
            d = pc.read_json(f, {}) or {}
            d.update(unread_at=now, unread_why=what)
            pc.write_json_atomic(f, d)
        log(f"{name}: a settings dialog was on its screen; its screen could not be read now ({what}): not known "
            "whether it is still there; nothing typed")
        return UNREAD
    if known and LIVE:
        os.remove(f)                             # answered: the needs-you line goes with it
    return None


def lost_continue(path, now):
    """G4.82 (c), three answers: ("lost", reset said in local time) when the session's newest entry (a prompt or a
    reply) is a usage-limit stop whose resetsAt is still ahead: a restart now cancels the continue Claude Code set for
    it; ("none", None) when it is not; ("unread", why) when the transcript cannot be read. Only resetsAt is used."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - LIMIT_TAIL))
            tail = f.read()
    except FileNotFoundError:
        return "none", None
    except OSError as e:
        return "unread", type(e).__name__
    for line in reversed(tail.splitlines()):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("type") not in ("user", "assistant"):
            continue
        reset = stop_reset(d)[0]
        if d.get("error") != "rate_limit" or not isinstance(reset, (int, float)) or reset <= now:
            return "none", None
        return "lost", local_said(reset)
    return "none", None


def lost_said(name, reset):
    return f"{name} was restarted while it waited out a usage limit; its own continue at {reset} was lost"


def limit_hold(now):
    """What the run says when no session may be restarted for a usage limit, or None (G4.82)."""
    try:
        answer, said = usage_limit(now)
    except Exception as e:   # noqa: BLE001 (a read that fails is "could not tell", never "not at a limit")
        answer, said = "could not tell", f"{NO_LIMIT_READ} ({type(e).__name__})"
    if answer == "could not tell":           # G4.104 (d): a hold on all says when it ends
        said += "; read again at the next run"
    return None if answer == "not at a limit" else said


# ---- G4.104 (row P275): one session's screen, box or login holds that session; a hold on all has its cause and its end ----

START_HOLDS = (3600, 4 * 3600, 12 * 3600)   # how long all restarts wait after a dialog met right after our own: 1st, 2nd, later
ACCOUNT_SCREEN = "its account screen"        # "This conversation belongs to another account": consent, only the person's
START_READS = 10                            # looks at a restarted session's screen, 2 s apart, before it counts as not read
START_HOLD = {}                             # this run: {"said": why no session is restarted, "test": an earlier hold is over}
LOGIN = {}                                  # this run: login_read()'s answer
LOGIN_KEPT = 50                             # logins kept in the record, the newest
LOGIN_STEP = "end it and start it again yourself with claude --resume, and answer what it asks"


def stamp_said(t):
    return time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(t))


def start_hold_file():
    return os.path.join(BASE, "state", "restart-hold.json")


def start_hold(now):
    """The hold on all restarts that a dialog right after our own restart began: None, or {"at", "ends", "n", "what",
    "name"}. A record that cannot be read is a hold from when it was written: never "no hold"."""
    f = start_hold_file()
    try:
        with open(f, encoding="utf-8") as h:
            d = json.load(h)
        d = {"at": float(d["at"]), "ends": float(d["ends"]), "n": int(d["n"]), "what": str(d["what"]), "name": str(d["name"]),
             "sid": str(d.get("sid") or ""), "person": d.get("person") is True, "unread": d.get("unread") is True}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        try:
            at = os.path.getmtime(f)
        except OSError:
            at = now
        d = {"at": at, "ends": at + START_HOLDS[0], "n": 1, "what": None, "name": type(e).__name__, "sid": "", "person": False,
             "unread": False}
    if d["person"]:                                          # the person's consent: no end of its own, looked at each run
        d["ends"] = now + START_HOLDS[0]
    d["ends"] = min(d["ends"], now + START_HOLDS[-1])        # a clock set back never makes it longer
    return d


def start_hold_said(d):
    if d["what"] is None:
        return (f"the record of a dialog after a restart could not be read ({d['name']}): no session is restarted until "
                f"{stamp_said(d['ends'])}, then one is tried first")
    if d["unread"]:
        return (f"{d['name']} was tried first after a hold on all restarts, and whether {d['name']} came back clean could not be "
                f"read: no session is restarted until {stamp_said(d['ends'])}, then one is tried first")
    if d["person"]:
        return (f"Claude Code showed {ACCOUNT_SCREEN} in {d['name']} right after this helper restarted it ({stamp_said(d['at'])}): "
                f"which account goes on is yours to choose, so no session is restarted until that screen is answered in that session")
    return (f"Claude Code showed {d['what']} in {d['name']} right after this helper restarted it ({stamp_said(d['at'])}): no "
            f"session is restarted until {stamp_said(d['ends'])}, then one is tried first; if it is still there, answer it in that session")


def start_why(d):
    """G4.106: which of leave_holds()'s causes hold D is."""
    return "record" if d["what"] is None else "unread" if d["unread"] else "person" if d["person"] else "dialog"


def keep_start_hold(d):
    """Write hold D down, after this run already keeps it: a full disk never lets the next session be restarted."""
    try:
        pc.write_json_atomic(start_hold_file(), d)
    except OSError as e:
        log(f"the hold could not be written down ({type(e).__name__}): it holds for this run only")


def start_kind(rows):
    """What a session shows after a restart: "" (its input box is there, or it works), a dialog's name, "trust" (the
    folder's own question, which says nothing of another session), or None: neither could be read. Pure, for tests."""
    if trust_words(rows):
        return "trust"
    title = settings_dialog(rows)
    if title:
        return f"its dialog \"{title}\""
    plain = [ANSI.sub("", l.replace("\u00a0", " ").replace("\u202f", " ")) for l in rows]
    at = [i for i, l in enumerate(plain) if l.startswith(PROMPT)]
    foot = plain[at[-1]:] if at else plain
    if any("belongs to another account" in l for l in foot):
        return ACCOUNT_SCREEN
    if any(LIMIT_WAIT.search(l) for l in foot):
        return "a usage-limit screen"
    if "esc to interrupt" in "\n".join(plain):
        return ""
    if DIALOG.search("\n".join(foot)):
        return "a question"
    return "" if input_box_text(rows) is not None else None


def start_screen(target, reads=None):
    """start_kind() of TARGET's screen once it has settled: a dialog counts when two looks in a row show it (a screen
    being drawn can show an old question for a moment)."""
    last = None
    for n in range(reads or START_READS):
        if n:
            time.sleep(2)
        try:
            got = start_kind(screen(target, escapes=True))
        except (subprocess.SubprocessError, OSError):
            got = None
        if got in ("", "trust") or (got and got == last):
            return got
        last = got
    return None


def person_hold_over(d, sessions, tty_map, hmap):
    """G4.105: is the account screen that hold D waits for answered? Only a screen that was read as clean, or a session
    that has ended, is a yes."""
    s = next((x for x in sessions if x.get("sessionId") == d["sid"]), None)
    if s is None:
        return bool(d["sid"]) and not pc.UNREAD_PIDS
    target = tty_map.get(pid_tty(s.get("pid")) or "") or hmap.get(d["sid"])
    try:
        return bool(target) and start_kind(screen(target, escapes=True)) == ""
    except (subprocess.SubprocessError, OSError):
        return False


def not_first_names():
    """(the names in restart.json's "not_first", what is wrong with it or ""). One word alone counts as one name; anything
    else that is no list of names is (None, why): nobody is tried first until it can be read, so no name is passed over."""
    v = CFG.get("not_first")
    if isinstance(v, str):
        return ([v] if v else []), (f"restart.json's not_first is one word, not a list; it is read as one name: "
                                    f"write \"not_first\": {json.dumps([v], ensure_ascii=False)}") if v else ""
    if v is None or (isinstance(v, list) and all(isinstance(x, str) for x in v)):
        return v or [], ""
    return None, ("restart.json's not_first is not a list of names, so after a hold on all restarts no session is tried first: "
                  "write it as \"not_first\": [\"a name\"], or take it out")


TRY_NEXT = "after a hold on all restarts one session is tried first, at its next break; the others follow when it comes back clean"


def nobody_first(n):
    """What the run and status say when no session can be tried first: then only the person's own restart ends the hold."""
    said = f"the hold on all restarts has reached its end, but no session here can be tried first ({n} looked at)"
    if not_first_names()[0] is None:
        return f"{said} until restart.json's not_first can be read"
    return (f"{said} now: each is working, has jobs in the background, or is kept from it by restart.json's not_first. The helper "
            f"looks again at each run; to end the hold yourself, in one of them, when it suits its work, stop its background "
            f"jobs, type /restart yourself and answer what it asks. When it comes back without a question, the others follow")


def started_clean(sessions, newest, since, now, tty_map, hmap):
    """G4.105: the name of a session started after SINCE that runs NEWEST and whose screen was read as clean, or None: a
    hold past its end ends on it, so it never waits for good where every session has jobs in the background. The
    question answered in the session that met it proves nothing for the others: that one started before SINCE. The five
    started last are read, and none in its first minute."""
    new = [s for s in sessions if s.get("name") and s.get("version") and pc.vkey(s["version"]) >= pc.vkey(newest)
           and s.get("sessionId") and isinstance(s.get("startedAt"), (int, float))
           and since < s["startedAt"] / 1000 <= now - 60 and allowed(s["name"], s.get("cwd") or "", CFG)]
    for s in sorted(new, key=lambda s: -s["startedAt"])[:5]:
        target = tty_map.get(pid_tty(s.get("pid")) or "") or hmap.get(s["sessionId"])
        try:
            if target and start_kind(screen(target, escapes=True)) == "":
                return s["name"]
        except (subprocess.SubprocessError, OSError):
            continue
    return None


def not_first(s):
    """G4.105: why session S is not the one tried first after a hold on all, or "": only an idle session with nothing in
    the background, never one the person keeps from it ("not_first" in restart.json, names or patterns)."""
    names, said = not_first_names()
    if names is None:
        return said
    if any(fnmatch.fnmatchcase(s.get("name") or "", g) for g in names):
        return "restart.json's not_first keeps it from being that one"
    return "" if s.get("status") == "idle" else "it is not idle with nothing in the background"


ASK_WAIT = 86400          # a login not yet asked holds all restarts this long, then one session is tried first
ASK_STEP = "start Claude Code once in a terminal on this computer and answer what it asks"


def ask_file():
    return os.path.join(BASE, "state", "login-ask.json")


def ask_read(now, write=False):
    """G4.105: (what the run says when no session is restarted because Claude Code has not asked this login about its
    autocompact default yet, when that ends), or None. A restarted session would stop at that question. No list in Claude
    Code's file: no hold from it (it may never ask here), and G4.104 catches the question at the first session. A day
    without an answer: one session is tried first; clean, and this login holds nothing more. Anything not read holds."""
    kind, why = pc.login_asked()
    if kind == "unread":
        return (f"whether Claude Code has asked this computer's login about autocompact could not be read ({why}): no session is "
                f"restarted this run; read again at the next"), None
    if kind != "not asked":
        return None
    mark, f = pc.login_now()[1], ask_file()
    try:
        with open(f, encoding="utf-8") as h:
            d = json.load(h)
        d = {"id": str(d["id"]), "from": float(d["from"]), "clean": d["clean"] is True}
    except FileNotFoundError:
        d = None
    except (OSError, ValueError, KeyError, TypeError) as e:
        return (f"since when this computer's login waits for Claude Code's autocompact question could not be read "
                f"({type(e).__name__}): no session is restarted this run (its record: {f.replace(pc.HOME, '~', 1)})"), None
    if d is None or d["id"] != mark:
        d = {"id": mark, "from": now, "clean": False}
        if write and LIVE:
            pc.write_json_atomic(f, d)
    ends = min(d["from"], now) + ASK_WAIT
    if d["clean"] or ends <= now:
        return None if d["clean"] else ("", ends)
    return (f"Claude Code has not asked this computer's login about its autocompact default yet, and a restarted session would stop "
            f"at that question: no session is restarted until {stamp_said(ends)}, then one is tried first; to end it sooner, "
            f"{ASK_STEP}"), ends


def ask_clean():
    """The session tried first came back clean: the login not yet asked holds nothing more."""
    d = pc.read_json(ask_file(), None)
    if isinstance(d, dict) and START_HOLD.get("ask"):
        pc.write_json_atomic(ask_file(), dict(d, clean=True))


def after_our_restart(name, target, now, confirmed=True, sid=""):
    """G4.104 (b): read the session this helper just restarted. A dialog there would meet every session restarted next, so
    all restarts wait until a named time; then one session is tried first, and only a clean one ends the hold."""
    got, was = start_screen(target), start_hold(now)
    if got == "trust":
        return
    if got == "" and confirmed:
        if was:
            os.remove(start_hold_file())
            log(f"{name} came back clean after a restart: the hold on all restarts since {stamp_said(was['at'])} is over")
        ask_clean()
        START_HOLD.clear()
        return
    if got:
        n = (was["n"] if was else 0) + 1
        d = {"at": time.time(), "ends": now + START_HOLDS[min(n, len(START_HOLDS)) - 1], "n": n, "what": got, "name": name,
             "sid": sid, "person": got == ACCOUNT_SCREEN, "unread": False}
        if d["person"]:
            d["ends"] = now + START_HOLDS[0]
        START_HOLD.update(said=start_hold_said(d), ends=d["ends"], name=name, why=start_why(d))   # first: it holds this run
        keep_start_hold(d)
        log(start_hold_said(d))
        notify(f"pit-stop: {start_hold_said(d)}")
        return
    if was or START_HOLD.get("test"):          # the one tried first told nothing: the same hold, looked at again later
        d = {"at": time.time(), "ends": now + START_HOLDS[0], "n": was["n"] if was else 1, "what": "a screen that could not be read",
             "name": name, "sid": sid, "person": False, "unread": True}
        START_HOLD.update(said=start_hold_said(d), ends=d["ends"], name=name, why="unread")
        keep_start_hold(d)
        log(start_hold_said(d))
    elif confirmed:
        START_HOLD.update(why="unread", said=f"{name}'s screen could not be read after its restart: no other session is restarted this run")
        log(START_HOLD["said"])


def login_file():
    return os.path.join(BASE, "state", "login.json")


def login_read(now, write=False):
    """G4.104 (c, e): {"said": why no session is restarted this run, or None, "log": the logins seen here, each {"id", "from",
    "seen"}: the first and the last run that saw it}. Claude Code writes no time of a login change, so it is known only as
    between two runs. A login or a record that cannot be read is said as that; nothing is guessed from it."""
    f, kind = login_file(), None
    try:
        with open(f, encoding="utf-8") as h:
            seen = [{"id": str(e["id"]), "from": float(e["from"]), "seen": float(e["seen"])} for e in json.load(h)["logins"]]
    except FileNotFoundError:
        seen = []
    except (OSError, ValueError, KeyError, TypeError) as e:
        return {"log": [], "said": f"when this computer's Claude login last changed could not be read ({type(e).__name__}): no "
                                   f"session is restarted; read again at every run (its record: {f.replace(pc.HOME, '~', 1)})"}
    kind, mark = pc.login_now()
    if kind == "unread":
        return {"log": seen, "said": f"this computer's Claude login could not be read ({mark}): no session is restarted this run; "
                                     f"read again at the next"}
    if kind == "none":
        return {"log": seen, "said": None if not seen else "nobody is signed in to Claude Code on this computer now: no session "
                                                           "is restarted this run; read again at the next"}
    if seen and seen[-1]["id"] == mark:
        seen[-1]["seen"] = max(now, seen[-1]["seen"])
    else:
        if seen and write:
            log(f"this computer's Claude login changed between {stamp_said(seen[-1]['seen'])} and {stamp_said(now)}: a session "
                f"started before that is not restarted; the others go on")
        seen.append({"id": mark, "from": now, "seen": now})
    seen = seen[-LOGIN_KEPT:]
    if write and LIVE:
        pc.write_json_atomic(f, {"logins": seen})
    return {"log": seen, "said": None}


def login_skip(s, seen):
    """Why session S is not restarted for its login: "" when it started under the login of now, or before this helper
    first looked (no change is known). startedAt is set again at every /restart."""
    if len(seen) < 2:
        return ""
    began = s.get("startedAt")
    if not isinstance(began, (int, float)) or began <= 0:
        return "the login changed, and when this session started could not be read"
    began, at = began / 1000, None
    for i, e in enumerate(seen):
        if began >= e["from"]:
            at = i
    if at is None:
        at = 0
    elif at < len(seen) - 1 and began > seen[at]["seen"]:
        return (f"it started between {stamp_said(seen[at]['seen'])} and {stamp_said(seen[at + 1]['from'])}, when the login "
                f"changed: whether before or after could not be read")
    if seen[at]["id"] == seen[-1]["id"]:
        return ""
    return f"it started before this computer's Claude login changed ({stamp_said(seen[at + 1]['from'])})"


def waiting_out_limit(rows):
    """G4.82 (b): the screen shows the session waiting out a usage limit, or the usage-limit options dialog, with no
    reply below that line (once it has gone on, the line no longer holds it). Pure, for tests."""
    rows = [ANSI.sub("", r) for r in rows]
    hits = [i for i, r in enumerate(rows) if LIMIT_WAIT.search(r)]
    return bool(hits) and not any(REPLY_ROW.match(r) for r in rows[hits[-1] + 1:])


def last_compact_age(path, tail_bytes=64_000_000, now=None):
    """Seconds since the transcript's last compaction, or None. Scans the raw
    bytes for the marker first (big transcripts), so only a few lines are parsed."""
    if not path or not os.path.exists(path):
        return None
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if size > tail_bytes:
            f.seek(size - tail_bytes)
            f.readline()
        last = None
        for raw in f:
            if b"compact_boundary" not in raw:
                continue
            try:
                e = json.loads(raw)
            except Exception:
                continue
            if pc.is_compact_boundary(e):
                t = utc_ts(e.get("timestamp"))
                if t:
                    last = t
    return None if last is None else (now or time.time()) - last


def at_a_break(status, idle, ctx, compact_age, cfg, consented=False, call_age=None, behind_age=None):
    """(True, why) when a restart is cheap and safe by the rules in the docstring,
    else (False, the reason it is not). Pure: no reads, so it is easy to test."""
    if status not in ("idle", "shell"):
        return False, f"status={status} (working)"
    if idle < 0:
        return False, "no transcript found"
    if compact_age is not None and compact_age <= cfg["compact_window"]:
        if idle >= cfg["min_idle_after_compact"]:
            return True, f"compacted {int(compact_age)}s ago, idle {int(idle)}s"
        return False, f"compacted {int(compact_age)}s ago; idle {int(idle)}s < {cfg['min_idle_after_compact']}s"
    if consented:
        if idle >= cfg["min_idle_after_compact"]:
            return True, f"it wrote its re-arm list and stopped its jobs, idle {int(idle)}s"
        return False, f"it wrote its re-arm list; idle {int(idle)}s < {cfg['min_idle_after_compact']}s"
    if ctx is not None and ctx < cfg["ctx_max"] and idle >= cfg["min_idle"]:
        return True, f"small context {ctx}, idle {int(idle)}s"
    # (c) is about the cache: it is cold once the last MODEL CALL is cold_idle old. A dated row that is
    # not a call (a /reload-plugins, a /model) must not start that hour again; the session only has to
    # have been left alone for min_idle.
    cold = idle if call_age is None else call_age
    if cold >= cfg["cold_idle"] and idle >= min(cfg["min_idle"], cfg["cold_idle"]):
        return True, f"idle {int(cold)}s >= cold_idle (cache cold anyway)"
    # G4.153 (row P370): BEHIND_AGE: seconds since the first newer Claude Code came here; None: not known, no short wait
    if behind_age is not None and behind_age >= cfg["behind_after"] and idle >= cfg["behind_idle"]:
        return True, f"behind for {int(behind_age // 60)} min and idle {int(idle)}s, at any context size"
    if ctx is None:
        return False, "context unreadable"
    return False, (f"idle {int(idle)}s, context {ctx}"
                   f" (needs: a compaction in the last {cfg['compact_window']}s, or context < {cfg['ctx_max']}"
                   f" and idle >= {cfg['min_idle']}s, or idle >= {cfg['cold_idle']}s,"
                   f" or behind for {cfg['behind_after']}s and idle >= {cfg['behind_idle']}s)")


def cache_warm(idle, cfg):
    return 0 <= idle <= cfg["cache_ttl"] * WARM_SHARE


def plan(l, cfg):
    """What to do with one session. Pure, so it is easy to test.

    l: status, idle, ctx, compact_age, behind, consented (its re-arm list
    exists and answers an ask), consent_age, compact_ask_age (seconds since
    /compact was typed, or None), idle_point, blocked (why the helper may not
    restart it for now: a restart was tried lately; None otherwise).
    Returns (action, why); action is one of
      restart   type /restart
      compact   type /compact (a restart or nothing follows on a later run)
      ask       it has background jobs: leave the ask (the caller picks the channel)
      wait      a step is in progress; do nothing this run
      rearm     it stopped jobs for a restart that is not coming: tell it to start them again
      skip      not now (why says what is missing)
      none      up to date and nothing to do
    """
    st, idle, ctx, cage = l["status"], l["idle"], l["ctx"], l["compact_age"]
    recent = cage is not None and cage <= cfg["compact_window"]
    asked = l.get("compact_ask_age")
    if st not in ("idle", "shell"):
        return ("skip" if l["behind"] else "none"), f"status={st} (working)"
    if idle < 0:
        return ("skip" if l["behind"] else "none"), "no transcript found"
    call_age = l.get("call_age")
    call_age = idle if call_age is None else call_age       # tests and older callers give only idle
    compact_ok = (st == "idle" and ctx is not None and not recent and cache_warm(call_age, cfg)
                  and (asked is None or asked >= cfg["compact_retry"]))
    # The quiet-session pit stop (idle_compact_after): a session that has been
    # quiet that long, over its idle point, cache still warm, gets /compact now,
    # so its next wake-up does not pay for the whole context at the cache-write
    # price. Background jobs do not matter for a compaction (they do for a
    # restart), so status "shell" counts too. Without a tuned idle point,
    # Claude Code's own default is used.
    after, point = cfg.get("idle_compact_after"), l.get("idle_point") or pc.IDLE_DEFAULT
    # "Warm" is the age of the last model call (call_age); "quiet" is the newest dated row (idle). Both
    # must hold: a session restarted or reloaded 40 minutes ago whose last call is hours old is quiet
    # but cold, and summarizing it now would read the whole context uncached.
    quiet_stop = bool(after and ctx is not None and not recent and cache_warm(call_age, cfg)
                      and (asked is None or asked >= cfg["compact_retry"]) and ctx >= point and idle >= after)
    quiet_why = (f"quiet {int(idle)}s with context {ctx} over its idle point {point}, "
                 f"last model call {int(call_age)}s ago so the cache is still warm")
    if not l["behind"]:
        return ("compact", quiet_why) if quiet_stop else ("none", "")
    given_up = l["consented"] and l.get("consent_age", 0) >= cfg["consent_timeout"]
    if l.get("blocked"):
        # No restart for now (one was tried lately). Never ask it to stop its jobs for a restart
        # that cannot come; and if it already stopped them, do not leave it waiting.
        if given_up:
            return "rearm", f"it listed its jobs {int(l['consent_age'])}s ago and no restart is coming ({l['blocked']})"
        if (l.get("untrusted") or l.get("stopped")) and quiet_stop:   # G4.53, G4.64: no restart follows: for its own sake
            return "compact", quiet_why
        return "skip", l["blocked"]
    if st == "shell":
        if given_up:
            return "rearm", (f"it listed its jobs {int(l['consent_age'])}s ago but background work still runs, "
                             f"so it cannot be restarted")
        if l["consented"]:
            return "wait", "re-arm list written; waiting for it to stop its background jobs"
        if quiet_stop:
            return "compact", quiet_why + " (it cannot be restarted while its background jobs run)"
        return "ask", "background jobs running"
    if asked is not None and asked < COMPACT_WAIT and not recent:
        return "wait", f"/compact typed {int(asked)}s ago; waiting for the summary"
    ok, why = at_a_break(st, idle, ctx, cage, cfg, l["consented"], call_age, l.get("behind_age"))
    if (cfg["compact_before_restart"] and compact_ok and ctx >= cfg["ctx_max"]
            and idle >= (cfg["min_idle_after_compact"] if l["consented"] else cfg["min_idle_before_compact"])):
        return "compact", f"context {ctx}, idle {int(idle)}s, cache still warm: compact first, restart after"
    if ok:
        return "restart", why
    if quiet_stop:
        return "compact", quiet_why + "; the restart follows once it is at a break"
    return "skip", why


def allowed(name, cwd, cfg):
    if ONLY is not None:
        return name == ONLY
    if cfg["allow_names"] and name not in cfg["allow_names"]:
        return False
    if name in cfg["deny_names"] or any(fnmatch.fnmatchcase(name, g) for g in cfg["deny_name_globs"]):
        return False
    return not pc.held_path(cwd, cfg["deny_paths"])


def lane_key(name, session_id):
    """A file-safe key for one session's state: its name plus the start of its
    session id, so two names that reduce to the same letters (or to none) never
    share state. The session id stays the same across /restart. The name part
    is cut at KEY_NAME_MAX letters: the key is part of a path typed in a note."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:KEY_NAME_MAX].strip("-") or "session"
    return f"{slug}-{pc.safe_id(session_id)[:8]}"


def age_of(path, now):
    """Seconds since the time written in a state file, or None."""
    try:
        with open(path) as f:
            return now - float(f.read().strip())
    except Exception:
        return None


def stamp(path, now):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(str(now))


def ask_time(sid, typedf, now):
    """When this session was last asked to sort its background jobs (epoch seconds), or None."""
    times = []
    a = pc.read_json(os.path.join(pc.ASKS, sid + ".json"), None)
    if isinstance(a, dict) and a.get("at"):
        try:
            times.append(float(a["at"]))
        except Exception:
            pass
    typed_age = age_of(typedf, now)
    if typed_age is not None:
        times.append(now - typed_age)
    return max(times) if times else None


def stopped_at(s, now):
    """When this session stopped its jobs for a restart (its re-arm list's time, written after its ask), or None.
    Never raises: a session that cannot be read has not stopped."""
    try:
        sid = pc.safe_id(s.get("sessionId"))
        if not s.get("name") or not sid:
            return None
        key = lane_key(s["name"], sid)
        okf = os.path.join(BASE, "ok", key)
        typedf = os.path.join(BASE, "state", key + ".asked")
        consented, age, _ = consent_state(okf, ask_time(sid, typedf, now), now)
        return now - age if consented else None
    except Exception:
        return None


ROOM_WINDOW = 1800    # G4.79: an ask is left only for a session the helper can restart in the next 30 minutes
AHEAD = {}            # session id -> how many sessions stand ahead of it in this run's walk order (set by main)


def timer_interval(home=None):
    """Minutes between runs, read from the timer setup writes (systemd's OnUnitActiveSec, launchd's StartInterval),
    or None when no such timer can be read as one."""
    home = home or pc.HOME
    try:
        with open(os.path.join(home, ".config", "systemd", "user", "pit-stop-restart.timer"), encoding="utf-8") as f:
            m = re.search(r"^OnUnitActiveSec=(\d+)min\s*$", f.read(), re.M)
        if m and int(m.group(1)) > 0:
            return int(m.group(1))
    except (OSError, UnicodeDecodeError, ValueError):
        pass
    try:
        with open(os.path.join(home, "Library", "LaunchAgents", "ai.thewindstorm.pit-stop-restart.plist"),
                  encoding="utf-8") as f:
            m = re.search(r"<key>StartInterval</key>\s*<integer>(\d+)</integer>", f.read())
        if m and int(m.group(1)) >= 60:
            return int(m.group(1)) // 60
    except (OSError, UnicodeDecodeError, ValueError):
        pass
    return None


def run_room(cfg, timer_min):
    """(how many restarts the helper can make in the next 30 minutes, the words for it). run_every_min in
    restart.json, else the timer's own interval; both and different: the longer, both named; neither: one run only,
    never a guess that counts more room than is known (G4.79)."""
    per = cfg.get("max_per_run") or 1
    c = cfg.get("run_every_min")
    c = c if isinstance(c, (int, float)) and not isinstance(c, bool) and c > 0 else None
    t = timer_min if isinstance(timer_min, (int, float)) and timer_min > 0 else None
    if c is None and t is None:
        return per, f"room for {per}: run interval not known: counting one run (max_per_run {per})"
    every = max(x for x in (c, t) if x is not None)
    runs = max(1, int(ROOM_WINDOW // (every * 60)))
    said = (f"restart.json says {c:g} min, the timer {t:g} min: counting the longer" if c is not None and t is not None
            and c != t else f"a run every {every:g} min")
    return runs * per, f"room for {runs * per} in the next 30 min ({said}, max_per_run {per})"


def ahead_of(order, newest):
    """{session id: how many sessions behind NEWEST, and on the helper's list, stand before it in ORDER} (G4.79)."""
    out, n = {}, 0
    for s in order:
        sid = pc.safe_id(s.get("sessionId"))
        if sid:
            out[sid] = n
        if newest and s.get("version") and pc.vkey(s["version"]) < pc.vkey(newest) and \
                allowed(s.get("name") or "", s.get("cwd") or "", CFG):
            n += 1
    return out


def walk_order(sessions, now):
    """G4.79: the sessions that stopped their jobs for a restart first, in the order they stopped, then by name;
    then every other session by name. With max_per_run 1 a name order alone kept one that stopped waiting 22 runs."""
    def key(s):
        t = stopped_at(s, now)
        return (0, t, s.get("name") or "") if t is not None else (1, 0, s.get("name") or "")
    return sorted(sessions, key=key)


def consent_state(okf, asked_at, now):
    """(consented, age, stale) for a session's re-arm list. The list counts only
    if it was written AFTER the session was asked; one with no ask on record, or
    older than the ask, is left over from another time (stale). Pure but for the stat."""
    try:
        mtime = os.path.getmtime(okf)
    except OSError:
        return False, 0, False
    if os.path.isdir(okf):
        return False, 0, False
    if asked_at is None or mtime < asked_at - 5:
        return False, now - mtime, True
    return True, now - mtime, False


def ask_note(newest, ver, okf, days=0):
    """The background-jobs ask, typed. A long path (a long home folder) gets the
    short form. DAYS (from escalate_days): the session has been behind that long
    because of its jobs, so the ask is to stop everything that can be restarted."""
    if days:
        text = (f"[AUTOMATED pit-stop restart, not your user] Claude Code {newest} is in (you run {ver}); for {days} "
                f"days your background jobs have kept you from restarting. At the next point where nothing is lost, stop ALL of "
                f"them, real work too if it can be restarted: (1) one line per job, with how to start it again, into "
                f"{okf}; (2) stop them. The helper restarts you, then says to start them again. Only if a job cannot "
                f"stop without losing work, do nothing. No reply needed.")
        if len(text) <= NOTE_MAX:
            return text
    text = (f"[AUTOMATED pit-stop restart, not your user] Claude Code {newest} is installed; you run {ver}, and /restart "
            f"is refused while background jobs run. If any is real work (a build, a test, a deploy), do nothing: "
            f"you will be asked again. If all are watchers or loops you can start again: (1) write one line per job "
            f"into {okf} (an empty file if none); (2) stop them. The helper restarts you once you are idle, then "
            f"tells you to start them again. No reply needed.")
    if len(text) <= NOTE_MAX:
        return text
    return (f"[AUTOMATED pit-stop restart, not your user] Claude Code {newest} is in (you run {ver}); /restart waits "
            f"for background jobs. Real work running: do nothing. Else list them, one a line, in {okf} (empty if none), "
            f"and stop them; the helper restarts you, then says to start them again. No reply needed.")


def escalate_days(first, now, cfg=None):
    """Whole days since this session was FIRST asked about its background jobs
    (for the version it still runs), once that is jobs_escalate_days or more;
    else 0. Counted from the first ask, not from when it fell behind: a session
    that was simply busy for days has not been blocked by its jobs."""
    esc = (CFG if cfg is None else cfg).get("jobs_escalate_days")
    if not isinstance(esc, (int, float)) or isinstance(esc, bool) or esc <= 0:
        return 0
    if not isinstance(first, (int, float)) or isinstance(first, bool) or first > now:
        return 0
    days = int((now - first) // 86400)
    return days if days >= esc else 0


def handle_ask(s, key, target, ver, newest, okf, l, now):
    """Background jobs: leave the ask for the session's Stop hook; type it only for a session that has
    not loaded the hook, or whose hook has had no turn's end to hand it over at for ask_fallback_after
    (G4.50, row P95: an idle session may never end one), and only when that is cheap."""
    sid = pc.safe_id(s.get("sessionId"))
    name = s["name"]
    askf = os.path.join(pc.ASKS, sid + ".json")
    typedf = os.path.join(BASE, "state", key + ".asked")
    a = pc.read_json(askf, None)
    a = a if isinstance(a, dict) else None
    # the first ask for the version it still runs: how long its jobs have been in the way
    first = a.get("first", a.get("at")) if a and a.get("ver") == ver else None
    first = float(first) if isinstance(first, (int, float)) and not isinstance(first, bool) else now
    if a and (a.get("newest") != newest or now - float(a.get("at") or 0) >= CFG["ask_again"]):
        a = None  # a newer version, or the last ask is old: ask afresh
    room, room_said = run_room(CFG, timer_interval())
    ahead = AHEAD.get(sid, 0)
    if a is None:
        if ahead > room:   # G4.79: its jobs would stay down longer than the helper can reach it
            log(f"{name}: {ver}->{newest} skip: ask not left: {ahead} session(s) stand ahead of it, {room_said}")
            return
        if LIVE:
            pc.write_json_atomic(askf, {"newest": newest, "ver": ver, "okf": okf, "at": now, "delivered": None,
                                        "first": first, "days": escalate_days(first, now)})
        log(f"{name}: {ver}->{newest} background jobs: ask left for its Stop hook" + ("" if LIVE else " (DRY)"))
        return
    if a.get("delivered"):
        log(f"{name}: {ver}->{newest} skip: asked {'in a typed note' if a.get('by') == 'typed' else 'by its Stop hook'} {int(now - float(a['delivered']))}s ago; "
            f"its jobs still run (asks again after {CFG['ask_again']}s)")
        return
    if ahead > room:
        log(f"{name}: {ver}->{newest} skip: ask not typed: {ahead} session(s) stand ahead of it, {room_said}")
        return
    hooked = os.path.exists(os.path.join(pc.SEEN, sid))
    if hooked and now - float(a.get("at") or now) < CFG["ask_fallback_after"]:
        log(f"{name}: {ver}->{newest} skip: ask waits for the end of its next turn (its Stop hook is loaded)")
        return
    if l.get("typing_blocked"):
        log(f"{name}: {ver}->{newest} skip: ask left; not typing it now ({l['typing_blocked']})")
        return
    typed_age = age_of(typedf, now)
    if typed_age is not None and typed_age < CFG["ask_again"]:
        log(f"{name}: {ver}->{newest} skip: ask typed {int(typed_age)}s ago; its jobs still run")
        return
    if now - float(a.get("at") or now) < CFG["ask_fallback_after"]:
        log(f"{name}: {ver}->{newest} skip: ask left {int(now - float(a['at']))}s ago; typing it only after "
            f"{CFG['ask_fallback_after']}s (this session has not loaded the plugin's hooks)")
        return
    small = l["ctx"] is not None and l["ctx"] < CFG["ctx_max"]
    if not (small or cache_warm(l.get("call_age", l["idle"]), CFG)) or l["idle"] < CFG["min_idle"]:
        log(f"{name}: {ver}->{newest} skip: ask not typed now (idle {int(l['idle'])}s, context {l['ctx']}: a typed "
            f"note starts a turn, so only while the cache is warm or the context small, and after {CFG['min_idle']}s idle)")
        return
    if not input_empty(target):
        log(f"{name}: {ver}->{newest} skip: {box_skip(sid, target, now)}")
        return
    box_free(sid)
    if screen_busy(target):
        log(f"{name}: {ver}->{newest} skip: a dialog or work on screen, or the pane is in tmux copy mode")
        return
    note = ask_note(newest, ver, okf, escalate_days(first, now))
    # G4.50: one delivery. The ask is marked delivered BEFORE the note is typed (the turn it starts ends in the same
    # Stop hook, also where that hook is loaded and has ended no turn yet), read again first in case that hook handed it over meanwhile, and unmarked when nothing was sent.
    if LIVE and not mark_ask(askf, now):
        log(f"{name}: {ver}->{newest} skip: its Stop hook has the ask, or it could not be marked as typed; not typed")
        return
    sent = False
    try:
        sent, how = type_line(target, note)
    finally:
        if LIVE and not sent:
            unmark_ask(askf, now)
    note_typing(os.path.join(BASE, "state", key + ".mismatch"), sent, how, now)
    log(f"{name}: {ver}->{newest} " + (f"no turn ended since the ask was left {int(now - float(a['at']))}s ago; "
                                        if hooked else "its hooks are not loaded; ")
        + typed_said("the background-jobs question", sent, how))
    if sent and LIVE:
        stamp(typedf, now)


def mark_ask(askf, now):
    """Mark a waiting ask delivered by typing (G4.50). False when it is no longer waiting or cannot be written."""
    a = pc.read_json(askf, None)
    if not isinstance(a, dict) or a.get("delivered"):
        return False
    try:
        pc.write_json_atomic(askf, dict(a, delivered=now, by="typed"))
        return True
    except OSError:
        return False


def unmark_ask(askf, now):
    """Put the ask back as waiting: the note marked at NOW was not sent. Any other mark stays."""
    a = pc.read_json(askf, None)
    if isinstance(a, dict) and a.get("by") == "typed" and a.get("delivered") == now:
        a.pop("by")
        try:
            pc.write_json_atomic(askf, dict(a, delivered=None))
        except OSError:
            pass


def confirm_restart(s, newest, wait=150, target=None):
    """True once the SAME session id runs the newest version (waits up to WAIT seconds); "trust" as soon
    as TARGET's pane shows Claude Code's folder-trust question (G4.51); else False."""
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(5)
        if target and trust_question(screen(target)):
            return "trust"
        d = pc.registry_sessions().get(s.get("sessionId")) or {}
        if d.get("pid") and (pc.pid_version(d["pid"]) or d.get("version")) == newest:
            return True
        for x in (pc.cli_sessions(timeout=10) or []) if not d else []:
            if x.get("sessionId") == s.get("sessionId") and pc.pid_version(x.get("pid")) == newest:
                return True
    return False


NO_RESTART_STEP = "end it and start it again yourself"     # G4.64: the one step
RESTART_NOTHING_NEWER = ("a /restart starts the native install's {v}, nothing newer; a new session starts the newer "
                         "one: end it and start it again with claude --resume")     # G6.30 (row P138)
REFUSALS = 4
TRY_WAIT = 200          # seconds a try can be in flight (6 + confirm_restart's 150, and a margin)


def process_id(pid):
    """What tells one process from another (G4.64): [pid, when it started, the program it runs]; None when it could not
    be read. A /restart keeps the pid and changes the program, so a restarted session is another process here."""
    try:
        pid = int(pid)
        if os.path.isdir("/proc/self"):
            with open(f"/proc/{pid}/stat") as f:
                began = f.read().rsplit(")", 1)[1].split()[19]
        else:
            began = subprocess.run(pc.by_full_path(["ps", "-o", "lstart=", "-p", str(pid)]), capture_output=True,
                                   text=True, timeout=10).stdout.strip()
        return [pid, began, pc.pid_version(pid) or ""] if began else None
    except (OSError, ValueError, TypeError, IndexError, subprocess.SubprocessError):
        return None


def tries_file(sid):
    return os.path.join(BASE, "state", sid + ".norestart")


def restart_tries(sid, pid):
    """What the helper already tried on this session's process (G4.64, row P113). Three answers: ("none", None), no
    record, or one of another process; ("held", record); ("unread", why): then nothing is typed."""
    try:
        with open(tries_file(sid), encoding="utf-8") as f:
            r = json.load(f)
        times = r["tries"] + r["refused"]
        if not (isinstance(r["proc"], list) and times and all(isinstance(t, (int, float)) for t in times)
                and r["answer"] in ("pending", "unknown", "unconfirmed", "refused") and isinstance(r["said"], str)):
            return "unread", "ValueError"
    except FileNotFoundError:
        return "none", None
    except (OSError, ValueError, KeyError, TypeError) as e:
        return "unread", type(e).__name__
    me = process_id(pid)
    if me is None:
        return "unread", "its process"
    return ("held", r) if me == r["proc"] else ("none", None)


def keep_tries(sid, rec):
    """Write the record whole (None: take it off). False when that could not be done."""
    f = tries_file(sid)
    try:
        if rec is None:
            if os.path.lexists(f):
                os.remove(f)
        else:
            os.makedirs(os.path.dirname(f), exist_ok=True)
            pc.write_json_atomic(f, rec)
        return True
    except OSError:
        return False


def no_more_tries(rec):
    """Unknown command: one try. Not confirmed, or cut off in the middle: two. Refused: four in a row."""
    return rec["answer"] == "unknown" or len(rec["tries"]) >= 2 or len(rec["refused"]) >= REFUSALS


def tries_said(kind, rec):
    """What was done and what was read, in one phrase (log and needs-you), never why Claude Code answered so."""
    if kind == "unread":
        return f"what the helper tried on it before could not be read ({rec}); nothing is typed"
    times = sorted(rec["tries"] + rec["refused"])
    n, at = len(times), ", ".join(time.strftime("%a %H:%M", time.localtime(t)) for t in times)
    return (f"/restart was typed {n} time{'' if n == 1 else 's'} ({at}); the session did not restart"
            + (f'; its screen showed "{rec["said"]}"' if rec["said"] else "")
            + ("; it is not typed again while this process runs" if no_more_tries(rec)
               else "; it is typed again, not before "
                    + time.strftime("%a %H:%M", time.localtime(times[-1] + CFG["restart_cooldown"]))))


def unknown_rows(rows):
    """How many rows of the screen are Claude Code's answer "Unknown command: /restart" and nothing else. Pure."""
    return sum(1 for r in rows if re.fullmatch(r"[^A-Za-z/]*Unknown command: /restart\s*", ANSI.sub("", r)))


def refused_rows(rows):
    """The rows of the screen that are Claude Code's refusal of /restart, its first sentence each (a later one can
    name a folder). Pure."""
    found = (re.match(r"[^A-Za-z/]*(Can['\u2019]t restart[^.]*\.?)", ANSI.sub("", r)) for r in rows)
    # the screen's words are not ours: only letters, digits, spaces, commas and apostrophes go to the log and the lists
    return [re.sub(r"[^A-Za-z0-9 ,'\u2019]", "", m.group(1)).strip()[:120] for m in found if m]


def trust_wait(name, key, target, cwd, now, head, tried=False):
    """A session at Claude Code's folder-trust question (G4.51, row P101): say so in the log, keep a record
    for the needs-you list (state/<key>.trust), tell notify_command once. Nothing is typed or pressed here:
    the answer is the person's. TRIED: the helper's own answer (G4.118) did not go through."""
    log(f"{head} {TRUST_SAID}; " + ("Pit Stop's own answer did not go through; no more keys" if tried
                                    else "nothing typed, no key pressed"))
    if not LIVE:
        return
    f = os.path.join(BASE, "state", key + ".trust")
    if os.path.isfile(f):
        return
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f + ".tmp-pitstop", "w") as fh:
        json.dump({"name": name, "cwd": cwd or "", "target": target, "since": now}, fh)
    os.replace(f + ".tmp-pitstop", f)
    notify(f"pit-stop: {name} is {TRUST_SAID}. " + ("Pit Stop could not answer it for you" if tried
           else "The helper sends no key there") + ": open that session and answer the question yourself")


HOME_REST = 86400       # after one answer that did not go through, no home-folder session is restarted for a day


def home_file():
    return os.path.join(BASE, "state", pc.HOME_FAILED)


def own_version():
    """This Pit Stop's version, or "" when its plugin.json cannot be read."""
    d = pc.read_json(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".claude-plugin", "plugin.json"), {})
    return str(d.get("version") or "") if isinstance(d, dict) else ""


def home_record():
    """The answers in a row that did not go through, as home_failed() wrote them, or None: none, or another Pit Stop's (a newer
    one may know the question's new words). A record that cannot be read counts as two."""
    if not os.path.lexists(home_file()):
        return None
    d, own = pc.read_json(home_file(), None), own_version()
    if not isinstance(d, dict) or not isinstance(d.get("at"), (int, float)) or not isinstance(d.get("n"), int):
        return {"at": 0, "n": 2}
    return None if own and d.get("version") and d["version"] != own else d


def home_failed(name, now):
    """G4.118: write down that NAME's folder question could not be answered, so the next one is not left standing too."""
    try:
        pc.write_json_atomic(home_file(), {"name": name, "at": now, "n": (home_record() or {"n": 0})["n"] + 1, "version": own_version()})
    except OSError as e:
        log(f"that could not be written down ({type(e).__name__})")


def home_went_through():
    """G4.118: an answer that went through ends the count."""
    try:
        os.remove(home_file())
    except OSError:
        pass


HOME_CAME = "Claude Code asked its folder-trust question after Pit Stop's last restart in your home folder, and Pit Stop did not get past it"
HOME_OWN = "a session in a folder of its own is restarted as before"
HOME_TWICE = (f"{HOME_CAME}, twice in a row, so it restarts no session there until you say \"Pit Stop, answer the home folder "
              f"question\" to Claude (also if you said it before) or a newer Pit Stop is installed; {HOME_OWN}")


def home_rests(now=None):
    """Why no session is restarted in the home folder after the question came there and was not got past, or None: once rests
    a day, twice in a row until the person says the word or another Pit Stop is installed."""
    d, now = home_record(), time.time() if now is None else now
    if d is None:
        return None
    if d["n"] >= 2:
        return HOME_TWICE
    if not d["at"] <= now < d["at"] + HOME_REST:
        return None
    return (f"{HOME_CAME}, so it restarts no session there before "
            + time.strftime("%a %H:%M", time.localtime(d["at"] + HOME_REST)) + f"; {HOME_OWN}")


HOME_OPEN = {}           # {"name": ...}: the home-folder session this run restarted and has not seen back without the question


def home_moves(kind, cwd):
    """G4.118: a session in the home folder is restarted though that folder is never marked trusted: its person answered the
    question when they started it, and /restart did not ask again (seen 2026-12-24). Not while home_rests() holds it."""
    return kind == "untrusted" and pc.is_home(cwd) and home_rests() is None


def trust_why(kind, what, cwd):
    """pc.trust_said(), or what holds a home-folder session after the question came there."""
    return (home_rests() if kind == "untrusted" and pc.is_home(cwd) else None) or pc.trust_said(kind, what, cwd)


def trust_waits():
    """[(name, cwd, since)] of the sessions last seen at the folder-trust question, oldest first."""
    out = []
    try:
        names = sorted(os.listdir(os.path.join(BASE, "state")))
    except OSError:
        return out
    for n in names:
        if n.endswith(".trust"):
            d = pc.read_json(os.path.join(BASE, "state", n), None)
            if isinstance(d, dict) and d.get("name"):
                out.append((str(d["name"]), str(d.get("cwd") or ""), float(d.get("since") or 0)))
    return sorted(out, key=lambda x: x[2])


def trust_sweep(now, tmux_panes=()):
    """Each run: look again at every pane recorded at the folder-trust question. Still there: one quiet line.
    Gone from the screen, or a tmux pane that is not in TMUX_PANES (when that list was read): the record is put
    away. A pane that cannot be read proves nothing: its record is kept, and that is said."""
    d = os.path.join(BASE, "state")
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".trust"))
    except OSError:
        return
    for n in names:
        f = os.path.join(d, n)
        rec = pc.read_json(f, None)
        if not isinstance(rec, dict) or not rec.get("target"):
            log(f"{n[:-len('.trust')]} wait: its folder-trust record cannot be read; kept")
            continue
        who, target = rec.get("name") or n[:-len(".trust")], rec["target"]
        if tmux_panes and not is_herdr(target) and target not in tmux_panes:
            log(f"{who}: the pane it waited in at Claude Code's folder-trust question is closed; its record is put away")
        else:
            if TMUX_SILENT:   # G4.92 (row P230): no read after a tmux call that got no answer; records kept
                log(f"tmux did not answer in {TMUX_LIMIT} s ({TMUX_SILENT[0]}): no folder-trust record is read "
                    f"this run; each is kept")
                return
            try:
                rows = screen(target)
            except Exception:
                rows = []
            if not rows:
                log(f"{who} wait: last seen {TRUST_SAID}; its pane cannot be read now, its record is kept")
                continue
            if trust_question(rows):
                log(f"{who} wait: {TRUST_SAID} (for {int((now - float(rec.get('since') or now)) // 60)} min)")
                continue
            log(f"{who}: no longer at Claude Code's folder-trust question; its record is put away")
        if LIVE:
            os.remove(f)


def rearm_list(okf):
    """The jobs a session said it will start again (the non-empty lines of its file), or []."""
    try:
        with open(okf) as f:
            return [ln.strip() for ln in f if ln.strip()]
    except OSError:
        return []


def archive(okf, word, now):
    """Move a re-arm list out of the way (a dry run moves nothing)."""
    if LIVE and os.path.isfile(okf):
        os.replace(okf, f"{okf}.{word}-{int(now)}")


# G4.78 (row P173): after a restart the helper cannot read which listed jobs stopped (a scheduled task was seen to
# survive one), so the note never says a job is down, still running or survived: the session compares and starts
# only what is missing.
MISSING_ASK = ("The jobs on your list may have stopped: compare it with your own scheduled tasks (CronList) and "
               "running background tasks, and start only what is missing")


def rearm_note(head, jobs, tail, where, inline=True):
    """The "start your jobs again" note, never over NOTE_MAX and never with a
    cut list: the whole list in the note when it fits, else the name of the
    file that holds it (WHERE: where the list is once the note was sent)."""
    if not jobs:
        return head + tail
    text = f"{head} (your list: {'; '.join(jobs)}){tail}"
    if inline and len(text) <= NOTE_MAX:
        return text
    text = f"{head}: your list of {len(jobs)} is in the file {where} (read it){tail}"
    if len(text) <= NOTE_MAX:
        return text
    return (f"[AUTOMATED pit-stop restart, not your user] The jobs you listed before the restart may have stopped: "
            f"compare the list in {where} with your scheduled tasks (CronList) and running background tasks, and start "
            f"only what is missing. No reply needed.")   # a very long path: the short form (over the limit, type_line refuses it)


def tell_rearm(target, okf, mmf, head, tail, now):
    """Type the "start your jobs again" note. The list is put away ONLY once the
    note was sent; otherwise it stays and the next run tries again. After a
    typing mismatch the next try names the file instead of carrying the list
    (a list can hold text the input box shows differently)."""
    if not input_empty(target) or screen_busy(target):
        return False, "box"
    text = rearm_note(head, rearm_list(okf), tail, f"{okf}.done-{int(now)}", inline=not os.path.exists(mmf))
    sent, how = type_line(target, text)
    note_typing(mmf, sent, how, now)
    if sent:
        archive(okf, "done", now)
    if how == "unknown":   # G4.91 (row P229): no answer to the Enter, and tmux presses none late: the next run's read
        # decides. The mark carries the put-away list, so it comes back if our note is still in the box
        mark_stalled(target, text, "enter", time.time(), list=f"{okf}.done-{int(now)}", okf=okf)
    return sent, how


def reload_due(l, cfg):
    """(True, why) when this session should get /reload-plugins now, else
    (False, why). Pure, for tests. l: name, status, idle, call_age, ctx, compact_age,
    want_gen (the installed plugin's hook generation, or None if it cannot be
    read), runs_root (the plugin folder this session's hooks run from, or None
    if it loaded none), runs_gen (that folder's hook generation, None if the
    folder or its hooks are gone), tried_age (seconds since the helper's last
    reload try, or None).
    A session is due only when the hooks it runs are MISSING or WRONG: it has
    none, or the folder they run from is gone, or their generation differs
    from the installed one. Merely older is not due (see hooks/generation.json)."""
    if not cfg.get("reload_plugins"):
        return False, "off"
    if not l.get("want_gen"):
        return False, "the installed plugin's hooks cannot be read"
    only = cfg.get("reload_only_names") or []
    if only and l["name"] not in only:
        return False, "not in reload_only_names"
    if l.get("runs_gen") == l["want_gen"]:
        return False, "loaded"
    if l.get("tried_age") is not None and l["tried_age"] < cfg["reload_retry"]:
        return False, f"a reload was tried {int(l['tried_age'])}s ago (waits {cfg['reload_retry']}s)"
    if l["status"] not in ("idle", "shell"):
        return False, f"status={l['status']} (working)"
    idle, ctx, cage = l["idle"], l["ctx"], l.get("compact_age")
    if idle < 0:
        return False, "no transcript found"
    what = ("it has no Pit Stop hook" if not l.get("runs_root") else
            "the folder its hooks run from is gone" if l.get("runs_gen") is None else
            f"it runs hook generation {l['runs_gen']}, the installed one is {l['want_gen']}")
    if cage is not None and cage <= cfg["compact_window"] and idle >= cfg["min_idle_after_compact"]:
        return True, f"{what}; compacted {int(cage)}s ago, idle {int(idle)}s"
    if ctx is not None and ctx < cfg["ctx_max"] and idle >= cfg["min_idle"]:
        return True, f"{what}; small context {ctx}, idle {int(idle)}s"
    cold = l.get("call_age")
    cold = idle if cold is None else cold
    if cold >= cfg["cache_ttl"] and idle >= min(cfg["min_idle"], cfg["cache_ttl"]):
        return True, f"{what}; last model call {int(cold)}s ago, cache cold"
    if cfg.get("reload_warm") and idle >= cfg["min_idle"]:
        return True, f"{what}; reload_warm is on, idle {int(idle)}s"
    return False, (f"{what}; context {ctx}, idle {int(idle)}s: big and warm, so it waits for a compaction, "
                   f"a context under {cfg['ctx_max']} or a cold cache")


def plugin_info():
    """What the reload rule needs to know about the installed plugin, read once per run."""
    root = pc.plugin_root()
    return {"root": root, "gen": pc.hook_generation(root), "versions": pc.plugin_versions()}


def lane_hooks(s, info, reloaded_at=None):
    """(folder, generation) of the Pit Stop hooks this session runs.
    Best evidence first: the stamp the plugin's own hooks leave for the session
    (~/.claude/pit-stop/seen/<id>: a time and the folder they ran from), if it is
    newer than the session's last start or reload. Otherwise it is worked out:
    a session loads its plugins when its process starts or on /reload-plugins,
    and gets the newest version folder that was in the cache at that moment."""
    loaded_at = max((s.get("startedAt") or 0) / 1000, reloaded_at or 0)
    root = None
    try:
        with open(os.path.join(pc.SEEN, pc.safe_id(s.get("sessionId")))) as f:
            parts = f.read().strip().split(" ", 1)
        if len(parts) == 2 and float(parts[0]) >= loaded_at and parts[1]:
            root = parts[1]
    except (OSError, ValueError):
        pass
    root = root or pc.root_loaded_at(loaded_at, info["versions"])
    return root, (pc.hook_generation(root) if root else None)


def reloaded_row(rows):
    """The "Reloaded: ..." row that answers the NEWEST /reload-plugins on screen,
    or None. A row left from an earlier reload does not count: it sits above
    the command just typed. Pure, for tests."""
    rows = [ANSI.sub("", r).strip() for r in rows]
    cmd = [i for i, r in enumerate(rows) if "/reload-plugins" in r and "Reloaded:" not in r]
    if not cmd:
        return None
    for r in rows[cmd[-1] + 1:]:
        if "Reloaded:" in r:
            return r[r.index("Reloaded:"):][:160]
    return None


def confirm_reload(target, wait=12):
    """Claude Code's answer to the /reload-plugins just typed, or None if it does not show in WAIT seconds."""
    for _ in range(wait):
        time.sleep(1)
        row = reloaded_row(screen(target))
        if row:
            return row
    return None


def maybe_reload(s, target, now, counts, info):
    """Type /reload-plugins into one session if reload_due says so. Called after
    handle(), and only for a session nothing was typed into in this run."""
    if not CFG.get("reload_plugins") or not info or target in TYPED or target in PLANNED:
        return   # (a session the restart path wants is left to it: the restart loads the plugin anyway)
    name, sid = s["name"], pc.safe_id(s.get("sessionId"))
    key, st_dir = lane_key(name, sid), os.path.join(BASE, "state")
    donef, tryf, mmf = (os.path.join(st_dir, key + x) for x in (".reloaded", ".reload_try", ".mismatch"))
    try:
        reloaded_at = os.path.getmtime(donef)
    except OSError:
        reloaded_at = None
    ctx, idle = ctx_and_idle(s)
    if s.get("statusUpdatedAt") and idle >= 0:
        idle = min(now - s["statusUpdatedAt"] / 1000, idle)
    runs_root, runs_gen = lane_hooks(s, info, reloaded_at)
    l = {"name": name, "status": s.get("status"), "idle": idle, "ctx": ctx, "call_age": call_age_of(s, idle),
         "compact_age": last_compact_age(transcript_path(s), now=now),
         "want_gen": info["gen"], "runs_root": runs_root, "runs_gen": runs_gen, "tried_age": age_of(tryf, now)}
    due, why = reload_due(l, CFG)
    if not due:
        if why not in ("off", "loaded", "not in reload_only_names") and not LIVE:
            log(f"{name}: reload wait: {why}")
        return
    mm = pc.read_json(mmf, {}) or {}
    if mm.get("n") and mismatch_wait(mm["n"], CFG) - (now - float(mm.get("at", 0))) > 0:
        log(f"{name}: skip: reload due, but typing did not go through {mm['n']} time(s) in a row (the box read back other text, or a key was dropped as late); backing off")
        return
    if counts["reload"] >= CFG["max_per_run"]:
        if not LIVE:   # a live run stays quiet here: many sessions can be due at once, one line each per run adds up
            log(f"{name}: run limit reached for /reload-plugins; next run")
        return
    if not input_empty(target) or screen_busy(target):
        if not LIVE:   # quiet in a live run: this can be true run after run, and it is not an event
            log(f"{name}: reload wait: text in its input box, a dialog, or work on screen")
        return
    log(f"{name}: /reload-plugins: {why}" + ("" if LIVE else " (DRY)"))
    sent, how = type_line(target, "/reload-plugins")
    note_typing(mmf, sent, how, now)
    if how == "dry":      # a dry run counts what it would type, so it shows what a live run would do
        counts["reload"] += 1
    if not sent:
        return
    counts["reload"] += 1
    if not LIVE:
        return
    stamp(tryf, now)   # tried: whatever happens next, leave it alone for reload_retry
    row = confirm_reload(target)
    if row:
        stamp(donef, time.time())
        log(f"{name}: RELOADED plugins, no turn started ({row})")
    else:
        log(f"{name}: RELOAD NOT CONFIRMED (no 'Reloaded:' line on screen); next try after {CFG['reload_retry']}s")


def held_for_all(s):
    """G4.104: why this run restarts no session, or not this one: the login, or a dialog after our own restart."""
    if LOGIN.get("said"):
        return LOGIN["said"]
    own = login_skip(s, LOGIN.get("log") or [])
    if own:
        return f"{own}; {LOGIN_STEP}"
    if START_HOLD.get("said") or not START_HOLD.get("test"):
        return START_HOLD.get("said")
    no = not_first(s)
    START_HOLD.setdefault("passed" if no else "could", []).append(s.get("name") or "")
    if no:
        return f"after a hold on all restarts one session is tried first, and it is not this one: {no}"
    return None


def handle(s, newest, target, now, counts):
    """Everything for one session. Raises nothing the caller must understand:
    main() catches and logs, so one odd session never stops the run."""
    name, cwd, ver = s["name"], s.get("cwd") or "", s.get("version")
    sid = pc.safe_id(s.get("sessionId"))
    behind = pc.vkey(ver) < pc.vkey(newest)
    shown = f"{name} [{target}]" if is_herdr(target) else name   # a Herdr pane is named in the log (G4.38)
    tag = f"{shown}: {ver}->{newest}" if behind else f"{shown}:"
    key = lane_key(name, sid)
    st_dir = os.path.join(BASE, "state")
    lastf, mmf = os.path.join(st_dir, key + ".last"), os.path.join(st_dir, key + ".mismatch")
    compf, okf = os.path.join(st_dir, key + ".compact"), os.path.join(BASE, "ok", key)
    typedf = os.path.join(st_dir, key + ".asked")
    if LIVE:   # NO_BREAK in the status list is said only for a session the helper has judged (it says so in its log)
        os.makedirs(st_dir, exist_ok=True)
        with open(pc.looked_file(BASE, key), "w") as f:
            f.write(str(now))
    status = s.get("status")
    typing_blocked = None
    mm = pc.read_json(mmf, {}) or {}
    if mm.get("n"):
        left = mismatch_wait(mm["n"], CFG) - (now - float(mm.get("at", 0)))
        if left > 0:
            typing_blocked = (f"typing did not go through {mm['n']} time(s) in a row (the box read back other text, or a key was dropped as late); backing off, "
                              f"next try in {int(left)}s")
    consented, consent_age, stale = consent_state(okf, ask_time(sid, typedf, now), now)

    last_age = age_of(lastf, now)
    if not behind:
        if LIVE:
            keep_tries(sid, None)
            box_free(sid)
        # Up to date. A re-arm list still here means it was restarted (late, or by hand) and never told.
        if os.path.isfile(okf):
            mtime = os.path.getmtime(okf)
            started = (s.get("startedAt") or 0) / 1000   # Claude Code sets this again at every /restart
            restarted_after = started >= mtime or (last_age is not None and now - last_age >= mtime)
            jobs = rearm_list(okf)
            title = dialog_now(st_dir, key, name, target, now, bool(jobs and restarted_after))
            if title == UNREAD:
                return
            if not restarted_after or not jobs or now - mtime > REARM_MAX_AGE:
                log(f"{tag} re-arm list put away (old, empty, or not followed by a restart); nothing typed")
                archive(okf, "stale", now)
            elif title:                          # G4.80: before the general read, so the dialog is named
                log(f"{tag} skip: it is on {ver} with {len(jobs)} job(s) to start again; {settings_dialog_said(title)}")
                mark_settings_dialog(st_dir, key, name, title, now)
                return
            elif typing_blocked:
                log(f"{tag} skip: it is on {ver} with {len(jobs)} job(s) to start again; not typing now ({typing_blocked})")
                return
            elif status not in ("idle", "shell"):
                log(f"{tag} skip: it is on {ver} with {len(jobs)} job(s) to start again; it is working, next run")
                return
            else:
                sent, how = tell_rearm(target, okf, mmf, (
                    f"[AUTOMATED pit-stop restart, not your user] You are now on Claude Code {ver}; same conversation. "
                    f"{MISSING_ASK}"),
                    ". Scheduled session crons survive a restart. No reply needed.", now)
                log(f"{tag} skip: {len(jobs)} job(s) to start again, but its input box is not free; next run"
                    if how == "box" else f"{tag} {len(jobs)} job(s) to start again; "
                    + typed_said("the note to start its jobs again", sent, how))
                if not sent:
                    return
            if LIVE:  # the restart is over: its ask and stamps are history
                for f in (compf, typedf, os.path.join(pc.ASKS, sid + ".json")):
                    if os.path.exists(f):
                        os.remove(f)
            return
        title = dialog_now(st_dir, key, name, target, now, False)   # G4.80: a dialog on record is read again
        if title == UNREAD:
            return
        if title:
            mark_settings_dialog(st_dir, key, name, title, now)
        if not CFG.get("idle_compact_after") or typing_blocked:
            return
    elif stale:
        log(f"{tag} re-arm list put away: it does not answer an ask on record (left over from another time)")
        archive(okf, "stale", now)

    if behind:
        # G2.37 (row P104): /restart is a command only in Anthropic's native build. The build is read from the
        # session's own process; one that is not native, removed or unread gets no keys at all (no ask, no
        # /compact, no /restart), and the needs-you list names it.
        kind, what = pc.running_build(s.get("pid"))
        if kind == "untold":   # G2.45 (row P198): not known to be another install, so no advice to restart by hand
            log(f"{tag} skip: {pc.build_said(kind, what)}; nothing typed")
            return
        if kind != "native":
            log(f"{tag} skip: {pc.build_said(kind, what)}; nothing typed (restart it by hand once onto the native "
                f"install)")
            return
        if RESTART_TO is not None and pc.vkey(RESTART_TO) <= pc.vkey(ver):   # G6.30: it would come back as it is
            log(f"{tag} skip: {RESTART_NOTHING_NEWER.format(v=RESTART_TO)}; nothing typed")
            return

    blocked, untrusted, stopped = None, False, False
    if behind and last_age is not None and last_age < CFG["restart_cooldown"]:
        blocked = f"a restart was tried by this helper {int(last_age)}s ago (waits {CFG['restart_cooldown']}s)"
    if behind:   # G4.53: read before anything is typed toward a restart; the flag is never written
        kind, what = pc.folder_trust(cwd)
        if kind != "trusted" and not home_moves(kind, cwd):
            blocked = f"{trust_why(kind, what, cwd)}; nothing typed (the person's choice, in that folder)"
            untrusted = True
        elif kind != "trusted" and HOME_OPEN:              # G4.118: one at a time there, until the first is seen back
            blocked = f"{HOME_OPEN['name']}, also in your home folder, was restarted in this run and is not seen back yet; next run"
        tried, rec = restart_tries(sid, s.get("pid"))      # G4.64: what this process did when it was asked before
        stopped = tried == "unread" or (tried == "held" and no_more_tries(rec))
        if stopped:
            blocked = f"{tries_said(tried, rec)}; {NO_RESTART_STEP}"
            askf = os.path.join(pc.ASKS, sid + ".json")
            a = pc.read_json(askf, None)
            if LIVE and not consented and isinstance(a, dict) and not a.get("delivered"):
                try:
                    os.remove(askf)                        # no further ask to stop its jobs
                except OSError:
                    pass
        elif tried == "held" and not blocked and now - max(rec["tries"] + rec["refused"]) < CFG["restart_cooldown"]:
            blocked = tries_said(tried, rec)               # a run cut off before it wrote its own stamp
        blocked = blocked or held_for_all(s)               # G4.104: also before a session is asked to stop its jobs
    ctx, idle = ctx_and_idle(s)
    if s.get("statusUpdatedAt") and idle >= 0:
        idle = min(now - s["statusUpdatedAt"] / 1000, idle)
    since = pc.behind_since(ver) if behind else None
    l = {"status": status, "idle": idle, "ctx": ctx, "behind": behind, "call_age": call_age_of(s, idle),
         "behind_age": None if since is None else now - since,
         "compact_age": last_compact_age(transcript_path(s), now=now),
         "consented": consented, "consent_age": consent_age, "compact_ask_age": age_of(compf, now),
         "idle_point": pc.points(cwd, s.get("sessionId"))["idle_point"],
         "blocked": blocked, "untrusted": untrusted, "stopped": stopped, "typing_blocked": typing_blocked}
    action, why = plan(l, CFG)
    title = dialog_now(st_dir, key, name, target, now, action != "none")
    if title == UNREAD and action != "none":
        return
    if title == UNREAD:
        title = None
    if title and action != "none":               # G4.80: nothing is typed into it, whatever the run meant to do
        log(f"{tag} skip: {settings_dialog_said(title)}")
        mark_settings_dialog(st_dir, key, name, title, now)
        return
    if action in ("restart", "compact", "rearm"):
        PLANNED.add(target)   # this run has something to type here (now or next run): nothing else is typed into it
    if action == "none":
        return
    if action in ("skip", "wait"):
        log(f"{tag} {action}: {why}")
        return
    if waiting_out_limit(screen(target)):   # G4.82 (b): a restart here would cancel its own continue at the reset
        log(f"{tag} skip: it is waiting out a usage limit (its screen says so); nothing typed")
        return
    if action == "ask":
        handle_ask(s, key, target, ver, newest, okf, l, now)
        return
    if trust_question(screen(target)):   # G4.51: the person's choice; nothing below runs, nothing is typed
        trust_wait(name, key, target, s.get("cwd"), now, f"{tag} skip:")
        return
    if typing_blocked:  # everything below types
        log(f"{tag} skip: {typing_blocked}")
        if action == "rearm":
            notef = os.path.join(st_dir, key + ".notified")
            told = age_of(notef, now)
            if LIVE and (told is None or told >= CFG["restart_cooldown"]):  # once, not every run
                notify(f"pit-stop: {name} stopped its jobs for a restart that did not come, and its pane cannot be "
                       f"typed into; check it")
                stamp(notef, now)
        return
    if not input_empty(target):
        log(f"{tag} skip: {box_skip(sid, target, now)}")
        return
    box_free(sid)
    if screen_busy(target):
        log(f"{tag} skip: a dialog or work on screen, or the pane is in tmux copy mode")
        return
    if action == "rearm":
        jobs = rearm_list(okf)
        sent, how = tell_rearm(target, okf, mmf, (
            "[AUTOMATED pit-stop restart, not your user] The restart you listed your background jobs for is not "
            "happening for now. Start again any you stopped"), ". No reply needed.", now)
        log(f"{tag} {why}: {len(jobs)} job(s) to start again, but its input box is not free; next run" if how == "box"
            else f"{tag} {why}; " + typed_said("the note to start its jobs again", sent, how))
        return
    if action == "compact":
        if counts["compact"] >= CFG["max_per_run"]:
            log(f"{tag} run limit reached for /compact; next run")
            return
        log(f"{tag} /compact: {why}" + ("" if LIVE else " (DRY)"))
        sent, how = type_line(target, "/compact")
        note_typing(mmf, sent, how, now)
        if sent or how == "dry":
            counts["compact"] += 1
            if LIVE:
                stamp(compf, now)
        return
    # action == "restart"
    if LIMIT_HOLD:   # G4.82: no session is restarted while the account is at a usage limit, or that cannot be told
        log(f"{tag} skip: {LIMIT_HOLD}; /restart not typed")
        return
    log(f"{tag} at a break: {why}")
    if counts["restart"] >= CFG["max_per_run"]:
        log(f"{name}: run limit reached; next run")
        return
    if not LIVE:
        log(f"DRY would /restart {name} ({ver} -> {newest}, ctx {ctx})")
        counts["restart"] += 1
        return
    if START_HOLD.get("test"):   # G4.105: named before it is restarted, in the log and in the hold file
        START_HOLD["tried"] = name
        log(f"{name} is tried first after the hold on all restarts")
        try:
            machine_hold("start", "No session is updated: one is being tried first after a hold", STATUS_STEP, now + START_HOLDS[0],
                         [f"tried first: {name}"])
        except (OSError, ValueError) as e:   # a hold file that cannot be written never stops the helper
            log(f"hold file: skip: error {type(e).__name__}: {str(e)[:120]}")
    # G4.64: the try is written down before it is typed, so a run cut off in its wait is a try too
    prior = rec if tried == "held" else None
    me = process_id(s.get("pid"))
    had = prior or {"tries": [], "refused": []}
    this = {"proc": me, "tries": had["tries"] + [now], "refused": had["refused"], "answer": "pending", "said": ""}
    if me is None or not keep_tries(sid, this):
        log(f"{name}: skip: the try could not be written down first; /restart not typed")
        return
    was, sent = screen(target), False
    seen, denied = unknown_rows(was), len(refused_rows(was))
    lost = lost_continue(transcript_path(s), now)   # G4.82 (c): read before the key, said after it
    try:
        sent, how = type_line(target, "/restart")
    finally:
        if not sent:
            keep_tries(sid, prior)
    note_typing(mmf, sent, how, now)
    if not sent:
        return
    counts["restart"] += 1
    home = pc.is_home(cwd) and pc.folder_trust(cwd)[0] == "untrusted"
    if home:
        HOME_OPEN["name"] = name
    stamp(lastf, now)  # tried: whatever happens next, leave it alone for restart_cooldown
    if lost[0] != "none":   # nothing typed for it: a note now would meet Claude Code's limit dialog; needs-you says it
        log(f"{lost_said(name, lost[1])}: type a prompt there" if lost[0] == "lost"
            else f"{name}: could not read whether a usage-limit continue was lost ({lost[1]})")
        with open(os.path.join(st_dir, key + ".lost"), "w", encoding="utf-8") as f:
            json.dump({"name": name, "at": now, "reset": lost[1] if lost[0] == "lost" else None,
                       "unread": lost[0] == "unread", "transcript": transcript_path(s)}, f)
    time.sleep(6)
    refusal = refused_rows(screen(target))
    if len(refusal) > denied:                      # it can pass, so it is no try of the two: four in a row
        this.update(tries=had["tries"], refused=had["refused"] + [now], answer="refused", said=refusal[-1])
        keep_tries(sid, this)
        log(f"{name}: /restart refused by Claude Code (see its pane): {tries_said('held', this)}; {NO_RESTART_STEP}")
        notify(f"pit-stop: {name} refused /restart; see its pane")
        return
    got = unknown_rows(screen(target)) <= seen and confirm_restart(s, newest, target=target)
    asked, pressed = got == "trust" and home, False      # G4.118: not expected after /restart, answered only at the person's word
    mine = asked and CFG.get("answer_home_trust") is True
    if mine:
        pressed = answer_home(name, target)
        for _ in range(3):                         # a busy machine can still show the question after its answer
            got = confirm_restart(s, newest, target=target)
            if got != "trust":
                break
    if asked and got == "trust":
        home_failed(name, now)
    elif got is True and home:
        HOME_OPEN.clear()
        if pressed or not asked:
            home_went_through()
    if got == "trust":
        keep_tries(sid, None)
        trust_wait(name, key, target, s.get("cwd"), now, f"{name}: restarted, and", tried=mine)
        return
    if got is not True:
        this.update(answer="unconfirmed", refused=[])
        if unknown_rows(screen(target)) > seen:
            this.update(answer="unknown", said="Unknown command: /restart")
        keep_tries(sid, this)
        if this["answer"] == "unknown":
            log(f"{name}: NOT RESTARTED: {tries_said('held', this)}; {NO_RESTART_STEP}")
            notify(f"pit-stop: {name} did not restart when asked; {NO_RESTART_STEP}")
            return
        log(f"{name}: RESTART NOT CONFIRMED on {newest} yet; if it lands, the next run tells it to start its jobs again"
            f" ({tries_said('held', this)})")
        left, told = clear_left_restart(target)   # G4.93 (row P263): a /restart whose Enter was lost is not left
        log(f"{name}: {left}")
        after_our_restart(name, target, now, confirmed=False, sid=s.get("sessionId") or "")
        notify(f"pit-stop: {name} /restart not confirmed; check its pane" + (f"; {told}" if told else ""))
        return
    keep_tries(sid, None)
    jobs = rearm_list(okf)
    log(f"{shown}: RESTARTED {ver} -> {newest}, same session"
        + (f"; {len(jobs)} job(s) to start again" if jobs else "; nothing typed after (no re-arm list)"))
    after_our_restart(name, target, now, sid=s.get("sessionId") or "")
    title = dialog_now(st_dir, key, name, target, now, True)
    jobs_wait = title == UNREAD                  # a dialog on record and the screen not read: the note waits too
    title = None if jobs_wait else title
    if title:                                    # G4.80: the restart landed on a dialog that changes the person's settings
        log(f"{name}: {settings_dialog_said(title)}" + ("; the note to start its jobs again waits until it is answered"
                                                        if jobs else ""))
        mark_settings_dialog(st_dir, key, name, title, now)
    if jobs and not title and not jobs_wait:  # only now is a note worth a turn: its watchers are down until it starts them
        time.sleep(10)
        sent, how = tell_rearm(target, okf, mmf, (
            f"[AUTOMATED pit-stop restart, not your user] You were restarted at {ts()} onto Claude Code {newest} "
            f"(was {ver}); same conversation. {MISSING_ASK}"), ". Scheduled session crons survive a restart. No reply needed.", time.time())
        log(f"{name}: its prompt was not ready for the start-your-jobs note; the next run sends it" if how == "box"
            else f"{name}: " + typed_said("the note to start its jobs again", sent, how))
    elif not jobs:   # with a settings dialog on screen (or not known) the list stays: the note goes once the dialog is answered
        archive(okf, "done", now)
    for f in (compf, typedf, os.path.join(pc.ASKS, sid + ".json")):
        if os.path.exists(f):
            os.remove(f)


PIT_STOP = "windstorm-pit-stop"
UPDATE_BUDGET = 300   # seconds one run may spend on plugin updates in all
CLAUDE_UPDATE_LIMIT = 600   # seconds Claude Code's own update may take (setup.py's unit limit and RUN_BOUND add these)


def plugin_update_targets(scope, installed=None):
    """(marketplaces, plugins) the helper keeps up to date, from Claude Code's
    installed_plugins.json: for "pit-stop" this plugin and its marketplace; for
    "all" every plugin installed for the user (project and local installs are
    their project's business). Pure when INSTALLED is given."""
    if scope not in ("pit-stop", "all"):
        return [], []
    if installed is None:
        installed = pc.read_json(os.path.join(pc.CLAUDE_DIR, "plugins", "installed_plugins.json"), {}) or {}
    rows = installed.get("plugins") if isinstance(installed, dict) else None
    rows = rows if isinstance(rows, dict) else {}
    plugins = []
    for key, v in sorted(rows.items()):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9._-]*", key):
            continue
        if not any(isinstance(r, dict) and r.get("scope", "user") == "user" for r in (v if isinstance(v, list) else [])):
            continue
        if scope == "all" or key.split("@")[0] == PIT_STOP:
            plugins.append(key)
    return sorted({k.split("@")[1] for k in plugins}), plugins


def plugin_update_due(age, behind_sessions, cfg):
    """True when the plugins should be brought up to date now: once every
    plugin_update_every, and also (at most hourly) when sessions are about to be
    restarted onto a newer Claude Code, so that the same restart brings them the
    newest plugins too. Pure."""
    if cfg.get("plugin_updates") not in ("pit-stop", "all"):
        return False
    if age is None:
        return True
    return age >= cfg["plugin_update_every"] or (behind_sessions > 0 and age >= 3600)


def update_plugins(now, behind_sessions, run=None):
    """Bring the plugins up to date with Claude Code's own commands
    (claude plugin marketplace update, then claude plugin update), before this
    run restarts anyone. New versions land on disk; a running session keeps the
    version it loaded until its restart (or /reload-plugins). A dry run says
    what it would do. Returns the list of (plugin, ok, first line)."""
    run = run or (lambda cmd, t: subprocess.run(cmd, capture_output=True, text=True, timeout=t, stdin=subprocess.DEVNULL))
    stampf = os.path.join(BASE, "state", "plugin-update")
    if not plugin_update_due(age_of(stampf, now), behind_sessions, CFG):
        return []
    markets, plugins = plugin_update_targets(CFG["plugin_updates"])
    if not plugins:
        return []
    if not LIVE:
        log(f"DRY would update {len(markets)} marketplace(s) and {len(plugins)} plugin(s): {', '.join(plugins)[:200]}")
        return []
    stamp(stampf, now)   # first: a run that hangs is not repeated every two minutes
    start, out = time.time(), []
    for cmd in [["claude", "plugin", "marketplace", "update", m] for m in markets] + \
               [["claude", "plugin", "update", p] for p in plugins]:
        left = UPDATE_BUDGET - (time.time() - start)
        if left < 15:
            log(f"plugin update: time budget used; the rest next time ({' '.join(cmd[2:])} and after)")
            break
        try:
            r = run(cmd, min(180, left))
            ok, first = r.returncode == 0, ((r.stdout or r.stderr or "").strip().splitlines() or [""])[-1][:200]
        except Exception as e:
            ok, first = False, f"{type(e).__name__}: {str(e)[:120]}"
        log(f"plugin update: {' '.join(cmd[2:])}: {'ok' if ok else 'FAILED'}: {first}")
        if cmd[2] == "update":
            if ok:   # G7.9: the files must be the commit the registry now names; report and stop, never repair
                toldf = os.path.join(BASE, "state", "cache-told.json")
                told = pc.read_json(toldf, {}) or {}
                problems = cache_problems(cmd[3])
                for line in problems:
                    log(f"plugin update: {cmd[3]}: {line}")
                    if told.get(cmd[3]) != line:   # notify once per distinct state; the log says it every run
                        notify(f"pit-stop: {line}")
                    ok, first = False, line[:200]
                new_told = dict(told, **({cmd[3]: problems[-1]} if problems else {}))
                if not problems:
                    new_told.pop(cmd[3], None)
                if new_told != told:
                    pc.write_json_atomic(toldf, new_told)
            out.append((cmd[3], ok, first))
            if not ok and not first.startswith("cache folder "):
                notify(f"pit-stop: plugin update failed for {cmd[3]}: {first}")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    newest = plugin_root_now()
    if newest and os.path.realpath(newest) != os.path.realpath(here) and not os.environ.get("PIT_STOP_LAUNCHER"):
        log(f"plugin update: this timer runs {here}, not the installed {newest}; to follow updates, point it at "
            f"{os.path.join(pc.STATE_DIR, 'bin', 'pit-stop-restart')} (/pit-stop setup does)")
    return out


def cache_problems(plugin, run=None):
    """G7.9: after an update, compare the cache folder each user-scope row of PLUGIN names in
    plugins/installed_plugins.json with the commit that row names, read from the marketplace clone (blob ids
    from `git ls-tree`, so nothing is copied). Returns one line per row whose folder does not hold that
    commit's files. A row it cannot check (no folder, no sha, the commit not in the clone) is logged, not
    reported. Files the commit does not have (such as __pycache__) are not counted. Reads only."""
    import hashlib
    run = run or (lambda cmd, t: subprocess.run(cmd, capture_output=True, timeout=t, stdin=subprocess.DEVNULL))
    reg = pc.read_json(os.path.join(pc.CLAUDE_DIR, "plugins", "installed_plugins.json"), {}) or {}
    market = plugin.split("@", 1)[-1]
    clone = os.path.join(pc.CLAUDE_DIR, "plugins", "marketplaces", market)
    out = []
    for row in ((reg.get("plugins") or {}).get(plugin) or []):
        if not isinstance(row, dict) or row.get("scope", "user") != "user":
            continue
        path, sha = row.get("installPath") or "", row.get("gitCommitSha") or ""
        if not (path and sha and os.path.isdir(path) and os.path.isdir(clone)):
            log(f"plugin update: {plugin}: cache not checked (no folder, no commit or no marketplace clone)")
            continue
        try:
            r = run(["git", "-C", clone, "ls-tree", "-r", "-z", sha], 30)
        except Exception as e:
            log(f"plugin update: {plugin}: cache not checked ({type(e).__name__})")
            continue
        if r.returncode != 0:
            log(f"plugin update: {plugin}: cache not checked (commit {sha[:12]} is not in the marketplace clone)")
            continue
        differ, total = [], 0
        for entry in (r.stdout or b"").split(b"\0"):
            if not entry:
                continue
            meta, name = entry.split(b"\t", 1)
            kind, blob = meta.split()[1], meta.split()[2].decode()
            if kind != b"blob":
                continue
            total += 1
            rel = name.decode("utf-8", "replace")
            f = os.path.join(path, rel)
            try:
                with open(f, "rb") as fh:
                    data = fh.read()
                got = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            except OSError:
                got = None
            if got != blob:
                differ.append(rel)
        if differ:
            scope = row.get("scope", "user")
            out.append(f"cache folder {path} does not hold {sha[:12]}: {len(differ)} of {total} files differ "
                       f"(e.g. {', '.join(differ[:3])}). Claude Code's cache is not Pit Stop's to repair; to put it "
                       f"right: claude plugin uninstall {plugin} --scope {scope}, then claude plugin install "
                       f"{plugin} --scope {scope}")
    return out


def claude_update_due(m, plan, last, now, cfg):
    """Whether to run PLAN (from install_method.update_plan) now. LAST is the previous try
    ({"released": v, "at": t}) or None. Pure."""
    if cfg.get("claude_updates") != "auto" or not plan:
        return False
    seen = m.get("released_seen")
    if isinstance(seen, (int, float)) and now - seen < cfg["claude_update_after"]:
        return False
    if isinstance(last, dict) and last.get("released") == m.get("released") and \
            isinstance(last.get("at"), (int, float)) and now - last["at"] < cfg["claude_update_retry"]:
        return False
    return True


# G6.34 (row P158): a removal an earlier `mise upgrade` scheduled has no record mise's pages name; said, never guessed
MISE_PRUNE_SAID = ("mise's pages name no record of a removal an earlier `mise upgrade` scheduled, so the update cannot "
                   "tell whether one waits; the owner's switch that stops such removals is `upgrade.auto_prune = false` "
                   "in mise's config")


def update_claude_code(now, run=None, machine=None):
    """When this machine's Claude Code is behind the newest release, run the one update its
    install method allows (install_method.update_plan), before this run restarts anyone. New
    versions land on disk; running sessions keep theirs until the helper restarts them at a
    break. A dry run says what it would do. Returns the new installed version, or None."""
    if CFG.get("claude_updates") != "auto":
        return None
    import install_method as im
    unread = pc.config_read()[1]
    if unread:          # G6.47: it may hold the owner's no
        log(f"Claude Code update: not run: {unread}; fix that file")
        return None
    run = run or (lambda cmd, t: subprocess.run(cmd, capture_output=True, text=True, timeout=t, stdin=subprocess.DEVNULL))
    m = machine or im.machine(write=LIVE)
    plan, why = im.update_plan(m)
    stampf = os.path.join(BASE, "state", "claude-update.json")
    last = pc.read_json(stampf, None)
    if not plan:
        if m.get("behind"):
            log(f"Claude Code update: {m.get('installed')} -> {m.get('released')} not run: {why}")
        return None
    if not claude_update_due(m, plan, last, now, CFG):
        return None
    if not LIVE:
        log(f"DRY would update Claude Code {m.get('installed')} -> {m.get('released')} ({m.get('method')}): {' '.join(plan)}")
        return None
    pc.write_json_atomic(stampf, {"released": m.get("released"), "at": now, "cmd": plan}, mode=0o644)  # first
    try:
        r = run(plan, CLAUDE_UPDATE_LIMIT)
        ok = r.returncode == 0
        tail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
        first = (tail[-1] if tail else "")[:200]
    except Exception as e:
        ok, first = False, f"{type(e).__name__}: {str(e)[:120]}"
    after = im.machine(write=True)
    got = after.get("installed")
    prune = f"; {MISE_PRUNE_SAID}" if m.get("method") == "mise" and plan[1:2] == ["upgrade"] else ""
    was, rel, how = m.get("installed"), m.get("released"), m.get("method")
    if ok and got and pc.vkey(got) >= pc.vkey(rel or "0.0.0"):
        log(f"Claude Code update: {was} -> {got} ({how}, {' '.join(plan[1:])}): ok{prune}")
        return got
    if ok and not got:   # G6.38 (row P197): the command ended well, but what it left cannot be read: neither ok nor failed
        log(f"Claude Code update: ran ({how}, {' '.join(plan[1:])}, exit 0); could not read the version after the update "
            f"(was {was}, released {rel}){prune}")
        return None
    if ok and was and pc.vkey(got) > pc.vkey(was):   # G6.38: moved, but still below the release; what the method offers is not read
        log(f"Claude Code update: updated {was} -> {got} ({how}, {' '.join(plan[1:])}; released: {rel}){prune}")
        return got
    if ok:   # G6.38: exit 0 and nothing moved; neither a failure seen nor "nothing newer" known: say both numbers
        cmd = " ".join([os.path.basename(plan[0])] + plan[1:])
        toldf = os.path.join(BASE, "state", "claude-update-told.json")   # G6.38: told once per state, logged every run
        state = {"method": how, "still": got, "released": rel}
        told, why = pc.read_json_strict(toldf)   # a told-file that cannot be read is never "already told"
        said = f"; could not read {toldf} ({why}), so the notice is shown" if why else ""
        if told != state:
            try:
                pc.write_json_atomic(toldf, state)
            except Exception as e:
                said += f"; could not write {toldf} ({type(e).__name__})"
                try:
                    os.remove(toldf + ".tmp-pitstop")
                except OSError:
                    pass
        log(f"Claude Code update: {cmd} exited 0 but Claude Code is still {got} (released: {rel}){prune}{said}")
        if told != state:
            notify(f"pit-stop: Claude Code said it updated, but is still {got} while {rel} is released here ({how})")
        return None
    log(f"Claude Code update: FAILED ({how}, {' '.join(plan)}): now {got}; {first}{prune}")
    notify(f"pit-stop: Claude Code update to {rel} failed here ({how}): {first}")
    return None


def timer_off_command():
    """The command that takes off the fleet timer (launcher.timer_off()), or None on macOS."""
    import launcher
    return launcher.timer_off()


def gone_line(here=None):
    """None while Pit Stop is installed and HERE (this helper's plugin folder) is not one Claude Code left
    behind; else the one line a pass logs before it does nothing (G12.8). Seen (Claude Code 2.1.280 and
    2.1.331, Linux): `claude plugin uninstall` takes the plugin's entry off the list at once and leaves the
    cache folder, marked .orphaned_at. A registry that cannot be read is not "gone": that pass changes no session, and the line
    neither says Pit Stop is not installed nor advises taking the timer off."""
    import launcher
    here = here or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    said, rows = launcher.list_answer(pc.CLAUDE_DIR)   # read ONCE: two reads can disagree while Claude Code writes it
    marked = launcher.orphaned(here)
    if rows is None:                                 # not there or not read: never "not installed" (G12.25)
        marked = f"plugin folder {here} carries .orphaned_at, and " if marked else ""
        return f"plugin registry: {marked}{launcher.SAY[said]}"
    if rows and not marked:
        return None
    if rows:
        return (f"plugin folder {here}: {launcher.SAY['orphaned']}; nothing done. Pit Stop is installed elsewhere: "
                f"point this timer at {os.path.join(pc.STATE_DIR, 'bin', 'pit-stop-restart')} (/pit-stop setup does)")
    return f"{launcher.SAY['gone']}; nothing done {launcher.gone_advice()}"


def plugin_root_now():
    """The folder Claude Code has installed for this plugin now (see scripts/launcher.py), or None."""
    try:
        import launcher
        return launcher.plugin_root(pc.CLAUDE_DIR)
    except Exception:
        return None


def tune_every():
    """Seconds between two tunes of one folder ("tune_every_days" in config.json, default 1)."""
    return pc.tune_every()


def tune_due(sessions, now, cfg, tuned_dir=None, week=None, starts=None):
    """The folder whose tune is due (WEEK: seconds between tunes, default
    tune_every()), or None: among the running sessions
    the helper may touch, the folder tuned longest ago (never tuned first). A
    folder whose last started tune left no stamp waits a day (STARTS, G2.36).
    Pure but for the stats of the stamp files autotune.py leaves."""
    tuned_dir = tuned_dir or os.path.join(pc.STATE_DIR, "tuned")
    week = tune_every() - 600 if week is None else week
    best = None
    for s in sessions:
        cwd = s.get("cwd")
        if not cwd or not s.get("name") or not allowed(s["name"], cwd, cfg) or not os.path.isdir(cwd):
            continue
        if str(s.get("entrypoint") or "").startswith("sdk-"):   # a running `claude -p` or SDK run (G2.27)
            continue
        folder = os.path.abspath(cwd)
        if not pc.tune_wanted(folder):          # config.json "tune_folders": a test group only
            continue
        begun = (tune_starts() if starts is None else starts).get(pc.project_key(folder))
        if begun and 0 <= now - begun["at"] < 86400:
            continue
        try:
            at = os.path.getmtime(os.path.join(tuned_dir, pc.project_key(folder)))
        except OSError:
            at = 0
        if now - at >= week and (best is None or (at, folder) < best):
            best = (at, folder)
    return best[1] if best else None


def machine_busy():
    """True when the 1-minute load is above one per processor (a tune can wait). Unknown = not busy."""
    try:
        return os.getloadavg()[0] > (os.cpu_count() or 1)
    except (AttributeError, OSError):
        return False


OWN_UNIT = "pit-stop-restart.service"      # the one unit /pit-stop setup --fleet installs (setup.py install_timer)


def units_own_run(proc="/proc", pid=None):
    """True when systemd itself started this run: the leader of its session is a child of systemd. A crontab line's
    leader is cron's child and a tmux pane's is tmux's, so a helper there is not its unit's own run. Not read: False."""
    try:
        def stat(p):
            with open(os.path.join(proc, str(p), "stat")) as f:
                text = f.read()
            return text[text.index("(") + 1:text.rindex(")")], text[text.rindex(")") + 2:].split()
        leader = stat(os.getpid() if pid is None else pid)[1][3]      # session id
        return stat(stat(leader)[1][1])[0] == "systemd"               # the name of the leader's parent
    except (OSError, ValueError, IndexError):
        return False


def unit_keeps_its_children(unit, user, run=None):
    """True only when systemd says this unit's KillMode leaves what it started alone; not told: False."""
    try:
        r = (run or subprocess.run)(["systemctl", *(["--user"] if user else []), "show", unit, "-p", "KillMode", "--value"],
                                    capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
        return r.returncode == 0 and (r.stdout or "").strip() in ("process", "none")
    except (OSError, subprocess.SubprocessError):
        return False


def under_service(cgroup="/proc/self/cgroup", own_run=None, keeps=None):
    """The systemd service this run is, whatever its name, when that service ends what the run starts; else None.
    Read from the process's own cgroup file (one "0::/path" line, or the older layout's several "N:name:/path" lines).
    Seen 2026-11-24 (systemd 255): a Type=oneshot unit ends what its main process started, even in a new session, when
    that process exits (G2.28). Seen 2026-11-29: the same in a unit made by hand under another name (G2.36, row P103:
    about 2,660 tunes started and cut off in five days). OWN_UNIT by its name alone; any other only when this is the
    unit's own run (not a crontab line or a tmux pane inside one) and its KillMode does not leave children alone. A
    file that could not be read (a Mac): None, and the tune starts as 0.6.1 does."""
    try:
        with open(cgroup) as f:
            paths = [l.rsplit(":", 1)[-1].rstrip("/") for l in f.read().strip().splitlines()]
    except OSError:
        return None
    if any(p.endswith("/" + OWN_UNIT) for p in paths):
        return OWN_UNIT
    path = next((p for p in paths if p.endswith(".service")), None)
    if not path or not (own_run or units_own_run)():
        return None
    unit = os.path.basename(path)
    return None if (keeps or unit_keeps_its_children)(unit, "/user@" in path) else unit


TUNE_STARTS = os.path.join(BASE, "state", "tune-starts.json")
TUNE_GRACE = 900       # seconds a started tune may take before it is said not to have finished


def tune_starts():
    """{folder key: {"folder", "at"}} for each tune this helper started that left no stamp since (G2.36)."""
    d = pc.read_json(TUNE_STARTS, {})
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else ()):
        if not isinstance(v, dict) or not isinstance(v.get("at"), (int, float)) or isinstance(v["at"], bool) \
                or not isinstance(v.get("folder"), str):
            continue
        try:
            if os.path.getmtime(os.path.join(pc.STATE_DIR, "tuned", k)) >= v["at"] - 5:
                continue                       # it got as far as its stamp
        except OSError:
            pass
        out[k] = v
    return out


def tunes_unfinished(now):
    """[(folder, seconds since)] for the tunes the helper started, longer than TUNE_GRACE and less than a week ago,
    that left no stamp (G2.36)."""
    return sorted((v["folder"], now - v["at"]) for v in tune_starts().values()
                  if TUNE_GRACE <= now - v["at"] < 7 * 86400)


def tunes_stand_still(sessions, now):
    """Seconds since the newest tune of any running session's folder, when tuning is on and that is over a day (and
    two hours of slack) ago, or None (G2.36)."""
    if pc.config().get("auto_tune") is not True or not CFG.get("fleet_tune", True):
        return None
    ages, seen = [], set()
    for s in sessions:
        cwd = s.get("cwd")
        if cwd and s.get("name") and allowed(s["name"], cwd, CFG) and os.path.isdir(cwd) and pc.tune_wanted(cwd):
            f = pc.tune_stamp(os.path.abspath(cwd))
            if f not in seen:
                seen.add(f)
                try:
                    ages.append(now - os.path.getmtime(f))
                except OSError:
                    pass
    return min(ages) if ages and min(ages) >= tune_every() + 7200 else None


def start_tune(sessions, now):
    """Fleet-wide tune (daily by default). A session's folder used to be tuned only when a
    session started there, so a session that runs for weeks was never looked at
    again. Each run of the helper starts at most ONE tune (scripts/autotune.py,
    in the background, lowest priority): never while the last one still runs,
    never while the machine is busy. Autotune moves each point one step at most
    and writes its own log line; the ceiling works at once (the hook reads the
    profile every time), the two points from the session's next start."""
    runf = os.path.join(BASE, "state", "tune.pid")
    try:   # a tune still running (a number older than an hour is some other process by now)
        with open(runf) as f:
            if now - os.path.getmtime(runf) < 3600 and pc.pid_alive(int(f.read().strip())):
                return None
    except (OSError, ValueError):
        pass
    folder = tune_due(sessions, now, CFG)
    if not folder or machine_busy():
        return None
    svc = under_service()
    if svc:     # G2.28: the service's end would cut the tune off at any point of its own run; say so once a day
        said = os.path.join(BASE, "state", "tune-not-started")
        try:
            if now - os.path.getmtime(said) < 86400:
                return None
        except OSError:
            pass
        log(f"daily tune not started: this run is inside systemd's {svc}, which ends what a run starts when the run "
            f"ends; folders are tuned when a session there starts or ends a turn (Pit Stop's hooks)")
        try:
            os.makedirs(os.path.dirname(said), exist_ok=True)
            with open(said, "w"):
                pass
            os.utime(said, (now, now))
        except OSError:
            pass
        return None
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "autotune.py")
    p = subprocess.Popen([sys.executable, "-I", script, "--project", folder], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    with open(runf, "w") as f:
        f.write(str(p.pid))
    pc.write_json_atomic(TUNE_STARTS, dict(tune_starts(), **{pc.project_key(folder): {"folder": folder, "at": now}}), 0o600)
    log(f"tune started for {folder.replace(pc.HOME, '~')} (in the background; result in autotune.log)")
    return folder


KNOWN_OPTIONS = ("--live", "--only", "--not-before")


def unknown_options(argv=None):
    """Options this helper does not know. A run with one does nothing: a
    misspelled --not-before must never turn into a run that starts at once."""
    argv = sys.argv if argv is None else argv
    return [a for a in argv[1:] if a.startswith("--") and a.split("=", 1)[0] not in KNOWN_OPTIONS]


def too_early(argv=None, now=None):
    """--not-before 2026-11-11T20:45:00Z (or --not-before=...): do nothing
    before that time (UTC). For a booked test window: a run started early by a
    few seconds once typed six seconds before its slot (2026-11-10). Returns
    the seconds still to wait (> 0), 0 when it is time or the option is
    absent, and -1 when the time given cannot be read (the run then does
    nothing: a booked test that cannot tell its start time must not start)."""
    argv = sys.argv if argv is None else argv
    given = [a for a in argv if a == "--not-before" or a.startswith("--not-before=")]
    if not given:
        return 0
    if len(given) > 1:
        return -1
    if "=" in given[0]:
        val = given[0].split("=", 1)[1]
    else:
        i = argv.index("--not-before")
        val = argv[i + 1] if i + 1 < len(argv) else ""
    t = utc_ts(val) if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", val) else None
    if t is None:
        return -1
    return max(0, t - (time.time() if now is None else now))


DRY_NOT_READ = ("the session list from claude was not read: no running session's record is here, and a dry run runs no "
                "other program to ask, so whether any session runs could not be told; --live asks Claude Code itself")


def leave_status(sessions, newest, stopped=None, **kw):
    """G8.11: each live run leaves the machine's status file; a run that could not is said in the log."""
    if not LIVE or ONLY is not None:
        return
    try:
        import needs_you
        needs_you.write_status(sessions, newest, time.time(), stopped=stopped, **kw)
    except Exception as e:
        log(f"status file: skip: error {type(e).__name__}: {str(e)[:120]}")


RESTART_TO = None   # G6.30: the native install's newest, which a /restart starts; set by each run (None: not checked)


def judged_newest():
    """G6.30 (row P138): the version a session is judged behind by: the Claude Code a new session starts (a version
    manager's active version included), never an older native folder's number; None when it cannot be told (G6.61, row
    P371). /restart still starts the native install's newest. A dry run runs no claude (G9.19)."""
    return pc.newest_local_version() if LIVE else pc.newest_local_version(run_ok=False)


RUN = {}                  # what this run read, for the hold file: "sessions", "judge", "stopped"; empty: the run did not look
HOLD_SKILL = "pit-stop"
MACHINE_HOLDS = ("limit", "start", "login", "settings", "stopped", "unread")
STATUS_STEP = "In Claude Code, type /pit-stop status: it says what is held and the one step"
HOLD_AGAIN = 3600         # a hold with no end known: the hour at which the helper decides anew


def hold_every():
    """How often the helper runs, in seconds: restart.json's word or the timer's own; an hour when neither is known."""
    known = [x for x in (CFG.get("run_every_min"), timer_interval()) if isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0]
    return int(max(known) * 60) if known else HOLD_AGAIN


def machine_hold(ident, cause, step, ends, detail=()):
    """G4.106: say in the Windstorm hold file that no session of this computer is updated, why, and until when."""
    if not LIVE or ONLY is not None:
        return
    import needs_you
    now, j = time.time(), RUN.get("judge")
    n = sum(1 for s in RUN.get("sessions") or [] if j and s.get("version") and pc.vkey(s["version"]) < pc.vkey(j))
    holdfile.hold(HOLD_SKILL, needs_you.plugin_version() or "unknown", ident, max(1, n), cause, step, hold_every(), "machine",
                  detail=detail, ends=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(max(ends or 0, now + 60))))


GOES_ON = "Nothing now: the helper tries again by itself"
START_CAUSES = {          # G4.106: (cause, step) by why no session is restarted; never a question where none was read
    "dialog": ("No session is updated: the session restarted last stopped at a question",
               "Open that session and answer it; /pit-stop status names it"),
    "person": ("No session is updated: the session restarted last stopped at the account screen",
               "Open that session and answer it; /pit-stop status names it"),
    "unread": ("No session is updated: whether the session restarted last came back could not be read", GOES_ON),
    "record": ("No session is updated: the record of a hold on all restarts could not be read", GOES_ON),
    "nobody": ("No session is updated: after a hold, no session here can be tried first now",
               "In one session, stop its background jobs, type /restart yourself and answer what it asks"),
    "names": ("No session is updated: restart.json's not_first is not a list of names", STATUS_STEP),
    "next": ("No session is updated yet: after a hold one session is tried first, at its next break",
             "Nothing now: the helper goes on by itself")}


def leave_holds(now):
    """G4.106: at the end of each live run. A cause seen now is said again, one seen over goes, one this run did not
    look at stays as it was; last, that the helper ran."""
    import needs_you
    if not LIVE or ONLY is not None or not RUN:
        return
    again, stopped, j = now + HOLD_AGAIN, RUN.get("stopped"), RUN.get("judge")
    behind = any(j and s.get("version") and pc.vkey(s["version"]) < pc.vkey(j) for s in RUN.get("sessions") or [])
    say = {}
    if stopped:
        ident, cause, step, detail = stopped
        say[ident] = (cause, step, again, [detail] if detail else [])
        looked = {"settings"} if ident == "settings" else {"settings", ident}
    else:
        looked = set(MACHINE_HOLDS)
        if TMUX_SILENT:
            say["unread"] = ("No session is updated: tmux did not answer", STATUS_STEP, again, [TMUX_SILENT[0]])
        if behind and LIMIT_HOLD:
            m = re.search(r"which resets (\S+)Z", LIMIT_HOLD)
            say["limit"] = (("No session is updated: the Claude account is at its usage limit", "Nothing: the updates go on by themselves once "
                             "the limit resets", calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M")), [LIMIT_HOLD]) if m else
                            ("No session is updated: whether the account is at a usage limit could not be read", STATUS_STEP, again, [LIMIT_HOLD]))
        if behind and (START_HOLD.get("said") or (START_HOLD.get("test") and START_HOLD.get("could"))):
            say["start"] = START_CAUSES[START_HOLD.get("why") or "next"] + (START_HOLD.get("ends") or again,
                                                                            [START_HOLD.get("said") or TRY_NEXT])
        if behind and LOGIN.get("said"):
            say["login"] = (("No session is updated: Claude Code has a question for this computer's login", "Start Claude Code once in a "
                             "terminal on this computer and answer what it asks") if LOGIN.get("ask") and LOGIN.get("ends") else
                            ("No session is updated: this computer's Claude login could not be read or is signed out", STATUS_STEP)) + (
                LOGIN.get("ends") or again, [LOGIN["said"]])
    for ident in MACHINE_HOLDS:
        if ident in say:
            machine_hold(ident, *say[ident])
        elif ident in looked:
            holdfile.end(HOLD_SKILL, ident)
    holdfile.ran(HOLD_SKILL, needs_you.plugin_version() or "unknown", hold_every())


def own_hold_files():
    """The paths of Pit Stop's own hold files, never another skill's."""
    try:
        return sorted(os.path.join(holdfile.folder(), x) for x in os.listdir(holdfile.folder())
                      if x.startswith(HOLD_SKILL + ".") and x.endswith(".json"))
    except OSError:
        return []


def main():
    RUN.clear()
    run_once()
    try:
        leave_holds(time.time())
    except Exception as e:
        log(f"hold file: skip: error {type(e).__name__}: {str(e)[:120]}")


def run_once():
    if sys.platform == "win32":   # G6.45: fleet mode is not on Windows; first of all, so nothing is read, started or written
        print(f"{ts()} {pc.FLEET_WIN_SAID} Nothing done.")
        return
    del TMUX_SILENT[:]   # G4.43: each run asks tmux afresh
    bad = unknown_options()
    if bad:
        log(f"unknown option(s) {' '.join(bad)}; nothing done (known: {' '.join(KNOWN_OPTIONS)})")
        return
    gone = gone_line()
    if gone:   # G12.8: once the plugin is gone (or its registry cannot be read), no session is touched
        log(gone)
        import launcher
        if LIVE and gone.startswith(launcher.SAY["gone"]):   # uninstalled: nothing of ours says that something waits
            for f in own_hold_files():
                os.remove(f)
        return
    if CFG_STOP:   # G4.46: its settings could not be read: acts on no session and takes no step its keys switch
        log(CFG_STOP)
        RUN.update(stopped=("settings", "No session is updated: Pit Stop's settings file restart.json could not be read", STATUS_STEP, CFG_STOP))
        leave_status([], None, "restart.json could not be read")
        return
    for w in CFG_WARNINGS:
        log(w)
    wait = too_early()
    if wait:
        log("--not-before: cannot read the time (want 2026-11-11T20:45:00Z); nothing done" if wait < 0
            else f"--not-before: {int(wait) + 1}s too early; nothing done")
        return
    newest = pc.newest_installed_version()   # restarts type /restart, which needs Anthropic's native install
    global RESTART_TO
    RESTART_TO = newest
    for v, answer, why in pc.versions_not_counted():   # G4.70: a name alone is not a version
        log(f"Claude Code {v}: its file is {answer} ({why}); not counted, no session is restarted toward it"
            + (f"; the newest counted is {newest}" if newest else ""))
    if not newest:   # npm, Homebrew, WinGet, mise, ...: everything else still runs (0.5.1 stopped here)
        log("no native Claude Code install (~/.local/share/claude/versions): no restarts this run; "
            "holds, reloads, the needs-you list and tuning still run")
    sessions, source = pc.live_sessions(use_cli=LIVE)   # G9.19: a dry run runs no `claude agents`; --live may ask it
    if not sessions and source == "not read":    # G6.35: not "none running"; nothing is decided from it
        why = pc.CLI_NOT_READ or DRY_NOT_READ
        log(f"{why}; nothing done")
        RUN.update(stopped=("unread", "No session is updated: the list of sessions could not be read", STATUS_STEP, why))
        leave_status([], None, "the list of sessions could not be read")
        return
    judge = judged_newest()          # G6.30 (row P138): behind is judged by what a new session starts
    # G6.61 (row P371): a terminal here on a newer one than that: whoever is behind still moves, "on the newest" is not said
    known = pc.newest_or_unknown(judge, sessions)
    RUN.update(sessions=sessions, judge=known)
    if sessions and not known:
        log(f"{pc.COULD_NOT_TELL}: no session is called on the newest this run"
            + (f"; those behind {judge} are moved all the same" if judge else ""))
    if not sessions:   # P227: said by how the list was read; some unread is never "none"
        log(("no running sessions found " + ("(claude agents --json listed none)" if source == "claude agents" else
                                              "(Claude Code's sessions folder holds no running session's record)")
             if not pc.UNREAD_PIDS else f"no running session could be read;{pc.unread_said(pc.UNREAD_PIDS)}") + "; exit")
        if trust_waits():   # G4.51: the only session may be the one at the question, and it is on no list
            try:
                trust_sweep(time.time(), set(panes().values()))
            except Exception as e:
                log(f"folder-trust records: skip: error {type(e).__name__}: {str(e)[:120]}")
        leave_status([], judge)
        return
    if LIVE:
        for d in ("state", "ok"):
            os.makedirs(os.path.join(BASE, d), exist_ok=True)
    try:
        tty_map, now = panes(), time.time()
    except (OSError, subprocess.SubprocessError) as e:
        # G4.43 (row P52): said by what happened, in one line instead of a traceback every run. Only a tmux that was
        # not found gets the PATH line; a server that did not answer, or answered an error, is said as that.
        said = tmux_said(e)
        RUN.update(stopped=("unread", "No session is updated: tmux could not be run or did not answer", STATUS_STEP, said or "tmux was not found"))
        if said is None:
            log(f"tmux was not found ({type(e).__name__}: {str(e)[:80]}); nothing done. Fleet mode needs tmux on "
                f"PATH: /pit-stop setup --fleet writes a timer with a PATH that has it")
            leave_status([], judge, "tmux could not be run")
        else:
            log(f"{said}; nothing restarted or typed this run")
            leave_status([], judge, said if not isinstance(e, OSError) else "tmux could not be run")
        return
    hmap = herdr_map(CFG, sessions, tty_map)   # tmux first (G4.36, G4.152, G4.154)
    herdr_found(sessions, hmap, now)
    hold = pc.read_hold(now)
    if hold is not None:   # G4.79: nothing restarted or typed while it is there; only a person or its tool removes it
        log(f"{pc.hold_said(hold)} (the file {pc.HOLD.replace(pc.HOME, '~', 1)}, "
            f"{'age not known' if hold['age'] is None else str(int(hold['age'] // 60)) + ' min old'}): "
            f"nothing restarted or typed this run")
        RUN.update(stopped=("stopped", "No session is updated: a hold file of a person or another tool stops it", STATUS_STEP, pc.hold_said(hold)))
        leave_status(sessions, known, panes=tty_map, herdr=hmap)
        if LIVE and ONLY is None and CFG.get("needs_you", True):
            try:
                import needs_you
                needs_you.refresh(sessions, known, time.time(), panes=tty_map,
                                  **({"herdr": hmap} if hmap else {}))
            except Exception as e:
                log(f"needs-you list: skip: error {type(e).__name__}: {str(e)[:120]}")
        return
    del REDRAW_STOP[:]
    BOX_SEEN.clear()
    BOX_CHANGED.clear()
    TARGETS[:] = [t for t in (tty_map.get(pid_tty(s.get("pid")) or "") for s in sessions) if t]
    try:   # G4.103: before any screen is read
        mend_redraws(set(tty_map.values()))
    except Exception as e:
        log(f"unfinished redraw: skip: error {type(e).__name__}: {str(e)[:120]}")
    try:   # G4.69: boxes marked after a stall last run are read again before anything is typed
        read_again(set(tty_map.values()) | set(hmap.values()), now)
    except Exception as e:
        log(f"second read after a stall: skip: error {type(e).__name__}: {str(e)[:120]}")
    counts = {"restart": 0, "compact": 0, "reload": 0}
    if ONLY is None and CFG.get("claude_updates") == "auto":
        try:   # first: a new Claude Code on disk now is one the restarts below can move sessions onto
            if update_claude_code(now):
                newest = pc.newest_installed_version() or newest
                RESTART_TO, judge = newest, judged_newest()
                known = pc.newest_or_unknown(judge, sessions)
        except Exception as e:
            log(f"Claude Code update: skip: error {type(e).__name__}: {str(e)[:120]}")
    if ONLY is None and CFG.get("plugin_updates") in ("pit-stop", "all"):
        try:   # before any restart: the restart that brings a session the newest Claude Code brings the newest plugins
            behind = sum(1 for s in sessions if judge and s.get("version") and pc.vkey(s["version"]) < pc.vkey(judge)
                         and allowed(s.get("name") or "", s.get("cwd") or "", CFG))
            update_plugins(now, behind)
        except Exception as e:
            log(f"plugin update: skip: error {type(e).__name__}: {str(e)[:120]}")
    info = None
    if CFG.get("reload_plugins"):
        try:
            info = plugin_info()
        except Exception as e:   # an odd installed_plugins.json must not stop the restarts
            log(f"reload rule: skip this run: cannot read the installed plugin ({type(e).__name__})")
    TYPED.clear()
    PLANNED.clear()
    try:
        trust_sweep(now, set(tty_map.values()))   # G4.51: such a session is not in the live list, so its pane is read from its record
    except Exception as e:
        log(f"folder-trust records: skip: error {type(e).__name__}: {str(e)[:120]}")
    global LIMIT_HOLD
    LIMIT_HOLD = limit_hold(now)
    if LIMIT_HOLD:
        log(f"{LIMIT_HOLD}: no session is restarted this run")
    START_HOLD.clear()
    if not_first_names()[1]:
        log(not_first_names()[1])
    held, since = start_hold(now), None          # SINCE: when a hold that has reached its end began
    if held and held["person"] and person_hold_over(held, sessions, tty_map, hmap):
        if LIVE:
            os.remove(start_hold_file())
        START_HOLD.update(test=True)
        log(f"the account screen in {held['name']} is answered or its session has ended: one session is tried first")
    elif held and held["ends"] > now:
        START_HOLD.update(said=start_hold_said(held), ends=held["ends"], name=held["name"], why=start_why(held))
        log(START_HOLD["said"])
    elif held:
        since = held["at"]
        START_HOLD.update(test=True)
        log(f"the hold on all restarts since {stamp_said(held['at'])} has reached its end: one session is tried first")
    LOGIN.clear()
    LOGIN.update(login_read(now, write=True))
    if LOGIN["said"]:
        log(LOGIN["said"])
    ask = ask_read(now, write=True) if not LOGIN["said"] else None
    if ask and ask[0]:
        LOGIN.update(said=ask[0], ends=ask[1], ask=True)
        log(ask[0])
    elif ask:
        START_HOLD.update(ask=True)
        if not START_HOLD.get("said"):
            since = max(since or 0, ask[1] - ASK_WAIT)
            START_HOLD.update(test=True)
            log("Claude Code has not asked this computer's login about its autocompact default for a day: one session is tried first")
    if since is not None and START_HOLD.get("test") and judge:
        clean = started_clean(sessions, judge, since, now, tty_map, hmap)
        if clean:
            log(f"{clean} was started again since the hold and shows no question: the hold on all restarts is over")
            if LIVE:
                if os.path.exists(start_hold_file()):
                    os.remove(start_hold_file())
                ask_clean()
            START_HOLD.clear()
    order = walk_order(sessions, now)
    AHEAD.clear()
    AHEAD.update(ahead_of(order, judge))
    try:
        say_server_empty(sessions, tty_map, hmap, now)
    except Exception as e:
        log(f"tmux server check: skip: error {type(e).__name__}: {str(e)[:120]}")
    try:
        say_left_alone(order, tty_map, hmap, judge, now)
    except Exception as e:
        log(f"sessions left alone: skip: error {type(e).__name__}: {str(e)[:120]}")
    for s in order:
        if TMUX_SILENT:   # G4.43 (row P52): no key or read after a tmux call that got no answer, in any pane
            log(f"tmux did not answer in {TMUX_LIMIT} s ({TMUX_SILENT[0]}): no other session is read or typed "
                f"into this run")
            break
        try:
            target = tty_map.get(pid_tty(s.get("pid")) or "") or hmap.get(s.get("sessionId") or "")
            if not target or not s["name"] or not s.get("version") or not s.get("sessionId"):
                continue
            if not allowed(s["name"], s.get("cwd") or "", CFG):
                continue
            # nothing to judge by: judged as current, so its idle compaction and re-arm notes still run, never a /restart
            handle(s, judge or s["version"], target, now, counts)
            maybe_reload(s, target, now, counts, info)
        except TmuxSilent:   # G4.92: a call not made after one with no answer; the line above the loop's next turn says it
            continue
        except Exception as e:  # one odd session (an unreadable transcript, a vanished pane) never stops the run
            log(f"{s.get('name') or '?'}: skip: error {type(e).__name__}: {str(e)[:120]}")
    if START_HOLD.get("test") and START_HOLD.get("passed") and not START_HOLD.get("could"):
        START_HOLD.update(said=nobody_first(len(START_HOLD["passed"])), why="names" if not_first_names()[0] is None else "nobody")
        log(START_HOLD["said"])
    leave_status(sessions, known, panes=tty_map, herdr=hmap)
    if LIVE and ONLY is None and CFG.get("needs_you", True):
        try:   # about once an hour: the short list of what needs a person (~/.claude/pit-stop/needs-you.md)
            import needs_you
            needs_you.refresh(sessions, known, time.time(), panes=tty_map,
                              **({"herdr": hmap} if hmap else {}))
        except Exception as e:
            log(f"needs-you list: skip: error {type(e).__name__}: {str(e)[:120]}")
    if LIVE and ONLY is None and CFG.get("fleet_tune", True) and pc.config().get("auto_tune") is True:
        try:
            start_tune(sessions, time.time())
        except Exception as e:
            log(f"tune: skip: error {type(e).__name__}: {str(e)[:120]}")


if __name__ == "__main__":
    main()

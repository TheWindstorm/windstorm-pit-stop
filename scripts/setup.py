#!/usr/bin/env python3
"""Pit Stop setup: one command to switch everything on.

  setup.py                    show the plan; change nothing
  setup.py --apply            do it
  setup.py --fleet [--apply]  also set up fleet mode (tmux): the launcher and
                              a timer that runs the pit stop every few minutes
  setup.py --undo             put back what --apply and --fleet changed (below)
  setup.py --undo --timer-is-off
                              the same, where the timer cannot be read at all and
                              you know that nothing runs it (your own word)
  setup.py --leave-out [NAME] leave one session out of fleet mode's restarts
                              (its name goes on deny_names in restart.json, backed
                              up first); no NAME: the session this runs in
  setup.py --leave-in [NAME]  take it back the same way
  setup.py --home-folder on|off
                              fleet mode, Linux and macOS: may Pit Stop answer
                              Yes to Claude Code's "trust this folder" question
                              for a session it has just restarted in your home
                              folder? off, as it is until you say so
Options:
  --no-auto-tune              leave tuning as it is (switches nothing off)
  --plugin-updates pit-stop|all|off
                              fleet mode: what the helper keeps up to date
                              before it restarts sessions (default pit-stop;
                              written only into a NEW restart.json)
  --claude-updates auto       fleet mode: let the helper run Claude Code's own
                              update at a quiet time (mise and Homebrew installs
                              cannot update themselves). With --apply it sets
                              "claude_updates" in restart.json (backed up first)
  --no-tune-now               do not tune the folders of the running sessions now
  --no-self-update            leave Claude Code's auto-update for Pit Stop's
                              marketplace as it is
  --interval MIN              minutes between fleet runs (default 5)
  --crontab-has-no-pit-stop-line
                              fleet mode: you ran crontab -l and it shows no
                              Pit Stop line (setup asks for this only when it
                              could not read your crontab's answer itself)
  --days N                    days of history to read when tuning (default 14)
  --budget economy|balanced|roomy
                              how hard tuning holds down usage (kept in
                              config.json; default balanced). economy: every
                              window at most 400K, a heavy folder 300K, none
                              raised. balanced: only heavy folders are capped.
                              roomy: tune for memory only.

What --apply does:
  1. Tuning ON ("auto_tune": true in ~/.claude/pit-stop/config.json):
     each folder's two compaction points are re-fitted to its own history once
     a day, one step at a time, in the background; each step is measured
     before the next, and a lowering that cost context is undone.
  2. Tunes the folder of every running session now (and the current folder).
     Settings files are backed up first; only Pit Stop's two keys change.
  3. Switches on Claude Code's own auto-update for the marketplace Pit Stop
     came from ("autoUpdate": true on its entry under extraKnownMarketplaces in
     ~/.claude/settings.json; backed up first). Claude Code leaves it off for
     marketplaces other than Anthropic's, so without this an install stays on
     the release it was installed with (one machine sat on 0.1.4 for days).
With --fleet it also:
  4. Copies the launcher to ~/.claude/pit-stop/bin/pit-stop-restart, so the
     timer keeps working across plugin updates.
  5. Writes ~/.claude/pit-stop/restart.json ONLY if there is none (it finds
     which tmux server holds your sessions, and sets plugin_updates: the
     helper then brings this plugin, or all plugins, up to date with Claude
     Code's own commands before it restarts anyone, so one restart brings the
     newest Claude Code and the newest plugins). An existing file is never
     changed, except by --claude-updates auto, by that one key.
  6. Installs a timer (systemd user timer on Linux, launchd on macOS) that
     runs the launcher with --live. If something already schedules
     restart_at_break.py, it changes nothing and prints the one line to edit.
Every run also removes group and other write from what Pit Stop wrote, if an
earlier setup under an open umask (000) left it open, and names any folder on
the way that it cannot tell it made.
Nothing here needs sudo. --apply keeps what it found before each change in
~/.claude/pit-stop/setup-undo.json.

What --undo does (each step is listed as it goes):
  1. Stops and removes the timer it installed, and the launcher. Where systemd or
     launchd gives no answer about it, nothing is removed unless you give your own
     word that it is off (--timer-is-off); what was read always wins over the word.
  2. Removes the restart.json it wrote, if nobody has changed it since and nothing else still runs
     the helper (then it is kept, named, as the launcher is).
  3. Puts "auto_tune" (and "budget") in config.json back as they were.
  4. Puts the marketplace entry in ~/.claude/settings.json back as it was
     (backed up first). After a setup from before 0.6.2, which kept no record,
     the entry is read from the newest settings.json backup that has it off.
  5. Puts back the two compaction points of each folder setup tuned
     (backed up first; daily tuning's later moves are named, not undone).
A value you changed after setup is yours: it is left as it is, and named.
It leaves the history files (logs, tune history, checkup pages, backups) in
place and names them; delete ~/.claude/pit-stop to remove them too.
"""
import sys
if sys.version_info < (3, 9):   # row P66: the floor, read before anything else; the file parses on 3.6
    sys.exit("Pit Stop: this Python is %d.%d.%d, and Pit Stop needs 3.9 or newer; it did nothing." % sys.version_info[:3])
import hashlib
import argparse
import json
import glob
import os
import re
import shlex
import shutil
import unicodedata
import subprocess
import time
sys.dont_write_bytecode = True   # rule 23: no __pycache__ beside the plugin's code (G12.9)
os.umask(os.umask(0) | 0o022)   # rule 28: nothing we make has group or other write (G12.12)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pitstop_common as pc  # noqa: E402
import optimize as op  # noqa: E402

BIN = os.path.join(pc.STATE_DIR, "bin", "pit-stop-restart")
UNIT_DIR = os.path.join(pc.HOME, ".config", "systemd", "user")
PLIST = os.path.join(pc.HOME, "Library", "LaunchAgents", "ai.thewindstorm.pit-stop-restart.plist")
UNDO = os.path.join(pc.STATE_DIR, "setup-undo.json")

# What marks a timer file or the launcher as Pit Stop's when the ledger has no record of it (a setup before 0.6.2).
MARKS = ("Description=Windstorm Pit Stop", "<string>ai.thewindstorm.pit-stop-restart</string>",
         '"""Pit Stop launcher: one fixed path for timers')

# G2.44 (row P184): setup's plan and the README say this word for word
TAKE_BACK_SAID = ("In a folder Pit Stop tunes, its window wins over your /autocompact choice. To take yours back in one folder: "
                  "first add that folder to deny_paths in ~/.claude/pit-stop/restart.json (daily tuning then writes nothing "
                  "there, and fleet mode types nothing into its sessions), then remove CLAUDE_CODE_AUTO_COMPACT_WINDOW and "
                  "CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS from that folder's .claude/settings.local.json. /pit-stop setup "
                  "--undo puts daily tuning back as it was before setup (off by default), unless you changed it since, and "
                  "puts back only the folders setup itself tuned. --no-auto-tune leaves tuning as it is.")


def on_mac():
    """macOS, read from sys.platform. Never Python's platform module: on Windows, under a ComSpec the person set to a
    bare name, platform.system() starts a cmd.exe from the current folder (G6.46)."""
    return sys.platform == "darwin"


def ours(path, ledger=None):
    """True when PATH is a file setup wrote: its sha256 is the one the ledger recorded for it, or (no record)
    it carries Pit Stop's own mark. A file of the same name with other content is not ours (rule 23, G12.11)."""
    if not os.path.isfile(path):
        return False
    rec = (pc.read_json(ledger or UNDO, {}) or {}).get("files")
    want = (rec.get(path) or {}).get("set") if isinstance(rec, dict) and isinstance(rec.get(path), dict) else None
    if want:
        return sha(path) == want
    try:
        with open(path, errors="replace") as f:
            head = f.read(4096)
    except OSError:
        return False
    return any(m in head for m in MARKS)


def keep_record(path):
    """Record in the ledger the sha256 of a file setup just wrote, so --undo removes it only while unchanged."""
    wrote(UNDO, "files", sha(path), sub=path)


LEFT_SAYS = {   # rule 6: three answers, never "could not be read" told as read
    "launcher": "it runs Pit Stop's launcher, which runs nothing until Pit Stop is installed again",
    "direct": "it names a version folder directly, not Pit Stop's launcher; what it runs is not checked here",
    "neither": "read now, it names neither Pit Stop's launcher nor its helper",
    "unread": "it could not be read here; what it runs is not known",
}


def what_it_runs(h, run_cmd=None):
    """For a timer file or "crontab" that already_scheduled() named: "launcher", "direct", "neither" or "unread"."""
    if h == "crontab":
        r = (run_cmd or run)(["crontab", "-l"], 10)
        if not r or r.returncode != 0:
            return "unread"
        text = r.stdout or ""
    else:
        try:
            with open(h, errors="replace") as f:
                text = f.read()
        except OSError:
            return "unread"
    lines = [ln for ln in text.splitlines() if "restart_at_break.py" in ln or "pit-stop-restart" in ln]
    if any("restart_at_break.py" in ln for ln in lines):
        return "direct"
    return "launcher" if lines else "neither"


def already_that_command(h, run_cmd=None):
    """G12.44 (row P68): whether the schedule H already runs helper_command('--live'): "same", "differs" or "unread"."""
    want = [sys.executable, "-I", BIN, "--live"]
    try:
        if h == "crontab":
            r = (run_cmd or (lambda c, t: run(c, t, env=c_locale())))(["crontab", "-l"], 10)
            if not r or r.returncode != 0:
                return "unread"
            lines = [ln for ln in r.stdout.splitlines() if not ln.lstrip().startswith("#")
                     and ("restart_at_break.py" in ln or "pit-stop-restart" in ln)]
            got = [shlex.split(ln.split(None, 5)[5]) if len(ln.split(None, 5)) == 6 else None for ln in lines]
        elif h.endswith(".plist"):
            import plistlib
            with open(h, "rb") as f:
                got = [plistlib.load(f).get("ProgramArguments")]
        else:
            with open(h, errors="surrogateescape") as f:
                got = [unit_line_words(ln[len("ExecStart="):]) for ln in f.read().splitlines()
                       if ln.startswith("ExecStart=")]
    except OSError:
        return "unread"
    except Exception:      # a line no shell splits, a plist that does not parse: its command is not known
        return "unread"
    return "same" if got and all(g == want for g in got) else "differs"


def missing_chain(path):
    """The folders that do not exist yet on the way to PATH (PATH included), deepest first."""
    out, d = [], os.path.abspath(path)
    while not os.path.lexists(d) and os.path.dirname(d) != d:
        out.append(d)
        d = os.path.dirname(d)
    return out


def note_made(dirs, ledger=None):
    """Record in the ledger each folder setup is about to make (it did not exist), so --undo removes it, with
    rmdir only, when it is empty again (rule 23: by the record only; G12.17)."""
    ledger = ledger or UNDO
    if not dirs:
        return
    d = pc.read_json(ledger, {}) if os.path.exists(ledger) else {}
    d = d if isinstance(d, dict) else {}
    made = d.get("made_dirs") if isinstance(d.get("made_dirs"), list) else []
    made += [x for x in dirs if x not in made]
    d["made_dirs"] = made
    os.makedirs(os.path.dirname(ledger), exist_ok=True)
    pc.write_json_atomic(ledger, d, 0o600)


def note(ledger, key, value, sub=None):
    """Keep in LEDGER what was there before setup's first change of KEY (or of KEY's SUB): a later
    --apply never overwrites it, so --undo goes back to before the first setup. No LEDGER: no record."""
    if not ledger:
        return
    d = pc.read_json(ledger, {})
    d = d if isinstance(d, dict) else {}
    if sub is None:
        d.setdefault(key, value)
    else:
        box = d.get(key) if isinstance(d.get(key), dict) else {}
        box.setdefault(sub, value)
        d[key] = box
    os.makedirs(os.path.dirname(ledger), exist_ok=True)
    pc.write_json_atomic(ledger, d, 0o600)


def wrote(ledger, key, value, sub=None):
    """Keep in LEDGER what setup's newest change of KEY (or KEY's SUB) wrote: --undo puts a value back only
    while it is still this one, so a value the person changed since is theirs and stays."""
    if not ledger:
        return
    d = pc.read_json(ledger, {})
    d = d if isinstance(d, dict) else {}
    box = d.get(key) if isinstance(d.get(key), dict) else {}
    if sub is None:
        box["set"] = value
    else:
        inner = box.get(sub) if isinstance(box.get(sub), dict) else {}
        inner["set"] = value
        box[sub] = inner
    d[key] = box
    os.makedirs(os.path.dirname(ledger), exist_ok=True)
    pc.write_json_atomic(ledger, d, 0o600)


def sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


TIMED_OUT = []   # G4.43 (row P52): commands run() gave up on at their time limit (cleared by whoever reads it)


def run(cmd, timeout=30, env=None):
    try:
        return subprocess.run(pc.by_full_path(cmd), capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        TIMED_OUT.append((cmd, timeout))
        return None
    except Exception:
        return None


def c_locale():
    """The environment for a program whose words are read (rule 30, ONE LANGUAGE): LC_ALL=C.UTF-8 and no LANGUAGE,
    so the text is the program's own and not a translation ("no crontab for" is read in cron's own words). Never
    plain "C" (rule 30 (3)). On a Mac the call is not moved: macOS 13 has no C.UTF-8 and falls to plain C (ASCII)
    without a word, so there the person's own environment is used and the exit code decides first."""
    env = dict(os.environ)
    if on_mac():
        return env
    env.pop("LANGUAGE", None)
    env["LC_ALL"] = "C.UTF-8"
    return env


def is_wsl():
    try:
        with open("/proc/version") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


TMUX_UNASKED = []   # G12.37 (row P51): [(server name, its answer)] for each server tmux_servers() could not ask


def tmux_unasked_said(r):
    """G12.37: None when a tmux server is simply not running (tmux's own words: "no server running on", or a socket
    left behind by a server that ended: "Connection refused" / "No such file or directory"); otherwise what it
    answered, for a server that is there but could not be asked."""
    if r is None:
        return "gave no answer"
    err = (r.stderr or "").strip()
    if "no server running on" in err or "Connection refused" in err or "No such file or directory" in err:
        return None
    first = (err.splitlines() or [""])[0][:160]
    return f"answered exit {r.returncode}" + (f": \"{first}\"" if first else "")


def tmux_servers():
    """{socket name or None: set of pane ttys} for every tmux server of this user that answered; each server that
    is there but did not answer goes into TMUX_UNASKED (G12.37)."""
    out = {}
    del TMUX_UNASKED[:]
    names = [None]
    for d in glob.glob(os.path.join(os.environ.get("TMUX_TMPDIR") or "/tmp", f"tmux-{os.getuid()}", "*")):   # where tmux looks
        n = os.path.basename(d)
        if n != "default" and n not in names:
            names.append(n)
    # G12.78 (row P210): plain tmux inside a tmux session reaches the server named in $TMUX, not the default one,
    # so the default server is asked with $TMUX taken away, as the timer (outside tmux) will reach it
    outside = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
    for n in names:
        del TIMED_OUT[:]
        r = run(["tmux"] + (["-L", n] if n else []) + ["list-panes", "-a", "-F", "#{pane_tty}"], 15,
                env=None if n else outside)
        if r and r.returncode == 0:
            out[n] = set(r.stdout.split())
        elif r is None and TIMED_OUT:   # G4.43 (row P52): said by what happened
            TMUX_UNASKED.append((n, f"did not answer in {TIMED_OUT[-1][1]} s"))
        elif tmux_unasked_said(r):
            TMUX_UNASKED.append((n, tmux_unasked_said(r)))
    return out


def server_of(servers, ttys):
    """G12.78 (row P210): (the server holding the running sessions, the names of every server holding one). The
    first is None when no server or more than one holds them; read from the sessions' own terminals."""
    holding = [n for n in servers if servers[n] & ttys]
    return (holding[0] if len(holding) == 1 else None), holding


def session_tty(pid):
    try:
        return os.readlink(f"/proc/{pid}/fd/0")
    except OSError:
        r = run(["ps", "-o", "tty=", "-p", str(pid)], 10)
        t = r.stdout.strip() if r else ""
        return f"/dev/{t}" if t and t != "??" else None


def herdr_word():
    """G12.96 (row P368): what a restart.json says for "herdr": true where the timer's helper finds herdr by itself,
    else the program's full path; None when there is no herdr here."""
    import restart_at_break as rab
    b = rab.herdr_bin({"herdr": True})
    if not b:
        return None
    places = [os.path.expanduser(d) for d in rab.HERDR_PLACES]
    return True if os.path.dirname(b) in timer_path().split(":") + places else b


def herdr_sessions(sessions, ttys, word, by_itself=False):
    """G12.96 (row P368): {session id: Herdr pane} for the running sessions with no tmux pane (TTYS: the terminals of
    tmux panes), asked as the helper asks it (BY_ITSELF: with no "herdr" in restart.json, G4.154). Reads only."""
    import restart_at_break as rab
    ids = {s.get("sessionId") for s in sessions if session_tty(s.get("pid")) not in ttys}
    if not word or not ids:
        return {}
    found = rab.herdr_by_process(rab.herdr_targets({"herdr": None if by_itself else word}), sessions, dict.fromkeys(ttys, "tmux"))
    return {k: v for k, v in found.items() if k in ids}


def herdr_answered():
    import restart_at_break as rab
    return rab.HERDR_BIN is not None      # set by herdr_targets() only for a list that was read


def reach(sessions, cfg, held, all_ttys, in_herdr):
    """G12.97 (row P369): (how many of SESSIONS the helper can restart, [(name, why not)]). CFG: restart.json as it is or
    will be; HELD: the terminals of the tmux server it names; ALL_TTYS: of every tmux server read; IN_HERDR: Herdr's
    panes, whether or not CFG switches Herdr on."""
    import restart_at_break as rab
    cfg, out = dict(rab._DEFAULTS, **(cfg or {})), []
    for s in sessions:
        tty, kind = session_tty(s.get("pid")), pc.running_build(s.get("pid"))
        if not s.get("name"):
            why = "it has no name"
        elif not rab.allowed(s["name"], s.get("cwd") or "", cfg):
            why = "restart.json leaves it out"
        elif tty not in held and s.get("sessionId") not in in_herdr:
            why = (f"it runs in another tmux server than the one the helper reads ({cfg.get('tmux_socket') or 'default'})"
                   if tty in all_ttys else "it runs in no tmux pane and no Herdr pane")
        elif tty not in held and not (cfg.get("herdr") or cfg.get("herdr") is None):
            why = 'it runs in a Herdr pane, and restart.json keeps Pit Stop out of Herdr ("herdr": false)'
        elif tty not in held and cfg.get("herdr") is None and isinstance(herdr_word(), str):
            why = "it runs in a Herdr pane, and the helper does not find herdr by itself (the line to add is above)"
        elif kind[0] != "native":
            why = pc.build_said(*kind)
        else:
            continue
        out.append((s.get("name") or "(no name)", why))
    return len(sessions) - len(out), out


def reach_lines(reached, total, missed):
    return [f"   reaches {reached} of {total} running session(s)" + (":" if missed else "")] + [
        f"     not reached: {n}: {why}" for n, why in missed]


LAUNCHD_LABEL = "ai.thewindstorm.pit-stop-restart"


def enabled_word(r, unit):
    """G12.77 (row P208): what `systemctl --user is-enabled UNIT` answered, as (word, exit code, its words to say),
    or None where it gave no answer. systemd 253 and later say a unit they do not know as "not-found" exit 4. systemd
    252 and earlier print nothing on stdout, "Failed to get unit file state for UNIT: No such file or directory" on
    stderr, exit 1 (systemd 249, seen 2026-12-11 on a stock Ubuntu 22.04 guest, C locale): the same answer, read as
    "not-found" with its own exit and words. Only that whole line, for this unit, counts: a user bus that cannot be
    reached prints nothing on stdout too ("Failed to connect to bus: ..." with any errno, "No such file or directory"
    among them), and that is no answer."""
    if not r:
        return None
    word = (r.stdout or "").strip()
    if word:
        return word, r.returncode, word
    err = (r.stderr or "").strip()
    if r.returncode == 1 and err == f"Failed to get unit file state for {unit}: No such file or directory":
        return "not-found", 1, 'not found ("No such file or directory")'
    return None


def timer_state(unit="pit-stop-restart.timer", run_cmd=None):
    """Rule 24, A SETTING SAYS WHAT WAS ASKED FOR, NOT WHAT IS THERE: whether the timer runs and comes back, read now
    from the thing itself, rule 6's answers: ("running" | "not-enabled" | "stopped" | "unknown" | "unread", what was read).
    systemd 255 (255.4-1ubuntu8.19), each seen 2026-11-24 on a timer of our own: `is-active` prints "active" exit 0,
    "inactive" exit 3 for a stopped timer systemd knows, "inactive" exit 4 for one it does not know; `is-enabled`
    prints "enabled" exit 0, "disabled" exit 1, "not-found" exit 4; with no user bus both print nothing on stdout and
    "Failed to connect to bus: No medium found" on stderr, exit 1. Any other word is not one we have seen: unread.
    launchd (`launchctl print gui/<uid>/<label>`, seen by a lane, family rule 24): exit 0 is loaded, and the job's file
    in ~/Library/LaunchAgents loads it again at login (`launchctl disable` is not read); exit 113 with "Bad request." is
    a job not loaded where the account is logged in at the screen (macOS 27.2.1, seen by us 2026-11-24 on a clean test account on a Mac:
    stderr "Bad request." then 'Could not find service "<label>" in domain for user gui: <uid>', stdout empty): stopped;
    exit 125 with "Domain does not support specified action" is an account NOT logged in at the screen (ssh only,
    macOS 13.7.8, seen by us on a test account, the domain itself answers the same): there is no place to ask,
    so not checked ("no-screen-login"), never "not loaded". Any other answer is not one we have seen: unread."""
    run_cmd = run_cmd or (lambda c, t: run(c, t, env=c_locale()))

    def answer(r, what):
        first = ((r.stderr or r.stdout or "").strip().splitlines() or [""])[0][:160] if r else ""
        return (f"{what} answered exit {r.returncode}" + (f": \"{first}\"" if first else "")) if r else f"{what} gave no answer"
    if on_mac():
        r = run_cmd(["launchctl", "print", f"gui/{os.getuid()}/{unit}"], 15)
        err = (r.stderr or "").strip() if r else ""
        first = (err.splitlines() or [""])[0].strip()     # macOS 27.2.1 adds a 2nd line: Could not find service "..."
        if r and r.returncode == 0 and os.path.isfile(PLIST):
            return "running", f"{unit} is loaded, and its file {PLIST.replace(pc.HOME, '~')} loads it again at login"
        if r and r.returncode == 113 and first == "Bad request." and os.path.isfile(PLIST):
            return "stopped", f"{unit} is not loaded (launchctl print answered exit 113: \"Bad request.\")"
        if r and r.returncode == 125 and "Domain does not support specified action" in err:
            return "no-screen-login", (f"this account is not logged in at this Mac's screen, so launchd has no place to "
                                       f"ask about {unit} (launchctl print answered exit 125)")
        return "unread", answer(r, "launchctl print")
    r1 = run_cmd(["systemctl", "--user", "is-active", unit], 15)
    act = (r1.stdout or "").strip() if r1 else ""
    if act not in ("active", "inactive", "failed"):
        return "unread", answer(r1, "systemctl --user is-active")
    r2 = run_cmd(["systemctl", "--user", "is-enabled", unit], 15)
    got = enabled_word(r2, unit)                     # G12.77: systemd 252's "no such unit" is "not-found" too
    en = got[0] if got else ""
    if en == "not-found" or (act == "inactive" and r1.returncode == 4):
        return "unknown", (f"systemd does not know {unit} (is-active: {act}, exit {r1.returncode}; is-enabled: "
                           f"{(got[2] + ('' if got[2] == got[0] else f', exit {got[1]}')) if got else 'not read'})")
    if en not in ("enabled", "disabled"):
        return "unread", answer(r2, "systemctl --user is-enabled")
    if act == "active" and en == "enabled":
        return "running", f"{unit} is active and enabled"
    if act == "active":
        return "not-enabled", f"{unit} is active but disabled: it runs now and will not start again after a restart"
    return "stopped", f"{unit} is {act} ({en})"


def fleet_stop_line(st, unit, wrote_now, darwin, step=None, take_off=None):
    """Family rule 7: the one line, with the one next step, for a timer read as not running (timer_state's answers),
    or whose service's command was read back as not the launcher or could not be read (G12.49; STEP is its step).
    TAKE_OFF (G12.52): setup's own unit where another schedule is found: that step replaces every step that would
    write, start or enable setup's own timer (a second schedule); a look step stays."""
    if st == "differs":
        return (f"   Fleet mode is NOT set up: the timer runs, but its service does not start the launcher (the line "
                f"above). {take_off if take_off and step == rewrite_step() else step}")
    if st == "cmd-unread":
        return (f"   Fleet mode: asked for, not checked: the timer runs, but the command its service holds could not be "
                f"read (the line above), so it is not said to be set up. {step}")
    if st == "not-enabled":
        return (f"   Fleet mode is NOT set up to last: {unit} runs now but will not start again after a restart. "
                + (take_off or f"Enable it with: systemctl --user enable {unit}"))
    if st == "stopped" and take_off:
        return f"   Fleet mode is NOT running: {unit} is {'written but ' if wrote_now else ''}stopped. {take_off}"
    if st == "unknown" and unit == "pit-stop-restart.timer" and not darwin and take_off:
        return f"   Fleet mode is NOT running: its file is written but systemd does not know {unit}. {take_off}"
    if st == "stopped":
        return (f"   Fleet mode is NOT running: {unit} is {'written but ' if wrote_now else ''}stopped. Start it with: "
                + (f"launchctl bootstrap gui/{os.getuid()} {shlex.quote(PLIST)}" if darwin else
                   ("systemctl --user daemon-reload && " if wrote_now else "") + f"systemctl --user enable --now {unit}"))
    if st == "unknown" and unit == "pit-stop-restart.timer" and not darwin:
        return (f"   Fleet mode is NOT running: its file is written but systemd does not know {unit}. Start it with: "
                f"systemctl --user daemon-reload && systemctl --user enable --now {unit}")
    if st == "no-screen-login":
        try:
            import pwd
            me = pwd.getpwuid(os.getuid()).pw_name
        except Exception:
            me = "this user"
        return (f"   Fleet mode: asked for, not checked: launchd answers only where {me} is logged in at this Mac's "
                f"screen. Log in at this Mac's screen as {me}, then run this setup again.")
    if unit and st in ("unread", "unknown"):
        return ("   Fleet mode: asked for, not checked: whether the timer runs could not be read here. Run "
                + (f"launchctl print gui/{os.getuid()}/{unit}" if darwin else f"systemctl --user is-active {unit}")
                + " yourself: if it says the timer is active (or loaded), the timer runs.")
    return "   Fleet mode: asked for, not checked (see the line above)."


def schedule_read(run_cmd=None, cron_none_said=False):
    """(hits, unread, said): the timers or cron lines that already run restart_at_break.py or the launcher; the
    places that could not be read, so what they run is not known (rule 6: never taken for "none there"); and for
    the crontab, what `crontab -l` answered when it was not read (its exit code and the first line it wrote on
    stderr; never anything of the crontab itself).
    `crontab -l` runs in the C locale. Exit 0 is read; "no crontab for <user>" (cron 3.0pl1-184ubuntu2's own text)
    is none; no crontab program is none; anything else is unread, unless the person said, by running setup with
    --crontab-has-no-pit-stop-line, that their crontab has no Pit Stop line (a line READ here still wins)."""
    hits, unread, said = [], [], ""
    units = [] if on_mac() else glob.glob(os.path.join(UNIT_DIR, "*.service"))   # G12.76
    for f in units + glob.glob(os.path.join(pc.HOME, "Library", "LaunchAgents", "*.plist")):
        try:
            with open(f, errors="replace") as fh:
                t = fh.read()
        except OSError:
            unread.append(f)
            continue
        if "restart_at_break.py" in t or "pit-stop-restart" in t:
            hits.append(f)
    if pc.on_path("crontab"):
        r = (run_cmd or (lambda c, t: run(c, t, env=c_locale())))(["crontab", "-l"], 10)
        if r and r.returncode == 0:
            if "restart_at_break.py" in r.stdout or "pit-stop-restart" in r.stdout:
                hits.append("crontab")
        elif not (r and "no crontab for" in (r.stderr or "")) and not cron_none_said:
            unread.append("crontab")
            first, bent = one_line(((r.stderr or "").strip().splitlines() or [""])[0][:160] if r else "")
            said = (f"crontab -l answered exit {r.returncode}" + (f": \"{first}\"" if first else ", with no words")
                    + (" (a character shown as \\x and its code)" if bent else "")
                    if r else "crontab -l gave no answer in 10 s")
    return hits, unread, said


def one_line(text):
    """(shown, changed) for a value Pit Stop did not write (rule 31 (vi)): every character a line breaks on or a
    terminal acts on (unicodedata class Cc: C0, DEL, C1; and U+2028, U+2029) is shown as \\x and its code
    (\\xNN, or \\uNNNN above 0xff), so the value cannot make a line of its own or move the screen. A name whose
    bytes are not UTF-8 reaches Python as class Cs (surrogateescape): each such byte is shown as \\xNN too, so it
    can neither go out raw nor stop the print."""
    out, changed = [], False
    for c in text:
        if unicodedata.category(c) == "Cs":
            out.append(f"\\x{ord(c) - 0xdc00:02x}" if 0xdc80 <= ord(c) <= 0xdcff else f"\\u{ord(c):04x}")
            changed = True
        elif unicodedata.category(c) == "Cc" or c in "\u2028\u2029":
            out.append(f"\\x{ord(c):02x}" if ord(c) < 0x100 else f"\\u{ord(c):04x}")
            changed = True
        else:
            out.append(c)
    return "".join(out), changed


def foreign(line):
    """LINE, which holds a value Pit Stop did not write, made safe by one_line, with what was changed said."""
    shown, bent = one_line(line)
    return shown + (" (a character shown as \\x and its code)" if bent else "")


def mac_systemd_files():
    """G12.76 (row P196): on a Mac, the systemd unit files under ~/.config/systemd/user (carried over from Linux, say).
    macOS does not run them, so they are named, never read as what runs the helper; elsewhere, none."""
    if not on_mac():
        return []
    return sorted(glob.glob(os.path.join(UNIT_DIR, "*.service")) + glob.glob(os.path.join(UNIT_DIR, "*.timer")))


def already_scheduled():
    """Paths of timers or cron lines that already run restart_at_break.py or the launcher."""
    return schedule_read(cron_none_said=True)[0]


def timer_path():
    dirs = [os.path.dirname(p) for p in (pc.on_path("tmux"), pc.on_path("claude")) if p]
    out = []
    for d in dirs + ["/usr/local/bin", "/usr/bin", "/bin"]:
        if d not in out:
            out.append(d)
    return ":".join(out)


def cannot_be_seen(c):
    """A character no timer file can hold whole (G12.48): a line break or one a reader cannot see (Unicode classes
    Cc, Cf, Cs, Co, Cn, Zl, Zp, and every space but the plain one)."""
    cat = unicodedata.category(c)
    return cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") or (cat == "Zs" and c != " ")


PROGRAM_PATH_STOPS = (('"', "a double quote"), ("'", "an apostrophe"), ("\\", "a backslash"),
                      ("${", "a dollar sign followed by an opening brace"))


def timer_value_stop(py, darwin):
    """G12.48: the one line that refuses, before setup's first write, a value the timer file cannot hold whole; None
    when every value can be held. The values: the Python program's path, the launcher's path, the timer's PATH.
    In a systemd unit the program's own path (the first word of the start line) has no escaped form, so a quote,
    an apostrophe, a backslash or "${" there is refused too."""
    for name, value in (("the Python program's path", py), ("the launcher's path", BIN), ("the timer's PATH", timer_path())):
        for c in value:
            if cannot_be_seen(c):
                what = "a line break" if c in "\n\r  " else "a character that cannot be seen"
                return (f"fleet mode not set up: {name} holds {what} ({one_line(c)[0] if one_line(c)[1] else f'U+{ord(c):04X}'}), "
                        f"which a timer file cannot hold whole, so nothing was made. Setup runs as it is without --fleet.")
    if not darwin:
        for ch, says in PROGRAM_PATH_STOPS:
            if ch in py:
                return (f"fleet mode not set up: the Python program's path holds {says}, which systemd cannot take in the "
                        f"first word of a service's start line, so nothing was made. Setup runs as it is without --fleet; "
                        f"for fleet mode, run it with a Python whose path holds no double quote, apostrophe, backslash "
                        f"or \"${{\".")
    return None


def unit_word(value, first=False):
    """VALUE as one word of a systemd start line (G12.48): in double quotes, every % doubled (a specifier), and,
    past the first word, every backslash and double quote escaped and every $ doubled (systemd's variables). The
    first word, the program, is never expanded; what it cannot hold is refused first (timer_value_stop)."""
    value = value.replace("%", "%%")
    if not first:
        value = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "$$")
    return f'"{value}"'


def unit_env(name, value):
    """One Environment= assignment held whole (G12.48): in double quotes, backslashes and double quotes escaped,
    every % doubled; systemd does not expand $ there."""
    return '"' + f"{name}={value}".replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def xml_text(value):
    """VALUE escaped for a launch agent's <string> (G12.48)."""
    from xml.sax.saxutils import escape
    return escape(value, {'"': "&quot;", "'": "&apos;"})


def helper_command(*extra):
    """The helper's command as a person runs it: each path one shell word (G12.48)."""
    return " ".join([shlex.quote(sys.executable), "-I", shlex.quote(BIN), *extra])


RUN_BOUND = 960   # rule 30: a run's longest road by the helper's own limits: Claude Code's update (600 s), then
                  # plugin updates (300 s in all), and 60 s for the rest; launchd itself sets a job no time limit
WAIT_STEP = 5


def setup_again():
    """This setup's own command line, whole, as it was run (rule 30: the one next step is the tool's own command),
    quoted for a shell."""
    import shlex
    argv = getattr(sys, "orig_argv", None) or ([sys.executable] + (["-I"] if sys.flags.isolated else []) + sys.argv)
    return " ".join(shlex.quote(a) for a in argv)


def job_state(job):
    """launchd's own word for JOB's run, from the job's state line in `launchctl print` (one tab in; the lines two
    tabs in belong to its parts): 'not running', 'running' (any other word), or None when it could not be read."""
    p = run(["launchctl", "print", job], 15, env=c_locale())     # its words are read: C (rule 30, ONE LANGUAGE)
    if not p or p.returncode != 0:
        return None
    for line in (p.stdout or "").splitlines():
        if line.startswith("\tstate = "):
            return "not running" if line.split("=", 1)[1].strip() == "not running" else "running"
    return None


def run_has_ended(job, bound=RUN_BOUND):
    """Rule 30 (ii): a bootout ends a job's run wherever it is (mid Claude Code update, mid plugin update, mid
    typing into a pane), so nothing is taken off while launchd reads the job as in a run. Waits up to BOUND
    seconds, a line a minute. 'ended', or the words for why not."""
    waited = 0
    try:
        while True:
            st = job_state(job)
            if st == "not running":
                return "ended"
            if st is None:
                return "state could not be read"
            if waited >= bound:
                return f"is still in a run after {bound} s"
            time.sleep(WAIT_STEP)
            waited += WAIT_STEP
            if waited % 60 == 0:
                print(f"    launchd's job is in a run; waiting for it to end ({waited} s of at most {bound} s; "
                      f"nothing is taken off while it waits; you can leave with Ctrl-C)", flush=True)
    except KeyboardInterrupt:
        return "was still in a run when you left"


RUN_FAILED = ("exit-code", "timeout", "signal", "core-dump", "watchdog", "start-limit-hit", "oom-kill", "protocol",
              "resources")      # systemd's own words for a service's Result that are a failed run (systemd.exec)


def last_run(run_cmd=None):
    """G4.48: how the last run of the timer or launch agent setup wrote ended, read from systemd or launchd now:
    None (no such file of setup's here), "ok", "never" (no run of it on record), "failed", "in-run" (one runs now: how
    the one before it ended is not there to read), or "unread" (no answer, or one not known here: never a good run)."""
    run_cmd = run_cmd or (lambda c, t: run(c, t, env=c_locale()))
    if on_mac():
        if not (os.path.exists(PLIST) and ours(PLIST)):
            return None
        r = run_cmd(["launchctl", "print", f"gui/{os.getuid()}/{LAUNCHD_LABEL}"], 15)
        if not r or r.returncode != 0:
            return "unread"
        top = dict(x[1:].split(" = ", 1) for x in (r.stdout or "").splitlines() if x[:1] == "\t" and " = " in x)
        # one tab in: the job's own lines (a part's line, two tabs in, has a tab before its name here)
        if top.get("state") is None:
            return "unread"
        if top["state"].strip() != "not running":
            return "in-run"
        if "last terminating signal" in top:
            return "failed"
        code = top.get("last exit code", "").strip()
        if code == "(never exited)":
            return "never"
        num = code.split(":")[0].strip()        # a number, or a number, a colon and its name
        return "unread" if not num.lstrip("-").isdigit() else "ok" if int(num) == 0 else "failed"
    if not any(os.path.exists(f) and ours(f) for f in (os.path.join(UNIT_DIR, SERVICE),
                                                       os.path.join(UNIT_DIR, "pit-stop-restart.timer"))):
        return None
    r = run_cmd(["systemctl", "--user", "show", "--property=LoadState,ActiveState,Result,ExecMainExitTimestampMonotonic",
                 SERVICE], 15)
    got = dict(x.split("=", 1) for x in (r.stdout or "").splitlines() if "=" in x) if r and r.returncode == 0 else {}
    active, result = got.get("ActiveState"), got.get("Result")
    if got.get("LoadState") != "loaded":
        return "unread"
    if active in ("active", "activating", "reloading", "deactivating"):
        return "in-run"
    if active == "failed" or result in RUN_FAILED:
        return "failed"
    if active != "inactive" or result != "success":
        return "unread"
    at = got.get("ExecMainExitTimestampMonotonic", "")
    return "unread" if not at.isdigit() else "ok" if int(at) else "never"


def last_run_look():
    """The one command line that shows how that run ended; it changes nothing."""
    return (f"launchctl print gui/{os.getuid()}/{LAUNCHD_LABEL}" if on_mac() else
            f"systemctl --user status --no-pager {SERVICE}")


SERVICE = "pit-stop-restart.service"
LAUNCHD_OWN_ENV = ("XPC_SERVICE_NAME", "OSLogRateLimit")   # launchd sets these itself (the family's four prints, 11-25)


def unit_line_words(line):
    """A start line or Environment= value of a unit file split as systemd reads it (systemd.syntax: words split on
    blanks, double and single quotes held whole, a backslash takes the next character), each "%%" read as "%"."""
    words, i = [], 0
    while i < len(line):
        if line[i] in " \t":
            i += 1
            continue
        w = []
        while i < len(line) and line[i] not in " \t":
            c = line[i]
            if c in "\"'":
                end = i + 1
                while end < len(line) and line[end] != c:
                    if line[end] == "\\":
                        end += 1
                    if end < len(line):
                        w.append(line[end])
                    end += 1
                i = end + 1
                continue
            if c == "\\" and i + 1 < len(line):
                i += 1
            w.append(line[i])
            i += 1
        words.append("".join(w).replace("%%", "%"))
    return words


def at_start(word):
    """A word of a service's start line as the program gets it: systemd keeps "$$" and variables as written and reads
    them when the service starts ("$$" is "$"); None for a word that holds a variable, which is not setup's."""
    out, i = [], 0
    if re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", word):
        return None
    while i < len(word):
        if word.startswith("$$", i):
            out.append("$")
            i += 2
        elif word.startswith("${", i):
            return None
        else:
            out.append(word[i])
            i += 1
    return "".join(out)


def bus_label(name):
    """NAME as one part of a systemd bus object path: every character but an ASCII letter or digit (a digit too, as
    the first) as _ and its two hex digits."""
    return "".join(c if c.isascii() and c.isalnum() and not (i == 0 and c.isdigit()) else f"_{ord(c):02x}"
                   for i, c in enumerate(name))


def bus_property(unit, iface, prop, kind):
    """(data, None) for one property of UNIT, read from systemd's own bus with busctl's JSON form; (None, why) when
    it could not be read. Decided by what stdout holds: with no bus, busctl's JSON form writes its error and exits 0
    (systemd 255, seen 2026-11-26), so its exit code alone says nothing."""
    import json
    p = run(["busctl", "--user", "--json=short", "get-property", "org.freedesktop.systemd1",
             "/org/freedesktop/systemd1/unit/" + bus_label(unit), "org.freedesktop.systemd1." + iface, prop], 15,
            env=c_locale())
    try:
        d = json.loads(p.stdout) if p and (p.stdout or "").strip() else None
    except ValueError:
        d = None
    if isinstance(d, dict) and d.get("type") == kind and "data" in d:
        return d["data"], None
    if p is None:
        return None, "busctl could not be run here"
    first, _ = one_line(((p.stderr or "").strip().splitlines() or [""])[0][:160])
    return None, f"busctl answered exit {p.returncode}" + (f': "{first}"' if first else ", with no words")


def systemd_read(unit=SERVICE):
    """What systemd itself holds for UNIT: ({"load", "fragment", "exec": [(path, argv)], "env": [...], "dropins":
    [...]}, None), or (None, why) when any of it could not be read."""
    got = {}
    for key, iface, prop, kind in (("load", "Unit", "LoadState", "s"), ("fragment", "Unit", "FragmentPath", "s"),
                                   ("exec", "Service", "ExecStart", "a(sasbttttuii)"),
                                   ("env", "Service", "Environment", "as"), ("dropins", "Unit", "DropInPaths", "as")):
        data, why = bus_property(unit, iface, prop, kind)
        if why:
            return None, f"{prop}: {why}"
        got[key] = [(e[0], list(e[1])) for e in data] if key == "exec" else data
    return got, None


def launchd_parsed(text):
    """(arguments, environment) from `launchctl print` of a job: "\\targuments = {" then one argument to a line after
    two tabs; the job's own "\\tenvironment = {" with "\\t\\tNAME => value" (beside the inherited and default blocks,
    which are not the job's). None for a block not there. A line ends at a line feed only: a value
    holding another character Python breaks lines on is read whole."""
    args = env = block = None
    for line in text.split("\n"):
        if line == "\targuments = {":
            block, args = "args", []
        elif line == "\tenvironment = {":
            block, env = "env", {}
        elif line == "\t}" or not line.startswith("\t\t"):
            block = None
        elif block == "args":
            args.append(line[2:])
        elif block == "env" and " => " in line:
            k, v = line[2:].split(" => ", 1)
            env[k] = v
    return args, env


def own_command(*extra):
    """This setup's own script as a person runs it, each path one shell word."""
    return " ".join([shlex.quote(sys.executable), "-I", shlex.quote(os.path.abspath(__file__)), *extra])


def login_items_block():
    """G12.64 (row P130): on a Mac, the one numbered block about fleet mode's timer in Login Items, command first.
    Its words are the row's: macOS 13 lists the timer under the Python program's name ("python3", seen on macOS 13.7.8
    Intel 2026-12-06), from an unidentified developer; switching that row off did not stop fleet mode there (seen once,
    2026-12-06: the job loaded at the next login and ran). Whether the switch is on is not read: on macOS 13.7.8
    SMAppService.statusForLegacyURL answered 1 (Enabled) with the row on and with it off (read 2026-12-09), and
    macOS's own record is read only by sfltool (every account's items, as root), which Pit Stop never runs."""
    return ["On this Mac, fleet mode's timer in Login Items:",
            f"  1. To stop fleet mode (this takes away all of Pit Stop's setup), run: {own_command('--undo')}",
            "  2. macOS lists fleet mode's timer in Login Items under the Python program's name (\"python3\" on macOS 13), "
            "from an unidentified developer.",
            "  3. On macOS 13 switching that entry off did not stop fleet mode (seen once), and on other macOS versions "
            "this has not been read.",
            "  4. Pit Stop could not read whether macOS lets its timer run. Look in System Settings > General > Login "
            "Items, at the row \"python3\" (as macOS 13 showed it), and turn it on if it is off."]


def login_items_lines():
    """The block for status and the checkup: on a Mac where setup's launch agent file is there and is Pit Stop's.
    A read that fails raises: the caller says so (an error is never an absence)."""
    return login_items_block() if on_mac() and os.path.isfile(PLIST) and ours(PLIST) else []


def command_read_back(darwin, wrote_now):
    """G12.49: after the timer reads active, the command its service holds, read from systemd or launchd itself and
    compared argument by argument with the launcher setup wrote. (state, said, step, notes): state "running" (it is
    the launcher), "differs" or "cmd-unread"; SAID names only what setup wrote (the key, the argument's place and
    setup's own word; for the environment the variable's name), never a value setup did not write; STEP is the one
    next step; NOTES are the warnings for what the person added. What setup meant is read from the file setup wrote,
    never from this terminal's environment. Setup never starts the service to try it: it reads."""
    job = f"gui/{os.getuid()}/{LAUNCHD_LABEL}"
    look = f"To see the job as launchd holds it: launchctl print {job}" if darwin else \
        f"To see the unit and its drop-ins as systemd reads them: systemctl --user cat {SERVICE}"
    if darwin:
        import plistlib
        try:
            with open(PLIST, "rb") as f:
                wrote = plistlib.load(f)
            prog, path = wrote["ProgramArguments"][0], wrote["EnvironmentVariables"]["PATH"]
        except Exception as e:
            return "cmd-unread", f"the job file setup wrote could not be read here ({type(e).__name__})", look, []
        p = run(["launchctl", "print", job], 15, env=c_locale())
        args, env = launchd_parsed(p.stdout or "") if p and p.returncode == 0 else (None, None)
        if args is None or env is None:
            err = ((p.stderr or "").strip().splitlines() or [""])[0][:160] if p else ""
            first = one_line(err)[0]
            return "cmd-unread", ("launchd's job could not be read (" + (f"launchctl print answered exit {p.returncode}"
                                  + (f': "{first}"' if first else "") if p else "launchctl gave no answer") + ")"), look, []
        run_as, envs, dropins, own_env = args, [f"{k}={v}" for k, v in env.items()], [], set(LAUNCHD_OWN_ENV)
    else:
        svc = os.path.join(UNIT_DIR, SERVICE)
        try:
            with open(svc, errors="surrogateescape") as f:
                lines = f.read().splitlines()
            prog = unit_line_words([l for l in lines if l.startswith("ExecStart=")][0][len("ExecStart="):])[0]
            path = [w[len("PATH="):] for l in lines if l.startswith("Environment=")
                    for w in unit_line_words(l[len("Environment="):]) if w.startswith("PATH=")][0]
        except (OSError, IndexError):
            return "cmd-unread", "the service file setup wrote could not be read here", look, []
        got, why = systemd_read()
        if why:
            return "cmd-unread", f"systemd's own answer could not be read ({why})", look, []
        if got["load"] != "loaded" or got["fragment"] != svc:
            return "differs", (f"systemd does not run {SERVICE} from the file setup wrote "
                               f"({one_line(svc.replace(pc.HOME, '~'))[0]})"), look, []
        dropins = got["dropins"]
        if len(got["exec"]) != 1:
            return "differs", (f"systemd reads {len(got['exec'])} start lines for {SERVICE} where setup wrote one"
                               + (f"; {len(dropins)} drop-in file(s) are read over the file setup wrote" if dropins
                                  else "")), look, []
        run_as = [got["exec"][0][1][0] if got["exec"][0][0] == got["exec"][0][1][0] else None] + \
            [at_start(w) for w in got["exec"][0][1][1:]]
        envs, own_env = got["env"], set()
    meant = [prog, "-I", BIN, "--live"]
    over = f"; {len(dropins)} drop-in file(s) are read over the file setup wrote" if dropins else ""
    again = look if (dropins or wrote_now) else rewrite_step()
    # The first word is read from the file on disk, which may have been changed by hand: it is never printed as
    # setup's; the words after it are setup's own.
    if len(run_as) != len(meant):
        return "differs", (f"the service's start line holds {len(run_as)} arguments where setup wrote {len(meant)}: "
                           f"its Python, -I, {shlex.quote(BIN)}, --live{over}"), again, []
    for i, (a, m) in enumerate(zip(run_as, meant)):
        if a != m:
            return "differs", ((f"argument {i + 1} of the service's start line is not setup's word {shlex.quote(m)}"
                                if i else "argument 1 of the service's start line is not the Python the file setup "
                                "wrote names") + over), again, []
    paths = [e.split("=", 1)[1] for e in envs if e.startswith("PATH=")]
    if paths != [path]:
        return "differs", ("its PATH, which setup wrote, is missing" if not paths else
                           "its PATH is not the one setup wrote") + over, look, []
    notes = [f"   the service also sets {one_line(n)[0]}, which setup did not set: yours, left as it is"
             for n in dict.fromkeys(e.split("=", 1)[0] for e in envs) if n != "PATH" and n not in own_env]
    return "running", ("its service's command, read from " + ("launchd" if darwin else "systemd") +
                       ", is the launcher setup wrote, argument by argument, with its PATH"), None, notes


def rewrite_step():
    """The read-back's one step for a unit setup wrote that does not start the launcher, when no other schedule is
    found: undo, then setup again, which writes the unit as this version writes it."""
    return (f"To write it again as this version writes it: {own_command('--undo')}, then this setup again, "
            f"{give_again(False)}")


def give_again(kept):
    """G12.52: the options undo does not keep for setup's next run, named (setup's own words, never a value read
    from a file): KEPT when undo kept restart.json (something else still runs the helper), so --plugin-updates
    holds and no timer of setup's is written again."""
    names = ("--budget, --no-auto-tune, --no-self-update, --no-tune-now or --days" if kept else
             "--interval, --plugin-updates, --budget, --no-auto-tune, --no-self-update, --no-tune-now or --days")
    return (f"giving again --fleet and any of {names} that you gave it before"
            + ("; restart.json is kept, so --plugin-updates holds" if kept else ""))


def own_unit_note(unit):
    """G12.49 (c): a running unit setup did not write. Nothing when one of its arguments is exactly the launcher's
    path; otherwise the one line that its command is the person's own, never a "no", nothing of it printed."""
    got, why = systemd_read(unit) if unit.endswith(".service") else (None, "not read")
    if got and any(at_start(w) == BIN for e in got["exec"] for w in e[1]):
        return []
    return [f"   {unit}'s command is your own: setup did not check what it runs"]


PLAN_NOT_READ = ("The session list from claude was not read: no running session's record is here, and the plan runs "
                 "no other program to ask, so whether any session runs could not be told; --apply asks Claude Code itself")
FLEET_MADE = []   # G12.62/G12.63: the files and folders this run's fleet steps made, in order


def said_answer(r, what):
    """"WHAT answered exit N: "first line"" or "WHAT gave no answer", from a run() result."""
    first = ((r.stderr or r.stdout or "").strip().splitlines() or [""])[0][:160] if r else ""
    return (f"{what} answered exit {r.returncode}" + (f": \"{first}\"" if first else "")) if r else f"{what} gave no answer"


IS_ENABLED_WORDS = ("enabled", "enabled-runtime", "linked", "linked-runtime", "alias", "masked", "masked-runtime",
                    "static", "indirect", "disabled", "generated", "transient", "bad", "not-found")


def manager_silent(darwin, interval):
    """G12.61 (row P122): None when the user's service manager answers a question about setup's own timer (any of
    its own answers, "not found" included), else (what it said, the one step). Asked before fleet mode writes."""
    try:
        import pwd
        me = pwd.getpwuid(os.getuid()).pw_name
    except Exception:
        me = "this user"
    if darwin:
        r = run(["launchctl", "print", f"gui/{os.getuid()}/{LAUNCHD_LABEL}"], 15, env=c_locale())
        if r and r.returncode in (0, 113, 125):   # loaded, not loaded, not logged in at the screen (G12.36): answers
            return None
        return (said_answer(r, "launchctl print"),
                f"Run this setup again from a login of {me} where launchctl print gui/{os.getuid()} answers.")
    r = run(["systemctl", "--user", "is-enabled", "pit-stop-restart.timer"], 15, env=c_locale())
    got = enabled_word(r, "pit-stop-restart.timer")   # G12.77: "no such unit" is an answer on every systemd
    if got and got[0] in IS_ENABLED_WORDS:
        return None
    if r is None and not pc.on_path("systemctl"):
        return ("systemctl gave no answer (it is not on this system)",
                f"Fleet mode's timer needs systemd's user manager, so it cannot be made here. To run the helper from "
                f"cron instead, add this line with crontab -e, then run this setup again (it finds that line and makes "
                f"no second schedule): */{interval} * * * * {helper_command('--live')}")
    return (said_answer(r, "systemctl --user is-enabled"),
            f"Run this setup again from a login of {me} where systemctl --user answers (a direct login, not su or "
            f"sudo).")


def install_timer(interval, apply):
    py = sys.executable
    if on_mac():
        body = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ai.thewindstorm.pit-stop-restart</string>
  <key>ProgramArguments</key><array><string>{xml_text(py)}</string><string>-I</string><string>{xml_text(BIN)}</string><string>--live</string></array>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>{xml_text(timer_path())}</string></dict>
  <key>StartInterval</key><integer>{interval * 60}</integer>
  <key>ProcessType</key><string>Background</string>
</dict></plist>
"""
        print(f"  timer: {PLIST} (launchd, every {interval} min)")
        if os.path.exists(PLIST) and sha(PLIST) is None:
            print(f"    {PLIST} could not be read here; what it is is not known: left as it is, no timer written")
            return False
        if os.path.exists(PLIST) and not ours(PLIST):
            print(f"    {PLIST} exists and is not Pit Stop's: left as it is, no timer written")
            return False
        if apply:
            chain = missing_chain(os.path.dirname(PLIST))
            note_made(chain)
            os.makedirs(os.path.dirname(PLIST), exist_ok=True)
            FLEET_MADE.extend(reversed(chain))
            with open(PLIST, "w") as f:
                f.write(body)
            FLEET_MADE.append(PLIST)
            keep_record(PLIST)
            job = f"gui/{os.getuid()}/{LAUNCHD_LABEL}"
            was = run(["launchctl", "print", job], 15, env=c_locale())
            was = bool(was and was.returncode == 0)
            if was:     # rule 30 (G12.26): loaded from a file that is gone; bootstrap over it is refused (exit 5)
                ended = run_has_ended(job)
                if ended != "ended":
                    print(f"    written; launchd's job {ended}, so it was not taken off: nothing was cut. When the run "
                          f"has ended, run this setup again (it then finds the job not in a run and loads this file "
                          f"itself): {setup_again()}")
                    print("\n".join("    " + x for x in login_items_block()))
                    return True
                run(["launchctl", "bootout", job])
                for _ in range(20):          # bootout is not done when it returns: wait until launchd lets go
                    p = run(["launchctl", "print", job], 15, env=c_locale())
                    if p and p.returncode != 0:
                        break
                    time.sleep(0.5)
            r = run(["launchctl", "bootstrap", f"gui/{os.getuid()}", PLIST])
            if r and r.returncode == 125:      # G12.36 (row P50): not logged in at the screen; no line it would refuse
                print(f"    written: {shlex.quote(PLIST)}; launchd loads it only where this account is logged in at this "
                      f"Mac's screen. Log in there, then run this setup again. To take it off again: {own_command('--undo')}")
            elif r and r.returncode == 0:
                print("    written; asked launchd to load it"
                      + (" (the job loaded from an earlier file was taken off first)" if was else ""))
            elif was:
                print(f"    written; launchd still has the job loaded from an earlier file. To load this one: "
                      f"launchctl bootout {job}, then launchctl bootstrap gui/{os.getuid()} {shlex.quote(PLIST)}")
            elif r is not None:   # G12.62 (row P123): an answer of no; the job itself is read back before "refused"
                back = run(["launchctl", "print", job], 15, env=c_locale())
                if back and back.returncode == 0:
                    print(f"    written; {said_answer(r, 'loading the job')}, but launchd reads the job as loaded "
                          f"(launchctl print answered exit 0): it was already loaded")
                elif back and back.returncode == 113:
                    print(f"    written; launchd refused to load it: {said_answer(r, 'loading the job')}, and "
                          f"launchd reads the job as not loaded")
                    return "refused"
                else:
                    print(f"    written; {said_answer(r, 'loading the job')}, and whether launchd has the job loaded "
                          f"is not known: {said_answer(back, 'launchctl print')}")
                    return "unknown"
            else:
                print(f"    written; load it with: launchctl bootstrap gui/{os.getuid()} {shlex.quote(PLIST)}")
        print("\n".join("    " + x for x in login_items_block()))   # G12.64: in the plan and after the load
        return True
    svc, tmr = os.path.join(UNIT_DIR, "pit-stop-restart.service"), os.path.join(UNIT_DIR, "pit-stop-restart.timer")
    print(f"  timer: {tmr} (systemd user timer, every {interval} min)")
    unread = [f for f in (svc, tmr) if os.path.exists(f) and sha(f) is None]
    if unread:
        print(f"    {', '.join(unread)} could not be read here; what it is is not known: left as it is, no timer written")
        return False
    theirs = [f for f in (svc, tmr) if os.path.exists(f) and not ours(f)]
    if theirs:
        print(f"    {', '.join(theirs)} exist(s) and are not Pit Stop's: left as they are, no timer written")
        return False
    if not apply:
        return True                       # a plan: this timer would be written
    chain = missing_chain(UNIT_DIR)
    note_made(chain)
    os.makedirs(UNIT_DIR, exist_ok=True)
    FLEET_MADE.extend(reversed(chain))
    with open(svc, "w") as f:
        f.write(f"[Unit]\nDescription=Windstorm Pit Stop: restart at the break (fleet mode)\n\n[Service]\nType=oneshot\n"
                f"Environment={unit_env('PATH', timer_path())}\nExecStart={unit_word(py, first=True)} -I {unit_word(BIN)} "
                f"--live\nTimeoutStartSec=1200\nNice=10\n")
    FLEET_MADE.append(svc)
    with open(tmr, "w") as f:
        f.write(f"[Unit]\nDescription=Windstorm Pit Stop every {interval} minutes\n\n[Timer]\nOnBootSec=3min\n"
                f"OnUnitActiveSec={interval}min\nAccuracySec=20s\n\n[Install]\nWantedBy=timers.target\n")
    FLEET_MADE.append(tmr)
    keep_record(svc), keep_record(tmr)
    r1 = run(["systemctl", "--user", "daemon-reload"])
    r2 = run(["systemctl", "--user", "enable", "--now", "pit-stop-restart.timer"]) if r1 and r1.returncode == 0 else None
    if r2 and r2.returncode == 0:
        print("    written; asked systemd to enable and start it")
    elif r1 is not None and (r1.returncode != 0 or r2 is not None):   # G12.62 (row P123): an answer of no; the
        r = r1 if r1.returncode != 0 else r2                              # timer is read back before "refused"
        what = said_answer(r, "reloading its units" if r is r1 else "enabling and starting the timer")
        back = run(["systemctl", "--user", "is-enabled", "pit-stop-restart.timer"], 15, env=c_locale())
        got = enabled_word(back, "pit-stop-restart.timer")      # G12.77
        word = got[0] if got else ""
        on = run(["systemctl", "--user", "is-active", "pit-stop-restart.timer"], 15, env=c_locale())
        act = (on.stdout or "").strip() if on else ""
        if word == "enabled" or act == "active":
            print(f"    written; {what}, but systemd reads pit-stop-restart.timer as {word or 'not read'} and "
                  f"{act or 'not read'}: it is " + ("enabled" if word == "enabled" else "active"))
        elif word in IS_ENABLED_WORDS and act in ("inactive", "failed"):
            print(f"    written; systemd refused to start it: {what}, and systemd reads pit-stop-restart.timer as "
                  f"{word} and {act}")
            return "refused"
        else:
            print(f"    written; {what}, and whether systemd has the timer enabled is not known: "
                  f"{said_answer(back, 'systemctl --user is-enabled')}")
            return "unknown"
    else:
        print("    written; start it with: systemctl --user daemon-reload && systemctl --user enable --now "
              "pit-stop-restart.timer")
    return True


def accounts_in_group(gid, passwd, listed, me):
    """The accounts that hold group GID, by user NUMBER (rule 28, AN ACCOUNT IS ITS NUMBER, NOT ITS NAME): every
    entry of PASSWD [(name, uid, primary gid)] whose primary group it is, and each name LISTED in the group
    (a listed name with no passwd entry stays as its name: another account we cannot place). Leaves out ME (the
    number the tool runs as, under any of its names) and 0 (the administrator)."""
    uid_of = {}
    for n, u, _ in passwd:
        uid_of.setdefault(n, u)
    out = {u for _, u, g in passwd if g == gid} | {uid_of.get(n, n) for n in listed}
    return out - {me, 0}


def group_members(gid):
    """accounts_in_group for this system, or None when the group cannot be read (no such group entry, no
    grp/pwd here, or a group number the system refuses: Python refuses the Mac's "nobody" group written as -2 with
    OverflowError; that group is then "could not be read" and the walk goes on, never a traceback)."""
    try:
        import grp
        import pwd
        passwd = [(p.pw_name, p.pw_uid, p.pw_gid) for p in pwd.getpwall()]
        listed = grp.getgrgid(gid).gr_mem
    except (ImportError, KeyError, OSError, OverflowError, ValueError, TypeError):
        return None
    return accounts_in_group(gid, passwd, listed, os.getuid())


OTHER = "(an account in none of these groups)"


def exposure(path, mode):
    """None when no account other than the owner can reach PATH (every folder from the root down passable for
    it) and write it; else the note for its line: "" when known, or which group's members could not be read.
    The group's bits count only for an account in that folder's group, and only when the group has a member
    whose user number is not the owner's: a private group of one is not another
    account. Everyone else goes by the "other" bits."""
    chain, d = [], os.path.dirname(os.path.abspath(path))
    while True:
        try:
            chain.append((os.stat(d), 0o1))                   # a folder above: x lets an account through
        except OSError:
            return None
        if os.path.dirname(d) == d:
            break
        d = os.path.dirname(d)
    gid = None
    try:
        gid = os.lstat(path).st_gid
    except OSError:
        return None
    steps = [(st.st_gid, st.st_mode, need) for st, need in chain] + [(gid, mode, 0o2)]   # the thing itself: w
    groups, unread = {}, []
    for g, _, _ in steps:
        if g not in groups:
            groups[g] = group_members(g)
            if groups[g] is None:
                unread.append(g)
    who = {OTHER} | {n for m in groups.values() if m for n in m} | {f"(group {g})" for g in unread}
    for c in who:
        ok = True
        for g, m, need in steps:
            inside = c != OTHER and (c == f"(group {g})" or c in (groups[g] or ()))
            if not m & (need << 3 if inside else need):
                ok = False
                break
        if ok:
            return f" (the members of group {c[7:-1]} could not be read)" if isinstance(c, str) and c.startswith("(group ") else ""
    return None


def writable_by_others(path, mode):
    """True when an account other than the owner can reach PATH and write it (exposure)."""
    return exposure(path, mode) is not None


def open_scan(home=None):
    """Rule 28, A FILE IS ONLY AS CLOSED AS THE FOLDERS ABOVE IT (G12.13, G12.14). Returns a dict:
      mine:  [(path, mode)] what Pit Stop wrote that has group or other write: the state folder and, inside it,
             the names Pit Stop writes (everything under its own folders), and the launcher, unit, timer and
             plist when ours. Setup closes these whoever can reach them; symlinks and other owners' are left.
      ways:  [(path, mode, what it is or holds, note, owner number)] every other folder from the home down to each
             thing that runs or decides what runs (the settings, the launcher, the timer files, the installed code,
             installed_plugins.json, the session list, the claude, tmux and Python programs; those files too)
             that another account can reach and write. Not ours to change (rule 23): named with the one command.
      copies: [(installed code folder, how many entries in it another account can reach and write)], this copy
             first, then every other copy in the plugin cache (the launcher may run any of them).
      unread: [path] what could not be read (rule 6)."""
    home = os.path.realpath(home or pc.HOME)
    mine, ways, unread, seen = [], [], [], set()

    def add(p):
        try:
            st = os.lstat(p)
        except FileNotFoundError:                       # gone since it was listed: nothing there to be open
            return
        except OSError:
            unread.append(p)
            return
        if not os.path.islink(p) and st.st_uid == os.getuid() and st.st_mode & 0o022:
            mine.append((p, st.st_mode & 0o7777))

    if os.path.isdir(pc.STATE_DIR) and not os.path.islink(pc.STATE_DIR):
        add(pc.STATE_DIR)
        try:
            names = sorted(os.listdir(pc.STATE_DIR))
        except OSError:
            names = []
            unread.append(pc.STATE_DIR)
        for name in names:
            if not pc.state_name_is_ours(name):
                continue
            top = os.path.join(pc.STATE_DIR, name)
            add(top)
            if os.path.isdir(top) and not os.path.islink(top):
                for d, dirs, files in os.walk(top, followlinks=False, onerror=lambda e: unread.append(e.filename)):
                    for n in sorted(dirs) + sorted(files):
                        add(os.path.join(d, n))
    timer = [os.path.join(UNIT_DIR, "pit-stop-restart.service"), os.path.join(UNIT_DIR, "pit-stop-restart.timer"), PLIST]
    for f in [BIN] + timer:
        if ours(f):
            add(f)
    code = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # what runs, and what decides what runs (rule 28): (path, what it is, check the file itself too)
    runs = [(pc.STATE_DIR, "Pit Stop's settings and state, which decide what it runs", False)] \
        + ([(BIN, "Pit Stop's launcher, which runs as you", False)] if os.path.exists(BIN) else []) \
        + [(f, ("Pit Stop's launch agent" if f == PLIST else "Pit Stop's systemd timer") + ", which runs as you", False)
           for f in timer if ours(f)] \
        + [(os.path.join(code, "hooks"), "Pit Stop's installed code, which Claude Code runs as you", False),
           (os.path.join(pc.CLAUDE_DIR, "plugins", "installed_plugins.json"),
            "the plugin list that tells Pit Stop's launcher which code to run", True),
           (os.path.join(pc.SESSIONS, "-"), "Claude Code's list of sessions, which tells Pit Stop's helper where to type",
            False)]
    copies = [code] + sorted(v for v in glob.glob(os.path.join(pc.CLAUDE_DIR, "plugins", "cache", "*", "windstorm-pit-stop", "*"))
                             if os.path.isdir(v) and os.path.realpath(v) != os.path.realpath(code))
    runs += [(os.path.join(v, "scripts"), "another installed copy of Pit Stop, which its launcher may run as you", False)
             for v in copies[1:]]
    for name, p in (("claude", pc.on_path("claude")), ("tmux", pc.on_path("tmux")), ("Python", sys.executable)):
        if p:
            what = f"the {name} program Pit Stop runs as you"
            runs.append((p, what, True))
            if os.path.realpath(p) != os.path.abspath(p):
                runs.append((os.path.realpath(p), what, True))
    state = os.path.realpath(pc.STATE_DIR)
    for target, what, itself in runs:
        d = os.path.dirname(os.path.abspath(target))
        chain = []
        while True:
            chain.append(d)
            r = os.path.realpath(d)
            if r == home or not r.startswith(home + os.sep) or os.path.dirname(d) == d:
                break
            d = os.path.dirname(d)
        for d in list(reversed(chain)) + ([os.path.abspath(target)] if itself else []):   # from the home down
            r = os.path.realpath(d)
            if r in seen or r == state or r.startswith(state + os.sep):
                continue
            seen.add(r)
            try:
                st = os.lstat(d)
            except FileNotFoundError:                   # not there (no Pit Stop state yet): nothing to be open
                continue
            except OSError:
                unread.append(d)
                continue
            note = None if os.path.islink(d) else exposure(d, st.st_mode)
            if note is not None:
                ways.append((d, st.st_mode & 0o7777, what, note, st.st_uid))
    counts = []
    for c in copies:
        n, owners = 0, set()
        try:
            owners.add(os.lstat(c).st_uid)
        except OSError:
            unread.append(c)
        for d, dirs, files in os.walk(c, followlinks=False, onerror=lambda e: unread.append(e.filename)):
            dirs[:] = [x for x in dirs if x != ".git"]
            for x in dirs + files:
                p = os.path.join(d, x)
                try:
                    st = os.lstat(p)
                except FileNotFoundError:
                    continue
                except OSError:
                    unread.append(p)
                    continue
                if not os.path.islink(p) and writable_by_others(p, st.st_mode):
                    n += 1
                    owners.add(st.st_uid)
        counts.append((c, n, owners))
    return {"mine": mine, "ways": ways, "copies": counts, "unread": unread}


def owner_name(uid):
    """Who owns a folder, by number (rule 28, AN ACCOUNT IS ITS NUMBER): 0 is the administrator."""
    if uid == 0:
        return "the administrator (root, number 0)"
    try:
        import pwd
        return f"account {pwd.getpwuid(uid).pw_name} (number {uid})"
    except (ImportError, KeyError):
        return f"account number {uid}"


COMMAND_STOPS = ("`", "$(")


def shown_path(path):
    """(shown, changed) for a path named in a sentence instead of a command (G12.50): every character that cannot be
    seen (cannot_be_seen), every backtick and the $ of every "$(" is shown as \\x and its code (\\xNN, or \\uNNNN
    above 0xff; a byte that is not UTF-8 as \\xNN), and how many were changed is counted."""
    out, changed = [], 0
    for i, c in enumerate(path):
        if unicodedata.category(c) == "Cs":
            out.append(f"\\x{ord(c) - 0xdc00:02x}" if 0xdc80 <= ord(c) <= 0xdcff else f"\\u{ord(c):04x}")
        elif cannot_be_seen(c) or c == "`" or path.startswith("$(", i):
            out.append(f"\\x{ord(c):02x}" if ord(c) < 0x100 else f"\\u{ord(c):04x}")
        else:
            out.append(c)
            continue
        changed += 1
    return "".join(out), changed


def command_line(*words):
    """G12.50: the command alone on a line of its own under the sentence, its last word (the path, always absolute)
    in single quotes for the shell whatever it holds, so the line taken as printed changes that path and nothing else. None
    when a word holds a character a pasted line should not carry (a line break, one that cannot be seen, a
    backtick, "$("): that path gets a sentence instead (shown_path)."""
    for w in words:
        if any(cannot_be_seen(c) for c in w) or any(x in w for x in COMMAND_STOPS):
            return None
    return "\n      " + " ".join(words[:-1] + ("'" + words[-1].replace("'", "'\"'\"'") + "'",))


def open_lines(scan, first=()):
    """The numbered lines that name what Pit Stop may not change (rule 28): which folder, what it means, the one
    command, alone on its own line (G12.50). Setup prints them; /pit-stop status repeats them until they are
    closed. A path no command can carry whole is named shown changed, with what to do in words."""
    home_short = lambda p: p.replace(pc.HOME, "~", 1) if p.startswith(pc.HOME) else p
    short = lambda p: shown_path(home_short(p))[0]

    def close(p, *cmd, them=False):
        line = command_line(*cmd, os.path.abspath(p))
        if line:
            return f" To close {'them' if them else 'it'}, run this line:{line}"
        shown, n = shown_path(os.path.abspath(p))
        return (f" Pit Stop gives no command for it: its name holds a character Pit Stop will not put in a command. "
                f"Its full name, with {n} character(s) shown as \\x and its code, is {shown} . To close "
                f"{'them' if them else 'it'}, take away write for group and others "
                f"{'everywhere in that folder' if them else 'from that folder'} yourself, typing its real name.")

    out = list(first)
    for d, m, what, note, owner in scan["ways"]:
        folder = os.path.isdir(d) and not os.path.islink(d)
        head = (f"{short(d)} ({oct(m)[2:]}) can be written by another account{note}, by its permission bits: "
                + (f"it could delete and replace what is in it, and below it is {what}." if folder else f"it is {what}."))
        if owner == os.getuid():
            out.append(f"{head} " + ("Pit Stop cannot tell whether it made this folder, so it stays."
                                     if folder else "It is not Pit Stop's, so it stays.") + close(d, "chmod", "go-w"))
        else:                                   # rule 28: no command the person cannot run (G12.16)
            out.append(f"{head} It belongs to {owner_name(owner)}, not to you, so only an administrator can close it.")
    for i, (code, n, owners) in enumerate(scan["copies"]):
        if n:
            which = "Pit Stop's installed code" if i == 0 else "another installed copy of Pit Stop"
            head = (f"{n} file(s) or folder(s) in {which} ({short(code)}) can be written by another account, "
                    f"and it runs as you.")
            others = sorted(u for u in owners if u != os.getuid())
            if others:                          # G12.16 on this line too: no command the person cannot run whole
                out.append(f"{head} {'Some of it belongs' if os.getuid() in owners else 'It belongs'} to "
                           f"{owner_name(others[0])}, not to you, so only an administrator can close it.")
            else:
                out.append(head + close(code, "chmod", "-R", "go-w", them=True))
    out += [foreign(f"could not be read, so not checked: {home_short(p)}") for p in scan["unread"]]   # rule 31 (vi)
    return [f"{i}. {x}" for i, x in enumerate(out, 1)]


FLEET_WIN_SAID = pc.FLEET_WIN_SAID   # W4's words, in one place (checkup says them too)
CLAUDE_UPDATES_WIN_SAID = ("  --claude-updates: fleet mode, and with it Pit Stop's updates of Claude Code, is not on Windows "
                           "yet: nothing switched on")
WIN_OPEN_SAID = ("   not checked on Windows: this check reads Unix permission bits, which Windows does not use "
                 "(Windows access lists are not read)")


def close_open(apply, home=None):
    """Rule 28 for what an earlier run left open (G12.13): a setup run under a wide-open umask (000, as some job
    queues start) left Pit Stop's state folder 0777 and its timer files 0666. Removes group and other write from
    what Pit Stop wrote (open_scan's "mine"); only narrows, never widens; --undo does not open them again. The
    folders on the way that are not Pit Stop's are named (open_lines), not changed. Returns the lines to print.
    W1: on Windows there are no permission bits of this kind to read; it says so and reads nothing."""
    if sys.platform == "win32":
        return [WIN_OPEN_SAID]
    scan = open_scan(home)
    mine = scan["mine"]
    short = lambda p: p.replace(pc.HOME, "~", 1) if p.startswith(pc.HOME) else p
    if not mine:
        out = ["   none of what Pit Stop wrote has group or other write in its permission bits (access lists are not read)"]
    elif apply:
        out = []
        for p, m in mine:
            try:
                os.chmod(p, m & ~0o022)
                out.append(f"   closed {short(p)}: {oct(m)[2:]} -> {oct(m & ~0o022)[2:]}")
            except OSError as e:
                out.append(f"   NOT closed {short(p)} ({oct(m)[2:]}): {e}")
    else:
        out = [f"   would close {short(p)}: {oct(m)[2:]} -> {oct(m & ~0o022)[2:]}" for p, m in mine]
    return out + ["   " + x for x in open_lines(scan)]


SETTINGS = os.path.join(pc.CLAUDE_DIR, "settings.json")


def keep_claude(apply):
    """G6.19: keep which claude this session's own PATH starts, for a helper run while no session is open to read it
    from. Only setup writes it; --undo removes it. Returns the line to print."""
    import install_method as im
    p, where = pc.on_path("claude"), im.KEPT_FILE.replace(pc.HOME, "~")
    if not p or not os.path.isabs(p):
        return f"  no claude on this session's PATH: no note of it kept in {where}"
    if apply:
        try:
            pc.write_json_atomic(im.KEPT_FILE, {"path": p}, mode=0o644)
        except OSError as e:
            return f"  a note of the claude this session's PATH starts could NOT be kept in {where} ({type(e).__name__})"
    return foreign(f"  {'kept' if apply else 'would keep'} in {where} which claude this session's PATH starts "
                   f"({p.replace(pc.HOME, '~')}); it is used only while no session is running to read it from")


def restart_json():
    return os.path.join(pc.STATE_DIR, "restart.json")


def restart_settings():
    """(settings, None), (None, None) when there is no restart.json, or (None, why) when it cannot be read as one
    JSON object: such a file is never rewritten."""
    if not os.path.lexists(restart_json()):
        return None, None
    try:
        with open(restart_json()) as f:
            d = json.load(f)
        return (d, None) if isinstance(d, dict) else (None, "it does not hold one JSON object")
    except Exception as e:
        return None, f"it could not be read ({type(e).__name__})"


def edit_restart(change):
    """Back restart.json up, apply CHANGE(settings) and write it with its mode kept. None, or why nothing was changed."""
    d, why = restart_settings()
    if d is None:
        return why or "there is none"
    try:
        pc.backup(restart_json())
        change(d)
        pc.write_json_atomic(restart_json(), d, os.stat(restart_json()).st_mode & 0o777)
    except OSError as e:
        return f"it could not be written ({type(e).__name__})"
    return None


def this_session_name():
    """The name of the session this command runs in: the registry row of one of this process's parents. (name, None)
    or (None, why). P227 (G6.42): where the sessions folder was not listed, or a record cannot be used, the name could
    not be read, never "this does not run inside a session"."""
    folder, bad = pc.sessions_folder()
    if folder != "listed":
        return None, f"{bad}, so the name of the session this runs in could not be read (give the session's name)"
    bad = [p for p in bad if p is None or pc.pid_state(p) != "gone"]    # as live_sessions(): a gone one's record stops nothing
    rows = {}
    for r in pc.registry_sessions().values():
        try:
            rows[int(r["pid"])] = r
        except (KeyError, TypeError, ValueError):
            continue
    pid = os.getpid()
    for _ in range(40):
        r = run(["ps", "-o", "ppid=", "-p", str(pid)], 10)
        try:
            pid = int((r.stdout or "").strip()) if r else 0
        except ValueError:
            pid = 0
        if pid <= 1:
            break
        if pid in rows:
            name = str(rows[pid].get("name") or "").strip()
            return (name, None) if name else (None, "this session has no name (give it one with /rename)")
    if bad:
        return None, (f"{len(bad)} of Claude Code's session records could not be read, so the name of the session this "
                      "runs in could not be read (give the session's name)")
    return None, "this does not run inside a session (give the session's name)"


HOME_ASK = ("Pit Stop restarts them too. Claude Code asks \"do you trust this folder\" at each new start there; at the one restart "
            "seen it did not ask again. If it ever does, the session waits until you answer. May Pit Stop answer Yes for you then? "
            "Only for a session it has just restarted, only for your home folder, never another question; nobody looks at it then.")


def home_folder(on):
    """G4.118 (row P363): the person's word whether fleet mode answers the folder question for the sessions it restarts in
    their home folder: (exit code, line). One key in restart.json, after a backup; off takes the key away. No hook and no
    run of the helper calls this."""
    word = "--home-folder " + ("on" if on else "off")
    if sys.platform == "win32":
        return 1, f"{word}: not on Windows yet; nothing was changed. Run such a session in a folder of its own there."
    d, why = restart_settings()
    if d is None:
        return 1, f"{word}: nothing was changed: restart.json, {why or 'there is none: set fleet mode up first'}."
    failed = os.path.join(pc.STATE_DIR, "restart", "state", pc.HOME_FAILED)
    if on and os.path.lexists(failed):                  # said again: what rests after failed answers is over
        try:
            os.remove(failed)
        except OSError as e:
            return 1, f"{word}: NOT done: {failed.replace(pc.HOME, '~', 1)} could not be removed ({type(e).__name__})."
        if d.get("answer_home_trust") is True:
            return 0, f"{word}: it was on; Pit Stop tries again after its last answer did not go through."
    if (d.get("answer_home_trust") is True) == on:
        return 0, f"{word}: it is so already; nothing changed."
    why = edit_restart((lambda x: x.update(answer_home_trust=True)) if on else (lambda x: x.pop("answer_home_trust", None)))
    if why:
        return 1, f"{word}: NOT done: restart.json, {why}."
    return 0, (f"{word}: done (restart.json was backed up first). If Claude Code asks its folder question for your home "
               "folder after a restart by Pit Stop, Pit Stop answers Yes, only for that session. Take it back with: --home-folder off." if on else
               f"{word}: done (restart.json was backed up first). Pit Stop answers no folder question.")


def home_lines(sessions):
    """The one question of setup --fleet, where a session runs in the home folder and the switch is not on; or that it is on."""
    n = sum(1 for s in sessions if pc.is_home(s.get("cwd")) and pc.folder_trust(s.get("cwd"))[0] == "untrusted")
    d, _ = restart_settings()
    if (d or {}).get("answer_home_trust") is True and sys.platform != "win32":
        return ["   Pit Stop answers the folder question of your home folder, should it come after a restart there (you switched "
                "this on). Take it back with: --home-folder off."]
    if not n or sys.platform == "win32":
        return []
    return [f"   {n} session(s) run in your home folder. {HOME_ASK} Yes: run this setup with --home-folder on."]


def leave(name, out):
    """G12.55 (row P97): the person's word to leave one session out of the helper's restarts (OUT), or to take it back:
    (exit code, lines). One change, on deny_names in restart.json, after a backup; nothing when it is already so; a
    file that cannot be read is never rewritten. No hook and no run of the helper calls this."""
    word = "--leave-out" if out else "--leave-in"
    if not name:
        name, why = this_session_name()
        if not name:
            return 1, [f"{word}: nothing changed: {why}"]
    shown = one_line(name)[0]
    d, why = restart_settings()
    if d is None and why is None:
        return 0, [f"{word}: nothing changed: there is no restart.json, so fleet mode is not set up and restarts no session "
                   f"(after /pit-stop setup --fleet, run this again)"]
    deny = d.get("deny_names", []) if d is not None else None
    if why or not isinstance(deny, list) or not all(isinstance(x, str) for x in deny):
        return 1, [f"{word}: nothing changed: restart.json: {why or 'its deny_names is not a list of names'}"]
    lines = []
    if (name in deny) == out:
        lines.append(f"{shown} is {'already' if out else 'not'} on deny_names: nothing changed")
    else:
        why = edit_restart(lambda x: x.update(deny_names=deny + [name] if out else [n for n in deny if n != name]))
        if why:
            return 1, [f"{word}: nothing changed: restart.json: {why}"]
        lines.append(f"{shown} {'added to' if out else 'taken off'} deny_names in restart.json (backed up first): the fleet "
                     f"helper {'does not restart it, from its next run' if out else 'may restart it again'}")
    live = [s for s in pc.live_sessions(use_cli=False)[0] if s.get("name") == name]
    if not live:
        lines.append("no running session has this name now")
    if out and len(live) > 1:
        lines.append(f"{len(live)} running sessions have this name: all of them are left out")
    import restart_at_break as rab
    now, _ = restart_settings()
    cfg = dict(rab._DEFAULTS, **(now or {}))
    if not out and any(not rab.allowed(name, s.get("cwd") or "", cfg) for s in live or [{}]):
        lines.append("another rule in restart.json still leaves it out (allow_names, deny_name_globs or deny_paths)")
    return 0, lines


def update_switch_lines(mach, asked):
    """G6.22 (row P99): on a mise or Homebrew install, that Claude Code cannot update it by itself, and the one switch
    that lets the fleet helper do it. Nothing is switched on unasked (ASKED: --claude-updates auto was given)."""
    if not mach or mach.get("method") not in ("mise", "homebrew") or asked:
        return []
    name = {"mise": "mise", "homebrew": "Homebrew"}[mach["method"]]
    can = f"  Claude Code cannot update this install by itself: {name} does."
    if sys.platform == "win32":   # the fleet helper does not run on Windows: the one command that moves it, from one place
        import install_method as im
        cmd = im.METHODS["mise"][1] if mach["method"] == "mise" else None      # the only one read on Windows so far
        return [f"{can} " + (f"Move it to the newest with: {cmd}." if cmd else
                             "This Pit Stop does not know the command for this install on Windows yet.")
                + " Pit Stop's fleet helper, which can do it on Linux and macOS, does not run on Windows yet."]
    d, why = restart_settings()
    if why:
        return [f"{can} Whether Pit Stop's update of it is on could not be told: restart.json, {why}."]
    if d and d.get("claude_updates") == "auto":
        return [f"{can} Pit Stop's fleet helper does it at a quiet time (claude_updates is \"auto\" in restart.json)."]
    return [f"{can} Pit Stop's fleet helper can, at a quiet time; that is off unless you switch it on: run this setup "
            f"with --fleet --claude-updates auto --apply."]


def switch_updates_on(apply):
    """--claude-updates auto on a restart.json that is there: the one key set, its value before kept for --undo."""
    d, why = restart_settings()
    if d is None:
        return f"   claude_updates: NOT set: {why}; the file is left as it is"
    if d.get("claude_updates") == "auto":
        return "   claude_updates: already \"auto\"; nothing changed"
    if not apply:
        return "   claude_updates: would be set to \"auto\" (the file is backed up first; nothing else in it changes)"
    note(UNDO, "claude_updates", {"had": "claude_updates" in d, "value": d.get("claude_updates")})
    why = edit_restart(lambda x: x.update(claude_updates="auto"))
    if why:
        return f"   claude_updates: NOT set: {why}"
    wrote(UNDO, "claude_updates", "auto")
    return "   claude_updates: set to \"auto\" (the file was backed up first; nothing else in it changed)"


def own_marketplace(claude_dir=None):
    """(name, source) of the marketplace this plugin was installed from for the user, or (None, None)."""
    claude_dir = claude_dir or pc.CLAUDE_DIR
    rows = (pc.read_json(os.path.join(claude_dir, "plugins", "installed_plugins.json"), {}) or {}).get("plugins")
    for key, v in sorted((rows or {}).items()) if isinstance(rows, dict) else []:
        if isinstance(key, str) and key.startswith("windstorm-pit-stop@") and any(
                isinstance(r, dict) and r.get("scope", "user") == "user" for r in (v if isinstance(v, list) else [])):
            name = key.split("@", 1)[1]
            known = pc.read_json(os.path.join(claude_dir, "plugins", "known_marketplaces.json"), {}) or {}
            src = known.get(name, {}).get("source") if isinstance(known.get(name), dict) else None
            return name, src if isinstance(src, dict) else None
    return None, None


def self_update(apply, settings_path=None, claude_dir=None, ledger=None):
    """Switch on Claude Code's auto-update for Pit Stop's marketplace. Returns one line saying what it found or did."""
    settings_path = settings_path or SETTINGS
    name, src = own_marketplace(claude_dir)
    if not name:
        return "not installed from a marketplace for this user; nothing to switch on"
    stop = pc.person_file_stop(settings_path)
    if stop:
        return f"NOT changed: {stop}"
    cfg, err = pc.read_json_strict(settings_path)     # G12.80 (row P265): could not be read is never "not there"
    if err or not isinstance(cfg, dict):
        return f"NOT changed: {pc.not_read_said(settings_path, err)}"
    extra = cfg.get("extraKnownMarketplaces")
    entry = extra.get(name) if isinstance(extra, dict) else None
    if isinstance(entry, dict) and entry.get("autoUpdate") is True:
        return f"already on for marketplace {name}" + whose_setting(name)
    if isinstance(entry, dict) and entry.get("autoUpdate") is False:
        return f"left OFF for marketplace {name}: settings.json says autoUpdate false (your choice; change it there)"
    if not isinstance(entry, dict) and not src:
        return f"NOT changed: cannot read where marketplace {name} comes from (known_marketplaces.json)"
    if extra is not None and not isinstance(extra, dict):
        return "NOT changed: extraKnownMarketplaces in settings.json is not an object"
    if apply:
        note(ledger, "marketplace", {"settings": settings_path, "name": name,
                                     "entry": entry if isinstance(entry, dict) else None})
        if pc.file_there(settings_path) is True:
            pc.backup(settings_path)
        new = dict(entry) if isinstance(entry, dict) else {"source": src}
        new["autoUpdate"] = True
        cfg["extraKnownMarketplaces"] = dict(extra or {}, **{name: new})
        pc.write_person_json(settings_path, cfg)
        return (f"switched ON for marketplace {name} (Claude Code checks it at start and updates the plugin)"
                + whose_setting(name))
    return (f"would switch ON for marketplace {name} (autoUpdate: true in {settings_path.replace(pc.HOME, '~')})"
            + whose_setting(name))


def whose_setting(name):
    """G12.43 (row P64): the setting is the marketplace entry's, so it is said to cover every plugin from it."""
    return f"; the setting is marketplace {name}'s and covers every plugin installed from it, not Pit Stop alone"


def folder_points(folder):
    """The two compaction points as FOLDER's settings.local.json has them now: {env name: value or None}."""
    return folder_read(folder)[0]


def folder_read(folder):
    """(points, None) as folder_points, or (None, "NOT changed: <path> could not be read (<error>)") when the file
    could not be read (G12.80, row P265): then nothing is recorded, written or said to be unset."""
    path = os.path.join(folder, ".claude", "settings.local.json")
    d, err = pc.read_json_strict(path)
    if isinstance(err, pc.Unread):
        return None, f"NOT changed: {pc.not_read_said(path, err)}"
    env = d.get("env") if isinstance(d, dict) and isinstance(d.get("env"), dict) else {}
    return {k: env.get(k) for k in (pc.WINDOW_ENV, pc.IDLE_ENV)}, None


def _put_back(path, change):
    """Read PATH as a JSON object, back it up, apply CHANGE(data) and write it with its mode kept.
    Returns None, or why it was not changed. A file that does not read is never rewritten."""
    stop = pc.person_file_stop(path)
    if stop:
        return f"NOT changed: {stop}"
    data, err = pc.read_json_strict(path)
    if err or not isinstance(data, dict):
        return f"NOT changed: {pc.not_read_said(path, err)}"
    pc.backup(path)
    change(data)
    (pc.write_json_atomic if path == pc.CONFIG else lambda p, d, m: pc.write_person_json(p, d))(
        path, data, os.stat(path).st_mode & 0o777)
    return None


TIMER = "pit-stop-restart.timer"
NOT_OFF = "1. timer: NOT taken off: "      # G12.27: an undo whose first step starts so removed nothing
UNIT_BOUND = 1200 + 90      # the unit's TimeoutStartSec (install_timer writes it), then systemd's own stop time


OFF_WORD = "--timer-is-off"


class NoAnswer(str):
    """What was read where the service manager gave no answer at all: only there does the person's own word
    (OFF_WORD) count, and only for the timer (added to any other words, it is a plain str)."""


class NoScreen(str):
    """G12.36 (row P50): launchd's answer on a Mac account not logged in at the screen (exit 125, "Domain does not
    support specified action"): there is no gui domain, so no job of this file is loaded there, and once the file is
    gone it does not load at the next login either."""


def unit_off(unit, run_cmd):
    """G12.27: ("off" | "run" | "not-off" | "unread", what was read) for UNIT, from is-active and is-enabled, each word
    with its exit code (systemd 255, seen). "run": active, or on its way. Off is both: inactive or failed (exit 3; 4
    where systemd does not know it) and not one to start again: disabled (1), not-found (4), a service's static (0)."""
    said, shown = [], []
    for verb in ("is-active", "is-enabled"):
        r = run_cmd(["systemctl", "--user", verb, unit])
        got = enabled_word(r, unit) if verb == "is-enabled" else None   # G12.77: systemd 252's "no such unit"
        word = got[0] if got else (r.stdout or "").strip() if r else ""
        if not word or len(word.split()) != 1:
            why = f"{unit} could not be read (systemctl --user {verb} " + (
                f"answered exit {r.returncode})" if r else "gave no answer)")
            return "unread", why if word or said else NoAnswer(why)
        said.append((word, r.returncode))
        shown.append(got[2] if got else word)
    act, en = said
    words = f"{unit} is {shown[0]} (exit {act[1]}) and {shown[1]} (exit {en[1]})"
    if act[0] in ("active", "activating", "deactivating", "reloading"):
        return "run", words
    if act not in (("inactive", 3), ("inactive", 4), ("failed", 3)):
        return "unread", words + ", an answer not known here"
    return "off" if en in (("disabled", 1), ("not-found", 4), ("not-found", 1)) or (
        en == ("static", 0) and unit == SERVICE) else "not-off", words


def undo_again():
    """This undo's own command line; where no user bus is named and the account's is there, with its folder named."""
    run_dir = f"/run/user/{os.getuid()}"
    return ("" if on_mac() or os.environ.get("XDG_RUNTIME_DIR") or not os.path.exists(
        os.path.join(run_dir, "systemd", "private")) else f"XDG_RUNTIME_DIR={run_dir} ") + " ".join(
            w for w in setup_again().split(" ") if w != OFF_WORD)


def wait_out_run(in_run, bound):
    """Waits, a line a minute, while IN_RUN() is True, up to BOUND seconds; removes nothing. The first
    line says the longest it can take. "ended", or the words for why not."""
    waited = 0
    try:
        while in_run():
            if waited == 0:
                print(f"    the restart helper is in a run; waiting for it to end (at most {bound} s; nothing is removed "
                      f"while it waits; you can leave with Ctrl-C)", flush=True)
            if waited >= bound:
                return f"the restart helper is still in a run after {bound} s"
            time.sleep(WAIT_STEP)
            waited += WAIT_STEP
            if waited % 60 == 0:
                print(f"    still in a run ({waited} s of at most {bound} s)", flush=True)
    except KeyboardInterrupt:
        return "the restart helper was still in a run when you left"
    return "ended"


def not_off(why):
    """The lines of an undo that did nothing: what was read, that nothing was removed, and the one step. Where the
    service manager gave no answer (row P32): the line that reads the timer, and the person's own word."""
    mac = on_mac()
    where = "a login at this Mac's screen" if mac else "the login that made the timer"
    read = f"launchctl print gui/{os.getuid()}/{LAUNCHD_LABEL}" if mac else f"systemctl --user is-active {TIMER}"
    word = [f"   To read it, from {where}: {read}",
            f"   Where nothing on this machine runs it, that is your own word to give: {undo_again()} {OFF_WORD}"]
    return [f"{NOT_OFF}{why}. Nothing was removed.", *(word if isinstance(why, NoAnswer) else []),
            f"   Run this again once that has ended or can be read: {undo_again()}"]


def on_word(why):
    return f"not read off ({why}); on your word " if why else "stopped and "


def timer_off(run_cmd):
    """G12.27 (row P32): None once the timer setup wrote and its service are read off; otherwise what was read. Only
    the timer is stopped: a stop of the service would end a run wherever it is (Claude Code's update, a plugin update,
    the typing into a person's pane), so a run in flight is waited out. Nothing is removed here."""
    run_cmd(["systemctl", "--user", "stop", "pit-stop-restart.timer"])      # no new run starts
    st, said = unit_off(TIMER, run_cmd)
    if st in ("unread", "run"):
        return said
    stopped = f"{TIMER} is stopped, so no new run starts; "
    last = []

    def in_run():
        last[:] = unit_off(SERVICE, run_cmd)
        return last[0] == "run"
    end = wait_out_run(in_run, UNIT_BOUND)
    if end != "ended":
        return stopped + end
    if last[0] != "off":
        return stopped + last[1]
    run_cmd(["systemctl", "--user", "disable", "--now", "pit-stop-restart.timer"])
    for unit in (TIMER, SERVICE):      # read again: a run started by hand, a stop that did not take
        st, said = unit_off(unit, run_cmd)
        if st != "off":
            return ("" if unit == TIMER else stopped) + said
    return None


def agent_off(run_cmd):
    """G12.27 on a Mac: None once launchd answers 113, not loaded; otherwise what was read. A bootout ends the job's
    run wherever it is, so it is sent only after launchd's own word for the job reads "not running"."""
    job, answer = f"gui/{os.getuid()}/{LAUNCHD_LABEL}", []

    def state():
        r = run_cmd(["launchctl", "print", job])
        answer[:] = [f"answered exit {r.returncode}" if r else "gave no answer"]
        if r and r.returncode == 113:
            return "off"
        if r and r.returncode == 125 and "Domain does not support specified action" in (r.stderr or "") + (r.stdout or ""):
            return "noscreen"
        words = [x.split("=", 1)[1].strip() for x in (r.stdout or "").splitlines() if x.startswith("\tstate = ")] if (
            r and r.returncode == 0) else []
        return "unread" if len(words) != 1 else "idle" if words[0] == "not running" else "run"
    last = []

    def in_run():
        last[:] = [state()]
        return last[0] == "run"
    end = wait_out_run(in_run, RUN_BOUND)
    if end != "ended":
        return end
    if last[0] == "noscreen":   # G12.36 (row P50): nothing to boot out; removing the file is the whole step
        return NoScreen(f"this account is not logged in at this Mac's screen, so launchd has no job of it loaded "
                        f"(launchctl print {answer[0]})")
    if last[0] == "idle":
        run_cmd(["launchctl", "bootout", f"gui/{os.getuid()}", PLIST])
        for _ in range(10):                # bootout is not done when it returns (seen at install)
            if state() == "off":
                return None
            time.sleep(1)
        return f"{LAUNCHD_LABEL} is not read as off after launchctl bootout (launchctl print {answer[0]})"
    said = f"{LAUNCHD_LABEL} could not be read (launchctl print {answer[0]})"
    return None if last[0] == "off" else said if answer[0] == "answered exit 0" else NoAnswer(said)


def undo(ledger=None, run_cmd=None, word=False):
    """Put back what --apply and --fleet changed. Returns the lines to print, one per step. WORD: the person gave
    OFF_WORD; it counts only where the service manager gave no answer about the timer."""
    ledger = ledger or UNDO
    run_cmd = run_cmd or (lambda c: run(c, 30, env=c_locale()))      # its words are read, so in one language
    ledger_there = os.path.lexists(ledger)
    rec = pc.read_json(ledger, {}) if ledger_there else {}
    rec = rec if isinstance(rec, dict) else {}
    out = ["Pit Stop setup --undo" + ("" if rec else " (no record of the first setup here: setup before 0.6.2 kept none; "
                                      "each step says what it could tell)")]
    home = lambda p: p.replace(pc.HOME, "~")            # noqa: E731

    # 1. timer and launcher: only files setup wrote (its record, or Pit Stop's mark); others are named and left (G12.11)
    svc, tmr = os.path.join(UNIT_DIR, "pit-stop-restart.service"), os.path.join(UNIT_DIR, "pit-stop-restart.timer")
    units = [f for f in (svc, tmr) if os.path.exists(f)]
    found = units + ([PLIST] if os.path.exists(PLIST) else [])
    if found and sys.platform == "win32":   # G12.67 (row P143): a home copied from Linux or a Mac; no Unix account call
        kinds = " and ".join(k for k, there in (("systemd (Linux)", units), ("launchd (a Mac)", PLIST in found)) if there)
        out.append(f"1. timer: {', '.join(home(f) for f in found)}: a timer for {kinds}; Windows does not run it, "
                   f"so undo does not switch it off here and leaves {'these files' if len(found) > 1 else 'the file'} "
                   f"as {'they are' if len(found) > 1 else 'it is'}")
    elif units and all(ours(f, ledger) for f in units):
        why = timer_off(run_cmd)
        if why and not (word and isinstance(why, NoAnswer)):
            return out + not_off(why)
        link = os.path.join(UNIT_DIR, "timers.target.wants", TIMER)      # "enable" made it; "disable" takes it off
        if why and os.path.islink(link) and os.readlink(link) == tmr:
            units.append(link)
        for f in units:
            os.remove(f)
        run_cmd(["systemctl", "--user", "daemon-reload"])
        out.append(f"1. timer: {on_word(why)}removed {home(tmr)} and its .service")
    elif units:
        out.append(f"1. timer: {', '.join(home(f) for f in units)} not written by Pit Stop's setup: left as they are. "
                   f"To switch it off: systemctl --user disable --now pit-stop-restart.timer")
    elif os.path.exists(PLIST) and ours(PLIST, ledger):
        why = agent_off(run_cmd)
        if why and not isinstance(why, NoScreen) and not (word and isinstance(why, NoAnswer)):
            return out + not_off(why)
        os.remove(PLIST)
        out.append(f"1. timer: {why}; removed {home(PLIST)}, so it does not load at the next login either"
                   if isinstance(why, NoScreen) else f"1. timer: {on_word(why)}removed {home(PLIST)}")
    elif os.path.exists(PLIST):
        out.append(f"1. timer: {home(PLIST)} not written by Pit Stop's setup: left as it is. "
                   f"To switch it off: launchctl bootout gui/{os.getuid()} {shlex.quote(PLIST)}")
    else:
        out.append("1. timer: none of setup's here")
    others = [h for h in already_scheduled() if h not in (svc, tmr, PLIST) or not ours(h, ledger)]
    # G12.52: where what else runs the helper could not be read, the launcher and restart.json stay, said so (read
    # only where one of them would be removed)
    switch_said = []
    # first the one key --claude-updates set (G6.22), so a file setup wrote reads as setup wrote it
    cu = rec.get("claude_updates") if isinstance(rec.get("claude_updates"), dict) else None
    if cu and "set" in cu:
        d, _ = restart_settings()
        if d is None or d.get("claude_updates") != cu["set"]:
            switch_said.append("2. claude_updates in restart.json: left as you set it since" if d is not None else
                       "2. claude_updates in restart.json: not put back: the file is not there or could not be read")
        else:
            def put_switch(x):
                if cu.get("had"):
                    x["claude_updates"] = cu.get("value")
                else:
                    x.pop("claude_updates", None)
            why = edit_restart(put_switch)
            switch_said.append("2. claude_updates in restart.json: " + (f"NOT put back: {why}" if why else (
                f"back to {json_word(cu.get('value'))}" if cu.get("had") else "removed (it was not set)")
                + " (backed up first)"))
    if (restart_settings()[0] or {}).get("answer_home_trust") is True:       # G4.118: a Yes for fleet mode ends with it
        why = edit_restart(lambda x: x.pop("answer_home_trust", None))
        switch_said.append("2. the home folder answer in restart.json: " + (f"NOT switched off: {why}" if why else
                                                                          "switched off (backed up first)"))
    rj = rec.get("restart_json") if isinstance(rec.get("restart_json"), dict) else None
    rj_ours = bool(rj and os.path.exists(rj.get("path") or "") and sha(rj["path"]) == rj.get("sha256"))
    unread = [u for u in schedule_read()[1] if u not in (svc, tmr, PLIST)] if not others and (
        rj_ours or (os.path.exists(BIN) and ours(BIN, ledger))) else []
    unread_said = (f"whether something else still runs it could not be read: "
                   f"{', '.join(one_line(home(u))[0] for u in unread)}"
                   + (" (a name holds a character shown as \\x and its code)" if any(one_line(u)[1] for u in unread)
                      else ""))
    if os.path.exists(BIN) and not ours(BIN, ledger):
        out.append(f"   launcher {home(BIN)} not written by Pit Stop's setup: left as it is")
    elif os.path.exists(BIN) and others:
        out.append(f"   launcher {home(BIN)} kept: something else still runs it: "
                   f"{', '.join(one_line(home(h))[0] for h in others)}"
                   + (" (a name holds a character shown as \\x and its code)" if any(one_line(h)[1] for h in others) else ""))
    elif os.path.exists(BIN) and unread:
        out.append(f"   launcher {home(BIN)} kept: {unread_said}")
    elif os.path.exists(BIN):
        os.remove(BIN)
        try:
            os.rmdir(os.path.dirname(BIN))                 # only when nothing else is in it
        except OSError:
            pass
        out.append(f"   launcher: removed {home(BIN)}")
    # 2. restart.json
    out += switch_said
    # G12.52: while something else still runs the helper, its settings stay (the launcher's judge and words); where
    # what else runs it could not be read, they stay too, said so, never removed on that answer
    if rj and os.path.exists(rj.get("path") or "") and sha(rj["path"]) == rj.get("sha256") and others:
        out.append(f"2. restart.json: kept {home(rj['path'])}: something else still runs it: "
                   f"{', '.join(one_line(home(h))[0] for h in others)}"
                   + (" (a name holds a character shown as \\x and its code)" if any(one_line(h)[1] for h in others)
                      else ""))
    elif rj and os.path.exists(rj.get("path") or "") and sha(rj["path"]) == rj.get("sha256") and unread:
        out.append(f"2. restart.json: kept {home(rj['path'])}: {unread_said}")
    elif rj and os.path.exists(rj.get("path") or "") and sha(rj["path"]) == rj.get("sha256"):
        os.remove(rj["path"])
        out.append(f"2. restart.json: removed {home(rj['path'])} (setup wrote it; unchanged since)")
    elif rj and os.path.exists(rj.get("path") or ""):
        out.append(f"2. restart.json: kept {home(rj['path'])}: changed since setup wrote it (your settings)")
    else:
        rjp = os.path.join(pc.STATE_DIR, "restart.json")
        out.append(f"2. restart.json: kept {home(rjp)}: not in setup's record" if os.path.exists(rjp)
                   else "2. restart.json: none")
    # 3. config.json
    cfg_changes = {k: rec[k] for k in ("auto_tune", "budget") if isinstance(rec.get(k), dict)}
    if not rec and pc.config().get("auto_tune") is True:
        cfg_changes = {"auto_tune": {"had": False, "set": True}}   # no record: tuning goes back to off, its default
    now_cfg = pc.config()
    theirs = [k for k, v in cfg_changes.items() if "set" in v and now_cfg.get(k, MISSING) != v["set"]]
    cfg_changes = {k: v for k, v in cfg_changes.items() if k not in theirs}

    def put_cfg(d):
        for k, v in cfg_changes.items():
            if v.get("had"):
                d[k] = v.get("value")
            else:
                d.pop(k, None)
    said = [f"{k} left as you set it since ({json_word(now_cfg.get(k, MISSING))})" for k in theirs]
    cf = rec.get("config_file") if isinstance(rec.get("config_file"), dict) else {}
    made_cfg = cf.get("existed") is False and os.path.exists(pc.CONFIG)
    rest = None
    if made_cfg and not theirs:
        rest, err = pc.read_json_strict(pc.CONFIG)
        if not err and isinstance(rest, dict):
            put_cfg(rest)
    cfg_there = pc.file_there(pc.CONFIG)
    if isinstance(cfg_there, pc.Unread):                   # G12.80 (row P265): never "nothing setup changed"
        out.append(f"3. config.json: NOT changed: {pc.not_read_said(pc.CONFIG, cfg_there)}")
    elif made_cfg and (sha(pc.CONFIG) == cf.get("set") or rest == {}):
        os.remove(pc.CONFIG)                               # setup made it and nothing of yours is in it (G12.17)
        out.append(f"3. config.json: removed {home(pc.CONFIG)} (setup made it; nothing of yours was in it)")
    elif cfg_changes and os.path.exists(pc.CONFIG):
        why = _put_back(pc.CONFIG, put_cfg)
        out.append("3. config.json: " + (why or ", ".join(
            [f"{k} {'back to ' + json_word(v.get('value')) if v.get('had') else 'removed (it was not set)'}"
             for k, v in cfg_changes.items()] + said)) + ("; it stays: it holds your settings" if made_cfg else ""))
    else:
        out.append("3. config.json: " + (", ".join(said) if said else "nothing setup changed"))
    # 4. the marketplace entry
    mk = rec.get("marketplace") if isinstance(rec.get("marketplace"), dict) else None
    settings_path = (mk or {}).get("settings") or SETTINGS
    name = (mk or {}).get("name") or own_marketplace()[0]
    cur, cur_err = pc.read_json_strict(settings_path)    # G12.80 (row P265): could not be read is never "gone"
    extra = cur.get("extraKnownMarketplaces") if isinstance(cur, dict) else None
    now_entry = extra.get(name) if isinstance(extra, dict) and name else None
    prior, found = None, bool(mk)
    if mk:
        prior = mk.get("entry")
    elif isinstance(now_entry, dict) and now_entry.get("autoUpdate") is True and not ledger_there:   # G12.42 (row P63)
        for b in sorted(glob.glob(glob.escape(settings_path) + ".bak-pitstop-*"), key=pc.backup_order, reverse=True):   # G3.16
            old = pc.read_json(b, {})
            ent = (old.get("extraKnownMarketplaces") or {}).get(name) if isinstance(old, dict) and isinstance(
                old.get("extraKnownMarketplaces"), dict) else None
            if not (isinstance(ent, dict) and ent.get("autoUpdate") is True):
                prior, found = (ent if isinstance(ent, dict) else None), True
                break
    if isinstance(cur_err, pc.Unread):
        out.append(f"4. marketplace entry{' ' + name if name else ''}: NOT changed: {pc.not_read_said(settings_path, cur_err)}")
    elif mk and name and not isinstance(now_entry, dict):
        # G13.5 (row P179): setup's record holds its change, and the entry is gone: said, never "nothing setup changed"
        out.append(f"4. marketplace entry {name}: gone from {home(settings_path)}; nothing was put back")
    elif not name or not isinstance(now_entry, dict):
        out.append("4. marketplace entry: nothing setup changed")
    elif now_entry.get("autoUpdate") is not True and not mk:
        # G12.47 (rows P72, P105): setup's record holds no change to this entry, so setup wrote nothing there
        out.append(f"4. marketplace entry {name}: no change to it in setup's record; left as it is (autoUpdate "
                   f"{json_word(now_entry.get('autoUpdate', MISSING))})")
    elif "autoUpdate" not in now_entry:
        # G13.5 (row P179): nobody set it: removing and adding the marketplace writes the entry back without it
        out.append(f"4. marketplace entry {name}: the autoUpdate setup wrote is gone (removing and adding the marketplace "
                   f"drops it); nothing was put back")
    elif now_entry.get("autoUpdate") is not True:
        out.append(f"4. marketplace entry {name}: left as you set it since (autoUpdate "
                   f"{json_word(now_entry.get('autoUpdate', MISSING))}); setup wrote true")
    elif not found and ledger_there:
        # G12.42 (row P63): a record that does not hold a change to the entry means setup did not change it
        out.append(f"4. marketplace entry {name}: no change to it in setup's record; left as it is (autoUpdate true)")
    elif not found:
        out.append(f"4. marketplace entry {name}: left ON: no record and no backup shows it before setup; "
                   f"to switch it off, set \"autoUpdate\": false on it in {home(settings_path)}")
    else:
        def put_entry(d):
            ex = d.setdefault("extraKnownMarketplaces", {})
            e = ex.get(name) if isinstance(ex.get(name), dict) else {}
            if prior is None and set(e) <= {"source", "autoUpdate"}:
                ex.pop(name, None)                         # setup made the whole entry: it goes
                if not ex:
                    d.pop("extraKnownMarketplaces", None)
            elif prior is not None and "autoUpdate" in prior:
                e["autoUpdate"] = prior["autoUpdate"]
            else:
                e.pop("autoUpdate", None)
        why = _put_back(settings_path, put_entry)
        out.append(f"4. marketplace entry {name}: " + (why or f"put back as it was before setup in {home(settings_path)} "
                                                       f"(backed up first); Claude Code no longer updates Pit Stop, or any other "
                                                       f"plugin installed from {name}, by itself"))
    # 5. the folders setup tuned
    folders = rec.get("folders") if isinstance(rec.get("folders"), dict) else {}
    if not folders:
        out.append("5. folders: " + ("no record of which folders setup tuned; their two points stay"
                                     if not rec else "setup tuned none"))
    for f, box in sorted(folders.items()):
        sp = os.path.join(f, ".claude", "settings.local.json")
        box = box if isinstance(box, dict) else {}
        pts = box.get("before") if isinstance(box.get("before"), dict) else {}
        # Pit Stop's own last write: daily tuning's profile when there is one, else what setup wrote
        prof = pc.read_json(pc.folder_profile_path(f), {})
        mine = ({pc.WINDOW_ENV: str(prof.get("window")), pc.IDLE_ENV: str(prof.get("idle_point"))}
                if isinstance(prof, dict) and prof.get("window") else box.get("set"))
        now_pts, unread = folder_read(f)
        if unread:                                         # G12.80 (row P265): never "not set" or "gone"
            out.append(foreign(f"5. {home(f)}: {unread}"))
            continue
        if isinstance(mine, dict) and any(str(now_pts.get(k)) != str(mine.get(k)) for k in (pc.WINDOW_ENV, pc.IDLE_ENV)):
            said = ["not set in this folder now" if now_pts.get(k) is None else now_pts.get(k)   # G13.7: never None
                    for k in (pc.WINDOW_ENV, pc.IDLE_ENV)]
            out.append(foreign(f"5. {home(f)}: window and idle point left as you set them since "
                               f"({said[0]}, {said[1]})"))
            continue

        def put_pts(d, pts=pts):
            env = d.setdefault("env", {}) if isinstance(d.get("env", {}), dict) else None
            if env is None:
                return
            for k in (pc.WINDOW_ENV, pc.IDLE_ENV):
                if pts.get(k) is None:
                    env.pop(k, None)
                else:
                    env[k] = pts[k]
            if not env:
                d.pop("env", None)
        why = "its settings file is gone" if pc.file_there(sp) is False else _put_back(sp, put_pts)
        out.append(foreign(f"5. {home(f)}: " + (why or "window and idle point put back as before setup (backed up first)")))
    tuned = sorted(x for x in os.listdir(pc.FOLDERS) if x.endswith(".json")) if os.path.isdir(pc.FOLDERS) else []
    if tuned:
        out.append(f"   daily tuning's own moves stay where they are; its record of each folder: {home(pc.FOLDERS)}")
    # 6. what Pit Stop made that holds nothing of yours goes; history stays, by name (G12.17)
    if os.path.exists(ledger):
        os.remove(ledger)
    gone = []
    for x in ("released.json", "machine-behind.json", "claude-path.json", "status.json"):   # its own readings
        p = os.path.join(pc.STATE_DIR, x)
        if os.path.isfile(p) and not os.path.islink(p):
            os.remove(p)
            gone.append(x)
    looks = [p for p in glob.glob(os.path.join(glob.escape(pc.STATE_DIR), "restart", "state", "*.looked"))
             if os.path.isfile(p) and not os.path.islink(p)]     # the helper's per-session look stamps: no history in them
    for p in looks:
        os.remove(p)
    if looks:
        gone.append(f"{len(looks)} look stamp(s) of the helper (restart/state/*.looked)")
    import restart_at_break as rab
    waits = [p for p in rab.own_hold_files() if os.path.isfile(p) and not os.path.islink(p)]     # G4.106: ours only
    for p in waits:
        os.remove(p)
    if waits:
        gone.append(f"{len(waits)} hold file(s) of the helper ({home(rab.holdfile.folder())}/pit-stop.*.json)")
    if cf.get("existed") is False:                               # a backup of the config.json setup made: only
        for b in sorted(glob.glob(glob.escape(pc.CONFIG) + ".bak-pitstop-*")):   # Pit Stop's keys in it
            data = pc.read_json(b, None)
            if (os.path.isfile(b) and not os.path.islink(b) and isinstance(data, dict)
                    and set(data) <= {"auto_tune", "budget"} and pc.state_name_is_ours(os.path.basename(b))):
                os.remove(b)
                gone.append(os.path.basename(b))
    if gone:
        out.append(f"6. removed what Pit Stop made that held nothing of yours: {', '.join(gone)}")
    names = sorted(x for x in os.listdir(pc.STATE_DIR) if x not in ("config.json", "restart.json")) if os.path.isdir(
        pc.STATE_DIR) else []
    left = [x for x in names if pc.state_name_is_ours(x)]
    others = len(names) - len(left)
    out.append(f"{'7' if gone else '6'}. left in place (history, not settings): "
               + (", ".join(home(os.path.join(pc.STATE_DIR, x)) for x in left) if left else "nothing"))
    if others:   # G12.10: not ours, so never named as Pit Stop's and never offered for deletion
        out.append(f"   Also in {home(pc.STATE_DIR)}: {others} other file(s) or folder(s) this version of Pit Stop "
                   f"did not write; they stay.")
    # the folders this setup made, by the record only, with rmdir only: never a recursive remove (rule 23)
    n = 8 if gone else 7
    for d in sorted((x for x in (rec.get("made_dirs") or []) if isinstance(x, str)), key=len, reverse=True):
        if pc.is_link(d):                    # G13.8: rmdir would take a junction away, and it is not one setup made
            out.append(f"{n}. left {home(d)} in place: it is a link now, not the folder setup made; whoever put it there "
                       "since can remove it, and the folder it leads to was not removed")
            n += 1
            continue
        if not os.path.isdir(d):
            continue
        try:
            os.rmdir(d)
            out.append(f"{n}. removed the folder {home(d)} (setup made it; empty now)")
        except OSError:
            try:
                inside = sorted(os.listdir(d))
            except OSError:
                inside = []
            out.append(f"{n}. kept the folder {home(d)} (setup made it): it holds {len(inside)} item(s): "
                       f"{', '.join(inside[:8])}{', ...' if len(inside) > 8 else ''}")
        n += 1
    # G12.33 (row P46): the backups Pit Stop made outside its own folder, each by its path
    places = [settings_path] + sorted({os.path.join(f, ".claude", "settings.local.json") for f in folders} | {
        os.path.join(d["folder"], ".claude", "settings.local.json")
        for d in (pc.read_json(os.path.join(pc.FOLDERS, x), None) for x in tuned)
        if isinstance(d, dict) and isinstance(d.get("folder"), str)})
    kept = [b for p in places for b in sorted(glob.glob(glob.escape(p) + ".bak-pitstop-*"))
            if re.fullmatch(pc.BAK_TAIL, b[len(p) + len(".bak-pitstop-"):])]   # G3.16: -2, -3 ... too
    for b in kept:
        out.append(foreign(f"   backup Pit Stop made, left in place: {home(b)}"))
    # G12.57: the daily tune keeps no record for undo, so a folder only it wrote keeps Pit Stop's two keys; said, never hidden
    kept = ("   A folder the daily tune changed after setup is not put back: its .claude/settings.local.json keeps "
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW and CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS")
    # G2.44 (row P184): where tuning is still on after the undo, the next tune writes the two keys back: hold the folder first
    out.append(kept + (". Daily tuning is still on here (config.json holds auto_tune true), so the next tune writes them "
                       "back: first add that folder to deny_paths in ~/.claude/pit-stop/restart.json, then remove those two "
                       "there to take your own choice back." if pc.config().get("auto_tune") is True else
                       "; remove those two there to take your own choice back."))
    # rule 8: a foreign file does not stop a leave; the last line says it is done and where what stayed is named
    out.append(f"Done: what Pit Stop's setup changed is put back; anything that stayed is named above. "
               f"To remove Pit Stop itself: claude plugin uninstall windstorm-pit-stop@{name or 'thewindstorm'}")
    return out


MISSING = "<not set>"


def json_word(v):
    return "true" if v is True else "false" if v is False else str(v)


def setups_unit(h):
    """G12.52: whether a schedule found is a unit setup wrote (G12.49: its record holds it, or it carries Pit Stop's
    mark; an earlier version's too), at the path of setup's own unit."""
    return h in (os.path.join(UNIT_DIR, "pit-stop-restart.service"), PLIST) and ours(h)


def fleet_states(hits, darwin):
    """Step 7's read of what schedules the helper (G12.49), read only: (states, notes, steps). STATES: (state, what was
    read, the unit read, whether this run wrote it, who) per schedule; WHO is "setup" for a unit setup wrote, the name
    today's lines give a person's schedule ("a crontab line", its timer's name), or None for one not named; NOTES: the
    person's own additions (warnings); STEPS: the one next step per unit. HITS: what step 6 found ([] when this run
    wrote the timer)."""
    states, notes, steps = [], [], {}
    for h in (hits or [None]):
        if h == "crontab":
            states.append(("running", "a crontab line runs it (read from crontab -l)", None, False, "a crontab line"))
        elif h is None or h in (os.path.join(UNIT_DIR, "pit-stop-restart.service"), PLIST):
            unit = LAUNCHD_LABEL if darwin else "pit-stop-restart.timer"
            st, said = timer_state(unit)
            if st == "running" and (h is None or ours(h)):     # G12.49: a unit setup wrote, read back
                st, read, steps[unit], more = command_read_back(darwin, h is None)
                said, notes = f"{said}; {read}", notes + more
            elif st == "running":           # a person's own file at the path of setup's unit
                notes += [f"   {os.path.basename(h)}'s command is your own: setup did not check what it runs"]
            states.append((st, said, unit, h is None, "setup" if h is None or ours(h) else unit))
        elif one_line(h)[1]:                    # rule 31 (vi): a name not ours never makes a line; no command for it
            states.append(("unread", f"{one_line(h.replace(pc.HOME, '~'))[0]} is not Pit Stop's and its name holds a "
                           f"character that cannot be typed on one line (shown here as \\x and its code); whether it "
                           f"runs is not checked here", None, False, None))
        elif h.endswith(".service"):
            unit = os.path.basename(h)[:-len(".service")] + ".timer"
            st, said = timer_state(unit)
            if st == "unknown":                 # what starts that service was not read
                st, said = "unread", f"what starts {h.replace(pc.HOME, '~')} was not read ({said})"
            elif st == "running":               # G12.49 (c): a person's unit is never called wrong
                notes += own_unit_note(os.path.basename(h))
            states.append((st, said, unit, False, unit))
        else:
            states.append(("unread", f"{h.replace(pc.HOME, '~')} is not Pit Stop's; whether it runs is not checked here",
                           None, False, None))
    return states, notes, steps


OWN_TIMER = "setup's own timer"
NOW = ("running", "not-enabled")             # a timer read as active, enabled or not: it runs the helper now
DOES_NOT = ("differs", "stopped", "unknown")  # read as not starting the helper (else: not checked)


def names_joined(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def take_off_step(carriers):
    """G12.52: the one step for setup's own unit where another schedule is found: undo takes it off and keeps
    restart.json, and setup's next run writes no second schedule. CARRIERS: what runs the helper besides it, or ""."""
    undo = f"{own_command('--undo')}, then this setup again, {give_again(True)}"
    if carriers:
        return f"To take it off, so that {carriers} alone {'runs' if ' and ' not in carriers else 'run'} the helper: {undo}"
    return f"Setup does not write its timer again while another schedule is found. To take it off: {undo}"


def setups_own_line(st, unit, wrote_now, darwin, step, carriers):
    """G12.52, more than one schedule and one runs the helper: the line for setup's own unit that does not start the
    launcher, or runs now but will not start again, with its one step, never opening with "Fleet mode is NOT set up"
    (the closing sentence carries the whole)."""
    if st == "differs":
        step = take_off_step(carriers) if step == rewrite_step() else step
        return f"   {OWN_TIMER}: it runs, but its service does not start the launcher (the line above). {step}"
    if st == "cmd-unread":
        return (f"   {OWN_TIMER}: it runs, but the command its service holds could not be read (the line above), so "
                f"it is not said to start the launcher. {step}")
    return f"   {OWN_TIMER}: " + fleet_stop_line(st, unit, wrote_now, darwin, step,
                                                 take_off_step(carriers)).split(": ", 1)[1]


def closing_line(states, own_said):
    """G12.52: the one sentence true of the whole when more than one schedule is found and one runs the helper: what
    runs it now first, then what does not and what was not checked; with two or more running now, that one is
    enough and the step that takes setup's own timer off (OWN_SAID: its line, with that step, is printed above)."""
    name = lambda who: OWN_TIMER if who == "setup" else who
    now = [name(w) for st, *_, w in states if st in NOW]
    parts = [f"{name(w)} will not start again after a restart" for st, *_, w in states if st == "not-enabled" and w]
    parts += [f"{name(w)} does not start the helper" + (" (its line and step are above)" if w == "setup" else "")
              for st, *_, w in states if st in DOES_NOT and w]
    parts += [f"whether {name(w)} starts it is not checked (the line above)"
              for st, *_, w in states if st not in NOW and st not in DOES_NOT and w]
    unnamed = sum(1 for st, *_, w in states if st not in NOW and not w)
    if unnamed:
        parts.append(f"{unnamed} other schedule(s) found are not checked (the lines above)")
    head = (f"{now[0]} runs the helper" if len(now) == 1 else
            f"{names_joined(now)} each run the helper now, so {len(now)} schedules run it")
    line = "   fleet mode is set up: " + head + "".join("; " + p for p in parts)
    if len(now) > 1:            # two runs can act on one session at the same break: one schedule is enough
        others = [n for n in now if n != OWN_TIMER]
        steady = [name(w) for st, *_, w in states if st == "running" and w != "setup"]   # they start after a restart
        line += ". One schedule is enough."
        if OWN_TIMER in now and (own_said or steady):
            line += (f" The step that takes {OWN_TIMER} off is above." if own_said else
                     f" To take {OWN_TIMER} off, so that {names_joined(steady)} alone "
                     f"{'runs' if len(steady) == 1 else 'run'} the helper: {own_command('--undo')}, then this setup "
                     f"again, {give_again(True)}.")
            line += f" Taking off {names_joined(others)} instead is yours to do, in your own schedule."
        elif OWN_TIMER in now:          # the others will not start again after a restart: setup's own stays
            line += f" Taking off {names_joined(others)} is yours to do, in your own schedule."
        else:
            line += " Taking one off is yours to do, in your own schedule."
    return line


def say_fleet_states(states, notes, steps, darwin, reached=None):
    """Prints step 7's finding from fleet_states: what was read, the person's own additions, then "fleet mode is set
    up" with the first look, or the one next step. True when set up (a schedule read as running). The same words on
    the plan and when applied (G12.52). More than one schedule found: no step for setup's own unit makes a second
    schedule or says setup writes its timer again; where one runs the helper, setup's own unit gets its line and
    step when it is not read as starting the launcher, and one closing sentence names what runs the helper first.
    REACHED: reach()'s answer and the number of sessions (G12.97): with sessions running and none reached, the words
    "fleet mode is set up" are never printed."""
    for st, said, *_ in states:
        print(f"   the timer: {said}")
    for line in notes:
        print(line)
    running = [s for s in states if s[0] == "running"]
    if reached:
        for line in reach_lines(*reached):
            print(foreign(line))
    if running and reached and reached[1] and not reached[0]:
        print("   Fleet mode is NOT of use yet: the timer runs, and the helper reaches none of the running sessions (each "
              "with its reason above). Mend that, then run this setup again.")
        return False
    if running and len(states) > 1:
        own_said = False
        for st, said, unit, wrote_now, who in states:
            if who == "setup" and st != "running":
                carriers = names_joined([OWN_TIMER if w == "setup" else w for s2, *_, w in states
                                         if s2 in NOW and w != "setup"])
                print(setups_own_line(st, unit, wrote_now, darwin, steps.get(unit), carriers))
                own_said = True
        print(closing_line(states, own_said))
    elif running:
        print("   fleet mode is set up")
    if running:
        print(f"   First look at what it would do: {helper_command()}")
        return True
    for st, said, unit, wrote_now, who in states:
        print(fleet_stop_line(st, unit, wrote_now, darwin, steps.get(unit),
                              take_off_step("") if who == "setup" and len(states) > 1 else None))
    return False


def fleet_writes(a, sessions, servers, best, closed, read=True, herdr=None):
    """Fleet mode's steps 4 to 6 (the launcher, restart.json, the timer): (placed, hits). placed: True, False (no
    timer made; step 6 says why) or "refused" (G12.62). An OSError of a write is left to the caller (G12.63)."""
    print(f"4. launcher: {BIN}")
    if os.path.exists(BIN) and not ours(BIN):
        print(f"   {BIN} exists and is not Pit Stop's: left as it is")
    elif a.apply:
        chain = missing_chain(os.path.dirname(BIN))
        note_made(chain)
        os.makedirs(os.path.dirname(BIN), exist_ok=True)
        FLEET_MADE.extend(reversed(chain))
        shutil.copyfile(os.path.join(os.path.dirname(os.path.abspath(__file__)), "launcher.py"), BIN)
        os.chmod(BIN, 0o755)
        FLEET_MADE.append(BIN)
        keep_record(BIN)
    rj = os.path.join(pc.STATE_DIR, "restart.json")
    if os.path.exists(rj):
        # G12.34 (row P47): the step above may have changed this file's mode, so it is not "exactly as it is"
        bent = any(x.startswith((f"   closed {rj.replace(pc.HOME, '~', 1)}: ", f"   would close {rj.replace(pc.HOME, '~', 1)}: "))
                   for x in closed)
        kept = f"its settings kept (only its mode {'was' if a.apply else 'would be'} changed, above)"
        print(f"5. {rj}: exists, " + ("left as it is but for one key" + (f"; {kept}" if bent else "") + ":" if a.claude_updates
                                      else kept if bent else "left exactly as it is"))
        if a.claude_updates:
            print(switch_updates_on(a.apply))
        mine, _ = restart_settings()
        if mine and mine.get("allow_names"):
            import needs_you as ny
            held = servers.get(mine.get("tmux_socket"), set())
            for line in ny.allow_list_lines(ny.off_allow_list(sessions, mine, lambda s: session_tty(s.get("pid")) in held)):
                print(foreign(f"   {line}"))
    else:
        # G4.79: the run interval goes beside setup's own timer, and only where step 6 places it (nothing else
        # schedules the helper and that could be read): another tool's interval is not known here
        h0, u0, _ = schedule_read(cron_none_said=a.crontab_has_no_pit_stop_line)
        every = max(2, min(a.interval, 30)) if not h0 and not u0 else None
        print(f"5. {rj}: new, with " + (f"tmux_socket = {best!r} and " if read else "")
              + (f"herdr = {herdr!r} (it may type into the Herdr panes above) and " if herdr else "")
              + f"plugin_updates = {a.plugin_updates!r}"
              + (" and claude_updates = 'auto'" if a.claude_updates else "")
              + (f" and run_every_min = {every}" if every else "") + " (add allow_names, "
              f"deny_names, deny_name_globs or deny_paths there to keep sessions out)")
        if not read:   # G12.37 (row P51): no server was read holding a running session, so none is written
            print("   tmux_socket is not set: no tmux server setup read holds a running session"
                  + (" (and it could not ask every server, above)" if TMUX_UNASKED else "")
                  + ", so the helper asks the default server. If your sessions run in another server, put its name "
                  f'(the NAME of tmux -L NAME) in that file by hand, as {{"tmux_socket": "NAME"}}, then run this setup again.')
        if a.apply:
            pc.write_json_atomic(rj, {**({"tmux_socket": best} if read else {}), **({"herdr": herdr} if herdr else {}), "allow_names": [], "deny_names": [],
                                      "deny_name_globs": [], "deny_paths": [], "plugin_updates": a.plugin_updates,
                                      **({"claude_updates": "auto"} if a.claude_updates else {}),
                                      **({"run_every_min": every} if every else {})})
            FLEET_MADE.append(rj)
            note(UNDO, "restart_json", {"path": rj, "sha256": sha(rj)})
    for line in home_lines(sessions):       # G4.118: asked once, here; nothing is switched on by it
        print(line)
    hits, unread, said = schedule_read(cron_none_said=a.crontab_has_no_pit_stop_line)
    placed = True
    for f in mac_systemd_files():     # G12.76: named, never taken for what runs the helper here
        print(foreign(f"   {f.replace(pc.HOME, '~')}: a systemd unit file, which macOS does not run: left as it is"))
    if hits:
        print("6. timer: something already schedules the restart helper; nothing changed:")
        for h in hits:
            shown, bent = one_line(h)
            print(f"     {shown}" + (" (its name holds a character shown as \\x and its code)" if bent else ""))
        theirs = [h for h in hits if not setups_unit(h)]     # G12.52: never for a unit setup wrote
        runs = [already_that_command(h) for h in theirs]
        if not theirs:
            print("   It is Pit Stop's own timer, written by setup: nothing to change there.")       # G12.32
        elif "differs" in runs:
            print(f"   To follow plugin updates by itself, make its command: {helper_command('--live')}")
        elif "unread" in runs:
            print("   Its command could not be read here, so whether it already is the one that follows plugin updates "
                  "is not known.")
        else:
            print("   Its command is already the one that follows plugin updates: nothing to change there.")
    elif unread:      # rule 6: what could not be read is not "none there"; never a second schedule
        placed = False
        files = [u.replace(pc.HOME, "~") for u in unread if u != "crontab"]
        print("6. timer: not checked, so no timer is made (never a second schedule):")
        for f in files:
            named, bent = one_line(f)                  # rule 31 (vi): a name not ours never makes a line
            if bent:
                print(f"   {named} could not be read here; what it runs is not known. Its name holds a character that "
                      f"cannot be typed on one line (shown here as \\x and its code). It is in your own folder: rename or "
                      f"remove it there, then run this setup again.")
                continue
            shown = "~/" + shlex.quote(f[2:]) if f.startswith("~/") else shlex.quote(f)   # rule 31 (iv): a name not ours
            print(f"   {f} could not be read here; what it runs is not known. It is in your own folder. To see why, run:")
            print(f"   ls -l {shown}")
            print("   Once you can read it, run this setup again.")
        if "crontab" in unread:
            print(f"   your crontab: {said}, which is not the answer Pit Stop knows as \"none\". Run this yourself:")
            print("   crontab -l")
            print("   If it shows no line with pit-stop-restart or restart_at_break.py, run this setup again with "
                  "--crontab-has-no-pit-stop-line.")
    else:
        print("6. timer:")
        placed = install_timer(max(2, min(a.interval, 30)), a.apply)
    return placed, hits


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--fleet", action="store_true")
    ap.add_argument("--undo", action="store_true")
    ap.add_argument(OFF_WORD, action="store_true", help="with --undo: your own word that nothing runs the timer")
    ap.add_argument("--no-auto-tune", action="store_true")
    ap.add_argument("--no-tune-now", action="store_true")
    ap.add_argument("--no-self-update", action="store_true")
    ap.add_argument("--interval", type=int, default=5)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--budget", choices=op.BUDGETS)
    ap.add_argument("--plugin-updates", choices=("pit-stop", "all", "off"), default="pit-stop")
    one = ap.add_mutually_exclusive_group()
    one.add_argument("--leave-out", nargs="?", const="", metavar="NAME", help="leave one session out of fleet mode's restarts")
    one.add_argument("--leave-in", nargs="?", const="", metavar="NAME", help="take it back")
    one.add_argument("--home-folder", choices=("on", "off"), help="let fleet mode answer Claude Code's folder question for a "
                     "session it restarted in your home folder (on), or never (off, as it is until you say so)")
    ap.add_argument("--claude-updates", choices=("auto",),
                    help="fleet mode: let the helper run Claude Code's update at a quiet time")
    ap.add_argument("--crontab-has-no-pit-stop-line", action="store_true",
                    help="you ran crontab -l and it shows no Pit Stop line: fleet setup may make its timer")
    a = ap.parse_args()
    if a.leave_out is not None or a.leave_in is not None:
        code, lines = leave((a.leave_out if a.leave_out is not None else a.leave_in).strip(), a.leave_out is not None)
        print("\n".join(lines))
        return code
    if a.home_folder:                 # G4.118: the person's word, as above
        code, line = home_folder(a.home_folder == "on")
        print(line)
        return code
    if a.timer_is_off and not a.undo:
        ap.error(f"{OFF_WORD} goes with --undo; nothing was done")
    if a.undo:
        said = undo(word=a.timer_is_off)
        for line in said:
            print(line)
        return 1 if any(x.startswith(NOT_OFF) for x in said) else 0
    if a.fleet and sys.platform == "win32":   # W4: in Pit Stop's own words, never another system's
        print(f"Pit Stop setup: {FLEET_WIN_SAID} The rest of setup runs as it would without --fleet.")
        a.fleet = False
        a.fleet_off_on_windows = True
    stop = timer_value_stop(sys.executable, on_mac()) if a.fleet else None
    if stop:      # G12.48: before the first write
        print(f"Pit Stop setup: {stop}")
        return 1 if a.apply else 0
    if a.apply:   # before anything is written: what this setup will make that was not here (G12.17)
        made = missing_chain(pc.STATE_DIR)
        cfg_was = os.path.lexists(pc.CONFIG)
        note_made(made)
        note(UNDO, "config_file", {"existed": cfg_was})
    word = "DOING" if a.apply else "PLAN (nothing is changed; add --apply)"
    # G9.19 (row P209): the plan runs no other program; `claude agents` can reach Anthropic and rewrite ~/.claude.json
    sessions, source = pc.live_sessions(use_cli=a.apply)
    not_read = pc.CLI_NOT_READ if source == "not read" else None
    if source == "not read" and not not_read:
        not_read = PLAN_NOT_READ          # P227: its own words where it asked no other program
    try:
        import install_method as im
        mach = im.machine(os.getcwd(), write=a.apply, path_env=os.environ.get("PATH", os.defpath))
        said = [f"  {line}" for line in im.describe(mach)] + [keep_claude(a.apply)]
    except Exception as e:
        mach = None
        said = [f"  (could not read how Claude Code is installed here: {type(e).__name__})"]
    newest = pc.newest_or_unknown(pc.newest_local_version() or (mach or {}).get("installed"), sessions)
    behind = [s for s in sessions if newest and s.get("version") and pc.vkey(s["version"]) < pc.vkey(newest)]
    print(f"Pit Stop setup: {word}")
    print((f"  {not_read}" if source == "not read" else    # G6.35: never "found 0"
           f"  found {len(sessions)} running session(s) (from {source}){pc.unread_said(pc.UNREAD_PIDS)}")
          + f"; newest installed Claude Code: {newest or pc.COULD_NOT_TELL}; {len(behind)} behind it")
    for line in said + update_switch_lines(mach, a.fleet and a.claude_updates):
        print(line)
    if a.claude_updates and not a.fleet:
        print(CLAUDE_UPDATES_WIN_SAID if getattr(a, "fleet_off_on_windows", False) else   # G6.32: the real cause
              "  --claude-updates needs --fleet (the fleet helper runs the update): nothing switched on")
    if mach and not mach.get("restart_ok"):
        print("  NOTE: Claude Code's /restart works only with Anthropic's native installer on macOS or Linux (not WSL), so "
              "Pit Stop cannot restart sessions onto a new version here; holding refreshes for a break and tuning work.")

    budget = a.budget or (pc.config().get("budget") if pc.config().get("budget") in op.BUDGETS else None) or "balanced"
    if a.no_auto_tune:      # G12.39 (row P58): what config.json holds, never what the flag's name suggests
        held, unread = pc.read_json_strict(pc.CONFIG)
        tuning = ("setting left as it is (--no-auto-tune): " + (
            "config.json could not be read" if unread or not isinstance(held, dict) else
            "auto_tune true, so daily tuning stays ON" if held.get("auto_tune") is True else
            f"auto_tune {json_word(held.get('auto_tune', MISSING))}, so daily tuning is off"))
    else:
        tuning = "ON (auto_tune: true), daily"
    print("1. Tuning: " + tuning
          + f"; usage budget: {budget}" + ("" if a.budget else " (change it with --budget economy|balanced|roomy)"))
    print("   " + TAKE_BACK_SAID)     # G2.44 (row P184): the way back to the person's own /autocompact choice, in its order
    if a.apply and (a.budget or not a.no_auto_tune):
        cfg, err = pc.read_json_strict(pc.CONFIG)
        if isinstance(err, pc.Unread):                     # G12.80 (row P265)
            print(f"   NOT changed: {pc.not_read_said(pc.CONFIG, err)}")
        elif err or not isinstance(cfg, dict):
            print(f"   NOT written: {pc.CONFIG} does not read as a JSON object ({err or 'not an object'}); fix it and run again")
        else:
            if not a.no_auto_tune:
                note(UNDO, "auto_tune", {"had": "auto_tune" in cfg, "value": cfg.get("auto_tune")})
                wrote(UNDO, "auto_tune", True)
                cfg["auto_tune"] = True
            if a.budget:
                note(UNDO, "budget", {"had": "budget" in cfg, "value": cfg.get("budget")})
                wrote(UNDO, "budget", a.budget)
                cfg["budget"] = a.budget
            pc.write_json_atomic(pc.CONFIG, cfg)
            wrote(UNDO, "config_file", sha(pc.CONFIG))

    folders = sorted({s.get("cwd") for s in sessions if s.get("cwd")} | {os.getcwd()})
    if a.no_tune_now:
        print("2. Tune now: skipped (--no-tune-now)")
    else:
        # G2.31 (row P57): the folders daily tuning leaves out are left out here too
        # G2.29 (row P38): a folder under a held path too; with the held folders not known, none is written
        tcfg, (held, why) = pc.config(), pc.held_paths()
        out_ = {d: "not in config.json's tune_folders list" for d in folders if not pc.tune_wanted(d, tcfg)}
        for d in folders:
            said = f"restart.json could not be read ({why}), so the held folders are not known" if why else \
                pc.held_why(d, held)
            if said:
                out_[d] = said
        folders = [d for d in folders if d not in out_]
        print(f"2. Tune now: {len(folders)} folder(s)")
        for d, said in sorted(out_.items()):
            print(foreign(f"   {d.replace(pc.HOME, '~')}: left out: {said}; nothing written"))
        for d in folders:
            if not os.path.isdir(d):
                continue
            try:
                m = op.analyze(d, a.days)
            except Exception as e:
                print(f"   {d.replace(pc.HOME, '~')}: could not read its history ({type(e).__name__}); left as it is")
                continue
            if not m["transcripts"]:
                print(f"   {d.replace(pc.HOME, '~')}: no history in {a.days} days; left as it is")
                continue
            rec = op.recommend(m, budget=budget)
            print(f"   {d.replace(pc.HOME, '~')}: idle point {pc.fmt_k(m['current_idle_point'] or pc.IDLE_DEFAULT)} -> "
                  f"{pc.fmt_k(rec['idle_point'])}, window {pc.fmt_k(m['current_window'])} -> {pc.fmt_k(rec['window'])}"
                  f"  ({m['compactions']} compactions, {m['compactions_when']['mid_task']} mid-task"
                  + (f"; {rec['usage_class']} use" if rec.get("usage_class") in ("heavy", "very heavy") else "")
                  + (f"; about {int(rec['est_read_saving'] * 100)}% fewer cache reads" if rec.get("est_read_saving", 0) >= 0.05
                     else f"; about {int(-rec['est_read_saving'] * 100)}% more cache reads" if rec.get("est_read_saving", 0) <= -0.05
                     else "")
                  + ")")
            if a.apply:
                before, unread = folder_read(d)
                if unread:                                 # G12.80 (row P265): nothing recorded, backed up or written
                    print(f"     {unread}")
                    continue
                try:
                    note(UNDO, "folders", {"before": before}, sub=os.path.abspath(d))
                    s, _, _ = op.apply(d, rec, m)
                    wrote(UNDO, "folders", folder_points(d), sub=os.path.abspath(d))
                    pc.prune_backups(s)
                except SystemExit as e:
                    print(f"     {e}")
        print("   New points take effect at each session's next start (a pit-stop restart counts).")

    print("3. Pit Stop's own updates: " + ("left as they are (--no-self-update)" if a.no_self_update
                                          else self_update(a.apply, ledger=UNDO if a.apply else None)))

    print("Write access for other accounts (an earlier setup under an open umask):")
    closed = close_open(a.apply)
    for line in closed:
        print(line)

    if not a.fleet:
        print(f"Fleet mode: {FLEET_WIN_SAID}" if sys.platform == "win32" else
              "Fleet mode: not asked for. If you run several sessions in tmux, add --fleet to see that plan.")
        return 0
    print("Fleet mode:")
    if not pc.on_path("tmux"):
        # not "Nothing done": with --apply the steps above have written
        print("  tmux is not installed or not on PATH: fleet mode needs it. Fleet mode: nothing of it was made.")
        return 1
    # rule 8 and rule 11 (G12.20): the launcher's own check comes FIRST too, so a stop has made nothing
    import launcher as ln
    root, why = ln.find(pc.CLAUDE_DIR)
    if not root and why != "unreadable":
        there = already_scheduled()     # it skips a file it cannot read: Pit Stop's own names are added by path
        mac_units = mac_systemd_files()   # G12.76: on a Mac named as such below, never read as an earlier install
        there += [f for f in (os.path.join(UNIT_DIR, "pit-stop-restart.service"), PLIST)
                  if os.path.lexists(f) and f not in there and f not in mac_units]
        print(f"  check: the launcher a timer runs would run nothing: {ln.SAY[why]}.")
        print(f"  Fleet mode is NOT set up: nothing of it was made or changed. Install Pit Stop from its marketplace "
              f"(claude plugin install windstorm-pit-stop@{own_marketplace()[0] or 'thewindstorm'}), then this setup again.")
        for h in there:
            print(foreign(f"  Left as it is, from an earlier install: "
                          f"{'your crontab' if h == 'crontab' else h.replace(pc.HOME, '~')}: " + LEFT_SAYS[what_it_runs(h)]))
        for f in mac_units:
            print(foreign(f"  {f.replace(pc.HOME, '~')}: a systemd unit file, which macOS does not run: left as it is"))
        return 1 if a.apply else 0
    servers = tmux_servers()
    ttys = {session_tty(s.get("pid")) for s in sessions} - {None}
    best, holding = server_of(servers, ttys)   # G12.37 (row P51): no server read holding them, no server written
    in_tmux = len(ttys & set().union(*servers.values())) if servers else 0
    rj_there = os.path.exists(os.path.join(pc.STATE_DIR, "restart.json"))
    if len(holding) > 1:
        each = ", ".join(f"{n or 'default'} ({len(servers[n] & ttys)})" for n in holding)
        print(f"  {in_tmux} of {len(sessions)} session(s) run in tmux, in {len(holding)} servers: {each}")
        if not rj_there:   # G12.78: fleet mode serves one server, and setup does not pick one for the person
            print("  Fleet mode serves one tmux server, and setup cannot tell which: tmux_socket is not set and "
                  "nothing of fleet mode was made or changed. Write the server's name into "
                  f"{os.path.join(pc.STATE_DIR, 'restart.json').replace(pc.HOME, '~', 1)} as "
                  '{"tmux_socket": "NAME"} (null for the default server), then run this setup again.')
            return 1 if a.apply else 0
    else:
        print(f"  {in_tmux} of {len(sessions)} session(s) run in tmux" + (f" (server: {best or 'default'})" if holding else ""))
    all_ttys = set().union(*servers.values()) if servers else set()
    word = herdr_word()              # G12.96 (row P368): sessions in Herdr panes are asked for as those in tmux are
    kept = restart_settings()[0] if rj_there else None
    by_itself = kept is not None and kept.get("herdr") is None and word is True      # G4.154: as the helper will
    in_herdr = herdr_sessions(sessions, all_ttys, word, by_itself)
    if in_herdr:
        print(f"  {len(in_herdr)} of {len(sessions)} session(s) run in Herdr panes, in no tmux pane")
    elif word and len(ttys & all_ttys) < len(sessions) and not herdr_answered():
        print("  Herdr is here, and setup could not ask it for its panes; the sessions in them, if any, are not counted above")
    if in_herdr and kept is not None and not kept.get("herdr") and not by_itself:
        said = "has no \"herdr\", and the helper does not find herdr by itself" if kept.get("herdr") is None else "keeps Pit Stop out of Herdr"
        print(f"  {os.path.join(pc.STATE_DIR, 'restart.json').replace(pc.HOME, '~', 1)} {said}, and setup "
              f"never rewrites that file. To have those sessions restarted too, put this in it: \"herdr\": {json.dumps(word)}")
    if TMUX_UNASKED:   # G12.37: a server that is there but did not answer is named, never left out without a word
        print("  setup could not ask " + ", ".join(f"the tmux server {n or 'default'} ({said})" for n, said in TMUX_UNASKED)
              + "; the sessions in it, if any, are not counted above")
    mine = restart_settings()[0] if rj_there and holding else None
    if mine is not None and not servers.get(mine.get("tmux_socket"), set()) & ttys:
        # G12.78 (row P210): fleet setup never ends with a timer that sees no session; the person's file is never rewritten
        sock, where = mine.get("tmux_socket"), " or ".join(repr(n) if n else "null" for n in holding)
        print(f"  {os.path.join(pc.STATE_DIR, 'restart.json').replace(pc.HOME, '~', 1)} names tmux_socket = "
              f"{json.dumps(sock)} ({sock or 'the default server'}), which holds none of the {len(ttys)} running "
              f"session(s) in tmux; they run in {' and '.join(n or 'default' for n in holding)}. The helper would "
              f"restart nothing there. Nothing of fleet mode was made or changed, and that file is left as it is. To "
              f'mend it, set "tmux_socket" in it to {where} by hand, then run this setup again.')
        return 1 if a.apply else 0
    # G12.61 (row P122): before the first fleet write, where setup's own timer would be placed, ask the service manager
    h_first, u_first, _ = schedule_read(cron_none_said=a.crontab_has_no_pit_stop_line)
    if not h_first and not u_first:
        silent = manager_silent(on_mac(), max(2, min(a.interval, 30)))
        if silent:
            print(f"  check: the service manager gave no answer: {silent[0]}.")
            print(f"  Fleet mode is NOT set up: nothing of it was made or changed. {silent[1]}")
            return 1 if a.apply else 0
    FLEET_MADE.clear()
    try:
        placed, hits = fleet_writes(a, sessions, servers, best, closed, read=bool(holding), herdr=word if in_herdr else None)
    except OSError as e:   # G12.63 (row P124): a failed write is a named stop, never a traceback
        f = e.filename if isinstance(e.filename, str) else "a file"
        print(f"   {f.replace(pc.HOME, '~', 1)} could not be written ({e.strerror or type(e).__name__}).")
        print("   Written so far: " + (", ".join(x.replace(pc.HOME, "~", 1) for x in FLEET_MADE) if FLEET_MADE
                                       else "nothing of fleet mode") + ".")
        print("   Fleet mode is NOT set up." + (f" To take off what was written: {own_command('--undo')}" if FLEET_MADE
                                               else " Once that file can be written, run this setup again."))
        return 1
    if placed == "unknown":   # G12.62: the start answered no and the read-back gave no answer: not refused, not set up
        print("   Fleet mode: asked for, not checked: whether the timer was started is not known (the line above). "
              "Nothing more was made; run this setup again to read it.")
        return 1
    if placed == "refused":   # G12.62 (row P123): what it left and the way off; never the command refused again
        print("   Fleet mode is NOT set up: the start was refused (the line above). Left on disk: "
              + ", ".join(x.replace(pc.HOME, "~", 1) for x in FLEET_MADE)
              + f". setup --undo removes them: {own_command('--undo')}")
        return 1
    if not placed:
        print("   Fleet mode is NOT set up: no timer was made; step 6 says why and the next step.")
        return 1 if a.apply else 0
    # G12.97 (row P369): the settings as they stand, or as the plan would write them
    cfg = restart_settings()[0] if os.path.lexists(restart_json()) else {
        **({"tmux_socket": best} if holding else {}), **({"herdr": word} if in_herdr else {})}
    n, missed = reach(sessions, cfg, servers.get((cfg or {}).get("tmux_socket"), set()), all_ttys, in_herdr)
    reached = (n, len(sessions), missed) if sessions and cfg is not None else None
    # rule 8 (G12.20): the last act is the same check again (a row can go between the two); "set up" and 0 only then
    root, why = ln.find(pc.CLAUDE_DIR)
    if root and not a.apply:
        print(f"7. check: the launcher the timer runs finds Pit Stop at {root.replace(pc.HOME, '~')}")
        darwin = on_mac()
        # G12.52: when a schedule found is a unit setup wrote, the plan reads every schedule found as applying does
        states, notes, steps = fleet_states(hits, darwin) if any(setups_unit(h) for h in hits) else ([], [], {})
        if states:
            say_fleet_states(states, notes, steps, darwin, reached)
        else:
            for line in reach_lines(*reached) if reached else ():
                print(foreign(line))
            print(f"   First look at what it would do: {helper_command()}")
        return 0
    if root:
        print(f"7. check: the launcher the timer runs finds Pit Stop at {root.replace(pc.HOME, '~')}")
        darwin = on_mac()
        return 0 if say_fleet_states(*fleet_states(hits, darwin), darwin, reached) else 1
    print(f"7. check: the launcher the timer runs would run nothing: {ln.SAY[why]}.")
    if why == "unreadable":
        print("   Not checked, so fleet mode is not said to be set up; the timer's next pass reads the list again.")
    else:
        print(f"   Fleet mode is NOT set up: the timer needs Pit Stop installed from its marketplace "
              f"(claude plugin install windstorm-pit-stop@{own_marketplace()[0] or 'thewindstorm'}), then this setup again.")
    return 1 if a.apply else 0


if __name__ == "__main__":
    sys.exit(main())

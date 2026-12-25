#!/usr/bin/env python3
"""Pit Stop: the short list of what needs a person.

  needs_you.py            print it now (reads only; writes nothing; may ask
                          Anthropic's download server for the newest version
                          number, see install_method.py)
  needs_you.py --write    also keep ~/.claude/pit-stop/needs-you.md up to date
                          (in fleet mode the restart helper does this about
                          once an hour, and tells notify_command when the
                          list changes)

Pit Stop looks at every session every few minutes and mostly finds nothing to
do. What it cannot fix by itself used to scroll past in a log. This is that,
as a list:
  - WAITING FOR YOU: a session that has had a question or a permission prompt
    on screen for 2 hours or more. Only you can answer it.
  - CANNOT BE UPDATED: a session that has been behind the newest Claude Code
    for a day or more, and the reason (not on the list the helper may touch;
    background jobs that never stop; no break the helper could use).
  - LEFT OUT BY A LIST WRITTEN BY HAND: allow_names in restart.json holds names,
    and a running session the helper can reach has not been on it for a day.
  - NOT LOADED: sessions that started before the plugin was installed or last
    updated, so they run old hooks or none.
  - THIS MACHINE'S CLAUDE CODE: behind the newest release for a day or more,
    however it was installed (native, npm, Homebrew, WinGet, apt/dnf/apk, mise,
    asdf, nix), with what holds it and the one command that moves it.
  - THE HELPER'S LAST RUN: the timer or launch agent setup wrote failed at its
    last run, or how that run ended could not be read.
  - WRITABLE BY ANOTHER ACCOUNT: what Pit Stop wrote, or a folder on the way
    to what it runs, that another account can reach and write by the
    permission bits (an earlier setup under a wide-open umask; access lists
    are not read). Repeated here until it is closed.
Names, versions and durations only: nothing a session says or shows is read
out. Standard library only.
"""
import sys
if sys.version_info < (3, 9):   # row P66: the floor, read before anything else; the file parses on 3.6
    sys.exit("Pit Stop: this Python is %d.%d.%d, and Pit Stop needs 3.9 or newer; it did nothing." % sys.version_info[:3])
import glob
import json
import os
sys.dont_write_bytecode = True   # rule 23: no __pycache__ beside the plugin's code (G12.9)
os.umask(os.umask(0) | 0o022)   # rule 28: nothing we make has group or other write (G12.12)
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pitstop_common as pc  # noqa: E402

OUT = os.path.join(pc.STATE_DIR, "needs-you.md")
NO_RESTART = "asked to restart and did not"      # G4.64
TRUST_CODES = {"untrusted": "its folder is not marked trusted", "unread": "its folder's trust could not be read"}   # G4.53
NO_BREAK = ("the helper found no break it could use when it last looked; its log says why "
            "(~/.claude/pit-stop/restart/restart.log)")
NOT_LOOKED = ("the helper has not looked at this session since it fell behind; /pit-stop checkup says whether the "
              "helper runs on this machine")
LOOK_UNREAD = ("whether the helper has looked at this session could not be read (~/.claude/pit-stop/restart/state); "
               "/pit-stop checkup says whether the helper runs on this machine")
NOT_LISTED = "not on the list the helper may touch"
WAITING_AFTER = 2 * 3600
STUCK_AFTER = 24 * 3600
EVERY = 3600
OFF_LIST_AFTER = 7 * 86400
MACHINE_NAME = "(this machine's Claude Code)"
ALLOW_NAME = "(sessions not on allow_names)"
OPEN_NAME = "(writable by another account)"
RUN_NAME = "(the restart helper's last run)"


BOX_CODE = "its input box"
HELD_NAME = "(no session is restarted for now)"
LOGIN_CODE = "it started before the login changed"      # G4.104


def _rab():
    import restart_at_break as rab   # reads its own options from sys.argv; imported late on purpose
    return rab


def off_allow_list(sessions, cfg, reached, now=None):
    """G8.10 (row P96): names of the running sessions a hand-written allow_names leaves out: the helper can reach them
    (REACHED(s): in its tmux server or a Herdr pane), they are not on the list and no deny rule names them. With NOW:
    only those that have run for a day. [] when allow_names is empty (every session) or not a list."""
    import fnmatch
    lst = cfg.get("allow_names")
    if not lst or not isinstance(lst, list):
        return []
    out = set()
    for s in sessions:
        name, cwd, t = s.get("name"), s.get("cwd") or "", s.get("startedAt")
        if not name or name in lst or name in (cfg.get("deny_names") or []) \
                or any(fnmatch.fnmatchcase(name, g) for g in cfg.get("deny_name_globs") or []) \
                or pc.held_path(cwd, cfg.get("deny_paths") or []) or not reached(s):
            continue
        if now is None or (isinstance(t, (int, float)) and now - t / 1000 >= STUCK_AFTER):
            out.add(name)
    return sorted(out)


def allow_list_lines(names, home_shown="restart.json"):
    """What both the needs-you list and setup --fleet say about them. Pit Stop never edits the list."""
    if not names:
        return []
    return [f"{len(names)} running session(s) are not on allow_names in {home_shown}: {', '.join(names[:12])}"
            f"{', ...' if len(names) > 12 else ''}. A list never grows by itself: a session started after it was written "
            f"is not on it. An empty allow_names ([]) covers every session, and deny_names leaves one out."]


def rab_trust_said():
    return _rab().TRUST_SAID


def hours(sec):
    return f"{sec / 3600:.0f} hours" if sec < 72 * 3600 else f"{sec / 86400:.0f} days"


def behind_since(ver):
    return pc.behind_since(ver)


def off_reasons(cfg):
    """Why each session is kept off the helper's list, as its owner wrote it:
    "off_list_reasons": {"Session name": "reason"} in restart.json. Shown in the
    file and in the weekly notice, so a choice is said once, not rediscovered."""
    r = cfg.get("off_list_reasons")
    return {k: " ".join(v.split())[:200] for k, v in r.items() if isinstance(k, str) and isinstance(v, str) and v.strip()} \
        if isinstance(r, dict) else {}


def open_now():
    """Rule 28 (G12.14): what another account can reach and write, as numbered lines; [] when nothing."""
    if sys.platform == "win32":                             # W1: no Unix permission bits there; setup says so
        return []
    try:
        import setup as su
        scan = su.open_scan()
    except Exception as e:                                  # rule 6: said, not skipped; W5: in words, not Python's
        return [f"1. could not be checked (Pit Stop met an error of kind {type(e).__name__} reading it; "
                "please report it)"]
    mine = [(p, m) for p, m in scan["mine"] if su.writable_by_others(p, m)]
    first = [f"{len(mine)} of Pit Stop's own files or folders (such as {mine[0][0].replace(pc.HOME, '~', 1)}, "
             f"{oct(mine[0][1])[2:]}): run Pit Stop's setup with --apply once (/pit-stop setup); it closes them."] if mine else []
    return su.open_lines(scan, first)


def last_run_now(tries=5):
    """G4.48 (row P87): (how the helper's last run ended, the command that shows it), from setup.last_run(); (None,
    None) when setup wrote no timer. A run in flight is read again for up to TRIES seconds: most end in that time."""
    try:
        import setup as su
        got = su.last_run()
        while got == "in-run" and tries > 0:
            time.sleep(1)
            tries -= 1
            got = su.last_run()
        return got, (su.last_run_look() if got else None)
    except Exception:
        return "unread", None


def login_items_now():
    """G12.64 (row P130): setup's Login Items block on a Mac where setup's launch agent is there; [] elsewhere. On a
    Mac a read that fails is said in one line, with the error's class: an error is never an absence."""
    try:
        import setup as su
        return su.login_items_lines()
    except Exception as e:
        if sys.platform != "darwin":
            return []
        return pc.login_items_unread(e)


def last_run_lines(d):
    """What status says of it: nothing for a run that ended well, or where there is none to read."""
    got, look = d.get("last_run") or (None, None)
    see = f": {look}"
    if got == "failed":
        return ["The restart helper's last run failed:", f"- To see why{see}" if look else "- Its service manager shows why."]
    if got == "in-run":
        return ["The restart helper is in a run now:", "- How its last run ended cannot be read while one runs. Ask for "
                "this list again in a few minutes."]
    if got == "unread":
        return ["How the restart helper's last run ended could not be read:", f"- To read it yourself{see}" if look else
                "- Its service manager shows it."]
    return []


def tries_made(rab, kind, rec):
    """What was tried, without when it is typed again: for a session the helper will not type into (G4.68)."""
    said = rab.tries_said(kind, rec)
    return said if kind == "unread" else said.rsplit("; it is ", 1)[0]


NO_PYTHON = ("Pit Stop's hooks run nothing on this computer: none of python3, python and py -3 runs Python here, as the hooks "
             f"look for it (on Windows both can be the Microsoft Store's app alias, which {pc.ALIAS_EXIT_SAID}). No "
             "session waits for a break until Python 3.9 or newer is installed from python.org.")
_HOOK_PY = {}   # PATH -> the answer: asked once per run, again only where PATH differs
HOOK_PYTHONS = (("python3",), ("python",), ("py", "-3"))   # G1.25: the hooks' own names, in hooks.json's order


def _hook_shell_finds(name, path):
    """G2.41: the program a hook's shell runs for NAME: the first PATH folder, in PATH's order, that holds NAME.exe or
    NAME (Git Bash on Windows looks for both), or None. Never the folder of the program asking: Windows itself, asked
    for a bare name, looks there first, and a hook never does."""
    for d in path.split(os.pathsep):
        if not os.path.isabs(d):      # never the current folder (G6.45)
            continue
        for n in (name + ".exe", name) if sys.platform == "win32" else (name,):
            f = os.path.join(d, n)
            if os.path.exists(f) and not os.path.isdir(f):
                return f
    return None


def hook_python_answers(run=None, path=None):
    """G1.21: True when python3, python or py -3 runs Python here, by the hooks' own probe (-I -c pass, nothing read
    or written), tried in the hooks' own order (G1.25: HOOK_PYTHONS, read against hooks.json by its test). Asked on
    Windows only, and only where a session shows no hook: there python3 and python can be the Microsoft Store's app
    alias, and then, with no py either, every hook exits 0 and says nothing. G2.41: each name is run by the full path
    the hooks' shell finds along PATH, never by a bare name (Windows, asked for a bare name, looks first in the folder
    of the program asking, which a hook's shell never does). G1.25 (row P217): the child is told
    PYTHON_MANAGER_AUTOMATIC_INSTALL=0, as the hooks are, so python.org's install manager installs no runtime for the
    probe."""
    given = path is not None
    path = os.environ.get("PATH", "") if path is None else path
    if run is None and not given and path in _HOOK_PY:
        return _HOOK_PY[path]
    import subprocess
    go = run or subprocess.run
    ok = False
    for name, *first in HOOK_PYTHONS:
        f = _hook_shell_finds(name, path)
        if f is None:
            continue
        try:
            if go([f, *first, "-I", "-c", "pass"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, timeout=20,
                  env=dict(os.environ, PYTHON_MANAGER_AUTOMATIC_INSTALL="0")).returncode == 0:   # G1.25: install nothing
                ok = True
                break
        except (OSError, subprocess.SubprocessError):
            continue
    if run is None and not given:
        _HOOK_PY[path] = ok
    return ok


def stopped_why(s, sessions, newest, now):
    """G4.79 (row P174): why a session that stopped its jobs for a restart more than 30 minutes ago still waits (the
    hold, or how many stand ahead of it and the room), or, while a hold is there, why one asked about its jobs hears
    nothing more. None for any other session."""
    rab = _rab()
    sid = pc.safe_id(s.get("sessionId"))
    if not sid:
        return None
    hold = pc.read_hold(now)
    t = rab.stopped_at(s, now)
    ask = pc.read_json(os.path.join(pc.ASKS, sid + ".json"), None)
    if t is not None and now - t > rab.ROOM_WINDOW:
        head = f"stopped its background jobs for a restart {int((now - t) // 60)} min ago and still waits"
    elif hold is not None and isinstance(ask, dict):
        head = "asked about its background jobs"
    else:
        return None
    if hold is not None:
        age = "" if hold["age"] is None else f", {int(hold['age'] // 60)} min old"
        return f"{head}: {pc.hold_said(hold)}{age}; nothing more is typed to it while the hold is there"
    order = rab.walk_order(sessions, now)
    ahead = rab.ahead_of(order, newest).get(sid, 0)
    room, said = rab.run_room(rab.CFG, rab.timer_interval())
    return f"{head}: {ahead} session(s) stand ahead of it, {said}"


def lost_continues(rab, now):
    """G4.82 (c): sessions restarted while they waited out a usage limit, until each has replied again."""
    out = []
    for f in sorted(glob.glob(os.path.join(rab.BASE, "state", "*.lost"))):
        d = pc.read_json(f, None)
        if not isinstance(d, dict) or not d.get("name"):
            continue
        try:
            with open(d.get("transcript") or "", "rb") as h:
                h.seek(0, 2)
                h.seek(max(0, h.tell() - rab.LIMIT_TAIL))
                rows = h.read().splitlines()
        except OSError:
            rows = []
        replied = False
        for line in rows:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("type") == "assistant" and not e.get("isApiErrorMessage") and \
                    (rab.utc_ts(e.get("timestamp") or "") or 0) > (d.get("at") or 0):
                replied = True
        if not replied:
            out.append((d["name"], None if d.get("unread") else (d.get("reset") or "its reset")))
    return out


def _clock(t):
    """A time in local time: its day name within the last six days, its date before that."""
    if not t:
        return "a time not recorded"
    return time.strftime("%a %H:%M %Z" if time.time() - float(t) < 6 * 86400 else "%a %Y-%m-%d %H:%M %Z",
                         time.localtime(float(t)))


def _timer_now():
    """G8.18: (state, what was read) for the timer or launch agent setup wrote, read now by setup.timer_state; None
    where setup wrote none (another scheduler may run the helper: its runs are then judged by their own gaps)."""
    try:
        import setup as su
        if sys.platform == "darwin":
            return su.timer_state(su.LAUNCHD_LABEL) if os.path.isfile(su.PLIST) else None
        unit = "pit-stop-restart.timer"
        return su.timer_state(unit) if os.path.isfile(os.path.join(su.UNIT_DIR, unit)) else None
    except Exception as e:
        return "unread", f"it could not be read ({type(e).__name__})"


def helper_run_now(now):
    """G8.18 (row P168): {"at": the helper's last live run (from the status file each live run writes), "down": why
    nothing a status lists is current, or None}. Down when setup's timer or launch agent is read as not running, or when
    the last run is older than twice its interval: setup's timer value, or, where another scheduler runs the helper,
    the middle gap between its last RUNS_KEPT runs (a hand run, which writes the same time as a scheduled one, adds
    one long gap and never stretches it). A timer that could not be read is judged by that age alone. None when no run
    is on record: a run that fails writes no status file, and how the last run ended is said by last_run_lines."""
    st = pc.read_json(status_path(), None)
    st = st if isinstance(st, dict) else {}
    at = st.get("at")
    at = at if isinstance(at, (int, float)) and not isinstance(at, bool) else None
    if at is None:
        return None
    timer = _timer_now()
    every = _rab().timer_interval()
    every_s = every * 60 if every else middle_gap(st.get("runs"))
    down = None
    if timer and timer[0] in ("stopped", "unknown"):
        down = f"its timer is not running: {timer[1]}"
    elif every_s and now - at > 2 * every_s:
        down = f"its last run is older than twice its interval ({int(every_s // 60)} min)"
    return {"at": at, "down": down, "every": every_s, "timer": bool(timer)}


RUNS_KEPT = 8
GAPS_NEEDED = 4      # five runs: with fewer, one run by hand among them could stretch the middle gap


def middle_gap(runs):
    """G8.18: the lower middle (median) gap in seconds between the run times RUNS; None with fewer than GAPS_NEEDED
    gaps (the first runs after setup): then how often the helper runs is not known yet, and nothing is judged by it."""
    t = sorted(x for x in (runs if isinstance(runs, list) else []) if isinstance(x, (int, float)) and not isinstance(x, bool))
    gaps = sorted(b - a for a, b in zip(t, t[1:]) if b > a)
    return gaps[(len(gaps) - 1) // 2] if len(gaps) >= GAPS_NEEDED else None


def helper_lines(d, now):
    """G8.18: the first lines of a status whose helper is down; [] otherwise."""
    h = d.get("helper") or {}
    if not h.get("down"):
        return []
    return [f"The restart helper has not run since {_clock(h['at'])}: nothing below is current", f"- Why: {h['down']}. Each reason below says when it was read."]


def read_said(d, name, now):
    """G8.18: " (read <time>)" after a reason while the helper is down; "" otherwise."""
    if not (d.get("helper") or {}).get("down"):
        return ""
    t = (d.get("read_at") or {}).get(name)
    return f" (read {_clock(t)})" if t else " (read now)"


def settings_dialogs(rab):
    """G4.80: sessions whose screen showed Claude Code's dialog that changes the person's settings, as the helper last
    saw it (it removes the record once the screen no longer shows it)."""
    out = []
    for f in sorted(glob.glob(os.path.join(rab.BASE, "state", "*.dialog"))):
        d = pc.read_json(f, None)
        if isinstance(d, dict) and d.get("name"):
            out.append((d["name"], d.get("title") or "a Claude Code dialog", d.get("at"), d.get("unread_at")))
    return out


def first_said(rab, held, not_asked, movable, now):
    """G4.105: a hold on all restarts past its end is said too: one session is tried first, or none can be, with the step.
    MOVABLE: the sessions behind that nothing of their own holds. None: no such hold, or nothing it holds."""
    over = (held and held["ends"] <= now and not (not_asked and not_asked[0])) or (not_asked and not not_asked[0]
                                                                                   and not (held and held["ends"] > now))
    if not over or not movable:
        return None
    return rab.TRY_NEXT if any(not rab.not_first(s) for s in movable) else rab.nobody_first(len(movable))


def collect(sessions, newest, now, panes=None, machine=None, machine_behind_s=None, herdr=None, open_=None):
    """OPEN_: open_now()'s lines (rule 28), when checked.
    PANES: the helper's map of terminal -> tmux pane, when it has one. With it,
    a session the helper cannot type into (no tmux pane) is named as that.
    HERDR: the helper's map of session id -> Herdr pane (when switched on); such a session has a pane too.
    MACHINE: install_method.machine() for this machine (and MACHINE_BEHIND_S,
    how long it has been behind the newest release), when known."""
    rab = _rab()
    cfg = rab.CFG
    try:
        info = rab.plugin_info()
    except Exception:
        info = {"root": None, "gen": None, "versions": []}
    waiting, stuck, behind_new, unloaded, nohook, by_hand, untrusted, norestart = [], [], [], [], [], [], [], []
    held_rows = []   # G4.106: (whole session id, name, kind, why) of each session that a person must free
    gone = []        # G4.159 (row P384): not behind, but its program file is no longer there
    untold = []      # G2.45 (row P198): its build could not be told; never said to be another install
    reasons, read_at = {}, {}
    login = rab.login_read(now)                          # G4.104: read only here; the helper's runs write the record
    oldlogin, held = [], rab.start_hold(now)
    not_asked = rab.ask_read(now) if not login["said"] else None      # G4.105: a login Claude Code has not asked yet
    held_any, movable = False, []        # a session a restart would move: only then does an unread login hold anything
    boxes, changed = [], 0      # G4.103: sessions a day or more behind their input box; Claude Code itself changed
    native = pc.newest_installed_version() if newest else None   # G6.30: what a /restart starts

    def count(code):
        reasons[code] = reasons.get(code, 0) + 1
    for s in sorted(sessions, key=lambda x: x.get("name") or ""):
        name, ver, st = s.get("name") or "(no name)", s.get("version"), s.get("status")
        sid = pc.safe_id(s.get("sessionId"))
        key = rab.lane_key(name, sid)
        st_age = now - s["statusUpdatedAt"] / 1000 if s.get("statusUpdatedAt") else None
        if st == "waiting" and st_age is not None and st_age >= WAITING_AFTER:
            waiting.append((name, st_age))
        is_behind = bool(newest and ver and pc.vkey(ver) < pc.vkey(newest))
        kind, what = pc.running_build(s.get("pid")) if is_behind or sys.platform.startswith("linux") else ("native", None)
        if not is_behind:            # G4.159 (row P384): said before a newer Claude Code comes, not after (a Mac's lsof is slow)
            if kind == "gone":
                gone.append((name, ver or "a version not read"))
            kind, what = "native", None
        if kind == "untold":
            untold.append((name, ver, pc.build_said(kind, what)))
            held_rows.append((s.get("sessionId"), name, "untold", untold[-1][2]))
            count("its build could not be told")
        elif kind != "native":       # G2.37 (row P104): the helper types nothing into it; only a person moves it
            tried, rec = rab.restart_tries(sid, s.get("pid"))
            by_hand.append((name, ver, pc.build_said(kind, what) + (f"; {tries_made(rab, tried, rec)}" if tried != "none" else "")))
            held_rows.append((s.get("sessionId"), name, "by hand", by_hand[-1][2]))
            count("its program is not the native install")
        elif newest and ver and pc.vkey(ver) < pc.vkey(newest):
            held_any = True
            since, jobs = behind_since(ver), jobs_wait(sid, st, ver, newest, st_age)
            trust, t_why = pc.folder_trust(s.get("cwd") or "")
            tried, rec = rab.restart_tries(sid, s.get("pid"))
            sw = stopped_why(s, sessions, newest, now)
            stop = None      # why the helper will not type here whatever else holds (G4.68: said beside the tries made)
            if rab.CFG_STOP:        # G4.46: its lists are not known, never the defaults
                stop = ("the restart helper does nothing while restart.json cannot be read (said above)", "restart.json unread")
            elif not rab.allowed(name, s.get("cwd") or "", cfg):
                stop = NOT_LISTED, "not on the helper's list"
            elif native is not None and pc.vkey(native) <= pc.vkey(ver):   # G6.30 (row P138)
                stop = rab.RESTART_NOTHING_NEWER.format(v=native), "a /restart starts nothing newer"
            elif machine and not machine.get("restart_ok"):
                stop = ((f"Claude Code's /restart works only with Anthropic's native installer on macOS or Linux, and this "
                         f"machine uses {machine.get('method') or 'another install'}: end the session and start it again "
                         f"with claude --resume"), "this machine cannot /restart")
            elif panes and not panes.get(rab.pid_tty(s.get("pid")) or "") and not (herdr or {}).get(s.get("sessionId") or ""):
                stop = "it is not in a tmux pane or a Herdr pane the helper can type into", "no pane the helper reaches"
            box = pc.read_json(rab.box_file(sid), None)
            box = box if isinstance(box, dict) and box.get("why") in rab.BOX_WORDS and isinstance(box.get("since"), (int, float)) else None
            changed = max(changed, int(box.get("changed") or 0) if box else 0)
            in_flight = tried == "held" and rec["answer"] == "pending" and now - max(rec["tries"] + rec["refused"]) < rab.TRY_WAIT
            if stop and (tried == "none" or in_flight):
                why, code = stop
            elif stop:               # a restart was typed and not confirmed: said whatever else holds the session
                why, code = f"{tries_made(rab, tried, rec)}; {stop[0]}", NO_RESTART
            elif in_flight:
                why, code = "the helper is restarting it right now", "a restart is being tried"
            elif tried != "none":        # G4.64 (said at once, in its own list)
                why, code = rab.tries_said(tried, rec), NO_RESTART
            elif trust != "trusted" and not rab.home_moves(trust, s.get("cwd")):     # G4.53 (said at once, in its own list, not after a day)
                why = rab.trust_why(trust, t_why, s.get("cwd")) + (
                    "; restart that session yourself once and answer the question; after that Pit Stop restarts it"
                    if trust == "untrusted" and not pc.is_home(s.get("cwd")) else "")
                code = TRUST_CODES[trust]
            elif rab.login_skip(s, login["log"]):
                why, code = rab.login_skip(s, login["log"]), LOGIN_CODE
            elif sw:
                why, code = sw, "jobs stopped for a restart, still waiting"
            elif jobs:
                why, code = jobs, "background jobs: question waits for a turn"
            elif box and now - box["since"] >= STUCK_AFTER:     # G4.103
                why, code = f"{rab.BOX_WORDS[box['why']]} for {hours(now - box['since'])}", BOX_CODE
            elif st == "waiting":
                why, code = "it is waiting on a question or permission prompt", "a question on screen"
            elif st == "shell":
                ask = pc.read_json(os.path.join(pc.ASKS, sid + ".json"), None)
                why = "its background jobs never stop, and Claude Code will not restart a session while they run"
                code = "background jobs"
                typed = rab.age_of(os.path.join(rab.BASE, "state", key + ".asked"), now)
                asked = ask_seconds(ask, None if typed is None else now - typed)
                if asked is not None:      # only a question that reached it (G4.50), never one still waiting
                    why += f" (asked to list and stop them {hours(max(0, now - asked))} ago)"
            elif st == "busy":
                why, code = "it is in the middle of a turn right now; the helper looks again every few minutes", "working"
            else:     # G8.13: NO_BREAK is true for every skip that comes here, once the helper has judged the session
                why, code = {"yes": (NO_BREAK, "no break it could use yet"),
                             "no": (NOT_LOOKED, "the helper has not looked at it yet"),
                             "unread": (LOOK_UNREAD, "whether the helper looked could not be read")}[
                    pc.looked(rab.BASE, key, since)]
            if not stop and code not in (NO_RESTART, LOGIN_CODE, BOX_CODE, *TRUST_CODES.values()):
                movable.append(s)
            count(code)
            # G8.18: when the reason was read. None: read now, by this status; the helper's own judgement carries its time
            if code == "no break it could use yet":
                read_at[name] = pc.looked_at(rab.BASE, key)
            elif tried != "none" and isinstance(rec, dict) and (rec.get("tries") or rec.get("refused")):
                read_at[name] = max(rec.get("tries", []) + rec.get("refused", []))
            kind = (None if why == NOT_LISTED else "tries" if code == NO_RESTART else "trust" if code in TRUST_CODES.values()
                    else "box" if code == BOX_CODE
                    else ("login" if now - login["log"][-1]["from"] >= STUCK_AFTER else None) if code == LOGIN_CODE
                    else "day" if sw or (since is not None and now - since >= STUCK_AFTER) else None)
            if kind:
                held_rows.append((s.get("sessionId"), name, kind, why))
            if code == NO_RESTART:
                norestart.append((name, ver, why))
            elif code in TRUST_CODES.values():
                untrusted.append((name, ver, why))
            elif code == BOX_CODE:
                boxes.append((name, box["why"]))
            elif code == LOGIN_CODE:                             # one list, a day after the change
                (oldlogin if now - login["log"][-1]["from"] >= STUCK_AFTER else behind_new).append(name)
            elif sw or (since is not None and now - since >= STUCK_AFTER):   # G4.79: named at once, with why
                stuck.append((name, ver, now - (since if since is not None else now), why))
            else:
                behind_new.append(name)
        if info["gen"]:
            try:
                reloaded = os.path.getmtime(os.path.join(rab.BASE, "state", key + ".reloaded"))
            except OSError:
                reloaded = None
            gen = rab.lane_hooks(s, info, reloaded)[1]
            if gen != info["gen"]:   # missing or wrong, not merely older
                unloaded.append(name)
                if gen is None:
                    nohook.append(name)
    on_newest = (sum(1 for s in sessions if s.get("version") and pc.vkey(s["version"]) >= pc.vkey(newest))
                 if newest or not sessions else None)   # G6.42: with the newest not known, no session counted on or off it
    return {"newest": newest, "total": len(sessions), "versions": None if newest else [
                (s.get("name") or "(no name)", s.get("cwd") or "", s.get("version")) for s in sessions], "on_newest": on_newest, "waiting": waiting, "stuck": stuck, "boxes": boxes, "box_changed": changed,
            "oldlogin": oldlogin, "held_rows": held_rows, "login_at": login["log"][-1]["from"] if login["log"] else None,
            "held": [x for x in (login["said"] if held_any else None, (not_asked or ("",))[0] if held_any else None,
                                 rab.start_hold_said(held) if held and held["ends"] > now else None,
                                 None if login["said"] else first_said(rab, held, not_asked, movable, now)) if x],
            "not_first": rab.not_first_names()[1],
            "behind_new": behind_new, "by_hand": by_hand, "gone": gone, "untold": untold, "untrusted": untrusted, "norestart": norestart, "unloaded": unloaded, "nohook": nohook, "off_reasons": off_reasons(cfg), "reload_on": bool(cfg.get("reload_plugins")),
            "machine": machine if machine_behind_s is not None and machine_behind_s >= STUCK_AFTER else None,
            "reasons": reasons, "read_at": read_at, "machine_said": machine_said(machine), "machine_two": len((machine or {}).get("running") or []) > 1,
            "machine_behind_s": machine_behind_s, "open": open_ or [], "helper_stop": rab.CFG_STOP,
            "not_read": None if sessions else pc.CLI_NOT_READ,
            "no_python": bool(nohook) and sys.platform == "win32" and not hook_python_answers(),
            "off_allow": [] if rab.CFG_STOP or not (panes or herdr) else off_allow_list(
                sessions, cfg, lambda s: (panes or {}).get(rab.pid_tty(s.get("pid")) or "")
                or (herdr or {}).get(s.get("sessionId") or ""), now),
            "server_empty": server_empty(rab, sessions, panes, herdr),
            "lost": lost_continues(rab, now), "dialogs": settings_dialogs(rab),
            "tunes": rab.tunes_unfinished(now), "tunes_still": rab.tunes_stand_still(sessions, now),
            "trust": [(n, c, max(0, now - t)) for n, c, t in rab.trust_waits()]}


def server_empty(rab, sessions, panes, herdr):
    """G4.85 (row P211): the helper's line when fleet mode is set up (restart.json is there), its pane map was read,
    and the server it names holds none of the running sessions, nor does a Herdr pane; else None."""
    have = [s for s in sessions if s.get("pid")]
    if panes is None or not have or not os.path.exists(rab.RESTART_JSON):
        return None
    if any(panes.get(rab.pid_tty(s.get("pid")) or "") or (herdr or {}).get(s.get("sessionId") or "") for s in have):
        return None
    return rab.server_empty_said(len(have))


def jobs_wait(sid, st, ver, newest, idle_for):
    """G4.50 (row P95): the reason for an idle session whose question about its background jobs still waits for a turn
    to end: how long it has been idle, and the one step a person can take. None for any other session: one whose status
    is "idle" has no background jobs now, so an old question on record is not what keeps it."""
    if st != "shell" or not os.path.exists(os.path.join(pc.SEEN, sid)):
        return None
    a = pc.read_json(os.path.join(pc.ASKS, sid + ".json"), None)
    if not isinstance(a, dict) or a.get("delivered") or a.get("ver") != ver or a.get("newest") != newest:
        return None
    idle = f"it has been idle {hours(idle_for)}" if idle_for is not None and idle_for >= 3600 else "it is idle"
    return (f"{idle}, and the question about its background jobs waits for its next turn to end: send it any message "
            f"(Claude Code will not restart a session while they run)")


def ask_seconds(ask, typed):
    """When the question about its background jobs REACHED a session (handed over, or TYPED by the helper), or None."""
    times = [ask["delivered"]] if isinstance(ask, dict) and isinstance(ask.get("delivered"), (int, float)) \
        and not isinstance(ask.get("delivered"), bool) else []
    times += [typed] if typed is not None else []
    return max(times) if times else None


def render(d, now):
    out = [f"# Pit Stop: what needs you ({time.strftime('%a %Y-%m-%d %H:%M %Z', time.localtime(now))})", ""]
    down = helper_lines(d, now)          # G8.18: first, before anything it makes old
    out += down + ([""] if down else [])
    if d.get("not_read"):   # G6.35: never "0 of 0", and never "Nothing needs you" from it
        out.append(f"{d['not_read']}.")
    elif d["on_newest"] is None:
        out.append(pc.count_not_told(d["total"]) + pc.unread_said(d.get("unread", 0)))
    else:
        out.append(f"{d['on_newest']} of {d['total']} sessions are on the newest Claude Code installed here ({d['newest'] or pc.COULD_NOT_TELL})."
                   + pc.unread_said(d.get("unread", 0)))
    if d.get("release"):      # G6.53: what is installed here is never said as the newest there is
        out.append(d["release"][0])
    if d.get("own_updates"):      # G12.85: beside the version lines; the page's last line stays what needs the person
        out.append(d["own_updates"][0])
    if d.get("versions") and not d.get("not_read"):      # G6.54
        out += [""] + pc.versions_said(d["versions"])
    h = d.get("helper") or {}
    if h.get("at") and not down:      # G8.18: the reasons below are of this run
        out.append(f"The restart helper last ran at {_clock(h['at'])}" + (
            "." if h.get("every") or h.get("timer") or "every" not in h else
            f"; whether it runs on a schedule is not known yet (fewer than {GAPS_NEEDED + 1} runs on record)."))
    hold = pc.read_hold(now)
    if hold is not None:   # G4.79: said with its age at every read; only a person, or the tool that wrote it, lifts it
        age = "its age not known" if hold["age"] is None else f"{int(hold['age'] // 60)} min old"
        out += ["", f"A restart hold is in place ({pc.hold_said(hold)}), {age}: the helper restarts no session and "
                    f"types nothing, and no session is asked about its jobs. It has no timeout: to lift it, remove the "
                    f"file {pc.HOLD.replace(pc.HOME, '~', 1)} (the person or the tool that wrote it)."]
    if d.get("tunes_still") is not None:
        out.append(f"The fleet tune has not finished one folder for {hours(d['tunes_still'])}.")
    if d.get("no_python"):   # G1.21: no hook runs at all; it explains every line below
        out += ["", NO_PYTHON]
    if d.get("trust"):   # G4.51 (row P101): first, before everything else
        out += ["", f"{rab_trust_said()[0].upper()}{rab_trust_said()[1:]} (the helper sends no key there; open each "
                    f"session and answer the question yourself: the cursor stands on No, which ends it; after Yes the "
                    f"conversation comes back):"]
        out += [f"- {n}" + (f" ({c})" if c else "") + f": {hours(a)}" for n, c, a in d["trust"]]
    if d.get("off_allow"):
        out += ["", "Left out by a list written by hand:"] + [f"- {x}" for x in allow_list_lines(d["off_allow"])]
    if d.get("tunes"):
        out += ["", "A tune the helper started did not finish (it left no line and no stamp; it is not started again for "
                    "a day. Folders are still tuned when a session there starts or ends a turn):"]
        out += [f"- {f.replace(pc.HOME, '~')}: started {hours(a)} ago" for f, a in d["tunes"]]
    if d.get("helper_stop"):
        out += ["", "The restart helper is stopped:", f"- {d['helper_stop']}"]
    if d.get("server_empty"):   # G4.85 (row P211)
        out += ["", f"{d['server_empty'][0].upper()}{d['server_empty'][1:]}."]
    run_said = last_run_lines(d)      # G4.48
    if run_said:
        out += ["", *run_said]
    if d.get("login_items"):          # G12.64
        out += ["", *d["login_items"]]
    if d.get("machine") or (d.get("release") or ("", ""))[1] == "behind":
        import install_method as im
        behind_s = d.get("machine_behind_s")
        long = f" (for {hours(behind_s)})" if behind_s and behind_s >= 3600 else ""       # said only when it is known
        out += ["", f"This machine's Claude Code is behind the newest release{long}:"]
        out += [f"- {x}" for x in im.describe(d.get("machine") or d["release"][2], now, behind_s=behind_s if long else None)]
    elif d.get("machine_said"):
        out += ["", "This machine's Claude Code:"]
        out += [f"- {x}" for x in d["machine_said"]]
    if d["waiting"]:
        out += ["", "Waiting for you (a question or permission prompt on screen):"]
        out += [f"- {n}: {hours(a)}" for n, a in sorted(d["waiting"], key=lambda x: -x[1])]
    if d.get("by_hand"):
        out += ["", f"Restart by hand ({pc.WIN_BY_HAND}):" if sys.platform == "win32" else
                    "Restart by hand once onto the native install (the helper types nothing into these: /restart is "
                    "a command only in Anthropic's native build, and these do not run it, or it could not be shown that "
                    "they do):"]
        out += [f"- {n} (on {v}): {why}{read_said(d, n, now)}" for n, v, why in d["by_hand"]]
    if d.get("gone"):
        out += ["", f"{len(d['gone'])} session(s) run a program file that is no longer there. When a newer Claude Code comes, the "
                    "helper will type nothing into them. End each at a break and start it again with claude --resume:"]
        out += [f"- {n} (on {v})" for n, v in d["gone"]]
    if d.get("untold"):
        out += ["", "Could not tell which build these run (the helper types nothing into them until it can tell):"]
        out += [f"- {n} (on {v}): {why}{read_said(d, n, now)}" for n, v, why in d["untold"]]
    if d.get("norestart"):
        out += ["", f"Asked to restart and did not ({_rab().NO_RESTART_STEP}):"]
        out += [f"- {n} (on {v}): {why}{read_said(d, n, now)}" for n, v, why in d["norestart"]]
    if d.get("dialogs"):
        out += ["", "At a Claude Code dialog where Enter changes your settings (the helper types nothing there):"]
        for n, t, seen, unread in d["dialogs"]:
            if unread:   # the helper could not read the screen at its last run: not known, said so
                out.append(f"- {n}: \"{t}\" was on its screen at {_clock(seen)}; not known whether it still is (its "
                           f"screen could not be read at {_clock(unread)}); if it is, {_rab().SETTINGS_STEP}")
            else:
                out.append(f"- {n}: \"{t}\" is on its screen; {_rab().SETTINGS_STEP}")
    if d.get("lost"):
        out += ["", "Restarted while waiting out a usage limit (Claude Code cancels a session's own continue when it "
                    "is restarted):"]
        out += [f"- {_rab().lost_said(n, r)}: type a prompt there" if r else
                f"- {n}: whether it waited out a usage limit when it was restarted could not be read (not known); "
                f"look at its pane, and if it did, type a prompt there" for n, r in d["lost"]]
    if d.get("untrusted"):
        out += ["", "Not restarted, because Claude Code could ask whether the folder is trusted and the session would wait at "
                    "that question (the helper types no restart into these and never answers it or marks a folder trusted):"]
        out += [f"- {n} (on {v}): {why}{read_said(d, n, now)}" for n, v, why in d["untrusted"]]
    for h in d.get("held") or []:
        out += ["", h[0].upper() + h[1:] + "."]
    if d.get("not_first"):
        out += ["", d["not_first"] + "."]
    if d.get("oldlogin"):
        names = d["oldlogin"]
        out += ["", f"{len(names)} session{'s' if len(names) > 1 else ''} started before this computer's Claude login changed "
                    f"({_clock(d['login_at'])}), so the helper does not restart {'them' if len(names) > 1 else 'it'}. In each: "
                    f"{_rab().LOGIN_STEP}: {', '.join(names)}."]
    if d.get("box_changed"):
        out += ["", f"No session's input box can be read on Claude Code {d['newest']}; this is for Pit Stop to cure, not for "
                    f"you: {d['box_changed']} sessions. Nothing is typed into them."]
    for why, step in (("unread", "press Ctrl+L in that session"), ("text", "send the text or clear it in that session")):
        names = [n for n, w in d.get("boxes") or [] if w == why]
        if names and not (why == "unread" and d.get("box_changed")):
            out += ["", f"{len(names)} session{'s' if len(names) > 1 else ''}: {_rab().BOX_WORDS[why]}, for a day or more, so "
                        f"the helper types nothing there; {step}: {', '.join(names[:12])}{', ...' if len(names) > 12 else ''}."]
    if d["stuck"]:
        out += ["", "Cannot be updated by Pit Stop (behind for a day or more):"]
        out += [f"- {n} (on {v}, {hours(a)}): {why}{read_said(d, n, now)}" for n, v, a, why in sorted(d["stuck"], key=lambda x: -x[2])
                if why != NOT_LISTED]
        off = [n for n, _, _, why in d["stuck"] if why == NOT_LISTED]
        if off:
            reasons = d.get("off_reasons") or {}
            out.append(f"- {len(off)} session(s) are not on the list the helper may touch (allow_names and the deny "
                       f"lists in restart.json): {', '.join(off[:12])}{', ...' if len(off) > 12 else ''}")
            out += [f"  - {n}: {reasons[n]}" for n in off if n in reasons]
    if d["behind_new"]:
        out += ["", f"Behind for less than a day, nothing to do yet: {len(d['behind_new'])} "
                    f"({', '.join(d['behind_new'][:6])}{', ...' if len(d['behind_new']) > 6 else ''})."]
    if d["unloaded"] and not d.get("no_python"):   # G1.21: no hook runs at all; a reload brings none back
        none = [n for n in d["unloaded"] if n in d.get("nohook", [])]
        old = [n for n in d["unloaded"] if n not in none]
        parts = []
        if none:
            parts.append(f"{len(none)} session(s) run no Pit Stop hook (they started before it was installed, or the "
                         f"folder their hooks ran from is gone): {', '.join(none[:6])}{', ...' if len(none) > 6 else ''}.")
        if old:
            parts.append(f"{len(old)} session(s) run the hooks of an older release: they still wait for breaks, but "
                         f"miss what this release changed ({', '.join(old[:6])}{', ...' if len(old) > 6 else ''}).")
        out += ["", " ".join(parts) + " " + (
            "The helper reloads them at a break (reload_plugins is on)." if d["reload_on"] else
            "Switch on \"reload_plugins\" in restart.json, or type /reload-plugins in each.")]
    if d.get("open"):
        out += ["", "Can be written by another account, by the permission bits (access lists are not read; until it is closed, "
                    "this is said here each time):"] + d["open"]
    if not (d["waiting"] or d["stuck"] or d.get("machine") or d.get("open") or d.get("helper_stop") or d.get("by_hand") or d.get("untold")
            or d.get("gone") or d.get("no_python")
            or d.get("trust") or d.get("untrusted") or d.get("norestart") or d.get("machine_two") or d.get("tunes")
            or d.get("lost") or d.get("dialogs") or d.get("boxes") or d.get("box_changed") or d.get("held") or d.get("not_first") or d.get("oldlogin") or (d.get("helper") or {}).get("down")
            or (d.get("release") or ("", "ok"))[1] in ("behind", "unread") or d.get("versions")
            or d.get("off_allow") or (d.get("last_run") or (None,))[0] == "failed" or d.get("not_read")):
        some = " that could be read" if d.get("unread") else ""    # P227: never "Nothing needs you" over what was not read
        out += ["", f"Nothing else here{some} needs you." if run_said or d.get("login_items") else f"Nothing{some} needs you."]
    return "\n".join(out) + "\n"


def headline(d):
    """One line for notify_command, or '' when nothing needs a person."""
    parts = []
    if d.get("no_python"):   # G1.21: before the rest, which it explains
        parts.append("Pit Stop's hooks run nothing here: no python3, python or py -3 runs Python")
    if d.get("trust"):   # G4.51: leads
        parts.append(f"{len(d['trust'])} session(s) {rab_trust_said()} ({d['trust'][0][0]})")
    if d.get("off_allow"):
        parts.append(f"{len(d['off_allow'])} session(s) not on restart.json's allow_names")
    if d.get("machine"):
        m = d["machine"]
        held = m.get("pin") and m["pin"][0] and m["pin"][1] and im_ver(m["pin"][1])
        two = len(m.get("running") or []) > 1      # G6.41 (row P222): the hold is said, and how long
        parts.append(f"this machine's Claude Code is {m.get('installed')}, newest {m.get('released')}"
                     + (f" (held by {m['method']})" if held and not two else "")
                     + (f", held by Pit Stop: its sessions run more than one Claude Code, so it updates none of them"
                        + (f" (behind for {hours(d['machine_behind_s'])})" if d.get("machine_behind_s") else "")
                        if two else "")
                     + (f"; to move it: {im_mover(m)}" if m.get("update") else ""))
    if d["waiting"]:
        n, a = max(d["waiting"], key=lambda x: x[1])
        parts.append(f"{len(d['waiting'])} session(s) waiting for you ({n}, {hours(a)})")
    if d.get("by_hand"):
        parts.append(f"{len(d['by_hand'])} to restart by hand " + (f"({pc.WIN_BY_HAND})" if sys.platform == "win32"
                                                                 else "once onto the native install"))
    if d.get("gone"):
        parts.append(f"{len(d['gone'])} run a program file that is no longer there")
    if d.get("untold"):
        parts.append(f"{len(d['untold'])} whose build could not be told")
    if d.get("norestart"):
        parts.append(f"{len(d['norestart'])} did not restart when asked")
    if d.get("dialogs"):
        parts.append(f"{len(d['dialogs'])} at a Claude Code settings dialog")
    if d.get("held"):
        parts.append("no session is restarted for now")
    if d.get("not_first"):
        parts.append("restart.json's not_first is not a list of names")
    if d.get("oldlogin"):
        parts.append(f"{len(d['oldlogin'])} started before the login changed")
    if d.get("box_changed"):
        parts.append(f"no session's input box can be read on Claude Code {d['newest']} (for Pit Stop to cure)")
    elif d.get("boxes"):
        parts.append(f"{len(d['boxes'])} waiting at their input box")
    if d.get("lost"):
        parts.append(f"{len(d['lost'])} restarted while waiting out a usage limit")
    if d.get("untrusted"):
        parts.append(f"{len(d['untrusted'])} not restarted: the folder-trust question could come up")
    stuck = [x for x in d["stuck"] if x[3] != NOT_LISTED]
    if stuck:
        parts.append(f"{len(stuck)} cannot be updated")
    if d.get("open"):
        parts.append(f"{len(d['open'])} thing(s) another account can write")
    if d.get("helper_stop"):
        parts.append("the restart helper is stopped: restart.json could not be read")
    if (d.get("last_run") or (None,))[0] == "failed":
        parts.append("the restart helper's last run failed")
    return ("pit-stop: " + "; ".join(parts) + f"; see {OUT}") if parts else ""


def machine_said(m):
    """G6.19, G6.21: what to say about which Claude Code sessions run: two installs running, another one here, or not
    told; and whether a failed update attempt on record is stale or real. G6.35 (row P159): a claude found whose version
    could not be read (a version manager's shim that fails) is said with its version unknown."""
    import install_method as im
    if not m:
        return []
    first = m.get("told") is False or (m.get("real") and not m.get("installed"))
    return (im.describe(m)[:1] if first else []) + im.disagreement(m) + im.mark_lines(m)


STATUS = None   # the status file's path, read when used (pitstop_common's folders may be set after this loads)


def status_path():
    return STATUS or os.path.join(pc.STATE_DIR, "status.json")


def plugin_version():
    """The version of the Pit Stop whose code this is, or None."""
    d = pc.read_json(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".claude-plugin",
                                  "plugin.json"), {})
    v = d.get("version") if isinstance(d, dict) else None
    return v if isinstance(v, str) else None


def write_status(sessions, newest, now, panes=None, herdr=None, stopped=None):
    """G8.11 (row P100): one small file per machine, written by each live run of the helper: Pit Stop's version, the
    run's time, how many sessions there are, how many on the newest Claude Code, and the behind ones counted by reason
    (fixed words). No session's name or folder, no path, no host name. STOPPED: why this run did nothing, in fixed
    words. A machine whose file is missing or old is itself the finding. Readable by the account only."""
    d = collect(sessions, newest, now, panes, None, None, herdr=herdr) if sessions and not stopped else None
    old = pc.read_json(status_path(), None)
    runs = old.get("runs") if isinstance(old, dict) and isinstance(old.get("runs"), list) else []
    runs = ([x for x in runs if isinstance(x, int) and not isinstance(x, bool)] + [int(now)])[-RUNS_KEPT:]
    out = {"pit_stop": plugin_version(), "at": int(now), "runs": runs, "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
           "newest_claude_code": newest, "stopped": stopped, "sessions": d["total"] if d else 0 if not stopped else None,
           "on_newest": d["on_newest"] if d else 0 if not stopped else None,     # G6.42: null when the newest is not known
           "behind": (sum(d["reasons"].values()) if d["on_newest"] is not None else None) if d else 0 if not stopped else None,
           "behind_by_reason": dict(sorted(d["reasons"].items())) if d else {},
           "sessions_unread": None if stopped else pc.UNREAD_PIDS}   # P227: running, and not read, never counted as 0
    pc.write_json_atomic(status_path(), out, 0o600)
    return out


def machine_now(now, write):
    """(install_method.machine(), seconds behind) for this machine, or (None, None) when it cannot be read."""
    try:
        import install_method as im
        m = im.machine(os.getcwd(), now, write=write)
        return m, im.behind_for(m, now, write=write)
    except Exception:
        return None, None


ANY_VALUE = "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"     # any value counts, "0" and "false" too (Claude Code's page env-vars)
UPDATE_OFF = ("DISABLE_AUTOUPDATER", "DISABLE_UPDATES", ANY_VALUE)   # each stops every catalog's
SWITCH_ON = ("in Claude Code type /plugin, open the Marketplaces tab, choose {name}, and choose \"Turn on auto-update\"")   # read
# on the screen of Claude Code 2.1.355 (Linux, 2026-12-22)


def own_updates(env=None):
    """G12.85: does Claude Code bring this copy of Pit Stop the next release by itself? (line, "on" | "off" | "unread").
    The person's settings.json speaks first, then Claude Code's own record (its /plugin screen writes both); three
    settings switch every catalog off, unless FORCE_AUTOUPDATE_PLUGINS keeps plugin updates on. With no switch written the
    default counts: on for a catalog from claude.ai (kept in a file of its own), off for one from GitHub, and any other
    source is said as not read (Claude Code's page plugins/loading.md, 2026-12-22). Nothing is written."""
    import setup as su
    env = os.environ if env is None else env
    said = "Pit Stop's own updates: "
    try:
        there = os.path.exists(os.path.join(pc.CLAUDE_DIR, "plugins", "installed_plugins.json"))
        rows, err = pc.read_json_strict(os.path.join(pc.CLAUDE_DIR, "plugins", "installed_plugins.json"))
        cfg, err2 = pc.read_json_strict(os.path.join(pc.CLAUDE_DIR, "settings.json"))
        known, err3 = pc.read_json_strict(os.path.join(pc.CLAUDE_DIR, "plugins", "known_marketplaces.json"))
        if err or err2 or err3 or not all(isinstance(x, dict) for x in (rows, cfg, known)):
            return said + "whether they are on could not be read.", "unread"
        name = su.own_marketplace()[0]
        if not name:
            return said + ("off: this copy did not come from a catalog, so nothing brings it a newer version." if there else
                           "whether they are on could not be read (Claude Code's list of plugins is not there)."), "off" if there else "unread"
        both = dict(cfg.get("env") if isinstance(cfg.get("env"), dict) else {}, **env)
        yes = lambda k: str(both.get(k) or "").strip().lower() not in ("", "0", "false", "no", "off")   # noqa: E731
        for k in UPDATE_OFF:
            if (both.get(k) if k == ANY_VALUE else yes(k)) and not yes("FORCE_AUTOUPDATE_PLUGINS"):      # the switch is not in the /plugin menu then: never named
                return said + f"off for every plugin, because {k} is set. This copy stays as it is until that is taken away.", "off"
        extra = cfg.get("extraKnownMarketplaces")
        for place in (extra if isinstance(extra, dict) else {}, known):
            e = place.get(name)
            if isinstance(e, dict) and isinstance(e.get("autoUpdate"), bool):
                on = e["autoUpdate"]
                break
        else:
            e = known.get(name) if isinstance(known.get(name), dict) else (extra or {}).get(name) if isinstance(extra, dict) else None
            src = e.get("source") if isinstance(e, dict) else None
            if e is None:
                ai, err4 = pc.read_json_strict(os.path.join(pc.CLAUDE_DIR, "plugins", "known_marketplaces_claudeai.json"))
                mine = ai.get(name) if isinstance(ai, dict) and not err4 else None
                on = (mine["autoUpdate"] if isinstance(mine.get("autoUpdate"), bool) else True) if isinstance(mine, dict) else None
            else:
                on = False if isinstance(src, dict) and src.get("source") in ("github", "git", "url") else None
            if on is None:
                return said + f"whether they are on could not be read (Pit Stop does not know the default for catalog {name}).", "unread"
        if on:
            return said + f"on (catalog {name}).", "on"
        return said + f"off, so this copy stays as it is. To switch them on: {SWITCH_ON.format(name=name)}.", "off"
    except Exception as e:
        return said + f"whether they are on could not be read ({type(e).__name__}).", "unread"


def release_now(m, now):
    """G6.53: (line, state, M) for the list: what the release server says beside what is installed here."""
    try:
        import install_method as im
        return im.release_said(m, now) + (m,)
    except Exception as e:
        return f"Newest released: could not be read ({type(e).__name__}).", "unread", m


def im_mover(m):
    import install_method as im
    return im.mover(m)


def im_ver(v):
    import re
    return bool(re.fullmatch(r"\d+\.\d+\.\d+", v or ""))


HOLD_KINDS = {     # G4.106: (cause, hours before the person is told; 1 where the session has waited a day already)
    "trust": ("A session is not updated: Claude Code would ask first whether its folder is trusted", 24),
    "tries": ("A session is not updated: Claude Code did not restart it when asked", 24),
    "by hand": ("A session is not updated: only a person can start it again, for how it was installed", 24),
    "untold": ("A session is not updated: which install of Claude Code it runs could not be read", 24),
    "box": ("A session is not updated: its input box has not been free for a day", 1),
    "login": ("A session is not updated: it was started under the login used before", 1),
    "day": ("A session has not been updated for a day", 1)}
HOLD_STEP = "In Claude Code, type /pit-stop status: it names the session and the one step"


def leave_session_holds(d):
    """G4.106: one hold file for each session a person must free, said again at every list, gone once a list without it
    was made. Sessions that could not be read (pc.UNREAD_PIDS): no file goes, what holds them is not known."""
    rab = _rab()
    kept = set()
    for sid, name, kind, why in d["held_rows"]:
        if not sid:
            continue
        cause, tell = HOLD_KINDS[kind]
        rab.holdfile.hold(rab.HOLD_SKILL, plugin_version() or "unknown", "session", 1, cause, HOLD_STEP, EVERY, "session", session=sid,
                          detail=[name, why], tell_after_h=tell)
        kept.add(sid)
    if pc.UNREAD_PIDS:
        return
    for f in rab.own_hold_files():
        x = pc.read_json(f, None)
        if isinstance(x, dict) and x.get("scope") == "session" and x.get("session") not in kept:
            os.remove(f)


def refresh(sessions, newest, now, force=False, panes=None, herdr=None):
    """Called by the restart helper at the end of a live run: rewrite the file
    about once an hour, and tell notify_command when a NEW name appears on it.
    A list that only gets shorter is not news. Sessions the owner keeps off the
    helper's list are shown in the file but never announced. A hand run
    (--write) rewrites the file and leaves the announcing to the helper."""
    try:
        if not force and now - os.path.getmtime(OUT) < EVERY:
            return None
    except OSError:
        pass
    rab = _rab()
    m, mb = machine_now(now, write=rab.LIVE)
    d = collect(sessions, newest, now, panes, m, mb, herdr=herdr, open_=open_now())
    d["unread"], d["release"] = pc.UNREAD_PIDS, release_now(m, now)   # W2; G6.53
    d["last_run"] = last_run_now(0 if rab.LIVE else 5)
    if rab.LIVE and d["last_run"][0] == "in-run":
        d["last_run"] = (None, None)      # the run in flight is this one: the list it writes is of now
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp-pitstop"
    with open(tmp, "w") as f:
        f.write(render(d, now))
    os.replace(tmp, OUT)
    if not rab.LIVE:
        return d
    try:
        leave_session_holds(d)
    except Exception as e:
        rab.log(f"hold file: skip: error {type(e).__name__}: {str(e)[:120]}")
    names = sorted({n for n, _ in d["waiting"]} | {n for n, _, _, why in d["stuck"] if why != NOT_LISTED}
                   | {n for n, _, _ in d.get("trust") or []} | {n for n, _, _ in d.get("untrusted") or []} | ({ALLOW_NAME} if d.get("off_allow") else set())
                   | ({HELD_NAME} if d.get("held") else set()) | ({"restart.json's not_first"} if d.get("not_first") else set()) | set(d.get("oldlogin") or []) | ({MACHINE_NAME} if d.get("machine") else set()) | ({OPEN_NAME} if d.get("open") else set())
                   | ({RUN_NAME} if d["last_run"][0] == "failed" else set()))
    lastf = os.path.join(rab.BASE, "state", "needs-you.last")
    try:
        with open(lastf) as f:
            before = [x for x in f.read().split("\n") if x]
    except OSError:
        before = []
    if names != before:
        os.makedirs(os.path.dirname(lastf), exist_ok=True)
        with open(lastf, "w") as f:
            f.write("\n".join(names))
        if set(names) - set(before) and headline(d):
            rab.notify(headline(d))
    # Sessions kept off the helper's list are never restarted by it, so they can sit on an old Claude Code
    # for weeks. Once a week, those behind for a week or more are named, so the choice stays a choice.
    off = sorted(n for n, _, a, why in d["stuck"] if why == NOT_LISTED and a >= OFF_LIST_AFTER)
    offf = os.path.join(rab.BASE, "state", "needs-you.offlist")
    if off and (age(offf, now) is None or age(offf, now) >= OFF_LIST_AFTER):
        os.makedirs(os.path.dirname(offf), exist_ok=True)
        with open(offf, "w") as f:
            f.write("\n".join(off))
        why = d.get("off_reasons") or {}
        named = [f"{n} ({why[n]})" if n in why else n for n in off[:8]]
        rab.notify(f"pit-stop: {len(off)} session(s) behind the newest Claude Code for a week or more are off the "
                   f"helper's list, so it never restarts them: {'; '.join(named)}{'; ...' if len(off) > 8 else ''}; "
                   f"add them to allow_names in restart.json, or close them")
    return d


def age(path, now):
    try:
        return now - os.path.getmtime(path)
    except OSError:
        return None


def main():
    now = time.time()
    sessions, _ = pc.live_sessions()
    newest = pc.newest_or_unknown(pc.newest_local_version(), sessions)      # G6.61
    try:
        panes = _rab().panes()
    except Exception:
        panes = None
    try:
        herdr = _rab().herdr_map(_rab().CFG, sessions, panes or {})
    except Exception:
        herdr = None
    if "--write" in sys.argv:
        d = refresh(sessions, newest, now, force=True, panes=panes, herdr=herdr)
    else:
        m, mb = machine_now(now, write=False)
        d = collect(sessions, newest, now, panes, m, mb, herdr=herdr, open_=open_now())
        d["unread"], d["release"] = pc.UNREAD_PIDS, release_now(m, now)   # W2; G6.53
        d["last_run"] = last_run_now()
        d["login_items"] = login_items_now()   # G12.64
        d["own_updates"] = own_updates()       # G12.85
        d["helper"] = helper_run_now(now)      # G8.18
    sys.stdout.write(render(d, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())

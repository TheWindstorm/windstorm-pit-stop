#!/usr/bin/env python3
"""Pit Stop: how Claude Code is installed on this machine, and whether it is current.

  install_method.py           print it (reads local files; asks Anthropic's
                              download server for the newest version number
                              unless that is switched off, see below)
  install_method.py --json    the same as JSON

Claude Code can be installed many ways: Anthropic's native installer, npm,
Homebrew, WinGet, apt/dnf/apk, or a version manager (mise, asdf, nix). Each
keeps it up to date differently, and some hold it at one version until a
person moves it. Pit Stop used to read only the native installer's folder,
so on any other install it could not tell when a machine fell behind
(2026-11-15: a mise pin held one machine at 2.1.322 for five days, and
nothing said so).

So this does not keep a list of install folders as the truth. It follows the
Claude Code this machine's sessions really run (find_install: what running
sessions execute, else the claude setup found in the person's own session,
never a short PATH alone), reads its version from there, and names the method
only to say who updates it and the one command that moves it. A method it does not know is reported as "unknown", never as
"not found".

The newest version: the same address Anthropic's install script reads
(https://downloads.claude.ai/claude-code-releases/<channel>), at most every
six hours, with a generic client name. Nothing about the machine or its
sessions is sent. It is not asked when CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC
or DISABLE_UPDATES is set, or "release_check": false is in
~/.claude/pit-stop/config.json. Standard library only.
"""
import sys
if sys.version_info < (3, 9):   # row P66: the floor, read before anything else; the file parses on 3.6
    sys.exit("Pit Stop: this Python is %d.%d.%d, and Pit Stop needs 3.9 or newer; it did nothing." % sys.version_info[:3])
import json
import os
import re
import subprocess
sys.dont_write_bytecode = True   # rule 23: no __pycache__ beside the plugin's code (G12.9)
os.umask(os.umask(0) | 0o022)   # rule 28: nothing we make has group or other write (G12.12)
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pitstop_common as pc  # noqa: E402

VER = re.compile(r"\d+\.\d+\.\d+")
RELEASES = "https://downloads.claude.ai/claude-code-releases/"
RELEASED_FILE = os.path.join(pc.STATE_DIR, "released.json")
RELEASE_EVERY = 6 * 3600

# Who keeps each method current, and the one command that moves it. "self": Claude Code updates itself
# (unless its updater is off). "manager": a package manager, run by a person or by Pit Stop. "pin": a
# version manager that holds the version written in its config until that changes.
METHODS = {
    "native":   ("self",    "claude update"),
    "npm":      ("self",    "claude update"),
    "homebrew": ("manager", "brew upgrade --cask {cask}"),
    "winget":   ("manager", "winget upgrade Anthropic.ClaudeCode"),
    "apt":      ("manager", "sudo apt update && sudo apt upgrade claude-code"),
    "dnf":      ("manager", "sudo dnf upgrade claude-code"),
    "apk":      ("manager", "apk update && apk upgrade claude-code"),
    "mise":     ("pin",     "mise use -g claude@latest"),
    "asdf":     ("pin",     "asdf install claude latest, then set claude to that version in ~/.tool-versions"),
    "nix":      ("pin",     "update the nix profile or flake that provides claude-code"),
    "unknown":  ("unknown", ""),
}


def _norm(p):
    return (p or "").replace("\\", "/")


def classify(real, link=None, exists=os.path.exists):
    """The install method for a claude program at REAL (its path with links
    followed; LINK the path found on PATH). Pure but for EXISTS (for system
    packages, which file the package manager keeps)."""
    r, l = _norm(real), _norm(link)
    both = r + "\n" + l
    if "/.local/share/claude/versions/" in r:
        return "native"
    if "/mise/installs/claude" in both or "/mise/shims/claude" in l or os.path.basename(r) == "mise":
        return "mise"     # a mise shim resolves to the mise program itself (seen on two Linux machines, 2026-11-16)
    if re.search(r"/\.?asdf/(installs/claude|shims/claude)", both):
        return "asdf"
    if "/nix/store/" in both:
        return "nix"
    if "/node_modules/@anthropic-ai/claude-code" in r:
        return "npm"
    if "/Caskroom/claude-code" in r or "/Cellar/claude-code" in r or "/linuxbrew/" in both:
        return "homebrew"
    if "/WinGet/" in both or "/winget/" in both.lower():
        return "winget"
    if re.match(r"^/(usr|opt)/", r) and not re.match(r"^/(opt/homebrew|usr/local/Homebrew)/", r):
        for name, marker in (("apt", "/var/lib/dpkg/info/claude-code.list"),
                             ("apk", "/lib/apk/db/installed"),
                             ("dnf", "/var/lib/rpm")):
            if exists(marker):
                return name
    if re.search(r"/(\.local/bin|AppData/Local/Microsoft/WindowsApps)/claude(\.exe)?$", l) and \
            "/.local/share/claude/" in r:
        return "native"
    return "unknown"


def version_from_path(real, method):
    """The version, when the folder layout says it (no program run). Or None."""
    r = _norm(real)
    if method == "native":
        m = re.search(r"/versions/(\d+\.\d+\.\d+)(?:/|$)", r)
        return m.group(1) if m else None
    if method in ("mise", "asdf"):
        m = re.search(r"/installs/claude(?:-code)?/(\d+\.\d+\.\d+)/", r)
        return m.group(1) if m else None
    if method == "homebrew":
        m = re.search(r"/(?:Caskroom|Cellar)/claude-code(?:@\w+)?/(\d+\.\d+\.\d+)(?:[/,_]|$)", r)
        return m.group(1) if m else None
    if method == "npm":
        i = r.find("/node_modules/@anthropic-ai/claude-code")
        if i >= 0:
            pkg = pc.read_json(r[:i] + "/node_modules/@anthropic-ai/claude-code/package.json", {})
            v = pkg.get("version") if isinstance(pkg, dict) else None
            return v if isinstance(v, str) and VER.fullmatch(v) else None
    return None


_BY_RUNNING = {}


def mise_version(path, folder=None, env=None):
    """G6.35 (row P159): the version a mise claude at PATH starts, read from the names in mise's installs folder, with
    nothing run: the pinned version when it is there, else the newest there that the pin allows ("latest", no pin, or a
    prefix such as 2.1). None when that cannot be read so."""
    env = os.environ if env is None else env
    n = _norm(path)
    i = n.lower().find("/mise/shims/")
    if i >= 0:
        data = n[:i + len("/mise")]
    else:
        data = env.get("MISE_DATA_DIR") or os.path.join(env.get("XDG_DATA_HOME") or os.path.join(pc.HOME, ".local", "share"), "mise")
    have = []
    for name in ("claude", "claude-code"):
        d = os.path.join(data, "installs", name)
        try:
            have += [v for v in os.listdir(d) if VER.fullmatch(v) and os.path.isdir(os.path.join(d, v))
                     and not os.path.islink(os.path.join(d, v))]
        except OSError:
            continue
    pin = tool_pin("mise", folder)[1]
    if pin and VER.fullmatch(pin):
        return pin if pin in have else None
    if pin and pin != "latest":
        if not re.fullmatch(r"\d+(?:\.\d+)?", pin):
            return None
        have = [v for v in have if v.startswith(pin + ".")]
    return max(have, key=pc.vkey) if have else None


def version_by_running(path, run=None):
    """`claude --version`, read as x.y.z; None when it fails or says something else. G6.35 (row P159): where PATH runs
    mise (its program, or a shim, which is mise itself), nothing is run and the version is read from mise's installs
    folder (mise_version). Else one run of a program per read, its answer kept while the program file is the same."""
    if pc.runs_mise(path):
        return mise_version(path)
    if pc.cmd_refused(path):      # G6.44: never started; describe() says why
        return None
    key = None
    if run is None:
        try:
            st = os.stat(path)
            key = (path, st.st_ino, st.st_size, st.st_mtime_ns)
        except (OSError, TypeError, ValueError):
            key = None
        if key in _BY_RUNNING:
            return _BY_RUNNING[key]
    go = run or (lambda c: subprocess.run(c, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL))
    try:
        r = go([path, "--version"])
        m = VER.search(r.stdout or "") if r.returncode == 0 else None
        v = m.group(0) if m else None
    except Exception:
        v = None
    if key is not None:
        _BY_RUNNING[key] = v
    return v


# G6.19 (row P17): which Claude Code a person's sessions really run. What running sessions execute comes first;
# then the claude setup found in the person's own session, kept in KEPT_FILE; else "could not be told". A PATH alone
# is never the answer (a timer's is short, and can hold a copy nothing runs), except on Windows, where no timer runs.
KEPT_FILE = os.path.join(pc.STATE_DIR, "claude-path.json")
SYSTEM_PLACES = ("/opt/homebrew/bin", os.path.join(os.sep, "home", "linuxbrew", ".linuxbrew", "bin"),
                 "/usr/local/bin", "/usr/bin")
NAMES = {"native": "Anthropic's native installer", "npm": "npm", "homebrew": "Homebrew", "winget": "WinGet",
         "apt": "apt", "dnf": "dnf", "apk": "apk", "mise": "mise", "asdf": "asdf", "nix": "nix"}
NPM_PKG = "/node_modules/@anthropic-ai/claude-code"
# npm updates a package by renaming its folder to .claude-code-XXXXXXXX and deleting it: a session running through an
# update then reads as that name (seen 2026-11-30 on a stock Linux machine, npm 9.2.0). Same install.
NPM_MOVED = re.compile(r"/node_modules/@anthropic-ai/\.claude-code-[A-Za-z0-9_-]+/")


def install_key(real, link=None):
    """Which install a program belongs to, the same for every version of it: (method, where)."""
    method, r = classify(real, link), _norm(real)
    if method == "native":
        return method, r[:r.find("/versions/") + len("/versions")]
    if method == "npm":
        return method, r[:r.find(NPM_PKG) + len(NPM_PKG)]
    if method == "homebrew":
        m = re.search(r"^(.*)/(?:Caskroom|Cellar)/([^/]+)", r)
        return method, f"{m.group(1)} {m.group(2)}" if m else ""
    if method == "unknown":
        return method, VER.sub("*", r)
    return method, ""            # one of each per user: mise, asdf, nix, WinGet, a system package


def _is_claude(path):
    base = os.path.basename(_norm(path))
    return bool(base in ("claude", "claude.exe") or (VER.fullmatch(base) and pc.NATIVE_VERSIONS in _norm(path))
                or NPM_PKG + "/" in _norm(path) or ("/nix/store/" in path and "claude" in base))


def _ps(pid, what):
    r = subprocess.run(pc.by_full_path(["ps", "-ww", "-o", f"{what}=", "-p", str(pid)]), capture_output=True, text=True,
                       timeout=10, stdin=subprocess.DEVNULL)
    return (r.stdout or "").strip()


def program_of(pid, proc="/proc"):
    """The Claude Code program file process PID runs, or None when it cannot be read or is not one. An npm build
    can run as node: then it is the script node was started with."""
    try:
        linux = os.path.isdir(os.path.join(proc, "self"))
        exe = os.readlink(os.path.join(proc, str(pid), "exe")) if linux else _ps(pid, "comm")
        exe = exe[:-len(" (deleted)")] if exe.endswith(" (deleted)") else exe
        exe = NPM_MOVED.sub(NPM_PKG + "/", exe)
        exe = exe if linux or not os.path.isabs(exe) else os.path.realpath(exe)
        if os.path.isabs(exe) and _is_claude(exe):
            return exe
        if linux:
            with open(os.path.join(proc, str(pid), "cmdline"), "rb") as f:
                argv = f.read(100_000).decode("utf-8", "replace").split("\0")
        else:
            argv = _ps(pid, "args").split()
        for a in argv[1:4]:
            if os.path.isabs(a) and NPM_PKG + "/" in _norm(os.path.realpath(a)):
                return os.path.realpath(a)
    except Exception:
        pass
    return None


def _pid_reused(row, proc="/proc"):
    """True when the process now under this row's pid is not the one the row was written for (Linux: its start time)."""
    try:
        want = str(row["procStart"])
        with open(os.path.join(proc, str(row["pid"]), "stat")) as f:
            return want.isdigit() and f.read().rsplit(")", 1)[1].split()[19] != want
    except Exception:
        return False


def session_programs(program=None):
    """Source (1): ([the program file of each running terminal session], how many could not be read, why or None).
    A session in an editor or a desktop app runs that app's own copy, which is not this machine's install: not
    counted. A list that cannot be read is never "no sessions"."""
    program = program or program_of
    win = os.name == "nt"                     # G6.42: the list is read there too; a session's program is not, yet
    state, names = pc.sessions_listing()      # P227: the one listing; a folder not listed is never "none running"
    if state == "missing":
        return [], 0, None                    # no update is stopped for it (G6.19); none_running_said() says why
    if state != "listed":
        return [], 1, names
    progs, unread = [], 0
    for n in names:
        try:
            with open(os.path.join(pc.SESSIONS, n)) as f:
                row = json.load(f)
            pid = int(row["pid"])
        except FileNotFoundError:
            continue                          # it ended between the listing and the read
        except Exception:
            unread += not n[:-5].isdigit() or pc.pid_alive(n[:-5])
            continue
        if not pc.pid_alive(pid) or _pid_reused(row) or row.get("kind") not in (None, "interactive") \
                or row.get("entrypoint") not in (None, "cli"):
            continue
        if win:
            unread += 1
            continue
        p = program(pid)
        if p:
            progs.append(p)
        elif pc.pid_alive(pid):
            unread += 1
    if win and unread:
        return progs, unread, (f"{unread} running session(s) are listed, and on Windows this Pit Stop does not read the "
                               "program a session runs yet")
    return progs, unread, (f"the program {unread} running session(s) execute could not be read" if unread else None)


def kept_claude(path=None):
    """Source (2): ("there", the claude setup kept, None), ("none", None, why) or ("unread", None, why)."""
    path = path or KEPT_FILE
    try:
        with open(path) as f:
            p = json.load(f)["path"]
        if not isinstance(p, str) or not os.path.isabs(p):
            raise ValueError
    except FileNotFoundError:
        return "none", None, "setup has not kept which claude your sessions start"
    except Exception as e:
        return "unread", None, f"the note setup keeps of which claude your sessions start could not be read ({type(e).__name__})"
    if not os.path.exists(p):
        return "none", None, "the claude setup kept a note of is no longer there"
    return "there", p, None


def _places(path_env=None):
    """Where a claude can stand, as paths: each PATH folder, the one setup kept, and the usual folders."""
    dirs = (path_env if path_env is not None else os.environ.get("PATH", os.defpath)).split(os.pathsep)
    h = pc.HOME
    dirs += [os.path.join(h, ".local", "bin"), os.path.join(pc.CLAUDE_DIR, "local"), os.path.join(h, ".npm-global", "bin"),
             os.path.join(h, ".local", "share", "mise", "shims"), os.path.join(h, ".asdf", "shims"),
             os.path.join(h, ".nix-profile", "bin"), *SYSTEM_PLACES]
    out = []
    for d in dirs:
        p = pc.on_path("claude", d) if d and os.path.isabs(d) else None
        if p and p not in out:
            out.append(p)
    return out


def _newest(reals, method):
    return max(reals, key=lambda r: (os.path.exists(r), pc.vkey(version_from_path(r, method) or "0")))


def none_running_said():
    """P227 (G6.42): the words for no session's program found, by how this process last read the list of sessions:
    "no session is running" only where it was read and held none. Run on its own, this process has read no list yet:
    it reads the folder first (no other program is asked)."""
    if pc.LAST_READ is None:
        pc.live_sessions(use_cli=False)
    last = pc.LAST_READ
    if last[0] != "not read" and not last[1] and not pc.UNREAD_PIDS:
        return "no session is running to read it from"
    if last[0] == "not read":
        if pc.CLI_NOT_READ:
            return pc.CLI_NOT_READ[0].lower() + pc.CLI_NOT_READ[1:]
        return last[2] or "the list of running sessions was not read"    # the folder's reason, from that same read
    return "the program a running session executes was not read"


def find_install(path_env=None, programs=None):
    """Which Claude Code this machine's sessions run (G6.19): {"path", "real", "key", "source": "sessions" | "setup" |
    "path" | None, "running": [(key, real, sessions)], "others": [(path, real, key)], "why": when it could not be
    told, "blocked": why no update may act on it, or None}. PATH_ENV: the PATH of a person's own session, as setup
    reads it, standing in for what setup kept."""
    progs, unread, why = programs or session_programs()
    groups = {}
    for p in progs:
        groups.setdefault(install_key(p), []).append(p)
    state, kept, kept_why = kept_claude()
    own = pc.on_path("claude", path_env) if path_env is not None or os.name == "nt" else None
    if os.name == "nt" and not progs and (own or kept):
        why = None      # G6.42: there the list's reason counts only where neither own nor kept told which claude it is
    places = ([own] if own else []) + ([kept] if kept else []) + _places(path_env)
    # a group's path and version are its NEWEST session's: "mixed" names the groups whose sessions run several versions
    mixed = sorted(k for k, v in groups.items() if len({version_from_path(r, k[0]) for r in v}) > 1)
    running = sorted(((k, _newest(v, k[0]), len(v)) for k, v in groups.items()),
                     key=lambda g: (-g[2], g[0]))
    d = {"path": None, "real": None, "key": None, "source": None, "running": running, "mixed": mixed, "others": [],
         "why": None, "blocked": None}
    if running:
        key, real, _ = running[0]
        d.update(key=key, real=real, source="sessions")
        if key[0] == "npm" and key[1].endswith("/lib" + NPM_PKG):
            places.append(os.path.join(key[1][:-len("/lib" + NPM_PKG)], "bin", "claude"))
        if key[0] == "native":
            places.append(os.path.join(key[1][:-len("/.local/share/claude/versions")], ".local", "bin", "claude"))
        link = next((p for p in places if os.path.exists(p) and install_key(os.path.realpath(p), p) == key), None)
        if link:
            d.update(path=link, real=os.path.realpath(link))
        elif key[0] == "native":
            try:
                v = max((x for x in os.listdir(key[1]) if VER.fullmatch(x)), key=pc.vkey, default=None)
            except OSError:
                v = None
            if v:
                d.update(path=os.path.join(key[1], v), real=os.path.join(key[1], v))
        elif key[0] != "npm" and os.path.exists(real):
            d.update(path=real)
    elif own or kept:
        p = own or kept
        d.update(path=p, real=os.path.realpath(p), key=install_key(os.path.realpath(p), p),
                 source="path" if own and os.name == "nt" and path_env is None else "setup")
    else:
        d["why"] = f"{why or none_running_said()}, and {kept_why or 'setup kept none'}"
    seen = {d["key"]} | {k for k, _, _ in running}
    for p in places:
        r = os.path.realpath(p)
        k = install_key(r, p)
        if k not in seen and os.path.exists(p):
            seen.add(k)
            d["others"].append((p, r, k))
    if len(running) > 1:
        d["blocked"] = ("sessions here run more than one Claude Code ("
                        + "; ".join(f"{n} run {_said(k, r, mixed=k in mixed)}" for k, r, n in running) + "), so nothing is updated")
    elif why:
        d["blocked"] = f"{why}, so which copy to update is not known"
    elif d["why"]:
        d["blocked"] = f"which Claude Code sessions here run could not be told: {d['why']}"
    return d


def _said(key, real, paths=True, mixed=False):
    """REAL is the group's newest program; MIXED: its sessions run several versions, so no version is said of them all."""
    v = version_from_path(real, key[0])
    v = v and (f", its folder at {v}" if key[0] == "npm" else f" {v}")      # npm's folder can be newer than what runs
    if mixed:
        v = f", in more than one version, the newest among them{v or ' not read'}"
    return (f"{NAMES.get(key[0], 'an install Pit Stop does not know')}" + (v or "")
            + (f" ({real.replace(pc.HOME, '~')})" if paths else ""))


def find_claude(path_env=None):
    """(path, real path) of the Claude Code this machine's sessions run (find_install), or (None, None)."""
    d = find_install(path_env)
    return d["path"], d["real"]


def tool_pin(method, folder=None, home=None):
    """For a version manager: (file, value) of the line that picks claude's
    version, nearest to FOLDER first, then the user's global file. (None, None)
    when no file names it."""
    home = home or pc.HOME
    if method == "mise":
        names = ("mise.toml", ".mise.toml", "mise.local.toml", ".tool-versions")
        glob_files = [os.path.join(home, ".config", "mise", "config.toml"), os.path.join(home, ".tool-versions")]
    elif method == "asdf":
        names = (".tool-versions",)
        glob_files = [os.path.join(home, ".tool-versions")]
    else:
        return None, None
    files = []
    d = os.path.abspath(folder) if folder else None
    while d:
        files += [os.path.join(d, n) for n in names]
        up = os.path.dirname(d)
        d = None if up == d else up
    for f in files + glob_files:
        try:
            with open(f, errors="replace") as fh:
                text = fh.read(200_000)
        except OSError:
            continue
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            m = re.match(r'^"?claude(?:-code)?"?\s*=\s*"([^"]+)"', line) or \
                re.match(r"^claude(?:-code)?\s+(\S+)", line)
            if m:
                return f, m.group(1)
    return None, None


def needs_admin(method, real, access=os.access):
    """True when updating this install needs an administrator (Pit Stop never uses sudo): system
    packages always; npm or native when the folder holding Claude Code is not writable by this user
    (an npm install under /usr/lib, seen 2026-11-16). Pure but for ACCESS."""
    if method in ("apt", "dnf", "apk"):
        return True
    r = _norm(real)
    if method == "npm":
        i = r.find("/node_modules/@anthropic-ai/claude-code")
        return i >= 0 and not access(r[:i] + "/node_modules", os.W_OK)
    if method == "native":
        i = r.find("/versions/")
        return i >= 0 and not access(r[:i + len("/versions")], os.W_OK)
    return False


def channel(method, real=None, settings=None):
    """The release channel this install follows: "latest" or "stable"."""
    if method == "homebrew":
        return "latest" if "/claude-code@latest" in _norm(real) else "stable"
    if method in ("native", "npm"):
        s = settings if settings is not None else pc.read_json(os.path.join(pc.CLAUDE_DIR, "settings.json"), {})
        c = s.get("autoUpdatesChannel") if isinstance(s, dict) else None
        return c if c in ("latest", "stable") else "latest"
    return "latest"


def release_check_allowed(env=None, cfg=None):
    env = os.environ if env is None else env
    if cfg is None:
        cfg, unread = pc.config_read()
        if unread:      # G6.47: it may switch this check off
            return False
    if any(env.get(k) for k in ("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_UPDATES")):
        return False
    return cfg.get("release_check", True) is not False


def fetch_release(chan, opener=None):
    """The version number Anthropic publishes for CHAN, or None."""
    import urllib.request
    opener = opener or (lambda req: urllib.request.urlopen(req, timeout=10))
    try:
        req = urllib.request.Request(RELEASES + chan, headers={"User-Agent": "pit-stop-release-check"})
        with opener(req) as r:
            body = r.read(64).decode("ascii", "replace").strip()
        return body if VER.fullmatch(body) else None
    except Exception:
        return None


def newest_released(chan, now=None, fetch=None, path=None, allowed=None, write=True):
    """The newest version on CHAN and when Pit Stop first saw it: (version, first_seen) or (None, None)."""
    return release_answer(chan, now, fetch, path, allowed, write)[:2]


def release_answer(chan, now=None, fetch=None, path=None, allowed=None, write=True):
    """newest_released(), with when that answer was read from the server (None: not known) and whether the server was
    asked now and gave none (G6.53): (version, first_seen, read_at, failed).
    Asked at most every RELEASE_EVERY; the last answer is kept for when the server cannot be reached.
    WRITE False: never write the cache file (a hand run that promises to write nothing)."""
    now = time.time() if now is None else now
    path = path or RELEASED_FILE
    data = pc.read_json(path, {})
    data = data if isinstance(data, dict) else {}
    row = data.get(chan) if isinstance(data.get(chan), dict) else {}
    fresh = isinstance(row.get("checked"), (int, float)) and now - row["checked"] < RELEASE_EVERY
    failed = False
    if not fresh and (release_check_allowed() if allowed is None else allowed):
        v = (fetch or fetch_release)(chan)
        failed = not v
        if v:
            if v != row.get("version"):
                row = {"version": v, "first_seen": now}
            row["checked"] = now
            data[chan] = row
            try:
                if not write:
                    raise OSError("read-only run")
                pc.write_json_atomic(path, data, mode=0o644)
            except OSError:
                pass
    v = row.get("version")
    at = row.get("checked") if isinstance(row.get("checked"), (int, float)) and not isinstance(row.get("checked"), bool) else None
    return (v, row.get("first_seen"), at, failed) if isinstance(v, str) and VER.fullmatch(v) else (None, None, None, failed)


def release_check_off(env=None):
    """What switched the release check off, for a person to read, or None: it is on (or whether it is could not be read)."""
    env = os.environ if env is None else env
    for k in ("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "DISABLE_UPDATES"):
        if env.get(k):
            return f"{k} is set"
    cfg, unread = pc.config_read()
    return None if unread or cfg.get("release_check", True) is not False else "\"release_check\": false in ~/.claude/pit-stop/config.json"


def release_said(m, now):
    """G6.53: (the line that says what the newest RELEASED Claude Code is and when that was read, state): "ok", "behind",
    "off" (its check is switched off) or "unread". The newest installed here is never said as the newest there is."""
    if not m:
        return "Newest released: could not be read.", "unread"
    rel, at = m.get("released"), m.get("released_at")
    off = release_check_off()
    if off:
        return f"Newest released: not checked, because release checks are switched off ({off}).", "off"
    if not rel:
        return "Newest released: could not be read (the download server gave no answer).", "unread"
    when = "read at an unknown time" if at is None or at > now + 60 else f"read at {time.strftime('%a %Y-%m-%d %H:%M %Z', time.localtime(at))}"
    if m.get("released_failed") or at is None or now - at > 86400:
        return f"Newest released: could not be read now; {rel} was the newest when last {when}.", "behind" if m.get("behind") else "unread"
    if not m.get("installed"):
        return f"Newest released: {rel}, {when}. Which Claude Code this machine has could not be told.", "unread"
    return f"Newest released: {rel}, {when}.", "behind" if m.get("behind") else "ok"


def released_read(chan, path=None):
    """When Pit Stop last read the newest release on CHAN (the kept answer's time), or None (G6.40)."""
    data = pc.read_json(path or RELEASED_FILE, {})
    row = data.get(chan) if isinstance(data, dict) and isinstance(data.get(chan), dict) else {}
    t = row.get("checked")
    return t if isinstance(t, (int, float)) and not isinstance(t, bool) else None


def updater_state(method, env=None, settings=None):
    """Whether Claude Code updates itself here: "on", "off (<why>)", or "not used (<method>)"."""
    if METHODS.get(method, ("unknown",))[0] != "self":
        if os.environ.get("CLAUDE_CODE_PACKAGE_MANAGER_AUTO_UPDATE") and method in ("homebrew", "winget"):
            return "on (CLAUDE_CODE_PACKAGE_MANAGER_AUTO_UPDATE)"
        return f"not used ({method} decides)"
    env = os.environ if env is None else env
    for k in ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER"):
        if env.get(k):
            return f"off ({k})"
    s = settings if settings is not None else pc.read_json(os.path.join(pc.CLAUDE_DIR, "settings.json"), {})
    e = (s.get("env") or {}) if isinstance(s, dict) else {}
    for k in ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER"):
        if isinstance(e, dict) and e.get(k):
            return f"off ({k} in settings.json)"
    return "on"


def machine(folder=None, now=None, fetch=None, path_env=None, run=None, allowed=None, write=True, programs=None):
    """Everything Pit Stop says about this machine's Claude Code, as a dict (PROGRAMS: session_programs(), when read):
    method, path, real, installed (what a new session starts), channel,
    released (newest on that channel) and released_seen, behind (bool),
    pin (file, value) for a version manager, who ("self", "manager", "pin",
    "unknown"), update (the one command), updater, restart_ok; source, running,
    others, told, why and blocked as find_install() gives them (G6.19)."""
    d = find_install(path_env, programs)
    link, real = d["path"], d["real"]
    method = d["key"][0] if d["key"] else "unknown"
    installed = None
    if real:
        installed = version_from_path(real, method) or (version_by_running(link, run) if link else None)
    if not installed and method == "native":
        installed = pc.newest_installed_version()
    chan = channel(method, real)
    released, seen, read_at, failed = release_answer(chan, now, fetch, allowed=allowed, write=write)
    pin = tool_pin(method, folder)
    who, cmd = METHODS.get(method, METHODS["unknown"])
    admin = bool(real) and needs_admin(method, real)
    if admin and method == "npm":
        who, cmd = "admin", ("sudo npm install -g @anthropic-ai/claude-code@latest (needs an administrator), "
                             "or move to Anthropic's installer, which needs none: claude install")
    elif admin and method == "native":
        who = "admin"
    if method == "homebrew":
        cmd = cmd.format(cask="claude-code@latest" if chan == "latest" else "claude-code")
    if method == "mise" and pin[0] and pin[0] != os.path.join(pc.HOME, ".config", "mise", "config.toml"):
        cmd = f"mise use claude@latest (in {os.path.dirname(pin[0]).replace(pc.HOME, '~')})"
    behind = bool(installed and released and pc.vkey(installed) < pc.vkey(released))
    wsl = False
    try:
        with open("/proc/version") as f:
            wsl = "microsoft" in f.read().lower()
    except OSError:
        pass
    restart_ok = (any(k[0] == "native" for k, _, _ in d["running"]) if d["running"] else method == "native") and (sys.platform == "darwin" or sys.platform.startswith("linux")) and not wsl
    return {"method": method, "path": link, "real": real, "installed": installed, "channel": chan,
            "released": released, "released_seen": seen, "released_at": read_at, "released_failed": failed, "behind": behind, "pin": list(pin), "who": who,
            "update": cmd, "updater": updater_state(method), "restart_ok": restart_ok, "admin": admin,
            "key": list(d["key"] or []), "source": d["source"], "told": d["source"] is not None, "why": d["why"],
            "mark": list(update_mark()), "blocked": d["blocked"], "running": [[list(k), r, n] for k, r, n in d["running"]],
            "mixed": [list(k) for k in d["mixed"]],     # "running" holds each group's newest; these run several versions
            "others": [[p, r, list(k)] for p, r, k in d["others"]]}


def held_by_owner(cfg=None):
    """The owner's word to leave Claude Code's version alone: "hold_claude_version" in
    ~/.claude/pit-stop/config.json, true (hold whatever is installed) or a version string
    (hold that one). Returns the reason, or None. G6.47: a config.json that is there and cannot be read may hold
    that word, so it is a reason too."""
    if cfg is None:
        cfg, unread = pc.config_read()
        if unread:
            return f"{unread}, so whether its owner holds the version is not known"
    h = cfg.get("hold_claude_version")
    if h is True:
        return "held by its owner (hold_claude_version in ~/.claude/pit-stop/config.json)"
    if isinstance(h, str) and h.strip():
        return f"held at {h.strip()} by its owner (hold_claude_version)"
    return None


def switched_off_by_owner(env=None, settings=None):
    """DISABLE_UPDATES or DISABLE_AUTOUPDATER, in the environment or in the "env" of
    ~/.claude/settings.json: the owner's no to updates, whatever the install method.
    Returns the reason, or None."""
    env = os.environ if env is None else env
    for k in ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER"):
        if env.get(k):
            return f"its owner switched Claude Code's updates off ({k})"
    s = settings if settings is not None else pc.read_json(os.path.join(pc.CLAUDE_DIR, "settings.json"), {})
    e = (s.get("env") or {}) if isinstance(s, dict) else {}
    for k in ("DISABLE_UPDATES", "DISABLE_AUTOUPDATER"):
        if isinstance(e, dict) and e.get(k):
            return f"its owner switched Claude Code's updates off ({k} in settings.json)"
    return None


def update_plan(m, cfg=None, which=pc.on_path, env=None, settings=None):
    """What Pit Stop may run to bring this machine's Claude Code to the newest release:
    (argv, None) or (None, why not). Never sudo, never a project's own pin, never against the
    owner's word (hold_claude_version, or Claude Code's updater switched off). Pure but for CFG
    and WHICH. The helper runs it (restart.json "claude_updates": "auto"); running sessions keep
    their version until their restart, which the helper does at a break."""
    if m.get("told") is False:            # G6.19: never a copy guessed from a PATH
        return None, m.get("blocked")
    if not m.get("behind"):
        return None, "current" if m.get("released") else "newest release not known (check off or offline)"
    held = held_by_owner(cfg) or switched_off_by_owner(env, settings)
    if held:
        return None, held
    if m.get("blocked"):
        return None, m["blocked"]
    if takes_native_away(m):
        return None, f"it has a native install beside it, and {TAKES_AWAY}; a person chooses which one stays"
    method, rel = m.get("method"), m.get("released")
    if m.get("admin") or method in ("apt", "dnf", "apk"):
        return None, "needs an administrator; Pit Stop never uses sudo"
    if method in ("native", "npm"):
        if (m.get("updater") or "").startswith("off"):
            return None, f"its owner switched Claude Code's updates {m['updater']}"
        prog = m.get("path")              # never `which`: the PATH can hold a copy no session runs (G6.19)
        return ([prog, "update"], None) if prog else (None, "no claude program found")
    if method == "homebrew":
        cask_at = re.search(r"^(.*)/(?:Caskroom|Cellar)/", _norm(m.get("real")))   # that install's own brew
        brew = os.path.join(cask_at.group(1), "bin", "brew") if cask_at else which("brew")
        brew = brew if brew and (not cask_at or os.path.exists(brew)) else None
        cask = "claude-code@latest" if m.get("channel") == "latest" else "claude-code"
        return ([brew, "upgrade", "--cask", cask], None) if brew else (None, "its brew was not found")
    if method == "mise":
        mise = (m.get("real") if os.path.basename(m.get("real") or "") == "mise" else None) or which("mise")
        if not mise:
            return None, "mise not found on PATH"
        f, v = (m.get("pin") or [None, None])[:2]
        if f and f not in (os.path.join(pc.HOME, ".config", "mise", "config.toml"),):
            return None, f"pinned in a project's own file ({f.replace(pc.HOME, '~')}); Pit Stop moves only the global pin"
        if v and not VER.fullmatch(v):   # "latest" or a prefix: install what it now resolves to
            # G6.34 (row P158): --no-prune, so the version a session still runs is not scheduled for removal
            return [mise, "upgrade", "--no-prune", "claude"], None
        return [mise, "use", "-g", f"claude@{rel}"], None
    if method == "winget":
        return None, "WinGet updates run on Windows, where the helper does not run yet"
    return None, f"{method} installs are moved by a person ({m.get('update') or 'see its manager'})"


BEHIND_FILE = os.path.join(pc.STATE_DIR, "machine-behind.json")


def behind_for(m, now=None, path=None, write=True):
    """Seconds this machine's Claude Code has been behind the newest release,
    counted from the first time Pit Stop saw it behind (kept across new
    releases, so a machine held for weeks while releases come daily still
    reads as weeks), or None when it is current or cannot be told."""
    now = time.time() if now is None else now
    path = path or BEHIND_FILE
    row = pc.read_json(path, {})
    row = row if isinstance(row, dict) else {}
    if not m.get("behind"):
        if row and write:
            try:
                os.remove(path)
            except OSError:
                pass
        return None
    since = row.get("since") if isinstance(row.get("since"), (int, float)) else None
    if row.get("of") and m.get("key") and row["of"] != m["key"]:
        since = None                      # the count was another install's (G6.19)
    if since is None:
        since = now
        if write:
            try:
                pc.write_json_atomic(path, {"since": now, "installed": m.get("installed"), "of": m.get("key")}, mode=0o644)
            except OSError:
                pass
    return max(0, now - since)


def describe(m, now=None, paths=True, behind_s=None):
    """Plain lines about M (from machine()) for a person; the last line says what to do, when anything.
    PATHS False: no file paths (a page to show others: a project's own pin file names the project)."""
    now = time.time() if now is None else now
    name = NAMES.get(m["method"])
    no = pc.cmd_refused(m.get("path"))      # G6.44
    out = [f"Claude Code here: {m['installed'] or ('version not read: ' + no if no else 'version unknown')}"
           + (f", installed with {name}" if name else ", installed in a way Pit Stop does not know")
           + (f" ({m['real'].replace(pc.HOME, '~')})" if m.get("real") and paths else "" if m.get("real")
              else " (no claude found on PATH)")]
    if m.get("told") is False:
        out = [f"Claude Code here: could not be told which one your sessions run: {m['why']}. "
               f"Run /pit-stop setup from one of your sessions"]
    out += disagreement(m, paths)
    kept = m.get("released_from") == "kept"   # G6.40: a read that asks no server says how old its answer is
    if m["released"]:
        read = m.get("released_read")
        when = ("" if not kept else ", as Pit Stop last read it at an unknown time" if read is None or read > now
                else ", as Pit Stop last read it under an hour ago" if now - read < 3600
                else f", as Pit Stop last read it {hours(now - read)} ago")
        out.append(f"Newest on the {m['channel']} channel: {m['released']}" + when
                   + ("" if m["behind"] or not m.get("installed") else " (this machine has it)" if not kept or (
                       read is not None and 0 <= now - read < 86400) else " (this machine had it then)"))   # G6.20, G6.53
    elif kept:
        out.append("Newest release: could not tell (Pit Stop holds no answer it can read; the checkup asks no server)")
    else:
        out.append("Newest release: not checked (switched off, or the download server could not be reached)")
    if m["behind"]:
        age = (now - m["released_seen"]) if m.get("released_seen") else None
        held = m["pin"][0] and m["pin"][1] and VER.fullmatch(m["pin"][1] or "")
        why = (HELD_TWO + (f"; behind for {hours(behind_s)}" if behind_s else "")      # G6.41 (row P222)
               if len(m.get("running") or []) > 1 else
               f"held at {m['pin'][1]} by " + (m['pin'][0].replace(pc.HOME, '~') if paths else f"a {m['method']} config file")
               if held else
               "it is installed where only an administrator can change it" if m.get("admin") else
               "Claude Code's own updater is " + m["updater"] if m["who"] == "self" else
               f"{name or 'its package manager'} updates it, not Claude Code")
        out.append(f"BEHIND: {why}" + (f"; Pit Stop has known of {m['released']} for {hours(age)}" if age and age >= 3600 else "")
                   + (f". To move it: {mover(m, paths)}" if m["update"] else ""))
    return out + mark_lines(m, now, paths)


TAKES_AWAY = "Claude Code's own update of an npm copy can remove the native install's claude command"
HELD_TWO = ("Pit Stop holds the update: this machine's sessions run more than one Claude Code, and it updates none of "
            "them until they run one")     # G6.41 (row P222): the reason, never Claude Code's own updater then


def takes_native_away(m):
    """True for an npm copy with a native install beside it. Seen 2026-11-30 (Claude Code 2.1.280 and 2.1.332, stock
    Linux, by hand, no Pit Stop): with installMethod "global" on record, `claude update` of the npm copy removed
    ~/.local/bin/claude. Pit Stop never runs that."""
    return m.get("method") == "npm" and any(k[0] == "native" for _, _, k in m.get("others") or [])


def mover(m, paths=True):
    """The one command that moves M. With another claude here, `claude update` says which copy it means (G6.19)."""
    if m["update"] == "claude update" and paths and m.get("path") and (m.get("others") or len(m.get("running") or []) > 1):
        return f"{m['path'].replace(pc.HOME, '~')} update" + (
            f" (there is a native install too: {TAKES_AWAY}, so choose first which one stays)" if takes_native_away(m)
            else "")
    return m["update"]


def disagreement(m, paths=True):
    """The lines that name every other install, and say so when they disagree (G6.19): none is chosen in silence."""
    run, out = m.get("running") or [], []
    if len(run) > 1:
        out.append("Sessions here run more than one Claude Code: "
                   + "; ".join(f"{n} session(s) run {_said(k, r, paths, list(k) in (m.get('mixed') or []))}" for k, r, n in run)
                   + ". Pit Stop updates none of them until they run one")
    elif m.get("blocked") and m.get("told"):
        out.append(f"{m['blocked'][0].upper()}{m['blocked'][1:]}")
    for p, r, k in m.get("others") or []:
        v = version_from_path(r, k[0])
        out.append(f"Another Claude Code is here: {NAMES.get(k[0], 'an install Pit Stop does not know')}"
                   + (f" {v}" if v else "") + (f" ({p.replace(pc.HOME, '~')})" if paths else "")
                   + ("; no session runs it" if m.get("source") == "sessions" and not (m.get("blocked") and len(run) < 2)
                      else "; whether a session runs it is not known" if m.get("told") is False or m.get("blocked")
                      else "; it is not the one setup found in your own session" if m.get("source") == "setup" else ""))
    return out


MARK_SAYS = {"native": "native", "npm-global": "npm", "npm-local": "npm"}      # its updaters, in its own words


def update_mark(path=None):
    """G6.21 (row P98): Claude Code's own record of its last update attempt, read and never changed: ("none", None) when
    it has none, ("success", None), ("failed", {"at", "by", "to", "code"}) or ("unread", why). Its form is Claude
    Code's (read from 2.1.333: timestamp, path, outcome success or failed, version_to, error_code); any other form is
    "unread", never a success."""
    path = path or os.path.join(pc.CLAUDE_DIR, ".last-update-result.json")
    try:
        with open(path) as f:
            d = json.load(f)
    except FileNotFoundError:
        return "none", None
    except Exception as e:
        return "unread", f"it could not be read ({type(e).__name__})"
    if not isinstance(d, dict) or d.get("outcome") not in ("success", "failed"):
        return "unread", "it has a form this Pit Stop does not know"
    if d["outcome"] == "success":
        return "success", None
    at = None
    try:
        import calendar
        at = calendar.timegm(time.strptime(str(d.get("timestamp"))[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        pass
    to, code = str(d.get("version_to") or ""), str(d.get("error_code") or "")
    return "failed", {"at": at, "by": MARK_SAYS.get(d.get("path") if isinstance(d.get("path"), str) else ""),
                      "to": to if VER.fullmatch(to) else None,
                      "code": code if re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", code) else None}


def mark_lines(m, now=None, paths=True):
    """The line about a failed update attempt on record: stale, real with the one step, or not told (G6.21)."""
    said, d = m.get("mark") or ("none", None)
    if said == "unread":
        return [f"Claude Code's record of its last update attempt: {d}, so whether one failed is not known"]
    if said != "failed":
        return []
    now = time.time() if now is None else now
    parts = [hours(now - d["at"]) + " ago" if d["at"] and now >= d["at"] else "", f"by its {d['by']} updater" if d["by"] else "",
             f"to {d['to']}" if d["to"] else "", d["code"] or ""]
    parts = ", ".join(x for x in parts if x)
    out = "Claude Code's record says its last update attempt failed" + (f" ({parts})" if parts else "")
    if m.get("told") is False or not m.get("installed"):
        return [out + ". Whether it matters could not be told: which Claude Code your sessions run is not known"]
    if not m.get("released"):
        return [out + ". Whether it matters could not be told: the newest release is not known here"]
    if m.get("behind"):
        return [out + ". It is REAL: the Claude Code here is behind the newest release"
                + (f". To move it: {mover(m, paths)}" if m.get("update") else "")]
    return [out + ". It is stale: the Claude Code here is on the newest version. Nothing to do"]


def hours(sec):
    return f"{sec / 3600:.0f} hours" if sec < 72 * 3600 else f"{sec / 86400:.0f} days"


def main():
    m = machine(os.getcwd())
    if "--json" in sys.argv:
        print(json.dumps(m, indent=1))
    else:
        print("\n".join(describe(m)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Shared helpers for Pit Stop. Standard library only; reads local files only.

Nothing here sends data anywhere (install_method.py alone asks Anthropic's
download server for the newest version number, and sends nothing about the
machine or its sessions). Transcripts are read for COUNTS (token
usage, tool names, timestamps, file paths); message text is never printed.
"""
import glob
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata

# UTF-8 pipes before anything is read or said: on Windows the code page is not UTF-8. Claude Code's JSON comes in as
# UTF-8 everywhere; a byte that is not UTF-8 becomes U+FFFD in that one string (a path then names no file), so the
# hook still says what it must instead of stopping silently at the read.
for _io in ((sys.stdout, sys.stderr, sys.stdin) if sys.platform == "win32" else (sys.stdin,)):
    try:
        _io.reconfigure(encoding="utf-8", errors="replace")
    except Exception:   # noqa: BLE001  no stream (pythonw), or not a text stream: nothing to set
        pass
# G6.45: on Windows a program is never looked for in the current folder (a project's own claude.cmd, or a node.cmd that
# npm's claude.cmd would start). Windows' own switch, read by Command Prompt and Python 3.12 on; on_path() does the rest.
if sys.platform == "win32":
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"


# A reader that stops reading (`| head`, a closed hook pipe) never changes how a run ends: a write or flush that
# finds it gone (BrokenPipeError; OSError EINVAL on Windows) points that stream at the null device and the run goes
# on, so it ends with its own exit code, no traceback, and Python's own flush at exit finds nothing to fail on.
class _ToAReaderThatMayStop:
    def __init__(self, stream):
        self._stream = stream

    def _gone(self, e):
        if not isinstance(e, BrokenPipeError) and getattr(e, "errno", None) not in (32, 22):   # EPIPE, EINVAL
            raise e
        try:
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, self._stream.fileno())
            os.close(null)
        except (OSError, ValueError, AttributeError):
            pass

    def write(self, text):
        try:
            return self._stream.write(text)
        except OSError as e:
            self._gone(e)
            return len(text)

    def flush(self):
        try:
            self._stream.flush()
        except OSError as e:
            self._gone(e)

    def __getattr__(self, name):
        return getattr(self._stream, name)


for _name in ("stdout", "stderr"):
    if getattr(sys, _name, None) is None:                  # closed before the run: a reader already gone
        try:
            setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))
        except OSError:
            continue
    if not hasattr(getattr(sys, _name), "_stream"):
        setattr(sys, _name, _ToAReaderThatMayStop(getattr(sys, _name)))

HOME = os.path.expanduser("~")
CLAUDE_DIR = os.environ.get("CLAUDE_CONFIG_DIR", os.path.join(HOME, ".claude"))
PROJECTS = os.path.join(CLAUDE_DIR, "projects")
STATE_DIR = os.path.join(CLAUDE_DIR, "pit-stop")
VERSIONS = os.path.join(HOME, ".local", "share", "claude", "versions")
SESSIONS = os.path.join(CLAUDE_DIR, "sessions")
CONFIG = os.path.join(STATE_DIR, "config.json")    # user-level switches, never read from a project folder
LANES = os.path.join(STATE_DIR, "lanes")           # one profile per session id
FOLDERS = os.path.join(STATE_DIR, "folders")       # one profile per folder (0.1.x kept it in <folder>/.claude/pit-stop.json)
ASKS = os.path.join(STATE_DIR, "asks")             # background-jobs asks waiting for a session's Stop hook
SEEN = os.path.join(STATE_DIR, "seen")             # sessions whose Stop hook has run (the plugin is loaded there)
HERDR_FOUND = os.path.join(STATE_DIR, "restart", "herdr-found.json")   # G4.154: the helper found sessions in Herdr by itself; the Stop hook says it once
HOLD = os.path.join(STATE_DIR, "restart", "hold")  # G4.79: a restart hold, written by a person or another tool
# Every name Pit Stop itself writes at the top of STATE_DIR (G12.10). A test holds it against the code. A log
# rotates to "<name>.1"; a settings copy is "<name>.bak-pitstop-<UTC time>" (a later one in that second
# adds -2, -3 ..., G3.16). Anything else there is not ours.
STATE_NAMES = frozenset({"asks", "autotune.log", "bin", "checkup", "claude-path.json", "config.json", "folders",
                         "holds", "lanes", "machine-behind.json", "needs-you.md", "nudged", "precompact.log", "released.json",
                         "restart", "restart.json", "seen", "setup-undo.json", "started", "status.json", "stop.log", "tuned"})


def read_hold(now=None):
    """G4.79 (row P174): None when there is no restart hold, else {"reason": its first line or None, "unread": True
    when the file is there and could not be read, "age": seconds since the file's time or None}. A file that is
    there and cannot be read, or a name there that is not a file, is a hold: never no-hold on an error. Nothing in
    Pit Stop removes it and it has no timeout: a person, or the tool that wrote it, removes the file."""
    try:
        st = os.stat(HOLD)
    except FileNotFoundError:
        return None
    except OSError:
        return {"reason": None, "unread": True, "age": None}
    now = time.time() if now is None else now
    age = max(0, now - st.st_mtime)
    try:
        with open(HOLD, encoding="utf-8", errors="replace") as f:
            first = f.readline(500).strip()
    except OSError:
        return {"reason": None, "unread": True, "age": age}
    return {"reason": first or None, "unread": False, "age": age}


def hold_said(h):
    """The hold in fixed words (G4.79)."""
    if h.get("unread"):
        return "hold (could not read its reason)"
    return f"hold: {h['reason']}" if h.get("reason") else "hold with no reason given"


def state_name_is_ours(name):
    """True for a top-level name in STATE_DIR that Pit Stop writes (G12.10)."""
    if name in STATE_NAMES:
        return True
    base, dot, tail = name.rpartition(".")
    if dot and tail == "1" and base in STATE_NAMES:
        return True
    m = re.fullmatch(r"(.+)\.bak-pitstop-" + BAK_TAIL, name)
    return bool(m and m.group(1) in STATE_NAMES)

# Claude Code's own idle compaction (settings key idleCompaction, on by default)
# compacts a session that has gone quiet, shortly before its prompt cache
# expires, once its context is at least CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS
# (default 200K; Claude Code never goes under 100K).
IDLE_ENV = "CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"
WINDOW_ENV = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
IDLE_DEFAULT = 200_000
IDLE_FLOOR = 100_000

# Claude Code loads only the first 200 lines of a project's MEMORY.md index.
MEMORY_LOAD_LINES = 200
MEMORY_WARN_LINES = 180
# Claude Code also stops reading MEMORY.md at about 24.4 KB (its own notice, 2.1.322), whichever limit comes first.
MEMORY_LOAD_BYTES = 24_400
MEMORY_WARN_BYTES = 20_000


def project_key(path):
    """Claude Code stores each folder's transcripts and memory under a key made
    from the absolute path with every non-alphanumeric character turned into '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(path))


def project_dir(path):
    return os.path.join(PROJECTS, project_key(path))


def folder_profile_path(path):
    return os.path.join(FOLDERS, project_key(path) + ".json")


def folder_profile(path):
    """A folder's Pit Stop profile: the user-level file first, then the 0.1.x
    file inside the folder. Returns {} when there is none."""
    for f in (folder_profile_path(path), os.path.join(path, ".claude", "pit-stop.json")):
        d = read_json(f, None)
        if isinstance(d, dict):
            return d
    return {}


def memory_index(path):
    return os.path.join(project_dir(path), "memory", "MEMORY.md")


def transcripts(path, days=None):
    d = project_dir(path)
    if not os.path.isdir(d):
        return []
    out = []
    cutoff = time.time() - days * 86400 if days else 0
    for f in os.listdir(d):
        if f.endswith(".jsonl"):
            p = os.path.join(d, f)
            if os.path.getmtime(p) >= cutoff:
                out.append(p)
    return sorted(out, key=os.path.getmtime)


def iter_entries(path, tail_bytes=None):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        if tail_bytes and size > tail_bytes:
            f.seek(size - tail_bytes)
            f.readline()
        for raw in f:
            try:
                e = json.loads(raw)
            except Exception:
                continue
            if isinstance(e, dict):  # a transcript line is an object; anything else is skipped
                yield e


def message(entry):
    """An entry's message as a dict ({} when it is missing or not an object)."""
    m = entry.get("message")
    return m if isinstance(m, dict) else {}


def usage(entry):
    u = message(entry).get("usage")
    return u if isinstance(u, dict) else {}


def num(v):
    try:
        return int(v or 0)
    except Exception:
        return 0


def usage_total(entry):
    u = usage(entry)
    return sum(num(u.get(k)) for k in (
        "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))


def is_compact_boundary(entry):
    return entry.get("type") == "system" and entry.get("subtype") == "compact_boundary"


def content_kinds(entry):
    c = message(entry).get("content")
    if isinstance(c, str):
        return ["text"]
    if isinstance(c, list):
        return [x.get("type") for x in c if isinstance(x, dict)]
    return []


def tool_uses(entry):
    c = message(entry).get("content")
    if not isinstance(c, list):
        return []
    return [x for x in c if isinstance(x, dict) and x.get("type") == "tool_use"]


class Unread(str):
    """G12.80 (row P265): why a file could not be read: an error of the file system other than FileNotFoundError
    (on Windows, WinError 448 from a junction it does not trust; a folder that cannot be searched). Never "not there"."""


def os_why(e):
    """An OSError in a few words: its kind, number and message (and Windows' own error number when it has one)."""
    win = getattr(e, "winerror", None)
    return (f"{type(e).__name__} {e.errno}: {e.strerror or e}" if e.errno is not None else f"{type(e).__name__}: {e}") \
        + (f", WinError {win}" if win else "")


def file_there(path):
    """G12.80 (row P265): True, False, or Unread(why). Only FileNotFoundError means the file is not there:
    os.path.exists() says False on ANY error, so a file that could not be read would be taken as one not there."""
    try:
        os.stat(path)
        return True
    except FileNotFoundError:
        return False
    except OSError as e:
        return Unread(os_why(e))


def not_read_said(path, why):
    """The words for a file read_json_strict gave WHY for: could not be read (G12.80), or does not read as JSON."""
    return (f"{path} could not be read ({why})" if isinstance(why, Unread)
            else f"{path} does not read as a JSON object ({why or 'not an object'})")


def read_json_strict(path):
    """(data, None) for a file that parses, ({}, None) when it is not there (FileNotFoundError only),
    (None, reason) when it is there but cannot be read as JSON, and (None, Unread(why)) when it could not be read
    at all (G12.80): callers that are about to back up or REWRITE the file must refuse then, or they would drop
    its contents."""
    there = file_there(path)
    if there is False:
        return {}, None
    if isinstance(there, Unread):
        return None, there
    try:
        with open(path, encoding="utf-8") as f:   # G12.69: UTF-8 on every system, never Windows' code page
            return json.load(f), None
    except FileNotFoundError:                     # gone since the stat: not there
        return {}, None
    except OSError as e:
        return None, Unread(os_why(e))
    except Exception as e:
        return None, f"{type(e).__name__}: {str(e)[:80]}"


def parse_ts(s):
    if not s:
        return None
    try:
        return time.mktime(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except Exception:
        return None


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def line_end_of(path):
    """The line end a file keeps when Pit Stop writes it again (G12.69): "\r\n" where most of its line ends are
    CRLF, else "\n", which is also what a new file gets (as Claude Code writes it). A file that mixes both cannot keep
    its bytes, since the whole file is written again from its values: it gets the end most of its lines have."""
    try:
        with open(path, "rb") as f:
            b = f.read()
    except OSError:
        return "\n"
    crlf = b.count(b"\r\n")
    return "\r\n" if crlf > b.count(b"\n") - crlf else "\n"


def _text_out(fd, text, end):
    """Write TEXT to the open file descriptor FD as UTF-8 with END as each line end, as it is on every system
    (newline="": Windows' text mode would turn each "\n" into "\r\n")."""
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\r\n", "\n").replace("\n", end))


def write_json_atomic(path, data, mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp-pitstop"
    end = line_end_of(path)        # G12.69: restart.json and config.json may be edited by hand; they keep their ends
    _text_out(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode & 0o755),   # its mode from the start (G12.12)
              json.dumps(data, indent=2) + "\n", end)
    os.chmod(tmp, mode & 0o755)
    os.replace(tmp, path)


def is_link(path):
    """Whether the thing at PATH stands for another path: a symbolic link, or on Windows a junction, which islink says no to
    (G13.8). Windows marks every such reparse point with one bit of its tag; a OneDrive folder has a tag without it."""
    try:
        return os.path.islink(path) or bool(getattr(os.lstat(path), "st_reparse_tag", 0) & 0x20000000)
    except OSError:
        return False


def person_file_stop(path):
    """Why a person's settings file is not written, or None: a symbolic link whose target is not there (G12.54)."""
    return (f"{path} is a symbolic link to a file that is not there" if os.path.islink(path) and not os.path.exists(path)
            else None)


def write_person_text(path, text, new_mode=0o600):
    """Write a file that is the person's (settings.json, a folder's settings.local.json, MEMORY.md): whole by rename,
    with the mode it has (NEW_MODE for a new one). A symbolic link stays a link: the file it points to is written
    (G12.54). A link to a file that is not there is not written: OSError. Pit Stop's own files: write_json_atomic."""
    stop = person_file_stop(path)
    if stop:
        raise OSError(stop)
    real = os.path.realpath(path)
    mode = os.stat(real).st_mode & 0o777 if os.path.exists(real) else new_mode & 0o755
    os.makedirs(os.path.dirname(real), exist_ok=True)
    tmp = real + ".tmp-pitstop"
    end = line_end_of(real)        # G12.69: the person's own line ends, LF for a new file; UTF-8 on every system
    _text_out(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode & 0o755), text, end)
    os.chmod(tmp, mode)
    os.replace(tmp, real)


def write_person_json(path, data, new_mode=0o600):
    """write_person_text() for a settings file."""
    write_person_text(path, json.dumps(data, indent=2) + "\n", new_mode)


BAK_TAIL = r"\d{8}T\d{6}Z(?:-[1-9][0-9]*)?"   # G3.16: <UTC second>, and -2, -3 ... for a later backup in that second


def backup_order(name):
    """G3.16: the sort key of a backup's name, oldest first: its UTC second, then its number in that second (none = 1)."""
    stamp, dash, n = name.rpartition(".bak-pitstop-")[2].partition("-")
    return stamp, int(n) if dash and n.isdigit() else 1


def backup(path):
    """Copy a file next to itself as <name>.bak-pitstop-<UTC time>; returns the backup path. G3.16 (row P213): a name
    already there is never written over: a later backup in the same second is <name>.bak-pitstop-<UTC time>-2, -3 ..."""
    if not os.path.exists(path):
        return None
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    mode = os.stat(path).st_mode & 0o755          # the original's mode without group or other write (G12.12)
    with open(path, "rb") as a:
        data = a.read()
    n = 1
    while True:
        dst = f"{path}.bak-pitstop-{stamp}" + (f"-{n}" if n > 1 else "")
        try:
            fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        except FileExistsError:
            n += 1
            continue
        break
    with os.fdopen(fd, "wb") as b:
        b.write(data)
    os.chmod(dst, mode)
    return dst


def _program_whole(f, size):
    """(answer, why) for an open program file of SIZE bytes, read from its own header: every part its header names
    (ELF section and program tables and loaded segments; Mach-O load commands and segments, or each slice of a fat
    file; PE sections) must lie inside the file. G4.70."""
    import struct
    h = f.read(64)
    short = ("not whole", f"{size} bytes: shorter than its own header says")
    if size == 0:
        return "not whole", "0 bytes: the name is there before the program"
    if h[:4] == b"\x7fELF" and len(h) >= 52 and h[4] in (1, 2) and h[5] in (1, 2):
        e = "<" if h[5] == 1 else ">"
        if h[4] == 2:
            if len(h) < 64:
                return short
            phoff, shoff = struct.unpack_from(e + "QQ", h, 0x20)
            phent, phnum, shent, shnum = struct.unpack_from(e + "HHHH", h, 0x36)
            ph_fmt, off_at = e + "IIQQQQ", (8, 32)
        else:
            phoff, shoff = struct.unpack_from(e + "II", h, 0x1C)
            phent, phnum, shent, shnum = struct.unpack_from(e + "HHHH", h, 0x2A)
            ph_fmt, off_at = e + "IIIIII", (4, 16)
        if shoff + shent * shnum > size or phoff + phent * phnum > size:
            return short
        f.seek(phoff)
        ph = f.read(phent * phnum)
        for i in range(phnum):
            row = ph[i * phent:(i + 1) * phent]
            if len(row) < struct.calcsize(ph_fmt):
                return short
            if struct.unpack_from(e + "I", row, 0)[0] == 1:   # PT_LOAD
                off = struct.unpack_from(e + ("Q" if h[4] == 2 else "I"), row, off_at[0])[0]
                fsz = struct.unpack_from(e + ("Q" if h[4] == 2 else "I"), row, off_at[1])[0]
                if off + fsz > size:
                    return short
        return "whole", f"{size} bytes, every part its ELF header names is inside the file"
    magic_be = struct.unpack_from(">I", h, 0)[0] if len(h) >= 4 else None
    if magic_be in (0xCAFEBABE, 0xCAFEBABF) and len(h) >= 8:
        n = struct.unpack_from(">I", h, 4)[0]
        if not 0 < n <= 64:
            return "could not be read", "a fat header with an arch count no program has"
        wide = magic_be == 0xCAFEBABF
        f.seek(8)
        rows = f.read(n * (32 if wide else 20))
        for i in range(n):
            if wide:
                if len(rows) < (i + 1) * 32:
                    return short
                off, sz = struct.unpack_from(">QQ", rows, i * 32 + 8)
            else:
                if len(rows) < (i + 1) * 20:
                    return short
                off, sz = struct.unpack_from(">II", rows, i * 20 + 8)
            if off + sz > size:
                return short
        return "whole", f"{size} bytes, every slice its fat header names is inside the file"
    if h[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe") and len(h) >= 28:
        wide = h[0] == 0xCF
        ncmds, sizeofcmds = struct.unpack_from("<II", h, 16)
        head = 32 if wide else 28
        if head + sizeofcmds > size:
            return short
        f.seek(head)
        cmds = f.read(sizeofcmds)
        at = 0
        for _ in range(ncmds):
            if at + 8 > len(cmds):
                return short
            cmd, csize = struct.unpack_from("<II", cmds, at)
            if csize < 8:
                return "could not be read", "a load command of no size"
            if wide and cmd == 0x19 and at + 56 <= len(cmds):
                off, sz = struct.unpack_from("<QQ", cmds, at + 40)
            elif not wide and cmd == 0x1 and at + 40 <= len(cmds):
                off, sz = struct.unpack_from("<II", cmds, at + 32)
            else:
                off = sz = 0
            if off + sz > size:
                return short
            at += csize
        return "whole", f"{size} bytes, every segment its Mach-O header names is inside the file"
    if h[:2] == b"MZ" and len(h) >= 64:
        pe = struct.unpack_from("<I", h, 0x3C)[0]
        f.seek(pe)
        coff = f.read(24)
        if len(coff) < 24 or coff[:4] != b"PE\0\0":
            return short if pe + 24 > size else ("could not be read", "an MZ file with no PE header")
        nsec, opt = struct.unpack_from("<H", coff, 6)[0], struct.unpack_from("<H", coff, 20)[0]
        f.seek(pe + 24 + opt)
        table = f.read(40 * nsec)
        if len(table) < 40 * nsec:
            return short
        for i in range(nsec):
            raw, ptr = struct.unpack_from("<II", table, i * 40 + 16)
            if ptr + raw > size:
                return short
        return "whole", f"{size} bytes, every section its PE header names is inside the file"
    return "could not be read", "not a program form Pit Stop knows (ELF, Mach-O, PE)"


def version_file_state(path):
    """G4.70 (row P125): ("whole" | "not whole" | "could not be read", why) for one file in the versions folder."""
    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            return "could not be read", "not a file"
        with open(path, "rb") as f:
            return _program_whole(f, st.st_size)
    except OSError as e:
        return "could not be read", f"{type(e).__name__}"
    except Exception as e:   # a header that does not parse is never "whole"
        return "could not be read", f"its header could not be read ({type(e).__name__})"


def _version_names():
    try:
        vs = [v for v in os.listdir(VERSIONS) if re.fullmatch(r"\d+\.\d+\.\d+", v)]
    except OSError:
        return None
    return sorted(vs, key=lambda v: tuple(int(x) for x in v.split(".")), reverse=True)


def newest_installed_version():
    """The newest version in the native versions folder whose file is whole (G4.70): a name alone is not a version
    (seen: a 0-byte file by the new name stood 14.5 s before the program was renamed over it)."""
    for v in _version_names() or []:
        if version_file_state(os.path.join(VERSIONS, v))[0] == "whole":
            return v
    return None


def versions_not_counted():
    """[(version, answer, why)] for each name above the newest whole one, newest first (G4.70): said in the log."""
    out = []
    for v in _version_names() or []:
        answer, why = version_file_state(os.path.join(VERSIONS, v))
        if answer == "whole":
            break
        out.append((v, answer, why))
    return out


COULD_NOT_TELL = "could not tell which Claude Code a new session starts"   # G6.30: the third answer


def count_not_told(n):
    """G6.42: how many sessions run, and that how many are on the newest could not be told, with the reason and the step."""
    return (f"{n} Claude Code session{'' if n == 1 else 's'} running; how many are on the newest could not be told "
            f"({COULD_NOT_TELL}). To see it, open a new terminal and run: claude --version.")


def versions_said(rows):
    """G6.54: the newest Claude Code a new session starts could not be told; each session that runs an older one than
    another session here is named all the same, with the one step. ROWS: [(name, folder, version)]."""
    known = [(n, f, v) for n, f, v in rows if v]
    unread = [n for n, _, v in rows if not v]
    out = []
    if known:
        top = max((v for _, _, v in known), key=vkey)
        old = sorted(((n, f, v) for n, f, v in known if vkey(v) < vkey(top)), key=lambda r: (vkey(r[2]), r[0]))
        twice = {n for n, _, _ in rows if sum(1 for x in rows if x[0] == n) > 1}
        if old:
            out += [f"The newest Claude Code a session here runs is {top}. {len(old)} run{'s' if len(old) == 1 else ''} an older one: at a "
                    f"break, end it and start it again with claude --resume (same conversation):"]
            out += [f"- {n}{f' (in {os.path.basename(f) or f})' if f and (n in twice or n == '(no name)') else ''}: on {v}" for n, f, v in old]
        else:
            out.append(f"{'It runs' if len(known) == 1 else f'All {len(known)} run'} {top}; whether that is the newest installed here could not be told.")
    if unread:
        out.append(f"The version of {len(unread)} session{'' if len(unread) == 1 else 's'} could not be read: {', '.join(unread[:12])}{', ...' if len(unread) > 12 else ''}.")
    return out


def newest_local_version(run_ok=True):
    """The newest Claude Code a new session on this machine can start, whatever
    installed it: the native installer's newest, else the version of the
    claude sessions run (npm, Homebrew, WinGet, mise, ...: see install_method.py).
    None when neither is found. Restarts with /restart still need the native
    install; this is for judging and reporting "behind".
    W3: when the claude a new session starts is NOT the native install (mise, npm, ...), its version is the answer,
    never the number of a native versions folder left from before (seen: an old 2.1.268 folder beside mise's 2.1.335).
    G6.30 (row P138): with no session running, nothing setup kept and no claude on the caller's PATH, which Claude
    Code a new session starts cannot be told: None (said as COULD_NOT_TELL), never a native folder's number.
    RUN_OK False (the helper's dry run, G9.19): no claude is run to read a version; a version read from no path is None."""
    try:
        import install_method as im
        link, real = im.find_claude()
        if not real:      # G6.30: no session and nothing kept: the claude the caller's PATH starts. Read for what is
            # said only; an update never acts on it (G6.19: which copy to update is not told then)
            link = on_path("claude")
            real = os.path.realpath(link) if link else None
        if not real:
            return None
        kind = im.classify(real, link)
        if kind != "native":
            return im.version_from_path(real, kind) or (im.version_by_running(link) if run_ok or runs_mise(link) else None)   # mise: read, not run
    except Exception:   # noqa: BLE001 (not read: not told)
        return None
    return newest_installed_version() or im.version_from_path(real, "native") or (im.version_by_running(link) if run_ok else None)


def newest_or_unknown(newest, sessions):
    """G6.61 (row P371): NEWEST, or None where a session in a terminal here runs a newer Claude Code than that: then what
    was read is a copy left from before, and which one a new session starts is not known. A session of an editor or a
    desktop app does not count: such an app can bring a Claude Code of its own, which no terminal starts."""
    if newest and any(vkey(s.get("version") or "") > vkey(newest) for s in sessions or ()
                      if s.get("entrypoint") in (None, "cli")):
        return None
    return newest


def fmt_k(n):
    if n is None:
        return "-"
    return f"{n/1000:.0f}K" if n < 1_000_000 else f"{n/1_000_000:.2f}M"


def config():
    """User-level switches in ~/.claude/pit-stop/config.json (all optional):
      auto_tune            true = re-tune each folder daily in the background (set by /pit-stop setup);
                           started by the SessionStart and Stop hooks, and in fleet mode by the helper
      tune_every_days      days between two tunes of one folder (1 to 30, default 1)
      compact_instructions true (default), false, or a string of extra notes for the summary
      checkpoint_break     false = during a hold, a finished git commit or push does not count as a break
      nudge                false = never show the "an update is waiting" line
      budget               "economy", "balanced" (default) or "roomy": how hard tuning holds down usage
      tune_folders         a list of folders: tune only these (for a test group); absent or empty = every folder
    """
    return config_read()[0]


def config_read():
    """G6.47: (config.json's switches, None); ({}, None) when it is not there; ({}, why) when it is there and cannot be
    read as a JSON object. A byte-order mark at its start is no fault. A caller that acts unless the owner said no asks
    for WHY first: an unread file is never an empty one."""
    try:
        with open(CONFIG, encoding="utf-8-sig") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}, None
    except Exception as e:
        return {}, f"~/.claude/pit-stop/config.json could not be read ({type(e).__name__})"
    return (d, None) if isinstance(d, dict) else ({}, "~/.claude/pit-stop/config.json could not be read (not a JSON object)")


def tune_every(cfg=None):
    """Seconds between two tunes of one folder: "tune_every_days" (1 to 30, default 1)."""
    v = (config() if cfg is None else cfg).get("tune_every_days", 1)
    v = v if isinstance(v, (int, float)) and not isinstance(v, bool) else 1
    return max(1, min(30, v)) * 86400


def _norm_dir(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(os.path.expanduser(p))))


def tune_wanted(folder, cfg=None):
    """True unless config.json "tune_folders" lists folders and FOLDER is not one of them.
    Anything but a list of strings counts as no list (every folder), so a typo never stops tuning silently
    for everyone; it can only fail to narrow it."""
    lst = (config() if cfg is None else cfg).get("tune_folders")
    if not isinstance(lst, list):
        return True
    dirs = [_norm_dir(x) for x in lst if isinstance(x, str) and x.strip()]
    return not dirs or _norm_dir(folder) in dirs


def case_blind(path):
    """G4.73 (row P128): whether the disk that holds PATH names a folder the same in another letter case, asked of the
    disk itself in the nearest folder of PATH that exists (its own name, or the nearest above it with a letter that
    has a case, swapped and compared by identity), never from the system's name. The walk stops at a mount point: its
    own name and those above it are another disk's. True, False, or None when the disk could not be asked there."""
    d = os.path.abspath(os.path.expanduser(path))
    while not os.path.isdir(d):
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up
    while True:
        if os.path.ismount(d):
            return None
        base = os.path.basename(d)
        if base.swapcase() != base:
            other = os.path.join(os.path.dirname(d), base.swapcase())
            try:
                return os.path.exists(other) and os.path.samefile(d, other)
            except (OSError, ValueError):
                return None
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


def held_why(folder, entries):
    """Why FOLDER is held by ENTRIES (restart.json's deny_paths), or None when it is not. FOLDER starts with an entry,
    each side as written or by its real path, so a folder reached through a link is held too (G4.15). What is compared
    as text stays a bare prefix. Where the real path of FOLDER or of any entry cannot be read (os.path.realpath raises
    OSError: Windows error 448 for a link the account made, at an ssh logon), FOLDER is held, and the reason names
    that path and the error (G2.51, row P240): a hold that cannot be read is no reason to write. No entries: None."""
    def real(p):   # a trailing slash is kept: it is part of what the entry holds ("/" too on Windows, its os.altsep)
        ends = p.endswith(tuple(x for x in (os.sep, os.altsep) if x))
        try:
            r = os.path.realpath(p)
        except ValueError:
            return p
        return r + (os.sep if ends and r != os.sep else "")

    def unread(p, e):
        w = getattr(e, "winerror", None)
        err = f"WinError {w}" if w else (f"errno {e.errno}" if e.errno else type(e).__name__)
        return f"held, the hold could not be resolved here ({err}: {p})"
    if not entries:
        return None
    try:
        forms = {folder} | ({real(folder)} if os.path.isabs(folder) else set())
    except OSError as e:
        return unread(folder, e)
    fold = lambda t: (t.replace(os.altsep, os.sep) if os.altsep else t).casefold()
    for e in entries:
        e = os.path.expanduser(e)
        try:
            starts = {e} | ({real(e)} if os.path.isabs(e) else set())
        except OSError as err:
            return unread(e, err)
        if any(f.startswith(x) for f in forms for x in starts):
            return "held (deny_paths in restart.json)"
        # G4.73: where the entry's own disk is case-blind, another case names the same folder
        if os.path.isabs(e) and case_blind(e) and any(fold(f).startswith(fold(x)) for f in forms for x in starts):
            return "held (deny_paths in restart.json)"
    return None


def held_path(folder, entries):
    """True when FOLDER is held by ENTRIES (restart.json's deny_paths): see held_why."""
    return held_why(folder, entries) is not None


def held_paths():
    """(entries, None): restart.json's deny_paths, [] when there is no restart.json. (None, why) when it is there and
    could not be read, or deny_paths is not a list of strings: a hold that cannot be read is no reason to write."""
    f = os.path.join(STATE_DIR, "restart.json")
    if not os.path.lexists(f):
        return [], None
    try:
        with open(f, encoding="utf-8") as h:
            d = json.load(h)
    except (OSError, ValueError) as e:
        return None, type(e).__name__
    lst = d.get("deny_paths", []) if isinstance(d, dict) else None
    if not isinstance(lst, list) or not all(isinstance(x, str) for x in lst):
        return None, "not one JSON object whose deny_paths is a list of paths"
    return lst, None


def tune_stamp(folder):
    return os.path.join(STATE_DIR, "tuned", project_key(folder))


def tune_due_now(folder, now, cfg=None):
    """True when FOLDER's last tune is at least one cadence old (or it was never tuned). A little slack, so a
    daily tune never slips a day."""
    try:
        return now - os.path.getmtime(tune_stamp(folder)) >= tune_every(cfg) - 600
    except OSError:
        return True


def headless(env=None):
    """True when Claude Code says this session was started by `claude -p` or an SDK: its
    CLAUDE_CODE_ENTRYPOINT starts with "sdk-" (sdk-cli, sdk-ts, sdk-py). Absent or anything else
    (cli, a desktop or editor host) is a person's session (G2.26)."""
    v = (os.environ if env is None else env).get("CLAUDE_CODE_ENTRYPOINT")
    return isinstance(v, str) and v.startswith("sdk-")


def start_tune(cwd, cfg=None, now=None):
    """Start scripts/autotune.py for CWD in the background when tuning is on ("auto_tune"), the folder is on
    "tune_folders" (if there is a list) and its tune is due. The SessionStart hook calls this when a session
    starts, and the Stop hook at the end of every turn, so a session left open for weeks is tuned too, with no
    timer and no helper. Costs a stat when nothing is due; never waits; never raises. Returns True when it
    started one."""
    try:
        cfg = config() if cfg is None else cfg
        if cfg.get("auto_tune") is not True or not isinstance(cwd, str) or not cwd or not os.path.isdir(cwd):
            return False
        if headless():   # `claude -p` or an SDK: nobody chose this folder's points (G2.26)
            return False
        if not tune_wanted(cwd, cfg) or not tune_due_now(cwd, time.time() if now is None else now, cfg):
            return False
        subprocess.Popen([sys.executable, "-I", os.path.join(os.path.dirname(os.path.abspath(__file__)), "autotune.py"),
                          "--project", cwd], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        return True
    except Exception:
        return False


def vkey(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except Exception:
        return ()


UNREAD_PIDS = 0   # how many session processes the last live_sessions() could not read (W2): never counted as "not running"


def _win_pid_state(pid):
    """Windows: "alive", "gone" or "unread", from OpenProcess and GetExitCodeProcess. Never os.kill: on Windows signal 0
    is CTRL_C_EVENT, and os.kill sends it to a console process group instead of asking whether the process is there."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            err = ctypes.get_last_error()
            return "gone" if err == 87 else "alive" if err == 5 else "unread"   # 87 no such process; 5 there, not ours
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return "unread"
            return "alive" if code.value == 259 else "gone"   # 259 STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    except Exception:   # noqa: BLE001 (no ctypes, no kernel32: said as unread, never as gone)
        return "unread"


def pid_state(pid):
    """W2: "alive", "gone" or "unread" (the process could not be read). A pid that is not a number is "gone"."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return "gone"
    if pid <= 0:
        return "gone"
    if sys.platform == "win32":
        return _win_pid_state(pid)
    try:
        os.kill(pid, 0)
        return "alive"
    except ProcessLookupError:
        return "gone"
    except OSError:
        return "unread"


def pid_alive(pid):
    return pid_state(pid) == "alive"


def unread_said(n):
    """W2: the clause for session processes that could not be read: never counted as running or as not running."""
    return f" {n} more could not be read, so whether they run is not known." if n else ""


def pid_program(pid):
    """What the system shows as a process's program, or None: on Linux the link /proc/<pid>/exe; on macOS (no /proc)
    what `ps -o comm=` answers, which is what the session was started by (a bare "claude", or a path such as the link
    ~/.local/bin/claude); on Windows nothing (neither /proc nor ps knows a Windows process)."""
    if not pid:
        return None
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        pass
    if sys.platform == "win32":
        return None
    try:  # macOS has no /proc
        return subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=10).stdout.strip() or None
    except Exception:
        return None


def program_version(exe):
    """The version in a program file's name (.../claude/versions/2.1.322), or None."""
    base = os.path.basename((exe or "").replace(" (deleted)", ""))
    return base if re.fullmatch(r"\d+\.\d+\.\d+", base) else None


def pid_version(pid):
    """The Claude Code version a process runs, read from its program file
    (.../claude/versions/2.1.322), or None."""
    return program_version(pid_program(pid))


WSL_INTEROP = "/proc/sys/fs/binfmt_misc/WSLInterop"


def restart_here(prog, system=None, proc_version="/proc/version", env=None, interop=WSL_INTEROP):
    """G6.43 (row P232): does Claude Code offer /restart to this session? Only for Anthropic's native install, on
    macOS or Linux, not WSL (read in its code at 2.1.336 and 2.1.337). PROG is the session's program as pid_program()
    read it, for its version: nothing else is run here, only files read. True = offered; False = not offered or not
    known. A macOS answer that is a bare name ("claude") names no file: not known. A link is followed to its file.
    WSL: "microsoft" in /proc/version, or WSL's own variables, or its interop file; /proc/version unreadable = not
    known."""
    system = sys.platform if system is None else system
    env = os.environ if env is None else env
    if system not in ("linux", "darwin") or not prog:
        return False
    path = prog.replace(" (deleted)", "")
    if os.sep not in path and "/" not in path:
        return False
    if system == "darwin":
        try:
            path = os.path.realpath(path)
        except OSError:
            return False
    if NATIVE_VERSIONS not in path.replace(os.sep, "/"):
        return False
    if system == "linux":
        try:
            with open(proc_version, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return False
        if ("microsoft" in text.lower() or env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP")
                or os.path.exists(interop)):
            return False
    return True


def update_step(prog, session_id, **where):
    """G6.43: the step the update line names: /restart where Claude Code offers it, else the words true everywhere."""
    if restart_here(prog, **where):
        return "Type /restart at a break to move onto it (same conversation)."
    return (f"To move onto it, end this session at a break and start it again in the same folder with: "
            f"claude --resume {session_id} (same conversation).")


NATIVE_VERSIONS = "/.local/share/claude/versions/"
LSOF = "/usr/sbin/lsof"
LSOF_LIMIT = 5   # seconds: lsof can hang on a stuck network mount; the read is then "could not tell"


def mac_program(pid):
    """G2.45 (row P198): the program file a macOS process runs, read with lsof (txt), never from ps: ps gives what the
    session was started by ("claude", or the link ~/.local/bin/claude, which names the newest version, not the one
    running). lsof lists libraries as txt too, so PROGRAM RULE: the txt entry under a Claude versions folder, else the
    first txt entry. (path, None), or (None, why) when it could not be read."""
    try:
        out = subprocess.run([LSOF, "-p", str(pid), "-a", "-d", "txt", "-Fn"], capture_output=True, text=True,
                             timeout=LSOF_LIMIT).stdout
    except FileNotFoundError:
        return None, "lsof is not there"
    except subprocess.TimeoutExpired:
        return None, f"lsof did not answer within {LSOF_LIMIT} s"
    except Exception as e:   # noqa: BLE001
        return None, f"lsof: {type(e).__name__}"
    txt = [ln[1:] for ln in (out or "").splitlines() if ln.startswith("n")]
    if not txt:
        return None, "lsof showed no program file"
    return next((x for x in txt if NATIVE_VERSIONS in x.replace(os.sep, "/")), txt[0]), None


def running_build(pid):
    """G2.37: what a session's own process runs, read from the process, not from what is installed on disk.
    (kind, what): ("native", "2.1.332") for Anthropic's native install, its program file there, or taken away and a file laid
    down again at the same place in Claude Code's versions folder (G4.159: the place says which build it is; Linux, whose
    /proc says "(deleted)"); ("gone", path) when the program file it runs was removed since it started and none that can be
    run stands there again; ("other", name) only when the program file itself is
    another program (an npm build runs as node); ("unread", why) when the process could not be read; ("untold", why)
    on macOS when its program file could not be read (G2.45: never "other" from what it was started by). Linux reads
    /proc/<pid>/exe; macOS (no /proc) reads the program file with lsof."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return "unread", "no process id"
    if sys.platform == "win32":   # neither /proc nor ps knows a Windows process: never "no such process" for a live one
        return "unread", WIN_BUILD_UNREAD
    exe = None
    if sys.platform != "darwin":
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
        except OSError as e:
            if os.path.isdir("/proc/self"):
                return "unread", type(e).__name__
    if exe is None:
        if pid_state(pid) == "gone":
            return "unread", "no such process"
        exe, why = mac_program(pid)
        if exe is None:
            return "untold", why
    deleted = exe.endswith(" (deleted)")
    path = exe[: -len(" (deleted)")] if deleted else exe
    if not os.path.isabs(path):   # G2.45: a name with no path is not a program file
        return "untold", f"the process showed only {path!r}"
    base = os.path.basename(path)
    slashed = path.replace(os.sep, "/")
    if deleted:
        try:
            st = os.stat(path) if NATIVE_VERSIONS in slashed else None
        except (FileNotFoundError, NotADirectoryError):
            st = None
        except OSError as e:
            return "unread", type(e).__name__
        if st is None or not stat.S_ISREG(st.st_mode) or not os.access(path, os.X_OK):
            return "gone", path
    elif not os.path.exists(path):
        return "gone", path
    if NATIVE_VERSIONS in slashed and re.fullmatch(r"\d+\.\d+\.\d+", base):
        return "native", base
    if NATIVE_VERSIONS in slashed:   # G2.50: a program inside the versions folder (macOS bundles from 2.1.350)
        return bundle_version(path)
    return "other", base or path


def bundle_version(path):
    """G2.50, row P249: from Claude Code 2.1.350 on macOS, versions/<v> is a link into
    versions/bundles/<v>@<id>/claude.app/Contents/MacOS/claude, and the process runs that file. ("native", v) by a
    versions/<v> link whose real path is the program file, else by the bundle folder's name "<v>@<id>"; else
    ("untold", why): never "other" for a file in the versions folder."""
    slashed = path.replace(os.sep, "/")
    root = slashed[: slashed.index(NATIVE_VERSIONS) + len(NATIVE_VERSIONS)]
    try:
        real = os.path.realpath(path)
        for name in sorted(os.listdir(root)):
            p = os.path.join(root, name)
            if re.fullmatch(r"\d+\.\d+\.\d+", name) and os.path.islink(p) and os.path.realpath(p) == real:
                return "native", name
    except OSError:
        pass
    rest = slashed[len(root):].split("/")
    m = re.fullmatch(r"(\d+\.\d+\.\d+)@[^/]+", rest[1]) if len(rest) > 1 and rest[0] == "bundles" else None
    if m:
        return "native", m.group(1)
    return "untold", f"its program file is in Claude Code's versions folder in a layout not read here ({'/'.join(rest)})"


def build_said(kind, what):
    """One plain phrase for a running_build() answer that is not native (log, needs-you, status)."""
    return {"gone": "its program file was removed since it started",
            "other": f"it runs {what}, not Anthropic's native install",
            "unread": f"its running program could not be read ({what})",
            "untold": f"could not tell which build it runs ({what})"}.get(kind, f"it runs {what}")


_TRUST = {}    # what was read of the account file: {(path, size, time): {folder: True} or an error's name}


def trusted_folders():
    """({folder, ...}, None): the folders Claude Code's account file marks trusted, that one boolean and nothing else
    kept of it; (None, why) when it could not be read. Never written. Read once for each state of the file."""
    d = os.environ.get("CLAUDE_CONFIG_DIR")
    f = os.path.join(d, ".claude.json") if d else os.path.join(HOME, ".claude.json")
    try:
        st = os.stat(f)
        k = (f, st.st_size, st.st_mtime_ns)
        if k not in _TRUST:
            with open(f, encoding="utf-8") as h:
                pr = json.load(h)["projects"]
            _TRUST.clear()
            _TRUST[k] = frozenset(unicodedata.normalize("NFC", p) for p, v in pr.items()
                                  if v.get("hasTrustDialogAccepted") is True)
        return _TRUST[k], None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        return None, f"Claude Code's account file: {type(e).__name__}"


def login_now():
    """G4.104: which Claude login this computer has, as a mark made of its account id (a hash; the id itself is never
    kept or shown). ("read", mark), ("none", None) when nobody is signed in with an account, ("unread", why)."""
    d = os.environ.get("CLAUDE_CONFIG_DIR")
    f = os.path.join(d, ".claude.json") if d else os.path.join(HOME, ".claude.json")
    why = ""
    for n in range(2):                       # Claude Code may be writing it this moment: read once more
        try:
            with open(f, encoding="utf-8") as h:
                a = json.load(h).get("oauthAccount")
            if a is None or a == {}:
                return "none", None
            return "read", hashlib.sha256(f"{a['accountUuid']}|{a.get('organizationUuid')}".encode()).hexdigest()[:16]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            why = type(e).__name__
            time.sleep(0.5 if n == 0 else 0)
    return "unread", why


def login_asked():
    """G4.105: has Claude Code asked this computer's login about its autocompact default? It keeps the account ids it
    asked in lowerAutoWindowAskedOf in .claude.json (read in 2.1.355's file; the question met restarts on 2026-12-22).
    "asked", "not asked", "no record" (the list is not there: Claude Code asked nobody here, or nobody is signed in), or
    ("unread", why): the answer is always a pair, the second None but for "unread". No id is kept or shown."""
    d = os.environ.get("CLAUDE_CONFIG_DIR")
    f = os.path.join(d, ".claude.json") if d else os.path.join(HOME, ".claude.json")
    why = ""
    for n in range(2):
        try:
            with open(f, encoding="utf-8") as h:
                j = json.load(h)
            a, asked = j.get("oauthAccount"), j.get("lowerAutoWindowAskedOf")
            if not a or asked is None:
                return "no record", None
            if not isinstance(asked, list):
                return "unread", "its list of logins asked is not a list"
            return ("asked" if a["accountUuid"] in asked else "not asked"), None
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            why = type(e).__name__
            time.sleep(0.5 if n == 0 else 0)
    return "unread", why


def main_of_worktree(top):
    """The main repository's folder when TOP is a git worktree of it: TOP/.git is a file that names
    MAIN/.git/worktrees/NAME, whose own gitdir file names TOP/.git back. None for anything else (a submodule is)."""
    try:
        with open(os.path.join(top, ".git"), encoding="utf-8") as h:
            line = h.read(4096).strip()
        inner = os.path.realpath(os.path.join(top, line[len("gitdir:"):].strip())) if line.startswith("gitdir:") else ""
        trees = os.path.dirname(inner)
        if os.path.basename(trees) != "worktrees" or os.path.basename(os.path.dirname(trees)) != ".git":
            return None
        with open(os.path.join(inner, "gitdir"), encoding="utf-8") as h:
            back = h.read(4096).strip()
        return os.path.dirname(os.path.dirname(trees)) if os.path.realpath(back) == os.path.join(top, ".git") else None
    except (OSError, ValueError):
        return None


def folder_trust(cwd):
    """G4.53: whether Claude Code would start in CWD without its folder-trust question. ("trusted", None),
    ("untrusted", None), or ("unread", why). Claude Code goes by the folder's REAL path: trusted when that folder, or
    one above it, is marked trusted, and nothing above the first folder that holds a ".git" of any kind counts (a
    submodule and an inner repository are their own; a worktree counts as its main repository too). As seen on
    2.1.332 and 2.1.333 on Linux; a question it still asks is said, never answered (G4.51)."""
    try:
        real = os.path.realpath(cwd) if cwd and os.path.isabs(cwd) else ""
    except (OSError, ValueError):
        real = ""
    if not real or not os.path.isdir(real):
        return "unread", "its folder is not there or could not be read"
    good, why = trusted_folders()
    if good is None:
        return "unread", why
    p = real
    while True:
        if unicodedata.normalize("NFC", p) in good:
            return "trusted", None
        try:
            os.lstat(os.path.join(p, ".git"))
            main = main_of_worktree(p)
            return ("trusted" if main and unicodedata.normalize("NFC", main) in good else "untrusted"), None
        except FileNotFoundError:
            pass
        except OSError as e:
            return "unread", f"a folder above it: {type(e).__name__}"
        if p == os.path.dirname(p):
            return "untrusted", None
        p = os.path.dirname(p)


def is_home(cwd):
    return bool(cwd) and os.path.realpath(cwd) == os.path.realpath(HOME)


HOME_FAILED = "home-answer.json"     # G4.118, in restart/state: when the helper's answer to the home folder question failed


def trust_said(kind, why, cwd=None):
    """One plain phrase for a folder_trust() answer that is not trusted (log, needs-you, status)."""
    if kind == "untrusted" and is_home(cwd):
        return ("Claude Code asked the folder-trust question for the home folder at each start seen where the home "
                "folder is not marked trusted, so Pit Stop does not restart this session; run it in a folder of its own and "
                "answer that folder's question once")
    return ("a restart would stop at Claude Code's folder-trust question: its folder is not marked trusted" if
            kind == "untrusted" else f"whether a restart would stop at Claude Code's folder-trust question could not be read "
                                     f"({why})")


def registry_sessions():
    """Rows from Claude Code's local session registry (~/.claude/sessions/*.json).
    Not a public interface: it carries what the documented listing lacks
    (version, the time of the last status change). Two rows can hold one session id (a resumed session leaves its
    old row): the row whose process runs is the session's, whichever file is read first (G3.12)."""
    out = {}
    for f in glob.glob(os.path.join(SESSIONS, "*.json")):
        s = read_json(f, {})
        if isinstance(s, dict) and s.get("sessionId") and s.get("pid"):
            if pid_alive(s["pid"]) or s["sessionId"] not in out:
                out[s["sessionId"]] = s
    return out


def runs_mise(path):
    """G6.35 (row P159): True when running PATH runs mise: mise's own program, or a shim in mise's shims folder (a shim
    is mise itself, and mise's docs say a shim whose configured version is missing installs it). A read never runs it."""
    if not path:
        return False
    try:
        real = os.path.realpath(path)
    except (OSError, ValueError):
        real = path
    base = os.path.basename(real).lower()
    return base in ("mise", "mise.exe") or "/mise/shims/" in path.replace("\\", "/").lower()


CLI_NOT_READ = None   # G6.35: why the last cli_sessions() read no list, when that is not "none running"
CLI_MISE_SAID = ("The session list from claude was not read: claude here is mise's shim, which a read never runs (a shim "
                 "can install a version), so whether any session runs is not known")
CLI_TIMEOUT = 30      # seconds `claude agents --json` is given
LAST_READ = None      # P227: (source, rows, why the sessions folder was not listed or None) of this process's last
                      # live_sessions(), for readers that read the folder too


def cli_not_read_said(why):
    """P227 (G6.42): the line for a session list claude did not give, with WHY in the words of what happened."""
    return f"The session list from claude was not read: {why}, so whether any session runs is not known"


def sessions_listing():
    """P227 (G6.42), the one listing of Claude Code's sessions folder, for every reader that decides from it:
    ("listed", [record file names]), ("missing", why) or ("unlistable", why)."""
    try:
        return "listed", sorted(n for n in os.listdir(SESSIONS) if n.endswith(".json"))
    except FileNotFoundError:
        return "missing", "Claude Code's sessions folder is not here"
    except OSError as e:
        return "unlistable", f"Claude Code's sessions folder could not be read ({type(e).__name__})"


def sessions_folder():
    """P227 (G6.42), the one read of Claude Code's sessions folder that decides how the list was read:
    ("listed", [pid or None of each record that cannot be used]) or ("not listed", why). A record that cannot be used
    is one that is not JSON, or that lacks its session id or process id; its process id is the record's own, else its
    file's name (on Linux Claude Code names each record by it), else None (not known)."""
    state, names = sessions_listing()
    if state != "listed":
        return "not listed", names
    bad = []
    for n in names:
        try:
            with open(os.path.join(SESSIONS, n), "rb") as f:
                s = json.loads(f.read().decode("utf-8"))
        except FileNotFoundError:
            continue                      # it ended between the listing and the read
        except Exception:
            s = None
        if isinstance(s, dict) and s.get("sessionId") and s.get("pid"):
            continue
        pid = s.get("pid") if isinstance(s, dict) else None
        pid = pid if isinstance(pid, int) and not isinstance(pid, bool) else int(n[:-5]) if n[:-5].isdigit() else None
        bad.append(pid)
    return "listed", bad


def on_path(name, path=None):
    """The program a person's own shell starts for NAME: the first PATH folder (PATH, or this process's) that holds it.
    On Windows our own lookup (G6.45): Python's reads the current folder before PATH there, so a claude.cmd lying in a
    project would be started. Only a folder named in full counts, and only a name PATHEXT says can be started."""
    if sys.platform != "win32":
        return shutil.which(name) if path is None else shutil.which(name, path=path)   # own lookup is for Windows only
    exts = [e for e in (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if e]
    names = ([name] if name.lower().endswith(tuple(e.lower() for e in exts)) else []) + [name + e for e in exts]
    for d in (os.environ.get("PATH", "") if path is None else path).split(os.pathsep):
        for n in names if d and os.path.isabs(d) else ():
            if os.path.isfile(os.path.join(d, n)):
                return os.path.join(d, n)
    return None


def by_full_path(cmd):
    """CMD with its program by full path on Windows, where a bare name is looked for in the current folder first
    (G6.45). FileNotFoundError where no PATH folder holds it, as for any program that is not there."""
    if sys.platform != "win32":
        return cmd
    prog = cmd[0] if os.path.isabs(cmd[0]) else on_path(cmd[0])
    if not prog or cmd_refused(prog):
        raise FileNotFoundError(cmd[0])
    return [prog, *cmd[1:]]


_CMD_READS = re.compile(r"[^\w \\:/.\-~']")     # in a .cmd's path, Command Prompt can take any other character for its own


def cmd_refused(prog):
    """G6.44: why PROG is not started, or None. Windows runs a .cmd or .bat through Command Prompt, even from a list
    call; in a folder named "a&b" the rest of the name runs as a command of its own and the call can end 0. A path with a
    space is handed over in quotes: ( ) are then read as a name ("Program Files (x86)"), while npm's own claude.cmd still
    breaks on & and ^ there, and % is read inside quotes too."""
    if sys.platform != "win32" or not str(prog or "").lower().endswith((".cmd", ".bat")):
        return None
    odd = " ".join(sorted(set(_CMD_READS.findall(prog)) - set("()" if " " in prog else ""), key=lambda c: ("&()^%,=".find(c) % 99, c)))
    return odd and (f"claude here is a {prog[-4:].lower()} file and its path holds {odd}, and Pit Stop starts a .cmd file only "
                    "where its path has no sign Command Prompt could take for its own, so it was not started") or None


def cli_sessions(timeout=30):
    """Rows from `claude agents --json`, the documented listing of running
    sessions (cwd, kind, name, pid, sessionId, startedAt, status), or None.
    None, with nothing run, where the claude on PATH is mise's (G6.35) or a .cmd that Command Prompt would misread
    (G6.44); then CLI_NOT_READ says so."""
    global CLI_NOT_READ
    CLI_NOT_READ = None
    try:
        prog = on_path("claude")
    except Exception:   # noqa: BLE001 (no program found is the answer)
        prog = None
    if cmd_refused(prog):
        CLI_NOT_READ = f"The session list from claude was not read: {cmd_refused(prog)}; whether any session runs is not known"
        return None
    if prog and runs_mise(prog):
        CLI_NOT_READ = CLI_MISE_SAID
        return None
    if not prog:
        CLI_NOT_READ = cli_not_read_said("no claude is on the PATH to ask")
        return None
    try:
        r = subprocess.run([prog, "agents", "--json"], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        CLI_NOT_READ = cli_not_read_said(f"`claude agents --json` did not answer in {timeout} s")
        return None
    except Exception as e:
        CLI_NOT_READ = cli_not_read_said(f"`claude agents --json` could not be started ({type(e).__name__})")
        return None
    if r.returncode != 0:
        CLI_NOT_READ = cli_not_read_said(f"`claude agents --json` ended in an error (exit {r.returncode})")
        return None
    try:
        rows = json.loads(r.stdout)
    except Exception:
        rows = None
    if isinstance(rows, dict):
        rows = rows.get("agents") or rows.get("sessions")
    if not isinstance(rows, list):
        CLI_NOT_READ = cli_not_read_said("`claude agents --json` gave no list it could read")
        return None
    return [x for x in rows if isinstance(x, dict) and x.get("sessionId") and x.get("pid")]


def live_sessions(use_cli=True):
    """(rows, source) for every running interactive session.

    The local registry is read first because it is cheap and has more fields.
    If it gives nothing usable (the folder moved, or its rows no longer carry
    a status), the documented `claude agents --json` listing is used instead,
    so a change to the registry does not blind Pit Stop. Each row has: pid,
    sessionId, cwd, name, status, version (from the process itself when it
    can be read), statusUpdatedAt (registry only, else None).
    Row P227 (G6.42): three answers, decided here for every reader. Read, none: the sessions folder was listed and
    holds no record, or claude's own list answered with none. SOURCE "not read" (G6.35): the folder was not listed and
    claude's list gave no answer (CLI_NOT_READ says which; a reader that asks no other program has its own words);
    never "none running". Some unread: UNREAD_PIDS counts the processes that could not be read, and each record that
    cannot be used whose process runs (or whose process is not known), unless claude's own list names that process; a
    record that cannot be used whose process is gone is dropped without a word."""
    global UNREAD_PIDS, CLI_NOT_READ
    CLI_NOT_READ = None
    folder, bad = sessions_folder()
    folder_why = bad if folder != "listed" else None
    bad = [p for p in bad if p is None or pid_state(p) != "gone"] if folder == "listed" else []
    reg = registry_sessions()
    states = {s.get("pid"): pid_state(s.get("pid")) for s in reg.values()}
    rows = [s for s in reg.values() if states[s.get("pid")] == "alive"]
    UNREAD_PIDS = sum(v == "unread" for v in states.values())
    source = "registry"
    cli = None
    if use_cli and (not any(s.get("status") for s in rows) or bad):
        cli = cli_sessions(CLI_TIMEOUT)
    if cli is not None:
        named = {str(x.get("pid")) for x in cli}
        bad = [p for p in bad if str(p) not in named]
        if not any(s.get("status") for s in rows):
            states = {x.get("pid"): pid_state(x.get("pid")) for x in cli}
            rows = [dict(reg.get(x["sessionId"], {}), **x) for x in cli if states[x.get("pid")] == "alive"]
            UNREAD_PIDS = sum(v == "unread" for v in states.values())
            source = "claude agents"
    elif folder != "listed" and not rows:
        source = "not read"      # CLI_NOT_READ: claude's reason; None where it was not asked (the reader says why)
    UNREAD_PIDS += len(bad)
    if source != "not read":
        CLI_NOT_READ = None
    out = []
    for s in rows:
        if s.get("kind") not in (None, "interactive"):
            continue
        s = dict(s)
        s["version"] = pid_version(s.get("pid")) or s.get("version")
        s["name"] = (s.get("name") or "").strip()
        out.append(s)
    global LAST_READ
    LAST_READ = (source, len(out), folder_why)
    return out, source


def session_program(session_id):
    """(program, version) of a live session, from the registry row for that session id; the program is read once
    (pid_program), (None, None) when the session does not run."""
    s = registry_sessions().get(session_id) or {}
    if s.get("pid") and pid_alive(s["pid"]):
        prog = pid_program(s["pid"])
        return prog, program_version(prog) or s.get("version")
    return None, None


def session_version(session_id):
    """The version a session runs, from the registry row for that session id."""
    return session_program(session_id)[1]


def safe_id(session_id):
    return "".join(ch for ch in str(session_id) if ch.isalnum() or ch == "-")[:64] or "unknown"


def env_int(folder, name):
    """A whole-number env value set for a folder in its Claude Code settings, or None."""
    for f in (os.path.join(folder, ".claude", "settings.local.json"), os.path.join(folder, ".claude", "settings.json")):
        d = read_json(f, {})
        v = (d.get("env") or {}).get(name) if isinstance(d, dict) and isinstance(d.get("env"), dict) else None
        if v is not None and str(v).isdigit():
            return int(v)
    return None


def points(folder, session_id=None):
    """The compaction points in force for a session: its own lane profile
    first, then the folder's settings and profile. Returns a dict with
    idle_point, window, ceiling (any may be None) and source."""
    out = {"idle_point": None, "window": None, "ceiling": None, "source": None}
    lane = read_json(os.path.join(LANES, safe_id(session_id) + ".json"), {}) if session_id else {}
    prof = folder_profile(folder) if folder else {}
    lane = lane if isinstance(lane, dict) else {}
    for k in ("idle_point", "window", "ceiling"):
        for src, d in (("lane", lane), ("folder", prof)):
            try:
                v = int(d.get(k) or 0)
            except Exception:
                v = 0
            if v > 0:
                out[k] = v
                out["source"] = out["source"] or src
                break
    if folder:
        out["window"] = out["window"] or env_int(folder, WINDOW_ENV)
        out["idle_point"] = out["idle_point"] or env_int(folder, IDLE_ENV)
    return out


def plugin_installed(claude_dir=None):
    """(version, epoch seconds) of the Pit Stop plugin as Claude Code records it
    in installed_plugins.json: the time it was last installed or updated. A
    session whose process started before that time still runs the hooks it
    loaded at its start (or none). (None, None) when it cannot be read."""
    import calendar
    try:
        with open(os.path.join(claude_dir or CLAUDE_DIR, "plugins", "installed_plugins.json")) as f:
            plugins = json.load(f).get("plugins") or {}
        if not isinstance(plugins, dict):
            raise ValueError("plugins is not an object")
    except Exception:
        return None, None
    rows = [r for k, v in plugins.items() if k.split("@")[0] == "windstorm-pit-stop" and isinstance(v, list)
            for r in v if isinstance(r, dict)]
    rows.sort(key=lambda r: r.get("scope") != "user")
    for r in rows:
        when = r.get("lastUpdated") or r.get("installedAt")
        try:
            return r.get("version"), calendar.timegm(time.strptime(str(when)[:19], "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            continue
    return None, None


PLUGIN_NAME = "windstorm-pit-stop"


def hook_files_signature(root):
    """sha256 over the plugin's hook files (hooks/hooks.json and hooks/*.py),
    names and bytes, in name order. None if there is no hooks.json."""
    import hashlib
    d = os.path.join(root or "", "hooks")
    if not root or not os.path.isfile(os.path.join(d, "hooks.json")):
        return None
    h = hashlib.sha256()
    for name in sorted(n for n in os.listdir(d) if n == "hooks.json" or n.endswith(".py")):
        with open(os.path.join(d, name), "rb") as f:
            h.update(name.encode() + b"\0" + f.read().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()


def hook_generation(root):
    """The HOOK GENERATION of a plugin folder: one whole number, kept in
    hooks/generation.json, that a release raises only when a running session
    must reload to work properly. A release that leaves the hooks alone, or
    changes them in a way an older running session can live with, keeps it.
    A folder with hooks but no such file (0.1.x) is generation 1. None when
    the folder or its hooks.json is gone: a session whose hooks ran from there
    now has none that work."""
    if not root or not os.path.isfile(os.path.join(root, "hooks", "hooks.json")):
        return None
    g = (read_json(os.path.join(root, "hooks", "generation.json"), {}) or {})
    g = g.get("generation") if isinstance(g, dict) else None
    return g if isinstance(g, int) and not isinstance(g, bool) and g > 0 else 1


def plugin_versions(claude_dir=None):
    """Every Pit Stop version folder in Claude Code's plugin cache, oldest
    first: [(installed epoch, root)]. The time is that of the folder's
    .claude-plugin/plugin.json, which Claude Code writes when it fetches the
    version (the folder's own time moves whenever Python caches a module in it)."""
    out = []
    for root in glob.glob(os.path.join(claude_dir or CLAUDE_DIR, "plugins", "cache", "*", PLUGIN_NAME, "*")):
        try:
            out.append((os.path.getmtime(os.path.join(root, ".claude-plugin", "plugin.json")), root))
        except OSError:
            continue
    return sorted(out)


def root_loaded_at(when, versions):
    """The version folder a session that loaded its plugins at WHEN got: the
    newest one already there at that time. None if Pit Stop was not installed yet."""
    hits = [root for t, root in versions if t <= when]
    return hits[-1] if hits else None


def plugin_root(claude_dir=None):
    """The folder of the installed plugin, as Claude Code records it (user scope first), or None."""
    try:
        with open(os.path.join(claude_dir or CLAUDE_DIR, "plugins", "installed_plugins.json")) as f:
            plugins = json.load(f).get("plugins") or {}
        if not isinstance(plugins, dict):
            raise ValueError("plugins is not an object")
    except Exception:
        return None
    rows = [r for k, v in plugins.items() if k.split("@")[0] == PLUGIN_NAME and isinstance(v, list)
            for r in v if isinstance(r, dict)]
    rows.sort(key=lambda r: r.get("scope") != "user")
    for r in rows:
        if r.get("installPath") and os.path.isdir(r["installPath"]):
            return r["installPath"]
    return None


def login_items_unread(e):
    """G12.64 (row P130): the one line status and the checkup say on a Mac when reading setup's Login Items block
    failed, with the error's class (an error is never an absence)."""
    return [f"Pit Stop could not read whether fleet mode's timer is set up on this Mac ({type(e).__name__})."]


def fleet_active(max_age=3600):
    """True when the restart helper has run in the last hour (fleet mode is on)."""
    try:
        return time.time() - os.path.getmtime(os.path.join(STATE_DIR, "restart", "restart.log")) < max_age
    except OSError:
        return False


def append_log(path, msg, max_bytes=5_000_000):
    """One line with a UTC time; the file rotates to <name>.1 at 5 MB."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > max_bytes:
            os.replace(path, path + ".1")
        with open(path, "a") as f:
            f.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + msg + "\n")
    except Exception:
        pass


def prune_backups(path, keep=3):
    """Keep KEEP <path>.bak-pitstop-<UTC time> files (the daily tune would pile them up): the oldest and the newest
    KEEP - 1. G3.17 (row P267): the oldest is the copy from before Pit Stop's first write, which may be the only place
    a folder's own window and idle point are kept, so it is never removed.
    Only names exactly as backup() writes them (YYYYMMDDTHHMMSSZ, and -2, -3 ... after it, G3.16) are counted or removed: a file of the
    person's that merely starts the same way is not ours (rule 23, G3.10)."""
    mine = re.compile(re.escape(os.path.basename(path)) + r"\.bak-pitstop-" + BAK_TAIL)
    ours = sorted((f for f in glob.glob(glob.escape(path) + ".bak-pitstop-*")
                   if mine.fullmatch(os.path.basename(f))), key=backup_order)
    old = ours[1:len(ours) - (max(keep, 2) - 1)] if len(ours) > max(keep, 2) else []
    for f in old:
        try:
            os.remove(f)
        except OSError:
            pass


WIN_BUILD_UNREAD = "on Windows this Pit Stop does not read a session's program yet"
ALIAS_EXIT_SAID = "exits 9009 where it is typed in PowerShell or cmd; seen to exit 49 in Git Bash, the shell the hooks run in"   # the Store alias's exit, in one place
# G1.21: the Python a person types. On Windows "python3" is often the Microsoft Store's app alias (exit 9009).
PY_SHOWN = "python" if sys.platform == "win32" else "python3"
WIN_BY_HAND = "on Windows, end each at a break and start it again with claude --resume"
# W4 (FALSE ruled 12-04): no version is promised; Claude Code's own /restart gate (macOS and Linux only) was read, not seen
FLEET_WIN_SAID = ("fleet mode is not on Windows: it restarts a session by typing /restart into it, and Claude Code "
                  "does not offer /restart on Windows (seen there on 2.1.355). Until it does, end each session "
                  "at a break and start it again with claude --resume; holding refreshes for a break, tuning, the "
                  "checkup and the status list work here now.")



def looked_file(base, key):
    """The helper stamps this each time it judges a session in a live run (NO_BREAK is said only after one)."""
    return os.path.join(base, "state", key + ".looked")


def looked_at(base, key):
    """G8.18: when the helper last judged this session (its look stamp), or None when there is none to read."""
    try:
        return os.path.getmtime(looked_file(base, key))
    except OSError:
        return None


def looked(base, key, since):
    """Has the helper looked at this session since it fell behind (SINCE, or None)? "yes", "no" or "unread"."""
    try:
        m = os.path.getmtime(looked_file(base, key))
    except FileNotFoundError:
        return "no"
    except OSError:
        return "unread"
    return "yes" if since is None or m >= since else "no"


def behind_since(ver):
    """When a session on VER fell behind: the time the first newer Claude Code
    was installed on this machine (the oldest file in its versions folder that
    is newer than VER). Old version files get pruned, so for a session far
    behind this is "at least since"; never the newest release's time, which
    would make every stuck session look freshly behind after each update."""
    times = []
    try:
        for name in os.listdir(VERSIONS):
            if vkey(name) and vkey(name) > vkey(ver):
                times.append(os.path.getmtime(os.path.join(VERSIONS, name)))
    except OSError:
        pass
    if times:
        return min(times)
    try:   # no native folder (npm, Homebrew, mise, ...): when the newer claude on PATH was installed
        import install_method as im
        link, real = im.find_claude()
        if real:
            v = im.version_from_path(real, im.classify(real, link)) or im.version_by_running(link)
            if v and vkey(v) > vkey(ver):
                return os.path.getmtime(real)
    except Exception:
        pass
    return None

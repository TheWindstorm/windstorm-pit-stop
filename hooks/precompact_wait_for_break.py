#!/usr/bin/env python3
"""Pit Stop, part 1: hold AUTOMATIC compaction until a break in the action.

Claude Code runs this PreCompact hook just before every compaction, with JSON
on stdin.
  exit 0               -> compaction goes ahead; whatever is on stdout is added
                          to the summary's instructions (Claude Code reads up
                          to 10,000 characters)
  exit 2               -> compaction is skipped this time; Claude Code asks
                          again after the next step

Rules:
  - manual /compact                          -> always go ahead, at once
  - an automatic one first waits for the transcript to stop growing (G1.23):
    its size re-read every 50 ms, done at the first unchanged 200 ms or after
    1 s in all; Claude Code can write the newest line while this hook runs.
    The log line carries that time ("settle=...ms", and "settle: limit" when
    the 1 s ended it); the limit is never a reason to go ahead.
  - at a BREAK                               -> go ahead. A break = the newest
    transcript entry is a new prompt, or Claude's turn ended with plain text.
  - MID-ACTION (newest entry is a tool call or a tool result, or thinking)
                                             -> hold
  - CHECKPOINT (0.3.1)                       -> go ahead, once the hold has used
    half of its room (the room = from the first hold up to the ceiling). A
    checkpoint = the step that just finished was a `git commit` or `git push`
    that did not fail, and nothing else is running. Some turns run for hours
    and never reach a break before the ceiling; a commit is the cleanest place
    inside such a turn. Before half the room is used the hook keeps waiting
    for a real break. "checkpoint_break": false in config.json switches it off.
  - CEILING reached                          -> go ahead anyway. The ceiling is,
    in order: env PIT_STOP_CEILING; "ceiling" in the folder's profile
    (~/.claude/pit-stop/folders/, written by /pit-stop optimize; the 0.1.x
    file <project>/.claude/pit-stop.json is still read); else 110% of the context size at the
    first hold of this compaction (a safe default for any model size).
    Any ceiling is CLAMPED to at most 1.5x the first hold and to a size under
    the point where Claude Code itself stops a task ("Context limit reached"):
    175,000 tokens for a 200K model, which stops at 177,000 (seen on 2.1.358),
    and 950,000 for a 1M model (one whose first hold is over 200K). What came
    in since the newest count, a long file just read, is added to it by its
    length. So no ceiling, not even one in a project file shipped in a cloned
    repo, holds compaction until the context overflows.
  - TOO LONG ALREADY (G1.6)                  -> go ahead: the newest message was
    sent and refused, and this compaction is how Claude Code gets over that.
    Held, the task would end there. Seen as an api-request line after the
    newest message in the transcript.
  - a HELPER AGENT's own compaction (agent_id) is never held: held after a
    refusal, the helper's work ends.
  - anything unexpected (no transcript, bad JSON, any error) -> go ahead
When an automatic compaction goes ahead at a break, a checkpoint or the ceiling, the hook
prints a short list of what the summary must keep (the task in progress, open
to-dos, background jobs and how to start them again, files being changed,
decisions). ~/.claude/pit-stop/config.json can switch that off
("compact_instructions": false) or add a note of your own (a string). It is
read from the user's own folder only, never from a project. A manual /compact
and every error case print nothing.
One log line per decision, counts only: ~/.claude/pit-stop/precompact.log
(rotated to precompact.log.1 at 5 MB).
"""
import sys
if sys.version_info < (3, 9):   # row P66: the floor, read before anything else; the file parses on 3.6
    sys.stderr.write("Pit Stop: this Python is %d.%d.%d, and Pit Stop needs 3.9 or newer; it did nothing." % sys.version_info[:3] + "\n")
    sys.exit(0)   # never 2: that would hold the compaction, or the turn
# UTF-8 pipes before anything is read or said: on Windows the code page is not UTF-8. Claude Code's JSON comes in as
# UTF-8 everywhere; a byte that is not UTF-8 becomes U+FFFD in that one string (a path then names no file), so the
# hook still says what it must instead of stopping silently at the read.
for _io in ((sys.stdout, sys.stderr, sys.stdin) if sys.platform == "win32" else (sys.stdin,)):
    try:
        _io.reconfigure(encoding="utf-8", errors="replace")
    except Exception:   # noqa: BLE001  no stream (pythonw), or not a text stream: nothing to set
        pass
import os  # noqa: E402  (the guard below needs it before the other imports)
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
import datetime as dt
import json
import os
import re
import time
sys.dont_write_bytecode = True   # rule 23: no __pycache__ beside the plugin's code (G12.9)
os.umask(os.umask(0) | 0o022)   # rule 28: nothing we make has group or other write (G12.12)

TAIL_BYTES = 4_000_000
CLAUDE_DIR = os.environ.get("CLAUDE_CONFIG_DIR", os.path.expanduser("~/.claude"))
STATE = os.path.join(CLAUDE_DIR, "pit-stop")
LOG = os.path.join(STATE, "precompact.log")
DEFAULT_FLEX = 1.10     # with no configured ceiling: 1.10x the first hold; no setting changes it (G1.3)
MAX_FLEX = 1.5          # a configured ceiling is at most 1.5x the first hold
SMALL, LARGE = 175_000, 950_000   # ... and at most this on a 200K model and on a 1M model (G1.6)
LOG_MAX_BYTES = 5_000_000
KEEP = ("Pit Stop notes for this summary. Keep, in this order: "
        "(1) the task in progress and its exact next step; "
        "(2) open to-dos and promises, with their dates and who they are owed to; "
        "(3) background jobs, watchers, timers and scheduled tasks this session started, and how to start each again; "
        "(4) files being changed (full paths), uncommitted work, and branch and pull request numbers; "
        "(5) decisions made and the user's standing instructions from this session, in the user's own words where short; "
        "(6) the names and ids needed to continue (session names, hosts, ticket and message ids). "
        "Leave out finished work that has no open follow-up.")
KEEP_MID = (" This compaction comes in the middle of a task: say which step was in flight and what the last "
            "tool call was doing, so the work can be picked up exactly there.")
EXTRA_MAX = 4000
CHECKPOINT_AFTER = 0.5  # share of the hold's room that must be used before a checkpoint counts
# git, any options of git itself (-C dir, -c k=v, --git-dir=...), then the subcommand commit or push
GIT_STEP = re.compile(r"(?:^|[\s;&|(])git(?:\s+(?:-[Cc]\s+\S+|--?[\w-]+(?:=\S+)?))*\s+(commit|push)\b")


def user_config():
    try:
        with open(os.path.join(STATE, "config.json"), encoding="utf-8-sig") as f:   # G6.47
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def instructions(mid):
    """Text for stdout when an automatic compaction goes ahead; '' when switched off."""
    v = user_config().get("compact_instructions", True)
    if v is False:
        return ""
    out = KEEP + (KEEP_MID if mid else "")
    if isinstance(v, str) and v.strip():
        out += " Also: " + v.strip()[:EXTRA_MAX]
    return out


def log(session, trigger, tokens, decision, why):
    try:
        os.makedirs(STATE, exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > LOG_MAX_BYTES:
            os.replace(LOG, LOG + ".1")
        t = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(LOG, "a") as f:
            f.write(f"{t} session={str(session)[:8]} trigger={trigger} tokens={tokens} {decision} {why}\n")
    except Exception:
        pass


SENT = False    # G1.6: the newest message of the last tail read was already sent to the model (an api-request line follows it)
UNREADABLE = 0  # tail lines json could not load, in the last tail read; the log line counts them (no text)
SETTLE = None   # G1.23: how long the last automatic decision waited for the transcript to settle (ms, hit the limit)
SETTLE_STEP, SETTLE_QUIET, SETTLE_LIMIT = 0.05, 0.2, 1.0


def settle(path):
    """G1.23 (row P131): Claude Code can write the newest line while this hook runs (seen 0.10 to 0.15 s after its
    start). Wait for the transcript to stop growing: its size re-read every 50 ms, done at the first unchanged
    200 ms or after 1 s in all. Returns (milliseconds waited, whether the limit ended it)."""
    t0 = time.monotonic()
    quiet_from, last = t0, os.path.getsize(path)
    while True:
        now = time.monotonic()
        if now - quiet_from >= SETTLE_QUIET:
            return round((now - t0) * 1000), False
        if now - t0 >= SETTLE_LIMIT:
            return round((now - t0) * 1000), True
        time.sleep(max(0.0, min(SETTLE_STEP, SETTLE_LIMIT - (now - t0), SETTLE_QUIET - (now - quiet_from))))
        size = os.path.getsize(path)
        if size != last:
            quiet_from, last = time.monotonic(), size


def tail_messages(path):
    global UNREADABLE, SENT
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - TAIL_BYTES))
        lines = f.read().split(b"\n")  # a record ends at a line feed only: not at U+2028, U+2029, NEL or CR
    if size > TAIL_BYTES:
        lines = lines[1:]
    out, UNREADABLE, SENT = [], 0, False
    for line in lines:
        if not line:
            continue
        try:
            o = json.loads(line.decode("utf-8", "replace"))
        except Exception:
            UNREADABLE += 1
            continue
        if isinstance(o, dict) and o.get("type") in ("user", "assistant") and not o.get("isSidechain"):
            out.append(o)
            SENT = False
        elif isinstance(o, dict) and o.get("type") == "api-request":
            SENT = True
    return out


def kinds(entry):
    m = entry.get("message")
    c = m.get("content") if isinstance(m, dict) else None
    if isinstance(c, str):
        return ["text"]
    if isinstance(c, list):
        return [x.get("type") for x in c if isinstance(x, dict)]
    return []


def context_tokens(msgs):
    for o in reversed(msgs):
        if o.get("type") == "assistant":
            m = o.get("message")
            u = m.get("usage") if isinstance(m, dict) else None
            u = u if isinstance(u, dict) else {}
            t = sum(int(u.get(k) or 0) for k in (
                "input_tokens", "cache_read_input_tokens",
                "cache_creation_input_tokens", "output_tokens"))
            if t > 0:
                return t
    return None


def not_counted(msgs):
    """About how many tokens came in after the newest count: the text of the messages behind it, 3 characters a token
    (more than there are, so the hold ends early rather than late), and 2,000 for a picture."""
    n = 0
    for o in reversed(msgs):
        if o.get("type") == "assistant" and context_tokens([o]):
            break
        m = o.get("message")
        left = [m.get("content") if isinstance(m, dict) else None]
        while left:
            c = left.pop()
            if isinstance(c, str):
                n += len(c)
            elif isinstance(c, list):
                left += c
            elif isinstance(c, dict):
                n += 6000 if c.get("type") == "image" else 0
                left += [c.get("text"), c.get("content")]
    return n // 3


def blocks(entry, kind):
    m = entry.get("message")
    c = m.get("content") if isinstance(m, dict) else None
    return [x for x in c if isinstance(x, dict) and x.get("type") == kind] if isinstance(c, list) else []


def checkpoint(msgs):
    """'git-commit' or 'git-push' when the step that just finished was one that
    did not fail and no tool call is still running; else None. Looks only at
    the newest step: the tool results at the very end of the transcript and
    the tool calls of the one model answer they belong to. The command text is
    matched, never logged."""
    results, i = {}, len(msgs) - 1
    while i >= 0 and msgs[i].get("type") == "user":
        got = blocks(msgs[i], "tool_result")
        if not got:
            return None                      # a prompt, not a result: that is a break, not a checkpoint
        for r in got:
            results[r.get("tool_use_id")] = bool(r.get("is_error"))
        i -= 1
    if not results or i < 0:
        return None
    mid = (msgs[i].get("message") or {}).get("id") if isinstance(msgs[i].get("message"), dict) else None
    uses = []
    while i >= 0 and msgs[i].get("type") == "assistant":
        m = msgs[i].get("message")
        if (m.get("id") if isinstance(m, dict) else None) != mid:
            break
        uses += blocks(msgs[i], "tool_use")
        i -= 1
    if not uses or any(u.get("id") not in results for u in uses) or any(results.values()):
        return None                          # something still runs, or something failed
    found = None
    for u in uses:
        inp = u.get("input")
        cmd = inp.get("command") if isinstance(inp, dict) else None
        if u.get("name") == "Bash" and isinstance(cmd, str):
            for hit in GIT_STEP.finditer(cmd[:4000]):
                found = "git-push" if hit.group(1) == "push" or found == "git-push" else "git-commit"
    return found


def hold_state_path(session):
    safe = "".join(ch for ch in str(session) if ch.isalnum() or ch == "-")[:64] or "unknown"
    return os.path.join(STATE, "holds", safe)


def first_hold(payload, tokens):
    """Context size at this compaction's first hold, kept per session until the
    next ALLOW. A stale file left by a crash can only LOWER the next ceiling
    (it holds a smaller, older size), which is the safe direction."""
    p = hold_state_path(payload.get("session_id"))
    try:
        with open(p) as f:
            return int(f.read().strip())
    except Exception:
        pass
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(str(tokens))
        return tokens
    except Exception:
        return None


def configured_ceiling(payload):
    env = os.environ.get("PIT_STOP_CEILING")
    if env and env.isdigit():
        return int(env), "env"
    cwd = payload.get("cwd") or ""
    if not cwd:
        return None, None
    # the user-level profile (0.2.0+), then the 0.1.x file inside the folder
    key = re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(cwd))
    for prof in (os.path.join(STATE, "folders", key + ".json"), os.path.join(cwd, ".claude", "pit-stop.json")):
        try:
            with open(prof) as f:
                c = int(json.load(f).get("ceiling") or 0)
            if c > 0:
                return c, "profile"
        except Exception:
            continue
    return None, None


def room_end(first):
    return LARGE if first > 200_000 else SMALL


def ceiling_for(payload, tokens):
    first = first_hold(payload, tokens)
    if first is None:
        return tokens, "unwritable"  # cannot track holds: never hold
    cap = int(min(first * MAX_FLEX, room_end(first)))
    c, src = configured_ceiling(payload)
    if c is None:
        return min(int(first * DEFAULT_FLEX), cap), "default"
    if c > cap:
        return cap, f"{src}-clamped"
    return c, src


def clear_hold(session):
    try:
        os.remove(hold_state_path(session))
    except Exception:
        pass


def parse_time(s):
    try:
        return dt.datetime.fromisoformat(str(s).strip().replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def cut_by_restart(session, last):
    """G1.17: the newest entry is a tool call with no result, made before this session was last resumed
    (the SessionStart hook's stamp): the restart cut it off and the session now waits at a break."""
    if not session:
        return False
    safe = "".join(ch for ch in str(session) if ch.isalnum() or ch == "-")[:64] or "unknown"
    try:
        with open(os.path.join(STATE, "started", safe)) as f:
            resumed = parse_time(f.read())
    except OSError:
        return False
    made = parse_time(last.get("timestamp"))
    return resumed is not None and made is not None and made < resumed


def decide(payload):
    trigger = payload.get("trigger", "?")
    if trigger != "auto":
        return 0, trigger, None, "manual-or-unknown"
    path = payload.get("transcript_path")
    if not path or not os.path.exists(path):
        return 0, trigger, None, "no-transcript"
    global SETTLE
    SETTLE = settle(path)   # then judged as before; the limit is logged, never a reason to allow
    msgs = tail_messages(path)
    if not msgs:
        return 0, trigger, None, "no-messages"
    tokens = context_tokens(msgs)
    if tokens is None:
        return 0, trigger, None, "no-usage"
    said = [o for o in msgs if not o.get("isMeta")]   # G1.23: a line Claude Code adds itself (isMeta) is no prompt
    last = said[-1] if said else msgs[-1]
    k = kinds(last)
    if last.get("type") == "user":
        mid = "tool_result" in k
        why = "mid-action:tool-result" if mid else "break:new-prompt"
    elif "tool_use" in k:
        mid, why = True, "mid-action:tool-use"
        if cut_by_restart(payload.get("session_id"), last):
            mid, why = False, "break:cut-by-restart"
    elif "text" in k:
        mid, why = False, "break:turn-ended"
    else:
        mid, why = True, "mid-action:thinking"
    if not mid:
        return 0, trigger, tokens, why
    if SENT and not payload.get("agent_id"):     # a helper's question says nothing of the session's own last message
        return 0, trigger, tokens, "refused:too-long"
    ceiling, src = ceiling_for(payload, tokens)
    if tokens >= ceiling:
        return 0, trigger, tokens, f"ceiling>={ceiling}({src})"
    first = first_hold(payload, tokens)
    end, more = room_end(first or tokens), not_counted(msgs)
    if tokens + more >= end:
        return 0, trigger, tokens, f"ceiling>={end}(with about {more} not counted yet)"
    if (first is not None and ceiling > first and tokens >= first + (ceiling - first) * CHECKPOINT_AFTER
            and user_config().get("checkpoint_break", True) is not False):
        cp = checkpoint(said or msgs)
        if cp:
            return 0, trigger, tokens, f"checkpoint:{cp}"
    return 2, trigger, tokens, f"{why} ceiling={ceiling}({src})"


def main():
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            raise ValueError("not an object")
    except Exception:
        log("?", "?", None, "ALLOW", "bad-input")
        return 0
    try:
        code, trigger, tokens, why = decide(payload)
    except Exception as e:  # never block on our own bug
        log(payload.get("session_id"), payload.get("trigger"), None, "ALLOW", f"error:{type(e).__name__}")
        return 0
    if code == 0:
        clear_hold(payload.get("session_id"))
    elif payload.get("agent_id"):       # G1.6: never held; the session's own hold stays as it is
        code, why = 0, f"helper-agent, not held ({why})"
    log(payload.get("session_id"), trigger, tokens, "HOLD" if code == 2 else "ALLOW",
        why + (f" unreadable-lines={UNREADABLE}" if UNREADABLE else "")
        + (f" settle={SETTLE[0]}ms" + (" settle: limit" if SETTLE[1] else "") if SETTLE else ""))
    if code == 2:
        sys.stderr.write(f"pit-stop: holding auto-compact until a break (context ~{tokens} tokens)\n")
    elif trigger == "auto" and why.startswith(("break:", "ceiling", "checkpoint:", "refused:")):
        sys.stdout.write(instructions(mid=not why.startswith("break:")))
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # whatever went wrong here must never block or fail a compaction
        sys.exit(0)

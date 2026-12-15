#!/usr/bin/env python3
"""G7.10: new code gets a new version. Run by CI on the release pull request (head branch release-*) and by hand
before a tag is made. Exits 1 and names the files when hooks/, scripts/ or skills/ differ from the newest tag
v<x.y.z> while .claude-plugin/plugin.json still names <x.y.z>; exits 0 otherwise. Reads git and files only.

G7.14, the release step (--tag): the tag v<x.y.z> for the commit at REPO's head is made LOCALLY in a fresh clone of
that commit from the remote, the whole suite runs there, and only on its exit code 0 with the G19 gate's own
"PASSED" line read is the real tag made in REPO and pushed to the remote. On anything else no tag is made or pushed,
and the line says which test or line stopped it.

  python3 -I scripts/release_check.py [REPO]
  python3 -I scripts/release_check.py --tag [--remote NAME] [REPO]
"""
import sys
if sys.version_info < (3, 9):   # row P66: the floor, read before anything else; the file parses on 3.6
    sys.exit("Pit Stop: this Python is %d.%d.%d, and Pit Stop needs 3.9 or newer; it did nothing." % sys.version_info[:3])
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
import json
import os
import re
import subprocess
sys.dont_write_bytecode = True   # rule 23: no __pycache__ beside the plugin's code (G12.9)
os.umask(os.umask(0) | 0o022)   # rule 28: nothing we make has group or other write (G12.12)

TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?$")   # a fix release may carry a fourth number (0.6.4.1)
WATCHED = ("hooks/", "scripts/", "skills/")
PLAIN_REMOTE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")   # a remote name a printed line may carry


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def newest_tag(repo):
    tags = [t for t in git(repo, "tag", "--list", "v*").split() if TAG.match(t)]
    return max(tags, key=lambda t: tuple(int(x) for x in TAG.match(t).groups() if x is not None)) if tags else None


def check(repo):
    """(ok, message)."""
    with open(os.path.join(repo, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        version = json.load(f)["version"]
    tag = newest_tag(repo)
    if not tag:
        return True, f"no v* tag yet; plugin.json names {version}"
    changed = [p for p in git(repo, "diff", "--name-only", tag, "HEAD", "--", *WATCHED).split() if p]
    if tag == f"v{version}" and changed:
        return False, (f"{len(changed)} file(s) under hooks/, scripts/ or skills/ differ from {tag}, and plugin.json "
                       f"still names {version}: give the release a new version. " + ", ".join(changed[:20]))
    return True, f"newest tag {tag}; plugin.json {version}; {len(changed)} code file(s) changed since the tag"


# The checks that read the tag from GitHub (`git ls-remote`): a tag made only in the clone is not seen by them, so
# the step's run is their state before the tag; they act on the tag once it is pushed (named in the release list).
ONLY_ON_GITHUB = ("test_G7_7_pit_stops_catalog_entry_pins_a_release_tag",
                  "test_G7_10_one_version_in_every_place_and_new_code_gets_a_new_one")
SUITE = ("-B", "-m", "pytest", "-q", "-p", "no:cacheprovider")


def first_line(text):
    return ((text or "").strip().splitlines() or [""])[0][:200]


def tag_step(repo, remote="origin", runner=subprocess.run):
    """G7.14: (exit code, lines). Makes and pushes no tag unless the whole suite, run in a fresh clone of the commit
    with the tag made there, exits 0 and its G19 gate's own PASSED line is read."""
    import shutil
    import tempfile
    ok, msg = check(repo)
    if not ok:
        return 1, [f"release step: no tag: the release check refused: {msg}"]
    if git(repo, "status", "--porcelain", "--untracked-files=no").strip():
        return 1, ["release step: no tag: the tree has changes that are not in a commit"]
    with open(os.path.join(repo, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        tag = "v" + json.load(f)["version"]
    sha = git(repo, "rev-parse", "HEAD").strip()
    url = git(repo, "remote", "get-url", remote).strip()
    if git(repo, "tag", "--list", tag).strip():
        return 1, [f"release step: no tag: {tag} already exists in this repository"]
    there = runner(["git", "ls-remote", url, f"refs/tags/{tag}"], capture_output=True, text=True)
    if there.returncode:
        return 1, [f"release step: no tag: {remote} could not be read (git ls-remote: {first_line(there.stderr)})"]
    if there.stdout.strip():
        return 1, [f"release step: no tag: {tag} is already on {remote}"]
    tmp = tempfile.mkdtemp(prefix="pit-stop-tag-")
    try:
        clone = os.path.join(tmp, "clone")
        r = runner(["git", "clone", "--quiet", "--no-checkout", url, clone], capture_output=True, text=True)
        if r.returncode:
            return 1, [f"release step: no tag: the fresh clone of {remote} failed: {first_line(r.stderr)}"]
        r = runner(["git", "-C", clone, "checkout", "--quiet", "--detach", sha], capture_output=True, text=True)
        if r.returncode:
            return 1, [f"release step: no tag: commit {sha[:12]} is not on {remote}; push it first"]
        runner(["git", "-C", clone, "tag", tag, sha], capture_output=True, text=True, check=True)
        s = runner([sys.executable, *SUITE], cwd=clone, capture_output=True, text=True,
                   env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out = (s.stdout or "").splitlines()
    gate = [l for l in out if l.startswith("G19 gate PASSED: whole run;")]
    failed = [l.split()[1] for l in out if l.startswith("FAILED ") and len(l.split()) > 1]
    if s.returncode != 0 or not gate:
        why = (f"exit code {s.returncode}" + (f"; failed: {', '.join(failed[:10])}" if failed else "")
               + ("" if gate else "; the G19 gate's PASSED line was not read"))
        return 1, [f"release step: no tag: the whole suite, with {tag} at its head in a fresh clone of {remote}: {why}"]
    lines = [f"release step: the whole suite, with {tag} at its head in a fresh clone of {remote}: exit 0; {gate[-1]}",
             f"release step: not seen by that run: {', '.join(ONLY_ON_GITHUB)} read the tag from GitHub, so they act "
             f"on {tag} once it is pushed"]
    git(repo, "tag", tag, sha)
    p = runner(["git", "-C", repo, "push", "--quiet", remote, f"refs/tags/{tag}"], capture_output=True, text=True)
    if p.returncode:
        if TAG.match(tag) and PLAIN_REMOTE.match(remote):
            step = f"to finish, run this line in this repository: git push {remote} refs/tags/{tag}"
        else:
            step = f"to finish, push the tag {tag} to {remote} from this repository yourself"
        refused = [l.strip() for l in (p.stderr or "").splitlines() if l.startswith(" ! ")]
        return 1, lines + [f"release step: {tag} made here on {sha[:12]}; its push to {remote} failed: "
                           f"{refused[0][:200] if refused else first_line(p.stderr)}",
                           f"release step: the suite passed with {tag} at its head, so the tag stays here and a "
                           f"second run refuses it; {step}"]
    return 0, lines + [f"release step: {tag} made on {sha[:12]} and pushed to {remote}"]


def main(argv):
    args = argv[1:]
    if args[:1] == ["--tag"]:
        remote = "origin"
        if args[1:2] == ["--remote"] and len(args) > 2:
            remote, args = args[2], args[3:]
        else:
            args = args[1:]
        repo = args[0] if args else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            rc, lines = tag_step(repo, remote)
        except (RuntimeError, OSError, KeyError, ValueError, subprocess.CalledProcessError) as e:
            print(f"release step: no tag: could not read the repository: {e}")
            return 2
        for line in lines:
            print(line)
        return rc
    repo = argv[1] if len(argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        ok, msg = check(repo)
    except (RuntimeError, OSError, KeyError, ValueError) as e:
        print(f"release check: could not read the repository: {e}")
        return 2
    print(("release check: OK, " if ok else "release check: REFUSED, ") + msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

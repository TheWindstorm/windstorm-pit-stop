"""G19.1 and G19.3: count what the test runner reports as PASSED, and fail a whole-suite run in which a built
codon's Proof or a PROMISES row's test did not pass. A skip is listed as `not run here: <test> (<reason>)` and
never counts as a pass: outside CI it does not fail the run, and in CI (CI=true) a built proof that did not pass
does. A skip with no reason fails any run. There is no switch."""
import os
import shutil
import site
import sys
import tempfile

import pytest

# Rule 17, A TEST NEVER USES THE HOME OF THE ACCOUNT RUNNING THE SUITE (G19.5): before anything imports the tool,
# the whole run gets its own temporary home, Claude Code folder and tmux folder, and no line to this account's
# systemd or session bus. The tool types into tmux panes; the account running the suite may hold real sessions.
try:
    import pwd
    REAL_HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
except (ImportError, KeyError):
    REAL_HOME = os.path.realpath(os.path.expanduser("~"))
os.environ.setdefault("PYTHONUSERBASE", site.getuserbase())   # the runner's own pytest stays importable in a child
_UID = os.getuid() if hasattr(os, "getuid") else "windows"   # Windows has no uid and no tmux: the name is only a path
# Real paths throughout: on macOS /tmp and /var are links into /private, and every path the guard checks is real.
REAL_TMUX = sorted({os.path.realpath(os.path.join(d, f"tmux-{_UID}"))
                    for d in ("/tmp", os.environ.get("TMUX_TMPDIR") or "/tmp")})


def _run_root():
    r"""Where the run's own folder is made. On Windows the temporary folder sits inside the home (AppData\Local\Temp),
    and code that looks in each folder above its own (a version pin file) would reach the real home from there. So on
    Windows the run's folder is made OUTSIDE the home: GitHub's runner folder (RUNNER_TEMP) when there is one, else the
    folder named by PITSTOP_TEST_ROOT, else <system drive>\pitstop-tests. Elsewhere: the usual temporary folder."""
    if sys.platform != "win32":
        return None
    for root in (os.environ.get("RUNNER_TEMP"), os.environ.get("PITSTOP_TEST_ROOT"),
                 os.path.join((os.environ.get("SystemDrive") or "C:") + os.sep, "pitstop-tests")):
        if root and not os.path.realpath(root).lower().startswith(REAL_HOME.lower() + os.sep) \
                and os.path.realpath(root).lower() != REAL_HOME.lower():
            os.makedirs(root, exist_ok=True)
            return root
    raise pytest.UsageError("no folder outside the home for the run: set PITSTOP_TEST_ROOT to one")


_SESSION_TMP = tempfile.mkdtemp(prefix="pitstop-tests-", dir=_run_root())


def pytest_report_header(config):
    from _hookshell import posix_sh
    return [f"the run's own folder (home, Claude folder, tmux folder, temporary files): {_SESSION_TMP}",
            f"the shell the hook-command tests run the hook line with: {posix_sh() or 'none found (those tests skip)'}"]
os.environ.update(HOME=os.path.join(_SESSION_TMP, "home"), USERPROFILE=os.path.join(_SESSION_TMP, "home"),
                  APPDATA=os.path.join(_SESSION_TMP, "home", "AppData", "Roaming"),
                  LOCALAPPDATA=os.path.join(_SESSION_TMP, "home", "AppData", "Local"), CLAUDE_CONFIG_DIR=os.path.join(_SESSION_TMP, "home", ".claude"),
                  TMUX_TMPDIR=os.path.join(_SESSION_TMP, "tmux"))
for _k in ["XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "TMUX", "TMUX_PANE"] + [k for k in os.environ if k.startswith("HERDR_")]:
    os.environ.pop(_k, None)        # a Herdr of this account is reached by its own lines or by the home: the run has neither
# Windows keeps its temporary folder inside the home (AppData\Local\Temp): the run's own temporary files, pytest's
# included, go inside the run's folder instead, so none of them is made in the real home.
_RUN_TEMP = os.path.join(_SESSION_TMP, "tmp")
os.makedirs(_RUN_TEMP)
os.environ.update(TEMP=_RUN_TEMP, TMP=_RUN_TEMP, TMPDIR=_RUN_TEMP)
tempfile.tempdir = _RUN_TEMP
# Apple's Python (/usr/bin/python3), run without -I, writes the bytecode of what it imports under the account's
# ~/Library/Caches/com.apple.python, which is the real home (seen on a Mac test account: the suite's home guard counted
# it). Every child this run starts, and this process from here on, keeps its bytecode in the run's own folder instead.
# Pit Stop itself runs with -I, which reads no PYTHON* variable: this is the suite's, not the product's.
_PYC = os.path.join(_SESSION_TMP, "pycache")
os.environ["PYTHONPYCACHEPREFIX"] = _PYC
sys.pycache_prefix = _PYC
os.makedirs(os.environ["HOME"])
os.makedirs(os.environ["TMUX_TMPDIR"])
_SYSTEM = ("tmux", "claude", "crontab", "systemctl", "loginctl", "launchctl")
# A temporary home does not isolate what answers for the account itself (crontab, systemctl --user, loginctl,
# launchctl, tmux's default folder): those names resolve first to stubs that fail loudly; a test brings its own.
_STUBS = os.path.join(_SESSION_TMP, "stubs")
os.makedirs(_STUBS)
for _n in _SYSTEM:
    with open(os.path.join(_STUBS, _n), "w") as _f:
        _f.write(f'#!/bin/sh\necho "rule 17 stub: {_n} $* (a test brings its own {_n})" >&2\nexit 97\n')
    os.chmod(os.path.join(_STUBS, _n), 0o755)
    if sys.platform == "win32":      # a name with no ending is no program there: without this, the machine's own answers
        with open(os.path.join(_STUBS, _n + ".cmd"), "w") as _f:
            # never its arguments (%*): Command Prompt would read an & or a | in them as its own
            _f.write(f"@echo rule 17 stub: {_n} (a test brings its own {_n}) 1>&2\n@exit /b 97\n")
os.environ["PATH"] = _STUBS + os.pathsep + os.environ.get("PATH", "")
# Herdr is looked for without a setting (G4.154): the one of the machine running the suite is not there for it; a test
# brings its own, as a file in its folder or by its own shutil.which.
_which = shutil.which


def _which_but_herdr(cmd, *a, **k):
    found = _which(cmd, *a, **k)
    return None if found and cmd == "herdr" and not os.path.realpath(found).startswith(os.path.realpath(_SESSION_TMP) + os.sep) else found


shutil.which = _which_but_herdr
# What the guard watches: the WHOLE real home and the real tmux folder, less the checkout under test, this run's own
# temporary folder and Python's own libraries (its prefixes and the user site). A place left out is never the home
# itself or a folder above it, nor one holding the home's .claude, .config or Library/LaunchAgents.
_CHECKOUT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))


def _libraries():
    out = [sys.prefix, sys.base_prefix, sys.exec_prefix, getattr(sys, "base_exec_prefix", sys.exec_prefix)]
    try:
        out.append(site.getusersitepackages())
    except AttributeError:
        pass
    out += [x for x in sys.path if x and ("site-packages" in x or "dist-packages" in x)]
    return out


_KEPT = [os.path.join(REAL_HOME, x) for x in (".claude", ".config", os.path.join("Library", "LaunchAgents"))]
_LEFT_OUT = sorted({r for r in map(os.path.realpath, [_CHECKOUT, _SESSION_TMP] + _libraries())
                    if r != REAL_HOME and not REAL_HOME.startswith(r + os.sep)
                    and not any(k == r or k.startswith(r + os.sep) for k in _KEPT)})
_WATCH = [REAL_HOME] + REAL_TMUX
_seen = {"test": None, "hits": []}


def _under(p, roots):
    try:
        p = os.path.realpath(os.fsdecode(p))
    except (TypeError, ValueError):
        return False
    return any(p == r or p.startswith(r + os.sep) for r in roots)


def _audit(event, args):
    if not _seen["test"]:
        return
    if event in ("open", "os.listdir", "os.scandir", "glob.glob", "os.chmod", "os.chown", "os.remove", "os.mkdir",
                 "os.rmdir", "shutil.rmtree", "os.utime", "os.truncate", "os.rename", "os.symlink", "os.link",
                 "shutil.copyfile", "shutil.copytree", "shutil.move"):
        two = event in ("os.rename", "os.symlink", "os.link", "shutil.copyfile", "shutil.copytree", "shutil.move")
        for a in (args[:2] if two else args[:1]):          # a rename or copy INTO the home counts as much as out of it
            if isinstance(a, (str, bytes, os.PathLike)) and _under(a, _WATCH) and not _under(a, _LEFT_OUT):
                _seen["hits"].append(f"{event} {os.fsdecode(a)}")
    elif event == "subprocess.Popen":
        _exe, argv, _cwd, env = args
        env = os.environ if env is None else env
        argv = [os.fsdecode(a) for a in (argv or [])] if not isinstance(argv, (str, bytes)) else [os.fsdecode(argv)]
        if sys.platform == "win32" and len(argv) == 1:     # there Python hands over the one command line Windows gets
            line = argv[0]
            first = line[1:].split('"', 1)[0] if line.startswith('"') else line.split(" ", 1)[0]
            argv = [first, line[len(first) + (2 if line.startswith('"') else 0):].strip()]
        home, tdir = env.get("HOME"), env.get("TMUX_TMPDIR")
        if not home or os.path.realpath(home) == REAL_HOME:
            _seen["hits"].append(f"a child with {'no HOME' if not home else 'the real HOME'}: {' '.join(argv)[:100]}")
        if sys.platform == "win32" and env.get("USERPROFILE") and os.path.realpath(env["USERPROFILE"]) == REAL_HOME:
            _seen["hits"].append(f"a child with the real USERPROFILE, Windows' home: {' '.join(argv)[:100]}")
        if not tdir or any(os.path.join(os.path.realpath(tdir), f"tmux-{_UID}") == r for r in REAL_TMUX):
            _seen["hits"].append(f"a child that would look in the real tmux folder (TMUX_TMPDIR "
                                 f"{'not set' if not tdir else tdir}): {' '.join(argv)[:100]}")
        temp = [os.path.realpath(x) for x in (tempfile.gettempdir(), "/tmp", _SESSION_TMP)]
        own = os.path.splitext(os.path.basename(argv[0]))[0] if argv and sys.platform == "win32" else \
            os.path.basename(argv[0]) if argv else ""
        if own in _SYSTEM:
            found = shutil.which(argv[0], path=env.get("PATH"))
            if found and not _under(found, temp):
                _seen["hits"].append(f"this machine's own {own}: {' '.join(argv)[:100]}")
        for n in _SYSTEM:      # what the child itself may start: its PATH must not reach this machine's own copy
            found = shutil.which(n, path=env.get("PATH") or os.defpath)
            if found and not _under(found, temp):
                _seen["hits"].append(f"a child whose PATH reaches this machine's own {n} ({found}): {' '.join(argv)[:80]}")


sys.addaudithook(_audit)

if sys.platform == "win32":
    # On Windows, os.kill(pid, 0) and os.kill(pid, CTRL_C_EVENT) send a Ctrl+C to the processes on the console, the
    # suite's own run among them (issue #201). The suite never sends one: such a call fails the test that made it,
    # with that reason, and the code under test sees the call refused.
    _real_kill = os.kill

    def _no_console_signal(pid, sig):
        import signal as _signal
        if sig in (0, getattr(_signal, "CTRL_C_EVENT", 0), getattr(_signal, "CTRL_BREAK_EVENT", 1)):
            _seen["hits"].append(f"os.kill({pid}, {sig}) on Windows: a console Ctrl+C, not a question about a process "
                                 "(issue #201); refused")
            raise OSError(f"os.kill({pid}, {sig}) refused on Windows by the suite (issue #201)")
        return _real_kill(pid, sig)

    os.kill = _no_console_signal


def _guard_says(hits):
    hits = list(dict.fromkeys(hits))
    return ("rule 17: this test reached the home or the tools of the account running the suite: "
            + "; ".join(hits[:5]) + (f"; and {len(hits) - 5} more" if len(hits) > 5 else ""))


@pytest.fixture(autouse=True)
def _own_home_only(request):
    """The guard (G19.5): a test that opens, lists or changes anything in the real home (less the checkout, the
    run's temporary folder and Python's own libraries) or the real tmux folder, starts a child with the real HOME or none or without its own tmux
    folder (TMUX_TMPDIR), or runs this machine's own
    tmux, claude, crontab, systemctl, loginctl or launchctl (found outside a temporary folder), fails: in its
    own result when it happened in the test, else at teardown."""
    _seen.update(test=request.node.nodeid, hits=[])
    yield
    hits, _seen["test"] = _seen["hits"], None
    if hits:
        pytest.fail(_guard_says(hits), pytrace=False)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if call.when == "call" and _seen["hits"] and rep.passed:
        rep.outcome, rep.longrepr = "failed", _guard_says(_seen["hits"])
        _seen["hits"] = []                              # said once, in the test's own result


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import _gate  # noqa: E402

_run = {"names": {}, "collected": set(), "deselected": 0, "results": {}, "lines": [], "whole": None}


@pytest.fixture(autouse=True)
def _a_persons_session(monkeypatch):
    """Every test runs as a person's session, also when the suite itself is run by `claude -p` or an SDK
    (G2.26: a headless entrypoint switches tuning off); a test that wants a headless one sets it."""
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)


@pytest.fixture(autouse=True)
def _own_hold_folder(monkeypatch, tmp_path_factory):
    """The hold files of a helper run in this process go to a folder of the test's own (G4.106)."""
    monkeypatch.setenv("WINDSTORM_HOME", str(tmp_path_factory.mktemp("windstorm")))


def _top_level_name(item):
    """The function name of a top-level test in tests/test_*.py (parametrized cases share it), else None."""
    path = str(getattr(item, "path", getattr(item, "fspath", "")))
    if os.path.dirname(os.path.abspath(path)) != HERE or not os.path.basename(path).startswith("test_"):
        return None
    if getattr(item, "cls", None) is not None or not hasattr(item, "originalname"):
        return None
    return item.originalname


def pytest_deselected(items):
    _run["deselected"] += len(items)


def pytest_collection_finish(session):
    _run["names"] = {i.nodeid: _top_level_name(i) for i in session.items}
    _run["collected"] = {n for n in _run["names"].values() if n}


def pytest_runtest_logreport(report):
    name = _run["names"].get(report.nodeid)
    if not name:
        return
    cases = _run["results"].setdefault(name, {})
    case = report.nodeid
    if report.failed:
        cases[case] = ("failed",)
    elif report.skipped:
        reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr or "")
        if reason.startswith("Skipped: "):
            reason = reason[len("Skipped: "):]
        elif reason.strip() == "Skipped":              # pytest.skip() with no message
            reason = ""
        if hasattr(report, "wasxfail"):
            reason = ""                                # an expected failure is never a reason
        cases[case] = ("skipped", reason)
    elif report.when == "call" and case not in cases:
        cases[case] = ("passed",)


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_SESSION_TMP, ignore_errors=True)
    if exitstatus not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
        return                                         # interrupted, usage error, nothing collected: not counted
    results = {n: list(c.values()) for n, c in _run["results"].items()}
    whole, problems, here = _gate.verdict(ROOT, HERE, _run["collected"], _run["deselected"], results,
                                          ci=_gate.in_ci(os.environ))
    _run["whole"] = whole
    _run["lines"] = here + (["partial run: rows and codons not checked"] if not whole else []) + \
        [f"G19 gate: {p}" for p in problems]
    if whole and not problems:                         # a pass is said by the gate itself, never by a count alone
        need = _gate.required(ROOT)
        passed = sum(1 for t in need if (_gate.outcome(results.get(t) or []) or ("",))[0] == "passed")
        _run["lines"].append(f"G19 gate PASSED: whole run; {passed} of {len(need)} named proofs passed; 0 problems"
                             + (f" ({len(need) - passed} not run here, listed above)" if passed < len(need) else ""))
    if problems:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_terminal_summary(terminalreporter):
    if _run["lines"]:
        terminalreporter.section("G19: what ran")
        for line in _run["lines"]:
            terminalreporter.write_line(line)

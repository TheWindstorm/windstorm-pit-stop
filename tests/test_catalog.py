"""G7.6, G7.7, G7.10: the catalog installs released, tagged commits over https, one version is stated in every place,
and new code gets a new version. Tags and commits are read from GitHub with `git ls-remote`. Outside CI, a machine
with no road to github.com lists these as not run here (a condition of the machine, G19.3); in CI they must run."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import _gate  # noqa: E402
import release_check  # noqa: E402

OWN = "windstorm-pit-stop"
OWN_URL = "https://github.com/TheWindstorm/windstorm-pit-stop.git"
SHA = re.compile(r"^[0-9a-f]{40}$")
TAG = re.compile(r"^v\d+\.\d+\.\d+$")


def _remove_git(folder):
    """Remove a repository's .git; git writes its objects read-only, and Windows removes no read-only file."""
    for d, _, files in os.walk(folder):
        for f in files:
            os.chmod(os.path.join(d, f), 0o644)
    shutil.rmtree(str(folder))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def catalog():
    return json.loads(_read(".claude-plugin", "marketplace.json"))["plugins"]


def version():
    return json.loads(_read(".claude-plugin", "plugin.json"))["version"]


def github_reachable():
    try:
        socket.create_connection(("github.com", 443), timeout=8).close()
        return True
    except OSError:
        return False


def need_github():
    """Outside CI, no road to GitHub is a condition of the machine: listed as not run here. In CI it must run."""
    if not shutil.which("git") or (not github_reachable() and not _gate.in_ci(os.environ)):
        pytest.skip("no git, or no road to github.com from this machine")


def need_git():
    """The release tools are git's: outside CI a machine with no git on its PATH (a Windows seat of ours, rule 52) lists
    these as not run here. In CI they must run."""
    if not shutil.which("git") and not _gate.in_ci(os.environ):
        pytest.skip("no git, or no road to github.com from this machine")


def tag_commit(url, tag):
    """The commit a tag names on its remote (an annotated tag's ^{} line wins), or None when there is no such tag."""
    out = subprocess.run(["git", "ls-remote", url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"], capture_output=True,
                         text=True, encoding="utf-8", timeout=60, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    assert out.returncode == 0, f"git ls-remote {url}: {out.stderr.strip()}"
    refs = dict(reversed(ln.split("\t")) for ln in out.stdout.splitlines() if "\t" in ln)
    return refs.get(f"refs/tags/{tag}^{{}}") or refs.get(f"refs/tags/{tag}")


NOT_READ = "this tree's commit could not be read"


def tree_commit(root):
    """The commit of the git checkout whose top folder is ROOT, or None when git cannot say (no git checkout there, or
    ROOT is only a folder inside another repository)."""
    out = subprocess.run(["git", "-C", root, "rev-parse", "--show-toplevel", "HEAD"], capture_output=True, text=True, encoding="utf-8")
    lines = out.stdout.splitlines()
    if out.returncode != 0 or len(lines) != 2 or os.path.realpath(lines[0]) != os.path.realpath(root):
        return None
    return lines[1]


def pin_is_asked(tag_sha):
    """G7.12: the pin is asked of every tree that comes after the tagged commit, never of the tagged commit itself (a
    tagged tree cannot hold its own pin). Which commit the tree is comes from git, TAG_SHA from the remote. A commit
    that could not be read is a third answer: not run here outside CI, a failure in CI."""
    if tag_sha is None:
        return False
    head = tree_commit(ROOT)
    if head is None:
        assert not _gate.in_ci(os.environ), NOT_READ
        pytest.skip("this tree's commit could not be read")
    return head != tag_sha


def entry_form_problems(entries):
    """G7.6: every entry but Pit Stop's own (G7.7) is an https url with a tag ref and a 40-hex sha."""
    out = []
    for e in entries:
        if e.get("name") == OWN:
            continue
        s = e.get("source")
        if not isinstance(s, dict) or s.get("source") != "url":
            out.append(f"{e.get('name')}: source is not a url entry ({s!r})")
            continue
        if not str(s.get("url", "")).startswith("https://") or "git@" in str(s.get("url", "")):
            out.append(f"{e.get('name')}: url is not https ({s.get('url')})")
        if not TAG.match(str(s.get("ref", ""))):
            out.append(f"{e.get('name')}: ref is not a tag v<x.y.z> ({s.get('ref')})")
        if not SHA.match(str(s.get("sha", ""))):
            out.append(f"{e.get('name')}: sha is not 40 hex ({s.get('sha')})")
    return out


def own_entry_problems(entries, version, tag_sha):
    """G7.7: once the tag v<version> exists (tag_sha), Pit Stop's own entry pins it; before, the old state passes."""
    own = next((e for e in entries if e.get("name") == OWN), None)
    if own is None:
        return ["Pit Stop's own entry is missing"]
    if tag_sha is None:
        return []
    want = {"source": "url", "url": OWN_URL, "ref": f"v{version}", "sha": tag_sha}
    return [] if own.get("source") == want else [f"the tag v{version} exists ({tag_sha[:8]}) and waits for its pin: "
                                                 f"Pit Stop's own entry is {own.get('source')!r}"]


def changelog_release(text):
    m = re.search(r"^## (\d+\.\d+\.\d+(?:\.\d+)?) ", text, re.M)   # a fix release may carry a fourth number
    return m.group(1) if m else None


def test_G7_6_every_catalog_entry_installs_over_https_with_no_key():
    assert entry_form_problems(catalog()) == []
    readme = _read("README.md")
    assert re.search(r"no GitHub key[^.\n]*Claude Code 2\.1\.280", readme), \
        "the README names the oldest Claude Code version its install lines were seen to work on with no GitHub key"
    pb = {"name": "x", "source": {"source": "url", "url": "https://github.com/a/b.git", "ref": "v1.2.3", "sha": "a" * 40}}
    assert entry_form_problems([pb]) == []
    bad = [dict(pb, source={"source": "github", "repo": "a/b", "ref": "v1.2.3", "sha": "a" * 40}),
           dict(pb, source=dict(pb["source"], url="git@github.com:a/b.git")),
           dict(pb, source=dict(pb["source"], ref="main")),
           dict(pb, source=dict(pb["source"], sha="abc"))]
    assert [len(entry_form_problems([b])) for b in bad] == [1, 1, 1, 1]
    assert entry_form_problems([{"name": OWN, "source": "./"}]) == []          # G7.7 governs Pit Stop's own


def test_G7_7_pit_stops_catalog_entry_pins_a_release_tag():
    need_github()
    v = version()
    tag_sha = tag_commit(OWN_URL, f"v{v}")
    if pin_is_asked(tag_sha):
        assert own_entry_problems(catalog(), v, tag_sha) == []
    pinned = {"name": OWN, "source": {"source": "url", "url": OWN_URL, "ref": "v9.9.9", "sha": "b" * 40}}
    assert own_entry_problems([{"name": OWN, "source": "./"}], "9.9.9", None) == []        # before the tag
    assert len(own_entry_problems([{"name": OWN, "source": "./"}], "9.9.9", "b" * 40)) == 1  # a tag waits for its pin
    assert own_entry_problems([pinned], "9.9.9", "b" * 40) == []                            # pinned
    assert len(own_entry_problems([pinned], "9.9.9", "c" * 40)) == 1                         # pinned to another commit


def _repo(tmp_path, ver):
    r = tmp_path / "repo"
    (r / ".claude-plugin").mkdir(parents=True)
    (r / "scripts").mkdir()
    (r / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": ver}))
    (r / "scripts" / "a.py").write_text("x = 1\n")
    g = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@localhost"]
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-qm", "one"], check=True)
    subprocess.run(g + ["tag", f"v{ver}"], check=True)
    return r, g


def test_G7_10_a_fix_release_changelog_heading_has_a_fourth_number():
    """A fix release X.Y.Z.n (0.6.4.1): its CHANGELOG heading is read as its version."""
    assert changelog_release("## 0.6.4.1 (2026-12-15)\n## 0.6.4 (2026-12-09)\n") == "0.6.4.1"


def test_G7_10_a_fix_release_tag_sorts_after_its_base(tmp_path):
    """A fix release's tag v X.Y.Z.n sorts after vX.Y.Z; five numbers are not a release tag."""
    need_git()
    r, g = _repo(tmp_path, "1.0.1")
    for t in ("v1.0.1.1", "v1.0.1.1.1"):
        subprocess.run(g + ["tag", t], check=True)
    assert release_check.newest_tag(str(r)) == "v1.0.1.1"


def test_G7_10_one_version_in_every_place_and_new_code_gets_a_new_one(tmp_path):
    need_github()
    v, entries = version(), catalog()
    assert changelog_release(_read("CHANGELOG.md")) == v, "the CHANGELOG's top release heading is plugin.json's version"
    for e in entries:
        s = e.get("source")
        if isinstance(s, dict) and s.get("source") == "url":
            assert tag_commit(s["url"], s["ref"]) == s["sha"], f"{e['name']}: {s['ref']} is not commit {s['sha'][:8]}"
            if e["name"] == OWN and pin_is_asked(tag_commit(OWN_URL, f"v{v}")):
                assert s["ref"] == f"v{v}", "once its tag exists, Pit Stop's pinned entry names plugin.json's version"
    assert changelog_release("## Plan 1.1 (x)\n## Unreleased\n## 0.6.1 (2026-11-20)\n") == "0.6.1"
    # release_check.py on a planted repository: new code under the tag's version is refused, a new version passes
    r, g = _repo(tmp_path, "1.0.0")
    assert release_check.check(str(r))[0] is True
    (r / "scripts" / "a.py").write_text("x = 2\n")
    subprocess.run(g + ["commit", "-qam", "two"], check=True)
    ok, msg = release_check.check(str(r))
    assert ok is False and "scripts/a.py" in msg and "still names 1.0.0" in msg
    (r / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "1.0.1"}))
    subprocess.run(g + ["commit", "-qam", "three"], check=True)
    assert release_check.check(str(r))[0] is True
    out = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "release_check.py"), str(r)],
                         capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0 and out.stdout.startswith("release check: OK"), out.stdout


def run_result(fn, *args):
    """'passed', 'failed' or 'not run here' for a test function called here, as pytest would end it."""
    try:
        fn(*args)
        return "passed"
    except pytest.skip.Exception:
        return "not run here"
    except AssertionError:
        return "failed"


@pytest.mark.parametrize("case", ["before its tag", "the tagged commit itself",
                                  "one commit after it without the pin",
                                  "one commit after it with the pin", "a tree whose commit cannot be read",
                                  "a tree whose commit cannot be read, in CI",
                                  "a folder inside another repository"])
def test_G7_12_a_released_trees_own_suite_is_never_red_by_design(tmp_path, monkeypatch, case):
    """G7.12: the two tests that ask for the pin (G7.7, G7.10), run whole on a planted tree whose remote (a made one)
    holds the tag v9.9.9 on one commit. They pass before the tag and on the tagged commit itself, fail one commit
    later while the catalog entry still names the old release, pass once it pins the tag, and for a tree whose
    commit git cannot read they are not run here outside CI and fail in CI."""
    need_git()
    root, remote = tmp_path / "tree", tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    for d in (".claude-plugin", "scripts"):
        (root / d).mkdir(parents=True)
    shutil.copy(os.path.join(ROOT, "scripts", "release_check.py"), str(root / "scripts" / "release_check.py"))
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "9.9.9"}))
    (root / "CHANGELOG.md").write_text("## 9.9.9 (2026-01-01)\n")

    def write_entry(ref, sha):
        (root / ".claude-plugin" / "marketplace.json").write_text(json.dumps({"plugins": [
            {"name": OWN, "source": {"source": "url", "url": str(remote), "ref": ref, "sha": sha}}]}))

    g = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@localhost"]
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(g + ["remote", "add", "origin", str(remote)], check=True)

    def commit(msg):
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-qm", msg, "--allow-empty"], check=True)
        return subprocess.run(g + ["rev-parse", "HEAD"], check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    (root / "README.md").write_text("made\n")
    write_entry("v9.9.8", commit("the release before"))      # a tree of its own before the release: its tag's commit
    old = subprocess.run(g + ["rev-parse", "HEAD"], check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()
    subprocess.run(g + ["push", "-q", "origin", f"{old}:refs/tags/v9.9.8"], check=True)
    tagged = commit("the release")
    if case != "before its tag":
        subprocess.run(g + ["push", "-q", "origin", f"{tagged}:refs/tags/v9.9.9"], check=True)
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(root))
    monkeypatch.setattr(sys.modules[__name__], "OWN_URL", str(remote))
    monkeypatch.setattr(sys.modules[__name__], "need_github", lambda: None)
    monkeypatch.setattr(_gate, "in_ci", lambda env: case.endswith("in CI"))
    if case == "one commit after it without the pin":
        commit("after")
    elif case == "one commit after it with the pin":
        write_entry("v9.9.9", tagged)
        commit("the pin")
    elif case.startswith("a tree whose commit cannot be read"):
        _remove_git(root / ".git")
    elif case == "a folder inside another repository":
        _remove_git(root / ".git")
        o = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@localhost"]
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        subprocess.run(o + ["commit", "-qm", "another", "--allow-empty"], check=True)
    want = {"before its tag": "passed", "the tagged commit itself": "passed",
            "one commit after it without the pin": "failed", "one commit after it with the pin": "passed",
            "a tree whose commit cannot be read": "not run here", "a folder inside another repository": "not run here",
            "a tree whose commit cannot be read, in CI": "failed"}[case]
    (tmp_path / "own").mkdir()
    got = (run_result(test_G7_7_pit_stops_catalog_entry_pins_a_release_tag),
           run_result(test_G7_10_one_version_in_every_place_and_new_code_gets_a_new_one, tmp_path / "own"))
    assert got == (want, want)


@pytest.mark.parametrize("case", ["a planted failing test", "no gate line", "the commit is not on the remote",
                                  "the tag's push fails", "a green suite with its gate line"])
def test_G7_14_a_red_suite_with_the_tag_at_its_head_pushes_no_tag(tmp_path, case):
    """G7.14, the release step (`release_check.py --tag`): in a made repository with a made remote, the tag is made
    in a fresh clone of the commit, the whole suite runs there, and only its exit code 0 with the G19 gate's PASSED
    line makes and pushes the real tag. A planted failing test (its suite prints the gate's line all the same), a
    suite with no gate line, or a commit the remote does not have: no tag here, none on the remote, and the line
    names what stopped it. A remote that refuses the tag's push: the tag stays here, the line names the one step to
    finish, and that step, run once the remote takes it, pushes the tag. The control, green with its line: the tag is
    made and pushed."""
    need_git()
    remote, r = tmp_path / "remote.git", tmp_path / "repo"
    g = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@localhost"]
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    (r / ".claude-plugin").mkdir()
    (r / "tests").mkdir()
    (r / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "9.9.9"}))
    (r / "tests" / "test_a.py").write_text("def test_one():\n    assert " +
                                           ("1 == 2" if case == "a planted failing test" else "True") + "\n")
    if case != "no gate line":
        (r / "tests" / "conftest.py").write_text(
            "def pytest_terminal_summary(terminalreporter):\n"
            "    terminalreporter.write_line('G19 gate PASSED: whole run; 1 of 1 named proofs passed; 0 problems')\n")
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-qm", "one"], check=True)
    subprocess.run(g + ["remote", "add", "origin", str(remote)], check=True)
    subprocess.run(g + ["push", "-q", "origin", "HEAD:refs/heads/main"], check=True)
    if case == "the tag's push fails":
        hook = remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nwhile read a b ref; do case $ref in refs/tags/*) exit 1;; esac; done\n")
        hook.chmod(0o755)
    if case == "the commit is not on the remote":
        (r / "tests" / "test_b.py").write_text("def test_two():\n    assert True\n")
        subprocess.run(g + ["add", "-A"], check=True)
        subprocess.run(g + ["commit", "-qm", "two"], check=True)
    out = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "release_check.py"), "--tag", str(r)],
                         capture_output=True, text=True, encoding="utf-8", timeout=300)
    here = subprocess.run(g + ["tag", "--list"], capture_output=True, text=True, encoding="utf-8").stdout.split()
    there = subprocess.run(["git", "ls-remote", "--tags", str(remote)], capture_output=True, text=True, encoding="utf-8").stdout
    head = subprocess.run(g + ["rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8").stdout.strip()
    if case == "the tag's push fails":
        assert out.returncode == 1 and here == ["v9.9.9"] and there.strip() == "", (out.stdout + out.stderr, here)
        step = "to finish, run this line in this repository: git push origin refs/tags/v9.9.9"
        assert out.stdout.rstrip().endswith(step) and "(pre-receive hook declined)" in out.stdout, out.stdout
        hook.unlink()
        subprocess.run(["git", "-C", str(r), *step.split(": ", 1)[1].split()[1:]], check=True, capture_output=True)
        there = subprocess.run(["git", "ls-remote", "--tags", str(remote)], capture_output=True, text=True, encoding="utf-8").stdout
        assert f"{head}\trefs/tags/v9.9.9" in there, there
        return
    if case == "a green suite with its gate line":
        assert out.returncode == 0 and here == ["v9.9.9"] and f"{head}\trefs/tags/v9.9.9" in there, out.stdout + out.stderr
        assert "exit 0; G19 gate PASSED: whole run;" in out.stdout and "test_G7_7_" in out.stdout, out.stdout
        return
    assert out.returncode == 1 and here == [] and there.strip() == "", (out.stdout + out.stderr, here, there)
    assert out.stdout.startswith("release step: no tag: "), out.stdout
    why = {"a planted failing test": "exit code 1; failed: tests/test_a.py::test_one",
           "no gate line": "the G19 gate's PASSED line was not read",
           "the commit is not on the remote": f"commit {head[:12]} is not on origin"}[case]
    assert why in out.stdout, out.stdout

"""PROMISES.json: what real machines showed must change, and the version each change is due in.

A lesson is a gate, not a note: these tests refuse a version while a promise due in it is not built, and the
version after it until the promise was seen to work on a real machine. Copied from Windstorm Tardigrade's class
Promises (the Windstorm skill standard, 2026-11-22), with the plan's codon form and plugin.json's version.

A FILED row waits for a real report: its 'filed' holds text that begins "By the maintainer's
word, YYYY-MM-DD: " or "By the owner's word, YYYY-MM-DD: ". Unbuilt, it is due in no version; built, its test must still
pass and its 'proven' is not asked. Nothing else of the row changes."""
import datetime
import json
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load():
    with open(os.path.join(ROOT, "PROMISES.json"), encoding="utf-8") as f:
        return json.load(f)


def v(s):
    return tuple(int(x) for x in s.split("."))


def version():
    """The version the gate judges by. Not there, not readable or 0.0.0: an error, so the gate fails (no row would be
    due in 0.0.0, and none would be shipped without proof)."""
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        now = v(json.load(f)["version"])
    if len(now) != 3 or now <= (0, 0, 0):
        raise ValueError("plugin.json names no version the gate can judge by")
    return now


def plan():
    with open(os.path.join(ROOT, "DNA-STRAND-MASTER-PLAN.md"), encoding="utf-8") as f:
        return f.read()


def defined_tests():
    names = set()
    for n in os.listdir(os.path.join(ROOT, "tests")):
        if n.startswith("test_") and n.endswith(".py"):
            with open(os.path.join(ROOT, "tests", n), encoding="utf-8") as f:
                names |= set(re.findall(r"^def (test_\w+)\(", f.read(), re.M))
    return names


FILED_HEAD = re.compile(r"(By the maintainer's word|By the owner's word), (\d{4}-\d{2}-\d{2}): ")


def is_filed(r):
    """The filed form's one question: does the row's 'filed' hold text."""
    return bool(str(r.get("filed") or "").strip())


def filed_problems(rows):
    """The filed form: a filed row's text begins with one of the two openings and a date; a person's row is filed only
    by the owner's word."""
    out = []
    for r in rows:
        if not is_filed(r):
            continue
        m = FILED_HEAD.match(str(r["filed"]))
        try:
            dated = bool(m) and bool(datetime.date.fromisoformat(m.group(2)))
        except ValueError:
            dated = False
        if not dated:
            out.append(f"{r['id']}: 'filed' must begin \"By the maintainer's word, YYYY-MM-DD: \" or "
                       f"\"By the owner's word, YYYY-MM-DD: \"")
        elif r.get("owner") == "person" and m.group(1) != "By the owner's word":
            out.append(f"{r['id']}: a row whose owner is 'person' is filed only \"By the owner's word, \"")
    return out


def due_problems(rows, now, have, text):
    """A version does not ship while a row due in it is not built. An unbuilt filed row is due in no
    version; a built filed row keeps its test, checked as for any built row."""
    out = []
    for r in rows:
        if v(r["ship_in"]) > now or (is_filed(r) and not r.get("test")):
            continue
        if r.get("test") not in have:
            out.append(f"{r['id']} ({r['promise'][:60]}...) is due in {r['ship_in']} and has no test. "
                       "Build it, or have its date moved (see how_to_use in PROMISES.json).")
        elif f"Proof: `{r['test']}`" not in text:
            out.append(f"{r['id']}: its test is not its codon's Proof in the plan")
    return out


def proof_problems(rows, now):
    """The version after a row's needs its 'proven' line; it is not asked of a filed row."""
    return [f"{r['id']} shipped in {r['ship_in']} and no real machine has proven it yet"
            for r in rows if v(r["ship_in"]) < now and not is_filed(r) and not r.get("proven")]


def test_PROMISES_every_row_is_whole_and_its_codon_is_in_the_plan():
    rows, text = load()["rows"], plan()
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "two rows share an id"
    for r in rows:
        for k in ("id", "seen", "promise", "codon", "owner", "first_ship_in", "ship_in"):
            assert r.get(k), f"{r.get('id')}: '{k}' is empty"
        assert r["owner"] in ("person", "maintainer"), r["id"]
        assert re.search(r"^\*\*" + re.escape(r["codon"]) + r" ", text, re.M), f"{r['id']}: codon {r['codon']} is not in the plan"


def test_PROMISES_a_lesson_not_taken_is_written_down_with_its_reason():
    for d in load().get("declined", []):
        assert d.get("heard") and d.get("why"), "a declined lesson needs what was heard and why it was not taken"


def test_PROMISES_no_version_ships_while_a_promise_due_in_it_is_not_built():
    problems = due_problems(load()["rows"], version(), defined_tests(), plan())
    assert not problems, problems


def test_PROMISES_the_version_after_needs_proof_on_a_real_machine():
    problems = proof_problems(load()["rows"], version())
    assert not problems, problems


def test_PROMISES_the_gate_fails_where_its_version_cannot_be_read(tmp_path, monkeypatch):
    """The gate's version taken away, without its key, not a version, or 0.0.0: the two version tests fail, never pass.
    With the version read, a planted row due in it and not built, and one shipped before it without proof, are named."""
    now, rows = version(), load()["rows"]
    row = dict(rows[0], id="PX", ship_in=".".join(map(str, now)), first_ship_in="0.0.1", test="", proven="")
    row.pop("filed", None)
    due = due_problems([row], now, defined_tests(), plan())
    assert len(due) == 1 and due[0].startswith("PX ") and "has no test" in due[0]
    assert [p[:2] for p in proof_problems([dict(row, ship_in="0.0.1")], now)] == ["PX"]
    monkeypatch.setitem(globals(), "ROOT", str(tmp_path))
    (tmp_path / ".claude-plugin").mkdir()
    for text in (None, "", "{", "[]", "{}", '{"version": null}', '{"version": ""}', '{"version": "0.0.0"}',
                 '{"version": "x.y.z"}', '{"version": "9"}', '{"version": "0.6"}'):
        if text is not None:
            (tmp_path / ".claude-plugin" / "plugin.json").write_text(text)
        for gate in (test_PROMISES_no_version_ships_while_a_promise_due_in_it_is_not_built,
                     test_PROMISES_the_version_after_needs_proof_on_a_real_machine):
            monkeypatch.setitem(globals(), "load", lambda: {"rows": []})
            monkeypatch.setitem(globals(), "plan", lambda: "")
            monkeypatch.setitem(globals(), "defined_tests", set)
            with pytest.raises((OSError, ValueError, KeyError, TypeError, AttributeError)):
                gate()


def test_PROMISES_a_filed_row_names_whose_word_and_when():
    problems = filed_problems(load()["rows"])
    assert not problems, problems


def test_PROMISES_a_date_moves_only_with_a_reason_and_a_persons_row_only_by_their_word():
    for r in load()["rows"]:
        if r["ship_in"] != r["first_ship_in"]:
            assert r.get("moved_why"), f"{r['id']}: its date moved with no reason written"
            if r["owner"] == "person":
                assert r.get("moved_by_person"), f"{r['id']}: only the person who saw it can move its date"

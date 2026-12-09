#!/usr/bin/env python3
"""Pit Stop, part 3: the clean reload.

After every compaction a session re-reads its instruction files (CLAUDE.md)
and its memory index (MEMORY.md). Claude Code loads only the first 200 lines
or about 24 KB of MEMORY.md, whichever comes first, so an index that grows
past either silently drops its NEWEST entries. This tool checks what a folder's sessions re-read and can trim the
memory index without deleting any memory file.

  reading_check.py [--project DIR]            report (read-only)
  reading_check.py [--project DIR] --trim     show the trimmed index (dry run)
  reading_check.py [--project DIR] --trim --write   write it (backup first)

Trim rules: one line per memory; duplicate links dropped; memories whose file
names share a topic (feedback_<topic>_... or feedback-<topic>-...) and have 3+
members are grouped on shared lines; free-text lines are kept exactly; every
link is kept; the result must stay under 180 lines and 24 KB or nothing is
written. No memory file is touched, but words of the index itself are dropped,
and the run counts them: the descriptions of grouped lines, the ends of long
titles and descriptions, "# " headings, duplicate lines. The backup keeps them.
"""
import sys
if sys.version_info < (3, 9):   # row P66: the floor, read before anything else; the file parses on 3.6
    sys.exit("Pit Stop: this Python is %d.%d.%d, and Pit Stop needs 3.9 or newer; it did nothing." % sys.version_info[:3])
import argparse
import collections
import os
import re
sys.dont_write_bytecode = True   # rule 23: no __pycache__ beside the plugin's code (G12.9)
os.umask(os.umask(0) | 0o022)   # rule 28: nothing we make has group or other write (G12.12)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pitstop_common as pc  # noqa: E402

HEADING = "# Memory index: one line per memory or per topic group; detail lives in each file. Keep under 180 lines."
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+\.md)\)")


def instruction_files(project):
    """CLAUDE.md files a session started in PROJECT loads (user, ancestors, project)."""
    found = []
    user = os.path.join(pc.CLAUDE_DIR, "CLAUDE.md")
    if os.path.exists(user):
        found.append(user)
    p = os.path.abspath(project)
    chain = []
    while True:
        chain.append(p)
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    for d in reversed(chain):
        for name in ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md"), "CLAUDE.local.md"):
            f = os.path.join(d, name)
            if os.path.exists(f) and f != user:
                found.append(f)
    return found


def parse_index(text):
    items, plain, seen, dupes = [], [], set(), 0
    for line in text.splitlines():
        if not line.strip() or line.startswith("# "):
            continue
        m = LINK.search(line)
        if line.startswith("- [") and m and line.index(m.group(0)) == 2:
            title, f = m.group(1), m.group(2)
            hook = line[m.end():].strip().lstrip("—-:").strip()
            if f in seen:
                dupes += 1
                continue
            seen.add(f)
            items.append((title, f, hook))
        else:
            plain.append(line)
    return items, plain, dupes


def short(t, n):
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= n:
        return t
    return t[:n].rsplit(" ", 1)[0].rstrip(",;:—-") + "…"


def topic(fname):
    """The second word of a memory's file name: feedback_<topic>_x.md or feedback-<topic>-x.md.
    Names with an underscore split on underscores (the older style); others split on hyphens."""
    stem = os.path.splitext(os.path.basename(fname))[0]
    parts = [p for p in stem.split("_" if "_" in stem else "-") if p]
    return parts[1] if len(parts) > 2 else None


def trim(text, keep_single=()):
    items, plain, _ = parse_index(text)
    groups = collections.defaultdict(list)
    for t, f, h in items:
        groups[topic(f)].append((t, f, h))
    out = [HEADING, ""]
    out += plain
    if plain:
        out.append("")
    singles, grouped = [], []
    for key, lst in sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0] or "")):
        if key and len(lst) >= 3:
            rest = [x for x in lst if x[1] in keep_single]
            singles += rest
            lst = [x for x in lst if x[1] not in keep_single]
            for i in range(0, len(lst), 6):
                part = " · ".join(f"[{short(t, 48)}]({f})" for t, f, _ in lst[i:i + 6])
                grouped.append(f"- **{key}{' (cont.)' if i else ''}:** {part}")
        else:
            singles += lst
    for t, f, h in singles:
        out.append(f"- [{short(t, 48)}]({f}) — {short(h, 110)}" if h else f"- [{short(t, 48)}]({f})")
    out += [""] + grouped
    return "\n".join(out) + "\n"


def dropped(text, keep_single=()):
    """What trim() drops from the index's own words, counted: (number, what it is), the zero ones left out."""
    items, _, dupes = parse_index(text)
    sizes = collections.Counter(topic(f) for _, f, _ in items)
    grouped = [(t, f, h) for t, f, h in items if topic(f) and sizes[topic(f)] >= 3 and f not in keep_single]
    rest = [x for x in items if x not in grouped]

    def cut(t, n):
        return short(t, n) != re.sub(r"\s+", " ", t).strip()
    heads = sum(1 for x in text.splitlines() if x.startswith("# ") and x.strip() != HEADING)
    return [(n, what) for n, what in (
        (sum(1 for _, _, h in grouped if h), "description(s) of grouped lines, whole"),
        (sum(1 for _, _, h in rest if cut(h, 110)), "description(s) cut to 110 characters"),
        (sum(1 for t, _, _ in items if cut(t, 48)), "title(s) cut to 48 characters"),
        (heads, "heading line(s) that start with \"# \""),
        (dupes, "duplicate line(s), with their words")) if n]


# G12.71 (row P150): 0.6.3's trim on Windows wrote MEMORY.md in the code page, its own separators as single bytes that
# are not UTF-8. Only these, standing alone where UTF-8 fails, are taken as an older Pit Stop's; any other is refused.
OLD_SEPARATORS = {0x97: "\u2014", 0xB7: "\u00b7", 0x85: "\u2026"}


def old_separators(raw):
    """RAW with each lone byte an older Pit Stop wrote in Windows' code page (OLD_SEPARATORS) written as UTF-8:
    (bytes, how many). Every other byte stays as it is. Raises UnicodeDecodeError at any other byte that is not UTF-8."""
    out, i, n = [], 0, 0
    while True:
        try:
            raw[i:].decode("utf-8")
            out.append(raw[i:])
            return b"".join(out), n
        except UnicodeDecodeError as e:
            j = i + e.start
            if raw[j] not in OLD_SEPARATORS or e.end - e.start != 1:
                raise UnicodeDecodeError("utf-8", raw, j, j + 1, e.reason) from None
            out += [raw[i:j], OLD_SEPARATORS[raw[j]].encode("utf-8")]
            n, i = n + 1, j + 1


def old_separators_said(mi, raw, write):
    """MEMORY.md does not read as UTF-8: say so with its one next step, or, with --trim --write and only an older Pit
    Stop's separators to blame, write those bytes as UTF-8 after a backup. Returns the exit code."""
    try:
        fixed, n = old_separators(raw)
    except UnicodeDecodeError as e:
        print(f"Memory index: MEMORY.md is not UTF-8; nothing changed ({mi}: byte {e.start} is not UTF-8). "
              "Open it in a text editor and save it as UTF-8, then run this again.")
        return 1
    if not write:
        print(f"Memory index: {n} byte(s) an older Pit Stop wrote in Windows' code page (its own separators), which "
              "Claude Code cannot read as UTF-8; nothing changed. To write them as UTF-8 (a backup is kept), run "
              "/pit-stop reading with --trim --write.")
        return 1
    stop = pc.person_file_stop(mi)
    if stop:
        print(f"Memory index: NOT changed: {stop}")
        return 1
    b = pc.backup(mi)
    real = os.path.realpath(mi)
    tmp = real + ".tmp-pitstop"
    mode = os.stat(real).st_mode & 0o777                     # the person's file keeps its mode (G12.54)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(fixed)
    os.chmod(tmp, mode)
    os.replace(tmp, real)
    print(f"Wrote {n} byte(s) an older Pit Stop wrote in Windows' code page as UTF-8; nothing else changed. "
          f"Backup: {os.path.basename(b)}. Run this again to check or trim the index.")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", default=os.getcwd())
    ap.add_argument("--trim", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--keep-single", action="append", default=[], help="memory file to keep on its own line")
    a = ap.parse_args()

    print(f"Folder: {os.path.abspath(a.project)}")
    print("Instruction files this folder's sessions load:")
    for f in instruction_files(a.project):
        n = sum(1 for _ in open(f, errors="replace"))
        flag = "  <- large" if os.path.getsize(f) > 40000 else ""
        print(f"  {os.path.getsize(f)/1024:6.1f} KB {n:5d} lines  {f}{flag}")
    mi = pc.memory_index(a.project)
    if not os.path.exists(mi):
        print("Memory index: none (this folder has no saved memories)")
        return 0
    with open(mi, "rb") as f:
        raw = f.read()
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:               # its third answer: never a traceback, never read as empty (G12.69)
        return old_separators_said(mi, raw, a.trim and a.write)
    with open(mi, encoding="utf-8") as f:   # G12.69: UTF-8 on every system, never Windows' code page
        text = f.read()
    items, plain, dupes = parse_index(text)
    lines = text.count("\n")
    missing = sorted(f for f in {m[1] for m in LINK.findall(text)} if not os.path.exists(os.path.join(os.path.dirname(mi), f)))
    long_lines = sum(1 for l in text.splitlines() if len(l) > 200)
    size = len(text.encode("utf-8"))
    state = ("CUT OFF: entries past line 200 never load" if lines > pc.MEMORY_LOAD_LINES
             else f"CUT OFF: only the first {pc.MEMORY_LOAD_BYTES / 1024:.1f} KB loads" if size > pc.MEMORY_LOAD_BYTES
             else "near the limit" if lines > pc.MEMORY_WARN_LINES or size > pc.MEMORY_WARN_BYTES else "ok")
    all_links = {m[1] for m in LINK.findall(text)}
    print(f"Memory index: {lines} lines, {len(text)/1024:.1f} KB, {len(all_links)} memories linked, "
          f"{dupes} duplicate links, {len(missing)} links to missing files, {long_lines} lines over 200 chars -> {state}")
    for f in missing[:10]:
        print(f"  missing: {f}")
    if not a.trim:
        return 0
    new = trim(text, set(a.keep_single))
    before, after = all_links, {m[1] for m in LINK.findall(new)}     # every link of the text, also one inside a description
    lost = before - after
    n_new = new.count("\n")
    print(f"Trimmed index: {n_new} lines, {len(new)/1024:.1f} KB, links kept {len(after & before)}/{len(before)}")
    gone = dropped(text, set(a.keep_single))
    print("Dropped from the index's own words (no memory file is touched" + ("; the backup keeps them): " if gone else "): ")
          + ("; ".join(f"{n} {what}" for n, what in gone) or "nothing"))
    if lost:
        at = sorted({text.count("\n", 0, m.start()) + 1 for m in LINK.finditer(text) if m.group(2) in lost})
        print(f"REFUSING: {len(lost)} link(s) would be lost, so nothing was written. They are on line(s) "
              f"{', '.join(map(str, at))} of the memory index. Put each link on a line of its own that starts with "
              f"\"- [\", then run this again.")
        return 1
    if n_new > pc.MEMORY_WARN_LINES:
        print("REFUSING: still over 180 lines after trimming; move memories that belong to other projects to those projects first.")
        return 1
    if len(new.encode("utf-8")) > pc.MEMORY_LOAD_BYTES:
        print(f"REFUSING: still over {pc.MEMORY_LOAD_BYTES / 1024:.1f} KB after trimming; shorten the titles or move memories to another project first.")
        return 1
    if not a.write:
        print("(dry run; add --write to save it, a backup is made first)\n")
        print(new)
        return 0
    b = pc.backup(mi)
    pc.write_person_text(mi, new)
    print(f"Written. Backup: {b}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

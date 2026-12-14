# TODO

## Now
- [ ] 2026-12-14 With the next 0.6.6 row that touches `setup --undo`: take the launcher's folder (`~/.claude/pit-stop/bin`) out of undo's "left in place (history, not settings)" line, since the lines for the folders setup made already name it with what it holds. One test: a file of the person's in that folder, and the history line does not name the folder. Seen 2026-12-14 in a made home on Linux: a file put there by hand kept the folder, as it should, and step 6 called the folder history.
- [ ] 2026-12-09 Walk the Stop-hook ask followed by a restart (row P95) on a stock machine before 0.6.5's tag: it was seen once, steered, on a machine of ours on 2026-12-09; the stock walk moved there by the owner's order of 2026-12-09, because it needs a test account signed in to Claude Code.
- [x] 2026-12-05 At the rebase onto the 0.6.4 head (after the tag): codon G1.21 is used twice. The head's tests test_G1_21_* (status's Python probe, commit 2ba5fa5) have no G1.21 line in the head's plan, and this branch's plan gives G1.21 to P131 (the hook judges a tail written late, #209). Give the probe's tests and P131 one codon each, the plan's numbers without gaps, before any push of this branch.
- [x] 2026-11-17 `DNA-STRAND-MASTER-PLAN.md` for Pit Stop, written in arrears: vision, terminology, critical invariants, the decisions so far, strands of codons (each naming its file and the test that proves it), gap analysis. A test fails when a script, hook or setting has no codon. Done 2026-11-20 (plan 1.0, `tests/test_strand.py`).
- [ ] 2026-11-10 Check what the keep-list does to real summaries: compare 5 compactions with and without it (does the next turn re-read less? is the next step stated?).
- [ ] 2026-11-10 Run `/pit-stop setup --fleet --apply` on a clean macOS account and record that the launchd timer loads and runs.
- [ ] 2026-11-10 The window could follow each session, not each folder: `/autocompact <tokens>` changes a running session, but check where it saves before fleet mode types it (if it saves for the whole user, it must not be typed per session).
- [ ] 2026-11-10 Sub-task breaks inside one long turn (a commit, a finished to-do list, a passing test run) so the hook can let a compaction through earlier than the ceiling. 29% of one fleet's compactions were mid-task.

## Done
- [x] 2026-11-08 -> 2026-11-10 (0.2.0) Big contexts that never compact and never idle an hour: compact first while the cache is warm, then restart; background jobs asked through the Stop hook, whatever the context size.
- [x] 2026-11-10 Proved live on one real session (a fleet machine, booked through the test schedule): `/compact` typed into a 111K idle session with a warm cache, compacted 39 s later, `/restart` typed on the next run 71 s after the compaction, same session id on 2.1.322, nothing typed after.

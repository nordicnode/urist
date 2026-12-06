# Proof — diary-rejected-text-logging

Track: `track/diary-rejected-text-logging`, base origin/main
`b80f357`. Worktree
`/home/mikey/urist-worktrees/diary-rejected-text-logging`.

## What the change does

`write_ai_entry` used to raise the last validator error alone
(`raise last_exc`), so a rejected diary entry's text existed
only in memory: the `diary_error` detail in journal.db carried
just `diary write failed: <exc>` + traceback. Now the raised
error keeps the validator error as its first line and appends
one line per distinct rejected text — the failing sentence
where the validator can name it, else the entry's first 500
chars (capped, cut named) — so the `diary_error` detail
retains what the model wrote. Observability only: the
validator, the retry prompt, and the retry count are
untouched; no "newly wounded today" feed count was built.

## Scratch setup (real game, real daemon, never the live fort)

- Fort: pristine `gen2-region7-00332-0-00337-04-08`
  (337-04-08, 32 citizens, drink 828, food 59), restored from
  the pristine save into an own DF copy at
  `scratch/diary-rejected-text-logging/df`.
- Scratch DF pid 2243891, Xvfb `:103`, DFHack RPC 5003,
  loaded paused (GUARD 1 OK).
- Scratch daemon HTTP 8798, state dir
  `~/.config/df-agent-harness-scratch-diary-rejected`,
  diary enabled, rule decider, loop resumed.
- Live S2 (DF pid 2132383, daemon 8766) never touched.
  Observed only: the live daemon restarted at 21:58 UTC (new
  pid 2243545, was 2229841) and its port 8766 refused
  connections from 22:00 UTC while the process stayed alive —
  a live-stack anomaly for the coordinator; this track did
  not touch it and does not own the fix. Systemd stack units
  report inactive (manual run).

## BEFORE — base code, same scratch fort

First diary attempts after the loop resumed (~22:01 UTC).
`diary_error` id=97 (full row in
`scratch-journal-diary-errors.txt`):

```text
diary write failed: diary AI entry says food 1 (end) but the feed says food 56
Traceback (most recent call last):
  ...
  File ".../src/dfagent_harness/diary.py", line 4919, in write_ai_entry
    raise last_exc  # type: ignore[misc]
    ^^^^^^^^^^^^^^
  ...
ValueError: diary AI entry says food 1 (end) but the feed says food 56
```

No rejected text anywhere in the detail — the error message
and the traceback only. (id=92 in the same window is a
`diary write skipped: feed too thin or stale` — a skip, not
a rejection, and correctly carries no text.)

## AFTER — this branch, same scratch fort continued

Daemon restarted on the new code (pid 2252106, same state
dir, same DF/fort, loop resumed). The next validation
rejections now carry the rejected text. `diary_error` id=140
(the wound-count class that still GAPs — full rows in
`scratch-journal-diary-errors.txt`):

```text
diary write failed: diary AI entry claims 1 wounded but the feed says 8 of 32 are
Rejected diary entry x3 (diary AI entry claims 1 wounded but the feed says 8 of 32 are) — failing sentence: The wounded list is unchanged from the 16th — Aban Godensat with her nine, Obok Sholididen with five, Zuntîr with four, Bëmbul with three, Tekkud Udilùst with two, and Athel Telingtobul, Tirist Rigòthnóton, and the child Lòr Zanegimsal with one each
Traceback (most recent call last):
  ...
  File ".../src/dfagent_harness/diary.py", line 5038, in write_ai_entry
    raise _rejected_entry_error(last_exc, rejected)
  ...
ValueError: diary AI entry claims 1 wounded but the feed says 8 of 32 are
Rejected diary entry x3 (...) — failing sentence: The wounded list is unchanged from the 16th — ...
```

Three more rejections in the same window prove the other
shapes, not just one lucky sentence:

- id=141 — two DISTINCT rejections retained as two lines:
  a ledger-echo attempt (`Rejected diary entry (diary AI
  entry restates the ledger line ('Drink: 807')...) —
  failing sentence: The drink stands at 807, food at 16,
  and one wild creature died outside the walls, which is
  not our story`) and an idle-count attempt x2 (`Rejected
  diary entry x2 (diary AI entry claims 32 idle but the
  feed says 26 of 32 are) — failing sentence: Twenty-six
  of thirty-two are idle`).
- id=142 — `diary AI entry says food 1 (end) but the feed
  says food 16` + failing sentence (the same drink/food
  sentence as id=141's echo attempt — the model kept
  writing it).
- id=149 — `diary AI entry claims 32 idle but the feed
  says 24 of 32 are` + `failing sentence: Twenty-four of
  thirty-two are idle`.

Also verified live: identical repeats collapse to one line
with a count (`x3`, `x2`); the first line stays the
validator error (so the gap marker's `failure_reason`
still reads it); the traceback now points at
`_rejected_entry_error`, confirming the daemon runs the new
code. A skip in the same window (id=139, feed too thin)
carries no text, as designed — skips are not rejections.

Note the fort ran on through 337-04-24 during the proof
(the daemon's catch-up days): diary.md holds 14 entries
and 7 GAP markers at the end of the AFTER window. The
proof is the `diary_error` detail format, not any one
day's entry.

## End state

After the proof window the scratch daemon was paused and
stopped cleanly (pid 2252106) and Xvfb :103 was stopped by
PID. The scratch DF itself (pid 2243891) had already
aborted with a core dump by cleanup time — the known
"Resetting textures" DF crash, after all proof rows were
captured and the daemon's last status still showed it
reachable; the crash is a game failure mode, not something
this change causes (the change touches only the diary
writer's error text). Ports 5003/8798 are closed. The live
DF (pid 2132383, started 19:50) and everything else on the
machine were left alone — including a second scratch DF
(pid 2261459, :102) that another actor started during the
run; it was not touched.

## Gates

- Offline suite (exact AGENTS.md invocation): **6880 passed,
  2 skipped, 13 deselected, 1506 subtests passed** — local
  b80f357 tree (twice: before and after the /tmp wipe
  reconstruction) and on the remote worktree (223.6 s).
- Ruff: `ruff check` clean on both touched files.
  `ruff format --check` flags both files, but it flags the
  BASE versions identically (pre-existing drift), so no
  whole-file reformat was done.
- Self-review: `SELF-REVIEW.md` in the worktree root.

## Files

- `scratch-journal-diary-errors.txt` — full `diary_error`
  transcript from the scratch journal.db (all rows, both
  phases), captured with the sqlite3 backup API so the live
  file was never opened for write.

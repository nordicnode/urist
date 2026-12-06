# STATE — diary-rejected-text-logging

Branch: `track/diary-rejected-text-logging`
Base: origin/main `b80f357`
Worktree: `/home/mikey/urist-worktrees/diary-rejected-text-logging`
Date: 2026-12-06

## Brief

Log the rejected diary entry text (or the failing sentence,
bounded) in the `diary_error` detail, so a future investigation
can read what the model wrote without rebuilding feeds.
Observability only — do not change what the validator accepts,
and do NOT build a "newly wounded today" feed count.

## Step 1 — confirmed the gap on current main

- `write_ai_entry` (`src/dfagent_harness/diary.py`) kept the
  rejected text in memory only: on the final rejection it raised
  `last_exc` alone. The daemon's per-day except path logs
  `diary write failed: {exc}` + traceback, and the gap marker
  carries only `failure_reason(exc, "write")` (first line of the
  error). The M1 diary route (`routes_journal.py`) returns
  `diary write failed: {exc}`. No retained text exists anywhere
  — the finding's premise holds; nothing already retained was
  found.

## The change (2 files, +243/-1)

- `src/dfagent_harness/diary.py`:
  - `_rejected_excerpt(text, exc)` — (kind, text): "sentence"
    when the validator's error names the failing sentence
    (a quoted fragment of it, or one of its numbers plus a
    shared topical word — a bare number alone is not enough),
    else "excerpt" (first 500 chars, whitespace-collapsed).
    Every retained sentence/excerpt is capped at 500 chars
    (`_REJECTED_TEXT_MAX_CHARS`), with the cut named.
  - `_rejected_entry_error(last_exc, rejected)` — the raised
    error keeps the last validator error as its first line
    (unchanged, so `failure_reason` and every existing message
    check keep working), then one line per distinct rejected
    text; identical repeats collapse to one line with a count
    (`x3`). At most max_attempts lines of ~500 chars each.
  - `write_ai_entry` collects (error, kind, excerpt) per
    rejected attempt and raises the enriched error. The
    validator, the retry prompt, and the retry count are
    untouched. A model failure (`client.chat` raising) carries
    no text and re-raises unchanged.
- `tests/test_diary_feed.py` — 6 new tests in `TestAIWriter`:
  give-up error carries the failing sentence (first line still
  the validator error; `failure_reason` unchanged); excerpt
  fallback for a bland entry; distinct rejections all retained
  (2 lines for [wrong, echo, wrong]); model failure carries no
  rejected text; `_rejected_excerpt` names the wound-count
  sentence (digits in the error, words in the entry); long
  entry capped at 500 chars with the cut named.

## Gates

- Offline suite (exact AGENTS.md invocation):
  **6880 passed, 2 skipped, 13 deselected, 1506 subtests
  passed** — on the local b80f357 tree (twice: before and
  after the /tmp wipe reconstruction) AND on the remote
  worktree (223.6 s).
- Ruff: `ruff check` clean on both touched files, local and
  remote. `ruff format --check` reports both files "would be
  reformatted" — but it says the same for the BASE versions
  (pre-existing format drift in import blocks etc., not in
  this change's regions), so no whole-file reformat was done;
  the diff stays minimal.
- Live proof (scratch, before/after on the same scratch fort):
  DONE — see `proof/diary-rejected-text-logging/PROOF.md`.
  BEFORE (base code): diary_error id=97, food 1 vs 56, error
  only, no text. AFTER (this branch): diary_error id=140
  (wound class, 1 vs 8 of 32) plus id=141/142/149, all
  carrying `Rejected diary entry` lines with failing
  sentences. Full transcript in
  `proof/diary-rejected-text-logging/scratch-journal-diary-errors.txt`.
- Self-review: DONE — `SELF-REVIEW.md` (one nit found and
  fixed during development: overlap computed once, not in
  two branches).

## Scratch run (BEFORE phase, base code)

- Scratch DF copy
  `scratch/diary-rejected-text-logging/df` (144M, data/save
  excluded), pristine save `gen2-region7-00332-0-00337-04-08`
  restored, RPC 5003, Xvfb :103, daemon HTTP 8798, state dir
  `~/.config/df-agent-harness-scratch-diary-rejected`,
  diary enabled, rule decider, loop resumed ~22:01 UTC.
- Scratch DF pid 2243891, loaded 337-04-08, 32 citizens,
  drink 828, food 59, paused (GUARD 1 OK). Scratch daemon pid
  2245938, healthy, df_reachable.
- Live S2 observed, not touched: live DF pid 2132383; live
  daemon restarted at 21:58 (new pid 2243545, was 2229841) and
  its port 8766 REFUSED connections at 22:00–22:01 while the
  process was alive — a live-stack anomaly for the
  coordinator; this track did not touch it and does not own
  the fix. Systemd stack units report inactive (manual run).

## Notes

- A VM service restart mid-run wiped the first local staging
  worktree (/tmp/drt-b80f357) and the local copies of the
  scratch helper scripts. The remote worktree, the scratch
  stack, and the shipped scripts on Mikey's machine were
  unaffected. The change was reconstructed verbatim from the
  edit record (same diff stats: diary.py +121, tests +123)
  into a durable worktree at `~/workspace/drt-b80f357`, and
  the diary tests + ruff re-verified there (316 passed).
  Lesson: stage track work under ~/workspace, never /tmp.

## Follow-ups

- None yet.

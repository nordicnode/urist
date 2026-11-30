# INTEGRATION-DOCS1 — DOCS-1 items 1 + 3 (offline housecleaning)

Branch: `docs1-housecleaning`, from origin/main `9a3f007`.
Worktree: `/home/hatch/workspace/df-agent-harness-worktrees/docs1-housecleaning`.
Offline-only track: no daemon, no live game, no RPC, no live tests. No push.

## Part 1 — INTEGRATION docs moved to docs/integrations/

- `git mv`'d all 26 `INTEGRATION*.md` files from the repo root into
  `docs/integrations/` (dir created). Git detects all 26 as pure renames
  (0 added / 0 deleted lines each); file contents are byte-identical.
- Repointed every in-repo reference to the root-relative form
  `docs/integrations/<file>`, in docs prose, src/tests comments, and the
  systemd unit alike.

### Reference tally (verified by grep, not trusted from the recon)

- docs/*.md: 15 lines found, 14 repointed. The 15th
  (`docs/DIALOGS.md:356`, "the live-proof bar in the INTEGRATION doc")
  names no file — bare prose, not a path — deliberately left alone.
- src/ + tests/: 47 lines, all 47 repointed. This includes the 3 bare
  (no `.md`) `INTEGRATION-R2-13` references in `src/dfagent_harness/actions.py`
  (lines 2105/2119/2127), which became
  `docs/integrations/INTEGRATION-R2-13.md` (with the `§2` suffix kept).
- systemd: 1 line the recon did not list —
  `systemd/urist-fort-watch.service:18` — found by the repo-wide grep
  and repointed. **Final tally: 62 lines repointed** (14 docs + 47 src/tests
  + 1 systemd), not the recon's 62-as-15+47 (the recon's 15th docs line was
  the bare-prose one, and it missed the systemd line; the counts coincide).
- 3 lines had stale location prose after the mechanical repoint and were
  trimmed so the sentences stay true (no other wording touched):
  `docs/DIALOGS.md:287` ("in the worktree root" dropped),
  `src/dfagent_harness/depot_probe.py:19` ("in the repo root" dropped),
  `src/dfagent_harness/stress.py:7` ("(worktree root)" dropped).
- Cross-references among the moved files themselves: NOT repointed, per
  the brief — they are all in the same directory now, so bare names stay
  valid. (Some of their prose still says "worktree-root INTEGRATION.md";
  that is historical wording inside the moved files, left as-is.)
- Verification: repo-wide grep after the move finds zero references to
  the old root location outside `docs/integrations/` except the one
  bare-prose line above. `git diff --cached -M --numstat`: 74 added /
  74 deleted across 33 files — pure 1:1 line replacements, nothing
  added or removed.

## Part 2 — LEADERBOARD dead links + logs/ cleanup

### Committed (24 files, sha256-verified identical to the main checkout)

The 24 files are untracked in the main checkout, so they were copied
into this worktree (read-only copy from
`~/workspace/df-agent-harness/logs/`, checksums matched for all 24)
and committed here:

- `logs/eval-day-S0-r1|r2|r3|r4|r5|r7|r8|r9|r10-20261128-111546.jsonl` +
  matching `.jsonl.manifest.json` (18 files)
- `logs/eval-baseline-noop-S0-20261128-085200.jsonl` + manifest (2)
- `logs/eval-baseline-scripted-S0-20261128-085431.jsonl` + manifest (2)
- `logs/m1-qwen-day1-20261128-172301.jsonl` + manifest (2)

### LEADERBOARD

- Rewrote all 12 manifest lines (20–31) in `docs/LEADERBOARD.md` from
  absolute `/home/hatch/workspace/df-agent-harness/logs/<name>` to
  relative `logs/<name>`. Zero absolute paths remain in the file.
- All 12 relative links resolve to committed files, and all 12 `.jsonl`
  siblings exist alongside their manifests.

### .gitignore

- Added `logs/*.jsonl` and `logs/*.json` AFTER the 24 files were
  committed (no `git add -f` needed). The 30 already-tracked
  `logs/m1-*.jsonl` files stay tracked and are untouched by this
  (verified: 0 modifications under `logs/` in the diff).

### Deleted — NOT performed (see discrepancies below)

- The 8 root-level delete targets (`logs/crash-experiment-*.jsonl` ×4,
  `logs/crash-experiment-complete-*.jsonl` ×3, `logs/brew-complete-*.jsonl` ×1)
  and the `logs/df-crashes/` contents exist ONLY as untracked files in
  the main checkout (`~/workspace/df-agent-harness/logs/`); a git
  worktree does not carry untracked files, so they do not exist in this
  worktree and deleting them would mean working outside the assigned
  worktree. They were verified, not deleted — see § Discrepancies.
- Pre-deletion verification (done, in this worktree = same tracked
  content as the brief's base):
  - Per-basename greps for all 9 basenames (8 root + `m1-20261127-034553`)
    in docs/, src/, scripts/, systemd/, README.md, AGENTS.md: **0 hits each**.
  - `m1-20261127-034553` anywhere else in the main repo (excluding logs/):
    **0 hits**.
  - All 8 root files' mtimes are 2026-11-27 05:16–05:33 UTC — >24 h old,
    no active-run concern.
  - Family grep for `crash-experiment|brew-complete|df-crashes` is NOT
    clean, contrary to the brief: `df-crashes` as a *directory* is
    referenced generically in `scripts/reload_fort.py` (line ~255,
    `crash_dir.mkdir(parents=True, exist_ok=True)`),
    `scripts/fort_watch.py` (~468, same mkdir), and in the moved
    INTEGRATION-LP23-diagnosis / INTEGRATION-VG10 docs — but only as
    the crash-evidence directory mechanism, never any specific file.
    Deleting contents would not break those references (both scripts
    recreate the directory), but see the active-run finding below.

### Left on disk (not committed, not deleted) — in the main checkout

- `logs/eval-day-S0-r6-20261128-111546.jsonl` (no manifest, not
  LEADERBOARD-referenced).
- Other non-LEADERBOARD eval timestamps: `eval-day-S0-r1-20261128-090537`,
  `-092611`, `-100843` (`.jsonl` + manifests present in main checkout).
- `logs/daemon-restart*.log`, `logs/dfhack*.log` (already ignored via `*.log`).

## Gate

- Offline suite, exact AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`
  → **2733 passed, 2 skipped, 13 deselected, 339 subtests passed** (152 s).
- Ruff: `.venv/bin/python -m ruff check src tests` → **All checks passed!**
- (a) every moved file resolves at `docs/integrations/<file>` (26/26),
  no old-root reference remains (see Part 1);
  (b) all 12 LEADERBOARD relative links resolve to committed files;
  (c) deletions: NOT done by this track — see discrepancies;
  (d) `git status` after the `.gitignore` change shows no untracked
  `logs/` files polluting it (only the 24 intended files, committed).

## Pre-push self-review (critic, full diff)

Reviewed `git diff --cached -M` in full before committing:

- Renames: 26/26 detected, 0/0 content lines — no file altered by the move.
- Repoints: 74 added / 74 deleted across 33 files, every file symmetric
  (e.g. traps.py 8/8, survival.py 4/4, LEADERBOARD.md 13/13). Every `-`
  line is an old-root `INTEGRATION…` reference; every `+` line is the
  same line with the `docs/integrations/` prefix (plus the 12
  LEADERBOARD manifest lines, absolute → relative). No line gained or
  lost content beyond the path change and the 3 prose trims above.
- Spot-checked the tricky ones: actions.py bare `INTEGRATION-R2-13 §2`
  → `docs/integrations/INTEGRATION-R2-13.md §2` (correct); survival.py:109
  `INTEGRATION.md)::` → `docs/integrations/INTEGRATION.md)::` (correct);
  systemd comment repointed (correct); LEADERBOARD manifest lines are
  markdown bullets, so their diff lines read `-- …`/`+- …` — that is the
  diff marker plus the bullet, not a double edit (verified by reading
  the raw diff).
- No missed reference: repo-wide grep finds no `INTEGRATION*.md`
  without the `docs/integrations/` prefix outside `docs/integrations/`,
  except the bare-prose DIALOGS.md:356 line (not a path).
- No referenced file deleted: nothing was deleted by this track at all.
- Tracked evidence untouched: 0 modifications under `logs/`; the 30
  tracked `m1-*.jsonl` files are byte-identical to HEAD.
- No findings on the diff itself.

## Discrepancies from the brief (coordinator action needed)

1. **Deletions not performed — worktree boundary.** The 8 root `.jsonl`
   delete targets and `logs/df-crashes/` exist only in the main
   checkout's untracked `logs/`; this worktree never had them. Deleting
   them means touching the main checkout, outside this track's assigned
   worktree. They are verified safe to delete individually (0 references
   each, Nov 27 mtimes) — exact commands for the coordinator, run in
   `~/workspace/df-agent-harness`:
   `rm logs/crash-experiment-*.jsonl logs/crash-experiment-complete-*.jsonl logs/brew-complete-*.jsonl logs/df-crashes/m1-20261127-034553.jsonl`
   (8 root files + the one df-crashes `.jsonl`; the df-crashes directory
   itself must stay — scripts recreate/use it).
2. **df-crashes bulk delete REFUSED — active run writing there.**
   The brief said all df-crashes files are dated 2026-11-27. Wrong:
   the directory holds **617 files, not 604** (88 dated 11-27, 112
   11-28, 263 11-29, 154 11-30), with **16 files modified in the last
   hour** at check time (newest `stderr-20261130-041729.log`, ~3 min
   old) — the live stack is actively preserving crash evidence there
   right now. Bulk-deleting the contents would violate the brief's own
   "skip anything modified in the last hour or belonging to an active
   run" rule and destroy live crash evidence. Do NOT bulk-delete;
   at most delete the single Nov 27 `.jsonl` named in (1).
3. **Recon miss:** the coordinator recon counted 15 docs + 47 src/tests
   references but missed `systemd/urist-fort-watch.service:18`.
   Repointed anyway (final tally 62 lines); the recon's 15th docs line
   was the bare-prose DIALOGS.md:356 line, which is not a path.
4. **Family grep not clean for `df-crashes`:** the brief said the
   family grep was already clean; it is not — the directory path is
   referenced in `scripts/reload_fort.py`, `scripts/fort_watch.py`,
   and two moved INTEGRATION docs (generic directory mechanism only;
   no specific file referenced). No action needed, recorded for accuracy.
5. **df-crashes count:** 617 files (1 `.jsonl`), not 604 as briefed.

# PROOF — VG-12 fort fall during crash backoff

Branch: `track/vg12-backoff-fall` from main `47e39d4`.
Worktree: `~/workspace/df-agent-harness-worktrees/vg12-backoff-fall`.

## Verdict

The 2026-11-30 fix (`2c93a9c`, deployed) closed the original
base-folder case but left a pointer-folder variant of the same
blind spot, introduced by the live-save pointer (2026-12-11):

- Crash 1 restores the base folder; restart/recovery fails;
  pending crash enters the 1800 s backoff with the restored
  `world.sav` stat recorded.
- The daemon quicksave moves `live-save.json` to a dated
  backup folder (live shape read 2026-12-14:
  `{"save": "gen2-region6-01050-0-01052-10-20", "source":
  "daemon-quicksave-existing", ...}`); the supervisor then
  loads THAT folder.
- The fort falls again. The pointer folder is
  `world.dat`-only, but the base folder is still the
  untouched restored copy, so `_base_is_restored_copy` is
  True and Branch A returned None inside the backoff — the
  new fall was invisible until the backoff elapsed. Worse,
  after the backoff Branch A won over Branch B: a
  restart-only retry that repoints the supervisor at the
  older base restore, never counting or restoring the fresh
  fall.

Both halves reproduced offline first (new tests failed on
`47e39d4`: inside backoff `detect_crash` → None; after
backoff → `restored_already` rewind), then fixed generally.

## Fix

`scripts/fort_watch.py::detect_crash`: fresh-crash evidence
(death evidence — unit `failed` or DF sustained-absent —
plus the loaded/pointer folder `world.dat`-only or missing)
is computed before Branch A, and Branch A (backoff
suppression AND the restart-only retry) only applies when
there is no fresh evidence. Fresh evidence is evaluated by
Branch B on its own terms at any backoff age. Same-crash
suppression, backoff duration, H7 escalation, N=3 guard,
signature and deliberate-stop distinction unchanged: a
same-crash retry has a loadable restored base and no fresh
evidence, so it still waits out the backoff (existing tests
unchanged and green).

Tests (`tests/test_fort_watch.py::TestDetectCrashBackoffVG12`,
fixtures grounded in live shapes: pointer JSON written via
`save_pointer.write_pointer` with source `daemon-quicksave`,
dated-backup folder name, `world.dat`-only fall signature):

- `test_pointer_fall_inside_backoff_is_detected`
- `test_pointer_fall_after_backoff_is_not_a_base_rewind`

File: 131 passed, 42 subtests.

## Live proof (scratch, VM only)

Rig: `proof/vg12-backoff-fall/rig.py`, log `rig-log.txt`.
Scratch stack :98 / RPC 5001, DF dir main-checkout
`scratch/m2-embark/df`, no daemon, save tree from
saves-clean (`region2-00125-04-12` + dated backups
`-00125-07-01`/`-00129-07-03`). Real `fort_watch.poll_once`
against real save folders; only systemd injected
(`unit_state`/`restarter` — no scratch units exist, and
installing any would touch the live stack). Main fort
:99/5000/8766 untouched (all three units still active
after).

1. Fall 1 (real): loaded base paused, citizens 7, quicksave,
   all citizens killed (`blood_count=0`, scratch staging),
   unpaused → citizens 0 → `textviewer` dismissed →
   `export_region` dismissed → DF clean game-over exit.
2. Poll 1 (unit failed, restarter fails): restored base from
   `region2-00125-04-12-00129-07-03`, restart failed,
   resurrections=1, pending crash recorded with restored
   stat, backoff started.
3. Suppression leg: immediate re-poll, no retry, count
   unchanged.
4. Pointer moved to the dated backup (daemon-quicksave
   shape); DF relaunched, loaded that folder (citizens 7),
   fall 2 for real (same kill/unpause/dismiss/exit flow).
   Base restored-copy stat verified byte-identical
   (untouched).
5. At 84 s into the 1800 s backoff: OLD code
   (`git show HEAD:scripts/fort_watch.py`) `detect_crash` on
   this exact state → **None** (the blind spot, live).
6. New code `poll_once` at the same moment: fresh crash
   detected now — new signature
   `crash:region2-00125-04-12-00129-07-03:...:221715`,
   H7 crash-loop escalation journaled (`fort_crash_loop`;
   second distinct crash inside 30 min, so no second
   restore — that is H7 working as designed), pending
   cleared, handled signature advanced.

Honest staging disclosure: a scratch `load-save` + fall +
unload leaves `world.sav` in the loaded folder (DF loads via
a `current/` copy; observed live in this rig, both falls).
Live falls leave the base `world.dat`-only (VG-10 incident
2026-11-29 and every crash-path resurrection since — the
live daemon quicksave cycle produces that signature). The
rig therefore stages the exact live-observed on-disk shape
after each real fall by renaming `world.sav` → `world.dat`,
logged as STAGED in `rig-log.txt`. The falls, game-over flow,
restore, backoff, pointer move and watcher polls are all
real; the dat_only file shape and systemd are the staged/
injected parts. An organic fall during a live backoff has
still never been observed; VG-12 is closable on the
scratch-rig bar the register named ("opportunistic or
scratch watcher rig"), not on an organic instance.

Side finding (not fixed here, coordinator's call): the live
`urist-fort-watch` unit still pins `--save
gen2-region7-00332-01-15` while the pointer lineage is
`gen2-region6-*` and no region7 folders exist in the live
save dir — `newest_intact_backup` searches the ctx.save
lineage, so a live crash restore would find no backup.
Flagged for the coordinator / backup-stem track; live stack
not touched by this track.

## Suite / ruff

- Offline suite (exact AGENTS.md invocation): **9165
  passed, 2 skipped, 13 deselected, 1973 subtests** (438 s).
  (One docstring line edited after the suite started;
  `tests/test_fort_watch.py` re-run after: 131 passed.)
- Ruff clean: `scripts/fort_watch.py`,
  `tests/test_fort_watch.py`, `proof/vg12-backoff-fall/rig.py`.

## Pre-push self-review

Re-read full diff as critic. Untrusted inputs: pointer file
(parsed/validated by `save_pointer.read_pointer` inside
`effective_save`; malformed pointer logs and falls back to
base, unchanged), journal rows (unchanged), unit state
(non-str → None, unchanged). Error paths: fresh evidence
with an already-handled signature → Branch B returns None
and the stale pending retry does not fire — correct, the
pending restore is superseded and retrying it would rewind;
fresh evidence with the pending signature itself → Branch B
backoff check still suppresses inside 1800 s. No duplicated
blocks (Branch B evidence computation hoisted, not copied);
stale docstring/comment updated. No new endpoints. One
finding fixed during review: `effective_save` is only called
under death evidence, so a malformed pointer does not log
every poll. Residual: none known in detect_crash; the
live-unit lineage mismatch above is config, not this code.

## Teardown

Stack recorded `~/workspace/df-agent-harness/scratch/vg12-backoff-fall/stack.json`
(DF pids 34497/34673, Xvfb 34485, :98/5001/8770).
`teardown_scratch.py teardown` rc=0, "stack
'vg12-backoff-fall' is DOWN (all pids gone, ports free)";
`check` rc=0. Coordinator merge gate:
`.venv/bin/python scripts/teardown_scratch.py check --stack
~/workspace/df-agent-harness/scratch/vg12-backoff-fall/stack.json`.

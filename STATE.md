# STATE.md — year-run-save-strategy track

Track: `track/year-run-save-strategy`, base `origin/main` (`b51d0ae` at
start of work; branch had no unique commits, so it was reset to
`origin/main` rather than rebased).
Worktree: `/home/mikey/urist-worktrees/year-run-save-strategy`.
Scratch stack (own, never shared): display `:111`, DFHack RPC `5011`,
daemon HTTP `8797`, DF copy
`/home/mikey/urist/scratch/year-run-save-strategy/df`, state dir
`/home/mikey/urist/scratch/year-run-save-strategy/state`.
STACK COLLISION (2026-12-06 ~11:12 PT): the brief assigned
`:110` / `5010` / `8796`, but the `hal-diary-writer` track took
exactly that triple first (its DF pid 2964653 on 5010, daemon
pid 2967153 on 8796, X :110, started ~11:11 PT) — discovered
when bringup refused with "port 8796 busy". Their stack was
left untouched; this track moved to :111 / 5011 / 8797 (verified
free: no listeners, no X111 socket). Coordinator: the brief's
stack assignment needs re-issuing or the other track's needs
recording — two tracks were given the same triple.
State dir is NOT `/tmp`: /tmp is wiped by VM service restarts, and the
brief's own note says to use a dir under `/home/mikey` on his machine.
Pristine save `region2-00125-04-01` from `saves-clean`.
The year-tier-scoping stack (:105 / 5005 / 8790) was still up when this
track started — left alone, never touched.

## The gap

SCOPE.md §5 item 2: a 336-day year run is a ~15 h serial job and the
driver only quicksaves on clean exit; a DF crash loses everything
since the last save.

The daemon ALREADY has a periodic quicksave
(`Daemon._quicksave_if_due`, `config.quicksave_interval` default
1800 s) — but it only fires at the end of a planner tick, and planner
ticks do not run while the daemon loop is paused, which is exactly
how a driver run holds it. So during a year run the daemon's
periodic path never fires. That is the gap this track closes, and it
decides the layer:

## Layer decision: driver schedules, daemon saves

- The DRIVER owns the schedule (a `--quicksave-every-days` flag,
  checked at the top of each decision tick after the fresh
  snapshot, so every branch — model, noop, model-failure — is
  covered uniformly). The driver already owns the run loop and
  the tick boundary where the game is paused; a daemon-side timer
  thread would fight `rpc_lock` and the driver's snapshot reads.
- The DAEMON still performs the save: the driver POSTs
  `/v1/control/quicksave` exactly as the exit path already does.
  No new save mechanism, no new endpoint. The daemon's
  `_quicksave_if_due` keeps doing its disk verification
  (world.sav mtime + dated backup + VG-44 tripwire) and journals
  the outcome.
- The DRIVER independently verifies each quicksave on disk +
  journal.db (`src/dfagent_harness/quicksave_verify.py`, new) and
  logs a `quicksave` record with the verdict. The status field is
  never the verdict: the pilot proved it lies (200 / `done` /
  error None while journal.db held `QUICKSAVE FAILED: save dir
  unknown` and no save landed).
- One small daemon addition, so the driver can name the save dir
  without guessing: `status()` gains `"save_dir"` (the daemon's
  own last-known live save dir, `_vg36c_save_dir`, refreshed by
  every quicksave resolve). Fallback is the daemon-written
  `state-dir/fort-identity.json`. If neither answers, the
  quicksave is logged `unverified` — never a guessed dir
  (VG-36e: a guessed bare `region2` once made failure rows carry
  a stale save's mtime).
- `df_dir` is read back from `state-dir/config.json` — the same
  file bringup.py writes. The pilot's root cause was
  `"df_dir": ""` defaulting to a nonexistent worktree path; the
  bringup writes the scratch DF copy explicitly, and the driver
  refuses to verify against a missing/empty one.

## The interval: 7 game days (8400 ticks), `--quicksave-every-days`

Default 7.0; `0` disables mid-run quicksaves (exit quicksave
unaffected). Grounded in the pilot's measured numbers
(SCOPE.md §3), not the stale 97 s/day estimate:

- Pilot pace: ~153 s per covered game day → 7 days ≈ 18 min wall
  between saves.
- Quicksave cost: 9.7 s on the pilot's 7-citizen scratch fort;
  ~97–104 s on mature S2 (28 MB world.sav). So one save costs
  1–9% of the 18-min interval on wall clock.
- Crash exposure at 7 days: at most 7 game days ≈ 18 min wall +
  ~15 model calls to redo.
- 1 day would cost up to ~100 s per ~153 s of play on a mature
  fort (up to ~40% overhead) for little gain; 30 days risks
  ~76 min wall + ~66 model calls lost. 7 days is the sweet spot,
  and it matches the daemon's own 1800 s wall interval in spirit
  (~12 game days at pilot pace) while being stated in game time,
  which is what a crash actually loses.
- Pace decays as the fort grows, so the wall cost of a save also
  grows; the interval is in game days precisely so the exposure
  stays bounded in game time regardless of decay. Re-measure at
  day ~100 per SCOPE.md §3.

## Verification verdicts (quicksave_verify.py)

`wait_for_save_signal` polls the DISK (world.sav mtime, dated
backup set) every 5 s up to 180 s (daemon poll 150 s + grace) —
and, since the live-found fix, also the journal: a terminal
journal row (`quicksave_skipped`, `quicksave_blocked`, or a
`QUICKSAVE` `daemon_error`) since the request ends the wait at
once instead of burning the whole timeout (a same-date skip
took 180.1 s before the fix, 5.0 s after, same verdict);
`verify_quicksave` then classifies from the after-snapshot +
journal.db rows since the request:

- `ok` — new dated backup appeared AND world.sav advanced.
- `ok_sav_only` — world.sav advanced, no new backup (dated
  backups off or same-date tripwire handled elsewhere); the base
  dir still holds the current state, so reload recovers, but the
  row is loud and names the missing backup.
- `skipped_already_saved` — daemon journaled `quicksave_skipped`
  "dated backup already exists" and that backup exists on disk
  with a world.sav: the existing backup IS the restore point,
  nothing was lost. Not a failure.
- `failed` — neither signal within the poll; the journal rows
  name the cause (dialog, unpause, save dir unknown, ...).
- `failed_overwrite` — a pre-existing dated backup's world.sav
  mtime changed (VG-44 tripwire): the restore point for that
  date is lost. Loudest verdict.
- `unverified` — save dir or df_dir could not be resolved, or
  the disk/journal could not be read. Never a guessed verdict.

A failed/unverified quicksave is logged loudly in the run log
and printed, but never ends the run: ending the run on a save
failure would itself orphan progress. The run log is the signal
for the run review.

## Crash recovery

`reload_fort.py` resolves a region to its NEWEST dated backup —
the quicksave's dated backup is what recovery loads. Proof:
short driver run with a short interval, SIGKILL DF by pid after
cwd check (DF ignores SIGTERM), reload from the newest dated
backup, show the fort resumes from the last quicksave with tick
loss bounded by the interval. Numbers in
`proof/year-run-save-strategy/PROOF.md`.

## Scope respected

- Save strategy only. No `--resume` / log-merge (separate track),
  no events-journal work (closed by `600b955`), no scorer or
  `year_validity` change, no `run_end` reason change.
- Scratch LLM ticks on Free Pi only (`deepseek-v4.1-flash-1017`);
  live S2 daemon (8766) and the FreeInference key untouched.
- No live deploy, no live config flip, no cron creation.
- No UI keystrokes for game actions; dig-now never used (no
  digging in this track at all).

## Proof plan

1. Bring up the :111/5011/8797 stack
   (`proof/year-run-save-strategy/bringup.py`), pristine save,
   preflight-verified. (Brief said :110/5010/8796 — taken by
   `hal-diary-writer`; see collision note above.)
2. Short driver runs (Free Pi, `--quicksave-every-days 0.25`
   for the proof so saves fire before a 5-failure run death):
   mid-run quicksaves fire on schedule, each verified on disk
   + journal, numbers in the run logs.
3. Kill DF mid-run (SIGKILL by pid, cwd-checked), reload from
   the newest dated backup, record tick at kill vs tick at
   reload; loss analysis in PROOF.md.
4. Offline suite (exact AGENTS.md invocation) green, ruff clean,
   SELF-REVIEW.md gate logged, then push (no merge — coordinator
   gates).

## Results (2026-12-06, done — see PROOF.md for the numbers)

- Bringup 11:15 PT: `:111` / 5011 / 8797, DF 2971383, daemon
  2971764, tick 101323, date 125-04-01, drink 38, 7 citizens.
- Runs 3–6 (Free Pi `deepseek-v4.1-flash-1017`): 5 periodic
  `ok` saves (5.0–5.1 s each), 2 periodic
  `skipped_already_saved`, 3 exit `ok` saves. Every verdict
  from disk + journal, never the status field.
- Crash recovery, kill 1: kill tick 114371 → reload tick
  114221, loss 150 ticks (inside the 300-tick proof
  interval). Caveat: bare `resolve_save(SAVE)` loaded the
  live folder, not the dated backup — the base name itself
  matches the date regex. `recover_scratch.py` now takes an
  explicit dated folder.
- Crash recovery, kill 2: kill tick 115959 → explicit dated
  backup `-04-13` → tick 115305, loss 654 ticks. Exceeds the
  300-tick proof interval because the tick-5 save skipped
  (same-date guard) and the restore point stayed at tick 4's
  save — the interval bounds attempts, not loss; at the 7-day
  production interval the skip cannot fire (successive saves
  are always on different dates).
- Fix found live: a same-date skip burned the whole 180 s
  disk poll (run 5 tick 6: 180.1 s). `wait_for_save_signal`
  now ends at once on a terminal journal row; live A/B —
  run 6 tick 5 skip took 5.0 s for the identical verdict.
  4 new offline tests; suite 7162 passed (was 7158).
- Each quicksave's unpause window advances the fort ~600
  ticks (~0.5 day). One action wait can jump the clock
  thousands of ticks, over a due point and the run end
  (run 4: +5538); the exit save covers the end.
- Daemon reconnected on its own after both reloads (transient
  503 ~1 min, then healthy); no daemon restart. Run 5's
  driver survived kill 1 and kept deciding.
- Free Pi hourly-ceiling 429s killed runs 1–2 and run 6
  (5 failures, rc 2, no exit quicksave — correct).
- Final stack state ~12:47 PT: DF up (reloaded from `-04-13`,
  tick 115305, 125-04-13, paused, 7 citizens, drink 42),
  daemon 8797 up, no driver running. Left up, state intact;
  stop with `bringup.py --stop` if wanted. Live S2,
  year-tier-scoping (`:105`/5005/8790), and hal-diary-writer
  (`:110`/5010/8796) untouched.
- Suite (exact AGENTS.md invocation): **7217 passed, 2
  skipped, 13 deselected, 1574 subtests, 243.83 s** (post-
  rebase onto `47f33b5`; 7162 pre-rebase). Ruff clean on all
  9 track files. SELF-REVIEW.md done. Rebased onto
  `origin/main` `47f33b5` (conflicts in `m1_driver.py`
  resolved: resume-story's `if resume_state is None`
  run_start guard and `--days` default None kept, quicksave
  flag/field/init merged in; a resumed run saves at once on
  its first tick since the due tick is already past).
  Ready to push; coordinator merges.

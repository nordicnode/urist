# PROOF — stuck-brew-jobs

Track: `track/stuck-brew-jobs`, repo `nordicnode/urist`.
Design: `proof/stuck-brew-jobs/STATE.md` §2 (three layers).
Driver: `proof/stuck-brew-jobs/prove_brew.py` (`leg`, `probe`, `cap` modes).
Raw numbers: `proof/stuck-brew-jobs/prove_brew_results.json`.
Journals: scratch `leg_base-state/`, `leg_worktree-state/`,
`leg_base_0215-state/`, `leg_worktree_0215-state/`, `probe-state/`
under `/home/mikey/urist/scratch/stuck-brew-jobs/`
(the scratch stack is torn down after the proof; the journals are
not committed — the results JSON + this file are the record).

## Setup (all legs)

- Scratch triple re-verified free before every leg: Xvfb `:110`,
  RPC 5010, HTTP 8796. Live daemon/fort (`:99` / 5000 / 8766) and
  the crash-cluster soak stack (`:107` / 5012 / 8795) never touched.
- Scratch DF: copy of `/home/mikey/urist/scratch/m2-embark/df`,
  `dfhack-config/remote-server.json` port 5010.
- Still #25: subtype `Still`, rect (110–112, 94–96, z65), stage 3.
  Both legs on a backup load the IDENTICAL save (the driver
  re-copies the backup to `s2copy-brew` and restarts DF per leg).
- Auto-suppress is monkeypatched to a no-op in the leg driver:
  the proof is about verdicts, and a suspension at the 4800-tick
  threshold would stop the tail brews completing.
- Base code is `git archive 1fa8c3e src scripts` (0 `queue_wait`
  mentions in base `suspended_job.py`); fix code is the worktree.

## Performance finding (2026-12-06)

A full `observe.collect` takes ~43 s on this fort (units 12.79 s,
stocks 13.3 s, jobs 1.98 s, buildings 0.29 s, status 0.12 s — the
Lua helpers run on the game thread and freeze the sim), while the
clean sim rate is ~108.5 FPS (`observe.measure_fps`, 30 s sample).
The legs collect only `("status", "jobs", "units", "buildings",
"stocks")` (~28 s) with a 30 s sleep between samples (~3240 ticks
running per interval). The first leg attempt (5 s interval) ran at
~3 ticks/s because the game was frozen ~90% of the time.

## Pair 1 — backup 338-03-07 (the sick fort)

Pinned save `gen2-region7-00332-0-00338-03-07` (Dec 6 15:46 PT).
At load: 37 citizens, tick 74514, date 338-03-07. **Only 1 brewer:**
Ustuth Olonrosat (9322). Aban Godensat (12520) is absent from the
citizen list (cause not established — recorded as absent, not
asserted dead). Stocks at load: 7 brewable stacks, 37 empty
barrels, drink 618. Layer C cap for this fort is therefore 2 held
brews (1 brewer × 2), not 4.

### BEFORE (base code) — bug reproduced

Queued 6 brews at still #25, jobs 16832–16837, at tick 74538.

- All 6 diagnosed at tick 81162, 6624 ticks pending, as
  `job_stuck` / "most likely unreachable (no path)"; re-reported
  at tick 87775, 13237 ticks pending (the re-report's cause did
  not change — the journal shows no intervening row for the
  brews; most likely a transient jobs-list flicker dropped the
  tracking, so the next sighting reported as new. Recorded as
  observed, not explained).
- Journal `leg_base-state/journal.db`: **42 `job_stuck` rows, 0
  `job_queue_wait` rows.** 12 of the 42 are the brews (6 × 2).
- The brews never started and never completed: Ustuth was
  idle/starving between needs (at probe: hunger 58180, thirst
  27844, sleepiness 65248; job Drink2 id 17531; 20 of 32 citizens
  idle). Brewable stacks fell **7 → 2** during the leg with zero
  brews started — plants eaten raw by starving dwarves and/or
  rotted while waiting (the batch-2 material-loss mechanism, live).
- The same false shape also fired on a GatherPlants flood (jobs
  16607–16624+, 16812–16824+ at tick 77844, 3306 ticks pending,
  three idle herbalists) and PlantSeeds 16892.
- The game froze mid-leg (tick stuck ~87775–89716; the game was
  paused=True when probed — most likely a death-announcement
  auto-pause). The driver had no resume logic yet, so the
  completion phase never ran. The driver now has tick-freeze
  detection (frozen tick while running → log + `set_paused(False)`,
  counting resumes); the AFTER leg recorded 0 frozen samples.

### AFTER (fix code) — false verdict gone, queue_wait not observed

Queued the same 6 brews at still #25, jobs 16832–16837, at tick
74514. Leg ran 84,419 ticks (final tick 158950), 0 frozen samples,
0 resumes.

- **Zero `not_taken` rows for the brews.** The 4 brews that
  survived to diagnosis (16834–16837) were diagnosed at tick
  91113, 16582 ticks pending, as `job_stuck` / `unknown`:
  "none of the known causes matched. The path to the job was
  probed reachable, so no-path is ruled out." The daemon probed
  live and the path was reachable — the false no-path verdict is
  gone.
- The same probed-reachable `unknown` shape fired live for the
  GatherPlants flood at tick 77835 (jobs 16607–16624+, 16812–
  16824+) and PlantSeeds 16894, MakeCrafts 16831.
- **0 `job_queue_wait` rows.** Ustuth never worked a brew with
  good plants during any sample, so no sibling was ever observed
  in progress. Per-sample, the tail brews returned no diagnosis
  at all while he was busy with needs (the busy-holder branch:
  "every holder is busy — waiting in the queue, not stuck").
- **0 brews completed.** Jobs 16832/16833 left the jobs list
  between tick 87797 and 91113 (no cancel announcement in the
  reports window — fate unattributable, not guessed); job 16834
  was diagnosed at 91113 then left between 91113 and 92797,
  matching the 91935 cancel announcement "Ustuth Olonrosat,
  Miner cancels Brew drink from plant: Needs unrotten …" (rot —
  the batch-2 mechanism, live again). Brewable stacks
  **7 → 0** by tick 115975; drink 617 → 548. The remaining 3
  brews (16835–16837) were still queued at the leg's end.
- Journal `leg_worktree-state/journal.db`: 42 `job_stuck` rows, 0
  `job_queue_wait` rows (same total as BEFORE — the background
  flood dominates both; the brew rows are what changed: 12
  `not_taken` → 4 `unknown`).

### Why pair 1 cannot show queue_wait

On this backup the plants are effectively all rotten/unusable:
in three probe runs Ustuth (idle at queue time) claimed-and-
cancelled every queued brew within ~2700 ticks of running, and
no brew ever started. `queue_wait` needs a sibling brew IN
PROGRESS at a sample — impossible when no brew can start. That
is a fort-state fact, not a code failure. Pair 2 (below) was
the healthy-fort re-run meant to show it — and it hit the same
wall: the 1-brew experiment proved the 02-15 plants are rotten
too (Aban cancelled brew 15943 at tick 50735, "Needs
unrotten …"). See pair 2's conclusion.

## Pair 2 — backup 338-02-15 (the healthy fort)

Pinned save `gen2-region7-00332-0-00338-02-15`, 20 game-days
earlier (`PROVE_SAVE` env; results keys gain `_0215`, state dirs
`leg_base_0215-state/` / `leg_worktree_0215-state/`).
At load: **63 citizens**, date 338-02-15, tick ~50730.
**Both brewers present:** Aban Godensat (12520, idle) + Ustuth
Olonrosat (9322, hunting vermin). Stocks at load: 6 brewable
stacks, 31 empty barrels, drink 662. Layer C cap here is 4 held
brews (2 brewers × 2).

### BEFORE (base code)

Queued 6 brews at still #25, jobs 15943–15948, at tick 50714.
Leg ran 75,991 ticks (final tick 126721), 0 frozen samples.

- **Zero diagnoses of any kind for the brews.** Journal
  `leg_base_0215-state/journal.db`: 1 `job_stuck` row total (the
  pre-existing suspended PlantSeeds 15536), 0 `job_queue_wait`.
  `job_ids_diagnosed` is empty. The base code never fired its
  false `not_taken` here — the brewers were never caught idle
  at a sample while a brew was listed and past the gate.
- The 6 brews left the jobs list (none listed at tick 130025).
  Their fate was unattributable from announcements at the time
  — see the 1-brew experiment below, which later proved the
  mechanism: claim-and-cancel for rotten plants.
- Stocks during the leg: brewable stacks 6 → 12 → 0 (plants
  gathered, then consumed/rotted), drink 662 → 481.

### AFTER (fix code)

Queued the same 6 brews, jobs 15943–15948, at tick 50714. Leg
ran 74,154 ticks (final tick 124885), 0 frozen samples.

- **Zero diagnoses of any kind for the brews.** Journal
  `leg_worktree_0215-state/journal.db`: 1 `job_stuck` row
  (PlantSeeds 15536), 0 `job_queue_wait`. `job_ids_diagnosed`
  is empty. No `not_taken` rows for the brews (nothing to
  misdiagnose — see below).
- The 6 brews left the jobs list between tick 57341 and 60647
  with no verdict at any sample — same shape as BEFORE.

### The 1-brew experiment (why pair 2 shows no verdicts)

After both 02-15 legs, a single brew was queued on a fresh
load of the 02-15 backup (`probe_one_brew.py`, fix code):
Aban Godensat was idle, claimed brew 15943, and cancelled it
at tick 50735 — announcement: **"Aban Godensat, Brewer
cancels Brew drink from plant: Needs unrotten …"**. By the
first poll (tick 53015) both brewers were idle and the brew
was gone.

**The brewable plants are rotten on the 02-15 backup too.**
A queued brew is claimed-and-cancelled on contact, so no brew
is ever IN PROGRESS at a sample — and `queue_wait` needs a
sibling in progress. That is why both 02-15 legs show zero
verdicts: the jobs vanish (claim-cancel) before any sample
can diagnose them, and the brewers' idle moments fall after
the queue is already gone. The same rot is what killed the
03-07 brews (91935 cancel). The morning live fort (15:12 PT)
had working brews, but its plants have since rotted in the
backups, and the live fort itself must not be touched.

**Conclusion: `queue_wait` is NOT proven live.** It is proven
by the unit tests (`TestDiagnoseQueueWait`, live-grounded
fixtures: still #25, brewers Aban/Ustuth, jobs 14106/14107)
and the daemon tests (`StuckJobReachabilityTests`: queue_wait
journals as `job_queue_wait`), but no live leg observed a
sibling brew in progress, because no brew can start on either
available backup. A live `queue_wait` needs a fort with fresh
brewable plants — a future attempt on a fresh fort, not more
legs on these backups.

## Probe leg (fix code, backup 338-03-07)

Mechanism-level, direct `probe_site.lua` calls:

- Still #25's footprint (110–112, 94–96, z65) from Ustuth
  [6, 90, 66]: **reachable=True**.
- A 1×1 footprint at a solid tile — (60, 80, 65), class `soil`,
  found via `digging.column_classes_at` scanning near the fort at
  z=65 — from the same origin: **reachable=False**.

Daemon-level (`Daemon._stuck_job_reachability` on queued probe
brews): **not obtained on this backup — three attempts, all
failed on fort state, not on code:**

1. First run: the game loads PAUSED and the driver never
   unpaused it — the brews never aged past the 2400-tick gate,
   so `probe_candidates` returned nothing (empty sets). Driver
   bug, fixed (unpause + retry loop for an idle-holder window).
2. Second run (2 brews): both brews were gone by the first
   attempt (~86 s after queueing) — Ustuth, idle at queue time,
   claimed-and-cancelled them (rotten plants) before the first
   sample. No cancel announcements in the reports window (the
   death-spiral announcement spam scrolls it).
3. Third run (6 brews): all 6 gone by the first attempt (~76 s
   after queueing) for the same reason.

The daemon-reachability substance is instead proven live by the
AFTER leg's journal: the brew rows at tick 91113 and the
GatherPlants rows at tick 77835 carry the text "The path to the
job was probed reachable" — that text is only emitted when
`_stuck_job_reachability` returned the job in `reachable`.
The design's walled-off-still construction was NOT attempted —
the mechanism-level live probe (reachable still + unreachable
solid tile) plus the daemon journaling unit test
(`test_probed_unreachable_journals_true_not_taken`) is the
composition; this deviation is recorded, not hidden.

## Cap legs (fix code vs base, backup 338-03-07)

`planner.decide()` on the real collected S2 state with
`drink_units` forced to 2 **in memory only** (game never written).

- **Base: total 7 brews** — 5 at still #25 + 2 at still #40.
  (1 brewer, no cap: affordable ~7 from plants/barrels/stacks.)
- **Fix: total 2 brews** — 2 at still #25, none at #40.
  (1 brewer × 2 = the cap; the second still gets nothing
  because the cap is fort-wide held brews, not per-workshop.)

Layer C proven live on the real state: 7 → 2, exactly the
designed cap.

## Offline suite + lint

Exact AGENTS.md invocation, 2026-12-06 (second run):
**7340 passed, 2 skipped, 13 deselected, 1617 subtests passed
in 260.70 s.** First run was 7339 passed, 1 failed (the
`test_assembler.py` gather-flood test, fixed by updating its
expected cause to `unknown`). Touched files total: 982 passed.
`ruff check` clean on all 7 touched files
(`suspended_job.py`, `daemon.py`, `planner.py`,
`test_suspended_job.py`, `test_daemon.py`, `test_planner.py`,
`test_assembler.py`). `ruff format --check` is NOT enforced
repo-wide (pre-existing files fail it); check-only.

## Driver bugs found and fixed during the proof

1. **`_save_results` TypeError** (BEFORE leg): `json.dumps` died
   on a tuple key — `run_leg`'s `key` (`f"leg_{code}"`) was
   shadowed by the seen-events dedup tuple
   (`key = (e["kind"], e["tick"], e["detail"])` at line 355), so
   the leg stored itself under a stringified event tuple. Fixed
   by renaming to `evkey`; the BEFORE entry was reconstructed
   from the journal by hand (marked `source` in the JSON) and
   the AFTER entry re-keyed to `leg_worktree`. The defensive
   `_jsonable` normalizer did NOT catch this — it stringifies
   the bad key instead of failing — so the real fix is the
   rename, and the normalizer stays only as a backstop.
2. **Shared state dir across runs**: the first two base runs
   shared `leg_base-state`, so its journal mixes both runs' rows.
   Fixed: clean state dir per run (`shutil.rmtree` first).
3. **No freeze-resume**: the BEFORE leg's game auto-paused
   mid-leg and the driver collected a frozen state. Fixed:
   tick-freeze detection + resume (AFTER leg: 0 frozen samples).
4. **Probe leg never unpaused**: the game loads paused; the
   first probe run's daemon check returned empty sets for brews
   that had never aged. Fixed (unpause + retry loop).
5. **Strict all-6 `diag_done` burns the full timeout**: a brew
   worked from the start never appears in a verdict row, so
   `diag_done` (all 6 diagnosed) never fires and the leg runs to
   its outer bound after the queue drained. Fixed: early exit
   when the queue is gone and ≥1 verdict was recorded
   (`done=True`, `diag_done` stays strict and honest).

## Teardown verification

`scripts/teardown_scratch.py teardown --stack
/home/mikey/urist/scratch/stuck-brew-jobs/stack.json`,
2026-12-06 ~18:55 PT. One wrinkle: the recorded df pid was
the `dfhack` launcher (3921645), not the game — the script
refused ("not a Dwarf_Fortress process"). Corrected the stack
file to the actual game pid 3921656 (cwd verified as the
scratch df dir, child of the launcher), then teardown:
DF 3921656 SIGKILLed, Xvfb 3783162 SIGTERM/exited, `check`
gate confirms the stack is DOWN. Verified after: ports
5010/8796 free, no X110 socket, scratch PIDs gone. Live fort
(5000/8766) and crash-cluster soak stack (5012/8795) still
listening — untouched.

# M1 day live proof — the owed re-mark run (negative)

Date: 2026-12-06 (scratch run 02:15–02:31 UTC).
Track: `track/m1-day-live-proof`, worktree
`/home/mikey/urist-worktrees/m1-day-live-proof`, base `47a7ae7`
(the `b5daaa0` tree plus the catalog-pin correction).
Status: **the run is real; the loop-detector re-mark proof is a negative.**
No production code changed. The side findings below are recorded, not fixed.

## What the board asked for

Finish line, M1 day: "M1 merged 7f61a7e; live proof pending a re-mark
(detector verified live on the real S2 journal; if the model never
re-marks, record the negative honestly)."

The detector is `assembler.detect_loop_patterns` (merged `7f61a7e`):
it groups `designate_*` decisions by x/y footprint, and at **3**
successful repeats (latest within the 20 most recent decisions) it
renders a loop line in the History section. The owed proof is a live
M1 day where the model re-marks enough for that line to render.

## Setup (real scratch copy, never the live fort)

- Fort: pristine copy of `gen2-region7-00332-0-00337-04-08`
  (337-04-08, **32 citizens, drink 828, food 59**), loaded with
  `load-save` on the scratch DF at `scratch/snapshot-affordance-layer/df`,
  Xvfb `:102`, DFHack RPC **5002**, game paused after the load.
- Daemon: this worktree's code, HTTP **8787**, state dir
  `/tmp/m1-day-state`, token auth, planner loop paused, display `:102`.
- Driver: this worktree's `scripts/m1_driver.py`, live model
  **deepseek-v4.1-flash-1017 via Free Pi** (real call: 25,807 prompt
  tokens / 3,949 completion on the first tick), `--days 1 --window 150`,
  `--daemon-url http://127.0.0.1:8787 --state-dir /tmp/m1-day-state`.
- The live S2 daemon/fort (8766/5000) were never touched.

## First attempt — refused by poller lock starvation, not by the game

The first driver start (run_start 02:15:53) logged
`preflight_refused` at 02:17:06:

```
"pause flag unreadable: timed out", "game not paused (paused=None)"
```

The scratch daemon's poller was on its default 10 s paused cycle; a
full collect (~37 s) holds `rpc_lock`, and the driver's fresh
`/v1/pause` read could not get the lock inside its timeout. This is
the poller-lock starvation already implied by the farm finding, not
a game-state failure. The retry parked the poller
(`fast_interval`/`paused_interval`/`slow_interval`/`planner_interval`
= 86400) and restarted the daemon. The retry's pre-flight passed:
`preflight_fresh {"drink": 828, "citizens": 32}`.

## The run

- `run_start` 02:19:21; `start_tick` **109713**, `end_tick`
  **110913** (one day), date 337-04-08.
- Tick 1 (model call 61.5 s, 25,807 prompt tokens): 6 actions —
  `designate_dig` on `[92,93,64]` ok; `manager_order_create`
  PrepareMeal x8 ok; `set_farm_crop` x3 (one failed: BERRIES_PRICKLE
  wrong biome for bldg_3; two succeeded on bldg_8 and bldg_14); a
  `task:gather` failed honestly (all two shrubs dead).
- Tick 2 (model call 63.4 s): 5 actions — the **same**
  `designate_dig` on `[92,93,64]` ok (the second re-mark);
  `queue_job` make_craft x3 ok; `build_workshop` timed out (120 s);
  `queue_job` brew x2 **failed** (route said "have 0" while the
  snapshot said 3 affordable — side finding 3); `queue_job`
  weave_cloth x3 ok.
- `clock_advance` tick 2: `tick_before 109773`, `tick_after 119964`,
  1.803 s unpaused at 120.9 tick/s. The game ran to **337-04-16**,
  well past the day end (side finding 2). The daemon's `pause_guard`
  re-paused it at 02:28:30.
- Tick 3 snapshot at 119964: SURVIVAL block reports edible food
  CRITICAL (2u); the snapshot is the run-end snapshot.
- `run_end`: **"day complete"**, tick 119964, end_tick 110913,
  **10 actions, 0 idle ticks**. End wealth 50,807. End stocks:
  **drink 812, food 26, stone 0**.
- The end diary POST was rejected 503: `diary AI entry claims 8
  wounds but the feed says 31` (side finding 4).
- Driver exit: game verified paused; quicksave requested.
  Driver process exited; game remains paused.

## The re-mark result — negative

The model repeated the exact same `designate_dig` on `[92,93,64]`
**twice** (ticks 1 and 2) — one short of the detector's threshold of
3. The run ended before a third designation:
`run_end` fired at the tick-3 snapshot because the clock had passed
the day end. **No loop-pattern line rendered in any snapshot**
(grep of the run log for the loop wording: no hits). Per the board,
the negative is recorded honestly: the detector's live intervention
is not proven on this run.

The M1 day itself completed (the driver's day-complete path); the
day window was overshot to 337-04-16 and the end state is food-tight
(edible 1u raw, 26 total; drink 812). This proof does not claim a
brimful one-day run or a raised drink.

## Side findings (recorded, not fixed; out of this track's scope)

1. **M1 pre-flight pause read starves behind the daemon poller.**
   Default 10 s paused poller + ~37 s full collect holds `rpc_lock`;
   the driver's `/v1/pause` timeout expires. Parking the poller fixed
   it. The poller-unpause race is already row 307; this is the read
   side of the same lock-contention class.
2. **Clock moved during the build wait — CORRECTED 2026-12-06.**
   The 10,191-tick move was not the driver's 1.8 s advance: the
   120 s `build_workshop` (Clothiers bldg_43) wait unpauses the
   fort in bursts and ran it from 109773 to **119746**. The
   `clock_advance` record was then misleading (tick_before 109773
   + advanced 218 -> tick_after 119964); the server's fresh
   pre-unpause tick was 119746. The fix is the driver's
   stale-plan guard (see the brew-false-block proof): after a
   long action the driver re-reads the clock and skips the rest
   of the tick's plan when it moved, and `_advance_clock` logs
   the server's `tick_before`.
3. **Brew `queue_job` "false block" on this state — CORRECTED
   2026-12-06: it was not a false block.** The refusal was
   truthful at action time: the build wait had run the fort to
   337-04-16 (tick 119746+), where the tick-3 snapshot reads 0
   brewable; the brew action at 02:28:50 was after the daemon
   re-paused that changed state. On the pristine 337-04-08 state
   the same route accepts `queue_job brew x2` (jobs 13284/13285;
   need 3 vs 6 stacks/8 plants/4 barrels, 1 held). The real
   defect was the stale action plan, fixed by the driver guard —
   see proof/brew-false-block/PROOF.md.
4. **Diary wound-count mismatch rejects the M1 end diary.** The
   model entry claimed 8 wounds; the feed says 31; the validator
   returns 503, so no diary entry was written for the run.
5. **`build_workshop` timeout.** The action timed out at 120 s in
   tick 2; the model's later actions continued. Not the M1 target;
   recorded for the queued timeout class.

## Gate

- No production code changed. The offline suite and ruff are run on
  this worktree in the same change (see the commit message/HANDOVER
  row for the counts).
- Self-review: proof/HANDOVER only; no untrusted-input path changed;
  no endpoint added; no catalog change.
- The run log is local at
  `/home/mikey/urist-worktrees/m1-day-live-proof/logs/m1-20261206-021921.jsonl`
  (gitignored, as all M1 logs); the first refused attempt is
  `logs/m1-20261206-021520.jsonl`; the daemon log is
  `/tmp/m1-day-daemon.log`; end stocks are the `/v1/stocks` body
  quoted above. The live S2 fort/daemon were untouched; only the
  scratch `:102`/5002/8787 were used.

# Brew "false block" on 337-04-08 — REFUTED; the real defect was a stale plan

Date: 2026-12-06. Track: `track/brew-false-block`, worktree
`/home/mikey/urist-worktrees/brew-false-block`, base `f022559`
(main after the M1 day proof). Scratch only; the live S2 daemon/fort
were not touched.

## The claim under test

The M1 day run's side finding 3: on the pristine 337-04-08 state the
model's tick-2 `POST /v1/actions/queue_job {brew x2, bldg_40}` was
refused with `material shortage — need 3 in total (1 brewable plant
stack each), have 0` while the tick-2 snapshot said 6 brewable stacks
/ 8 plants / 4 empty barrels (3 more brews possible). That looked like
a remaining false block in the brew fail-fast.

## Reproduction on the pristine state — the gate is sound

Scratch copy of `gen2-region7-00332-0-00337-04-08` (32 citizens,
drink 828, food 59), loaded paused at tick 109713 (337-04-08);
daemon from this worktree on HTTP 8787 / RPC 5002 / display `:102`,
planner loop paused, poller parked.

- Fresh snapshot (`/v1/snapshot?fresh=1`, 59.9 s): `Stocks: ... brewable
  plants 6 stacks (8 plants; 1 stack = 1 brew) ... 4 empty barrels
  (enough for 3 more brews ...; 1 already queued or in progress)`;
  `Queued at workshops: Still bldg_25: brew x1`.
- `POST /v1/actions/queue_job {"building_id": 40, "job": "brew",
  "count": 2}` → **200, ok:true**, "queued brew x2 on building #40
  (jobs [13284, 13285])", 21.9 s.
- True arithmetic: held 1, ask 2 → need 3; have 6 stacks, 8 plants,
  4 barrels → **passes**. No false block.

## The M1 refusal was truthful — the fort had run 8 days

The M1 run's `build_workshop` was `Clothiers bldg_43`; the action
timed out after 120 s (action_error at 02:27:52) with the clothier
still under construction at tick 119964. Its wait unpauses the fort
in bursts, so the fort ran from tick 109773 to **119746** during the
wait. The M1 scratch daemon's own journal proves the state at the
brew action:

- 02:28:30 `pause_guard`: "loop paused but game was running;
  re-paused" — at tick 119746, the same event batch as the newcomers
  (units 15054–15075) arriving at 119746.
- The brew action ran at 02:28:50, **after** that re-pause, against
  337-04-16. The tick-3 snapshot (119964) reads `brewable plants 0
  stacks (0 plants ...)` and drink 812.
- So `have 0` was the truth for the action-time state; the model's
  plan was made against the 02:24:26 snapshot at tick 109773.

The M1 run's `clock_advance` record was also misleading (driver
`tick_before` 109773 + `advanced` 218 → `tick_after` 119964); the
server's fresh pre-unpause tick was 119746, so the record mixed a
pre-action tick with a post-action delta.

## The real defect and the fix

The driver executed the rest of a tick's actions after a long action
had itself advanced the clock. Fix in `scripts/m1_driver.py`:

- `STALE_ACTION_S = 45.0` — a single action that ran this long may
  have unpaused the game (build/task waits do; routine queue/section
  actions take 10–30 s on a mature fort, a wait 60 s+).
- `clock_moved(decision_tick, fresh)` — the guard's predicate,
  fail-open: an unreadable tick (missing/None/str/bool/0) never
  reports a move.
- The action loop times each action; after a long one it fetches
  `/v1/snapshot?fresh=1`, and when the tick has moved it logs
  `stale_tick` (decision tick, moved tick, elapsed, skipped names)
  plus one `action_skipped` per remaining action, and breaks out
  before running them. The next tick re-snapshots.
- `_advance_clock` now logs the server's `tick_before` (the response
  carries it), so the record is consistent.

## Live before/after — same reloaded pristine state

Both arms reload the pristine 337-04-08 save (fresh scratch DF, same
daemon 8787/RPC 5002) and run the driver's first tick with the same
scripted model reply: a real `task:brew` (long unpausing action)
followed by the stale `queue_job brew x2` on bldg_40. The driver,
game, daemon and routes are real; only the model reply is scripted.

**Arm A — pre-fix driver (main `f022559`), log `/tmp/brewblock-armA.jsonl`:**
the `task:brew` request timed out client-side at 120 s; the stale
`queue_job brew x2` then **executed**: "queued brew x2 on building
#40 (jobs [13300, 13301])". `clock_advance` logged tick_before 109713,
advanced 103, tick_after 113122 (inconsistent record).

**Arm B — fixed driver (this worktree), log `/tmp/brewblock-armB.jsonl`:**
the same `task:brew` completed ok in 119.9 s; the guard logged
`stale_tick {"decision_tick": 109713, "moved_tick": 113058, "after":
"task:brew", "elapsed_s": 119.9, "skipped": ["queue_job"]}` and one
`action_skipped` for the brew; **no queue_job action record exists**.
`clock_advance` logged tick_before 113058, advanced 42, tick_after
113100 — consistent.

That is the defect reproduced and closed on the same state: the stale
brew was real in arm A, and the fixed driver refuses to run it in
arm B.

## Tests and gate

- `tests/test_m1_driver_helpers.py`: 72 passed (new
  `TestClockMoved`: moved/backward tick, same tick, and the
  fail-open table for None/str/bool/zero/missing/non-dict ticks).
- Offline suite (AGENTS invocation) and ruff on this worktree: see
  the commit/HANDOVER row (no catalog change; no production daemon
  code changed).
- Scratch teardown: scratch DF, Xvfb `:102`, daemon 8787 stopped;
  the live S2 daemon/fort untouched.

## Limits

- Arm A's `task:brew` exceeded the driver's 120 s HTTP timeout, so it
  logged action_error while the daemon completed the task; that is
  itself part of why the stale plan is dangerous, and the guard runs
  after both success and error paths.
- The model reply is scripted to reproduce the M1 action order; the
  M1 run itself is the unscripted evidence for the same order.
- The scratch copy is `337-04-08`; the M1 action-time state was
  `337-04-16` (the overshoot), so arm A/B use the same start state
  and let the real action create the move, rather than a synthetic
  tick change.

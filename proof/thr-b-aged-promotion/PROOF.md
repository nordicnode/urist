# thr-b-aged-promotion — THR-B bar 2 proof

Branch `track/thr-b-aged-promotion` off origin/main `b259ada`.
VM only; live fort untouched. Scratch stack :163 / RPC 5063 /
recorded HTTP 8863 (no daemon; proof drives `Planner.tick`
directly), own DF copy under
`scratch/thr-b-aged-promotion/df`, save `brew-warn-base`
(live-save copy from the barrel-throughput scratch). Stack
file: `~/workspace/df-agent-harness/scratch/thr-b-aged-promotion/stack.json`.
Log: `~/workspace/df-agent-harness/scratch/thr-b-aged-promotion/live-proof.log`.
Drivers: `bringup.py`, `live_proof.py` in this dir.

## Root cause

Aging saturates: 5 game ticks per effective-priority step,
floored at 1, and one planner tick advances thousands of game
ticks — every once-deferred decision reads effective P1. The
R2-5 sort key (effective, static, domain) then always favours
a FRESH P1 over an aged P4 (static 1 < 4), and the
non-survival budget is one slot. A fresh P1 stream therefore
starves the aged row forever: live `needs:craft` P4 deferred
at ages 3215 -> 13712 -> 26544 (cheap-closures), promotion
into execution never observed. No age could ever win, because
the floor erases age from the key.

## Fix

`_decision_sort_key` gains tiers (`planner.py`):

- Tier 0: survival (threat/needs P1/P2), existing
  (effective, static, domain) order — P1 threat first, aging
  never promotes non-survival work ahead of survival.
- Tier 1: starved non-survival rows deferred at least
  `STARVED_AGE_TICKS` = 10,000 game ticks (~8 game days),
  oldest first — a stream of newly-starved higher-priority
  rows queues behind an older starved row, so every starved
  decision eventually executes.
- Tier 2: everything else, existing R2-5 order (aged
  appoints still beat aged production below the threshold;
  equal starved ages fall back to static priority).

Budgets unchanged (survival 2 / other 1). Journal detail
shape unchanged.

## Live scratch proof

Real `Planner.tick` model path on the scratch fort
(1050-12-18, tick 423751170, paused): stub model decider
returns live-shape decisions (needs:craft P4 `queue_job
make_craft` on idle Craftsdwarfs #10; fresh P1 production
`queue_job make_barrel` on Carpenters #3; threat P1
`set_civilian_alert` Shelter/Shelter Alert); safety net
merges, sort/budgets/act/journal are production code.
Disclosed staging: the deferral age is seeded in
`_deferred_first_seen` to the two ages the live journal
showed (3215, 13712) instead of advancing the scratch game
~10k ticks between legs — ages are Planner state, reset on
daemon restart.

- Leg 1, age 3215 (below threshold): `production:fresh-1`
  executed (barrel job 1437); `needs:craft` deferred,
  journal detail `{age_ticks: 3215, effective_priority: 1,
  budget: other}` — pre-fix behaviour preserved below the
  threshold.
- Leg 2, age 13712 (starved) + threat P1: executed order
  `threat:shelter_alert`, then `needs:craft` (MakeCrafts job
  1438 at Craftsdwarfs #10, verified in re-collect);
  `production:fresh-2` deferred. Safety-net `drink:barrels`
  P1 needs failed between them (its own failure, survival
  budget; threat still first, craft still took the
  non-survival slot). Alert verified in game:
  `civ_alert_idx=2`, Shelter Alert burrows [0]. Paused at end.
- `PROOF-OK thr-b aged promotion`, exit 0. (First run of the
  driver hit a verification-key bug — jobs carry `pos`, not
  `building_id` — with the same leg results; fixed and
  re-run clean after a runtime restart wiped the first
  scratch stack, check rc=0 on the dead stack.)

## Tests

`tests/test_throughput_step_b.py::StarvedPromotionTests`
(7 tests, live shapes/ages): below-threshold fresh P1 wins;
starved craft beats fresh P1; threat P1 first over starved;
survival P2 ahead of starved; starved queue oldest-first
(equal ages -> static, R2-5 preserved); tick composition
(threat executed, craft executed, fresh deferred); fresh
stream bounded by threshold. Targeted throughput files:
60 passed. Full offline suite + ruff: see SELF-REVIEW.md.

## Teardown

Scratch torn down verified: DF pid 2780 SIGKILLed, Xvfb pid
2682 SIGTERM exited, `teardown` rc=0 "stack
'thr-b-aged-promotion' is DOWN (all pids gone, ports free)",
`check` rc=0.

## Limits

- Ages still reset on daemon restart (pre-existing; journal
  deferred rows are the durable record). A restart loop
  shorter than ~10k game ticks of deferral could still
  starve a row — unchanged from before, bounded per run.
- Blocked/backoff rows don't spend the slot; a starved row
  that keeps failing is failure handling's problem, not
  aging's.
- Live-fort (post-deploy) observation of a starved row
  executing is the coordinator's deploy verification; bar 2's
  mechanism is proven on scratch with live shapes/ages.

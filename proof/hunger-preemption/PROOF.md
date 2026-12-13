# Hunger/thirst preemption of long jobs — proof

Verdict: **bar met on scratch; coordinator gates merge/deploy.**
Branch `track/hunger-preemption` off origin/main `de058dc`.
Scratch only: Xvfb :98 / DFHack RPC 5001 / daemon HTTP 8770,
DF dir main checkout `scratch/m2-embark/df`, save fresh copy of
`saves-clean/region2-00125-04-01-clean` as `hunger-clean`,
daemon from this worktree, rule decider, survival budget 2 /
other 0. Main fort never touched (read-only journal query for
decisions 698/699 only).

## Root causes

1. **Detach never happened for non-workshop jobs.** Live
   decisions 698/699: Kûbuk hunger 39041 mid-GatherPlants #586,
   Doren hunger 38735 mid-GatherPlants #585; model-improvised
   suspends ok=0 "flag set but worker still on it", detail
   `worker_removed` set. Same shape rule decisions 509-511,
   544-546. `dfhack.job.removeWorker(job, cooldown)` per the
   shipped Lua API doc "Removes the worker from the specified
   workshop job" — second argument is a cooldown, not an index.
   Repro paused on scratch (Mestthos 5412, GatherPlants #89,
   hunger staged 39041): shipped `suspend_job` ok=False, flag
   set, worker 5412 still attached; direct probe
   `removeWorker(job,0)` returned **false**, UNIT_WORKER ref and
   `unit.job.current_job` unchanged. Erasing the UNIT_WORKER
   general_ref + clearing `current_job` detached cleanly: job
   stayed listed suspended worker=nil, dwarf chained gathers
   (#88/#91/#92/#93), Eat at hunger ~41k (41299→144), and
   `resume_job` re-dispatched #89 ok. StoreItemInStockpile is
   building-linked, so removeWorker worked there (VG-35
   attempt 5) and masked the general case; earlier ok=1 gather
   suspends had no worker ref at the before-read.
2. **No thirst boundary rule; Drink does not preempt.** Scratch:
   thirst staged 26000 on GatherPlants #101, worked to
   completion (thirst 26001→26935), Drink2 only at the
   boundary, drank to 162, resumed gathering. Idle drink line
   ~20000 (clean-base Drink2 at thirst 19978-20436). The V15
   "drank at thirst ~26k" was a boundary drink.
3. **Ladder never took over in model mode.** Eat-suspend
   credited the "food" family; after the failed suspends the
   model cooked/gathered (decisions 700/701), each landed food
   step reset the ladder counter. Only the top escalation
   candidate was tracked, so a supply candidate masked the
   boundary need; two-tick patience at live cadence (~2400
   game ticks between decisions 697/698) is ~4800 hunger.

## Fix

- `act_job_suspend.lua`: try `removeWorker` (workshop route),
  then unlink UNIT_WORKER ref(s) + clear each ref unit's
  `current_job`; result carries `detach` + `worker_after`.
  Python verification (worker must be gone) unchanged; detail
  carries both fields.
- `survival.drink_boundary_actions` (rule 1e4): thirst mirror
  of eat — suspend ≥30000 with drink in stock, re-suspend
  chain links, resume all <5000; shared `_needs_boundary_actions`
  core, eat reason text byte-identical. Planner: drink resume
  map + journal rebuild + prune + outcome routing; each
  boundary rule skips units another rule suspended.
- Ladder: boundary families "eat"/"thirst" distinct from
  supply "food"/"drink" (supply work no longer credits them,
  boundary steps don't credit supply, `family_addressed`
  tightened); boundary candidates tracked ahead of supply;
  first-unaddressed-tick fire (exact-target model suspend
  still holds the count, judged by landing; landed family
  carried in the exact-target tuple).
- Catalog + docs/PLANNER.md updated (incl. stale Haul*/restart
  claims in the eat section).

## Live proof (fixed code, daemon rule loop)

Staging disclosed: counters set via Lua (hunger 39041 = live
decision 698; thirst 31000; other counters reset low), gather
designated through shipped action, everything else shipped
planner/actions.

Eat arm (journal ids, first scratch): suspend #100 ok=1
(id 20, tick 112640, detach unlink, worker_after null), chain
re-suspend #103 ok=1 (id 30, tick 113891), Eat #116 hunger
40564→27, resumes #100/#103 ok=1 (ids 37/38, tick 115111).

Drink arm (same scratch): suspend #106 ok=1 (id 46, tick
115229, unlink), Drink2 thirst 31151→303; VM restart wiped
the stack before its resume tick. Re-run on fresh scratch:
suspend #90 ok=1 (id 11, tick 101475, unlink), Drink2 thirst
30690→650, resume deferred one tick by survival budget cap,
then resume #90 ok=1 (id 34, tick 104043). Edited multi-ref
Lua re-verified after: shipped suspend #89 ok detach unlink,
resume ok, paused.

## Tests / suite / ruff

15 new tests `tests/test_hunger_preemption.py` (live-grounded
fixtures: 39041/#586, thirst 26935/31000, decisions 700/701
family shape, ladder first-tick injection through Planner.tick
with a cooking model); 2 pre-existing family tests updated to
the new contract with rationale; FakeGame mirrors
detach/worker_after. Full offline suite (exact AGENTS
invocation): 8774 passed, 2 skipped, 13 deselected, 1948 subtests passed (384.90s). Ruff clean (src/ tests/
proof/hunger-preemption/).

## Teardown

First stack (Xvfb 52410 / DF 52437 / daemon 53209→60117 after
restart) wiped by a VM/service restart mid-proof — all
processes gone, ports free, main stack also down (coordinator
recovery, untouched). Note: the weekly scratch prune timer
deleted the `hunger-clean` save dir at 05:00 UTC mid-track,
which tripped the daemon's fort-ended latch; dir restored,
daemon restarted, stack re-recorded. Second stack (Xvfb 3072 /
DF 3557 / daemon 5534): `teardown_scratch.py teardown` rc=0,
`check` rc=0, all PIDs gone, ports 5001/8770 free, :98 socket
gone. Stack file:
`~/workspace/df-agent-harness/scratch/hunger-preemption/stack.json`.

Files: bringup.py, common.py, probe_state.py, repro_suspend.py,
watch_unit.py, thirst_test.py, proof_live.py, PROOF.md,
SELF-REVIEW.md.

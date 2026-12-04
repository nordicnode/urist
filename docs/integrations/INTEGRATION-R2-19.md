# INTEGRATION-R2-19.md — the clothing chain (track branch)

This file names what the r2-19-clothing track adds and what is
still open. Unlike a pure-logic track, this one wires itself in:
the planner rules, daemon tasks, server route, assembler section,
and attention kinds are part of the track. The coordinator merges
and owns the live proof on S2.

## What the track adds

- `src/dfagent_harness/clothing.py` — `citizen_coverage()`,
  `compute_clothing()`, `clothing_snapshot_lines()`. Pure logic
  over the observe state dicts. Floor = population +
  population//5 per slot; need = shortfall + X/XX replacements;
  on-hand = IN_PLAY totals minus worn. Unknown, never 0, when a
  read is missing (no `clothing` key, no cloth/thread read).
- `src/dfagent_harness/lua/stocks.lua` — `leather_units`,
  `dye_units`, `quern_units`, `millstone_units` headlines and
  `garments{upper_clothes, upper_armor, lower, footwear, hand,
  head}` (ARMOR split by `armorlevel`).
- `src/dfagent_harness/lua/units.lua` — per-citizen `clothing`
  array (Worn-mode entries only: type, subtype, `wear`).
- `src/dfagent_harness/lua/probe_material.lua` — returns the
  MOST NUMEROUS accessible material, not the first hit (the
  first hit is IN_PLAY order and landed on ash, 2 logs, while
  53 pecan sat in stock — the planner's loom builds cancelled
  with "Needs ashen item").
- `src/dfagent_harness/actions.py` — WORKSHOP_CATALOG + loom,
  clothier, tanner, leatherworks, dyer, farmers, quern,
  millstone (quern/millstone materials are the furniture items
  QUERN/MILLSTONE, not raw stone/wood); JOB_SPECS + weave_cloth,
  make_shoes/shirt/trousers/gloves/helm, construct_quern,
  construct_millstone, construct_mechanisms (LIVE job-type ids
  — the runtime-enums fixture agrees since its 2026-12-04
  re-derivation; it used to be +1 vs live); build_workshop
  skips the mat-NONE fail-fast for quern/millstone (their mat
  reads −1 until the furniture item is installed).
- `src/dfagent_harness/materials.py` — WORKSHOP_MATERIALS +
  JOB_MATERIALS for the same kinds/jobs (quern/millstone builds
  need the furniture item; the millstone build also needs 1
  mechanism in stock).
- `src/dfagent_harness/assembler.py` — `_clothing()` section,
  priority 65, cut to first line.
- `src/dfagent_harness/attention.py` — `naked_dwarf` (P1),
  `barefoot_dwarf` (P2), `tattered_clothing` (P2),
  `empty_cloth_stock` (P2, only when cloth AND thread are both
  known-zero).
- `src/dfagent_harness/briefings.py` — `clothing` briefing.
- `src/dfagent_harness/planner.py` — §4c rules: loom/clothier
  builds, weave, make shoes/shirt/trousers (footwear first),
  WEAVER/CLOTHESMAKER labor wants, one-build-per-tick gate.
- `src/dfagent_harness/daemon.py` — TASK_DEFS + the six garment
  tasks and construct_quern/millstone/mechanisms, RECIPE_DEFS +
  `make_shoes_from_thread` (weave → make shoes); the need→subtype
  map + `mechanic`.
- `src/dfagent_harness/catalog.py` — task notes for the new tasks.
- `src/dfagent_harness/server/routes_observe.py` + `handler.py`
  — `GET /v1/clothing` (fresh paused collect + compute_clothing,
  503s on failure/unavailable).
- `src/dfagent_harness/suspended_job.py` — labor/workshop/material
  rows for the nine new jobs.
- `src/dfagent_harness/postcondition.py` — `_QUEUE_JOB_MATERIALS`
  rows + `_check_task_*` for the nine new tasks (furniture check
  factory for the construct jobs; mechanisms are TRAPPARTS).
- `src/dfagent_harness/decision_llm.py` — CATALOG_MAX_CHARS
  38800 → 41000 (the driver catalog grew by 10 tasks: 7 clothing
  + 3 milling-furniture; 39,672 chars measured).
- `tests/test_clothing.py` — 44 offline tests (compute/coverage/
  floor/bottleneck, malformed-input table, assembler, attention,
  planner, milling furniture). `tests/test_clothing_live.py` — 4
  live tests (coverage read, weave queue shape, make-shoes pair,
  construct-job queue shapes) against the scratch fort on
  DFH_TEST_PORT=5002.
- `docs/CLOTHING.md` §6 re-verified 2026-12-04, §18 Q1 (garment
  job shape) and Q5 (TAN_A_HIDE index 22) answered;
  `docs/OBSERVE.md`, `docs/ACTIONS.md`, `docs/PLANNER.md`
  updated for the new reads, jobs, and rules.

## Where it is already wired

- Planner `decide()` → §4c (production domain). Daemon
  `run_task` → TASK_DEFS/RECIPE_DEFS. Server → `/v1/clothing`.
  Assembler → clothing section in the per-tick snapshot.
  Attention → the four kinds above, with the clothing briefing.

## What is still open (not in this track)

- **Dyer build.** Places stage 0, mat-NONE, job unclaimed with
  materials in stock; root cause unknown; a `linkIntoWorld`
  probe likely crashed the scratch fort. No dyer, no dyeing.
- **MillPlants.** Job queued with a PLANT job_item (mat −1/−1)
  fetched a non-millable plant and vanished with no dye. No
  JOB_SPEC until the job_item names the millable plant.
- **ProcessPlants / SpinThread / ShearCreature / Tan.** No
  JOB_SPECS, no live proof. Tan has no countable stock (raw
  hides are CORPSEPIECE); shearing/butchering need animals and
  a UI-only slaughter.
- **Reachability-aware thread.** Stocks count the 270 cavern
  silk thread no dwarf can reach; the planner queues weave jobs
  the game cancels. Needs a reachability-aware count.
- **Labor floors.** No WEAVER/CLOTHESMAKER/TANNER/DYER/
  SHEARER/SPINNER/MILLER floors in LABOR.md; the planner has no
  MILLER rule (the mill test enabled it by hand).
- **stock_drink live proof.** The recipe framework is proved by
  make_shoes_from_thread, but stock_drink's own end-to-end live
  proof is still open (first attempt failed on a race).

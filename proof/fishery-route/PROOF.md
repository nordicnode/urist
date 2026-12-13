# Fishery / fishing food route — live proof (2026-12-12)

Branch `track/fishery-route` off main `6f08847`. Scratch stack
`:126` / RPC 5025 / HTTP 8817, recorded in
`scratch/fishery-route/stack.json` (daemon 72674 after a restart
for the route leg, DF 57703, Xvfb 52825). Live fort read-only,
never touched. A VM restart during the final suite run killed
every process including the scratch stack and the live stack;
teardown verification below is against that state.

## What existed vs what was built

Existed: FISH / CLEAN_FISH labors, a fishing zone kind, FISH /
FISH_RAW stock counting, the outcome ladder naming `fish` — with
the planner's fish route returning "no fishery workshop kind or
fishing action in the harness — missing route". No fishery
workshop kind, no prepare job, no water/fish observation, no
planner rule.

Built:

- `lua/probe_fishing.lua` + `fishing.py` (normalize + viability):
  revealed surface water classified by tiletype material
  (POOL→pool, RIVER/BROOK→river, OCEAN→ocean, else pool), dry
  standable shore at the water's z or z+1, and a local surface
  VERMIN_FISH population whose BIOME_<kind> flags match the
  water kind. All three or the route is honestly unavailable,
  with the missing piece named.
- Planner rule 2b4 (`fishing.fish_decisions`): next missing link
  only — queue prepare_raw_fish for raw fish at a built fishery,
  build the fishery, enable FISH, enable CLEAN_FISH (cleaner ≠
  fisher when possible), held log naming the blocker at food
  critical. Water chain gated on food warn/critical; raw-fish
  cleaning fires at any food level (live finding below).
- `build_workshop` kind `fishery` (subtype Fishery,
  workshop_types[14] in the live fixture), `queue_job` job
  `prepare_raw_fish` (PrepareRawFish 106, skill PROCESSFISH),
  materials/postcondition rows, catalog text.
- Outcome escalation fish route now builds the same next step
  (or returns the viability reason); `classify` covers fishery
  build / prepare queue / FISH+CLEAN_FISH enables, metric
  eat_now, window 7200 ticks.
- Daemon `_derive_fishing`: probed only when food ≤ warn or raw
  fish present, cached 600 s (probe measured ~16 s under
  live-fort contention), failure clears + journals.
- `GET /v1/fishing` (docs/FISHING.md §13.2, moved from NOT_BUILT
  to WIRED in test_documented_routes).
- Survival escalation candidates/families for `food:fishery`,
  `food:fish-prepare`, `food:fish-labor:<id>`,
  `food:fish-clean-labor:<id>` (held logs excluded).

## Live legs

### 1. Embark fort water is fishless — viability refuses

Scratch copy of the live embark save
`gen2-region6-01050-01-15` (1050-04-10, 7 citizens). Probe at
(96, 96, 55) r60: `water_tiles 52, shore_tiles 66, kinds
["pool"], nearest_shore [84, 70, 54], species []` → not viable,
"no local fish population for pool water". The game agrees:
Zulban Esmuluzol (10128, FISH labor) held a Fish job at
(67, 112, 54) and the announcement log reads "There is nothing
to catch in the central swamps."; FISH_RAW stayed 0. Local
surface fish populations there are river/lake species
(FISH_PERCH 7680, FISH_SHAD 7482, MUSSEL 6920 in embark
regions) — they do not make pool water fishable. Clean-base
region2 is likewise pool-only with no species (water 2,
species []).

### 2. Fishable scratch: catch → fishery → prepared → eat_now rises

Scratch copy of scenario S2 embark `gen2-region7-00332-01-15`
(332-01-15, 7 citizens, eat_now 0). Probe at (95, 97, 65) r70:
`water_tiles 414, shore_tiles 294, kinds ["pool"], species
[POND_TURTLE quantity 2017]` → viable. Driven through the
harness API (`proof_run.py`: collect → decide(fishing=probe,
verified placement sites) → actions.act → advance):

- Wagon deconstructed via `deconstruct_building` (embark
  supplies locked in the wagon: build first failed honestly
  with "no accessible material for a fishery workshop (needs
  BOULDER, WOOD)"); eat_now 0 → 45, and the embark FISH holder
  caught raw turtles meanwhile (raw 0 → 3, POND_TURTLE
  population 2017 → 2015).
- Live finding: at eat_now 45 the warn-gated rule proposed
  nothing and the raw fish would rot — raw-fish steps now fire
  at any food level (regression test pinned).
- Round 1: `build_workshop {kind: fishery, pos: [94, 97, 65]}`
  ok — "fishery workshop #1 built at [95, 98, 65]
  (construction_stage 3)".
- Round 2 (tick 25991 → 30698): raw 3 → 1, prepared 15 → 18
  (game auto-queued PrepareRawFish beside the new fishery;
  CLEAN_FISH holder worked it), eat_now 45 → 48.

### 3. Direct job + labor legs (`proof_legs.py`)

- `labor_toggle FISH` on Udib Kinrigòth (13521): ok, "labor
  FISH enabled".
- `queue_job prepare_raw_fish x1` on fishery #1: ok, jobs [12];
  after advance prepared 18 → 19, eat_now 48 → 49. The bare
  job shape (no job_items) lands and completes.

### 4. Route leg

Scratch daemon restarted on the new code, loop paused:
`GET /v1/fishing?cx=95&cy=97&cz=65&radius=70` → 200 with the
probe payload, `"viable": true`, species POND_TURTLE 2015;
`?bogus=1` → 400.

Not live-proved: daemon-loop tick deriving fishing on its own
(loop paused; `_derive_fishing` gate/cache/failure are
unit-tested and decide()/route legs are the same code paths),
river/ocean water kinds (no river embark save on hand; pool
proven, kind matching unit-tested with live population
values), cavern fishing (explicitly not claimed — probe scans
surface z only).

## Tests

- `tests/test_fishing.py` 29 tests: live embark payload
  not-viable, malformed probe table, chain order (build →
  labors → prepare), cleaner≠fisher, insane holder, raw-fish
  peacetime cleaning, fixture-pinned job/workshop ids, outcome
  classify, survival keys/families, offline /v1/fishing
  handler, daemon derive gate/cache/failure.
- Focused: planner+outcome+animal 558 passed; catalog+lp13
  191 passed; documented-routes+fishing 25 passed.
- Full offline suite (exact AGENTS.md invocation): first run
  8709 passed, 9 failed (catalog cap overflow from the new
  prose, suspended-job/postcondition drift tables, a Lua
  hash-line, one dfh pid test that passes alone — VM-restart
  artifact); all fixed, focused re-runs green, second full run
  8718 passed, 2 skipped, 13 deselected.
- Ruff: clean on all touched files.

## Teardown

Stack recorded at `scratch/fishery-route/stack.json`
(:126 / 5025 / 8817, daemon 72674, DF 57703, Xvfb 52825). The
VM restart during the suite run killed all three processes
(and the live stack) before teardown ran.
`teardown_scratch.py teardown` rc 0 (all three PIDs already
gone, stack DOWN), `check` rc 0, ports 5025/8817 free, no
:126 socket (only :99). Scratch DF tree (263 MB) removed after
proof to return disk.

# PROOF — ghost-slab-stone-zero

Track branch: `track/ghost-slab-stone-zero`, base `origin/main` `8155370`.
Worktree: `/home/mikey/urist-worktrees/ghost-slab-stone-zero`.
Scratch: `/home/mikey/urist/scratch/ghost-slab-stone-zero`
(display `:119`, RPC `5019`, HTTP `8803`; DF pid `4113040`, Xvfb pid `4113027`).
Save restored from the live backup `gen2-region7-00332-0-00336-04-18`
(copied FROM, never written to). Live daemon/fort untouched throughout.

## The hole (what the fix changes)

`slab.next_slab_step` returned `None` when stone was 0 — both the
mason-build step (mason missing) and the make-slab step (mason present).
Rule 4a (`planner.py`) only queues a step when `next_slab_step`
returns one, so with a workshop present and stone 0 the chain emitted
nothing while the ghost kept haunting. The last-dwarf branch names the
blocker only at 1 citizen left.

The fix (shape (a)): `next_slab_step` gains `dig_plan` / `dig_ready`
and a `_stone_step` helper. Stone 0 + gates passing (able miner, pick
in play) + plan on hand → a `dig_to_completion` step (`slab:dig`,
priority 4, domain production) naming the ghost; gates passing but no
plan → a `log` diagnosis (`slab:dig:held`, "dig down for stone");
gates failing → `None` (rule 5's §5 hold log names that blocker that
tick). The plan is the shared `stone_dig.next_dig_plan(dig_site)` —
never re-derived. Deliberately NO drink yield on the slab dig (unlike
§5's): the budgets are separate (survival 2, other 1) so the dig
cannot displace a drink action, and live decision 1504 shows the
slab-chain dig proceeding with drink 19 < 20 — while the §5 yield
would have suppressed it for the whole drink crisis (baseline ticks
1–2 both queued a drink decision every tick). No-ghost → `None`
unchanged; no re-queue beyond the existing in-flight-job dedupe in
`dig_to_completion`; stone-present chain untouched.

## Baseline leg (silence reproduced)

Baseline worktree `/home/mikey/urist-worktrees/ghost-slab-stone-zero-baseline`
(branch `track/ghost-slab-stone-zero-baseline`, at `8155370`), daemon
rule decider, state `state-baseline`.

Scratch fort at load (snapshot, tick 121980, 336-04-18, paused):
18 living citizens, **6 ghosts** (Goden Zonurvad, Kivish Alåthudiz,
Kel Sûbildoren, Tosid Kolîd, Id Ilromkadôl, Fikod Mistêmseng),
**stone 0**, drink 0, food 43, wood 314. Buildings: Kitchen, Craftsdwarfs,
2 Stills, Carpenters, Loom — **no mason's workshop**. Dig section:
"Dig (deep): down-stair at (92,96) into the stone below the dug room".
Drink 0 is a live-state fact: the fort was thirsty; the daemon brewed
and drink recovered (52 by fixed tick 2, 47–49 after). No dwarf died
during either leg (18 citizens throughout).

- Tick 1 (21 decisions, 3 ok, game tick 121980): **zero `slab:*` rows**,
  zero `expansion:dig` rows. Closest dig: `expansion:stairwell`
  down-stair (95,95,64), deferred.
- Tick 2 (18 decisions, 5 ok, game tick 124996): **zero `slab:*` rows**
  again. 39 journal rows across both ticks, none slab.

Ghost known by name + stone 0 + no mason's → rule 4a emits no slab
step. Silence reproduced.

## Fixed leg (chain proceeds to make_slab)

Fixed daemon from this worktree, state `state-fixed`, rule decider.
Same fort, continued from tick 124996.

| tick | game tick | slab row | action | ok | notes |
| --- | --- | --- | --- | --- | --- |
| 1 | 128965 | 11 `slab:dig` | dig_to_completion | deferred | "dig down for stone (memorial for Goden Zonurvad)"; kwargs box `[92,96,64,92,96,64]`, mode `down-stair`, surface_z 65 — the deep down-stair, same site as live decision 1504 |
| 2 | 131995 | 22 `slab:dig` | dig_to_completion | **1 executed** | down-stair carved |
| 3 | 135345 | 34 `slab:dig` | dig_to_completion | deferred | up-stair stage; other slot went to farm-crop/craft |
| 4 | 138355 | 49 `slab:dig` | dig_to_completion | **1 executed** | kwargs box `[92,96,63,92,96,63]`, mode `up-stair` — cuts the z63 stone |
| 5 | 141772 | 55 `slab:mason` | build_workshop | deferred | stone now 1; "build a mason's workshop (memorial for Goden Zonurvad)", kind mason, pos `[118,90,65]` |
| 6 | 144985 | 58 `slab:mason` | build_workshop | deferred | other slot went to a labor toggle |
| 7 | 147994 | 70 `slab:mason` | build_workshop | **1 executed** | Masons bldg_44 (built) at (119,91,65) |
| 8 | 153737 | 76 `slab:dig` | dig_to_completion | deferred | mason-present branch: mason built, stone back to 0; kwargs box `[89,93,63,91,99,63]`, mode `dig` — the deep room at z63 |
| 9 | 156753 | 85 `slab:dig` | dig_to_completion | **1 executed** | deep room cut |
| 10 | 162233 | 94 `slab:make` | queue_job | **1 executed** | "make a slab (memorial for Goden Zonurvad)", building_id 44, job `make_slab`, count 1 |

Final snapshot (tick 162233): **stone 5**, drink 30, food 10, wood 308,
18 citizens, 6 ghosts. 10 `slab:*` rows in the fixed journal.

The chain went silent → dig → mason → dig → make_slab, both stone-0
branches exercised live (mason-missing and mason-present).

## Fold-in: dig ok=1 with stone still 0

**Not a false ok, not verification lag — wrong material (soil floor).**

Pre-dig column probe (`proof/ghost-slab-stone-zero/probe_tile.py`,
live RPC read, before the fixed-leg dig executed):

- Column (92,96): z66–82 `air`; **z64–65 `floor`**; **z63 `stone`**
  (revealed); z46–62 `stone` (unrevealed).
- Column (95,95) (stair column): z64–65 `passage`; z63 `stone`.

The deep down-stair at (92,96,64) carves the dug room's floor tile.
That floor is the room dug in the soil layer — the shallow room dig
yielded no stone at all, and `column.lua` classifies any FLOOR-shape
tile as `floor` regardless of material, so the class alone cannot say
soil vs rock; the behaviour settles it: the down-stair executed ok=1
(fixed row 22, and live decision 1504 with `verify complete=true`,
`designations_left 0`, `terrain_ok true`), the stage advanced to
`deep_upstairs`, and **stone stayed 0** — snapshots at tick 135345 and
138355 both read stone 0, days of game time after the carve on live
too. A rock floor carve would have dropped a boulder; a soil floor
carve drops nothing. Stone arrived only when the dig cut rock: the
up-stair at z63 (row 49, ok=1) → **stone 1** (snapshot tick 144985),
and the deep room at z63 (row 85, ok=1) → **stone 5**.

So ok=1 was true — the terrain genuinely changed — but a down-stair
through a soil floor produces no stone. The chain's next stage is
what yields it.

## Offline verification

- Full suite (exact AGENTS.md invocation, from the worktree,
  on the final code including the no-drink-yield pin test):
  **7409 passed, 2 skipped, 13 deselected, 1635 subtests passed**
  in 234.87s. (The pre-pin-test run on the same code was 7408
  passed in 249.50s; the earlier 7408-in-255.61s run predated
  the drink-yield removal.)
- Targeted (final code):
  `tests/test_lp13_slab.py::TestNextSlabStepStoneZero` +
  `tests/test_planner.py::DecideSlabStoneZeroTests` —
  **15 passed, 6 subtests passed**; `ruff check src scripts tests`:
  **All checks passed**.
- Baseline check (src stashed, tests kept): 16 failed items, 4 passed —
  the 4 passes are the three guard-rail absence tests (no-miner,
  no-pick, no-ghost) plus the malformed-plan test node (its 6 subtests
  fail on baseline with `TypeError: unexpected keyword 'dig_plan'`).
  New tests fail without the fix and pass with it.

## Teardown

- Fixed daemon stopped (`dfh stop`, pid 4125609) before the suite
  re-run; scratch DF (pid 4113040) SIGKILLed and Xvfb (pid 4113027)
  stopped by `teardown_scratch.py teardown` — "stack
  'ghost-slab-stone-zero' is DOWN (all pids gone, ports free)".
  `teardown_scratch.py check` **exit 0** (daemon, DF, Xvfb all
  down). Baseline worktree
  `/home/mikey/urist-worktrees/ghost-slab-stone-zero-baseline`
  removed (`git worktree remove`). Scratch dirs (`df/`,
  `state-baseline/`, `state-fixed/`) left on disk as the record;
  the live daemon/fort were never touched.

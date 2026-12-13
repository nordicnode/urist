# wood-supply — proof

Track: wood supply chain (reserve floor, felling, hauling,
stockpile; craft/charcoal/bed reserve consumers). Branch
`track/wood-supply` off main `ce4da8e`, rebased onto
`origin/main` before push. VM only; live fort untouched (all
game actions on scratch RPC 5033). Restart track: the previous
agent's uncommitted work was reused after audit; its scratch
run (state/, tick 364643) and a fresh final-code run (state2/)
are both cited below.

## Audit (measured)

Scratch copy of the live save (tick 364643, 17 citizens):
wood 1u, empty barrels 0, drink 26u, 1 Carpenters, 3 beds,
food stockpile only (no wood pile), 2 CUTWOOD holders, every
citizen HAUL_WOOD, 1,392 trees at z55. The old planner
proposed a wood craft (craft relief: stone 0, so wood) and a
bed — burning the last log two ways — and **no felling step
at all**: `designate_chop` existed as an action but no rule
ever emitted it, so wood only arrived when the model thought
of it (brew-warn proof ended at 1u; live decision 813 capped
barrels at "8 wood in stock"). Barrels, beds, doors and the
shelter wall-seal compete for the same logs; nothing
maintained a reserve. Model `designate_chop` derived
production P4; a wood stockpile derived expansion P5.

Two more defects found live during the fix runs:

1. **Wood pile never retried.** First run tick 364643:
   `wood:stockpile` failed "site not free: unit at 96,94;
   unit at 97,94", wood then rose past the floor on felled
   logs, and a floor-gated pile step never fired again. The
   pile is standing infrastructure (food-pile shape), not
   floor-gated.
2. **Forbidden logs counted as usable wood.** `stocks.lua`
   counted WOOD regardless of `flags.forbid`, while
   probe_material "accessible" excludes forbidden — the
   reserve floor could read met while the carpenter could
   fetch nothing. Final run staging: 11 of 12 logs forbidden
   read wood 12 under the old count, 1 under the fix.

Also measured: `probe_plants.lua` kind='tree' over the whole
map cost 44.9 s wall (1,392 trees, one JSON object per tree)
— the gather-box-cost lesson; replaced by the compact
`probe_trees.lua` field (one concat string, cached like the
shrub field).

## Fix

- `wood_supply.py` (new, pure): `WOOD_FLOOR` 10 (barrel batch
  3 + bed batch 3 + shelter door 1 + wall-seal 1 + bucket/bin
  2); `wood_supply_steps` — below the floor, at needs P2 in
  parallel with the drink chain: CUTWOOD toggle when short
  (second at a 3+ FellTree backlog), `designate_chop` on the
  daemon's tree box when in-flight FellTree jobs (3 logs
  each) don't cover the deficit (backlog cap 10; no box at
  wood <3 is a held log, never a guessed box), wood stockpile
  when none exists (standing, never the food pile's box while
  that pile is missing, never a claimed pos), HAUL_WOOD
  toggle only when nobody holds it. `score_chop_field`: tight
  bbox of the greedy nearest unmarked/unjobbed tree cluster
  covering the deficit. `wood_stockpile_state`: the
  food-stockpile contract for the wood category.
- `daemon.py`: `_derive_chop_box` (only below the floor;
  compact tree field cached on levels/building-count/season
  with the gather TTLs, FellTree jobbed set + deficit applied
  fresh; `chop_box_diag` journal row), `_fell_jobbed`, wood
  stockpile box = second verified stockpile site.
- `planner.py`: rule 2a2 emits the steps (gated on
  not-last-dwarf-insane like the drink rule); steps ride the
  safety net on model ticks (held logs dropped there); beds
  draw only wood above the 3-log barrel reserve (waived once
  empty barrels meet their floor); charcoal burns only wood
  above the floor.
- `stress_relief.py`: craft relief burns only surplus wood
  above the floor (stone still first; stone 0 + reserved
  wood = no craft material, rule waits for felling).
- `decision_llm.py`: model `designate_chop` and wood
  stockpiles derive needs P2.
- `stocks.lua`: forbidden logs are not usable wood.
- `docs/PLANNER.md` wood section.

## Live scratch proof

Scratch: Xvfb :134, DF RPC 5033, daemon HTTP 8822, df_dir
`scratch/wood-supply/df` (main checkout), save
`brew-warn-base` (live-save copy). Stack recorded in
`scratch/wood-supply/stack2.json` (final run; the first run's
stack.json processes were wiped by the runtime restart).

First run (state/, pre-pile-retry code): tick 364643 wood 1u
→ `wood:chop` executed (marked 3 trees
[101,87,55,104,89,55], 3 FellTree jobs), `wood:stockpile`
failed site-not-free; tick 366240 wood 13u, `drink:barrels`
make_barrel x3 P2 executed (jobs 1215-1217) — barrel making
unblocked by felled wood.

Final-code run (state2/, rule decider, survival 2 / other 1;
disclosed staging: 11 of 12 logs forbidden by Lua so usable
wood = 1u at tick 368713, drink 23u, empty barrels 1, no wood
pile, 2 CUTWOOD / 17 HAUL_WOOD):

- Tick 368713 id8: `wood:chop` P2 executed — marked 3 trees
  [100,87,55,103,89,55], 3 FellTree jobs spawned
  (chop_box_diag: wood=1 deficit=9, 1,391 unmarked trees z55,
  need_trees=3). id9: `wood:stockpile` P2 executed — wood
  stockpile #21 created at (105,82,55) 3x3.
- Tick 370600: wood 9u (3 trees felled, shelter door built
  from 1 log); id17 `wood:chop` executed again (deficit 1,
  1 tree [100,88,55]).
- Tick 372256: wood 40u — above the 10u floor; no further
  chop step. Bed reason reads "wood 40u (3u held for
  barrels)".
- Tick 373492 id29: `drink:barrels` make_barrel x1 P2
  executed (job 1257), id34 brew x2 P2 executed — barrel
  making and brewing unblocked on felled wood.
- End state (tick 374030, paused collect + Lua count):
  wood_units 39, forbidden 10, **9 logs in the wood
  stockpile** (hauled in, not lying at the felling site),
  drink 19u, empty barrels 1 with a barrel job queued.

Wood below floor → felling designated → logs hauled to the
pile → stock above floor → barrels/brew queued. Yield note:
4 trees took usable wood 1 → 39 (large multi-tile trees);
`LOGS_PER_TREE`=3 is deliberately conservative and the
deficit re-derives each tick (second designation at wood 9).

## Tests

- New `tests/test_wood_supply.py` (26 tests): below-floor
  chop+stockpile P2/survival, at-floor silence, pile retry
  at/above floor, unknown-wood silence, in-flight/backlog
  guards (live FellTree shape), held-log gates, CUTWOOD /
  second-cutter / HAUL_WOOD toggles, pile-exists and
  food-box guards, safety-net carriage + held-log drop,
  craft-relief reserve/surplus, bed barrel-reserve counts,
  chop-field scoring on live nearest-tree positions,
  stockpile-state categories, model P2 derivation,
  stocks.lua forbidden-wood pin, malformed-input table.
- Expectation updates in `tests/test_planner.py` (wood above
  floor / surplus wood in brew, labor, stress and
  craft-relief fixtures; safety-net stub signature) and
  `tests/test_food_buffer_rot.py` (wood stockpile now needs
  P2, not expansion), each with rationale comment.
- Full offline suite (exact AGENTS invocation): 8863 passed, 2 skipped, 13 deselected, 1960 subtests passed (rebased tree)
- Ruff: `ruff check src/ tests/ scripts/` — all checks passed

## Teardown

`teardown_scratch.py teardown` on stack2.json (daemon 7128
already stopped gracefully, DF 3269 SIGKILL cwd/display
verified, Xvfb 3224 SIGTERM): "stack 'wood-supply' is DOWN
(all pids gone, ports free)", `check` rc=0, ports 5033/8822
free. First stack's processes were wiped by the runtime
restart before this track resumed. Scratch DF tree and
journals remain under `scratch/wood-supply/` in the main
checkout for the coordinator; remove after merge.

## Known gaps

- Survival budget contention: held logs (hospital/well/pump)
  deferred on the same ticks; wood steps executed both ticks
  they fired, but 2 slots/tick remains binding on busy ticks.
- Stone has the same forbidden-count shape in stocks.lua
  (stone_units ignores forbid); out of scope here, noted for
  a follow-up.
- `LOGS_PER_TREE`=3 under-designates against large trees
  (measured ~9-10 logs/tree here); safe direction, one extra
  designation tick at most.

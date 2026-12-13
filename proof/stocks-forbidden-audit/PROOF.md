# stocks-forbidden-audit — proof

Track: audit every stock count the planner/decider trusts for
forbidden / in_job / stockpile-resident / rotten /
inaccessible contamination; one consistent usable definition.
Branch `track/stocks-forbidden-audit` off origin/main
`2e36e7a`. VM only; live fort untouched (scratch Xvfb :141,
DF RPC 5043, HTTP 8833 reserved, df_dir
`scratch/stocks-forbidden-audit/df` in the main checkout,
save `brew-warn-base`, live-save copy at tick 373492,
17 citizens, paused throughout).

## Audit table (before → verdict)

| Count | Before | Contamination | Fix |
|---|---|---|---|
| stone_units | in_building only | forbidden boulders counted (wood-supply flag) | usable() |
| wood_units | forbid+in_building (done) | container-forbidden | usable() |
| drink_units/stacks | raw by_type | 3/20u forbidden live | usable() |
| food_units/stacks, raw_food_stacks | raw sum | rotten/forbidden counted | usable() per type |
| edible_raw | ANY_EDIBLE_RAW | includes prepared meals (double-counted eat-now); container-forbidden | FOOD filtered from set + usable() |
| eat_now (python) | edible_raw + raw FOOD by_type | forbidden/rotten meals; meal double-count | usable meals, once |
| brewable_stacks/units | rotten/forbid/excluded (done) | container-forbidden plants | container check |
| cookable_stacks | edible-raw + unrotten meat… | meal stack counted cookable; container-forbidden | via edible set + usable() |
| seeds_units/stacks + by_material SEEDS | raw | 9 planted seeds in farm plot counted (142→133) | usable() (construction) |
| cloth/thread/leather/dye | raw | forbidden counted; thread 1164u is cavern webs z2–42 (inaccessible — weave already gated on thread_reachable probe, headline now at least forbidden-free) | usable() |
| metal_bar, fuel, ash (by_material BAR) | raw | forbidden charcoal/bars = phantom fuel | usable() in add_mat |
| anvil/quern/millstone | raw | built-in/forbidden counted (installed quern = phantom) | usable() |
| barrels/bins/buckets totals | raw | 29/41 barrels forbidden live | usable() |
| empty_barrels | forbid/in_job/pile (done) | — | unchanged |
| bed/coffin | in_building+in_job | forbidden bed/coffin counted placeable | usable()+in_job |
| corpse_units | loose only | forbidden corpse counted burial-ready | usable() (rotten still counts) |
| blocks/chain/bucket/mechanism/pipe/corkscrew | forbid (+in_job parts) | container-forbidden | usable() |
| garments | IN_PLAY totals | forbidden ground garments counted on-hand | usable() (worn still counted, python subtracts worn) |
| by_material (all) | PLANT rotten/forbid only | forbidden ore/flux/bars/cloth/seeds/wood rows | usable() for every type |
| items.by_type | raw | slab/door/food/fish_raw gates read placed/forbidden | usable_units/usable_stacks added; summary items_by_type, item_count, clothing fallback, assembler cookable fallback read usable (raw fallback for old collects) |
| category_stacks | raw game categories | trader/forbidden included | kept raw by design (wagon-seed farm suggestion; documented) |
| picks | forbid/held/ground split (done) | — | unchanged |

in_job verdict: NOT a general exclusion — 17 of 20 drink
units read in_job with no job in the world referencing them;
excluding it would zero drink. It stays only on
loose/placeable headlines (bed/coffin/well/pump parts/empty
barrels) where live proof established it. Stockpile
residence: only empty barrels (pile claim, brew-warn proof);
stock in a pile is normal usable stock elsewhere.

## Fix

- `stocks.lua`: one `usable(it, perishable)` — not forbidden,
  not rotten (perishables), not construction
  (`in_building` without container; planted seed/placed bed
  excluded, seeds in a box in a building kept), not in a
  forbidden container (cached per container, in_inventory
  only). Feeds every headline, by_material, garments, and
  by_type usable_*; edible_raw set filters FOOD out.
- Python consumers: planner `items_by_type`, materials
  `item_count` (eat-now meals, bed line), clothing fallback,
  assembler cookable fallback read usable_* with old-collect
  raw fallback. Stale food-total glosses updated
  (observe/assembler/docs/OBSERVE.md).

## Live scratch proof (paused, tick 373492)

Baseline old counts (bringup collect): drink 20, seeds 142,
barrels 41, edible_raw 99, eat_now 102, wood 40, stone 0.
Census: DRINK 3u forbidden / 17u in_job (no referencing
job); SEEDS 9 in_building in FarmPlot #17 (plump helmet);
BARREL 29 forbidden; THREAD 1164 all z2–42 cavern webs;
WOOD 10 forbidden + 10 in_building.

Fixed code, same save: drink 17, seeds 133 (by_material
plump seeds 20→11), barrels 12, edible_raw 96, eat_now 99,
food 230, wood 40, cloth 5, garments unchanged.

Staged (disclosed Lua): forbid barrel 10496 (9u drink
inside, contents unforbidden) + meal 10529 + all 5 cloth →
drink 8, food 227, cloth 0, barrels 11, eat_now 96.
Spawn 5 granite boulders + 1 bed, all forbidden → stone 0,
bed 0. decide() on that state proposes no stone craft;
the old-count shape (stone_units patched to 5, disclosed
simulation of the pre-fix count) makes decide() propose
`labor:STONE_CRAFT` craft-relief against stone no dwarf
can fetch — phantom stock burning labor. Restoring
barrel/meal/cloth returns drink 17 / food 230 / cloth 5 /
eat_now 99 exactly.

## Tests

- New `tests/test_stocks_forbidden_audit.py` (12 tests):
  Lua usable-definition pins, headline/by_material/by_type
  usable pins, edible-raw meal filter, eat-now usable/once,
  item_count usable + old-collect fallback + malformed
  table, summary/clothing/cookable usable consumers.
  Fixtures are the live shapes above.
- Pin updates with rationale: test_wood_supply (shared
  usable guard), test_stocks_stone (is_usable guard),
  test_vg17_food_counter (usable gate, getu raw-food,
  FOOD-in-category correction, gloss text).
- Full offline suite (exact AGENTS invocation): 8875 passed,
  2 skipped, 13 deselected, 1960 subtests passed (first run
  8871 + 4 static-pin failures in bed/brewable/wells pins,
  updated to the shared usable guard with rationale, rerun
  green).
- Ruff: `ruff check src/ tests/ scripts/` — all checks passed.
- Pre-push self-review: full diff re-read as critic; findings
  fixed in-tree (clothing fallback indentation, stale
  eat-now/food gloss contradictions, item_count malformed
  table). No new endpoints; malformed-input table in the new
  test file.

## Teardown

`teardown_scratch.py teardown` on stack.json (DF 29222
SIGKILL cwd/display verified, Xvfb 29203 SIGTERM):
"stack 'stocks-forbidden-audit' is DOWN (all pids gone,
ports free)", `check` rc=0, ports 5043/8833 free. No daemon
was started (collect/decide driven directly). Scratch DF
tree remains under `scratch/stocks-forbidden-audit/` in the
main checkout for the coordinator; remove after merge.

## Known gaps

- Thread headline still counts inaccessible cavern webs
  (1164u); the weave rule is gated on the reachable-thread
  probe, but snapshot/attention thread numbers overstate.
  General reachability for every resource is a bigger
  mechanism (per-resource flood fill) — not done here.
- category_stacks stays raw (documented); the farm
  suggestion can fire on forbidden wagon seeds — suggestion
  only, no job queued against it.
- Anvil/cloth in the embark wagon count as usable (fort's
  own goods, haulable) — verified shape, kept.

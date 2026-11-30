# INTEGRATION-VG17 — food counter blind to fruit, counting inedibles as food (VG-17)

Branch: `vg17-food-counter`, from `35335a7` (DOCS-1).
Offline-only track: no daemon, no live game, no RPC, no live tests.
No push — the coordinator gates the COMMIT alone, live-proves after
merge, and pushes.

## The bug (proven live by the coordinator, 2026-11-30 ~04:33–05:05 UTC)

Paused 04-22 fort, tick 126939. The collect's `food` counter read
**19 units / 11 stacks**; only **2 of the 19 were edible raw**
(chicory). The other 17 were 5 rotten, 4 forbidden, and 8
process-only (finger millet / hemp / bitter vetch — mill/cook-only).
Meanwhile the game's own `ANY_EDIBLE_RAW` vector held **327 units of
`PLANT_GROWTH` fruit (176 stacks: bilberry/peach/raspberry)**, all
`IN_PLAY`, loose on the ground, unforbidden, unrotten — none counted.
True edible-raw stock: **329 units**. The metric was wrong in both
directions, and the planner gathered 53x for food that was already
there while believing food was scarce.

Evidence (read-only, outside the repo):
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/fp-food.lua`
(and `.log`), `fp-food3.lua` (`.log`), `fp-food4.lua` (`.log`),
`fp-food5.lua`. The decisive lines:

- `FP TOTAL stacks=11 units=19 edible_raw_units=2` (fp-food.log) —
  the counter's 19 units itemised: 5 rotten, 4 forbidden, 8
  process-only, 2 chicory.
- `FP3 EDIBLE_BY_TYPE type=PLANT stacks=1 units=2` and
  `type=PLANT_GROWTH stacks=176 units=327` (fp-food3.log) — the
  whole `ANY_EDIBLE_RAW` vector is PLANT + PLANT_GROWTH, all
  unforbidden/unrotten, and it contains **no FOOD items** (prepared
  meals are classified by the game under `ANY_GOOD_FOOD`, not
  `ANY_EDIBLE_RAW`).
- `FP4 FRUIT ... on_ground=true ... forbid=false rotten=false`
  (fp-food4.log) — the fruit is loose on the ground, not still on
  the bushes; `FP4 LOGEM ... nearest_fruit_dist=4` — the starving
  dwarf was 4 tiles from fruit.

Root cause, in `src/dfagent_harness/lua/stocks.lua`: the food sum
counted `MEAT + FISH + FISH_RAW + PLANT + CHEESE + EGG` only — no
`PLANT_GROWTH`, no `FOOD` — and counted ALL `PLANT` items as food
regardless of edibility. There was no "can eat now" number anywhere
in the collect, so every consumer (planner food rules, stock_low
event, low_food attention item) keyed its hunger logic on the
legacy total.

## The change

### `src/dfagent_harness/lua/stocks.lua`

- `food_units` / `food_stacks` now sum `MEAT + FISH + FISH_RAW +
  PLANT + PLANT_GROWTH + CHEESE + EGG + FOOD`. `PLANT` stays in the
  sum (legacy: rotten/forbidden/process-only plants still count as
  `food_units`; only `edible_raw` tells the truth).
- New `edible_raw_units` / `edible_raw_stacks`, emitted in the
  stocks section: `IN_PLAY` items in the game's own
  `ANY_EDIBLE_RAW` category. The membership set is built from
  `df.global.world.items.other[df.items_other_id.ANY_EDIBLE_RAW]`
  BEFORE the `IN_PLAY` loop, and the count sits inside the loop
  AFTER the `is_trader_held` early-out — so trader-held fruit is
  excluded from both numbers, exactly like the rest of the loop.
  The game's category already excludes rotten/forbidden items;
  that is verified in the fixture (fp-food3.log: all 177 stacks
  unforbidden/unrotten), not assumed — the set is the game's own
  vector, not a flag check in our code.
- `FOOD` (prepared meals) is counted in `food_*` but NOT in
  `edible_raw_*`: the game's category holds raw edibles only
  (fp-food3's breakdown of all 177 stacks is PLANT + PLANT_GROWTH,
  no FOOD). The Python eat-now helper adds meals separately (below).
- `by_material` is unchanged: fruit is not added there (it is not
  brewable stock and would flood the top-8 material line).

### `src/dfagent_harness/materials.py` — `eat_now_units(stocks, items)`

The single "can eat now" rule, so it lives in exactly one place:
`edible_raw_units` + prepared meals (`FOOD` units from the items
section's `by_type`), or the legacy `food_units` total when the
collect predates `edible_raw_units` (old snapshots keep their old
behavior instead of reading as starving), or `None` when the stocks
section is missing (unknown, never zero). A malformed new key falls
back the same way; bools are never ints; a malformed items section
reads as no meals, never a raise.

### Consumers switched to eat-now

- `planner.py`: `_summary` gains `edible_raw` and `eat_now`; the
  survival food rules (1b labor enable, 1d no-able-worker
  cook/gather, 2b cook/gather) key on `eat_now`, with reason strings
  naming it ("edible food Nu"). Brew rules are untouched (they key
  on brewable plants, separate), gate 2 is untouched (drink-based).
- `assembler.py` `_stocks`: the head line gains `edible raw N`
  (only when the key is present), so it survives compaction into
  the snapshot the model — and the diary writer — reads.
- `observe.py` `render_text`: the Stocks line gains
  `, edible raw Nu` after the food stacks (only when present).
- `events.py`: `_stock_levels` (optional `items` param) and the
  `stock_low` event's `units` field key on eat-now.
- `attention.py`: the low_food item keys on eat-now and names it
  ("N edible units").

### Deliberately left unchanged (ambiguous — kept, not guessed)

- **Trend rules** (`survival.trend_survival_actions`, the
  `food` days-left in `assembler.trends_dict` /
  `_sample_state_at`): still driven by the `food_units` burn rate.
  The trend is a rate over stored history; switching the metric
  mid-history would corrupt it, and the level rules now catch the
  VG-17 case immediately (the 04-22 fort's level rules were the
  ones that over-gathered). Follow-up if wanted: sample an
  `edible_raw` trend metric alongside `food` and switch the trend
  rules once it has history.
- **Trading survival floor** (`trading.py`: food below
  per-dwarf floor → buy food): still `food_units`. Buying food is
  a legitimate response to inedible-only stock too, so the old
  number is not wrong there — just coarse.
- **Postcondition checks** (`postcondition.py`: cook/gather
  food_before → food_after): still `food_units`. Gathering adds
  fruit, which now counts in `food_units`, so the gather check
  got strictly better; the cook check's before/after on the
  legacy total is unchanged behavior.
- **Cook material requirements** (`materials.py` /
  `suspended_job.py`: a meal needs 2 `food_stacks`): unchanged —
  fruit stacks now count toward the 2-stack floor, which is
  correct (fruit is cookable).
- **Diary ledger** (`diary.py`: `stocks_start`/`stocks_end` from
  trend samples): still `food_units` history. The diary sees
  `edible_raw` through the snapshot text (assembler head line).
- **`diagnose.py` cook message** ("Food: {food}"): still the
  legacy total — it is about cooking-ingredient stock, and the
  cook gate is `food_stacks`, not this number.
- **Farm rule reason** (`planner.py`: "seeds on hand (drink …,
  food …)"): display context, not an eating trigger; left on the
  legacy total.
- **Daemon season-end values / journal `fresh_end`** (`daemon.py`,
  `routes_journal.py`): history records of total food; unchanged.

### Docs

- `docs/OBSERVE.md`: stocks table — `food_*` row updated,
  `edible_raw_*` row added.
- `docs/KITCHEN.md`: §4.1 (stocks collect, snapshot text, cook
  task now keys on edible food) and §4.2 (the "snapshot never says
  how many prepared meals" gap is now CLOSED by VG-17), plus the
  §K2 "verified against the repo" line.

## Tests

`tests/test_vg17_food_counter.py` — 29 tests, 15 subtests, all
offline (static Lua pins, since no Lua interpreter exists offline
— the VG-14/VG-15 pattern):

- Lua shape: fruit + meals in the food sums (PLANT stays);
  `ANY_EDIBLE_RAW` set built before the `IN_PLAY` loop; the
  edible_raw count after the trader check, before `::continue::`;
  `edible_raw_*` emitted; FOOD never gates the edible_raw count.
- `eat_now_units` behavior + malformed-input table (non-dict
  stocks, non-int/bool keys, malformed items section and FOOD
  entries — nothing raises).
- Planner fixtures: live 04-22 shape (food 346 / edible raw 329)
  fires no food action; inedible-only stock (food 300 / edible
  raw 2) fires `food:cook` (kitchen) / `food:gather` (no kitchen);
  meals-only stock (food 30 / edible raw 0 / FOOD 30) fires
  nothing, and fires `food:cook` without the FOOD entry; a
  legacy collect (no `edible_raw_units`) keeps the old
  `food_units` behavior; a missing items section reads as no
  meals.
- Rendering: assembler head line and observe Stocks line carry
  "edible raw 329", and are byte-unchanged without the key.
- Events: no `stock_low` food event at food 10 / edible raw 329;
  critical `stock_low` with `units: 2` at food 300 / edible raw 2.
- Attention: no `low_food` at food 10 / edible raw 329; critical
  `low_food` ("2 edible units") at food 300 / edible raw 2;
  legacy fallback and meals-only cases.

Fail-without-the-fix verified: with `src/` stashed, the test
module fails at collection (`eat_now_units` does not exist); the
behavioral tests fail on the old code by construction (old planner
reads food 300 as fine, old events/attention read food 300 as ok,
old Lua lacks the new keys).

## Live-proof bar for the coordinator

After merge, on the **paused 04-22 fort** (loop paused, no tick
run — the collect is read-only):

1. Fresh `stocks` collect (or `GET /v1/snapshot` stocks section):
   - `food_units` ≈ **346** (19 legacy + 327 fruit), `food_stacks`
     ≈ **187** (11 legacy + 176 fruit).
   - `edible_raw_units` ≈ **329** (327 fruit + 2 chicory),
     `edible_raw_stacks` ≈ **177** (176 fruit + 1 chicory).
   - Cross-check against a fresh live probe of the same shape as
     fp-food3 (IN_PLAY ∩ ANY_EDIBLE_RAW by type): PLANT 1 stack /
     2 units, PLANT_GROWTH 176 stacks / 327 units, no other types.
2. Snapshot text: the Stocks head line reads `food 346` and
   `edible raw 329`.
3. Planner: with the loop still paused, no `food:cook` /
   `food:gather` decision is proposed for this fort (the 53x
   gather must not recur) — verify from a planner tick on the
   paused snapshot or the daemon's next decision log, without
   unpausing the game for it.
4. No `stock_low` food event and no `low_food` attention item for
   this fort.

Expected values are approximate (≈) because the fort's stock can
move between the probe and the proof run (dwarves eat, fruit rots);
the invariant is `edible_raw_units` ≈ `food_units` − 17 (the 17
inedible legacy units) and `food_units` ≈ 346, not the exact
integers. If `edible_raw_units` reads 0 or is absent, the Lua did
not load — do not claim the fix proved.

# INTEGRATION-cook-manager-orders — cook through manager orders

Track: cook-manager-orders (follow-up to bare-plain-jobs, merged
a2c15cf). Branch: `track/cook-manager-orders`. Status: wired
in-repo by this track (2026-12-04); coordinator owns the merge
gate + live proof on S2. Probe driver lives in
`scratch/cook-manager-orders/cook_verify.py` (main checkout, not
the worktree).

## What the track built

Cooking now routes through PrepareMeal manager orders instead of
direct `queue_job` cooks, which are disproved (bare-plain-jobs:
six direct variants, zero item-level change). `task:cook` creates
the order and waits for the meals to land; the planner's cook
step (food-critical, warn, trend, hunger-death, no-able-worker)
and the stress-relief `cook_step` emit the same order; the
catalog, postcondition, materials table, stuck-job diagnosis,
snapshot opportunities, idle reasons and low-food briefing all
read the same rule. This file — the wiring record below.

## Wiring done by this track (in-repo, verified live)

1. **Daemon** (`daemon.py`): `TASK_DEFS["cook"]` is now
   `{"action": "manager_order_create", "job_type": "PrepareMeal",
   "need": "kitchen", "wait_job": "PrepareMeal"}`. `_run_single_task`
   has a cook branch (after the kitchen lookup) that fails fast
   when no manager is appointed (`manager is False` — the order
   would sit unvalidated) or the nobles probe failed (`None`),
   then delegates to `_run_cook_task()`: material check 1 raw
   food stack per meal (held = queued PrepareMeal jobs + pending
   PrepareMeal orders), creates the order via `act(..., 
   "manager_order_create", job_type="PrepareMeal", amount=count)`,
   waits with `_wait_for_paused` until FOOD stacks reach
   before+count or the order is gone/amount_left 0 (recording peak
   FOOD stacks, so a meal cooked then eaten still counts),
   scans reports for a PrepareMeal cancellation after start_tick,
   verifies via the task:cook postcondition.
2. **Postcondition** (`postcondition.py`): `_check_task_cook`
   rewritten — completion is FOOD stacks up by count; in-flight
   is a queued PrepareMeal carrying ≥1 item OR a pending
   PrepareMeal order; a bare queued cook (0 items) still fails;
   a food_units rise alone does NOT pass; no items section is
   UNVERIFIABLE. The old food_units-increase rule is gone (it
   could never pass a real cook). `_QUEUE_JOB_MATERIALS["cook"]`
   is now 1 raw food stack per meal.
3. **Planner** (`planner.py`): `_cook_decision()` emits
   `manager_order_create` PrepareMeal; `_cook_affordable()` is
   the live 1-stack rule (raw stacks minus queued/pending);
   `_meal_in_flight()` (queued job OR pending order) suppresses
   duplicate cooks; all five cook sites (no-able-worker,
   food-critical, warn, trend, hunger-death) route through the
   order and gate on `manager is not False`. Food-critical with
   no manager logs `food:cook:held` naming the block instead of
   ordering, and the gather fallback fires when the cook is held.
   `_safety_net_decisions()` takes `manager` through to
   `cook_step` at both call sites.
4. **Stress relief** (`stress_relief.py`): `cook_step()` orders
   PrepareMeal amount `min(2, stacks)`, gates on ≥1 raw food
   stack and no meal in flight, holds when `manager is False`.
5. **Materials** (`materials.py`, `lua/stocks.lua`): one meal
   needs 1 **raw food stack** (`raw_food_stacks`, new stocks key
   = food_stacks minus FOOD). `food_stacks` counts prepared meals
   too, so it over-orders on a meal-rich fort; `edible_raw_stacks`
   undercounts (process-only plants are cookable but not edible
   raw). Every cook consumer reads `raw_food_stacks` with a
   `food_stacks` fallback for collects predating the key.
   `suspended_job._JOB_MATERIALS` (PrepareMeal row) and the
   assembler cook opportunity agree via the drift tests.
6. **Survival / LLM priority** (`survival.py`,
   `decision_llm.py`): `manager_order_create` PrepareMeal credits
   "food" and is ("needs", 2); `queue_job` cook credits nothing.
7. **Catalog** (`catalog.py`): `manager_order_create` constraints
   name the cook route (appointed manager, Kitchen, COOK labor,
   1 raw food stack per meal, amount_left read-back, FOOD items
   as verification); `queue_job` constraints say cook is NOT a
   queue_job job; `_TASK_NOTES["cook"]` updated. The materials
   line is built from `JOB_MATERIALS`, so it can never disagree
   with the fail-fast.
8. **Model-facing text** (`assembler.py`, `briefings.py`,
   `idle.py`): the cook opportunity fires on ≥1 raw food stack
   (and NOT on meals alone); the Stocks head prints
   `raw food stacks N`; the low-food briefing names the manager
   order and the 1-stack rule (it used to say "queue the cook
   job" and "2 distinct food stacks"); idle meal-relief reasons
   say "order a meal" and gate on raw stacks.
9. **Docs**: `docs/ACTIONS.md` — `manager_order_create` has the
   PrepareMeal cook route with preconditions and live evidence;
   the `queue_job` cook bullet records the routing as done. No
   README change (nothing it says about cooking is false).

## What the live probe settled (scratch fort, 2026-12-04)

Run on the region2 clean base (7 citizens), scratch DF RPC 5006,
display :98, state dir `~/.config/df-agent-harness-cookmgr`.

1. **A manager is REQUIRED.** A PrepareMeal order #0 (x1) sat
   120 s / ~13.8k ticks unvalidated with no job ever appearing
   while no manager was appointed. The clean base has NO manager
   (expedition leader Lòr Mebzuthkin, unit 5410, holds only
   MEET_WORKERS/MILITARY_GOALS).
2. **The harness CAN appoint a manager.** `ui.appoint_noble`
   appointed unit 5410 manager (nobles probe: MANAGE_PRODUCTION
   now holds 5410, position_id 10). The planner already emits a
   `ui:appoint_noble` decision when no manager exists.
3. **Manager-order cook WORKS.** After appointment, the pending
   order dispatched within ~16 s; five orders produced six meals
   (FOOD items 1424, 1435, 1440, 1448, 1452, 1462 at the kitchen).
   Meal 1424 probed: type FOOD (71), maker 10616, skill 1,
   quality 1, stack 5 — a real freshly cooked prepared meal.
4. **One raw stack per meal (live rule, NOT 2).** Proven three
   ways: full item diff for order #2 (exactly one food stack
   gone: FISH 678 stack 5 → FOOD 1440 stack 5), order #1 (MEAT
   681 gone → FOOD 1435), and the x2 order (raw 676/677/643 →
   meals 1448 stack 5 and 1452 stack 2). Meal stack size = the
   consumed stack's size. The wiki easy-meal recipe does not
   describe the manager-order route.
5. **food_units / food_stacks are FLAT across real cooking**
   (32u/7 stacks before and after every cook) — a meal replaces
   one raw stack 1-for-1. They cannot verify a cook. The signal
   is FOOD-type items in the items section (FOOD stacks 0 → 6).
6. **The new Lua key is emitted.** `raw_food_stacks` reads 7 on
   the clean base (no meals yet), and 5 after 2 meals landed
   (food_stacks still 7) — it tracks raw stock, not meals.
7. **Planner end to end.** `plannercook`: live state (food not
   critical) emitted no cook; a doctored copy at eat_now 2
   emitted `food:cook` → `manager_order_create` PrepareMeal x2;
   executed live, FOOD stacks 0 → 2 in ~47 s.
8. **Task end to end.** `task:cook` (new code): `ok: true`,
   "cook x1 completed via manager order #1 (FOOD stacks 2 → 3)",
   153 s. Final fort state: 125-04-06, 7 citizens, drink 33,
   food 32/7, FOOD_stacks 3, no orders pending.

## Live proof bar (closes when all of these hold)

1. A PrepareMeal manager order cooks on the scratch fort with
   an appointed manager (FOOD stacks rise). ✅ (scratch; §3, §7,
   §8 above.)
2. The same order without a manager sits unvalidated (no job).
   ✅ (scratch; §1 above.)
3. `task:cook` returns ok with FOOD stacks +count. ✅ (scratch;
   §8 above.)
4. The planner's `food:cook` decision executes as decided and
   lands meals. ✅ (scratch; §7 above.)
5. Offline suite green (AGENTS.md invocation) + ruff clean.
   ✅ (5638 passed, 2 skipped, 13 deselected, 1450 subtests
   passed, 0 failed, 339.52 s; ruff clean on all touched files.
   The two edits that landed mid-suite-run — the
   `stock_count`/`_queue_stock` food_stacks fallbacks and one
   moved assertion — were re-verified after the run by targeted
   re-runs: test_materials 52 passed incl. the new fallback
   test; 923 passed across postcondition/materials/planner/
   assembler/suspended_job/vg17.)
6. S2 live proof is the coordinator's turn, not this track's.

## Wiring NOT done (coordinator / follow-up)

* **ANY_COOKABLE is map-wide, not stock.** The game's
  `category_stacks.ANY_COOKABLE` reads 82 on the athelunol
  fixture against 9 real food stacks — it counts wild plants and
  caravan goods across the map, so it cannot be the cookable
  count. `raw_food_stacks` (food minus FOOD) is the stock the
  rules read; it still counts rotten/forbidden raw, which the
  game would refuse at dispatch — a cancelled cook fails
  honestly via the report scan, but the count itself cannot see
  it. A per-item cookable probe is a follow-up, not this track.
* **No per-item cook/brew permissions yet.** The kitchen-controls
  item (per-item cook/brew permissions) is a separate track; this
  track routes all cooking through manager orders and does not
  choose ingredients.
* **Diary / M1 driver untouched.** No diary, driver, or live-fort
  changes in this track.

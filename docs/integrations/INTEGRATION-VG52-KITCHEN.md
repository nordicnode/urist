# INTEGRATION.md — VG-52: kitchen controls

Branch: `track/vg52-kitchen-controls`, base `origin/main` `c1c7d5b`.
Offline track only — no live game touched, no live proof run. This
section is self-contained; the coordinator moves it to
`docs/integrations/INTEGRATION-VG52-KITCHEN.md` at merge time.

## The symptom

The Udibendok preflight (snapshot 238-09-04) found the drink chain
starved at its root: brewable 0, edible raw 0, drink 0, food 12.
The dwarves had eaten all 13 brewable plants raw. The loop had no
kitchen lever at all to intervene with — only the Kitchen workshop
building and cook/brew queue jobs; zero kitchen-plugin references
in the code (repo grep). Mikey's direction (2026-12-01 09:17 PT):
"the AI must have a way of turning off cooking for certain items
and enabling brewing and similar kitchen controls."

## Mechanism (verified live by the coordinator, 2026-12-01)

No assumption was re-derived here; the track builds on the
coordinator's live verification on the scratch fort (port 5001,
DFHack 0.47.05-r8, ~17:25–17:33 UTC):

- `dfhack.kitchen` exists with `findExclusion` / `addExclusion` /
  `removeExclusion(type, item_type, item_subtype, mat_type,
  mat_index)` — same 5 args. Documented in the bundled DFHack docs
  (`hack/docs/docs/dev/Lua API`, Kitchen module). `type` is
  `df.kitchen_exc_type.Cook` (=1) or `Brew` (=2); `item_type` is a
  `df.item_type`; the other three are numeric — the key is the
  ITEM's own fields.
- `findExclusion` returns -1 if absent, the vector index if
  present. `addExclusion` / `removeExclusion` return true on
  success, false on failure (e.g. adding an exclusion that already
  exists).
- State lives in `df.global.ui.kitchen`'s five parallel vectors
  (`exc_types`, `item_types`, `item_subtypes`, `mat_types`,
  `mat_indices`) — 0-indexed in Lua (a `#len` loop from 1 overruns;
  index 0..len-1).
- There is NO `kitchen` console command ("No help entry found for
  kitchen") and no kitchen.plug.so file — the Lua API is the only
  route.
- The scratch fort already holds 110 default exclusions, ALL Cook
  on SEEDS (item_type 52) — the vanilla seed-cooking ban; zero Brew
  exclusions by default.
- Keying verified against the game's own data: a real seed item's
  (SEEDS, -1, mat_type, mat_index) matched default row 93 (find
  returned 93). Full write cycle proven live: remove → vectors
  110→109, find → -1; re-add → vectors 110, find → 109 (same set
  restored). Scratch kitchen state was left exactly as found.
- Zero PLANT items existed on the scratch fort at probe time, and
  no plump helmet seed was found by material id — plant keys must
  be resolved from live PLANT items at runtime.

**Design-critical caveat:** kitchen exclusions forbid COOKING and
BREWING an item — they do NOT stop a hungry dwarf eating a plant
raw. The raw-eating loss is a supply/buffer problem (grow/gather
more, brew promptly), not a kitchen-exclusion problem. The planner
half pairs the lever with buffer management (K4 below), or it will
not fix the trigger case.

## The fix

### 1. Harness half — the lever

- `src/dfagent_harness/lua/act_kitchen.lua` — the write helper.
  PARAMS: `plant` (raw id, for messages), `plant_index` (index
  into `df.global.world.raws.plants.all`),
  `exc_type` (`'cook'`/`'brew'`), `enable` (bool). It validates
  PARAMS, finds one live PLANT item of the species in IN_PLAY and
  reads the exclusion key off the item's own fields
  (`getType` / `getSubtype` / `getMaterial` /
  `getMaterialIndex`) — never hardcoded, never guessed. With no
  live PLANT item it refuses (kind `precondition`) instead of
  writing a key the game would not match. It reads `before` via
  `findExclusion`, adds/removes, then reads `after` — the write is
  only trusted when the read-back agrees with the requested state.
  Idempotent: setting an exclusion that already exists (or
  clearing one already absent) succeeds without writing.
- `src/dfagent_harness/actions.py` — `set_kitchen_exclusion(client,
  plant, exc_type="cook", enable=True)`, in `ACTIONS` (so `act()`
  dispatches it) and `__all__`. Fail-fast validation first (bad
  plant / exc_type / enable are preconditions, nothing written),
  the plant raw resolved by the existing `probe_crop.lua`, then
  `_helper_or_fail` on `act_kitchen.lua`. Returns `before`/`after`
  as `{excluded, row}` and the key in `detail`.
- `src/dfagent_harness/lua/kitchen.lua` + `observe.py` — a new
  `kitchen` observe section (a FAST section: a ~110-row vector
  walk, no per-item work). It carries the total count, the
  seed-ban count (the vanilla default, one number), an `other`
  reconciling count, and the brewable-relevant rows only (PLANT
  exclusions whose plant raw defines a DRINK material — the only
  rows the planner's kitchen rules act on). The counts reconcile:
  `count == seed_cook_ban + len(brewable) + other`.
- `src/dfagent_harness/assembler.py` — `_kitchen(state)` renders
  the Kitchen section (counts + Cook/Brew-forbidden brewable
  lists, capped at 8 names each). A missing section renders as
  unavailable, never as "nothing forbidden" — a failed collect
  must not make the planner re-fire exclusions it cannot see. A
  malformed section degrades to the unavailable line, never a
  raise.
- `src/dfagent_harness/catalog.py` — NOTES for
  `set_kitchen_exclusion` (params, the raw-eating caveat, the
  live-item key rule, idempotency, example). Every action needs
  one (`test_every_action_has_an_example`).
- `src/dfagent_harness/diagnose.py` — a `kitchen` branch: no live
  plant → gather/grow it first; unknown plant → check the raw id.
- `src/dfagent_harness/postcondition.py` —
  `_check_set_kitchen_exclusion` (registered in `_CHECKS`): the
  kitchen section DOES carry this effect, so the verifier reads
  `state_after["kitchen"]["brewable"]` — present when forbidding,
  absent when clearing — instead of returning unverifiable like
  `set_farm_crop` (whose crop field the state does not carry).
  Missing section → unverifiable, never a silent pass.
- `docs/ACTIONS.md` — the action's mechanism entry (Lua-only
  route, no console command, no plugin).

### 2. Planner half — the policy (rule 2b1, `planner.py`)

Minimal, survival-first; `docs/PLANNER.md` carries the same list.
All four rules are gated on `not _last_dwarf_insane` like rules
2/2b. Helpers: `_brewable_plant_units` (brewable units per plant
raw id, from the stocks by_material list — the raw id is what the
action takes) and `_kitchen_excluded` ((plant, exc_type) pairs the
kitchen section reports).

- **K1 — protect the brew stock.** Drink ≤ warn, brewables in
  stock, a Kitchen that could cook them, and other food above
  critical: forbid cooking each brewable species
  (`kitchen:cook:<plant>`, priority 2 at critical / 3 at warn).
  The guard is `eat_now - brewable > FOOD_CRITICAL` — the
  exclusion fires only while other food exists. It never forbids
  cooking the last food when dwarves are starving. The Kitchen
  gate matters: with no Kitchen nothing can cook the plants, so
  the exclusion would spend a slot for no effect.
- **K2 — protect the food stock.** Food critical, drink NOT
  critical, and a Still that could brew them away: forbid brewing
  each brewable species (`kitchen:brew:<plant>`, priority 2). It
  never fires while drink is critical — drink protection outranks
  meal protection when both are critical; brewing is the drink
  supply.
- **K3 — clear a stale exclusion.** A Cook ban clears once drink
  is above warn; a Brew ban clears once food is above warn
  (priority 3). A ban that outlives its emergency would bar the
  kitchen from the plant forever. Only what the section actually
  reports is cleared — an unknown section clears nothing (fail
  closed). The forbid rules, by contrast, work off the stocks
  alone when the section is missing (the action is idempotent, so
  a re-fire costs one slot, never a wrong write).
- **K4 — buffer.** A still standing with 1–5 brewable plants
  (`KITCHEN_BUFFER = 5`, ~2 days of brewing at one Still) and
  drink ≤ warn: gather more (`kitchen:buffer:gather`, priority 3).
  Zero is rule 2's gather, not this rule's. The farm half is the
  existing crop rule (it plants the most-stocked brewable seed on
  any plot without a brewable crop) — K4 is the gather half for
  the thin-buffer case.

## Tests

`tests/test_kitchen.py` (new) + `tests/test_actions.py`
(FakeGame/FakeClient kitchen simulation) + 8 tests in
`tests/test_postcondition.py` (the new check) — 43 tests total,
14 subtests (the suite counts below include the pre-existing
tests in the touched files):

- `TestSetKitchenExclusion` (stubbed `_run_helper` /
  `_helper_or_fail`, test_farming.py style): forbid cook / brew
  happy paths (before/after rows, reason text, params passed to
  `act_kitchen.lua`), clear, already-excluded idempotency,
  unknown plant, no-live-plant refusal, and the malformed-input
  table (9 cases: bad plant/exc_type/enable — each a precondition
  refusal with the helpers never called).
- `TestSetKitchenExclusionEndToEnd` (through `act()` against the
  FakeGame, real `_run_helper`/`_helper_or_fail` + pause gate,
  fake Lua semantics for probe_crop/act_kitchen): forbid → clear
  round trip, idempotent re-fire, cook/brew independence, unknown
  plant, no-live-plant (cave wheat has a raw but no live item).
- `TestKitchenRules` (decide-level, fixture states): K1 fires at
  critical (priority 2, alongside the brew) and warn (priority 3),
  silent when drink healthy / no Kitchen / brewables are the last
  food / already excluded; K1 fires when both are critical but
  other food exists; K2 fires on food-critical + drink-ok, silent
  when drink is also critical / no Still; K3 clears each ban on
  recovery, keeps it while low, silent without a section (while
  K1 still fires off stocks); K4 gathers on a thin buffer, silent
  at 0, above the floor, and when drink is healthy; and a dead
  fort (0 citizens) stays silent (LP-21).
- `TestSetKitchenExclusion` in `tests/test_postcondition.py`
  (8 tests): forbid listed/absent/wrong-type, clear absent/still
  listed, no kitchen section → unverifiable, unknown exc_type →
  unverifiable, malformed enable raises.
- `TestKitchenSection` (assembler): missing → unavailable, vanilla
  default (110 exclusions, seed ban, no brewable forbidden),
  forbidden lists, 8-name cap (+N more), malformed section never
  raises, `assemble()` includes the kitchen section.
- `TestKitchenObserve`: `collect()` serves the kitchen section
  from kitchen.lua (count 110, seed ban 110, no brewable rows, no
  errors).
- Fixture: `tests/fixtures/observe-athelunol.json` gains the
  kitchen section (the vanilla default: 110 Cook-on-SEEDS, no
  brewable exclusions) so `test_top_level_sections` (every
  FAST_SECTION present) keeps passing.

## Verification (offline, this worktree)

- Full offline suite (AGENTS.md invocation, final tree):
  **3777 passed, 2 skipped, 13 deselected, 834 subtests passed**
  (2 min 39 s). The +43 tests over baseline are this track's:
  35 in `tests/test_kitchen.py` (7 action, 3 end-to-end, 18
  planner rules, 6 assembler section, 1 observe) + 8 in
  `tests/test_postcondition.py` (the new check); the +14 subtests
  are the 9-case malformed-input table and the 5-case malformed
  section table.
- `ruff check` on touched files: clean (ruff 0.17.6). (`ruff
  format --check` is not the repo gate — it also fails on
  untouched base files.)
- Baseline before the change (same invocation): 3734 passed,
  2 skipped, 13 deselected, 820 subtests passed (2 min 51 s).
- The one pre-existing test the new rules touched:
  `PlannerTickTests::test_tick_executes_top_decisions_and_backs_off`
  failed at first (K1 fired in its drink-2 fixture state, so the
  mocked `act` ran out of side_effects). The fix was in the
  product, not the test: K1/K2 now gate on the workshop that could
  consume the stock (Kitchen for cooking, Still for brewing) — with
  no Kitchen nothing can cook the plants, so the exclusion would
  spend a slot for no effect. The test passes unchanged.
- Two more suite-found gaps, both fixed in the product:
  `test_empty_fort_still_silent` / `test_dig_held_not_on_dead_fort`
  (LP-21: a dead fort decides nothing) — K2 fired on a 0-citizen
  state, so rule 2b1 now also gates on a living citizen
  (`s["citizens"] > 0`); and `test_every_action_has_a_check`
  (postcondition coverage) — the new action needed its own
  `_check_set_kitchen_exclusion` in `postcondition.py` plus the
  `ACTION_KWARGS` entry and a `kitchen` parameter on `_state()` in
  `tests/test_postcondition.py`.

## Live-proof bar (NOT run — for the coordinator)

On the scratch fort (which has the vanilla 110 seed exclusions
and no brewables in stock — the track's action needs a live PLANT
item, so the proof needs brewable plants first: gather or grow
plump helmets into stock, then):

1. Forbid cooking a brewable plant (`set_kitchen_exclusion`,
   plant MUSHROOM_HELMET_PLUMP, cook, enable True) executes
   `ok=True` with `after.row >= 0`; the kitchen section then
   lists it under Cook-forbidden brewables.
2. Queue a cook job at the Kitchen while the exclusion stands
   and verify the cook does NOT take the plant (the job takes
   another ingredient or waits), while a brew at the Still
   proceeds on the same plant.
3. Clear it (`enable False`) executes `ok=True` with
   `after.row == -1`; the kitchen section no longer lists it.
4. Drink rising on a harvest: with the exclusion in place and a
   still standing, brewable plants accumulate past the buffer
   floor (K4 stops firing) and a brew completes with drink rising
   — the Udibendok trigger case (brewable 0 → drink 0) in reverse.

## What this does NOT do

- Does not stop a hungry dwarf eating a plant raw — no kitchen
  exclusion can. The raw-eating loss is addressed by the buffer
  rule (K4) + the existing farm/gather paths, not by this lever.
- Does not change `queue_job`'s fail-fast, `materials.check_job`,
  the brew/cook rules, the backoff interval, or the action cap.
- Does not touch the live game, daemon, or saves (offline track).
- Does not add a `kitchen` console command or plugin — none
  exists; the Lua API is the only route, and the helpers use it.
- Does not resolve a plant key without a live item: with no PLANT
  item of the species in stock the action refuses instead of
  guessing a mat encoding.

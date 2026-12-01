# INTEGRATION.md — VG-53: gather fallback when the kitchen exists but has nothing to cook

Branch: `track/vg53-food-gather-fallback`, base `origin/main` `d7af388`.
Offline track only — no live game touched, no live proof run. This
section is self-contained; the coordinator moves it to
`docs/integrations/INTEGRATION-VG53.md` at merge time.

## The symptom

LP-26 Run B on the scratch fort (Udibendok, 239-11-03, coordinator
log 2026-12-01 ~19:27 UTC): Kitchen #15 built (decision 656,
ok=1), but cook attempts 657/676 fail ok=0 — "cannot queue cook x2
on building #15: material shortage — need 4 in total (2 distinct
food stacks each), have 0". Stocks: drink 0, food 0, brewable 0,
food stacks 0, edible raw 0. Jobs: 11 active, ZERO
GatherPlants/PlantSeeds/Harvest/cook/brew — dwarves hunt vermin,
drink water, sleep, craft, fish. Proven NOT slot starvation: the 67
deferred decisions are only expansion:dig (36) and production:bed
(31); no food/gather/meal/brew/kitchen decision is ever formed, so
nothing is being crowded out. The fort starves with a built kitchen
while the survival food rules never fire.

## Mechanism (code audit — no assumption re-derived)

### 1. Rule 2b is the root cause (`planner.py`, rule 2b)

The old critical branch was:

```python
if has_j and kitchen is not None \
        and _count_jobs(s, "PrepareMeal") == 0:
    cook x2 (goal food:cook)
elif kitchen is None and gather is not None:
    gather (goal food:gather)
```

With a kitchen built, the first branch always fires and the gather
branch — gated on `kitchen is None` — never can. The cook then fails
fast every tick (the fail-fast needs 2 distinct food stacks per easy
meal, `materials._FOOD_STACKS_2`, so a x2 ask needs 4 stacks;
`materials.check_job`: `per_job * (count + already_queued)`), and
the tick is spent. Cook-instead-of-gather, with the cook guaranteed
to fail. The warn branch had the identical shape (unconditional
cook x2), so the same fail-fast loop started one level earlier:
a x2 ask against 2–3 stacks fails exactly like a x2 ask against 0.

### 2. The drink rule's gather branch is structurally sound — the box is the blocker

Rule 2 (`planner.py`, ~1238–1286) DOES have a gather branch when
brewables are 0 (`elif gather is not None`, goal `drink:gather`),
and it never fired live either. The branch is correct; its input
is missing: `gather` is None. `gather` comes from the daemon's
`_derive_gather_box` (`daemon.py`), which returns None when there
are no unmarked BREWABLE shrubs, no shrubs at all, or the probe
fails — the box anchors ONLY on brewable shrubs (LP-4: the richest
cluster of unmarked brewable shrubs, scored by unmarked brewable
count). On Udibendok in late autumn (239-11-03, Opal) the probe
evidently finds no unmarked brewable shrub to anchor on. Which of
the three None-causes holds live (no shrubs / shrubs but none
brewable / probe failed) is UNVERIFIED offline — the coordinator's
live read must say which. The planner cannot fix the box: it must
never designate a stale/guessed box (LP-4, `planner.py:163-164`),
so the planner-side fix for the drink rule is to NAME the silence,
not to invent a box (see §"The fix", item 4).

### 3. The farm crop rule's precondition is correct — no change

Audited, not changed. The rule (`planner.py`, ~2249–2303) requires:
`farm_plots > 0`, a known season and `surface_z` (dig site's, else
the farm site's z), `construction_stage in (None, 3)`,
`"crop_index" in plot`, no brewable crop already set, and seeds of
an in-season crop on hand. Each gate checks out against recorded
live data:

- The "(built)" marker question is a misread of the rendering:
  `assembler.py` renders "(built)" ONLY for Workshops
  (`construction_stage >= 2` is built); every other building type
  renders as a count ("FarmPlot x4") by design. A FarmPlot never
  carries a "(built)" marker, so its absence says nothing about
  the plots' state.
- The stage gate is right: a recorded live buildings probe
  (`hidden_files/lever1-probe-redo/redo-probe-buildings.json`,
  9 buildings) shows built FarmPlots at `construction_stage: 3`
  and a fallow plot at `crop_index: -1, crop: None` — exactly the
  values the rule accepts. No recorded live sample shows a built
  plot at stage 2; if one ever appears, the `(None, 3)` gate would
  skip it — flagged as a live read-back item below, not changed
  on a guess.
- The silence on Udibendok is NOT explained by seeds (gate
  correction, coordinator live verification 2026-12-01 ~20:00
  UTC): the live snapshot still shows
  `PLANT:MUSHROOM_HELMET_PLUMP:SEED 50` in `by_material`, and a
  read-only dfhack-run probe of the four plots shows plot 5 at
  z49 (underground), `construction_stage: 3`, `crop_index: -1`
  (fallow) — a clean match for plump helmet (underground, all
  seasons, 50 seeds on hand). The coordinator's offline
  reconstruction of the live state fires the rule on plot 2/5
  whenever `dig_site` is present, and it dies only when
  `dig_site` is None. Yet the scratch journal holds ZERO farm
  decisions in 902 rows and ZERO farm events — the rule has
  never fired, and no backoff explains it (backoff needs a
  failure first; there is none on record). The live blocker is
  UNPINNED: candidates are a missing `surface_z` at
  farm-rule evaluation time despite dig decisions forming, or
  a live-state input the reconstruction missed. This track
  changes nothing in the farm rule; the silence is filed as
  open follow-up VG-54, not claimed as correct. (The
  `test_no_seeds_sets_nothing` lock still stands for the
  genuine no-seeds case.) The `surface_z` fallback (dig site,
  else farm site) is correct in code; whether `surface_z` is
  present live is part of the VG-54 follow-up, not verified
  here.

### 4. Rule 1d2 has the same deadlock shape

The no-able-worker rule's standing cook ("queue the meal now, it
stands for any recovery or the next migrant") also fired
unconditionally whenever a kitchen existed, and with 0 stacks it
can never run even after a recovery — the same fail-fast, the same
never-gather. Its gather branch already exists below the cook, so
the same one-line gate fixes it. (It did not fire on Udibendok —
able workers were present — but the shape is identical and the fix
is the same gate.)

## The fix

All in `src/dfagent_harness/planner.py` (+ tests). No daemon,
materials, action, or Lua change: the fail-fast is right and the
planner now asks only for what it will accept.

### 1. `_cook_affordable(summary)` (new, next to `_brew_affordable`)

Cook copies queueable right now: `(food_stacks - 2 * queued) // 2`,
floored at 0. Mirrors the fail-fast's own arithmetic
(`materials.check_job`: `per_job * (count + already_queued)`).
Queued copies are counted by the live job-type name
(`_count_jobs`, `type == "PrepareMeal"`), never the numeric
job_type — PrepareMeal is fixture 114 but live 115 (`JOB_SPECS`),
so a numeric count would drift. A malformed `food_stacks` reads
as 0 (never a phantom meal) and a missing jobs list as 0 queued.
This is the VG-47 brew-cap lesson applied to cook
(`_brew_affordable` is the twin).

### 2. Rule 2b — cook-or-gather (critical + warn)

- Critical: cook only when a kitchen exists, no meal is queued,
  and `_cookable > 0`, with `count = min(2, _cookable)` — the
  existing cook-first behavior when ingredients exist, capped so
  a x2 ask against 2–3 stacks lands one meal instead of failing
  fast. Otherwise, when no meal is queued and there is nothing to
  cook with (kitchen or not), gather at priority 2 — the old
  no-kitchen branch, with its `kitchen is None` gate removed. A
  meal already queued stays silent (it is in flight).
- Warn: the same shape at priority 3 — cook capped when stacks
  exist, gather when they do not. Gathering at warn instead of
  sliding to critical is the same deadlock one level down.
- Held-log: kitchen exists, no meal queued, nothing to cook, no
  gather box → a `log` decision (`food:gather:held`, priority 1,
  needs) carrying the numbers (eat_now, food stacks, kitchen id,
  no gather box). Journaled, never executed, never a slot — the
  dig-HELD shape — so the starvation block is named instead of
  leaving the tick empty. No held-log at warn: the fort is not
  starving yet, and the critical branch names it if it gets there.
  No held-log when there is no kitchen either: rule 4 owns the
  kitchen build there (stone >= 1), so the tick is not silent.

### 3. Rule 1d2 — the same gate on the standing cook

The cook gates on `_cook_affordable(s) > 0` with
`count = min(2, _cookable)` and falls through to the existing brew
/ gather branches when there is nothing to cook with. No new
behavior when stacks exist.

### 4. Rule 2 — the drink block is named, not fixed by guessing

When drink is critical, brewable is 0, and `gather` is None, a
`log` decision (`drink:gather:held`, priority 1, needs) names the
block (drink, no brewable plants, no gather box). The gather
branch itself is unchanged — it fires whenever a box exists.

### Interactions (checked, not assumed)

- Dedup: a tick where both `drink:gather` (P1) and `food:gather`
  (P2) fire on the same box collapses to one `designate_gather`
  (the sort-then-dedup keeps the first identical action+kwargs).
  No double designation.
- The VG-35 construction gate drops `designate_gather` while a
  sole able citizen has a pending construction — the new gathers
  go through the same gate as the old ones. The held-logs are
  `log` actions, so the gate does not drop them: the block stays
  named even while gathering is gated.
- `log` decisions spend no budget slot and never feed the loop
  detector (they `continue` before both), so a held-log every
  tick while the block persists costs one journal row, like the
  dig-HELD precedent.
- The relief `cook_step` (`stress_relief.py`) already gates on
  `food_stacks >= 2` — this track aligns rule 2b/1d2 with that
  precedent instead of inventing a new floor.

## Tests

`tests/test_planner.py`, new class `DecideFoodGatherFallbackTests`
(11 tests, 14 subtests) + the `_cook_affordable` import:

- The VG-53 repro: food 0 + kitchen built + 0 stacks + box →
  exactly one `food:gather` (P2, the box), zero `food:cook`.
- Same state, no box → exactly one `food:gather:held` (`log`,
  message == reason, names "0 food stacks" and "no gather box"),
  zero cook, zero gather.
- Cook-first preserved: stacks 9 → one `food:cook`, count 2, zero
  gather.
- Cook cap table: stacks 2/3 → count 1; 4/5/9 → count 2 (5
  subtests).
- Meal already queued → silent on all three food keys.
- Warn level: eat_now 10, 0 stacks → `food:gather` P3, no cook;
  stacks 9 → `food:cook` P3 count 2, no gather.
- Drink held-log: drink 0 + Still + 0 brewable + no box →
  `drink:gather:held` naming "no brewable plants" and "no gather
  box"; with a box → `drink:gather`, no held-log.
- 1d2: sole category-0 citizen + kitchen + 0 stacks + box →
  `food:gather`, no cook; control with stacks 9 → `food:cook`
  count 2.
- `_cook_affordable` malformed-input table (9 subtests): string /
  bool / None / float / negative stacks → 0; missing jobs list →
  `stacks // 2`; 2 queued meals hold 4 stacks; a non-PrepareMeal
  job holds none; a non-list jobs value reads as 0 queued.

Pre-existing tests that pin the audited behavior (unchanged, still
passing): `test_food_critical_kitchen_cooks`,
`test_food_critical_no_kitchen_gathers`,
`test_no_gather_box_no_drink_gather`,
`test_no_gather_box_no_food_gather`,
`test_no_seeds_sets_nothing` (farm silence with no seeds is
correct), `test_gate_drops_food_gather_too` (the VG-35 gate drops
the new gathers exactly like the old one).

## Verification (offline, this worktree)

- Full offline suite (AGENTS.md invocation, final tree):
  **3788 passed, 2 skipped, 13 deselected, 848 subtests passed**
  (2 min 42 s). The +11 tests / +14 subtests over baseline are
  this track's: 11 in `DecideFoodGatherFallbackTests`
  (5 of them carrying the 5-case cook-cap and 9-case
  malformed-input subtest tables).
- `ruff check` on touched files: clean (ruff 0.17.6).
  (`ruff format --check` is not the repo gate — it also fails on
  untouched base files.)
- Baseline before the change (same invocation): 3777 passed,
  2 skipped, 13 deselected, 834 subtests passed (VG-52 doc,
  same base `d7af388`). No pre-existing test needed changing:
  the cook-first tests pass unchanged (fixture food_stacks 9 →
  count 2, same as before).

## Live-proof bar (NOT run — for the coordinator)

On the scratch fort (Udibendok), which is the VG-53 vehicle — the
fort is at food 0 / drink 0 with Kitchen #15 built, so the
precondition is already live:

1. Read the live snapshot and name the gather-box cause: is
   `gather` None because the shrub probe finds no shrubs, shrubs
   but none brewable, or a probe failure? (The planner-side fix
   does not depend on the answer, but the follow-up does.)
2. With food 0, kitchen built, 0 stacks: the next planner tick
   emits `food:gather` (or `food:gather:held` if the box is None)
   and NO `food:cook` — the journal shows the deadlock decision
   replaced, not repeated.
3. If a gather fires: the `designate_gather` executes ok=1, a
   GatherPlants job appears, and food stacks rise above 0; the
   next tick then emits `food:cook` (count 1 or 2 per the cap) and
   the cook executes ok=1 — the VG-53 proof bar (gather fires,
   food rises, cook succeeds).
4. If the held-log fires instead (no box): the journal carries
   `food:gather:held` rows naming the block, and the daemon-side
   probe question (item 1) becomes the next track — the planner
   half is still proven (it names the block instead of cooking
   into the fail-fast).
5. Regression: on the live fort (food 317, stacks 172), rule 2b
   still cooks count 2 when a meal is wanted — no gather replaces
   a cook that has ingredients.

## What this does NOT do / known limitations

- Does not derive a gather box for food. The daemon's box anchors
  ONLY on unmarked brewable shrubs, so in a season with
  edible-but-not-brewable shrubs and no brewable ones, the food
  gather still has no box even after this fix. A food-anchored box
  (or a second, edible-anchored box) is daemon-side work and must
  keep the LP-4 rule — derived from a live probe, never a stale or
  guessed box. The November question (item 1 of the proof bar)
  decides whether that track is needed: if the probe finds shrubs
  but none brewable, it is; if it finds no shrubs at all, the fort
  waits on regrowth/migrants either way.
- Does not change `queue_job`'s fail-fast, `materials.check_job`,
  or the brew/cook rules' other branches.
- Does not fix the trend rule's (2b2) cook ask, which has the same
  uncapped shape on a different trigger (days-left, not levels):
  it asks for the trend count without a `_cook_affordable` cap.
  Follow-up, same one-line shape — left out of this track to keep
  the diff to the rules the live evidence names.
- The cookable count is a stack count, not an exclusions-aware
  count: a brewable plant under a VG-52 cook-forbid still counts
  as a food stack. The fail-fast shares the blindness, so planner
  and fail-fast agree (the bar this fix sets) — but whether the
  GAME then runs the cook when its only stacks are cook-forbidden
  is UNVERIFIED. If it refuses, the cook fails at the action, not
  the fail-fast, and the gather fallback does not engage (a meal
  is queued, so rule 2b stays silent). Worth a live read if a
  cook ever fails with stacks in stock.
- The fail-fast counts stacks, not distinct ingredient types.
  Whether the game itself demands distinct types for a meal
  (two stacks of one plant) is UNVERIFIED — the planner mirrors
  the fail-fast, which is the documented bar.
- FarmPlot stage-2 values: no recorded live sample shows a built
  plot at stage 2 (only stage 3). If a plot ever reports stage 2
  while built, the crop rule's `(None, 3)` gate would skip it —
  the live read-back should confirm the stage on the scratch
  fort's four plots along with their `crop_index` values.
- No-kitchen + no-box + no-stone stays silent in rule 2b (rule 4
  owns the kitchen build when stone exists; stone 0 is the dig
  chain's problem, not this track's). A failed jobs collect
  (`has_j` False) with a kitchen and stacks on hand also stays
  silent, exactly as before the fix — the cook still requires
  the jobs section (it must verify no meal is already queued),
  and the gather does not second-guess a collect failure.
- Held-logs fire every tick while the block persists (one journal
  row per tick, like the dig-HELD precedent) — noisier than a
  once-per-day note, but the journal is the record the loop
  detector and the coordinator read, and silence was the bug.

# Mood-spiral meal satisfaction (manager appointed) + siege use case — live proof

Track `track/mood-meal-siege`, 2026-12-14, VM scratch
`:194` / RPC 5094 (recorded HTTP 8894, no daemon), fresh copy
of `saves-clean/region2-00125-04-01-clean` as
`mood-meal-siege-clean` (`bringup.py` records the stack via
`teardown_scratch.py record`). Scripts: `bringup.py`,
`live_proof.py` (`meal`, `siege`). Logs preserved in
`~/workspace/df-agent-harness/scratch/mood-meal-siege/`
(`meal.log`/`meal2.log` exploratory runs, `meal3.log` final
meal run, `siege8.log` final siege run, `roast-test.log`).

All staging below is disclosed: stress levels, need focus,
hunger timers, item forbids, invader creation/teleport/kill
were written directly; everything else ran through the
harness's own `decide()` / `act()` / `ui.appoint_noble` paths
and real game mechanics.

## Meal leg — COMPLETE live (meal3.log, MEAL-OK)

The vg49-lp26-claim-mood proof passed no manager state to
`decide()`, so no appoint decision fired and its PrepareMeal
order sat unvalidated. This run passes the real nobles probe
every slice (daemon `_manager_present` semantics).

Staged: cohort 5407 äs / 5408 Rakust / 5409 Olon at stress
31187/category 1, EatGoodMeal focus −60000; non-cohort
hunger zeroed so they would not eat the meals first.

Live sequence, ticks 101323→113940:

- Slice 1: `decide(manager=False)` emitted
  `nobles:manager` + `needs:meal:kitchen`; äs 5407 appointed
  manager via `ui.appoint_noble` (ok, read back), kitchen #8
  built at [98,105,175].
- Office chain: `ensure_manager_office` ok=True — "manager
  #5407 needs no office yet: 7 citizens (< 20)" (the fix
  below; pre-fix it queued a chair, waited 600 ticks and
  failed, twice, in meal.log/meal2.log).
- Slice 2: `food:cook` manager order #0 PrepareMeal x2.
  Slice 5 (tick 105006): ORDER-VALIDATED — PrepareMeal job
  89, worker 5412, at the kitchen. Validation with no office
  at population 7, live.
- Orders re-fired while the need stayed deep (order #1 after
  #0 completed); meals reached 15 units, 5 of them
  >20☼/unit ("good").
- Hunger staged (40000), raw edibles and cheap meals
  (≤20☼/unit) forbidden (disclosed), cohort ate the good
  meal: EatGoodMeal focus −60000 → **+394 / +395 / +394**
  (slice 21, tick 113940). MEAL-SATISFIED, MEAL-OK.
- Crimes 0→0, category 1 held for the whole cohort, mean
  stress level 31187→31238 (**+51** over ~12.6k ticks).
  Need satisfaction and category stability proven; the
  stress level still did not fall in-window.

### Value gate found live (exploratory runs)

In meal2.log the cohort ate prepared meals (FOOD 10→7
units, hunger timers reset) and EatGoodMeal focus did not
move: those biscuits were 12☼/unit. Wiki Personality need:
eating a good meal = "a meal worth over 20☼" or a preferred
food. Relief cooking therefore only satisfies the need when
ingredient/quality value crosses the threshold; on cheap
ingredients it re-orders indefinitely (each order is real
food, so this is a satisfaction gap, not a stall). Meal-kind
probe (roast-test.log): a manager order with item_type FOOD
/ item_subtype 2 (roast; this world's raws biscuits 0, stew
1, roast 2) dispatched a PrepareMeal job carrying subtype
2, but output was still subtype-0 biscuits (14 and 22☼/unit)
— order subtype does not select meal kind on this route.
Recorded in docs/KITCHEN.md.

## Fix: ensure_manager_office below population 20

Wiki Position token: MANAGE_PRODUCTION office validation
starts at population 20. Live pre-fix (meal.log, meal2.log,
7 citizens): `ensure_manager_office` queued a chair, no
CHAIR item landed within 600 ticks, action failed — while
the PrepareMeal order validated and dispatched anyway. The
planner's office chain stays armed on failure, so every
fresh fort burns a decision slot (and queues chairs) on an
office it does not need yet.

Fix: `probe_nobles.lua` also returns the living-citizen
count (status.lua definition: insane count, ghosts/dead do
not); `ensure_manager_office` returns ok with
`office_required=False` when citizens < 20. An unreadable /
malformed count falls through to ensuring (never to
skipping). Tests in `tests/test_actions.py`
(`test_below_20_citizens_needs_no_office`,
`test_at_20_citizens_office_still_ensured`,
`test_malformed_citizens_falls_through_to_ensure`; fixtures
are the live-observed 7-citizen shape). Live-verified in
meal3.log slice 1 (above).

## Siege leg — detection/route/verify COMPLETE, staged approach (siege8.log, SIEGE-OK)

Fresh clean base, baseline tier none, 7 citizens. Staged:
3 real units via `modtools/create-unit` at (24,156,179),
flagged `active_invader` (the units.lua hostile classifier).

- Detection: collect hostiles + `military.assess_threat`
  tier **far**, nearest 73 tiles, tick 101323.
- Route: `decide()` emitted `threat:shelter_burrow` +
  `threat:shelter_alert`; both executed via `act()` ok —
  Shelter burrow id 0 rect [95,93,175]-[99,97,175], civilian
  alert raised (civ_alert_idx 2).
- Citizens inside the burrow bbox: 6/7 → **7/7** by slice 3
  and held.
- Staged units have no army controller and do not approach
  (live siege3.log: nearest held ~105 for 9 slices), so
  invaders were teleported beside the shelter (disclosed,
  r2-30 precedent): tier **near**, nearest 7 tiles, tick
  104862, citizens still 7/7 inside.
- Siege lifted by killing the invaders (disclosed):
  `decide()` emitted `threat:shelter_stand_down`, executed
  ok, alert lowered to Inactive, tier none, hostiles 0.
- Survivors counted: **7/7**. SIEGE-OK.

Two scratch DFs aborted right after create-unit at edge
tiles during earlier attempts (siege4/siege6 logs); the
final run used an interior tile. Not investigated further.

## Verdicts

- **Meal satisfaction with manager appointed: PROVEN live.**
  Appoint → validate → dispatch → cook → eat → focus reset,
  with the >20☼/unit value gate identified. USE_CASES row 3
  updated, still **Partial**: mean stress rose +51 in-window,
  so "stress trend falls" is not met; category-0/sole-citizen
  recovery and PrayOrMeditate remain open. LP-26/VG-49 stay
  OPEN.
- **Siege use case: detection/route/verify PROVEN live**
  with real invader units (far detection, shelter route
  executed, 7/7 inside, near tier, stand-down, survivors
  7/7). Approach and lift were staged; a **natural army
  invasion event** (`invasion` bus event from a real army)
  and a natural siege-through remain **UNVERIFIED** (R2-35).
  USE_CASES row 4 updated to say exactly that.
- **Office fix: live-verified** (meal3.log) + offline tests.

## Suite / ruff / self-review

Offline suite (exact AGENTS.md invocation): **9360 passed,
2 skipped, 13 deselected** (suite2.log; first run cut at 34%
by a runtime restart, rerun complete). Ruff clean on touched
files. Pre-push self-review done: malformed citizens count
(str/bool/float/negative/absent) falls through to ensuring,
pinned by tests; no new endpoint; docs updated in same
change (USE_CASES rows 3-4, KITCHEN.md meal-kind probe,
HANDOVER entry). One residual named: at population crossing
20 after an early appoint, the planner office chain is
already cleared — task:cook's internal office ensure covers
the cook route (pre-existing manager-office-ensure design).

## Teardown

Final stack (DF pid 45945, Xvfb pid 45930, :194/5094/8894):
`teardown_scratch.py teardown --stack
scratch/mood-meal-siege/stack.json` → DF SIGKILLed, Xvfb
SIGTERM exited, "stack 'mood-meal-siege' is DOWN (all pids
gone, ports free)", rc=0; `check` rc=0. Earlier stacks on
the same display/ports were each torn down the same way
between runs. Main DF untouched.

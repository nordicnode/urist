# VG-49/LP-26 claim leg + mood-spiral recovery — live proof

Track `track/vg49-lp26-claim-mood`, 2026-12-14, VM scratch
`:192` / RPC 5092 (recorded HTTP 8892, no daemon), DF pid 6129,
Xvfb pid 6115, fresh copy of
`saves-clean/region2-00125-04-01-clean` as `vg49-claim-mood-clean`
(`bringup.py` records the stack via `teardown_scratch.py record`).
Scripts: `bringup.py`, `live_proof.py` (`claim`, `probe`,
`recovery [minutes] [tick_budget]`). Logs preserved in
`~/workspace/df-agent-harness/scratch/vg49-claim-mood/`
(`claim.log` pre-guard death run, `recovery.log` first partial
run, `recovery2.log` completed run).

All staging below is disclosed: stress levels, need focus, and
labors were written directly; everything after staging ran
through the harness's own `decide()` / `idle_hands_step()` /
`act()` paths and real game mechanics.

## Root cause found first: dismiss_current killed DF

Three scratch DFs died on this track at the first unpause after
a watch step; the lp26-vg49-relief claim leg died the same way
and was attributed to memory pressure. That attribution was
wrong. Isolation, live 2026-12-14: plain unpause survived;
`dismiss_current()` on playable `dwarfmode/Default` returned
`dismissed=True, removed=True`, screen `viewscreen_dwarfmodest`
— it had dismissed the game screen itself — and DF died on the
next unpause. `advance()` classified first, but `dismiss_current`
had no allowlist guard of its own, so any direct caller could
dismiss a non-dialog screen.

Fix (`dialogs.py`): `dismiss_current` classifies `focus_before`
via `classify_focus` and refuses anything not dismissable —
no Lua runs, audit returns `refused=True` with kind and reason.
Pinned offline in `tests/test_dialogs.py`
(`test_dismiss_current_refuses_non_dismissable_screens`:
dwarfmode/title non-modal, topicmeeting undismissable, unknown,
None; asserts no Lua runs). After the guard, the claim leg
below completed on the same fort.

## Claim leg — COMPLETE live (2026-12-14 16:23–16:25 UTC)

Staged: 5411 Zulban Rithgemesh + 5407 äs Oslanlumash at stress
100000 / category 0, labors BREWER/HERBALIST/PLANT/COOK;
HERBALIST off everyone else. So the only HERBALIST holders
were category-0 dwarves who take no work jobs (VG-49).

- `designate_gather` marked 25 shrubs; 19 GatherPlants jobs
  spawned, ids 87–105, all waiting.
- Drink2 #83/#85/#86 and Fish #84 suspended so mass idleness
  held: `{'idle': 5, 'adults': 5}`.
- `idle_hands_step` read **0 HERBALIST holders (want 4)** —
  the category-0 holders did not count — and toggled HERBALIST
  on able Rakust Cattenaval 5408, `ok=True`.
- `decide()` labor-strip (rule 1h2) emitted and executed 6
  strips; the breaking pair read back COOK only; then silent.
- Watch slice 0: able 5408 held job `GatherPlants id 88 pos
  [95,96,175]`; claimant list `[(5408, 'GatherPlants', 88)]`.

Output: `CLAIM-OK able dwarf 5408 claimed GatherPlants job 88
(was waiting, holders were category-0 only); breaking labors
stripped to COOK`.

This closes the claim leg the relief track had to cut: holder
counting excludes category-0, the toggle lands on an able
dwarf, and the able dwarf actually claims the waiting job.

## Relief-side holder copies (code, offline-pinned)

The relief track's exclusion missed two copies:
`stress_relief._has_labor` (COOK/construction) and
`slab._has_labor` (MASON/DETAIL) excluded only insane holders,
so a sane category-0 COOK/MASON holder read the multi-dwarf
meal/slab lever as staffed while queued work sat handless.
Both now exclude category 0 (category 1 counts; unreadable
stress fails closed to category 0). Relief candidates prefer
an able dwarf over a breaking one; category 0 only as
sole-citizen fallback; craft toggle redirects from a breaking
neediest/holder to the neediest able dwarf; a sole breaking
holder with nobody lacking the labor falls through to
build/order. Tests: `TestHasLaborBreaking` in
`tests/test_lp26_stress_relief.py`, breaking-holder test in
`tests/test_lp13_slab.py`. Existing "sane holder" fixtures
were corrected to the live-observed äs stress 286/category 3
(they had inherited Logem's 100000/category 0).

## Overlapping workshop-site claims (code, live-found)

First recovery run: derived workshop sites `(97,104,175)` and
`(97,103,175)` overlap as 3x3 footprints. Craft relief took
the first, meal relief the second in the same tick, and the
kitchen build failed site-not-free on the craftsdwarf
workshop's tiles. `planner._first_free_site` excluded only
exact claimed origins. Fix: claimed footprints carry
width/height (default 3x3); a site is excluded if its 3x3
footprint overlaps a claimed footprint on the same z. Tests:
`TestFirstFreeSiteOverlap` in `tests/test_planner.py` (4
tests). Second run built the kitchen at a re-derived site
without collision.

## Mood-spiral recovery leg — PARTIAL, honest limits

Category-1 band probed live (paused, restored):
`CAT1BAND lo=25000 hi=49750` (scan step 250); staging level
31187 read back category 1. Category map: level 25000–49750
reads category 1, 50000 reads category 0.

Staged cohort 5408/5409/5410 at level 31187/category 1 with
Socialize/CraftObject/EatGoodMeal focus −60000 where present
(5408 has no Socialize need, 5410 no EatGoodMeal need), COOK
off the cohort; breaking pair 5411/5407 stayed category-0
COOK-only. Two runs on the same fort; the second re-staged
level/focus after the site-overlap fix (disclosed). Completed
run: ticks 115048→140917 (~25.9k ticks, 18 min wall),
`decide()` + `act()` top-4 per slice, sites re-derived per
slice (daemon-style).

What the harness did, live:

- Meeting area zone #8 created at (95,108,175) 3x3 (run 1).
- Craftsdwarf workshop #9 built at [98,105,175]; make_craft
  queued twice (jobs 119, 123); cohort MakeCrafts claimed and
  completed — CraftObject focus reset from −60000 to positive
  for all three (5409/5410 by slice 1, 5408 by slice 5 at
  +395).
- Socialize focus reset −60000 → positive for 5409 (+378,
  slice 1) and 5410 (+394, slice 3) via the meeting area.
- Kitchen workshop #10 built at [98,102,175] (run 2, after
  the overlap fix); `food:cook` placed manager order
  PrepareMeal x2. The order did not complete in the window:
  no PrepareMeal job existed when probed, able COOK holder
  5412 (stress −55) sat jobless — the order sat unvalidated
  (proof passed no manager state, so no appoint-manager step
  ran; a daemon run appoints first). EatGoodMeal focus stayed
  ≈−60370; cohort were eating raw food (Eat jobs) at the end.
  Meal leg: route reached order placement, not satisfaction.
- Beds queued (production:make_bed x3, three times).

Outcome over the window:

| dwarf | level start→end | category | soc | craft | meal |
|---|---|---|---|---|---|
| 5408 Rakust | 31187→31742 (+555) | 1→1 | — | −60000→+80 | −60000→−60370 |
| 5409 Olon | 31187→31596 (+409) | 1→1 | −60000→+384 | −60000→+50 | −60000→−60370 |
| 5410 Lòr | 31187→31160 (−27) | 1→1 | −60000→+307 | −60000→+353 | — |

Mean level 31187→31499 (+312). **Stress did not fall.**
Category held at 1 for the whole cohort (nobody crossed to
category 0), no cohort mood, but the level trend is flat-to-
rising: satisfied craft/socialize needs did not offset the
unmet meal need and the fort's other stressors in ~26k ticks.
Stress recovery at this depth is a multi-season process; this
window proves need satisfaction and category stability, not
level recovery.

The breaking pair was not recovered: Zulban 5411 suffocated
during the window (gamelog: "I've been injured badly. There
is no hope!" → "has suffocated"), crimes went 0→4 (tantrum
assaults; cohort moods stayed none), äs 5407 ended at stress
99945/category 0, COOK-only, jobless. Category-0 dwarves
still take no work and no relief lever reaches them beyond
the labor strip; that half of LP-26 stays open.

Side observation: `production:loom` failed 41 times in run 2
("no citizen holds WEAVER") — `decide()` kept proposing it
every slice. The daemon's goal-key backoff would throttle
this; the proof loop has none. Not fixed here; noted for the
planner backlog.

## Verdicts

- **Claim leg: PROVEN live.** Category-0 holders don't count,
  toggle lands on able dwarf, able dwarf claims the waiting
  job, breaking labors stripped to COOK.
- **Mood-spiral use case (USE_CASES row 3): still PARTIAL.**
  Detection, relief routing, need satisfaction (craft,
  socialize), and category-1 stability proven live end to
  end; stress-level trend did not fall in-window and tantrum
  crimes occurred (from the unrecovered category-0 pair), so
  the row's verification bar ("stress trend falls, no tantrum
  crime") is not met. Row updated to cite this proof with the
  limit stated; not closed.
- **LP-26 / VG-49: stay OPEN.** Remainder: PrayOrMeditate has
  no route; sole-citizen/category-0 recovery unproven (the
  pair here was stripped but not recovered; one died);
  meal-leg satisfaction needs a manager-appointed run.

## Teardown

`teardown_scratch.py teardown --stack
scratch/vg49-claim-mood/stack.json` → DF 6129 SIGKILLed,
Xvfb 6115 SIGTERM exited, "stack 'vg49-claim-mood' is DOWN
(all pids gone, ports free)", rc=0. `check` rc=0. Ports
5092/8892 free, display :192 free. Main DF (pid 25389,
third_party tree) untouched.

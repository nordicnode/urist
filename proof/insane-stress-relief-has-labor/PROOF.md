# PROOF — insane-stress-relief-has-labor: an insane COOK / construction holder must not count as hands for relief

Branch: `track/insane-stress-relief-has-labor`, base `origin/main`
(278229a). Worktree:
`/home/hatch/workspace/df-agent-harness-worktrees/insane-stress-relief-has-labor`.
Do NOT merge — coordinator gates and merges. Deploy waits for wake.

## The hole (verified in the code)

`stress_relief._has_labor` (`src/dfagent_harness/stress_relief.py:341`)
returned True when ANY citizen held the labor — no insanity filter,
no category read. Its callers:

- `stress_relief.py:449` and `:685` — construction-labor check in the
  craft / kitchen relief steps: if the only holder of the
  construction labor is insane, the step reads "labor held" and never
  toggles it onto a sane dwarf, so the workshop never gets its build
  toggle.
- `stress_relief.py:727` — `if not _has_labor(citizens, COOK_LABOR)`:
  if the only COOK holder is insane, the meal-relief toggle never
  fires — the needy dwarf starves while the rule thinks a cook
  exists.

## The fix

`_has_labor` now skips citizens carrying an insane mood (LP-21: mood
5/6/7 Melancholy/Raving/Berserk), using the module's existing
module-local `_is_insane` — no new copy of the mood sets, no
shared-helper refactor (stays flagged-not-done, per the brief).
A missing or malformed mood reads as sane (fail-open, like
`_is_insane` and `planner._is_mood_insane`): an unreadable record
must never silently drop a dwarf from relief. The `craft_step`
docstring now says "no sane citizen holds the labor"; the
`labor_toggle` reason strings still say "nobody holds <LABOR>" —
that now reads as "no sane citizen holds it", which is the relief
semantics, and STRESS.md §2.5 records the corrected contract (new
bullet). When no sane citizen qualifies, the step stays silent (the
existing no-candidate behaviour) instead of toggling the insane
holder — the toggle would fail "no such citizen" at execution
(act_labor.lua is sane-only).

Out of scope, untouched (other tracks' jobs): `idle._holders`
(`idle.py:342`), `suspended_job._labor_holders`
(`suspended_job.py:565`), `military.py:877`.

## Live proof — scratch forts, real insane dwarves

Stack (all free at start, verified by inventory): Xvfb :118, DF RPC
5018, daemon HTTP 8803, DF dir
`scratch/insane-stress-relief-has-labor/df`, daemon state dir
`scratch/insane-stress-relief-has-labor/state`. Neighbouring stack
left untouched: insane-dig-allowed (:116/5016, DF 2431, Xvfb 2395).
Live S2 daemon/fort and the year-run-336 stack (both on Mikey's
asleep machine) never touched. The game stayed paused throughout
every run; 0 decisions were executed (every relief step below ran
in-process on live records; the daemon only served snapshots, loop
paused).

Starter: `scratch/insane-stress-relief-has-labor/start_scratch.py`
(the insane-holder-counts starter, renamed and re-ported);
verifier:
`scratch/insane-stress-relief-has-labor/verify_has_labor.py`
(`--phase before|after --fort 129|clean|gen2`,
`--compose-129/--compose-sane` for the composed runs, no game
needed). Before-phase runs import the main repo `src`
(`ISRH_SRC`), after-phase runs import the worktree `src`; the
before/after difference is exactly the changed pure function.

### The live gap, stated plainly

No available save presents the case: neither live insane dwarf
holds COOK, MASON, or CARPENTER.

- **Fort 1: region2-00125-04-12-00129-07-03 (Logem).** Live on load:
  **Logem Uzolònul, id 5073, mood 6, mood_name "Raving", stress
  100000/category 0, profession expedition leader, labors
  [BREWER, HERBALIST, MINE, PLANT], idle, sole living citizen**,
  drink 25, food 325, wood 83. CraftObject focus -73600, EatGoodMeal
  focus -29440 (both deeply unmet). Workshops: Carpenters 1, Still 1.
- **Fort 2: gen2-region7-00332-0-00334-05-23 (Fikod).** Live on load:
  **25 citizens; Fikod Mistêmseng, id 4070, mood 6, mood_name
  "Raving", stress 54111/category 0, profession Miller, idle** —
  the only insane citizen. **Fikod holds MILLER + hauling only**
  (no COOK/MASON/CARPENTER, no MINE/BREWER/HERBALIST/PLANT).
- **Fort 3: clean base region2-00125-04-01.** Live: **7 citizens,
  all sane (mood -1/none), category 3**. COOK [5412 Mestthos
  Zassezuk], MASON [5408 Rakust Cattenaval], CARPENTER [5410 Lòr
  Mebzuthkin].

So the live `_has_labor` values are identical before/after on all
three forts (the fix changes nothing where no insane holder exists),
and the behaviour is pinned on composed live records instead — the
brief's accepted shape.

### Live checks (identical before/after — the gap, not a regression)

| Check | BEFORE | AFTER |
|---|---|---|
| 129 `_has_labor` COOK / MASON / CARPENTER | False / False / False, holders [], insane_holders [] | identical |
| 129 `craft_step` / `cook_step` on the live summary | None / None (sole citizen insane → no sane candidate; the build toggles stay silent) | identical |
| Clean `_has_labor` COOK / MASON / CARPENTER | True [5412] / True [5408] / True [5410], insane_holders [] | identical |
| Clean `craft_step` / `cook_step` on the live summary | None / None (no deeply unmet need on the clean fort) | identical |
| Gen2 `_has_labor` COOK / MASON / CARPENTER | True [13526] / True [13522, 684] / True [13524, 6043], insane_holders [] | identical |
| Gen2 `craft_step` on the live summary | labor_toggle WOOD_CRAFT on Udib Kinrigòth (13521, sane, CraftObject focus -67910) | byte-identical |
| Gen2 `cook_step` on the live summary | manager_order_create PrepareMeal x2 (kitchen #2 idle, 38 raw food stacks, worst EatGoodMeal focus -52860) | byte-identical |

### Composed checks (the decisive pair)

Logem's live 129 record with ONE labor token added (a plain enum
value; mood/id/name/stress/needs are the live ones) plus the sane
clean-base citizen **äs Oslanlumash, id 5407**, whose live record
lacks COOK/MASON/CARPENTER and whose live needs (CraftObject -6035,
EatGoodMeal -1207) are carried as collected — nothing about the sane
record is staged. The only staged field in each check is the one
token on Logem's record.

| Check | BEFORE (unfixed base) | AFTER (fixed) |
|---|---|---|
| Meal COOK (kitchen exists, Logem sole COOK holder) | **manager_order_create PrepareMeal x2** — a meal is ordered that nobody can cook (Logem takes no orders) | **labor_toggle COOK on äs Oslanlumash (5407)**, `labor:COOK:5407` |
| Craft build MASON (no workshop, stone 3) | **build_workshop craftsdwarf** — the build step fires with no working mason | **labor_toggle MASON on äs Oslanlumash (5407)**, `labor:MASON:5407` |
| Craft build CARPENTER (no workshop, wood 85) | **build_workshop craftsdwarf** — same, no working carpenter | **labor_toggle CARPENTER on äs Oslanlumash (5407)**, `labor:CARPENTER:5407` |
| Kitchen build CARPENTER (no kitchen, wood 85) | **build_workshop kitchen** — same, no working carpenter | **labor_toggle CARPENTER on äs Oslanlumash (5407)**, `labor:CARPENTER:5407` |
| Insane-only COOK (Logem alone, kitchen exists) | manager_order_create PrepareMeal x2 | **None** — silent, never toggles the insane holder (existing no-candidate behaviour) |

### Recording notes (honest)

- The first gen2-after run got a partial snapshot (0 citizens —
  the collect's status section timed out) and was discarded; the
  re-run completed on attempt 2 (date 334-05-23, 25 citizens,
  errors []). The 129 collect is slow (26–36 s) but completed
  first try on both phases. The flakiness is in `observe.collect`
  on these forts under load, not in the changed code (observe.py
  is identical between the trees).
- Logem's live focuses on this load (-73600 / -29440) differ
  slightly from the 2026-11-30 fixture values (-70330 / -28132):
  needs drift between loads; both are deeply unmet, and the
  composed checks use the live-collected values.

## Verification

- Offline suite (exact AGENTS.md invocation): **7577 passed, 2
  skipped, 13 deselected, 1700 subtests passed** (339 s). Touched
  files alone: 648 passed, 152 subtests (re-run after the final
  comment-only edits).
- `ruff check` clean on both touched code files.
- New tests (13): `TestHasLaborInsane` in
  `tests/test_lp26_stress_relief.py` — direct `_has_labor` table
  (insane holder does not count, sane holder counts, insane +
  sane counts, mood-name-only, malformed mood reads sane,
  malformed input), the VG-49 drift test (local mood sets ==
  planner's), and 6 step tests (craft MASON / craft CARPENTER /
  cook COOK / kitchen CARPENTER toggles fire on the sane dwarf
  when only the insane dwarf holds the labor; insane-only
  holding COOK / MASON stays silent).
- Fail-on-base check: with `src/` stashed to the base, **10
  failures (7 test methods plus all 3 subtests of the direct
  insane-holder table)**; the 5 passing methods pin
  conventions, not the fix (sane-holder counts, insane+sane
  counts, malformed mood reads sane, malformed input, VG-49
  drift — the drift test passes because the mood sets
  themselves are unchanged). The stash was popped and the fix
  re-verified after.
- Pre-push self-review: SELF-REVIEW.md in this directory (the
  root SELF-REVIEW.md was not touched).

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/insane-stress-relief-has-labor/stack.json` exit 0 on each
of the three lifecycles, final `check` exit 0 — all PIDs gone,
ports 5018/8803 free, :118 socket gone. Lifecycle PIDs: 129
daemon 33721 / DF 33284 / Xvfb 33271; clean daemon 35668 / DF
35142 / Xvfb 35129; gen2 daemon 38110 / DF 37528 / Xvfb 37515.
Neighbouring stack left running untouched (:116
insane-dig-allowed).

## Copies of the LP-21 rule (drift audit)

No new copy added: `stress_relief` already carried its
module-local `_is_insane` + mood sets (used by
`worst_need_focus` / `_neediest_without_labor`); this track
reuses it in `_has_labor` and adds the VG-49 drift test
against planner's sets (the pattern from slab /
suspended_job). The shared-helper refactor stays
flagged-not-done, deliberately not attempted here, per the
brief.

## Open items / notes for the coordinator

* Deploy waits for wake, per the brief (Python-only change; no
  Lua touched, so no per-call reload question).
* No keystrokes, no dialog changes, no live deploys, no
  spending, nothing sent/posted as Mikey, no deletions.
* The remaining same-class sites stay with their own tracks:
  `idle._holders`, `suspended_job._labor_holders`,
  `military.py:877` — none touched here.

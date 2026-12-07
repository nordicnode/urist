# PROOF — brewable-units-reasons-kitchen-names

Track: `track/brewable-units-reasons-kitchen-names`
Base: origin/main `c5eb3ce`
Scratch stack: Xvfb `:107` (PID 45720), scratch DF PID 45832
(`scratch/brewable-units-reasons-kitchen-names/df`, RPC 5010),
scratch daemon PID 47377 (HTTP 8795, state dir
`~/.config/df-agent-harness-scratch-brewable-names`, loop PAUSED
throughout except the stage-5 brew run, re-paused at the end).
Clean base `region2-00125-04-01` (Erushtathtat), 7 citizens.
Stack file: `scratch/brewable-units-reasons-kitchen-names/stack.json`.

## 1. The live "8 brewable plants" citation — verdict: UNPROVABLE

Surviving evidence (no live journal copy exists on the VM):
- Coordinator log 13909/13923 + `thirst-death-diagnosis-brief.md`:
  live S2 decisions 1435/1437/1439/1441 (llm:deepseek-v4-flash,
  ok=1, queue_job brew) each cite "8 brewable plants and 22 empty
  barrels", vs the harness count at tick 64523: 3 brewable plants
  (1 stack), 23 empty barrels.
- `world.db` + `journal.db` live on Mikey's machine, which is
  asleep and unreachable. No S2 journal/snapshot copy exists on
  the VM (checked: the only `journal.db` files on the VM are
  `r2-21-farming/state/` and `pfra-farming/state-a|b/`, unrelated
  forts). The per-tick snapshots the model read at decisions
  1435–1441 are gone with the journal.

Candidate sources, each consistent with the surviving numbers,
none provable without the journal:
- (a) LEADING: the old units-first Stocks head line. The code
  deployed on S2 at the time (pre-`73b48a9`, deployed ~06:22 UTC
  2026-12-05; the decisions predate the pause) printed
  "brewable plants 8 (N stacks)" when units were 8, plus
  "empty barrels 22" — the exact phrasing the model paraphrased.
  The stock could genuinely have been 8u at the decision ticks
  and fallen to 3u (1 stack) by tick 64523 as the queued brews
  consumed 2 stacks (8u in 3 stacks minus 2 brewed stacks =
  3u in 1 stack); barrels 22 -> 23 via a drink consumed freeing
  a barrel. The citation may have been TRUE at read time and
  merely stale by count time. The parent track already fixed
  this mechanism: the head line is now stacks-led
  ("brewable plants 3 stacks (12 plants; 1 stack = 1 brew)"),
  so "brewable plants 8" can no longer be printed.
- (b) Kitchen name-count: the Kitchen section lists up to 8
  brewable names (cap, `assembler.py:_kitchen`); if S2 had 8
  cook-forbidden brewable species, counting names yields "8".
  The live Kitchen section at those ticks is gone with the
  journal, so this cannot be confirmed or excluded. The
  mechanism itself is proven live below (§3): names persist
  with 0 units in stock.
- (c) RULED OUT as the source: planner rule reasons
  (incl. the trend reason `survival.py:644` "with {brewable}
  brewable plants and {barrels} empty barrels"). Under decider
  llm the rule engine runs only as fallback; History renders
  decision summary + outcome, never the reason text
  (`assembler._history` -> `_decision_summary` /
  `_decision_outcome`); the M4 fallback notice names only the
  error class, never a rule reason. The model never saw those
  reason strings on a normal tick.
- (d) RULED OUT: the model echoing its own prior citation —
  same History argument as (c); its prior reasons are not
  rendered anywhere it reads.

What would prove it: `journal.db` rows for decisions
1435/1437/1439/1441 (tick + full reason text) plus the snapshot
text (Stocks head + Kitchen section) at those ticks — all on
Mikey's machine, retrievable when it wakes. Until then the "8"
stays unproven, not wrong.

## 2. Stock-class split — verified live (right)

Clean base, live collect (`state-1.json`): 12u PLUMP_HELMET in
3 stacks, 0 rotten, 0 forbidden, 2 empty barrels, drink 38.
Forbidding the 3 PLANT items live (ids 643, 676, 677; stacks
2+5+5=12u) moved the whole population at once
(`state-4-forbidden`): brewable_units 12 -> 0, brewable_stacks
3 -> 0, brewable_forbidden_stacks 0 -> 3, rotten 0. The Stocks
head read it correctly: "brewable plants 0 stacks (0 plants;
1 stack = 1 brew), unusable brewable stacks: 3 forbidden —
gather fresh plants, 0 more brews possible (fort-wide)".
Units and stacks are the same population (`stocks.lua`:
rotten/forbidden items never reach `by_material` units NOR
`brewable_stacks`), so they can never contradict each other.
Unforbidding restored 12u / 3 stacks / 0 forbidden
(`state-5-restored`). Rotten split not exercised live (0 rotten
in the base; same code path as forbidden, rotten-first).

## 3. Kitchen name lists — STALE NAME proven live (wrong, fixed)

- Baseline (`state-1.json`): kitchen 110 exclusions, all seed
  Cook bans, brewable rows `[]`; Kitchen renders
  "Cook-forbidden brewables: none. Brew-forbidden brewables: none."
- After `set_kitchen_exclusion` PLUMP_HELMET cook (row -1 -> 110,
  `state-3-excluded`): Kitchen renders
  "Cook-forbidden brewables: MUSHROOM_HELMET_PLUMP." while the
  fort holds 12u in 3 stacks — name matches stock (right).
- After forbidding the 3 PLUMP_HELMET items (`state-4-forbidden`):
  brewable stock is 0u / 0 stacks (3 forbidden), but the Kitchen
  section STILL renders
  "Cook-forbidden brewables: MUSHROOM_HELMET_PLUMP." — a name
  with zero units in stock. The exclusion row persists after its
  stock is gone, and the render gives no stock figure, so a
  reader counting names (or reading the name as stock) is misled.
  This is the exact "stale name" the brief names, and the shape
  of the live-"8" hypothesis (b): names are exclusion rows, not
  stock.
- Fix: annotate every listed name with its in-stock units from
  `by_material` (see §5): "MUSHROOM_HELMET_PLUMP (12u)" /
  "(0u — none in stock)". Display-only: the planner reads the
  raw kitchen section (`planner._kitchen_excluded`), never the
  rendered text, so no planner behavior changes. Verified on
  the saved live states with the fixed code: state-3 renders
  "(12u)", state-4 renders "(0u — none in stock)".
- Note: states 7/11/12 show 110 exclusions / no brewable rows
  because stage5.py deliberately CLEARED the exclusion
  (`set_kitchen_exclusion ... enable=False`) at the start of
  the brew run — not because the game dropped the row. The
  state-3 -> state-6 evidence (row persists with 0 stock)
  stands.

## 4. Planner / trend reasons vs live stock

All captures are `decide()` on live collects, with only the
drink level and the trends staged — every stock number (plants,
stacks, barrels, held, kitchen rows) is the live collect.
Evidence files: `scratch/brewable-units-reasons-kitchen-names/
evidence/decide-*.json`, `trend-state-7.json`, `state-*.json`.

- Rule-2 brew reason — BEFORE (units-led, fixed). Live
  `state-2-built.json`, drink staged 5, stock live: 12u in 3
  stacks, 3 empty barrels, still #8 idle, 0 held. The reason
  read "drink 5u (critical <= 5) with 12 brewable plant units
  and 3 empty barrels; still #8 idle" -> queue_job brew
  count=2 (brewer-capped: 1 BREWER holder x 2). The numbers are
  TRUE as units, but 12u reads as 12 brews when only 3 could
  land — the same units-led shape as the live-"8" citation.
  FIXED: "with 3 brewable plant stacks (12 units) and 3 empty
  barrels" (see §5).
- Brew-short reason, critical + warn — BEFORE (true but
  unexplained, fixed). Live `state-11-barrels.json`, drink
  staged 5 / 20, stock live: 5u in 1 stack, 1 held (brew job
  94, suspended while barrels were made, then resumed), 2
  empty barrels, 0 affordable. Both reasons read "0 brews
  affordable (5u in stock)" — TRUE, but the 5u IS in stock;
  the 0 is because the single stack is held. FIXED: "0 brews
  affordable (1 stack, 1 held by queued/in-progress brews; 5u
  in stock)". Setup note: in `state-8` (1 barrel, 1 held) the
  brew-short rule correctly abstained — barrels were also
  binding (`barrels_left` 0) — so the capture needed a 2nd
  empty barrel first: make_barrel x2 at the carpenter (jobs
  95/96), game run in bursts against the daemon's pause guard
  (it re-pauses a loop-paused game roughly every planner
  interval), 2nd barrel landed at tick 109579.
- K1 reason — RIGHT, unchanged. Live captures: "drink 20u
  (warn <= 20) with 5u MUSHROOM_HELMET_PLUMP in stock" and
  "drink 5u (warn <= 20) with 12u MUSHROOM_HELMET_PLUMP in
  stock" — the units are the live per-species stock, and the
  exclusion landed on a species that had it. Per-species units
  is the right quantity for a per-species cook ban.
- K4 reason — RIGHT, unchanged. Live: "brewable plants 5u
  (buffer <= 5) with a still standing and drink 20u — gather
  before the stock hits 0". The buffer is units-defined
  (`KITCHEN_BUFFER = 5`, planner.py:103), so units are the
  correct figure here.
- Trend-critical brew reason — BEFORE (units-led, fixed).
  Live `state-7-current.json` summary (drink 68u, 5u in 1
  stack, 1 empty barrel, still #8 idle) with staged trends
  (drink days_left 1.0): "drink 68u, 1.0 days left (critical
  <= 7) with 5 brewable plants and 1 empty barrels" ->
  queue_job brew count=5 (the planner caps the ask at
  affordable=1). Numbers TRUE as units; same units-led shape
  as rule 2. FIXED: "with 1 brewable plant stack (5 units),
  1 brew affordable and 1 empty barrels". Capture note:
  `decide()` dedups the trend brew behind the rule-2 brew
  (same goal_key `drink:brew`), so the reason was captured by
  calling `trend_survival_actions()` directly on the live
  state-7 summary — the same function `decide()` calls. An
  earlier capture attempt passed trends without level /
  burn_rate and `parse_trends` correctly dropped them (no
  trend action); the capture used complete trends
  `{level, burn_rate, days_left}`.
- Warn brew reason ("drink 20u (warn <= 20) — top up at still
  #8"), rule-1d brew reason, zero-plants and no-gather-box
  reasons — cite no brewable number; fine, unchanged.
- Death-branch brew-short reason — not exercised live (no
  thirst death in the scratch fort); covered by an offline test
  mirroring the 2026-12-05 live shape (18u, 0 stacks), same
  wording fix as the other brew-short sites.
- The postcondition "(57 brewable plant units)" is explicitly
  units — correct usage, unchanged.

Anomaly resolved (was open at stage-5b): drink 33 -> 68
between 13:08:43 and 13:10:44 while the two queued brews
completed. The sweet pod (15u) and pig tail (14u) drink were
in the fort from load — `state-1.json` by_material DRINK rows
sum 15+14+9=38=drink_units — not new. The plump drink went
4u -> 39u (+35): the two brews consumed stacks of 2u and 5u
(7u total), and a brew yields 5 drink PER UNIT in the
consumed stack (7 x 5 = 35), the DF reaction scaling where
the product multiplies by the input stack size — not 5 per
stack. The materials docstring "1 PLANT ... -> 5 DRINK" is
per unit. This does not touch this track's reasoning (1 stack
= 1 brew job is about job count, unaffected by yield), but
it is recorded here so the +35 is not mistaken for a
harness miscount. The two `new_arrival` journal events for
units 5514/5515 in the same window are unrelated: neither
unit appears in any unit list and citizens stayed 7.

## 5. Fixes

All in the worktree, on `track/brewable-units-reasons-
kitchen-names`:

- `src/dfagent_harness/materials.py` — new public
  `brewable_plant_units(stocks) -> dict[str, int]`: the
  per-species split of `brewable_plants` (same
  `is_brewable_entry` rule, same rotten/forbidden exclusion),
  so the figures sum to the total on well-formed input.
  Malformed entries skipped, never a raise.
- `src/dfagent_harness/planner.py` — `_brewable_plant_units`
  now delegates to `materials.brewable_plant_units`
  (kills the duplicate). New `_brew_stock_txt(summary)`:
  "3 brewable plant stacks (12 units)", units-only on an old
  collect without the stacks key. New `_brew_short_why
  (summary)`: "(1 stack, 1 held by queued/in-progress brews;
  5u in stock)", units-only on an old collect. Used at the
  rule-2 brew reason, the brew-short critical reason, the
  warn brew-short reason, and the death-branch brew-short
  reason. Deliberately unchanged: K1/K4 (units-correct, see
  §4), the warn brew reason, rule-1d / zero-plants /
  no-gather-box reasons, the postcondition units text.
- `src/dfagent_harness/survival.py` — `_as_context` gains
  opt-int `brewable_stacks` and `brews_affordable` (None when
  unknown, never 0 — unknown is not a shortage); the
  trend-critical brew reason is stacks-led when known
  ("1 brewable plant stack (5 units), 1 brew affordable")
  and keeps the old units wording on an old context. The
  trend warn reason cites no stock and is unchanged. The
  trend brew's flat count=5 (capped at affordable by the
  planner) is untouched — reason text only.
- `src/dfagent_harness/planner.py` (trend context) — the
  context `decide()` passes to `trend_survival_actions`
  now carries `brewable_stacks` (raw summary value, sanitized
  by `_as_context`) and `brews_affordable`
  (`_brew_affordable(s)`, the number the planner caps the
  trend ask at).
- `src/dfagent_harness/assembler.py` — `_kitchen` annotates
  every listed name with in-stock units from
  `materials.brewable_plant_units`: "MUSHROOM_HELMET_PLUMP
  (12u)" / "(0u — none in stock)" on the full lines,
  "(12u)" / "(0u)" on the short form. When the stocks
  section is missing or its by_material is malformed, names
  render bare as before — an unknown stock never invents a
  zero. The 8-name cap is unchanged. Display-only: the
  planner reads the raw kitchen section, never the rendered
  text, so no planner behavior changes.

## 6. Verification

- Live (scratch fort, clean base `region2-00125-04-01`): every
  verdict in §2–§4 is a live collect + `decide()` /
  `trend_survival_actions()` on that collect, with the numbers
  quoted from the state files (see §4 for the per-reason
  figures). The fixed code was re-run on a fresh live collect
  (`state-12-fixed.json`, tick 109579, game paused): 5u / 1
  stack / 1 held / 2 barrels / drink 67 — brew-short critical
  and warn reasons both read "0 brews affordable (1 stack, 1
  held by queued/in-progress brews; 5u in stock)", and the
  trend reason reads "with 1 brewable plant stack (5 units),
  0 brews affordable and 2 empty barrels" (0 affordable is the
  live truth: the 1 stack is held).
- Offline tests (new/updated): `materials.brewable_plant_units`
  per-species + malformed inputs (`tests/test_materials.py`
  `TestStockCounts`); Kitchen annotation incl. the 0-stock
  stale name and the no-stocks degradation
  (`tests/test_kitchen.py` `TestKitchenSection`,
  `test_forbidden_brewables_listed` updated to the new render);
  rule-2 brew reason stacks-led + old-collect fallback,
  brew-short critical/warn/death reasons stacks-led + held +
  old-collect fallback (`tests/test_planner.py`
  `DecideDrinkTests`, `DecideBrewShortGatherTests`,
  `DecideDeathDiagnosisTests`); trend reason stacks-led +
  affordable + old-context fallback
  (`tests/test_lp13_survival.py` `TestTrendSurvivalActions`).
- Full offline suite (exact AGENTS.md invocation):
  **7527 passed, 1 skipped, 13 deselected, 1694 subtests
  passed** in 6:53 (2026-12-07).
- Ruff: `ruff check` clean on the touched files and on the
  whole `src/` + `tests/` trees.
- Catalog pins: untouched — the annotation only lengthens
  Kitchen lines that list names; the catalog fixtures list
  none, and no catalog test failed (full suite green).

## 7. Teardown

Scratch stack torn down before handoff via
`scripts/teardown_scratch.py teardown --stack
scratch/brewable-units-reasons-kitchen-names/stack.json`
(exit 0): daemon PID 47377 SIGTERM (exited gracefully), DF PID
45832 SIGKILLed, Xvfb PID 45720 SIGTERM (exited). Verification
with `teardown_scratch.py check` on the same stack file: exit
0 — all three PIDs gone, ports 8795/5010 free, no :107 socket.
The other track's scratch DF was never touched: its PID 45523
was replaced by its own track's restart (DF PID 55078 on :112,
started 13:18) before this teardown ran; this teardown killed
only the three PIDs recorded in this track's stack.json, each
verified by cwd/cmdline first.

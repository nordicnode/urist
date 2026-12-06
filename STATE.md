# STATE \u2014 catalog: name PLANT as the farming labor in build_farm_plot

Branch `track/build-farm-plot-plant`, from origin/main `7c97652`
(labor-toggle-catalog-plant merge).

## The fix (one line)

`src/dfagent_harness/catalog.py`, `build_farm_plot` constraints[0]
\u2014 in the same form as the `labor_toggle` note:

> (The farming labor is PLANT, not FARMING or FARMER \u2014 the UI
> calls it 'Farming'; FARMING/FARMER fail with 'unknown labor'.)

The entry said "a dwarf with the Farming labor" \u2014 the same
UI-name trap class as the `labor_toggle` 3/4 ok=0 (proof
`proof/labor-toggle-stale-names/`): the in-game UI calls the labor
"Farming", but `df.unit_labor` has no FARMING/FARMER; the farming
labor is PLANT. No other UI-name trap in the same entry: the
params (x/y/z) and example (width/height) match the real
`build_farm_plot` signature, and the soil/light/biome wording
names no labor or token. No full catalog audit \u2014 out of scope
per the brief.

## The cap (the part that bit)

The tree sat at driver 43,388 / cap 43,400 at base \u2014 12 chars
of headroom. The note is 123 chars but 128 serialized (its em dash
escapes as `\u2014` in JSON), landing the driver at 43,516 and
the live catalog at 37,561 (was 37,433), omitted [] both. One +100
step to 43,500 still breaches by 16, so the driver cap moved TWO
+100 steps, 43400 -> 43600, and the live pin moved one +100 step,
37500 -> 37600 \u2014 both re-measured, not silently kept, with
the history recorded in the cap comment (`decision_llm.py`) and
the size tests (`test_decision_llm.py`). Before the cap move the
compactor dropped `unlock_door` (driver read 42,933 with omitted
['unlock_door']); the two-step move was caught that way, not
assumed.

## Offline pin test

`tests/test_catalog.py::test_build_farm_plot_names_plant_as_farming_labor`
asserts the entry names "farming labor is PLANT" and
"not FARMING or FARMER" in the `build_farm_plot` constraints.

## Gates

- Offline suite (exact AGENTS.md invocation): 6875 passed,
  2 skipped, 13 deselected, 1506 subtests passed (prior track:
  6874 passed; +1 is the new pin test).
- Ruff: clean (`ruff check` on all 4 touched files).
- Pre-push self-review done and logged in SELF-REVIEW.md.
- Scratch live check: the served catalog path the model reads
  (GET /v1/catalog/build_farm_plot and GET /v1/catalog on a
  scratch daemon running this worktree's code) names PLANT \u2014
  full record in proof/build-farm-plot-plant/live-proof.md,
  responses in catalog-build-farm-plot.json / catalog-full.json.
- Scratch `build_farm_plot` action: not re-run (catalog text +
  caps only, action path untouched); see live-proof.md.

## Scratch

Display :97, RPC 5007, HTTP 8799, state dir
/tmp/build-farm-plot-plant/state, DF copy
scratch/build-farm-plot-plant/df (copied from the
labor-toggle-catalog-plant scratch copy; pristine A/B save
gen2-region7-00332-0-00337-04-08). Loaded paused, 32 citizens,
tick 109713. Cleaned up: daemon SIGTERMed, DF killed by PID
after cwd check, Xvfb :97 stopped. Live S2 (DF pid 2132383)
alive, live daemon healthy afterwards (new pid 2229841; see
live-proof.md note on the pid change, not by this track).

## Follow-ups (for the coordinator \u2014 NOT built here, per the brief)

1. **Driver catalog headroom is now 84 chars** (43,516 / 43,600).
   The next catalog prose addition will breach the cap again and
   need another +100 re-measurement (or prose tightening
   elsewhere). Nothing to do now; the tests fail loudly if it
   happens.
2. **Live pin headroom is 39 chars** (37,561 / 37,600) \u2014
   tighter than the driver headroom. A future note that fits the
   driver cap can still breach the live pin; the live size test
   fails loudly if it happens, and the pin moves by the same
   re-measurement procedure.
3. The live daemon restarted mid-window (pid 2221057 -> 2229841
   ~21:40, cause unknown, not by this track). Worth a glance if
   the coordinator is tracking daemon restarts, but live is
   healthy now.

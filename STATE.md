# STATE — catalog: name PLANT as the farming labor in labor_toggle

Branch `track/labor-toggle-catalog-plant`, from origin/main `5355be9`
(the brief said 48cc76c; origin/main had moved by the time the
worktree was cut — 5355be9 is the proof commit for the refutation
this track builds on, and includes 48cc76c).

## The fix (one line)

`src/dfagent_harness/catalog.py`, `labor_toggle` entry, labor param
— in the same form as the existing HERBALIST-vs-PLANT_GATHERER
warning:

> (The farming labor is PLANT, not FARMING or FARMER — the UI
> calls it 'Farming'; FARMING/FARMER fail with 'unknown labor'.)

This is the actual fix for the affordance Arm A `labor_toggle`
3/4 ok=0: the model guessed FARMING/FARMER (the in-game UI calls
the labor "Farming"), which are not `df.unit_labor` names — the
farming labor is PLANT. Provenance:
`proof/labor-toggle-stale-names/` on main (all 5 A/B failures are
`(lua command):426: unknown labor: FARMING/FARMER`; zero name
failures; neither snapshot contains FARMING/FARMER). No other
UI-name trap in the `labor_toggle` entry: the example labors
(MINER, CARPENTER, MASON, BREWER, CUTWOOD, HERBALIST) are all
real `df.unit_labor` tokens (83-entry fixture). No full labor
audit — out of scope per the brief.

## The cap (the part that bit)

The tree sat at driver 43,260 / cap 43,300 at base — 40 chars of
headroom. The first full-note draft (+218 chars, with the
2026-12-06 affordance-run citation) breached the cap: the
compactor dropped `unlock_door` and 4 suite tests failed
(`test_decision_llm` completeness + size + live-scope, and
`test_m1_driver_helpers` completeness). Fix, per the repo's own
documented procedure ("the cap choice must be re-measured, not
silently kept"): tightened the note to 123 chars (kept every
teaching bit — token, wrong tokens, UI trap, failure mode; dropped
only the date citation) and moved `CATALOG_MAX_CHARS` one +100
step, 43300 -> 43400, with the re-measurement recorded in the
cap history comment (`decision_llm.py`) and the size test
(`test_decision_llm.py`). Re-measured: driver 43,388, live 37,433,
omitted [] both. Live pin (37,500) needed no move.

## Offline pin test

`tests/test_catalog.py::test_labor_toggle_names_plant_as_farming_labor`
asserts the entry names "farming labor is PLANT", "not FARMING or
FARMER", and keeps the HERBALIST note.

## Gates

- Offline suite (exact AGENTS.md invocation): 6874 passed,
  2 skipped, 13 deselected, 1506 subtests passed.
- The 4 catalog-cap tests that failed on the first draft pass
  after the tightening + cap move (8 passed in their classes).
- Ruff: clean (`ruff check` on all 4 touched files).
- Pre-push self-review done and logged in SELF-REVIEW.md.
- Scratch live check: the served catalog path the model reads
  (GET /v1/catalog/labor_toggle and GET /v1/catalog on a scratch
  daemon running this worktree's code) names PLANT — full record
  in proof/labor-toggle-catalog-plant/live-proof.md, responses in
  catalog-labor-toggle.json / catalog-full.json.
- Scratch `labor_toggle` PLANT call: not re-run (action path
  untouched); cited from proof/labor-toggle-stale-names/.

## Scratch

Display :97, RPC 5007, HTTP 8799, state dir
/tmp/labor-toggle-catalog-plant/state, DF copy
scratch/labor-toggle-catalog-plant/df (copied from the
labor-toggle-stale-names farm; data/ + dfhack-config/ real dirs,
pristine A/B save gen2-region7-00332-0-00337-04-08 restored).
Loaded paused, 32 citizens, drink 828. Cleaned up: daemon stopped,
DF killed by PID after cwd check, Xvfb :97 stopped. Live S2
(DF pid 2132383, daemon 8766) verified healthy afterwards.

## Follow-ups (for the coordinator — NOT built here, per the brief)

1. **build_farm_plot says "a dwarf with the Farming labor"**
   (`catalog.py`, build_farm_plot constraints) — the same UI-name
   trap class in a different entry: a model reading it could guess
   FARMING there too. One-line fix, left out because the brief
   scopes this track to the `labor_toggle` entry.
2. **Driver catalog headroom is 12 chars** (43,388 / 43,400).
   The next catalog prose addition will breach the cap again and
   need another +100 re-measurement (or prose tightening
   elsewhere). Nothing to do now; the tests fail loudly if it
   happens.
3. **Affordance-ab-rerun** should now expect the FARMING
   failures to stop recurring once this lands (its brief's
   follow-ups note the opposite until then).

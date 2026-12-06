# A/B evidence note — labor_toggle calls in the affordance run logs

Source logs: `/tmp/sa_armA_run.jsonl` (first A/B, Arm A),
`sa_armA_fixed.jsonl`, `sa_armA2d.jsonl` (fixed-baseline re-run Arm A),
`sa_armB_run.jsonl`, `sa_armB2.jsonl` (Arms B). Full records (params,
reason, model_reason per call) in `ab-labor-toggle-records.json`.

## Every labor_toggle call

- sa_armA_run, tick 3: Tirist Rigòthnóton / CARPENTER / on → ok=1
  ("labor CARPENTER enabled on Tirist Rigòthnóton")
- sa_armA_run, tick 4: Kib Rakustzim / FARMING / on → ok=0
  ("(lua command):426: unknown labor: FARMING")
- sa_armA_run, tick 4: Aban Godensat / FARMING / on → ok=0
  ("(lua command):426: unknown labor: FARMING")
- sa_armA_run, tick 5: Obok Sholididen / FARMER / on → ok=0
  ("(lua command):426: unknown labor: FARMER")
- sa_armA_fixed, tick 4: Tirist Rigòthnóton / FARMING / on → ok=0
  ("(lua command):426: unknown labor: FARMING")
- sa_armA_fixed, tick 15: Tirist Rigòthnóton / FARMING / on → ok=0
  ("(lua command):426: unknown labor: FARMING")
- sa_armA2d, tick 1: Kib Rakustzim / BREWER / on → ok=1
  ("labor BREWER enabled on Kib Rakustzim")
- sa_armB_run, sa_armB2: no labor_toggle calls.

Totals: 7 calls, 2 ok, 5 ok=0. All 5 failures are `unknown labor`
(a bad labor token). None is a name failure: no `no citizen
matching ...`, no Lua `no such citizen`, no `ambiguous citizen
name`. In every failing call the citizen name passed
`labor_toggle`'s fresh `_find_citizen` pre-check — the failure came
from the Lua labor-enum check, which runs before the Lua citizen
match.

## Where "FARMING" came from

Neither A/B snapshot JSON (`sa_armA2_snap0.json`,
`sa_armA_fixed_snap.json`) contains `FARMING` or `FARMER` (0
occurrences each). The assembled snapshot text shows the citizen
names exactly as the model used them. The token was the model's
own guess from DF knowledge (the in-game UI labor is "Farming").
The live `df.unit_labor` enum (fixture
`tests/fixtures/runtime-enums-0.47.05-r8.json`, `unit_labors`, 83
entries) has PLANT and has neither FARMING nor FARMER; the
profession list has FARMER (profession, not labor). The catalog's
`labor_toggle` entry never says farming is PLANT.

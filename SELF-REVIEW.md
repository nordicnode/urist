# SELF-REVIEW — farm plan's fallow why names the biome (pre-push gate)

Re-read the full diff as a critic, not the author. Branch
`track/farm-plan-fallow-why-biome`, base `50baac6`. Two files:
`src/dfagent_harness/farm_plan.py` (+54/−12),
`tests/test_farm_plan.py` (+55).

## What the diff does

- `_ranked_candidates` returns `(ranked, biome_biomes)` instead
  of just `ranked`; `biome_biomes` is non-empty only when the
  biome gate blocked every seeded in-season candidate.
- The seed-count read moved above the biome check inside the loop
  (same pure computation, same value the ranking used below it).
- `compute_season_plan` appends the biome sentence to the fallow
  `why` only from `biome_biomes`; the generic why is byte-identical
  otherwise.
- 4 new offline tests (1 positive, 3 negative).

## Checks

- **Untrusted input:** no new parsing. The new code reads only
  structures the existing loop already consumed: `want_biomes`
  (built from `isinstance(b, str)`-filtered list items),
  `have_seeds` (int, via `_seed_units`), `biome_flags` (via the
  existing `set(... or [])`). The `', '.join(biome_biomes)` renders
  only strings that passed the `isinstance` filter. No model
  reply, HTTP body, or Lua JSON is newly consumed.
- **Error paths:** no new error path. The fallow branch still
  returns `{"plant": None, "why": ...}`; the appended clause
  cannot raise (`biome_biomes` is always a tuple, possibly empty).
  A malformed `biomes` input behaves as before (`want_biomes`
  None → no clause).
- **Ranking unchanged:** the loop's `continue` conditions and
  their order are unchanged except the seed read moving earlier —
  it has no side effects and the value is identical at the later
  use. Verified by the full suite: every pre-existing farm-plan,
  planner, affordance, and assembler test passes (6906 passed).
- **No duplicated blocks:** the biome gate is evaluated once, in
  the same loop as before; the fallow branch does not re-derive
  it. The docstring says so explicitly.
- **Stale comments/docs:** `_ranked_candidates` docstring updated
  for the new return; the fallow-why comment states the clause
  comes from the gate, not a guess. `FARMING_PLAN.md` mentions
  fallow only in passing ("went fallow with the reason named") —
  no wording pin, no doc update needed. `test_planner.py`'s
  `test_no_seeds_sets_nothing` supplies the generic why as a
  hand-written fixture and asserts a substring — unaffected, and
  the suite confirms it.
- **Truthfulness (the brief's hard rule):** the clause can only
  fire when `_ranked_candidates` observed a seeded in-season crop
  and none passing the biome gate. Three negative tests pin the
  boundaries: no seeds → no `BIOME_` in the why; seeded crop
  passes biome but fails workshop → no `BIOME_`; underground →
  no `BIOME_`. The live AFTER proof names two biomes because plot
  #3 genuinely spans two — the gate requires all of them, so
  naming both is the truthful statement.
- **New public endpoint:** none. `compute_season_plan`'s return
  shape is unchanged.
- **Fixtures grounded:** the new tests narrow crop biome flags
  per-crop with the existing `_fact` helper, exactly like the
  pre-existing `test_light_plot_biome_gate`; no live value is
  assumed. The live values (plot #3's biomes) were observed in
  the proof run itself, not baked into any fixture.
- **Scope:** reason text only. No crop-pick change, no daemon /
  planner / affordance change, no `fix`-string change (flagged as
  a follow-up in STATE.md, deliberately not snuck in).

## Findings

None. No issues found; nothing changed in response to this review.

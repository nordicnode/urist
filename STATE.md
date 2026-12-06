# STATE — farm plan's fallow why names the biome

Branch `track/farm-plan-fallow-why-biome`, base `50baac6`
(`origin/main` has since moved to `52cee6d` — NOT rebased,
coordinator decides).

## Step 1 diagnosis (the scope, pinned before building)

- The biome reason is known at exactly one place:
  `_ranked_candidates` (`src/dfagent_harness/farm_plan.py:314-317`),
  where `want_biomes` (the plot's biomes, `BIOME_`-prefixed) is
  matched against each candidate crop's `biome_flags` — and the
  `continue` there drops the reason silently.
- The reason is NOT available where the fallow `why` is built:
  `compute_season_plan`'s fallow branch only sees `ranked == []`;
  `_ranked_candidates` returned only survivor `(raw, why)` pairs.
- The fix mechanism the diagnosis pins: carry the exclusion reason
  through — `_ranked_candidates` now returns
  `(ranked, biome_biomes)`, and the fallow `why` names the biome
  only from that tuple, never by re-deriving the gate.
- `_ranked_candidates` has a single caller (`compute_season_plan`);
  no test calls it directly, so the private return-shape change is
  contained.

## The change

- `src/dfagent_harness/farm_plan.py`:
  - `_ranked_candidates` tracks, for in-season correct-depth
    candidates, whether any has seeds (`remaining`-aware, the same
    stock the ranking uses) and whether any seeded one passes the
    biome gate. `biome_biomes` is the plot's sorted `BIOME_*`
    names only when a seeded in-season crop exists and none of the
    seeded ones grows in the plot's biome; else empty.
  - `compute_season_plan` appends `. This plot's biome (<names>)
    grows none of the seeds on hand` to the fallow `why` only
    when `biome_biomes` is non-empty.
  - No change to which crops the plan picks — reason text only.
    The seed computation moved above the biome check inside the
    loop (pure read, same value the ranking used); ranking order
    and all gates are untouched.
- `tests/test_farm_plan.py`: 4 new tests — biome named when the
  gate blocks every seeded crop; omitted when no seeds on hand;
  omitted when a seeded crop passes the biome but fails the
  workshop gate (the why must not claim a biome exclusion the
  plan did not apply); omitted underground (biome check skipped).
  Fixture biome flags are narrowed per-crop exactly like the
  existing `test_light_plot_biome_gate`, not assumed live values.

## Truthfulness rule

The clause fires only when the biome gate is load-bearing for a
seed-held crop: at least one seeded in-season correct-depth
candidate exists, and none of them passes the biome gate. If a
seeded crop passes the biome but fails workshop/days, or no crop
has seeds at all, the generic why stands unchanged.

## Gates

- Offline suite (exact AGENTS.md invocation): **6906 passed,
  2 skipped, 13 deselected, 1506 subtests passed** (224 s).
- Ruff clean on both touched files.
- Live proof (scratch, real game + real daemon): BEFORE/AFTER on
  the same pristine 337-04-08 fort, `task:farm` building_id=3 —
  see `proof/farm-plan-fallow-why-biome/README.md`.
  AFTER names `(BIOME_MOUNTAIN, BIOME_SWAMP_TEMPERATE_SALTWATER)`;
  plot #3 spans two biomes, both named.
- Pre-push self-review: `SELF-REVIEW.md`.

## Follow-ups (not done, for the coordinator)

- The `task:farm` failure's `fix` string ("gather plants to get
  seeds, build the workshop the industrial crop needs, or wait for
  next season") still doesn't mention the biome. It is the task's
  generic fix, outside this brief's scope (plan's `why` only) —
  a candidate follow-up track.
- `origin/main` moved `50baac6` → `52cee6d` during this track;
  rebase decision is the coordinator's.

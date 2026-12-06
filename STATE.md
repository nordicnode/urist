# STATE — farm task's fallow fix names the biome

Branch `track/farm-fix-biome`, base `ca2b625` (HANDOVER, 2026-12-06 ~00:45 PT).

## Step 1 diagnosis (the scope, pinned before building)

- The generic `fix` is built in `Daemon._run_farm_task`
  (`src/dfagent_harness/daemon.py:8536`) from `plan_why` only.
  It never sees the structured biome reason.
- The reason is known at exactly one place: `_ranked_candidates`
  (`src/dfagent_harness/farm_plan.py`) returns
  `(ranked, biome_biomes)`, and `compute_season_plan`'s fallow
  branch uses that tuple to append the biome sentence to the
  `why` — then drops the tuple. The plan entry is the only thing
  the daemon path sees, so the tuple has to ride on the entry.
- The fix mechanism the diagnosis pins: carry the exclusion
  reason through on the plan entry — every fallow entry carries
  `"biome_biomes"` (the same tuple the `why` sentence is built
  from; empty when the biome is not the reason), and the daemon
  reads it with `.get()`, never by parsing the `why` string.
  The biome `fix` is built only from that tuple.
- Other plan-entry consumers (`planner._farm_plan_entry`,
  `affordances._farm`, `_derive_farm_plan` caches) read only
  `plant`/`why`; an extra key is ignored by all of them. The
  daemon's own season-unreadable fallback entries and mocked
  plans in tests carry no key, so `.get()` falls back to the
  generic fix there too.

## The change

- `src/dfagent_harness/farm_plan.py`:
  - `compute_season_plan` fallow entries carry
    `"biome_biomes"`: the sorted `BIOME_*` tuple on the
    pick-None fallow (the same tuple the `why` sentence uses),
    `()` on the mixed-light and unknown-light fallows.
    Docstring updated. No change to which crops the plan
    picks — reason text only; ranking and all gates untouched.
- `src/dfagent_harness/daemon.py` (`_run_farm_task`):
  - When the plan entry's `biome_biomes` is a non-empty
    tuple/list of non-empty strings, the `fix` is
    `Fix: this plot's biome (<names>) grows none of the seeds
    on hand — plant on a plot in a biome the seeds grow in, or
    gather seeds for a crop that grows in this plot's biome.`
  - Every other fallow keeps the generic fix byte-identical
    (same literal, same code path when the key is absent or
    empty). Malformed values fail closed to the generic fix.
- `tests/test_farm_plan.py`: the 4 biome tests now also assert
  the entry key — the biome tuple on the biome fallow, `()` on
  the no-seeds, workshop-gate, and underground fallows.
  Fixture biome flags are narrowed per-crop exactly like the
  existing `test_light_plot_biome_gate`, not assumed live values.
- `tests/test_tasks.py` (`TestFarmTaskOffline`): 3 new tests —
  biome fallow fix names the biome (and drops the generic
  seeds advice); no-seeds fallow keeps the generic fix
  byte-identical (`assertEqual` on the full string);
  workshop-gate fallow (rope reed grows in the biome, no
  Farmers) keeps the generic fix byte-identical.

## Truthfulness rule

The biome `fix` fires only when the biome gate is load-bearing
for a seed-held crop — exactly the condition the `why` clause
already uses (a seeded in-season crop exists and none of the
seeded ones grows in the plot's biome). If a seeded crop passes
the biome but fails workshop/days, or no crop has seeds at all,
the generic fix stands unchanged.

## Gates

- Offline suite (exact AGENTS.md invocation): **6934 passed,
  2 skipped, 13 deselected, 1519 subtests passed** (230.59 s).
- Ruff clean on the touched files (ruff 0.17.6) and repo-wide
  (`ruff check src/ tests/`).
- Live proof (scratch, real game + real daemon): BEFORE/AFTER on
  the same pristine 337-04-08 fort, `task:farm` building_id=3
  (biome) and building_id=15 (non-biome control) — see
  `proof/farm-fix-biome/README.md`.
- Pre-push self-review: `SELF-REVIEW.md`.

## Scratch setup (reused, then cleaned up)

- Scratch DF: `/home/mikey/urist/scratch/farm-plan-fallow-why-biome/df`
  (the farm-plan track's copy — remote-server.json already 5003,
  pristine save `gen2-region7-00332-0-00337-04-08` in data/save),
  Xvfb `:103`, RPC `5003`, launched by
  `~/urist/scratch/farm-fix-biome/launch.py` (reload_fort.py's
  recipe, parameterised for scratch — reload_fort.py itself is
  hardcoded to main :99/5000).
- BEFORE daemon: worktree code @ base, HTTP `8775`, `--no-auth`,
  state dir `~/.config/df-agent-harness-scratch-farm-fix-biome-before`.
- AFTER daemon: same ports/display, fixed code, fresh state dir
  `~/.config/df-agent-harness-scratch-farm-fix-biome-after`.
- Live S2 DF (PID 2132383, :99/5000/8766) and the sibling scratch
  DFs (:102/5002, :104/5004) never touched.

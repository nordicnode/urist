# Proof: farm plan's fallow why names the biome

Track `track/farm-plan-fallow-why-biome`, base `50baac6`.

## Claim

A `task:farm` against a biome-blocked plot fails with a `why` that
names the plot's biome. Before, the same failure carried only the
generic why.

## Setup (same scratch fort, both arms)

- Scratch DF: `/home/mikey/urist/scratch/farm-plan-fallow-why-biome/df`
  (copy of `third_party/df_47_05`), Xvfb `:103`, RPC `5003`.
- Pristine save `gen2-region7-00332-0-00337-04-08` (337-04-08),
  verified on load both arms: `focus=dwarfmode/Default`,
  `paused=True`, 32 citizens, drink 828, food 59, wood 199.
- Fort state re-verified between the arms: identical numbers
  (the BEFORE task changed nothing — it fails at the plan check
  before any write, and the game stayed paused throughout).
- Daemon HTTP `8775`, `--no-auth`, fresh state dir per arm.
- Task: `POST /v1/tasks/farm {"building_id": 3, "wait": 120}`
  (plot #3 is the A/B re-run's MOUNTAIN plot).

## BEFORE — main checkout @50baac6 (no fix)

`farm_before.json` (took 72,940 ms):

> `no crop can be planted on farm plot #3 this season: no crop can
> be planted here this season: no seeds on hand for a crop that
> grows in this season and light, or no workshop to process it, or
> too few days left to ripen`

No biome named — the A/B finding reproduced exactly.

## AFTER — this branch

`farm_after.json` (took 71,933 ms):

> `no crop can be planted on farm plot #3 this season: no crop can
> be planted here this season: no seeds on hand for a crop that
> grows in this season and light, or no workshop to process it, or
> too few days left to ripen. This plot's biome (BIOME_MOUNTAIN,
> BIOME_SWAMP_TEMPERATE_SALTWATER) grows none of the seeds on hand`

The biome is named. Note plot #3 spans **two** biomes — the plan's
gate requires a crop to grow in *all* of the plot's biomes, so both
are named, and the claim ("none of the seeds on hand grows there")
is the gate's own verdict, not a re-derivation.

## Gates

- Offline suite (exact AGENTS.md invocation): **6906 passed,
  2 skipped, 13 deselected, 1506 subtests passed** (224 s).
- `ruff check` on the two touched files: clean (ruff 0.17.6).
- Pre-push self-review: `SELF-REVIEW.md` in the worktree root.

## Cleanup

Scratch DF (PID 2309831, cwd-confirmed), both scratch daemons, and
Xvfb `:103` stopped; ports 5003/8775 free. Live S2 DF (PID 2132383)
and the sibling scratch DF on `:102`/RPC 5002 (PID 2304855) were
never touched.

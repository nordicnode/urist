# Proof: farm task's fallow fix names the biome

Track `track/farm-fix-biome`, base `ca2b625`.

## Claim

A `task:farm` against a biome-blocked plot fails with a `fix` that
names the plot's biome and the useful action. Before, the same
failure carried the generic seeds/workshop/season fix. A non-biome
fallow keeps the generic fix byte-identical.

## Setup (same scratch fort, both arms)

- Scratch DF: `/home/mikey/urist/scratch/farm-plan-fallow-why-biome/df`
  (the farm-plan track's copy — remote-server.json already 5003,
  pristine save `gen2-region7-00332-0-00337-04-08` in data/save),
  Xvfb `:103`, RPC `5003`, launched by
  `~/urist/scratch/farm-fix-biome/launch.py` (reload_fort.py's
  recipe, parameterised for scratch — reload_fort.py itself is
  hardcoded to main :99/5000).
- Pristine save verified on load both arms: `focus=dwarfmode/Default`,
  `paused=True`, 32 citizens, drink 828, food 59, wood 199,
  `year_tick=109713`, date 337-04-08.
- Daemon HTTP `8775`, `--no-auth`, fresh state dir per arm
  (before / after).
- Tasks: `POST /v1/tasks/farm {"building_id": 3, "wait": 120}`
  (biome case — plot #3 is the MOUNTAIN / SWAMP_TEMPERATE_SALTWATER
  plot) and `{"building_id": 15, "wait": 120}` (non-biome control —
  the live season plan leaves #15 fallow with no biome clause: a
  seeded crop passes its biome but fails a later gate).
- Fort state re-verified after the AFTER arms: identical numbers
  (the failing tasks change nothing — they fail at the plan check
  before any write, and the game stayed paused throughout the
  task runs).

## A note on the arms (honest record)

The BEFORE daemon was started with the planner loop running, and
between the BEFORE runs and the AFTER restart the loop unpaused
the game: the fort drifted to tick 112740, drink 824, food 56,
wood 198. Caught before the AFTER arms: the AFTER daemon's loop
was paused (`POST /v1/control/daemon/pause`, which also pauses
the game at once), the pristine save was reloaded with
`launch.py --kill`, and the starting numbers were re-verified
identical to the BEFORE arm (tick 109713, drink 828, food 59,
wood 199) before either AFTER task ran. The AFTER arms therefore
ran from the same starting state as the BEFORE arms.

## BEFORE — base code @ca2b625

`farm_before.json` (took 53,701 ms), plot #3:

> reason: `no crop can be planted on farm plot #3 this season: no
> crop can be planted here this season: no seeds on hand for a crop
> that grows in this season and light, or no workshop to process
> it, or too few days left to ripen. This plot's biome
> (BIOME_MOUNTAIN, BIOME_SWAMP_TEMPERATE_SALTWATER) grows none of
> the seeds on hand`
>
> fix: `Fix: gather plants to get seeds, build the workshop the
> industrial crop needs, or wait for next season.`

The `why` names the biome; the `fix` does not — the reported bug,
reproduced exactly.

`control_before.json` (took 52,408 ms), plot #15:

> reason: `no crop can be planted on farm plot #15 this season: no
> crop can be planted here this season: no seeds on hand for a crop
> that grows in this season and light, or no workshop to process
> it, or too few days left to ripen`
>
> fix: `Fix: gather plants to get seeds, build the workshop the
> industrial crop needs, or wait for next season.`

## AFTER — this branch

`farm_after.json` (took 40,314 ms), plot #3:

> reason: identical to BEFORE, byte for byte (the `why` is
> untouched).
>
> fix: `Fix: this plot's biome (BIOME_MOUNTAIN,
> BIOME_SWAMP_TEMPERATE_SALTWATER) grows none of the seeds on hand
> — plant on a plot in a biome the seeds grow in, or gather seeds
> for a crop that grows in this plot's biome.`

The biome is named, and the advice points at actions that help a
biome-mismatched plot (another plot — #8/#14/#32 are plantable on
this fort — or seeds for a crop that grows in this biome) instead
of seeds/workshop/season.

`control_after.json` (took 44,371 ms), plot #15:

> reason: identical to BEFORE, byte for byte.
>
> fix: `Fix: gather plants to get seeds, build the workshop the
> industrial crop needs, or wait for next season.` — byte-identical
> to BEFORE (verified programmatically: `control_before["fix"] ==
> control_after["fix"]`, `True`).

## Gates

- Offline suite (exact AGENTS.md invocation): **6934 passed,
  2 skipped, 13 deselected, 1519 subtests passed** (230.59 s).
- `ruff check` on the four touched files and repo-wide: clean
  (ruff 0.17.6).
- Pre-push self-review: `SELF-REVIEW.md` in the worktree root.

## Cleanup

Scratch DF (PID 2416324, cwd-confirmed), both scratch daemons
(2401670, 2414027), and Xvfb `:103` stopped; ports 5003/8775 free.
Live S2 DF (PID 2132383, :99/5000/8766) never touched. (Observed
during cleanup, not caused by this track: the sibling scratch
stacks restarted under new PIDs mid-session — 5002's DF is now
2419202, the live daemon 2410079 — and the :104 stack is down at
the moment; this track killed nothing but its own PIDs.)

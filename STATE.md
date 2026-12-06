# STATE — affordance A/B re-run (equal decisions) + farm biome detail (2026-12-05)

Branch `track/affordance-ab-rerun`, base origin/main `69657e1`.
(origin/main has since moved to `7723de6` — catalog PLANT labor +
HANDOVER; NOT rebased, coordinator decides. The A/B evidence below
was gathered on this branch's code at the `69657e1` base.)

## The change

1. **Farm biome detail** (`src/dfagent_harness/affordances.py`,
   `_farm` no-plan path): the all-above-ground and mixed-split
   details now name the biome constraint — an above-ground crop
   must also grow in its plot's biome, plots in one fort can sit
   in different biomes (live-observed on the 337-04-08 fort: plot
   #3 is BIOME_MOUNTAIN while plots #8/#14 take prickle berries),
   so do not guess a crop: run the farm task (POST /v1/tasks/farm),
   which probes each plot's light and biome and plants a crop that
   grows there. The all-below branch is unchanged (underground
   crops skip the biome check); the plan path is unchanged (the
   plan already enforces biome). The verdict itself stays with the
   action's probe — the line names the constraint, never a verdict.
2. **`DFH_NO_AFFORDANCES=1` switch** (`src/dfagent_harness/
   assembler.py`, `assemble()`): omits the Affordances section
   entirely — the control-arm construction. Read in `assemble()`
   so every call site (tick path, HTTP peek, routes) honors it the
   same way; filtered after the sections list is built, before
   diffing, so no baseline is recorded while disabled and
   re-enabling renders the section in full. Any value but `"1"`
   leaves the section on. The `_affordances` computation still
   runs (pure, discarded) — no probe, no store write.

## The arms (both on this branch's code)

Same pristine save (`scratch/snapshot-affordance-layer/pristine-save/
gen2-region7-00332-0-00337-04-08`, 337-04-08, drink 828, 32
citizens, start tick 109713 both arms), same model
(`deepseek-v4.1-flash` via Free Pi), same driver flags
(`--days 60 --window 150 --max-ticks 5`), same scratch DF (`:102`,
RPC 5002), fresh state dirs per arm. The ONLY rendered difference
is the section: Arm A runs the daemon with `DFH_NO_AFFORDANCES=1`,
Arm B without it. Arm A daemon HTTP 8773, state dir
`~/.config/df-agent-harness-scratch-ab-a`; Arm B HTTP 8774,
`~/.config/df-agent-harness-scratch-ab-b`. Restore between arms:
kill scratch DF by PID (cwd-confirmed), `rm -rf` the save dir,
`cp -r` the pristine copy back, restart `./dfhack` under :102,
load with `load-save`, verify 337-04-08 / paused / drink 828 /
32 citizens before the arm.

## Verdict

| Arm | Code | Decision ticks | Attempt records | Futile (ok=0) | Rate |
|---|---|---|---|---|---|
| A (control, section OFF) | branch + switch on | 5 | 11 | 6 | **54.5%** |
| B (treatment, section ON) | branch + biome line | 5 | 7 | 1 | **14.3%** |

Both arms: 5 decision ticks, `run_end` = `max_ticks reached`
(the 60-day cap never bound; final ticks 121557 / 120256).

Per family: **farm A 6/3 (50.0%) → B 0 proposals** — all three
A failures are biome (MOUNTAIN ×2, SWAMP_TROPICAL ×1); B proposed
no `set_farm_crop` at all and used `task:farm` twice, citing
light/biome in its reasoning ("Plant the 5 fallow above-ground
plots with a crop that grows in their light/biome"). **Dig A 4/3
→ B 5/1 — NOT attributed to the section** (n=5/arm; the dig line
only says ready). Prompt cost: first-call **+637 tokens**
(25,596 → 26,233, same start tick, same code, section on/off) —
the controlled measure; the old +120 was across different ticks
and is superseded.

What the pre-registered metric does NOT count (reported, not
hidden): B's `task:farm` ×2 ok=0 (the plan truthfully finds no
plantable crop on plot #3/MOUNTAIN — the plan's why doesn't name
biome), `task:gather` ×3 ok=0 (same dead-shrub box re-gathered;
the gather family is absent from snap0 — cold cache, no
gather_box), `task:cook` ×1 ok=0 (no manager). B's overall ok=0
is 7/14 vs A's 9/17 — the failures shifted to tasks. The section
earns its keep on farm; it does not fix the task layer.

## Live proof

- Arm A `/v1/snapshot` (tick 109713, `proof/affordance-ab-rerun/
  armA_snap0.json`): **no Affordances section** — the switch works
  on the real game.
- Arm B `/v1/snapshot` (tick 109713, `proof/affordance-ab-rerun/
  armB_snap0.json`): section renders 5 ready families + BLOCKED
  garments/slab/smelt/forge/charcoal with exact blockers, and the
  farm line carries the new biome sentence in full.
- Gate (worktree): suite **6874 passed, 2 skipped, 13 deselected,
  1506 subtests** (exact AGENTS.md offline invocation), ruff
  clean, SELF-REVIEW.md on the branch. Token pin unchanged (1490)
  — the fixture has no fallow plot, so the pin does not cover the
  new sentence; the live +637 stands in its place (see
  SELF-REVIEW.md finding).

## Teardown

Scratch DF (both arms), both scratch daemons, and Xvfb :102 all
stopped; scratch ports (8773/8774/5002) free. Live untouched (DF
2132383; live daemon pid moved 2175799 → 2229841 mid-run — the
user supervisor restarted it, not mine). Other tracks' scratch
setups observed coming and going (:103/:104 poller DF + Xvfb) —
never touched. State dirs left on disk (run records, not in the
repo): `~/.config/df-agent-harness-scratch-ab-a`,
`~/.config/df-agent-harness-scratch-ab-b`.

## Process notes (for the next track on this rig)

- Fish: no `VAR=value`, no `$?` (use `$status`), no bare
  `pgrep -f <pattern>` (it matches the fish command itself —
  use the `grep "[X]vfb"` bracket trick or a `ps | grep` form).
- `load_pristine.py`'s first collect hits the `loadgame` screen
  (date 0-01-01, 0 citizens) — that is not the loaded state.
  `verify_pristine.py` polls until `dwarfmode/Default` at
  337-04-08; run it after every load.
- SSH proxy hiccup: one exec (writing the analysis txts) died
  with ssh exit 255 after ~17 min with no output; the files were
  already written and a re-check showed SSH fine. A hung ssh is
  not a failed run — check the files before re-running.
- `/v1/wiki` returns 503 in both arms (wiki query tool path
  `/home/mikey/workspace/df-wiki-export/` not found on this
  machine) — same both arms, out of scope.

## Files

`proof/affordance-ab-rerun/`: `armA.jsonl`, `armB.jsonl`,
`armA_analysis.txt`, `armB_analysis.txt`, `armA_snap0.json`,
`armB_snap0.json`, `analyze.py` (same family mapping as the
fixed-baseline A/B's `/tmp/sa_analyze.py`, plus decision-tick
count and run_end reason), `load_pristine.py`,
`verify_pristine.py`, `check_snapshot.py`.

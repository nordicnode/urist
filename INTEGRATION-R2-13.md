# INTEGRATION-R2-13.md — wiring the traps module (track branch)

This file names exactly where the daemon should call the traps
module. It is a wiring note, not code: this track adds no calls
into the daemon, planner, or server. The coordinator does the
wiring at merge time (and owns the live proof).

## What the track adds

- `src/dfagent_harness/traps.py` — `design_trap`,
  `plan_trap_line`, `have_need`, `plan_construction`,
  `build_params`, `arming_state`, `plan_link`,
  `diagnose_trap`, `maintenance_sweep`, plus the
  `TRAP_TYPES` / `TRAP_READBACK_SPEC` tables. Pure logic over
  the observe state dicts and placement site dicts. No imports
  from the harness, no DFHack/RPC, no I/O. Zero harness imports.
- `tests/test_traps.py` — 51 offline tests.
- This file.

## Where to call it

### 1. Defense planning — `planner.py`, in the defense / site-selection path

When the planner considers fort defense (or a new `defend`
goal), call `traps.plan_trap_line` with the placement-scored
trap sites:

```python
from dfagent_harness import placement, traps

sites = [placement.score_site(ctx, site, kind="trap",
                              subtype=subtype)
         for site in candidate_sites]
plan = traps.plan_trap_line(
    sites, trap_type=subtype, count=n,
    entrance=snapshot["entrance"], centre=snapshot["centre"])
```

- `plan["traps"]` are designs (see `design_trap`); the planner
  turns them into a build goal. `plan["refused"]` (a site on
  the entrance tile) and `plan["warnings"]` (a site on the
  approach segment blocks caravan wagons) go to the journal /
  the model as a named decision — never auto-executed. A
  placement that blocks the only entrance is refused by the
  module itself; the planner must not override the refusal.
- Trap sites come from `placement.score_site` with
  `kind="trap"` (already implemented: 1x1, subtypes
  cage/weapon/stonefall, path_position + door_stair scoring;
  traps are exempt from the 20-tile archer-radius gate).

### 2. Construction — `daemon.py` `RECIPE_DEFS`, via a new `build_trap` action

Add a recipe (ADVANCED_MECHANICS §0 shape) whose steps come
from `traps.plan_construction`:

```python
from dfagent_harness import traps

plan = traps.plan_construction(designs, state)
if not plan["ok"]:
    # fail fast: plan["missing"] names the shortfall,
    # plan["fix"] names the gathering step (e.g. designate_dig
    # for stone). Do not start a build that cannot finish.
    ...
recipe_steps = plan["steps"]  # {"task"/"action"/"verify"} dicts
```

- The `make_mechanism` step is UNVERIFIED: no harness job
  spec exists for making mechanisms (`JOB_SPECS` has none).
  The coordinator must add the mechanism job to
  `actions.JOB_SPECS` at live proof (the exact job type /
  reaction is not asserted here) before that step can run.
  Until then the step is a named gap, not a runnable step.
- The `build_trap` step needs a new entry in
  `actions.ACTIONS` (see §5 below). The `trap_exists` verify
  step is a state re-read (a building of type `Trap` at the
  pos); `buildings.lua` does not emit a trap subtype yet, so
  the verify matches on type + position only until §6 lands.

### 3. Arming and linking — DO NOT wire a link call yet

`traps.plan_link` returns `ok: False` with the link step
marked blocked: **no DFHack link-lever API exists**
(ADVANCED_MECHANICS §6). The two precedents are
`advfort.lua` `fake_linking` (self-described fake) and
`lever.rb` `PullLever` (pulls, does not link). The
coordinator must resolve a real link route live before any
lever is linked; until then, use self-triggered traps
(stone-fall, weapon, cage), which need no link at all.
`plan_link` is the module's way of saying that honestly —
do not wire around it by calling `fake_linking`.

`traps.arming_state` reads a trap record in the
TRAP_READBACK_SPEC shape (see §6). Until that read-back
lands it returns `"unknown"`; the assembler may render the
state once the fields exist, but must never render a claimed
state from the absence of fields.

### 4. Maintenance — `daemon.py`, once per planner tick (or per N ticks)

```python
from dfagent_harness import traps

trap_records = [b for b in state["buildings"]["list"]
                if b.get("type") == "Trap"]
sweep = traps.maintenance_sweep(trap_records, state,
                                threats=threats)
for diag in sweep["needs_attention"]:
    journal(...)  # jammed / out_of_ammo / triggered_empty /
                  # prisoner_held, worst first
```

- `diagnose_trap` sets `urgent: True` when a re-arm would
  send a mechanic within 20 tiles of a hostile — surface it,
  do not auto-send the mechanic. A `prisoner_held` diagnosis
  is a decision owed to the model (pit, tame, kill, leave);
  the harness does not choose.
- Until the §6 read-back lands every trap diagnoses
  `"unknown"`; that is the read-back gap, not a trap problem,
  and the sweep keeps it in a separate list for that reason.

## Harness changes the coordinator must make at merge time

These touch shared files, so this track did not make them:

1. **`src/dfagent_harness/actions.py`** — add a `build_trap`
   entry to `ACTIONS`, following the `build_furniture`
   pattern (`act_furniture.lua`: 1x1, Construct job, verify
   via the observe `buildings` section). Its PARAMS come
   from `traps.build_params(design)` (`kind: "Trap"`,
   `subtype`: a `df.trap_type` name, x/y/z).
2. **`src/dfagent_harness/lua/act_build.lua`** — the subtype
   lookup is hardcoded to `df.workshop_type[...]`; a trap
   subtype errors as "unknown workshop subtype". Make the
   lookup type-aware (`df.trap_type` for `Trap`), or add a
   new `act_trap.lua` on the `act_furniture.lua` pattern with
   a real subtype instead of `subtype=-1`. The doc names
   this in ADVANCED_MECHANICS §4.
3. **`src/dfagent_harness/lua/buildings.lua`** — add the
   TRAP_READBACK_SPEC fields for `building_trapst`
   buildings: `trap_type` (from `building_trapst.trap_type`),
   `loaded`, `jammed`, `contents`, `prisoner`. Trap
   buildings appear today as type `"Trap"` with no subtype;
   without this read-back no trap's arming state can be known.
4. **`src/dfagent_harness/actions.py` `JOB_SPECS`** — add the
   mechanism-production job (Mechanic's workshop). The exact
   job type / reaction name is UNVERIFIED and must be settled
   live; do not guess it from the wiki.
5. **`src/dfagent_harness/daemon.py` `RECIPE_DEFS`** — add
   the trap-build recipe (steps from
   `traps.plan_construction`, per §2 above).

## Live proof the coordinator owns

- A stone-fall trap built end to end live (mechanism made,
  stone loaded, trap exists in the buildings list at the
  planned pos), then triggered and re-armed by a mechanic.
- A weapon trap built live with 1-10 weapons; a cage trap
  built live with a cage (this also settles the §4
  discrepancy: DFHack's `trap_inputs` lists a mechanism
  only for cage traps with no cage in the filter list, while
  the wiki says a cage must be provided).
- The `df.trap_type` name for upright spear/spike traps,
  read live from DFHack's `buildings.lua` `trap_inputs`
  table (the module refuses to emit it until then).
- The trap state read-back (§6 above): loaded / jammed /
  contents visible in the observe state, and a triggered
  trap diagnosing `triggered_empty` (or `jammed` after a
  weapon-trap kill) in a live maintenance sweep.
- A lever-link route, resolved live (a real link, not
  `fake_linking`) — or the link step stays blocked and the
  gap stays open with the reason logged.
- A trap placed on the approach segment blocking a caravan
  wagon (named decision), and a trap refused on the entrance
  tile (never built).

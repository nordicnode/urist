# Levers

How levers operate in Dwarf Fortress 0.47.05, and how the harness
lets the AI use them. Written 2026-11-28 by the lever deep-dive
track. Every claim names its source. Anything only a live game can
settle carries an UNVERIFIED mark and a live-verification bar at
the end. The module is `src/dfagent_harness/levers.py`; the tests
are `tests/test_levers.py`.

## What a lever is

A lever is `building_trapst` with `trap_type == TrapType.Lever`
(0). It is NOT a `building_type`. Source: docs/ADVANCED_MECHANICS.md
§6, and the shipped DFHack script `hack/scripts/lever.rb:122`,
which refuses any building whose `_rtti_classname` is not
`building_trapst` or whose `trap_type` is not `Lever`.

A lever is built from 1 mechanism with the Mechanics labor
(b-m-l). It uses 0 power. It can be given a name, which is how a
player keeps track of what it does. Source: DF wiki "Lever" page,
read via the wiki index 2026-11-28.

The harness today cannot see a lever at all. `buildings.lua`
emits no `trap_type`, no lever `state`, and no `linked_mechanisms`
for Trap buildings, and `act_furniture.lua` has no Trap/Lever
build action. That read-back is the first wiring item in
INTEGRATION.md. Until it lands, every lever function in
`levers.py` answers "unknown" with the reason, never a guess.

## On and off: the state rule

A lever has an on/off state (`building_trapst.state`, 0 = off,
1 = on). Pulling a lever sends the lever's state to every linked
device. Devices follow the lever's state. They do not toggle.

That matters when several levers control one device. Two levers
both off, linked to one drawbridge: pull the first and the bridge
lifts. Pull the second and the bridge is told to open, which it
already has done, so nothing visible happens. Pull the second
again and the bridge comes down. The first lever, still in the
open position, must then be pulled twice to lift the bridge
again. The on/off state belongs to the lever, not the device.
Source: DF wiki "Lever" page, "On/Off vs Open/Close".

One exception: gear assemblies DO toggle. They flip on either
signal, on or off. Source: DF wiki "Lever" page, "On/Off vs
Open/Close" and "On/Off states".

Delayed devices ignore later signals until the first takes
effect. Pull a lever attached to a floodgate on then off in rapid
succession and the floodgate only answers the first signal,
whatever position the lever ends in. If a device receives both
an on and an off trigger in exactly the same tick, it changes
state: an open device closes, a closed device opens. Source: DF
wiki "Lever" page, "On/Off vs Open/Close".

Levers send their signals before furniture receives them in any
given tick, so build order does not affect lever timing. Source:
DF wiki "Lever" page, "Linking".

## What a lever controls

From the DF wiki "Lever" page, "Activation of the devices" and
"On/Off states". Delay is in game steps.

| Device | Delay | Lever on | Lever off | Reversible |
| --- | --- | --- | --- | --- |
| Door | 0 | opens | closes | yes |
| Hatch | 0 | opens | closes | yes |
| Floodgate | 100 | opens | closes | yes |
| Grate (wall/floor) | 100 | opens | closes | yes |
| Bars (vertical/floor) | 100 | opens | closes | yes |
| Bridge | 100 | raises or retracts | returns to normal | yes |
| Upright spear/spike | 40 | retracts | extends | yes |
| Gear assembly | 0 | toggles | toggles | yes |
| Track stop | 0 off / 40 on | disables | enables | yes |
| Support | 0 | collapses (cave-in) | collapses (cave-in) | NO |
| Cage | 0 | deconstructs, releases occupants | deconstructs, releases occupants | NO |
| Restraint | 0 | deconstructs, releases creature | deconstructs, releases creature | NO |

Notes:

* Once a door or hatch is linked, it is either fully open or
  sealed shut. There is no "closed but openable by a dwarf"
  state anymore.
* A bridge linked to one lever cannot open one passage and close
  another with the same pull, because every device follows the
  same on/off rule. An airlock uses two different device types
  (for example a floodgate in one passage and a raising bridge
  in another) so one pull opens one path and closes the other.
* Track stop and Restraint building_type names are UNVERIFIED:
  neither appears in the harness runtime fixture
  (`tests/fixtures/runtime-enums-0.47.05-r8.json`,
  `building_types`). The module refuses them as link targets
  until their names are verified live.
* A cage trap, weapon trap, and stone-fall trap are
  self-triggered. They fire on their own and a lever link does
  nothing for them. Only an upright spear/spike trap needs a
  lever (or pressure plate) to fire. The upright spear/spike
  `df.trap_type` name is UNVERIFIED: it is in neither the
  runtime fixture nor the traps track's tables.

## Linking

Linking costs 2 mechanisms per linked device: one at the device
end, one at the lever end. That is 3 mechanisms total per linked
device including the 1 that built the lever. A dwarf with the
Mechanic labor (`MECHANIC`, `df.unit_labor`) does the linking
through a LinkBuildingToTrigger job. Source: DF wiki "Lever"
page, "Linking", and the Mechanism page.

A single lever can link to any number of devices, and each
device can have any number of levers. There is no way to
de-link an object without disassembling either the object or
the lever. When a one-shot device (cage, support, restraint)
fires, its mechanism is left on the floor nearby and can be
recovered, but the mechanism in the lever stays in the lever
until the lever itself is deconstructed. Keep permanent and
one-time linkages on separate levers. Source: DF wiki "Lever"
page, "Linking".

The mechanism used for a link is chosen automatically, oldest
first (wiki, as of 50.04). Whether 0.47.05 chooses the same way
is UNVERIFIED. Mechanisms next to magma must be magma-safe or
they melt or burn and the linked object deconstructs. Source: DF
wiki "Mechanism" page.

### The link data model

From `hack/scripts/gui/advfort.lua:1028-1049`, which shows the
end state a real link produces (the read-back specification —
see below, never the construction route):

* The lever-end mechanism is moved into the lever
  (`dfhack.items.moveToBuilding(item1, lever, 2)`).
* The target-end mechanism is moved into the target building
  (`dfhack.items.moveToBuilding(item2, building, 2)`).
* The target-end mechanism gets a `general_ref_building_triggerst`
  (BUILDING_TRIGGER) ref pointing at the lever.
* The lever-end mechanism gets a
  `general_ref_building_triggertargetst` (BUILDING_TRIGGERTARGET)
  ref pointing at the target.
* The lever's `linked_mechanisms` vector gets the target-end
  mechanism.
* Doors and hatches get `door_flags.operated_by_mechanisms = true`.

The general ref types are attested in the shipped
`hack/symbols.xml` (`general_ref_building_triggerst`,
`general_ref_building_triggertargetst`).

### The link route (one route) and the read-back spec

The earlier record said "no DFHack link-lever API was found".
That is true of shipped commands, but it understates what the
shipped code contains. There is ONE link route, and it is
live-proven (2026-11-30, scratch fort: job 1301 linked lever 8
to door 9, link read back complete, two pulls moved the door).
The harness links levers on that route.

Route 1: the real LinkBuildingToTrigger job. `df.job_type.
LinkBuildingToTrigger` IS in the harness runtime fixture
(`job_types`, index 146). The commented-out code in
`gui/advfort.lua` `LinkBuilding` shows the exact shape: a job
of that type on the lever, two TRAPPARTS items with roles
`LinkToTarget` and `LinkToTrigger`
(`df.job_item_ref.T_role`), with pre-actions (set filters,
assign job items, assign link refs) and post-actions (assign
building ref, assign link roles). This is the genuine in-game
mechanic: a mechanic dwarf walks over and does the linking.
The harness builds this job with `levers.link_job_spec` and
`src/dfagent_harness/lua/act_link_lever.lua`, and reads the
result back with `probe_link.lua` +
`levers.verify_link_readback`. PROVEN live 2026-11-30: the
harness created the job on the scratch fort (job 1301, lever 8,
door 9, mechanisms #6624/#6632), a mechanic worked it, and the
link read back complete — the commented code was the shape, the
probe is the proof.

The read-back spec: the `fake_linking` end state. The data
manipulation in `gui/advfort.lua:1028-1049` writes exactly
the data structures a real link writes (above), but it skips
the dwarf job entirely: no mechanic, no hauling, no time. It
is self-described "fake" because it fakes the process, not
because the data is wrong — and that is exactly why it is the
specification for VERIFYING a link and NEVER a construction
route. The harness never moves mechanisms, writes refs, or
sets door flags itself. If the job route fails, the failure is
reported with evidence and the link stays blocked; there is
no fallback (Mikey, 2026-11-29: "It's important that it gets
properly implemented"). The default — the only — route is the
job.

## Pulling

The legit pull is a PullLever job. From the shipped
`hack/scripts/lever.rb` (`lever_pull_job`):

* Create a `GeneralRefBuildingHolderst` ref with the lever's
  building id.
* Create a job of type `PullLever`, at the lever's center
  position, with that ref attached.
* `flags.do_now = true` when pulling at high priority.
* Append the job to the lever's `bld.jobs` and call
  `df.job_link job`.

That is the same as querying the lever in game and ordering a
pull. It needs a dwarf with the PULL_LEVER labor
(`df.unit_labor`, in the runtime fixture). The dwarf may be a
long way away, so a pull is never instant, and the delay can
result in Fun. Source: `lever.rb` and the DF wiki "Lever" page.

The cheat pull (`lever.rb` `lever_pull_cheat`, `--now` /
`--cheat`) iterates `linked_mechanisms`, calls
`setTriggerState` on each target, and toggles the lever state
at once. The harness NEVER uses it: it bypasses the dwarf and
the job system, which is a shortcut past real mechanics. Its
state semantics are also suspect (it sets each target to the
lever's pre-toggle state, then toggles the lever), and that is
UNVERIFIED. It is recorded here only so nobody rediscovers it
as a shortcut.

An unlinked lever can still be pulled. It is a high-priority
job, and the pulling dwarf ends up standing at the lever with
no job. Players use this deliberately to move a dwarf
somewhere ("Urist's lever"). The harness treats an unlinked
pull as a move, not a device action, and requires the purpose
to be named. Source: DF wiki "Lever" page, "Other uses".

## Mechanism quality

Mechanism quality determines the skill with which weapon traps
swing or fire their weapons and stone-fall traps drop their
boulder. It does not affect the probability of a weapon trap
jamming or how quickly a weapon trap refires. Artifact
mechanisms get the same bonus as masterworks. Quality does not
affect activation speed. Source: DF wiki "Mechanism" page and
"Lever" page, "Linking".

## How the AI uses levers

The rules `levers.py` enforces, in plain words:

* The model is shown levers, not told about them. The snapshot
  names each lever, which way it stands, what it controls, and
  whether a pull is already pending. Unknown fields are named
  as unknown.
* A pull is a plan, not an order. `plan_pull` checks the lever
  identity, refuses a duplicate pull order, refuses a pull on
  an unlinked lever without a named purpose, warns about
  delayed devices and gear-assembly toggling, and warns when
  another lever on the same target stands the other way.
* A pull that destroys something (Support, Cage) is refused
  unless the model confirms it explicitly. The harness never
  decides an irreversible pull on the model's behalf.
* A link is refused, full stop, until the job route is proven
  live. The model must not be told it can link a lever.
  `plan_link` validates the lever and the targets and names
  the one route (the LinkBuildingToTrigger job) and the
  read-back spec, but its step is blocked and its `ok` is
  False.
* The model keeps its freedom inside those bounds. The harness
  gives it the true state, the device rules, and the safety
  checks, and the model chooses which lever to pull and when.
  The harness does not hand it a checklist of pulls.

## Model presentation

The Lever section of the snapshot is one line per lever, capped
at 5, then a summary line when more exist:

`Lever #12 'Main Gate' at [34, 23, 174]: state off, linked to Floodgate #41 (closed), Bridge #55 (normal)`

The line carries the lever id and name, its position, its
state, any pending pull order, and each linked device with its
current state. When the state or the links are unknown because
the read-back has not landed, the line says so instead of
guessing. The snapshot never carries the full mechanism
inventory or the link-route internals: those live in
`plan_link` and INTEGRATION.md, not in the model's face.

## Live-verification bar

A lever is proven only when each of these is shown live on a
real fort. Until then every one of them is UNVERIFIED.

1. Read-back: build a lever, then read it back through
   `buildings.lua` and confirm `trap_type` is `Lever`, `state`
   is 0/1, and `linked_mechanisms` is present.
2. Link: run a LinkBuildingToTrigger job on the scratch fort
   (mechanic does the linking) and verify the link reads back,
   with both mechanisms in place and the right refs. If the job
   fails, record that failure with the evidence (the job record
   as created, the mechanic's state, any cancellation reason)
   and stop: the link stays blocked and there is no fallback.
   The full procedure is docs/integrations/INTEGRATION-LEVER1.md.
3. Pull: queue a PullLever job on a linked lever and verify the
   target changes state, with the dwarf walking over first.
4. Delay: pull a lever linked to a floodgate and verify the
   gate takes 100 steps and ignores a second rapid signal.
5. On/off rule: two levers on one bridge, pull one, then the
   other, and verify the bridge follows the last pull, not a
   toggle.
6. Gear assembly: pull a lever linked to a gear assembly twice
   and verify it toggles both times.
7. One-shot: link a lever to a support on the scratch fort,
   confirm the pull, and verify the cave-in. (Scratch fort
   only. Never on the main fort.)
8. Mechanism choice: link with several mechanisms available
   and record which one the game picks, to settle whether
   0.47.05 picks oldest first.

## Sources

* DF wiki "Lever" page (wiki index, read 2026-11-28).
* DF wiki "Mechanism" page (wiki index, read 2026-11-28).
* `third_party/df_47_05/hack/scripts/lever.rb` (shipped DFHack
  0.47.05-r8): `lever_pull_job`, `lever_pull_cheat`,
  `lever_descr`, `lever_list`.
* `third_party/df_47_05/hack/scripts/gui/advfort.lua:1028-1049`
  (`fake_linking`) and `LinkBuilding` (~1050-1110, commented-out
  makeJob shape for LinkBuildingToTrigger).
* `third_party/df_47_05/hack/symbols.xml`:
  `building_trapst`, `general_ref_building_triggerst`,
  `general_ref_building_triggertargetst`.
* `tests/fixtures/runtime-enums-0.47.05-r8.json`:
  `building_types` (Door, Floodgate, Bridge, Trap, AnimalTrap,
  Support, Cage, Hatch, GrateWall, GrateFloor, BarsVertical,
  BarsFloor, GearAssembly), `unit_labors` (MECHANIC,
  PULL_LEVER), `job_types` (LinkBuildingToTrigger, PullLever).
* `src/dfagent_harness/lua/buildings.lua`: emits no trap_type,
  state, or linked_mechanisms today.
* `src/dfagent_harness/lua/act_furniture.lua`: no Trap/Lever
  build action.
* `src/dfagent_harness/actions.py` JOB_SPECS: no PullLever,
  no LinkBuildingToTrigger. The link job is created by the
  dedicated helper `src/dfagent_harness/lua/act_link_lever.lua`
  (LEVER-1), not through JOB_SPECS, because it needs job items
  with roles and two general refs, which the workshop-job path
  cannot express.
* `docs/ADVANCED_MECHANICS.md` §6: the starting spec, now
  refined by the two link routes above.

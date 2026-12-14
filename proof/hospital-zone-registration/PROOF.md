# Lua hospital zone registration — proof

Track `track/hospital-zone-registration`, base main `46f0e89`
(rebased onto `28d1a7f` before the suite), 2026-12-14.
Scratch: cloned DF at `scratch/hospital-zone/df`, display
`:194`, RPC 5094, HTTP 8894 (no daemon), save `r2212-zok`
(Zokunthob 1052-05-09, 24 citizens). Probe:
`proof/hospital-zone-registration/probe.py`. Stack recorded
in `scratch/hospital-zone/stack.json`, torn down verified
(see Teardown).

## Verdict

**Root cause found and fixed; treatment at a lua-created
hospital zone live-proved** (recovery, Rest, diagnosis,
dressing + immobilize completion, supply hauling). Suture
jobs generate but cannot complete in this fort: it has zero
usable thread (all 4703 THREAD items are underground spider
webs) — thread/soap supply production is the remaining
hospital remainder, not zone registration. USE_CASES row 13
updated to say exactly this.

## Root cause

`constructBuilding` registers a civzone in
`world.buildings.other` category vectors by its **initial**
type (Home, 0). `act_zone.lua` flipped `type` to
ActivityZone (9) and set the kind flag afterwards, which
does not re-register: the zone landed in ANY_ZONE but not
**ACTIVITY_ZONE**, the vector the game's zone logic
iterates. An unregistered zone is inert.

Exploratory leg (same scratch, pre-fix): lua hospital #26
at (91,105,55) with is_room=true from birth, bed/table/chest
built inside as children (parents linked), DIAGNOSE/
SUTURING/DRESSING_WOUNDS/SURGERY/BONE_SETTING/
RECOVER_WOUNDED staffed on Kûbuk 10122 + Rakust 10164, CMD
appointed and verified (histfig 74630), supplies_needed and
gather_flags flipped on by hand — still zero
StoreItemInHospital/healthcare jobs and cur_* all 0 over
tens of thousands of ticks; an ambulatory rq_diagnosis
patient never rested or was diagnosed. A UI-designated
hospital #41 at (101,101,55), furnished the same way,
hauled cloth to the 50000 cap, buckets 2, splints/crutches
rising, StoreItemInHospital jobs at its chest, while #26
stayed at 0 beside it.

Full recursive struct diffs (every field, UI #41 vs lua
#26, plus bed/table/chest pairs) were identical apart from
position/age/cur_*/supplies_needed state. Registry diff:
both in IN_PLAY/ANY_ZONE, beds in ANY_HOSPITAL, chests in
ANY_HOSPITAL_STORAGE — only ACTIVITY_ZONE differed
(UI present, lua absent; count 5 = 4 UI pens + UI hospital).
Inserting #26 into ACTIVITY_ZONE (`vec:insert('#', b)`)
started StoreItemInHospital hauling to its chest
immediately: cur_cloth 0 → 30000, buckets 0 → 1 within
~6000 ticks.

UI defaults (every kind designated through the UI,
simulateInput staging in scratch only): is_room=true for
ALL kinds, gather_flags pick_trees/pick_shrubs/
gather_fallen=true for all kinds; hospital additionally
hospital.supplies_needed all true, supply_recheck_timer=
100. constructBuilding leaves all of those false/0.

## Fix

- `act_zone.lua`: after type/flags, set the UI defaults
  (is_room, gather_flags; hospital supplies_needed +
  timer 100) and insert the zone into ACTIVITY_ZONE if
  absent; result carries is_room +
  activity_zone_registered.
- `buildings.lua`: Civzone entries carry `zone_registered`
  (ACTIVITY_ZONE membership; omitted if unreadable) so an
  inert pre-fix zone is visible in the observe state.
- `actions.create_zone`: verification fails unless the
  read-back building has zone_registered=true (both the
  floor and irrigation branches) — an unregistered zone is
  never reported created.

Existing lua zones created before this fix (e.g. in the
live fort) stay unregistered/inert; zone_registered now
makes them visible, but no repair route is wired —
remainder, named below.

## Clean proof leg (fresh reload, fixed code)

- Baseline tick 144801: 4 UI pens, all zone_registered=
  true, no hospital.
- create_zone hospital #26 at (91,105,55) 3x3:
  zone_registered=true on read-back; dump: is_room=true,
  registered=true, gather true/true/true, timer=100,
  needed=buckets,cloth,crutches,plaster,soap,splints,
  thread, cur_* 0.
- Generality: create_zone meeting_area #27 at (94,97,55)
  zone_registered=true; deconstruct_building #27, then
  in_activity_zone=false and building gone (no dangling
  registry entry).
- Furnishing: make_table/make_chest at Carpenter's #3;
  Bed #28 (91,105,55), Table #29 (92,105,55), Chest #30
  (93,106,55) — children 28:Bed,29:Table,30:Box.
- Staffing: DIAGNOSE/SUTURING/DRESSING_WOUNDS enabled on
  Kûbuk 10122 and Rakust 10164 (RECOVER_WOUNDED and
  Rakust's DRESSING_WOUNDS already on); CMD appointed to
  Kûbuk, verified in group entity assignments
  (CHIEF_MEDICAL_DWARF histfig 74630 = Kûbuk).
- Wound staging disclosed: Doren 10123 teleported +8z,
  real fall. Tick 158265: victim already on the hospital
  bed (91,105,55), job Rest, wounds=2, flags
  needs_healthcare,rq_dressing,rq_immobilize,rq_suture
  (diagnosis already done — prescribed treatments, no
  rq_diagnosis), cur_buckets=1, cur_crutches=2.
- Tick 159255: rq_dressing cleared, ImmobilizeBreak job,
  StoreItemInHospital x2 at chest (93,106,55),
  cur_cloth=46000, buckets=2, splints=1, crutches=3.
- Tick 160269: rq_immobilize cleared; only rq_suture
  remains, cur_cloth=56000. GiveWater and Suture jobs
  generate repeatedly (ticks 162274, 164070, 168118) but
  Suture cannot complete: cur_thread=0 and the fort has
  no usable thread (4703 THREAD items, all spider_web
  underground; 0 non-web). Final state tick 173732,
  paused: victim Rest on bed, flags
  needs_healthcare,rq_suture, chest contained_items=13,
  cur cloth 56000 / buckets 2 / splints 1 / crutches 3 /
  thread 0 / soap 0 / plaster 0.

## Tests

- New `tests/test_hospital_zone_registration.py`: lua
  registration + UI-default pins, buildings.lua
  zone_registered pin, create_zone registered read-back
  passes, unregistered/malformed read-back table
  (False/None/missing/"yes"/1) refused as verification
  failures. Fixtures grounded in the live values above.
- `tests/test_irrigation.py` fake updated to the live
  read-back shape (zone_registered=true).
- Targeted: registration + irrigation 47 passed. Ruff
  clean on touched files incl. probe.py.
- Full offline suite (exact AGENTS invocation, worktree
  PYTHONPATH=src): 9451 passed, 2 skipped, 13 deselected, 1989 subtests passed (542.79s).

## Remainders

- Thread/soap supply production (suture completion,
  cleaning): hospital supplies step is still log-only;
  no process_plants/spin job spec, no Farmers workshop
  route exercised. This fort cannot suture anyone.
- Repair of pre-fix unregistered zones already in a fort:
  visible via zone_registered, no repair action wired.
- Traction-bench make job spec, CMD appointment as a
  planner step, furniture item auto-production,
  probe_depot Civzone overlap (from hospital-chain,
  unchanged).

## Teardown

`teardown_scratch.py teardown --stack
scratch/hospital-zone/stack.json` rc=0: DF pid 107430
SIGKILLed, Xvfb pid 93930 SIGTERM exited, "stack
'hospital-zone' is DOWN (all pids gone, ports free)";
`check` rc=0; ports 5094/8894 free; :194 socket gone.
Main live fort and other tracks' scratch untouched.

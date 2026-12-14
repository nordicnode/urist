# Hospital chain + diary pet-death owner naming — proof

Track `track/hospital-chain`, base main `2b0180e`, 2026-12-14.
Scratch: cloned DF at `scratch/hospital-chain/df`, display `:193`,
RPC 5093, save `r2212-zok` (Zokunthob 1052-05-09, 24 citizens).
Probe: `proof/hospital-chain/probe.py` (legs baseline / wound /
hospital / treatment / pet). Stack recorded in
`scratch/hospital-chain/stack.json` before each run and torn down
verified at the end (see Teardown).

## Verdict

- **Diary pet-death owner naming: PROVED live end-to-end.**
- **Hospital chain: PARTIAL.** Triage, zone creation, furnishing,
  staffing, chief-medical-dwarf appointment, recovery and
  diagnosis live-proved; treatment completion (suture, supply
  hauling) UNVERIFIED because a lua-created hospital zone is
  inert — recovery/diagnosis only happened at a UI-designated
  zone. USE_CASES row 13 updated to say exactly this.

## Baseline findings (live, r2212-zok)

1. **Wound ≠ patient.** Kûbuk Ildomdumat (10122) and Zasit Nerreg
   (10127) carry syndrome wounds with every `unit_health_flags`
   rq_* flag false — no treatment job will ever generate, yet
   wound-count triage called them patients and the hospital step
   would fire forever. Fix: `units.lua` citizen records carry
   `health_flags` (true flag names, indices 0–10 verified live);
   triage counts a patient only when flags intersect
   {needs_healthcare, rq_diagnosis, needs_recovery} (absent flags
   keep the wound heuristic). Patient records carry
   `prescribed_treatments` from the rq_* flags. Baseline after
   fix: `patients: 0`, hospital step `None`.
2. **No DIAGNOSE/SUTURE skill anywhere** → staffing gaps with
   best=None held forever. Fix: daemon staffing fallback picks the
   first sane, unwounded citizen not already holding the labor
   (never the patient).
3. **Furniture spellings wrong/missing.** Chest building type is
   `Box`, item `BOX` (no CHEST item, no Chest building type);
   `TractionBench`/`TRACTION_BENCH` missing from FURNITURE_ITEMS.
   Verified live: building_type.TractionBench=45,
   item_type.TRACTION_BENCH=83, job_type.ConstructTractionBench=207.
4. **Zone site search underground-only** held the zone step
   forever on a surface fort. Fix: underground (5x5, 3x3) then
   surface 3x3.
5. **Furniture could never be built in the zone:**
   `probe_site.lua` treated the Civzone itself as overlapping
   ("site not free: building Civzone #26 overlaps site"). Fix:
   Civzone exempt from overlap problems (abstract; furniture is
   built inside zones by design). `probe_depot.lua` has the same
   overlap code — deliberately not changed (untested), remainder.
6. **Order:** zone → bed → staffing → table/chest → supplies log.
   Table/chest must not block staffing (no accessible TABLE item
   held the whole chain live). Traction bench missing does not
   block (compound fractures only; no queue_job spec yet).

## Hospital leg (live)

Staging disclosed: victim teleported above open ground, real fall
wound (a wild wolf was killed by the fort unwounded; a created
goblin invader flagged active_invader crashed the scratch DF on
unpause). Doren Kikrostmonang (10123), fall 8z: wounds=1,
flags [rq_diagnosis, needs_recovery, needs_healthcare, rq_crutch].

Daemon-equivalent loop (summary → hospital_next_step →
_resolve_hospital_step → execute; planner decide() validation is
offline-tested, not exercised live):

- create_zone: hospital zone #26 at (91,105,55) 3x3 (surface
  fallback site).
- build_furniture Bed #27 at [91,105,55] inside the zone.
- labor_toggle DIAGNOSE on Kûbuk Ildomdumat (10122) via unskilled
  fallback; SUTURING likewise. Staff gaps: none after.
- Table: no accessible TABLE item → make_table at Carpenter's #3
  (model route), then Table #28 built at [92,105,55].
- Chest: existing BOX items cancel construction ("unknown
  material Chest", twice) → make_chest, then Chest #30 and #32
  built. Two chests = needed count.
- Supplies step: log (soap shortfall) — production not wired,
  remainder.
- Chief medical dwarf appointed: Kûbuk (appoint_noble, verified
  in entity assignments: CHIEF_MEDICAL_DWARF histfig 74630).
- After: `Hospital: present; patients: 1; staff gaps: none;
  supply shortfalls: soap; furniture missing: traction_bench.`

## Treatment leg (live, partial)

At the lua-created zone: patient on the hospital bed for ~20000
ticks, zero healthcare jobs; RecoverWounded generated repeatedly
and cancelled silently; no supply hauling (cur_* all 0). A
UI-designated hospital zone (keystrokes, at (101,101,55)) then
recovered the patient to it and diagnosis prescribed rq_suture
(rq_diagnosis/rq_crutch cleared). Field diff UI vs lua zone:
`is_room` true vs false only — `act_zone.lua` now sets
is_room=true for hospital, but that alone did not make the lua
zone functional (no recovery/suture/supply jobs over ~30000
further ticks; ANY_HOSPITAL=1, ANY_HOSPITAL_STORAGE=2 registered).
Remaining registration difference unidentified — named remainder,
not silently dropped. Treatment completion UNVERIFIED.

Remainders: lua hospital-zone registration; traction-bench make
job spec (mechanic's workshop: table+mechanism+rope/chain);
soap supply production (log-only step); furniture item
auto-production in the planner (probe used the model route:
queue_job make_* then retry); CMD appointment as a planner step
(probe appointed directly); probe_depot Civzone overlap.

## Pet-death leg (live, PASS)

- units.lua livestock record carries `owner` (animal's Pet slot):
  Stukos Uzolluslem (10206) owner 10205; Kosoth Shorastrimtar
  (10203) owner 10200.
- Watcher installed in scratch (production route); death staging
  disclosed: wolf, repeated 12–16z falls, flags2.killed,
  Dragonfire flow and a created dragon all failed to kill the
  cat; blood_count zeroed (exterminate route) — death event,
  report, poller and diary pipeline are the real ones.
  Note: dead animals stay in the livestock list (units.lua dead
  bucket is citizen-scoped), so the watcher UNIT_DEATH record is
  the death path, not a snapshot diff.
- Poller (prev_state = pre-death collect) published unit_death
  with owner_name "Sigun Osoderush", owner_id 10205.
- day_events: pet_deaths [{Stukos Uzolluslem, CAT, owner Sigun
  Osoderush, 10205, 10206}], wildlife_deaths 0, report "Stukos
  Uzolluslem, Cat (Tame) has been found dead."
- Diary prompt line: "Pet death: Stukos Uzolluslem the CAT, Sigun
  Osoderush's pet, died today (the record does not give the
  cause)." The raw found-dead announcement is deduped out of the
  prompt (double-telling). Validator accepts the true owner and
  rejects Kûbuk Ildomdumat as owner.

## Tests

- New `tests/test_hospital_chain_pet_death.py`: 14 tests (watcher
  owner carry/drop-malformed, day_events pet death vs wildlife,
  validator accept/reject/no-signal, diary line + report dedup,
  triage syndrome-not-patient, prescribed treatments, no-patient
  step None, furniture-before-staffing + traction non-blocking +
  table/chest not blocking staffing, resolve furniture tile,
  staffing fallback, furniture item spellings). Fixtures grounded
  in live ids/names above.
- `tests/test_hospital_wiring.py`: two held-behavior tests updated
  to fallback semantics + no-eligible-citizen case.
- Targeted runs: pet-death+day_events 74 passed;
  hospital+hospital_wiring+events 231 passed; diary files 396
  passed; hospital trio 84 passed. Ruff clean on all touched
  files incl. probe.py.
- Full offline suite (exact AGENTS invocation): **9357 passed,
  2 skipped, 13 deselected, 1973 subtests passed** (616.60s).

## Teardown

`teardown_scratch.py teardown --stack
scratch/hospital-chain/stack.json` rc=0: DF pid 83708 SIGKILLed,
Xvfb pid 1993 SIGTERM exited, "stack 'hospital-chain' is DOWN
(all pids gone, ports free)"; `check` rc=0; ports 5093/8893 free;
:193 socket gone. Main live fort and other tracks' scratch
untouched throughout (VM restart mid-track killed all DFs once;
scratch rebuilt from the recorded stack).

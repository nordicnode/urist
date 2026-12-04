# INTEGRATION — R2-11 hospital/healthcare

Pure-logic track: branch `track/r2-11-hospital`, commit
`e243794` (worktree `~/workspace/df-agent-harness-worktrees/hospital`).
Wiring + live proof track: branch `track/hospital-healthcare`
(this branch), which cherry-picked `e243794` and did the wiring
below. The wiring point the pure-logic track left for merge time
is now done — this file records what was wired, not what is left
to wire.

## What the track built

* `src/dfagent_harness/hospital.py` — pure logic, zero harness
  imports, no RPC. `plan_hospital`, `assess_hospital`,
  `triage_patient`, `triage_all`, `staffing`, `supply_status`,
  `propose_treatment`, `hospital_summary`.
* `tests/test_hospital.py` — 42 offline tests (incl. a
  malformed-input table).
* This file.

## Wiring (done on `track/hospital-healthcare`)

In `daemon.py::_planner_tick`, after the full state collect
(same place the R2-3 suspended-job diagnoser runs),
`hospital_summary(state)` runs once per tick and:

1. The `brief` (one line) is journaled (kind `hospital`) only
   when it changes (new patient, new gap, new shortfall,
   hospital appearing) — never per tick. It is NOT pasted into
   the snapshot: the model sees the hospital state through the
   planner decision's reason, the same route as the LP-13 trend
   rules (0 tokens when idle).
2. `survival.hospital_next_step` maps the summary onto the one
   next step (zone first, then staffing, then supplies) and the
   daemon passes it to `planner.tick` as `hospital_step`;
   rule 2e in `decide()` emits it. The zone step builds via
   `create_zone` (`zone_type` "hospital", 5x5 on a verified
   surface site, or 3x3 from the underground search) on a
   verified site from the placement cache (`hospital_zone_site`)
   — no verified site, no build (held log instead). `plan_hospital`
   still gives the furniture/supply checklist for the model;
   the daemon does not auto-build furniture.
3. A staffing step enables the missing labor via the existing
   `labor_toggle` action (`on: True`) on the recommended dwarf:
   the daemon resolves the summary's best candidate (by name)
   to a unit id (`daemon._resolve_hospital_step`). No
   resolvable dwarf, no toggle (held log instead). Diagnosis
   cover is the blocker: without a diagnostician no patient
   can be treated.
4. A supplies step is a log naming the shortfall — never a
   silently zeroed shortfall, and never an auto-queued
   production order (soap / splints / cloth / plaster
   production is a follow-up, not built here).
5. `propose_treatment(patient)` is NOT called per tick by the
   daemon: there is no diagnosed-treatment field in the
   observe state, so every patient reads undiagnosed and the
   proposal would always be `diagnose`. A `"surgery"` proposal
   carries `requires_model_decision: True`: surface it to the
   model and let the model decide; never auto-queue surgery.
   Routine diagnosed procedures (bone setting, suturing,
   dressing) may be queued by the daemon once a diagnosis exists
   — that needs a diagnosis read first (follow-up).

## Lua extensions (findings from the pure-logic track)

1. **buildings.lua — zone kind. DONE on this branch.** Civzone
   entries now carry `zone_kind` (the `zone_flags` kind name:
   hospital, meeting_area, ...) and `hospital_summary`
   derives the zones list from the buildings list when no
   explicit `zones` list is given, so `hospital_present` is
   exact instead of unknown. `placement.build_score_context`
   already consumed `zone_kind` for its zone affinity rows.
2. **units.lua — wound detail. NOT DONE (follow-up).** Wounds
   arrive as `{"id", "parts"}` only. Triage severity is
   therefore a heuristic over wound count and parts, and
   treatments are possibilities pending diagnosis. Emit per
   wound: body part name, wound type (cut/bruise/fracture/etc.
   — whatever `wound` exposes), bleeding flag, and infection
   flag. Then `triage_patient` can name the actual treatment
   instead of a severity guess, and the severity thresholds
   (currently 3 wounds / 5 parts = critical, 2 / 3 = serious)
   can be replaced by game facts. The thresholds are a track
   choice and need live tuning either way.

## Live proof (scratch fort region5, 2026-12-04, daemon 8771 / DF 5003)

Scratch fort: region5 (old Udibendok), year 245. One citizen —
Ingish èrithònul, wounded (1 wound, 4 parts → serious), insane;
77 animals, 12 ghosts. The fort is one dwarf from extinction, so
items 4–5 are not provable here; recorded honestly below.

1. **Triage + brief — PROVED.** Tick 194001 journal event:
   "Hospital: absent; patients: 1 (1 critical, 0 serious, 0
   minor)" — severity later settled to serious as the wound
   state stabilised (ticks 197020+: "1 (0 critical, 1 serious,
   0 minor)"). The brief is journaled only on change.
2. **Zone designated live — PROVED.** Tick 203455 the daemon
   fired `needs:hospital:zone` → `create_zone` at (82, 82, 49)
   3x3 (underground fallback: no 5x5 fits the dug rooms at
   z=49; `find_sites` returned 3x3 at (82,82,49) and (92,92,49)).
   Live read-back: Civzone #31, `zone_kind: "hospital"`,
   rect x82–84/y82–84/z49. `hospital_summary` then reports
   `hospital_present: True`, scope "hospital zone", furniture
   counted inside the rect (0 bed/table/traction_bench/chest).
   Journal tick 206508: "Hospital: present; ... furniture
   missing: bed, table, traction_bench, chest." The action's
   own read-back said "created" but the postcondition FAILED
   it — root cause found live: `_check_create_zone` matched
   `type == "ActivityZone"`, which is the df.civzone_type value,
   not the building type the game emits ("Civzone"). Fixed in
   this track (predicate now Civzone + rect + zone_kind when
   present, with meeting/pasture alias normalisation); verified
   live against the real before/after states: `verify(
   "create_zone", {hospital, (82,82,49), 3x3})` → **pass**
   ("Civzone #31 @ (83, 83, 49)"). The pre-fix failure is
   preserved in the journal (tick 203455, ok=0) — the zone was
   real, the checker was wrong.
3. **Staffing — DEGRADED CORRECTLY, execution NOT provable
   here.** Tick 206508: `needs:hospital:staffing:held` —
   "hospital staffing held: no dwarf resolved" (Ingish has no
   healthcare skills; the daemon holds instead of toggling an
   unskilled dwarf — by design). Manual `labor_toggle`
   (DIAGNOSE on Ingish, unit 10830) failed with "no such
   citizen": live Lua check shows `dfhack.units.isCitizen`
   is false for Ingish — he is insane and no longer a citizen,
   so act_labor.lua correctly refuses. No sane citizen exists
   on this fort to prove the toggle + staffing read-back; the
   resolution path is covered by `TestResolveHospitalStep`
   offline. Supplies: live stocks read in the summary
   (thread/cloth/soap counts; soap shortfall reported, then
   "none" when a soap stock appeared).
4. **Real diagnosis/treatment/healing — NOT PROVEN** on this
   fort (lone insane dwarf, no diagnostician). Follow-up needs
   a fort with a sane wounded dwarf + a skilled diagnostician.
5. **Surgery as model decision — NOT PROVEN** on this fort
   (same reason). Code: `propose_treatment` marks surgery
   `requires_model_decision: True` and the daemon never calls
   it per tick; the rule never auto-queues it.

## Known bounds (do not paper over these)

* Triage severity is a heuristic (see above); a 1-part wound
  could still be an organ hit. Never present severity as a
  diagnosis.
* Plaster-powder stock is unknown unless the caller passes
  `plaster_powder_units` — the stocks section has no powder
  material breakdown. Water on hand is unknown (map state).
  Crutch need is unknown (leg injuries invisible in the
  observe state). All three stay `None` with a reason, never 0.
* No feed-patients labor exists in the 0.47.05 runtime enum, so
  patient feeding is not staffable by labor in this module.
* Traction-bench / chest enum spellings (`TractionBench`,
  `Chest`, `Box`) are the track's mapping from
  `df.building_type` names; live proof should confirm them
  against a real buildings list.

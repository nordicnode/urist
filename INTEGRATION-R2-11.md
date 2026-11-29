# INTEGRATION — R2-11 hospital/healthcare

Track commit: branch `track/r2-11-hospital` (see `git log`; the
final hash is in the track's completion report).
Worktree: `~/workspace/df-agent-harness-worktrees/hospital`
Branch: `track/r2-11-hospital`

## What the track built

* `src/dfagent_harness/hospital.py` — pure logic, zero harness
  imports, no RPC. `plan_hospital`, `assess_hospital`,
  `triage_patient`, `triage_all`, `staffing`, `supply_status`,
  `propose_treatment`, `hospital_summary`.
* `tests/test_hospital.py` — 42 offline tests (incl. a
  malformed-input table).
* This file.

Nothing else was touched. No live game was touched.

## Wiring point (coordinator does this at merge time)

In `daemon.py::_planner_tick`, after the full state collect
(same place the R2-3 suspended-job diagnoser runs), call
`hospital_summary(state)` once per tick and:

1. Put `summary["brief"]` (one line) into the planner prompt's
   hospital line, and the full `triage`/`staffing`/`supplies`
   dicts into the journal when anything changes (new patient,
   new gap, new shortfall). Do not spam the journal every tick.
2. When `triage["needs_hospital"]` is True and
   `hospital["hospital_present"]` is not True, the planner
   should propose building a hospital: `plan_hospital(pos, ...)`
   gives the `create_zone` args (zone_type "hospital") plus the
   furniture/supply checklist. The zone site must be verified
   first (`probe_site`, same as `create_zone` does).
3. When `staffing["gaps"]` is non-empty, the planner should
   propose enabling the missing labors (via the existing labor
   action, `act_labor.lua`) on the recommended dwarves
   (`staffing["recommendations"]` names them). Diagnosis cover is
   the blocker: without a diagnostician no patient can be
   treated.
4. When `supplies["short"]` is True, the planner should propose
   the missing production (soap at the soap maker's, splints at
   the carpenter's, cloth/thread at the loom, plaster via trade)
   — never silently zero a shortfall.
5. `propose_treatment(patient)` for the worst patient each tick.
   `procedure == "diagnose"` is routine. A `"surgery"` proposal
   carries `requires_model_decision: True`: surface it to the
   model and let the model decide; never auto-queue surgery.
   Routine diagnosed procedures (bone setting, suturing,
   dressing) may be queued by the daemon once a diagnosis exists.

## Two Lua extensions the coordinator should do (findings)

These are gaps in the observe state, not in this module. They
make hospital data exact instead of heuristic; neither blocks
the merge.

1. **buildings.lua — zone kind.** The buildings list carries no
   zone-kind field, so `assess_hospital` reports
   `hospital_present: None` (unknown) unless the caller passes a
   `zones` list. Emit, for Civzone entries, `zone_kind` (the
   `zone_flags` kind name: hospital, meeting_area, ...) and the
   rect. Then pass `state["zones"]` (or the enriched buildings
   list) into `assess_hospital` and the "unknown" case goes away.
2. **units.lua — wound detail.** Wounds arrive as `{"id",
   "parts"}` only. Triage severity is therefore a heuristic over
   wound count and parts, and treatments are possibilities
   pending diagnosis. Emit per wound: body part name, wound type
   (cut/bruise/fracture/etc. — whatever `wound` exposes),
   bleeding flag, and infection flag. Then `triage_patient` can
   name the actual treatment instead of a severity guess, and
   the severity thresholds (currently 3 wounds / 5 parts =
   critical, 2 / 3 = serious) can be replaced by game facts.
   The thresholds are a track choice and need live tuning either
   way.

## Live proof (after merge, coordinator runs it)

1. Wound a dwarf (or wait for a real injury), confirm the
   triage lists the patient with the right severity, and the
   brief line appears in the planner prompt.
2. Build a hospital zone via the planned args; confirm
   `assess_hospital` reports `hospital_present: True` and the
   furniture counts match the game (needs extension 1 for the
   presence check; without it, verify the zone exists by the
   buildings list and confirm furniture counts fort-wide).
3. Enable DIAGNOSE on a dwarf; confirm `staffing` shows the
   diagnostician covered and a diagnosis job is proposed for
   the patient.
4. A real injured dwarf diagnosed and treated in the hospital
   (dressing/suturing at minimum); confirm the wound heals and
   the patient leaves the triage list.
5. Surgery proposal: confirm it surfaces as a model decision
   and is never auto-queued by the daemon.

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

---

# INTEGRATION.md — VG-35b: game-suspended workshop construction (track branch)

- **Base:** `c8ab1ad` (= `origin/main` at track start), worktree
  `vg35b-suspended-construction`, branch
  `track/vg35b-suspended-construction`. No live game touched: offline
  only, no SSH to Mikey's machine, no DF/daemon started, no M1 driver.
- **Gap:** VG-35b (gap register row 255, OPEN). Evidence: the VG-35
  attempt-3 evaluation (2026-11-30 ~19:09 UTC, audit
  `docs/vg35-suspend-resume-audit.md` §4.2) — the game suspended
  construction job #5953 itself (first observed tick 246975, event
  7712, 'Could not find path'); rule 1e2 is designed to ignore a
  suspended construction, so the rule, the resume map and the gather
  gate all stayed silent, the planner kept designating gather (263
  unassigned GatherPlants, 978 `job_stuck` events), the diagnoser
  journaled the suspension once and never its clearance, and nothing
  in the loop ever resumes it.
- **Investigation status at track start (settled 2026-12-01
  ~04:47–04:52 UTC):** (a) SETTLED — autounsuspend did NOT clear
  #5953 (no 'autounsuspend' string in any DFHack init file, live
  repeat list EMPTY); (c) SETTLED — the game suspended the
  construction, then Logem CANCELLED it (events.jsonl seq 13323 tick
  244455 "The dwarves suspended the construction of Craftsdwarf's
  Workshop", seq 13326 tick 246975 job_cancelled "Logem cancels
  Construct Building" at [104,100,175]); #5953 was CANCELLED, not
  unsuspended, so #23's completion needs a NEW construction job from
  an unknown actor. (d) SETTLED for the loop path — no resume_job
  anywhere (ZERO resume_job decisions ever; zero journalctl matches).
  (b) OPEN — no jobs-list history source exists (world.db snapshots
  are current-state only), so a second ConstructBuilding job at
  [104,100,175] after tick 246975 cannot be checked from the record.

## The proof bar (from the audit §4.2) and how this track meets it

> A game-suspended `ConstructBuilding` job is journaled as a distinct
> blocked state within one planner tick of the flag appearing (not only
> as a one-off `job_stuck` diagnosis), and the harness either resumes
> it once a path exists (resume gated on the diagnoser's cause
> clearing — resuming without a path changes nothing) or records the
> abort visibly.

1. **Distinct journal kind.** `Daemon._diagnose_suspended_jobs`
   (`src/dfagent_harness/daemon.py:4546`) now journals a suspended
   `ConstructBuilding` diagnosis as `construction_suspended` instead
   of the generic `job_stuck` (any other stuck job still journals as
   `job_stuck`). The detail carries the job id, the workshop building
   id, the position, and the cause — the verdict for a suspended
   construction now carries `pos` and `building_id` fields
   (`src/dfagent_harness/suspended_job.py:407`
   `_building_for_construction`, center match first, footprint
   fallback, None for an orphan). The diagnoser fires the suspended
   cause at any age on first observation, and the daemon calls it
   once per planner tick before deciding, so the row lands within one
   planner tick of the flag appearing (same tick the flag is first
   read in a collect).
2. **Clearance / abort rows.** The diagnoser tracks suspended
   constructions until they end
   (`SuspendedJobDiagnoser.suspended_construction_clearances`,
   `src/dfagent_harness/suspended_job.py:779`): a flag-clear while
   the job still exists is a `resumed` clearance; a job leaving the
   jobs list is a `gone` clearance. The daemon journals them
   (`_journal_construction_clearance`,
   `src/dfagent_harness/daemon.py:4601`) as
   `construction_suspended_cleared` (flag cleared; or job gone with
   the building still standing and no cancel text — the
   `_wait_construction` convention: job gone + building remains =
   done) or `construction_suspended_aborted` (job gone + a bus
   `job_cancelled` naming the Construct Building job — the audit's
   event shape, "Logem cancels Construct Building", matched on
   "construct building", not bare "cancels", so a "cancels Construct
   Slab" cannot abort a workshop's clearance — or job gone with no
   building at its position). The cancel signal is read from the
   daemon's bus-event window (the last 200 events, passed to the
   diagnoser call in `_planner_tick`), because the cancel
   announcement and the job's disappearance may land on different
   ticks.
3. **The planner does not stay silent.** New rule 1e3
   (`src/dfagent_harness/planner.py:1208`, `survival.
   suspended_construction_actions`,
   `src/dfagent_harness/survival.py:903`): one decision per
   game-suspended construction job. While the cause persists it is a
   visible blocked decision (action `log`: a decisions-table row,
   never executed as a game action, never consuming an action slot),
   naming the job, its building, its position and the cause, once per
   suspension (the Planner holds `_suspended_construction_logged`,
   pruned each tick to jobs still suspended, so a cleared suspension
   re-logs if it suspends again; a failed jobs collect prunes
   nothing). When the reachability probe says a path exists again —
   the job id is in `suspended_reachable` — the rule emits a
   `resume_job` decision (goal key
   `needs:construction-suspended-resume:{job_id}`, kwargs job id
   only: the game suspended it, so no unit owns it for planner
   bookkeeping). The resume check outranks the already-logged
   skip: a suspension logged on tick N still resumes when the
   probe reads reachable on tick N+1 — checking `logged` first
   would strand it forever (gate fix on 85444ba, pinned by
   `test_resumes_when_logged_and_reachable` /
   `test_no_decision_when_logged_and_not_reachable`).
   Unknown state never resumes.
4. **No blind resume, ever.** The resume gate is the diagnoser's
   cause clearing in its only observable form: a path exists again.
   The live signal for that is `probe_site.lua`'s reachability
   check (`dfhack.maps.canWalkBetween` from the able dwarf to the
   site centre — the probe the placement system already uses, and
   the same check whose absence the probe notes as "construction
   suspends with 'Could not find path'"). The gate itself is
   implemented and offline-proved in the planner (decide/tick take
   `suspended_reachable`); the daemon does NOT pass it yet — the
   probe wiring is the live follow-up below. Until then the live
   loop logs the block and the resume stays a model decision via the
   diagnoser's suggestion, which already names `resume_job`.
5. **The 1e3 resume never pollutes the construction map.**
   `Planner.tick` routes suspend/resume outcomes by the exact 1e2
   goal keys only (`needs:construction-suspend:` /
   `needs:construction-resume:`) — the old
   `startswith("needs:construction-")` would have claimed the 1e3
   resume key for the map, since it shares the prefix. A
   game-suspended job was never ours, so it must not land in a map
   whose resume trigger is "no construction pending". `status()`
   gains `game_suspended_constructions`
   (`src/dfagent_harness/planner.py:3295`): the count of
   game-suspended constructions whose block is journaled, for the
   live-proof watch.

## Deliberate non-changes (decisions, not oversights)

- **The VG-35 gather gate is NOT extended to suspended
  constructions.** It reads the pending (unsuspended) list only, and
  stays that way. A suspended construction cannot be taken at any
  boundary, so gather jobs do not compete with it; gating gather
  behind a suspension only an outside actor can clear would starve
  the fort in the rule-only live loop (the daemon's planner tick is
  rule-only — there is no model in the autonomous loop to act on the
  block). The gate re-engages the tick the flag clears (pending
  non-empty again). Pinned by
  `test_gather_gate_stays_off_for_suspended_construction`.
- **Rule 1e2 is untouched.** Its silence on a suspended construction
  is by design; rule 1e3 is the voice for that case.
- **Probe wiring — DONE 2026-12-02 (`cc2c5af`, this track's
  follow-up).** `Daemon._suspended_construction_reachable`
  runs probe_site per suspended construction (from the able
  dwarf to the workshop footprint) and passes the reachable
  job ids into `planner.tick(suspended_reachable=...)`, so
  rule 1e3 now resumes once a path exists again instead of
  only logging the block. The centre probe is verified live
  on the scratch fort (2026-12-02, lua_probe.py): a standing
  workshop's centre reads reachable from a citizen, 7/7
  workshops — the probe is a valid live signal for the gate.
  15 new offline tests; full offline suite green (3899
  passed), ruff clean. Live proof of the resume decision
  still needs a deployed daemon (the running scratch daemon
  predates the wiring; no restart in this track) plus a
  reachable-again suspension.
- **An orphan suspended construction** (pos matches no Workshop
  center) is journaled by the daemon as `construction_suspended`
  but gets no planner decision — 1e3 mirrors 1e2's workshop match,
  and an orphaned job is not a workshop to build.

## Verification (offline only)

- Offline suite (the AGENTS.md invocation, `--ignore-glob`
  `tests/*_live.py` + the six live classes deselected by exact
  name): **3458 passed, 2 skipped, 13 deselected, 708 subtests
  passed** (~172 s, after the gate fix below: +2 tests). The 4
  failures in the first full run were the
  two TickTiming/VG36c test doubles stubbing
  `_diagnose_suspended_jobs` with a 1-arg lambda — updated to the
  new 2-arg signature, same stub behaviour.
- Ruff: clean (`ruff check src/ tests/`, pyflakes-only config).
- New tests (31): `tests/test_suspended_job.py`
  `TestSuspendedConstructionClearance` (9: verdict fields, resumed
  / gone clearances, no clearance while still suspended, non-CB and
  never-suspended negatives, re-suspension re-tracks, reset);
  `tests/test_daemon.py` `SuspendedJobTests` (10: distinct kind with
  building id + pos, non-CB still `job_stuck`, no re-journal,
  flag-clear → cleared, cancel text → aborted quoting the text,
  building-stands → cleared/completed, no-building → aborted,
  other-cancel-text does not abort, diagnosis failure does not
  raise); `tests/test_planner.py`
  `DecideSuspendedConstructionTests` (12: blocked log once per
  suspension with job/building/pos, already-logged silence,
  unsuspended silence, orphan silence, non-CB silence, insane
  silence, no resume without reachability, resume when reachable,
  no resume for another job's id, gather gate stays off, plus the
  gate fix: resume when logged AND reachable, silence when logged
  and not reachable) and
  `PlannerSuspendedConstructionTests` (5: tick logs once then
  silent, 1e3 resume does not enter the construction map, prune
  on flag clear, missing jobs section prunes nothing, status
  count).
- Gate fix on 85444ba (coordinator's critic read): the
  `already_logged` skip in `suspended_construction_actions`
  ran before the resume check, so a suspension logged on tick N
  could never resume on tick N+1 even once the probe read
  reachable. Reordered so the resume check comes first; a job in
  `logged` and NOT in `reachable` is still skipped (no re-log).
  Docstring + INTEGRATION.md §3 updated to state the ordering.
  Suite re-run green at 3458 passed (see above); ruff clean.
- Pre-push self-review (read the full diff as a critic, before
  commit): found and fixed (a) a duplicated sentence in the
  `_diagnose_suspended_jobs` docstring; (b) a duplicated
  Workshop-center-match block (`Daemon._workshop_at_pos` now
  delegates to survival's single implementation); (c) a broken
  comment in rule 1e3 ("a suspended boundary" — the "construction
  cannot be taken at any" line was lost in an edit); (d) an
  ungrammatical resume reason ("resume it so an able dwarf holds a
  construction labor can work it"). No other findings: every
  function taking untrusted input (bus event dicts, state sections,
  decide/tick params) validates types and reads malformed input as
  empty/None, never raises over; every error path ends the tick
  (diagnosis/clearance failures are advisory prints, never raises);
  no duplicated blocks remain; no stale comments (the 1e2 routing
  comments were updated to the exact keys); every new behaviour has
  an offline test (the daemon probe wiring is the documented
  exception — it has no offline test because it needs the game).

## Live-proof limitation — NOT provable on this track

The controlled setup for VG-35 attempt 4 is NOT achievable right
now: Logem, the sole citizen, is melancholy/insane as of 2026-12-01
~06:45–06:55 UTC and takes no jobs (LP-26 failed on the restored
10-20 save the same morning — Logem did no work at all for 68k
ticks, then went Melancholy ~06:45 UTC; fall 34 comes when he dies
of thirst; filed as VG-49). The audit §4.1 setup requires him
mid-GatherPlants or mid-PickupEquipment before placing. This track
builds the offline half + the proof design only. The live proof
waits for a working dwarf.

Update 2026-12-02 (VG-35b follow-up track, scratch fort): the
attempt-4 setup ran on Udibendok the same morning and its
construction (craftsdwarf's workshop #21, CB job #14729) completed
cleanly — the game never suspended it, so the journaling half is
still unproved live. The scratch fort's observed base rate for a
game-suspended construction is zero in its whole journal (no
`construction_suspended` row ever; no `job_stuck` suspended-cause
row ever; only two old "cancels Construct Building: Needs silty
clay" announcements). A live proof there needs either a long
passive watch for a natural suspension or a controlled trigger
the fort can produce — placing workshops that complete cleanly
does not produce one. The resume half additionally needs the
probe wiring (`cc2c5af`) deployed.

## What the coordinator still needs (live proof, attempt 4)

Precondition (audit §4.1, unchanged): a sane working dwarf —
Logem recovered/sane, or a migrant — verified mid-GatherPlants
(preferred) or mid-PickupEquipment from a live snapshot, never
placed while idle. Then:

1. **Daemon probe wiring — DONE 2026-12-02 (`cc2c5af`).**
   `Daemon._suspended_construction_reachable` (see the
   probe-wiring note under Deliberate non-changes above)
   runs `probe_site` with `from_*` = the able dwarf's
   position and the rect = the workshop's footprint, and
   passes the job ids whose centre reads reachable into
   `planner.tick(suspended_reachable={...})`. One Lua call
   per suspended construction per tick; skipped entirely
   when no construction is suspended. Offline gate + tests
   for it are in the wiring commit — only the daemon
   deploy is missing (the running scratch daemon predates
   it; a restart is the coordinator's call, not this
   track's).
2. **Attempt-4 run (per §4.1, with the VG-35b case as the abort
   rule).** Place the workshop, verify the ConstructBuilding job
   exists with `suspend` False and Logem not on it, resume the
   loop with a per-tick CB watch (the journal cannot do this:
   the diagnoser journals the suspension once and never its
   clearance — the new kinds now do, but the watch still reads
   the flag from the snapshot every poll). Abort as *invalid*,
   not failed, if the CB job reads suspended at any poll — that
   is the VG-35b case, and the run stops counting toward VG-35.
3. **VG-35b pass evidence (all journaled, all required).** A
   `construction_suspended` event within one planner tick of the
   flag appearing (job id, building id, position, cause); a
   `needs:construction-suspended-blocked:{job_id}` decisions row
   (status `logged`) the same tick, and no second one while the
   suspension persists; then EITHER a
   `needs:construction-suspended-resume:{job_id}` decision `ok=1`
   once the probe reads reachable, with the flag reading clear on
   re-read and the construction completing — OR, if the dwarf
   cancels it, a `construction_suspended_aborted` event quoting
   the "cancels Construct Building" text, with the workshop
   needing a NEW construction job (nothing in the loop re-queues
   it — that re-queue is a separate gap, not this one). Evaluate
   by journal `id` (or wall-time `at`), never by a tick range
   alone — the journal is append-only across rewinds (audit §1).
4. **Open investigation item (b) stays open.** No jobs-list
   history source exists, so whether #23's completion came from a
   second ConstructBuilding job after tick 246975 still cannot be
   checked from the record — that needs a jobs-list history the
   harness does not keep.

## Files changed

- `src/dfagent_harness/suspended_job.py` — suspended-construction
  verdict carries `pos` + `building_id`; diagnoser tracks
  suspended constructions and drains clearances.
- `src/dfagent_harness/daemon.py` — `construction_suspended` /
  `construction_suspended_cleared` /
  `construction_suspended_aborted` journaling; cancel-text and
  building-stands disambiguation; bus-event window threaded in.
- `src/dfagent_harness/survival.py` — `suspended_workshop_
  constructions`, `suspended_construction_actions` (rule 1e3);
  `_workshop_centers` / `_workshop_at_center` factored out of
  `pending_workshop_constructions` (no behaviour change there).
- `src/dfagent_harness/planner.py` — rule 1e3 in `decide()`,
  `logged_suspended_constructions` / `suspended_reachable`
  threading, logged-set prune + update in `tick()`, 1e2-only map
  routing, `game_suspended_constructions` in `status()`.
- `tests/test_suspended_job.py`, `tests/test_daemon.py`,
  `tests/test_planner.py` — 29 new tests (see Verification); two
  pre-existing test doubles updated to the new
  `_diagnose_suspended_jobs` signature.

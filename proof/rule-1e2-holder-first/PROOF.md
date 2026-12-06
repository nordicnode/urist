# PROOF — rule-1e2-holder-first

## Claim
`construction_boundary_actions` suspended the busy holder of a
mapped workshop kind (clothier / CLOTHESMAKER) where the base
rule stayed silent, on the same live scratch-fort states; and
for an unmapped kind (craftsdwarf) the fixed rule agreed with
the base rule on every poll that ran. The holder then took the
pending construction — the outcome the rule exists to produce.

## Setup (all scratch, never live S2)
- Fort: pristine save gen2-region7-00332-0-00337-04-08, reloaded
  fresh per phase/run (32 citizens, drink 828, food 59, wood 199).
- Scratch DF: display :106, RPC 5006, daemon 8791 (stopped
  during game-running phases — GUARD 4 re-pauses a paused-loop
  game), state dir `scratch/rule-1e2-holder-first/state`.
- Sole CLOTHESMAKER holder verified by census before each run:
  Bembul Ustuthvúsh, id 13525, mood -1.
- BASE = `construction_boundary_actions` loaded from
  `git show 376f445:src/dfagent_harness/survival.py` via
  importlib; FIXED = this branch. Both evaluated on the SAME
  live state every poll (`verify.py` / `control.py`).
- Work-engineering: Bembul gets HERBALIST + a gather queue so
  he holds a suspendable job (GatherPlants) when the workshop
  is placed. Each collect costs ~11 s regardless of sections;
  a gather job lasts ~1200 ticks, so the queue is topped up
  from the same poll's unassigned count (fresh rotation box
  when unassigned < 40; never re-marking a box, VG-35).

## Mapped case — clothier (verify.py run 3)
- 13 polls while the Clothiers construction was placed at the
  M1 site (100,96,65). BASE silent on all 13. FIXED fired on
  10. The 3 non-firing polls: 1 before the pending job existed
  (tick 119877), 1 where Bembul was still on an already-suspended
  job (tick 124859, job 13720 — the rule correctly refuses to
  re-suspend the same job), 1 where he was on the construction
  itself (tick 125919 — a worked job is not pending).
- First firing, tick 119895 (saved in
  `state-firing-clothier.json`): pending Clothiers job 13773 at
  (101,97,65), building 43, stage 0; Bembul on GatherPlants
  13656; 13 idle citizens; BASE `[]`; FIXED
  `[{suspend_job, job_id 13656, unit 13525}]`, reason:
  "a workshop construction job (13773) is pending unworked and
  no sane citizen able to take it is idle — Bembul Ustuthvúsh
  is mid-GatherPlants job 13656 … — holder-first: clothier
  needs CLOTHESMAKER; only a holder can claim the job, so only
  a holder's job is suspended".
- 10 suspends executed live, all ok: jobs 13654, 13655, 13656,
  13659, 13701, 13718, 13720, 13740, 13741, 13746 (one per poll;
  Bembul chained a new gather after each suspend and the rule
  re-suspended it — VG-35 re-suspension, live).
- Taken: tick 125919, Bembul on ConstructBuilding job 13773.
- Build did NOT finish within build_workshop's 15000-tick
  budget (build_ok false; "game advanced 15180 ticks"). The
  claim took ~6000 ticks (Bembul was at the NW map corner when
  the workshop was placed) and he was still working on it at
  the resume poll (tick 135092, still on job 13773). The rule's
  outcome — the holder taking the construction — is evidenced;
  the build completion is not.
- No live resume executed (resumed []): by the resume poll the
  10 suspended gather jobs had left the jobs list. A suspended
  gather is finished by its dwarf (the suspend bites at the
  next boundary, it does not stop the current plant), the job
  completes and disappears — so there was nothing to resume and
  the rule's prune-instead-of-resume path applied (resume_poll
  FIXED `[]`). Resume-all when construction clears is covered
  by unit test 9, not by a live resume.
- Full numbers in `verify-summary.json`; every poll in
  `verify.jsonl`.

## Unmapped control — craftsdwarf (verify.py run 3 + control.py)
- Run 3's control was weak: the build never placed ("site not
  free: tile 111,90 is SHRUB"), so only 2 polls ran, both
  BASE == FIXED == `[]` with no construction pending.
- Control attempt 1 (control.py): same shrub failure, but at
  the clear step — `designate_gather` on the footprint raised
  "no shrubs in area" because the queue work had already
  cleared it (the footprint sits inside rotation box 2).
  Fixed by treating "no shrubs" as already-clear.
  (`control-attempt1.jsonl`.)
- Attempt 2: 1 poll, BASE == FIXED == `[]`, build_ok true
  (craftsdwarf workshop #43 built at [110,89,65], stage 3).
  The 20 s placement-check sleep before the first poll missed
  the pending window. (`control-attempt2.jsonl`,
  `control-summary-attempt2.json`.)
- Attempt 3 (immediate polling): 5 polls, BASE == FIXED on
  all 5, build_ok true. Still no poll caught the construction
  pending-unworked: the claim is fast for craftsdwarf and the
  unworked window is shorter than the ~16 s poll cadence.
  (`control.jsonl`, `control-summary.json`.)
- Total control: 8/8 polls agree (2 + 1 + 5), all with no
  pending construction at poll time. The control therefore
  proves no behaviour change when nothing is pending; the
  unmapped-suspend equivalence (both rules suspending the same
  citizens for an unmapped kind) is covered by unit test 6
  (mapped+unmapped keeps old behaviour, both suspended, no
  "holder-first" in reasons).

## Failed runs (kept in the record)
- Run 1 (verify.py): Bembul never took a gather job — the
  33-job queue drained in ~1200 ticks while he drank, then a
  citizen died (Tirist Rigòthnóton, 13.2, laborless peasant;
  cause unknown; the track issued only a labor toggle and
  gather designations) and the death announcement paused the
  game, freezing the wait loop. Led to rotating boxes + the
  re-unpause watchdog. (`verify-run1-run2.jsonl`.)
- Run 2: the queue counter counted claimed jobs as open, so
  it read >= 10 while the queue was in fact empty. Led to
  counting unassigned jobs only, from the same poll's state.

## Work-engineering findings
- Bembul claims gather jobs only when he is on z=65. He
  wanders up to a z=66 ledge at the NW map edge (e.g.
  (3,18,66)) where he claims nothing for thousands of ticks,
  then comes down on his own schedule and claims promptly
  (control: claimed at tick ~119571–120927 after ~9500–11000
  ticks of waiting, queue full throughout). A z=66 box
  designation appeared to cause a claim once (clothier phase)
  and failed to the next time (control phase, 35 s, no claim)
  — recorded as a wander correlation, not a proven mechanism.
- A suspended gather job does not stop its dwarf mid-plant:
  he finishes gathering, the job completes and leaves the
  list. That is why the 10 suspends left nothing to resume,
  and why re-suspension converges one job per boundary.
- The game pauses on death announcements; every wait/poll
  loop re-unpauses (the watchdog fired several times per run;
  it also fires on the build thread's own burst pauses, which
  is harmless noise).

## Suite / lint
- Full offline suite (exact AGENTS.md invocation): 6967
  passed, 2 skipped, 13 deselected, 1521 subtests passed
  (229.47 s). `ruff check` clean on changed files.
  (`ruff format --check` flags pre-existing frozenset
  formatting elsewhere in survival.py, not new lines; format
  is not the repo's gate.)

## Files in this directory
- `verify.py` — mapped + control, run 3 (the recorded run)
- `control.py` — control redo, attempts 1–3
- `verify.jsonl`, `verify-summary.json`,
  `state-firing-clothier.json` — run 3 evidence
- `verify-run1-run2.jsonl` — runs 1–2 (failed, see above)
- `control.jsonl`, `control-summary.json` — attempt 3
- `control-attempt1.jsonl`, `control-attempt2.jsonl`,
  `control-summary-attempt2.json` — attempts 1–2
- `start_scratch.py`, `probe.py`, `census.py`, `partial.py` —
  setup / diagnosis helpers

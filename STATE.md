# STATE — rule-1e2-holder-first

## Branch / base
- Branch: `track/rule-1e2-holder-first`, worktree
  `/home/mikey/urist-worktrees/rule-1e2-holder-first`
- Base: `origin/main` 376f445 (affordance-own-labor-gate merged).
- No merge by this track; coordinator gates and merges.

## Diagnosis (confirmed live on current main)
`construction_boundary_actions` (`src/dfagent_harness/survival.py`)
walks citizens in list order and emits one suspend decision per
eligible citizen per tick, with no holder ordering or holder
scoping — even though its own docstring already defines "able"
for mapped kinds as the own-labor holder. The idle gate shares
the blindness: `idle_able` is true when ANY sane citizen is
idle, so an idle non-holder blocks suspending the busy holder
for a mapped kind.

Nothing mapped a pending ConstructBuilding job to its workshop
kind. The mapping exists now: pending job `pos` →
`_workshop_at_center` → building `subtype` →
`moods.WORKSHOP_SUBTYPE_TO_KIND` (Clothiers→clothier,
MetalsmithsForge→forge, Craftsdwarfs→craftsdwarf); labors from
`actions.WORKSHOP_CONSTRUCTION_LABORS` (clothier→CLOTHESMAKER;
forge→FORGE_WEAPON/FORGE_ARMOR/FORGE_FURNITURE/METAL_CRAFT).

Key live finding: the BASE rule can essentially never fire on
the pristine 337-04-08 fort. The citizen list includes 4 babies,
2 children, and 1 laborless peasant (Tirist Rigòthnóton, 13.2)
who can never hold jobs; they are always idle, so BASE's idle
gate never clears. The fix therefore revives the rule for mapped
kinds, it does not merely reduce disruption. For unmapped kinds
the old behaviour is kept exactly (babies still block it).

## Fix (`src/dfagent_harness/survival.py`, +86/−14)
- In `construction_boundary_actions`, after `pending` is read,
  resolve each pending job's kind (lazy imports of `moods` and
  `actions`, per the file's planner-import precedent; an import
  failure reads as no map / no scoping). Collect the union
  `_mapped_labors` and `_any_unmapped` (unknown/unmapped kind →
  old behaviour; one unmapped pending job makes every citizen
  able for the whole tick).
- `_is_able(citizen)`: true if any unmapped, else holds a mapped
  labor (missing/non-list labors reads as holding nothing).
- `idle_able` now requires an idle ABLE citizen. The suspend
  branch skips non-able citizens. Suspend reason names holder
  scoping; the idle phrase is now "no sane citizen able to take
  it is idle". Docstring Suspend + Never-fires paragraphs
  updated.
- Untouched: resume path, VG-35 re-suspension, resume map shape,
  skip rules (eat map, need jobs, hospital jobs, non-suspendable
  types, game-suspended constructions), fail-fast gate, labor map,
  VG-35 gather gate, rules 1e/1e3, timeouts. One suspend per able
  citizen per tick (no tick-count change).
- `src/dfagent_harness/planner.py` + `docs/PLANNER.md`: the 1e2
  comment/section corrected (holder-only suspends; an idle
  non-holder does not count as an idle boundary).

## Tests (`tests/test_lp13_survival.py`, 9 new, all passing)
Helpers: clothier workshop bldg 43 at (101,97,65), forge
MetalsmithsForge at (110,82,65), Bembul id 13525 sole
CLOTHESMAKER holder. Tests: clothier suspends holder only
(reason contains "holder-first" + "CLOTHESMAKER"); idle
non-holder does not block holder suspend; no suspend when
holder on need job (Eat); no suspend when no holder; forge
suspends each holder not non-holders; mapped+unmapped keeps old
behaviour (both suspended, no "holder-first" in reasons);
unknown subtype ("ScrewPress" + missing subtype) keeps old
behaviour; clothier holder-only VG-35 re-suspension; clothier
resume-all when construction clears.
- Focused: 36 passed, 105 deselected, 54 subtests passed.
- Full offline suite (exact AGENTS.md invocation): **6967
  passed, 2 skipped, 13 deselected, 1521 subtests passed**
  (229.47 s). `ruff check` clean on changed files.
  (`ruff format --check` flags pre-existing frozenset
  formatting elsewhere in survival.py, not new lines; format
  is not the repo's gate.)

## Live proof (scratch fort only, never live S2)
- Scratch: display :106, RPC 5006, daemon 8791, state dir
  `scratch/rule-1e2-holder-first/state`; pristine save
  gen2-region7-00332-0-00337-04-08 (32 citizens, drink 828).
- Scripts: `proof/rule-1e2-holder-first/verify.py` (mapped
  clothier + unmapped craftsdwarf control) and `control.py`
  (control redo). BASE loaded from `git show 376f445:...`
  via importlib; FIXED is this branch. Both evaluated on the
  SAME live state every poll.
- Clothier (run 3): 13 polls, BASE silent on all 13, FIXED
  fired on 10; 10 suspends executed live, all ok (Bembul's
  GatherPlants jobs 13654–13746); Bembul took the Clothiers
  construction (job 13773) at tick 125919. First firing tick
  119895, pending Clothiers 13773 at (101,97,65), Bembul on
  GatherPlants 13656, 13 idle. Full reason in
  `proof/rule-1e2-holder-first/verify-summary.json`.
- Craftsdwarf control: BASE == FIXED on every poll that ran
  (run 3: 2 polls; control attempt 2: 1 poll; attempt 3: 5
  polls; 8/8 agree, all with no pending construction at poll
  time — the craftsdwarf claim is faster than the ~16 s poll
  cadence; build_ok true in attempts 2–3). Unmapped-suspend
  equivalence is covered by unit test 6 (mapped+unmapped,
  both suspended).
- Honest gaps (see PROOF.md for detail): the clothier
  workshop did NOT finish within build_workshop's 15000-tick
  budget (claim took ~6000 ticks — Bembul was at the NW map
  corner; he was still working it at the resume poll, tick
  135092). No live resume executed: the 10 suspended gather
  jobs had completed while suspended (a suspended gather is
  finished by its dwarf, then leaves the job list), so the
  rule's prune-instead-of-resume path applied; resume-all is
  covered by unit test 9. Run 1 failed (Bembul never took a
  gather job — queue drained while he drank); run 2 failed
  the same way (queue counted claimed jobs as open).
- Work-engineering findings: Bembul claims gather jobs only
  when he is on z=65 (he wanders up to a z=66 ledge at the map
  edge where he claims nothing); each collect costs ~11s
  regardless of sections; a gather job lasts ~1200 ticks, so
  the queue must be topped up from the same poll's unassigned
  count (unassigned < 40 triggers a fresh rotation box).
  A scratch citizen (Tirist Rigòthnóton, 13.2, laborless
  peasant) died of unknown causes during run 1 and paused the
  game with a death announcement — scratch-fort event only,
  recorded in PROOF.md.

## Files
- `src/dfagent_harness/survival.py`, `planner.py`,
  `docs/PLANNER.md`, `tests/test_lp13_survival.py` (modified)
- `proof/rule-1e2-holder-first/`: `start_scratch.py`,
  `probe.py`, `census.py`, `partial.py`, `verify.py`,
  `control.py`, `verify.jsonl`, `verify-run1-run2.jsonl`,
  `verify-summary.json`, `state-firing-clothier.json`,
  `control.jsonl`, `control-attempt1.jsonl`,
  `control-attempt2.jsonl`, `control-summary.json`,
  `control-summary-attempt2.json`, `PROOF.md`
- `STATE.md`, `SELF-REVIEW.md` (this track's own files)
- Untracked, not for commit: `rule-1e2-holder-first-edit1.py`,
  `rule-1e2-holder-first-edit2.py` (edit scripts),
  `.venv` (symlink to /home/mikey/urist/.venv)

## Status
Fix + tests + live proof done. Ready for coordinator review
and merge gate. No live daemon/fort touched; scratch daemon
stopped, scratch game paused, HERBALIST restored off Bembul.

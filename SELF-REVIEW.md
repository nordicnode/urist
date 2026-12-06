# SELF-REVIEW — rule-1e2-holder-first

## What I changed
- `src/dfagent_harness/survival.py`: holder-first scoping in
  `construction_boundary_actions` (+86/−14). Kind resolution
  via pending job pos → workshop center → subtype → kind;
  `_is_able` gates the idle check and the suspend branch on
  holding a mapped labor (or any-unmapped → old behaviour).
- `src/dfagent_harness/planner.py` + `docs/PLANNER.md`: 1e2
  comment/section corrected to holder-only suspends.
- `tests/test_lp13_survival.py`: 9 new tests in
  TestConstructionBoundary with live-grounded fixture values
  (Bembul 13525, clothier bldg 43 at (101,97,65), forge at
  (110,82,65)).

## What I checked
- Full offline suite: 6967 passed, 2 skipped, 13 deselected,
  1521 subtests passed (229.47 s). `ruff check` clean on
  changed files.
- Live scratch proof (never live S2): BASE (376f445) vs FIXED
  evaluated on the same live state every poll. Clothier:
  13 polls, BASE silent on all 13, FIXED fired on 10, 10
  suspends executed live, Bembul took the construction at
  tick 125919. Craftsdwarf control: BASE == FIXED on every
  poll that ran; see PROOF.md for the poll counts per attempt
  and the honest limits.
- No other track's scratch tree, ports, or display touched.
  Live daemon (8766) and live fort S2 untouched. No merges.
  Commits as nordicnode only, fetch first, never force-push.

## Things I got wrong / corrected during the track
- Run 1 verify: waited for Bembul on a 33-job gather queue
  while he drank for ~2200 ticks; the queue drained and the
  game then paused on a citizen death (Tirist Rigòthnóton),
  freezing the wait loop. Fixed with rotating fresh boxes,
  an unpause watchdog, and a 600 s cap.
- Run 2: counted every listed GatherPlants job as "open"
  when listed jobs with a worker are already claimed — the
  queue read >= 10 while it was in fact empty. Fixed by
  counting unassigned jobs only, and by taking the count from
  the same poll's state (a second collect per poll would have
  halved the chance of catching Bembul mid-gather: each
  collect costs ~11s, a gather lasts ~1200 ticks).
- First read the z=66 box designation as the cause of Bembul
  claiming in the clothier phase. The control phase showed
  the same designation NOT producing a claim for 35 s; he
  claims when his wander brings him down to z=65. The z-level
  finding is recorded as a wander correlation, not a proven
  mechanism, in PROOF.md.
- Control attempt 1: `designate_gather` on the footprint
  raised "no shrubs in area" — the queue work had already
  cleared the footprint (it sits inside rotation box 2).
  Treated as already-clear, not failure.

## Known gaps (not hidden)
- The clothier workshop did not finish within
  build_workshop's 15000-tick budget: the claim took ~6000
  ticks (Bembul was at the NW map corner) and he was still
  working it at the resume poll. The rule's outcome — the
  holder taking the construction — is evidenced; the build
  completion is not.
- No live resume executed: the 10 suspended gather jobs had
  completed while suspended (a suspended gather is finished
  by its dwarf, then leaves the job list), so the rule's
  prune-instead-of-resume path applied. Resume-all is covered
  by unit test 9, not by a live resume.
- The live control is thin by construction: the craftsdwarf
  build completes in <~20 s wall, so few polls catch it
  pending. BASE == FIXED held on every poll that ran; the
  unmapped-suspend equivalence (both rules suspending the
  same citizens for an unmapped kind) is covered by unit
  test 6.
- A scratch citizen died during run 1 (Tirist Rigòthnóton,
  13.2, laborless peasant; cause unknown, not caused by this
  track's actions — only a labor toggle and gather
  designations were issued). Recorded in PROOF.md; the
  scratch fort is restored from pristine every run, so no
  lasting state.

## What I did not do
- No changes to the fail-fast gate, labor map, resume map
  shape, VG-35 gather gate, rules 1e/1e3, or timeouts.
- No live daemon/fort interaction, no merges, no deletions,
  no spending, nothing sent or posted as Mikey.
- No dig-now, no UI keystrokes for game actions, no 50.x port
  proposal.

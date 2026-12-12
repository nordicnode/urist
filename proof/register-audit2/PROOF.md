# PROOF — register stale-row audit flips (register-audit2)

Branch `track/register-audit2`, base main `62e8ef1` (VG-32 merge,
verified HEAD). VM only. No DF/daemon/scratch stack started, so no
teardown applies. Main fort and clean-machine clone untouched.
Register (`hidden_files/gap-register.md` in the goal dir) NOT
edited — coordinator flips. Proof-only: this file + HANDOVER.md.

## Method

Register parsed at audit time: 168 rows = 130 CLOSED / 25 OPEN /
3 IN PROGRESS / 10 DEFERRED. (The register's own Refresh
2026-12-12 section still quotes the pre-flip counts 111/44/3/10;
coordinator flips since — LP-5/7, VG-1/2/3/4/5/6, G1/VG-37,
G6, VG-21, VG-32, VG-46, R2-25, G2 — are already in the rows.)
Each flagged row checked against its register bar, HANDOVER,
its proof file, and `git merge-base --is-ancestor <hash> main`.
Uniform bar (AGENTS.md): a merge alone is not closure; the row's
own proof bar must be met live / as written.

## Flagged rows — verdicts

**None of the five is closable today.** All five fixes are merged
(ancestors of main verified); every row still owes the exact
remainder named below. Triage's "already merged" is right;
"flip to CLOSED" would repeat the weaker-bar error the
gap-register-refresh audit rejected for G2/THR-B/D/E.

### R3-P1-4 (OPEN) — not closable as written; bar-reframe decision owed

- Merged: `55d8af4` (2026-12-04, re-check-8 blind spots:
  relationship direction, stock-interval dating, quiet-day shape
  — the row's three named follow-ups) and `8bcca61`/`9c4dbdf`
  (2026-12-08 second pass: stock/count lead, verbatim repeat vs
  `recent_entries`, close shape). Gate suite 7768, ruff clean
  (HANDOVER Dec-8 entry). Proof: `proof/diary-quality-regression/`.
- Remainder: the row's bar is exhaustive ("every re-check finding
  that states a checkable rule lands as an offline test"). The
  second pass's own SELF-REVIEW names the unmechanised classes:
  paraphrased refrains, record-date frames, uncertainty
  disclaimers, personal-life use in prose (judgement), verbatim
  repeat under 6 words. HANDOVER calls Dec 8 a "second pass",
  never CLOSED; gap-register-refresh kept it OPEN for exactly
  this. Diary is also off, so no new re-check findings accrue.
- Exact flip condition: coordinator either (a) reframes the bar
  to the mechanical subset + judgement classes deferred under
  R2-24 (already DEFERRED, overlaps this row), then CLOSED
  citing `55d8af4`+`8bcca61`; or (b) keeps it OPEN until the
  named classes get tests. No code work is owed under (a).

### LP-8 diary + LP-8 diary feed (both OPEN) — content live bar owed, diary off

- Merged: cadence catch-up `32287a0`/`e9dcd51` + steady-state fix
  `65ab8a5` (2026-11-29; consecutive entries 129-05-15..18 proven
  live, register row), content fixes `1c5f969` + gap-marker
  wiring `189fa7c` (2026-11-30; day-bounded feed, dead-absent and
  baby-never-mood pinned offline, stock-alert reconciliation;
  gate suite 2786, ruff clean, coordinator re-check of the 05-18
  fixture prompt PASS both bars).
- Remainder: no closing live proof of the content bar
  (consecutive-day entries with no dead-as-alive, no baby mood,
  no live-as-dead) after the Nov-30 fixes — coordinator log
  2026-11-30 ~05:40 UTC records it blocked (loop held), diary
  writing was disabled 2026-11-30/12-01 (`063cc83`) and is still
  off. gap-register-refresh kept both rows OPEN on this ground.
- Exact flip condition: diary re-enabled (cutover), then
  consecutive real entries checked against the feed for the
  three content failures. Same gate as LP-18/VG-39.

### LP-18 (OPEN) — async merged, live cutover proof owed

- Merged: `11db7e7` via `ea659d8` (2026-12-12, diary fully
  async: tick only enqueues to persisted `diary-pending/`, one
  FIFO worker, stop never joins writer; 11 new tests, focused
  suites green, ruff clean). Proof: `proof/diary-async/PROOF.md`.
  Register row already annotated to this effect at refresh.
- Remainder: the proof itself states "no live proof — diary
  disabled live"; owed at cutover: one real day boundary with
  writer enabled, entry lands async, tick timing unaffected.
  Also unbuilt: the row's follow-up tick-stall watchdog
  (defense-in-depth, explicitly not the root fix; no watchdog
  code found in `src/`).
- Exact flip condition: cutover live leg above; coordinator
  decides whether the watchdog is part of the bar or a separate
  row. Blocked while `diary_enabled=false`.

### VG-35 (OPEN) — fix merged 2026-11-30, reframed live bar never met

- Merged: re-suspension + gather gate `7d7752c`/`7ffeae4`
  (2026-11-30, gate suites 3147/3149, ruff clean); audit
  `d014bb2`, VG-35b sibling `2ee6caa`, forbid-item enabler
  `b226149`, re-attempt design `ec880ec` (2026-12-02,
  `docs/integrations/INTEGRATION-VG35-reattempt-S1.md`).
- Remainder: attempts 1–4 all failed to meet the reframed bar
  (persistent suspended job → journaled re-suspension →
  construction completes → journaled resume-all, by journal id):
  attempt 3 precondition voided by game-suspension, attempt 4
  suspended jobs tantrum-cancelled/vanished (5/5 vanish rate).
  No attempt 5 exists in git/HANDOVER/proof. The Dec-2 design's
  material blocker (wood 0, stone 0, G3 dig unblocker) is stale
  — G3 is CLOSED — so the designed S1 forbid-trigger run is now
  runnable on scratch.
- Exact flip condition: run the `ec880ec` design live on scratch
  and produce the journaled suspend → re-suspend → resume-all
  chain. Tractable now; needs a calm fort / zero-idle setup per
  design (VG-55: any sane citizen can take the construction).

### VG-12 (IN PROGRESS) — fixed + deployed, opportunistic live proof owed

- Merged/deployed: `2c93a9c` (2026-11-30; backoff return only
  while base is still the restored copy, changed base falls
  through to fresh-crash evaluation; register row records
  deployed via VM-replacement recovery, gate 2647 passed).
  Ancestor of main; regression test
  `test_new_crash_during_backoff_is_detected_vg12` present in
  `tests/test_fort_watch.py`.
- Remainder: live proof needs a real fall DURING a pending
  crash's 1800 s backoff; the 2026-11-30 01:09 fall was after
  backoff expiry, so the path has never fired live. Nothing to
  build; do not manufacture a fall on the main fort.
- Exact flip condition: next natural fall-during-backoff, watcher
  fires on that poll (journal/timing evidence), or a scratch
  watcher rig that stages crash → backoff → second fall against
  the real `fort_watch` code. Until then IN PROGRESS is correct.

## Remaining OPEN / IN PROGRESS rows (28) — grouped

### Tractable now (scratch/offline track, no external gate)

- **VG-35** — attempt 5 per `ec880ec` design (above).
- **R2-9** clean-machine rehearsal — branch
  `track/clean-machine-rehearsal` @ `cac24b6` exists (suite 7784
  on branch); remainder is rebase + fresh-clone embark→observe→
  daemon health/snapshot end to end. (This audit did not touch
  the clone, per brief.)
- **R2-12** pumps/reservoirs breadth — well route CLOSED live
  2026-12-12; pumps/reservoirs unbuilt (pure logic `4d1bf8d`
  never wired), GiveWater not attempted.
- **R2-16** justice remainder — next-crime leg PASS 2026-12-12;
  owed: mandate readback+expiry, dungeon positive,
  punishment-event live firing, Cage, guard/interrogation
  probes (scratch-manufacturable); literal next Zokunthob crime
  is opportunistic only.
- **R2-23** stale-cache/rewind invalidation — rewind cache drop
  merged in trade leg (`8b349fb`, live rehearsal 10/10);
  register note is stale ("trust snapshot, not status");
  remainder is a named live rewind proof that no cache/status
  surface names the voided timeline, then flip.
- **R2-33** `test_embark_live.py` end to end — run it on scratch;
  still-less-fort staleness is known, do not remove the still.
- **LP-25** rewind residue in Store + bus journal — void/scope
  both on the LP-24 rewind path (offline + scratch rewind), or
  prove re-reached day's entry carries no run-A fact. Diary-off
  blocks only the entry half, not the voiding code.
- **THR-E / THR-B** — thr-measure merged `8ceb334`: deferred rows
  now journal age/effective-priority/budget, timing rows carry
  game tick. Remainder per HANDOVER: live proof of new journal
  fields after deploy, then one deferred-tick snapshot read
  closes THR-E 1/2 and THR-B 2/5; THR-B P1-threat ordering tick
  and THR-E rendered-queue/age journaling still owed. Neither
  closable yet (HANDOVER thr-measure entry).

### Blocked (diary off / fort state / opportunistic event / decision)

- **R3-P1-4** — bar-reframe decision (above); diary off.
- **LP-8 (diary) + LP-8 (diary feed)** — diary cutover (above).
- **LP-18** — diary cutover live leg (above).
- **VG-39** diary verbatim repetition — explicitly paused while
  writing is off; do not spawn until re-enable decision.
- **VG-12** — fall during backoff (above).
- **THR-D** M1 cap 2→6 — live proof is a cap-6 M1 run, blocked
  while diary writing is off (register flip rejected 2026-12-12;
  thr-measure adds cap-2 baseline 1.5–4.6 actions/min, no token
  baseline).
- **R2-1** loop detector intervention — detector/block/persistence
  and model-in-the-loop proven in parts; full M1 day (block fires
  mid-run, model changes) owed, was blocked on drink ≥ 10
  pre-flight. Needs a model-driven M1 run on a drink-healthy fort.
- **LP-26 / VG-49** breaking-point dwarf — mechanism settled and
  diagnoser fixed (`9b3b7e5` merged); both stay OPEN until the
  able-dwarf game halves land live (category-1 prevention,
  multi-dwarf meal/slab levers; sole category-0 dwarf has no
  executable relief lever). Needs a fort presenting that state.
- **R2-21** farming/animal breadth — farming core solved;
  PlantSeeds completion is game-side broken (seed never enters
  `contained_items`; route needs Mikey's keystroke-rule decision
  or live trace), animal breadth unbuilt, 23 UNVERIFIED marks
  across the two design docs.

### Design-scale / long serial (build or run measured in days)

- **R2-6** evaluation framework — S1 proven live twice; S2–S6
  live twice each (screen seeds at 250y first) + two-year
  headline suite; year-tier scoping done, 336-day run ≈14–16 h
  serial with resume/save/events-journal prerequisites.
- **R2-35** scoring benchmark — only two 1-day smoke runs; no
  multi-day / siege-through benchmark (depends on R2-6 tiers).
- **R2-27** step-4 remainder — seasonal/yearly rolling summaries,
  general question retrieval, full causal linking; no year column
  on daemon_events.
- **R2-28** step-6 remainder — skill library + reflection/dreaming
  outside the tick loop; zero code.
- **R2-29** save checkpoints outside the DF save dir — zero code.
- **R2-30** battle play-by-play persistence — zero code,
  unscheduled.
- **R2-31** R10 observations channel — distress-only, needs a
  design pass first.
- **R2-32** step-11 remainder — meeting-screen live verification
  (depot/trade leg may now unblock), use-case enumeration, dfkit
  scorecard.

Counts: tractable 9 rows, blocked 11 rows, design-scale 8 rows;
total 28 OPEN/IN PROGRESS.
No row besides the five flagged was found closable-but-unflipped
in this pass; R2-23's note is stale but its live bar is unmet,
and THR-B/D/E flips were already correctly rejected at refresh
and remain unclosable after thr-measure.

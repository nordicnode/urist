# STATE — stuck-brew-jobs track

Branch `track/stuck-brew-jobs`, worktree `/home/mikey/urist-worktrees/stuck-brew-jobs`,
base `88cdc0a` (origin/main). Scratch triple: display `:110`, RPC `5010`,
HTTP `8796` (all verified free 2026-12-06 ~15:10 PT; live `:99`/5000/8766,
crash-cluster `:107`/5012/8795, save-strategy `:111`/5011/8797,
edem-suspend `:114`/5014/8798, manager-office-ensure DF on `:98` all left alone).

## 1. Diagnosis — the review's "unreachable (no path)" is WRONG

Proven live, read-only, from the S2 journal.db / events.jsonl / daemon
state dumps in `/home/mikey/urist/scratch/stuck-brew-jobs/`:

- The 8 brew `job_stuck` rows (daemon_events 7978/7979, 8338–8341, 8792/8793)
  name jobs 14107/14108, 14553–14556, 15124/15125, all CustomReaction brews
  at still **#25** (110–112, 94–96, z65), all "Ustuth Olonrosat has the
  BREWER labor and is idle — the job is most likely unreachable (no path)".
  (The review said 10 rows; the journal holds 8 for brews. The other
  `job_stuck` rows in the window are PickupEquipment 15471 suspends and a
  PlantSeeds batch 15531–15536/15555 naming Edëm Ulzesttulon — the same
  false shape, see §4.)
- Queue decisions (journal `decisions`): 2224 queued 14105–14108 (still #25,
  x4, 05:06:29 UTC), 2298 queued 14551–14556 (x6, 07:47:48 UTC), 2425 queued
  15121–15125 (x5, 11:26:07 UTC). All at still #25; still #40 got nothing.
- **Ustuth completed brews at the SAME still before and after the stuck
  batches**: 14105 (tick 255808) and 15121 (tick 376675), both worker 9322
  = Ustuth Olonrosat, pos [111, 95, 65] (inside still #25). A dwarf who
  brews at a still cannot be unable to path to it.
- **Aban Godensat (12520, profession Brewer) completed the rest**:
  14106/14107/14108 (ticks 260141/262310/264466), 14551/14552
  (319468/322112), 15122/15123/15124/15125 (378997/380557/382436/385213).
  The stills are built (stage 3); live stocks at ~15:12 PT: 9 brewable
  stacks, 36 empty barrels, drink 635. Nothing is missing, nothing is
  walled off.
- **What actually happened — queue depth vs brewer throughput.** The fort
  has ~2 brewers (Aban + Ustuth) and each brew takes ~1500–2800 ticks
  (measured: Aban's completions 1560–2777 ticks apart). A 4–6 deep queue
  at one still drains at ~1 brew per ~2000 ticks, so the TAIL jobs sit
  unassigned 3000–8000 ticks — past the diagnoser's 2400-tick gate. At
  each diagnosis tick a sibling was in progress at the same still
  (14106 in progress when 14107 was diagnosed at tick 259167; 14552 in
  progress at 321954; 15123 in progress at 379764) and the named idle
  holder (Ustuth) had just finished a brew and was starving (hunger
  ~60000, fort food 56 total / edible raw 0–1). The diagnoser sees one
  tick's idleness and guesses "no path". It never probes a path: the
  daemon calls `observe(state, suppressed=...)` with no `reachable` set,
  so `not_taken` fires on the guess alone.
- **Batch 2's extra twist — rot while waiting.** 14553–14556 never
  completed. At 07:59:06 UTC, 33 s after their diagnosis, Aban claimed
  two of them and cancelled both: "Needs unrotten DRINK_MAT-producing
  plants." stocks.lua already excludes rotten/forbidden plants from
  `brewable_stacks`, so the plants were good at queue time (07:47:48)
  and rotted while the jobs waited for a brewer. Over-queueing causes
  real material loss, not just false diagnoses. The other two batch-2
  jobs have no completion or cancel event — the bus `job_vanished`
  rows carry no job ids, so their fate is unattributable (most plausibly
  a crash-reload rewind); recorded as unknown, not guessed.
- **Auto-suppress never fired for any of them** (0 `job_suppressed` rows
  in the window): pending 3095–3847 at diagnosis never reached the 4800
  suppression threshold before the jobs completed/cancelled — and every
  crash+reload rebases the diagnoser's in-memory first-seen clock.
  (Registry reset on restart is run-review item 11, another track's
  problem; noted here only as why suppression did not save the day.)

## 2. Fix design (three layers, one change each)

### Layer A — diagnoser: `not_taken` becomes a probed verdict; queue waits get a name
`suspended_job.py`:
- New cause **`queue_wait`**: a workshop job whose sibling (same type +
  reaction, same workshop pos) is currently being worked. The sibling in
  progress PROVES the workshop is reachable — no probe needed — and the
  job is next in line, not stuck. Verdict names the sibling job id and
  the drain; suggestion is "leave it". The daemon journals it as
  `job_queue_wait`, never as `job_stuck`, and it is NOT suppressible
  (`SUPPRESSIBLE_CAUSES` unchanged: `not_taken`, `unknown`).
- `diagnose_job(..., reachable=None, probed=None)` (new `probed` param):
  `probed` = job ids whose path was actually probed from every idle
  holder. In the idle-holder branch: reachable → fall through to
  `unknown` (existing VG-49 design); probed-but-unreachable →
  `not_taken` (now a TRUE verdict, with probe evidence in the checks);
  never probed → fall through to `unknown` with "pathing was not
  probed" in the checks. The old default (no probe → `not_taken`) is
  retired: a no-path verdict must not be issued without a probe.
  Existing `not_taken` unit tests are updated to pass `probed={job_id}`
  (they encoded the guess); new tests cover reachable → unknown,
  probed-unreachable → not_taken, unprobed → unknown, and queue_wait.
- `observe(..., reachable=None, probed=None)` passes both through.

### Layer B — daemon: supply the probe (proven pattern, extended)
`daemon.py`, new `_stuck_job_reachability(state)` next to
`_suspended_construction_reachable` (same `probe_site.lua` /
canWalkBetween mechanism, verified live 2026-12-02 at 7/7 workshops):
- Candidates come from a new diagnoser accessor `probe_candidates(state)`
  (jobs past the age gate, unassigned, attributable labor with ≥1 idle
  holder — the only jobs where the probe changes the verdict). It shares
  observe's aging step (idempotent rebase).
- One probe per candidate per tick, from EACH idle holder's pos to the
  job's workshop footprint (building rect when resolvable, else 1×1 at
  the job pos), stopping at the first success. `reachable` = ≥1 holder
  has a path; `probed` = all idle holders probed. Probe failure degrades
  to "not probed" (unknown), never to a false no-path, never a dead tick.
- `_diagnose_suspended_jobs` computes the sets before `observe()` and
  passes them; `queue_wait` diagnoses journal as `job_queue_wait`.

### Layer C — planner: stop queueing brews ahead of brewer throughput
`planner.py`, `_brew_affordable`: total held brews (queued + in flight)
capped at **2 per BREWER holder** (excluding insane-mood holders; the
summary's `citizen_list` carries labors). Fail-open: no labor info in
the summary → no cap (current behaviour preserved). Rationale: brewers
are the bottleneck, not the queue — a queue deeper than 2/holder adds no
throughput, only wait time (→ false stuck rows) and rot exposure (→
batch-2 cancels). The cap flows through the critical/warn brew steps and
the survival ladder's brew ask, which all read `_brew_affordable`.
With 2 brewers the fort-wide cap is 4 held brews (live batches were 4–6).

Out of scope (not this track): crash cluster, diary, decider, the
suppression-registry reset (item 11), the PlantSeeds false-stuck batch
(same diagnoser fix covers its verdict, but its game-side cause — the
PlantSeeds-never-grows failure — is item 8's track).

## 3. Proof plan (scratch, :110/5010/8796, S2 save copy)

- BEFORE (base code): load the S2 save copy, queue 5–6 brews at still #25
  with 2 brewers → tail jobs cross 2400 ticks unassigned and journal
  `job_stuck` / `not_taken` ("no path") rows. Reproduces the live bug.
- AFTER (fix code), same setup: no `job_stuck` rows for the brews; the
  tail jobs read `job_queue_wait` (sibling in progress) and complete;
  the planner holds ≤4 brews with 2 brewers.
- Probe leg: a brew queued at a walled-off / unreachable still still
  yields a TRUE `job_stuck` / `not_taken` (probed unreachable), and a
  brew at a reachable still with an idle holder yields no stuck row.
- Suite green (exact AGENTS.md offline invocation) + ruff clean.
- Teardown with `scripts/teardown_scratch.py` + recorded stack file;
  verify PIDs gone + ports free.

## 4. Corroboration (same false shape, other jobs)

- PlantSeeds 15531–15536/15555 (3028 ticks, Edëm Ulzesttulon, PLANT
  labor, daemon_events 10236–10242) — same `not_taken` guess on a queue
  wait. The diagnoser fix covers the verdict; the farm's game-side
  failure is item 8, not this track.
- PickupEquipment 15471 suspend rows (9599/9685/9796…) are the
  suspend-never-resume shape — edem-suspend track's problem, not this one.

## Resume point (updated 2026-12-06 ~18:50 PT — implementation +
proof DONE; remaining: commit, rebase + push, teardown, report)

- Diagnosis + design done (this file). Implementation done 2026-12-06
  ~15:33–16:00 PT (see below).
- **Layer A** (`suspended_job.py`): `queue_wait` cause + `probed`
  param on `diagnose_job`/`observe` + `probe_candidates(state)`;
  `not_taken` now needs a probe; unprobed idle-holder reads
  `unknown`. Tests: `tests/test_suspended_job.py`, 132 passed.
- **Layer B** (`daemon.py`): `_stuck_job_reachability(state)` →
  `(reachable, probed)`; `_diagnose_suspended_jobs` passes both to
  observe and journals `queue_wait` as `job_queue_wait`. NOTE: the
  first sync of daemon.py to the worktree never landed (worktree
  daemon.py was unmodified at ~16:00 PT check) — re-synced from the
  local copy this turn; verified by grep + git status. Tests: new
  `StuckJobReachabilityTests` in `tests/test_daemon.py` (12 tests:
  no-probe-when-young, reachable-with-footprint-params,
  unreachable-is-probed, probe-failure-not-probed, first-success-
  stops, no-client-no-probe, 1x1-fallback, malformed-state,
  mixed-failure-degrades, queue_wait journals job_queue_wait,
  unprobed journals unknown as job_stuck, probed-unreachable
  journals TRUE not_taken).
- **Layer C** (`planner.py`): `_brewer_count` + `_BREWS_PER_BREWER
  = 2`; `_brew_affordable` caps held brews at 2 per sane BREWER
  holder; fail-open only when no labor info at all (0 brewers with
  labor info → 0 affordable — safe because rule 1b toggles BREWER
  on when drink is critical, so the brew queues the next tick).
  Tests: 5 new `_brew_affordable` cap tests; 9 existing planner
  tests updated to capped values (counts 5→2 etc.) — incl. the two
  `test_brew_is_not_gated` tests, whose sole citizen now holds
  BREWER (their intent is the gate, not the labor), and
  `test_futile_brew_proposals_escalate`, whose state now has 3
  brewers so the ladder's affordable step stays at 5 (distinct
  from the model's doomed x2 the mock discriminates on).
- One more test updated by the Layer A change:
  `RecordSnapshotStuckTests::test_tick_snapshot_passes_stuck_jobs`
  — jobs 3300–3305 with idle herbalists and no probe now read
  `unknown`, not the old guessed `not_taken`.
- **Suite (second run, 2026-12-06): 7340 passed, 2 skipped, 13
  deselected, 1617 subtests passed in 260.70 s** (exact AGENTS.md
  invocation). Touched files total: 982 passed. Ruff check clean
  on all 7 touched files (ruff format NOT enforced repo-wide).
- **Proof (PROOF.md + prove_brew_results.json):** pair 1 (backup
  338-03-07, 1 brewer): BEFORE reproduces the bug (12 `not_taken`
  rows for the 6 brews, 42 job_stuck / 0 queue_wait); AFTER kills
  the false verdict (4 brew rows, all `unknown` / probed
  reachable, 0 `not_taken`, 42 job_stuck / 0 queue_wait). Pair 2
  (backup 338-02-15, 2 brewers): both legs 0 diagnoses — the
  brews vanish by claim-cancel. Cap legs (03-07): base 7 brews
  (5 at #25 + 2 at #40) → fix 2 (cap proven). Probe mechanism:
  still #25 reachable=True, solid tile reachable=False.
- **queue_wait NOT proven live** (0 rows in all 4 legs). The
  1-brew experiment proved why: the brewable plants are rotten
  on both backups (Aban cancelled brew 15943 at tick 50735 on
  02-15, "Needs unrotten …"; Ustuth at 91935 on 03-07). No brew
  can start, so no sibling is ever in progress. Proven by unit +
  daemon tests only; a live queue_wait needs a fort with fresh
  plants. The probe leg's daemon check (c) failed 3× on fort
  state (paused game, then brews vanished before sampling); its
  substance is proven by the AFTER leg's "probed reachable"
  journal rows.
- **Driver bugs fixed during the proof:** `_save_results`
  TypeError (results `key` shadowed by the dedup tuple — fixed
  by renaming to `evkey`; BEFORE entry reconstructed from the
  journal by hand); shared state dir across runs (now cleaned
  per run); no freeze-resume (added tick-freeze detection);
  probe leg never unpaused (fixed + retry loop); strict all-6
  `diag_done` burning the full timeout (early exit when the
  queue drains with ≥1 verdict recorded). Driver also gained
  `PROVE_SAVE` (earlier-backup re-runs; results keys gain a
  suffix, e.g. `leg_base_0215`).
- **Working-copy note:** the VM rebooted ~15:51 PT and wiped /tmp
  (tmpfs) — the old `/tmp/stuck-brew` is gone. The worktree held
  everything already synced; the working copy is now
  `~/workspace/stuck-brew/` (persistent). Use it from here on.
- Live evidence dumps: `/home/mikey/urist/scratch/stuck-brew-jobs/`
  (live-state.json, live-snapshot.json, live-buildings/jobs/units.json,
  analyze-live*.py). Journal/db queries above are reproducible read-only
  against `/home/mikey/.config/df-agent-harness-scratch-s2/`.

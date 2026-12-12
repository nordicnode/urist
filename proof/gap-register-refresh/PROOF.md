# Gap-register refresh — audit of every non-CLOSED item

Track `track/gap-register-refresh`, base main `3000402`. VM only.
No DF/daemon/scratch started; no code changes. The register itself
(`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/gap-register.md`)
was NOT edited — coordinator applies these updates.

## Method and counts

Register parsed 2026-12-11: 168 rows = 73 CLOSED + **95 non-CLOSED**
(88 OPEN, 5 IN PROGRESS, 1 UNVERIFIED, 1 QUEUED; includes duplicate
rows LP-8×3 and VG-46×2, counted as rows). Each of the 95 was checked
against `HANDOVER.md` (incl. RESUMED Dec 8/11 sections, Implemented,
Queued, Live-proofs-owed, Known-gaps) and `git log --merges` on main
(352 merges; 69 merges since 2026-12-07, plus earlier merges where the
register plainly lagged Dec 1–6 landings — HANDOVER itself warns
"register lags the log"). Spot code checks on this worktree for
scoring milestones, diary threading, item-values reprobe, wells,
checkpoints, UNVERIFIED count. Per AGENTS.md uniform bar, a merge
title alone is not live proof: items merged with live proof still
owed stay OPEN below, with the owed proof named.

| Class | Count |
|---|---|
| CLOSED-with-proof (register stale) | 36 |
| Still OPEN | 43 |
| DEFERRED (reason stated) | 10 |
| Stale / superseded / duplicate | 6 |
| **Total audited** | **95** |

## CLOSED-with-proof (36) — coordinator: flip to CLOSED citing this

Dec 8–12 landings HANDOVER explicitly closes:

- **R3-P1-1** building history — merged `1ccd55b` 2026-12-08, live
  proof incl. demolished-building persistence + bus completion pos fix,
  suite 7661. (HANDOVER RESUMED Dec 8.)
- **R3-P1-2** wiki external export — merged `0deb298`; HANDOVER:
  "R3-P1-2 CLOSED", named `WikiUnavailableError` on every absence path.
  Caveat for coordinator: original proof bar said release-asset fetch;
  closure was on honest named unavailability, not bundling. Record the
  bar change, don't silently keep the old bar.
- **R3-P2-11** suggestion rejection audit — merged `9158c12`;
  HANDOVER: "R3-P2-11 CLOSED", deploy verified `8a5d4e8`.
- **RA-1** weather/combat duplication — merged `17fc2e6`; HANDOVER
  "RA-1 CLOSED", live scratch lists identical 4==4/6==6 pre-fix.
- **RA-2** just-arrived baselines — merged `67d3fab`; HANDOVER
  "RA-2 CLOSED", absolute-age fix live-proved, deploy `5e1f2e8`.
- **RA-3** `_advance_clock` transport death — merged `78e59b7`;
  HANDOVER "RA-3 CLOSED as ALREADY-FIXED", live scratch DF SIGKILL
  mid-advance, driver rc 1 in 0.2 s, no traceback.
- **LP-6** failure memory in-memory — merged `7922f03` 2026-12-09
  "loop blocks survive restart (R2-1/LP-6)". (R2-1 itself stays open:
  full M1 day with block firing mid-run still owed.)
- **VG-27** supervisor pinned save stale — merged `7248d40`
  2026-12-12 vm-stack-recovery: live-save pointer replaces stale pin,
  install pre-flight refuses rollback (AGENTS.md supervisor section).

Breadth / earlier landings the register never caught up with
(merge + HANDOVER Implemented/Queued record; several Dec 4–5):

- **R2-10** military/invasion — `1bb2464` + `41ae950` (seal fort,
  stand down). **R2-11** hospital — `33d10ba`. **R2-13** traps —
  `26e07ca` + lever/trap read-back `d8568d1`. **R2-14** flood —
  wiring `63189f7`, drain action `2c8d4ef`, precision/outlet/lived-block
  fixes Dec 4; HANDOVER live-proofs-owed lists only next real S2 flood
  drain as opportunistic. **R2-15** burrows — `5e7e0e1` creation +
  civilian alerts wired end to end. **R2-17** moods — `69f5ee5` +
  typed announcement detection `9fe2907`/`a9d7200` (R3-P2-10).
  **R2-18** engraving — `faba0d4`, title states verified live on
  scratch. **R2-19** clothing — `282f3ce` + weave reachability
  `714f06a` (S2 weave completion still opportunistic-owed, HANDOVER).
  **R2-20** industries — `7c139ee` + full chain `d2bdba0` forge weapon
  end to end. **R2-26** noble appointment programmatic — appoint_noble
  merges `dc23d95`, `f8329aa`, `4eef0d1`, broker rule `0bb9403`.
- **LP-19** auto-reload after fall — watcher `e1ba5c3`/`0addbcc`/
  `149943d`, supervisor recovery repeatedly live (Dec 8: 12 SIGABRTs,
  supervisor reload recovers each time), fort-watch stale-game_over
  guard `aad5f9c` Dec 12. Resurrection-count guard exists (N=3).
- **VG-20** plain jobs with materials — `94e8fbd` bare-plain-jobs.
  **VG-23** eat boundary — `f8af5d1`. **VG-26 + VG-29** stale suspend /
  rule-1e widening — `8919267`, stale-suspend reclassification Dec 6
  (HANDOVER Implemented). **VG-42** Space in dialog advance —
  `193ac16`. **VG-47** brew queue postcondition — `c53d3b8`.
  **VG-48** tick regression — `de296c2` (was New Year wrap).
  **VG-50** menu focus strands loop — `2a1e333`. **VG-51** DF exit on
  combat textviewer — `15b2721` + `63dc02a`. **VG-52** kitchen
  controls — `d7af388`. **VG-46 (2nd row, post-reload pause flake)** —
  guard `10ace67` + task-wait-pause-truth `90d23e8`; HANDOVER records
  post-load unpause recovered via VG-46 guard live. (1st VG-46 row,
  Space fallback outside advance, stays OPEN below — duplicate ID,
  coordinator should renumber.)
- **DL-2/3** decision-log window — `2458b67` (+ step1 `a896bee`,
  step4 `a825999`); register note itself records gate passed + merged.
  **THR-E/B/D** throughput steps — `8f249f7` / `c074687` / `13ddc38`;
  register notes record gates + merges. **G2** ghost-seed fresh dir —
  `269318b`. **G3** dig site cancelled/wagon — `080251d`.

## Still OPEN (43)

Foundations / live proof owed:
- **R2-1** loop intervention: detector+block+restart-persistence done;
  full M1 day (model driving, block fires mid-run, model changes)
  still owed. **R2-5** trade-screen: broker appoint merged `0bb9403`
  is explicitly "R2-5 partial" in HANDOVER; caravan leg is unmerged
  `track/trade-caravan-leg` @ `61b2990`, live rehearsal owed.
  **R2-6** evaluation: day tier + S1/S2 done; S3–S6 live-twice and
  headline/year suite still open (year-tier scoping merged, run owed).
  **R2-9** clean-machine: unmerged `track/clean-machine-rehearsal`
  @ `23b93b2`; embark→observe→daemon end-to-end not proven.
  **R2-35** scoring benchmark: no multi-day/siege-through benchmark.
  **R2-33** `test_embark_live.py` not run end to end (navigate guard
  `d107b28` helps, doesn't close it).
- **R3-P1-4** diary regression protection: two passes merged
  (`55d8af4` blind spots, `8bcca61` shape checks) but HANDOVER calls
  Dec 8 "second pass", not closed; exhaustive re-check-finding→test
  bar unproven. Diary also paused on S2 (HANDOVER wind-down).

Breadth residuals:
- **R2-12** wells/pumps/reservoirs: no build_well code found on main.
  **R2-16** justice: merged `0a85cc3` but HANDOVER: "Live proof owed:
  next real S2 crime". **R2-21** farming/animal breadth: farming
  Phase 1 `a41e8ec` only; PlantSeeds completion is game-side broken
  (HANDOVER: plant never created, route needs Mikey keystroke decision
  or REA), animal breadth unbuilt. **G1** corpse disposal/burial: no
  coffin/burial rule on main (only Coffin job name). **VG-37** hostile
  ghosts: slab chain improved Dec 7 (`f53e153`, `42ff7c8`) but no
  mitigation proven for battering ghosts; ties to G1.

Correctness / robustness:
- **LP-5** suspended-job "unknown" cause (incl. sole-citizen patient /
  breaking-point shape). **LP-7** postcondition count-delta false-fail
  on concurrent completion. **LP-18** diary write in tick: bounded
  120 s thread-join now (`daemon.py` `_DIARY_WRITE_TIMEOUT_S`, GLM
  `3c11731`) — mitigated, not async/deferred; tick can still block
  120 s. **LP-25** rewind residue in Store/bus journal (trade branch
  `d7f8b6a` drops daemon caches on rewind, unmerged; Store/journal
  residue unaddressed). **LP-26 / VG-49** breaking-point dwarf takes
  no work; relief levers unexecutable (diagnoser verdict `4a35a88`,
  stress fix `3d70db1`, bars re-spec'd, not closed).
  **LP-8 (diary)** + **LP-8 (diary feed)**: cadence catch-up merged
  `32287a0`, death gate VG-40/41 closed, but content bar (no dead-as-
  alive, no baby mood, no live-as-dead) has no closing live proof;
  **VG-39** verbatim per-dwarf repetition likewise open.
- **VG-1** daemon startup ~115 s death-backfill before HTTP binds
  (startup-zombie `ba5e13c` fixed pid/squatter, not backfill cost).
  **VG-2/3/4/6** valuation: estimator double-count, material_value
  None, weight 0, sell list offers refuse/essentials — no fixing
  merge found; code still carries probe/valuation paths as filed.
  **VG-5** failing item-values probe retries every tick — confirmed in
  code on this worktree: `_item_values_at` set only on success
  (`daemon.py` ~9586), failure path returns without stamping.
  **VG-12** fall during crash backoff invisible to watcher.
  **VG-21** workshop poisoning after removeJob zombies.
  **VG-28** daemon startup resets loop_paused. **VG-32** suspend
  decision→action gap, no retry lands it. **VG-35** idle-boundary
  dwarf takes different long job (design/audit merges only).
  **VG-45** DF clean exit ~1 s after game-over dismiss, cause unknown.
  **VG-46 (1st row)** Space fallback outside dialog advance.
  **G6** model proposes `task:*` live loop cannot run, whole tick
  falls back to rule.
- **R2-23** stale-cache invalidation: snapshot max-age guard merged
  `8158c84`, but `/v1/status` vs snapshot invalidation on reload not
  closed as filed. **R2-25** HARNESS_ROLE/MISTAKES tensions: stall-
  counter bug fixed+live-proved `6b6a3f1`; PROTOCOL drift / GOAL
  fallback policy remainder unclosed.

Unbuilt remainders (no code found): **R2-27** seasonal/yearly rolling
summaries + causal linking, **R2-28** skill library + reflection,
**R2-29** save checkpoints outside DF save dir, **R2-30** battle
play-by-play persistence, **R2-31** R10 observations channel design,
**R2-32** step-11 remainder (meeting-screen live verification —
depot/trade branch may unblock; dfkit scorecard).

## DEFERRED (10) — keep, with reason

- **R3-P2-5** scoring farm/trade milestones always False — code on
  main still says so (`scoring.py` milestones_from_log; mood now
  detectable via year-tier fold, farm/trade not). Gated on G6/trade +
  farm detection; cap stays visible by design.
- **R3-P2-6** clean base single gitignored copy — needs Mikey decision
  (commit vs checksummed off-VM backup).
- **R3-P2-7** plain-reboot survival — supervisor now installed with
  live-save pointer (Dec 12), but no plain reboot has happened;
  opportunistic, do not manufacture. AGENTS.md says same.
- **R2-22** Free Pi JWT expiry — Free Pi out of live chain Dec 11
  (qwen4 primary `08c2a02`, deepseek fallback); dev/eval-only residual.
- **R2-24** diary validator blind classes — by design, judged by
  independent re-check; overlaps R3-P1-4.
- **R2-34** design-doc UNVERIFIED debt — grew, not shrank: 544
  UNVERIFIED lines across docs/ on main (54 files) vs 104 filed.
  Bulk-clearing is not a track; clear per-system when touched.
- **DOCS-1** docs polish — part done (INTEGRATION docs moved
  `813d2d8`, README rewritten `bbff785`); no docs/README.md index yet.
  Low priority.
- **LP-14** year-boundary timeline wipe — fix merged+wired+deployed
  `8f2dd0d`; only remaining bar is surviving a real year boundary,
  opportunistic (fort is at year 341, boundary will come naturally).
- **LLC-1** dev-only providers — standing constraint, not a task;
  qwen4/FreeInference config partly satisfies endpoint-configurability.
- **VG-7** probe total off by one — filed as "note, not a fail".

## Stale / superseded / duplicate (6) — coordinator: close as such

- **LP-13** Udibendok tantrum-spiral emergency — historical; fort
  fell, stress protocol merged/wired/deployed/partially live-proved
  (HANDOVER Known-gaps says exactly this). Successors: LP-26/VG-49/G1.
- **LP-8 (combined row)** — duplicate: history half CLOSED in its own
  row, diary half tracked in LP-8 (diary) row above.
- **LP-22** DF crash loop / save-path theory — premise refuted
  (falls at 162830/219020, not save crashes); AUTOSAVE:NONE stands,
  season boundary crossed live fall-19. HANDOVER: "LP-22 stands"
  only as the autosave rule.
- **LP-23** fort dies at 219020 — diagnosis merged `96232cd`; cause
  was Logem's death + ghost-inflated citizen count (VG-14), fort
  long superseded by S2. No live bar remains on that save.
- **VG-8** pause-flag tick failures — watch item from pre-fix build;
  superseded by LP-17 popup capture + VG-46 guard work.
- **VG-55** construction-labor gating premise — refuted/corrected
  (`3bc0172`, `fff0d63`, workshop labors map `36f178b`); HANDOVER
  records blanket claim withdrawn, 4 kinds deliberately unmapped.

## Highest-value next tracks (from still-open, with proof bars)

1. **trade-caravan-leg merge + live rehearsal** (R2-5, feeds R3-P2-5).
   Branch @ `61b2990` already built. Bar: rehearsal sequence passes
   live on scratch (depot, broker, caravan trade quantities verified
   both ways), gate suite+ruff, HANDOVER updated; then first-trade
   milestone becomes detectable.
2. **clean-machine-rehearsal finish** (R2-9). Branch @ `23b93b2`.
   Bar: fresh clone, README followed literally, embark --full
   completes, documented observe/daemon health/snapshot all answer;
   record timings/failures in proof; merge.
3. **corpse-burial route** (G1 + VG-37). Bar: rule queues
   coffins/burials live on scratch with corpses present, corpse count
   falls on live read, ghost count does not rise from those dead;
   SawDeadBody emotions stop appearing for buried dwarves.
4. **daemon-startup + probe backoff** (VG-1 + VG-5). Bar: HTTP binds
   before/without death backfill completing (measured bind time on
   scratch with a large journal), failing item-values probe stamps
   attempt time and retries at reprobe interval not every tick
   (journal shows one trading_error per interval under injected
   failure). Directly cuts tick latency class seen Dec 12 (360–452 s).
5. **task-actions in live loop** (G6). Bar: decider=llm tick proposing
   task:brew (or catalog-equivalent translation) executes or fails
   with have/need reason in journal, no whole-tick rule fallback for
   a single composed-task proposal; live scratch proof with a stub
   model proposing task:*.

Runner-up: R2-12 wells (water security breadth), LP-18 diary fully
async, R2-6 year-tier run (long wall-clock, start when fort stable).

## Scratch / teardown

No scratch stack was started for this track (audit only, read-only
git/HANDOVER/register + code grep). Nothing to tear down.

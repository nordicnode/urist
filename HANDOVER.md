# HANDOVER — Urist harness status board

The one authoritative status board for the Urist project (Dwarf
Fortress 0.47.05 autonomous-play harness, repo `nordicnode/urist`).
If you are a new AI picking this up: read this file first, then the
coordinator log tail (`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/coordinator-log.md`),
then `git log --merges`.

**Maintenance rule (Mikey, 2026-12-04 ~22:26 PT): no merge closes
without the HANDOVER.md entry updated in the same change.** The
merging coordinator updates this file in the merge commit (or the
same push): move the item from In Progress to Implemented with its
commit and live-proof status, or record why it closed without a
merge. The README stays user-facing (no changelog, no ticket
numbers); this file is the internal record and may carry them.

- Last updated: 2026-12-07 ~22:23 UTC (2026-12-07 ~14:23 PT). (324 merges. edem-rebuild-restore merged `6594e37`, DEPLOYED daemon 4173086 — pause max 3457, pull verified by full hash, restart healthy, resumed 06:51:43 UTC, fresh decisions 3458–3477 tick 386206 with timestamps after the resume. edem-chain-gap merged `ea2da26`, NOT DEPLOYED (wind-down: no live deploys during wind-down unless the gate passed before the 22:46 PT order — deploy on wake; live proof of the first re-suspend + resume-all owed after deploy). ghost-slab-stone-zero merged `b8da10a` in Phase 2 (gate passed on the VM, suite 7426), NOT DEPLOYED (wind-down rule — deploy on wake). labor-token-guard merged `9750820` in Phase 2 (gate passed on the VM, suite 7427 + 1 proven-environmental failure), NOT DEPLOYED (wind-down rule — deploy on wake). hal-decider-worker-timeout merged `2668366` in Phase 2 (gate passed on the VM, suite 7437, ruff clean), NOT DEPLOYED as a daemon change — worker-side only, ships when the repo on his machine is next pulled. queue-wait-live-proof merged `6ad9524` in Phase 2 (proof-only, gate suite 7436 + 1 proven-environmental failure) — closes the stuck-brew-jobs live `job_queue_wait` proof, nothing to deploy. insane-dwarf-labor merged `dd1141f` in Phase 2 (gate passed on the VM, suite 7445, ruff clean), NOT DEPLOYED (wind-down rule — deploy on wake). quicksave-probe-guard merged `a70e71e` in Phase 2 (proof-only, gate suite 7445, ruff clean) — re-verifies + live-proves on VM scratch the probe-guard fix `fc3b702` (on main since 2026-12-03); the fix itself needs no deploy (already on main), the S2 live proof + stall re-measurement is still owed after deploy. teardown-8798-free-port merged `927418a` in Phase 2 (test-only, gate suite 7445, ruff clean) — the teardown e2e test no longer hardcodes scratch ports; nothing to deploy. mood-detection-announcement-type merged `9fe2907` in Phase 2 (gate suite 7453, ruff clean) — gap R3-P2-10 CLOSED (verdict TYPED): the mood/insanity detector now reads `announcement_type` first (CITIZEN_LOST_TO_STRESS 180 / BERSERK_CITIZEN 94, live-proved on VM scratch); no production caller yet, nothing to deploy; day-events feed follow-up running as day-events-insanity-kind. snapshot-endpoint-live-proof merged `6f154fa` in Phase 2 (proof-only, gate suite 7453, ruff clean) — warm-cache latency ~1 ms proven across 6 daemon restarts on VM scratch, in-flight 503 fail-fast proven 4/4, but a real finding: the ~50 s pre-tick window after daemon start is unprotected (fetches at +35/+50 s barge and run their own collect, delaying cache-warm up to +35.8 s); fix track snapshot-pre-tick-guard running. day-events-insanity-kind merged `a9d7200` in Phase 2 (gate suite 7456, ruff clean) — the R3-P2-10 follow-up: CITIZEN_LOST_TO_STRESS (180) and BERSERK_CITIZEN (94) now map to "mood" in the day-events feed; map-only, nothing to deploy; teardown-kill-by-port running as the backfill. teardown-kill-by-port merged `f6642a5` in Phase 2 (gate suite 7468, ruff clean) — teardown now also stops a verified port listener when the recorded daemon pid is stale; live demo on the snapshot track's exact repro (old code rc=1 survivor alive, new code rc=0). stukos-fixture-discrepancy merged `8e398a8` in Phase 2 (gate suite 7468, ruff clean) — data-only: live-S2 Stukos thirst is 73909, not 74184 (74184 was the scratch fort's Stukos); no logic, nothing to deploy. stocks-gloss-observe merged `3c41f46` in Phase 2 (gate suite 7469, ruff clean) — the stocks line in observe.py render_text now carries the assembler head's audit #13 gloss; rendering-only, nothing to deploy. snapshot-pre-tick-guard merged `0ce26dc` in Phase 2 (gate suite 7478, ruff clean) — the snapshot route now 503s while the cache is still warming, closing the ~50 s pre-tick window; the dead `_first_tick_in_flight` flag is gone. NOT DEPLOYED (wind-down rule — deploy on wake; daemon code). brews-held-worker-exclusion merged `ffdada2` in Phase 2 (gate suite 7482, ruff clean) — tests-only: the named worker exclusion is REJECTED (unsafe — it would under-count a real brew and flip the guard's safe direction); the double count was already fixed by the `43fd6b3` id dedupe, now pinned by 4 regression tests. Nothing to deploy. remark-duplicate-gather-job merged `18dfe6c` in Phase 2 (gate suite 7484, ruff clean) — NEGATIVE, tests-only (FakeGame + 2 tests): the game dedups the duplicate itself — re-marking a jobbed shrub spawns a second GatherPlants job because the mark is consumed at spawn, but the duplicate vanishes in the same poll window as the gather (4/4 gathers, never lingers; with one herbalist never claimed, when claimed it serves as a retry). No harness change; nothing to deploy. scratch-bus-job-completed merged `6d94ab5` in Phase 2 (gate suite 7484, ruff clean) — NEGATIVE, proof-only: the scratch bus carries only rows the daemon's poller drained while running; a fresh state dir starts the drain at the watch log's current end (`drain_start_offset`), so completions predating daemon start are skipped by design. The diary-brew-feed observation is that case, and the feed's dual read (bus + watch log) already covers it. Nothing to rewire; nothing to deploy. craft-futility-journal-memory merged `cff935d` in Phase 2 (gate suite 7494, ruff clean) — the craft-futility block + count are now rebuilt from the journal at Planner construction, so a daemon restart no longer re-runs up to 4 futile queues; a rewind guard on the first live ticks clears exactly a rewound engagement. NOT DEPLOYED (daemon code — deploy on wake). completed-ids-misbucket merged `2457e4c` in Phase 2 (gate suite 7497, ruff clean) — `_completed_ids` is now keyed by (type, poll), so a reused id can no longer mis-bucket a vanishing job as completed; live-proved before/after on VM scratch (pre-fix 41 completed with 8 dropped cross-type jobs counted completed; post-fix 31, all 9 dropped cross-type reuses counted vanished). NOT DEPLOYED (daemon code — deploy on wake). loop-detector-count-discrepancy merged `3c60bcf` in Phase 2 (gate suite 7497, ruff clean) — ANSWERED QUESTION, proof-only: the audit's ×16 vs the journal copy's 6 is an artefact, not a defect — `journal.db` is append-only, so a cumulative count can only grow; the 6 is an unfiltered total from a stale pre-move snapshot that predates the tight needs:craft loop. No rows lost, no rotation. Nothing to deploy. scratch-daemon-worktree-df-dir merged `f7f3700` in Phase 2 (gate suite 7505, ruff clean) — `main_df_dir()` now resolves the live DF tree from the git common dir: a worktree's own `third_party/df_47_05` is no longer refused as "the main DF tree", and the real live tree is refused from any checkout (pre-fix it passed the guard from a worktree — only the incidental region5 absence stood between a scratch daemon and the live fort). Tooling only; nothing to deploy. teardown-default-live-worktree merged `4ac2f56` in Phase 2 (gate suite 7514, ruff clean) — the same fix for `teardown_scratch.py::default_live()` (deliberately duplicated helper, stdlib-only CLIs). Tooling only; nothing to deploy. live-shrub-sterility-residual merged `ebbeeca` in Phase 2 (gate suite 7514, ruff clean) — NO STABLE STERILE CLASS, docs-only: a whole-field re-sweep found 0 residuals out of 1,584 live shrubs; 2 of the 4 exp3 residuals hold no plant at all, the other 2 are fertile at normal latency. No timeout change, no new sterile-shrub branch; current behaviour (treat residuals as unknown) stands. Nothing to deploy. focus-jumps-are-resets merged `41a4046` in Phase 2 (gate suite 7514, ruff clean) — ANSWERED QUESTION, proof-only: satisfying a need resets its focus to exactly +400 regardless of depth (six worker-attributed craft completions, incl. Kib −20,925 → +397, +21,322 — Kib's +19k jump is the reset shape at his own depth band). Decay law pinned: −level per 70 ticks when negative, −1 per 70 when positive. Nothing in the harness treats focus as an increment. No fix at any layer. Nothing to deploy. labor-token-guard-labor-toggle merged `2389ab4` in Phase 2 (gate suite 7514, ruff clean) — ALREADY IMPLEMENTED, re-verified live: the guard is on main as commit `003f258` (`_validate_labor_token`, `UNIT_LABORS` 83 names, own proof at `proof/labor-token-guard/`); this track re-proved it with new legs (13/13 checks: before-leg reproduced, suggestions, distinguishability, valid tokens landing). No code change; nothing to deploy. mark-consumed-trigger-idea merged `3277d5c` in Phase 2 (gate suite 7514, ruff clean) — ANSWERED QUESTION, proof-only: no probe reproduced mark-consumed-without-job; all seven candidate mechanisms ruled out at stated exposures; best remaining hypothesis is a rare designation-sweep consumption (labeled a hypothesis, not a finding). The harness handling is right — `_plants_action`'s `mark_consumed` failure branch correctly reports a real, rare, unexplained game event. Nothing to fix. Nothing to deploy. insane-dwarf-other-selectors merged `029fa68` in Phase 2 (gate suite 7533, ruff clean) — `stress.rank_candidates` now excludes insane citizens (mood 5/6/7) the same way it excludes category 0, covering planner rules 1b/1c, §11 labor wants, and the forge toggle; `slab._first_without_labor` now skips insane citizens. Key finding: VG-49's "Raving with category 2" is a synthetic test fixture, not a live dwarf — both live insane dwarves are category 0, so planner exposure is latent, masked by the category-0 exclusion; the decisive live proof is the slab selector (MASON/DETAIL → Logem before, → None after). NOT DEPLOYED (daemon code — deploy on wake). brewable-units-reasons-kitchen-names merged `f4b2eb9` in Phase 2 (gate suite 7545, ruff clean) — brew reasons are stacks-led now (rule-2 brew, brew-short, trend-critical), Kitchen names carry in-stock units (stale-name bug fixed live: the exclusion row kept naming MUSHROOM_HELMET_PLUMP after all 12u were forbidden), and the live "8 brewable plants" citation is UNPROVABLE, not wrong (no S2 journal/snapshot copy on the VM; leading candidate the old units-first Stocks head line). Side finding: a brew yields 5 drink per UNIT in the consumed stack, not 5 per stack. NOT DEPLOYED (daemon code — deploy on wake). ghost-slab-chain-stone-zero merged `f53e153` in Phase 2 (gate suite 7564, ruff clean) — the other two `next_slab_step` call sites now dig for stone at stone 0 like rule 4a already did: planner 1d2 names the dig and the true gate blocker instead of the contradictory "fort is lost" text, and the assembler slab suggestion returns the concrete dig (or the held diagnosis with no site) instead of falling through to gather+brew for a dwarf who will not drink. Shared `stone_dig.dig_gate()` is the single definition of the stone-0 dig gates (able miner, pick in play) + the §5 plan. NOT DEPLOYED (daemon code — deploy on wake). insane-holder-counts merged `253ada4` in Phase 2 (gate suite 7589, ruff clean) — insane dwarves no longer count as holders: `stress.dig_allowed` skips insane miners (`dig_block_reason` names the mood), the planner's four `_holders` comprehensions (rule 1b, 1c, §11, forge) exclude them, `slab._has_labor` skips them. Gate reconciliation: the fix changed the ghost-slab-chain 1d2 legs (the sole citizen is insane, so the dig gate never passes in the genuine 1d2 shape) — the coordinator updated those 4 tests to pin the miner blocker (commit `c6b6913` on the rebased branch); behaviour is coherent (no slab:dig, 1d2 row and the §5 hold agree). NOT DEPLOYED (daemon code — deploy on wake). suggest-food-branch-slab-route merged `42ff7c8` in Phase 2 (gate suite 7595, ruff clean) — the food branch of `suggest()` now routes a breaking dying dwarf with food in stock to the slab step first, mirroring the drink branch (falls through only when the slab route returns None). Live leg on S1 129-07-03 proved the blocked route (gates fail live, fixed and baseline `suggest()` byte-identical); the routing leg itself has a stated live gap (no save presents dying-insane + food in stock + named ghost + dig gates passing) and is pinned offline only. NOT DEPLOYED (daemon code — deploy on wake). insane-stress-relief-has-labor merged `fcec097` in Phase 2 (gate suite 7608, ruff clean) — `stress_relief._has_labor` now skips insane citizens, so the COOK and construction-labor relief toggles fire on a sane dwarf instead of reading an insane holder as hands; live gap stated (no save presents the case), proved on composed live records. NOT DEPLOYED (daemon code — deploy on wake). insane-idle-holders merged `4bbe63f` in Phase 2 (gate suite 7621, ruff clean) — `idle._holders` now skips insane citizens, so the idle-hands want gate and the craft/meal `_need_route` gates no longer read an insane holder as hands; live `_holders` counts proved on the 129 fort (1 → 0), step divergence pinned on composed live records. NOT DEPLOYED (daemon code — deploy on wake). insane-dig-allowed merged `332fb26` in Phase 2 (gate suite 7623, ruff clean) — RE-VERIFIED / ALREADY-IMPLEMENTED, tests-only: the gap is real (an insane dwarf CAN be category >= 2 — Litast Aknûnònul went Melancholy at stress level 3291, category 3, via a failed strange mood, a stress-independent route; the old category-only gate read such a MINE holder as able, demonstrated live True on the composed record) and the fix is the already-merged `253ada4` (`dig_allowed` skips insane holders, `dig_block_reason` names the mood), re-verified live (composed Litast+MINE True → False, reason names Melancholy; sane-holder case still True/None). The track's own contribution is 2 live-grounded tests pinning the reachable values (the merged VG-49 level-50000/category-2 fixture is not a reachable state — level 50000 reads category 0 live). Correction to the record: VG-49's Raving/category-2 pair is a valid unit test of the exclusion logic but not a reachable game state. Nothing to deploy. The stress route does NOT open the window (5407 went Raving at ~99500, stayed category 0, died of thirst). Liaison-meeting interlude resolved via the programmatic dialogs route, no keystrokes. insane-suspended-job-probe-origins merged `e7626f3` in Phase 2 (gate suite 7629, ruff clean) — `probe_candidates` now requires an idle SANE holder, so a stuck job whose only idle holder is insane is no longer a probe candidate (live 57 → 0 on the 129 fort, every before-origin Logem); `diagnose_job`'s no-worker verdict was already right (VG-49 check) and was audited, not changed. NOT DEPLOYED (daemon code — deploy on wake). lp21-shared-helper merged `ef311ec` in Phase 2 (gate suite 7643, ruff clean) — one canonical insane check (`moods.is_insane`), seven copies deleted, behaviour proven unchanged live (`decide()` byte-identical on three forts); gate reconciled one stale VG-49 drift test in `test_idle.py` (commit `dbf165b`). NOT DEPLOYED (daemon code — deploy on wake). PHASE 2 IN EFFECT (parent order 2026-12-06 ~22:46 PT): development back on the VM; his desktop ASLEEP (suspended ~23:10 PT, SUSPEND not hibernate); live S2 + year-run-336 paused with it; NO live deploys until wake. NO tracks running — WOUND DOWN 2026-12-07 ~07:35 PT (see the Wind-down section below); development is local on Mikey's machine via Freebuff. Phase 2 (VM-side) is over. A runtime restart ~23:42 PT killed all VM processes (gate suite run interrupted, outcome unknown, re-run from scratch); track agents survived, worktrees/branches intact, scratch stacks rebuilt by the tracks. **SUPERSEDED 2026-12-07 ~16:56Z:** Year-run-336 was DRIVER DEAD at wind-down (run_end 04:44:37 UTC, tick_no 58, game tick 162794, "model failed 5 ticks in a row" under 0731 — 8192 tokens, no text; daemon 8790 + DF 5005 still up; resumable with --resume after wake). At wind-down: live S2 daemon 4173086 on code `6594e37` (chain-gap + ghost-slab + labor-token-guard + hal-decider-worker-timeout + insane-dwarf-labor NOT live yet; probe-guard fix `fc3b702` IS on the live code's ancestry — it landed Dec 3, before the `6594e37` deploy base — but its S2 live proof is still owed). Diary cutover still pending parent clearance; freepi-fallback-alias gate still blocked; crash count 24 verified, watch the first post-deploy DF death's stack hash in logs/df-crashes.jsonl).
- **CORRECTIONS 2026-12-07 ~16:56 UTC (S2 decider: see canonical block):** the 16-item queue is **DEPLOYED at handoff** (pull to `903cf09`, daemon 38421 and HEAD confirmed 16:53Z; process code not re-read); the "NOT DEPLOYED (deploy on wake)" labels in the line above are the wind-down record, not current status. The "fresh decisions 3500/3501" proof is **invalid**: 3500 at 15:38:04.523Z and 3501 at 15:38:05.230Z both predate `daemon_stopped` 15:38:05.247Z; the first decision after `daemon_started` 15:38:08.333Z is **3502** at 15:42:52.030Z. The pause never landed on that deploy (401), so there is no deploy `daemon_loop_resumed`; the 15:50:40/15:50:49 pause-resume is a separate later event. The pause 401 was a fish inline-`(cat …)` quoting artifact plus one wrong token file, not auth — details in the Deploy procedure. HAL's live decider state is in "S2 decider — canonical state" under Current state; this line is a pointer, not a second copy. Year-run-336 current reality is in Current state.
- Sources: git history (`git log --merges`, 295 merges, 1180 commits),
  the coordinator log (16,037 lines), the per-track briefs in
  `~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/`,
  and the gap register (`hidden_files/gap-register.md`, which lags
  the log — the log is the source of truth). Every entry below was
  checked against one of those sources; where a status is not
  recorded anywhere it says so instead of guessing.

## 2026-12-14 — branch `track/r2-16-remainder4` (justice flip/interrogation/guild, UNMERGED; coordinator gates)

justice_active flip SOLVED: opening z status screen with a
sheriff seated flips it same paused tick; no officer no flip;
nobles appointment alone no flip (reproduced x2, incl. after
VM restart). Built activate_justice + planner rule 7 +
daemon wiring. Guild SOLVED: mandate mode 2=Guild, expiry
crime mode 2 screen-labelled Violation of Job Order (mode
forced, natural generation unobserved). Interrogation live:
open tantrum case, justice screen i-list, captain
InterrogateSubject job, no counterintel for non-conspiracy;
built interrogate action (sheriff-only UNVERIFIED, captain
required in catalog). Export-violation mode still unmapped.
Live scratch :201/5101/8901, torn down rc=0 check rc=0.
Proof `proof/r2-16-remainder4/PROOF.md`. R2-16 stays OPEN:
export mode, natural guild mandate, sheriff-only
interrogation, literal Zokunthob crime.
## 2026-12-14 — branch `track/rr3-5-remainder4` (safety-net production/clothing/beds/industries/expansion/farm-scaling/depot, UNMERGED; coordinator gates)

RR3-5 last slice: rules 4/4c/4b/4d, section-5 stairwell
digging, P5 farm-scaling builds and trade depot ride the
safety net via shared helpers extracted verbatim from
decide() (13-state full-output parity vs origin/main
identical). Every family in the original safety-net audit
enumeration now rides the net; only forge held / farm
fallow log rows stay rule-tick. **RR3-5 closable** on that
enumeration (memorial slab 4a was never in it, not
claimed). Empty-model live scratch (:202/5102/8902,
brew-warn-base, disclosed staging, VM restart mid-leg2 and
rebuild): kitchen build, bed place + make_bed x3, wood
furnace build + charcoal, make_trousers x2, stairwell dig
x2 all executed rule/safety_net ok=1; farm scaling placed
plots #25/#30 (ok=0 construction timeout-read, stated).
Carpenter build suppressed live by the drink chain's
same-kind build (designed); depot plan never buildable on
this fort, weave/loom/smelter/forge/lye not reached live —
all pinned by 27 new tests + parity, stated in proof.
Suite 9507 passed / 2 skipped / 1999 subtests, ruff clean.
Teardown verified (daemon 7611/DF 4637/Xvfb 4560 down,
ports free). Proof `proof/rr3-5-remainder4/PROOF.md`.

## 2026-12-14 — branch `track/r2-1-single-run` (R2-1 single-run block+change-course, UNMERGED; coordinator gates)

Proof-only, no code change. One continuous model-driven
scratch run (:182/5082/8812, staging v4 disclosed,
qwen4-35b-a3b), 391170 -> 397558 (6388 ticks, 5.3 days,
57 decisions): model repeated `task:stock_drink`
(make_barrel step timeout) D37/D42/D46 -> severity-1
detection E191, episode closed, D52 recurrence ->
severity-2 E218 + `loop_blocked` E219 mid-run; snapshot
P1 LOOP warning; post-block model built carpenter
workshop #28, suspended eat job, enabled HERBALIST —
no stock_drink retry. R2-1 single-run remainder proven,
row closable on merge. Note: old `r2-1-base` save folder
was overwritten by attempt-5 end state (1051-01-03,
drink 0); pristine base is the dated
`brew-warn-base-01050-12-18` copy. Suite 9379 passed,
ruff clean. Proof proof/r2-1-single-run/PROOF.md.
Scratch torn down rc=0, check rc=0.

## 2026-12-14 — branch `track/rr3-5-remainder3` (safety-net animal/fishing/kitchen/mood/justice, UNMERGED; coordinator gates)

Animal routes 2b3, fertilizer 2b3b, fishing 2b4,
kitchen exclusions 2b1, strange mood 2f and justice 2g
moved into the safety net: decide() blocks extracted
verbatim into shared helpers (full-output parity vs
origin/main scripted over 7 staged states), net runs
them in decide() order (animal/fertilizer/fishing/
kitchen after the level chains, mood/justice after
trend/death/distress/hospital); animals/fishing
threaded from _decide_tick; held logs filtered,
mood/justice diagnosis logs journal (distress
precedent); same-route-step model suppression.
Empty-model live scratch :198/5098/8898 brew-warn-base:
animal training-zone id 6 + ANIMALTRAIN toggle id 25 +
assign_training id 53, fertilizer set_fertilize id 37,
fishery build id 47, justice jail-gap log id 38
(designate row deferred id 2, chain construction never
completed — designate offline-pinned), mood Masons
build id 48, kitchen seed-reserve exclusion id 52
(K1/K2/K3/K4 offline-pinned). Lua staging disclosed in
proof. Suite 9463 passed, ruff clean, teardown+check
rc=0. RR3-5 stays OPEN for
production/clothing/beds/industries, expansion/farm
scaling, trade depot. Proof
`proof/rr3-5-remainder3/PROOF.md`.
## 2026-12-14 — branch `track/hospital-zone-registration` (lua zone ACTIVITY_ZONE registration, UNMERGED; coordinator gates)

Root cause of the inert lua hospital zone: constructBuilding
registers a civzone in world.buildings.other by its initial
Home type; flipping type/zone_flags afterwards leaves it out
of ACTIVITY_ZONE, the vector zone logic iterates. Full struct
diffs UI vs lua (zone/bed/table/chest) identical apart from
position/age/cur_*; only ACTIVITY_ZONE membership differed.
Inserting the lua zone started supply hauling immediately.
Fix: act_zone.lua sets UI defaults (is_room + gather_flags
all kinds; hospital supplies_needed all true, timer 100) and
inserts into ACTIVITY_ZONE; buildings.lua emits
zone_registered; create_zone verification requires it.
Live scratch :194/5094 fresh r2212-zok: hospital #26
registered, meeting #27 registered + deconstruct
deregistered, bed/table/chest children, staffing + CMD
verified, fall patient recovered to bed, diagnosis
prescribed, dressing + immobilize completed, supply hauling
cur_cloth 56000/buckets 2/splints 1/crutches 3; Suture jobs
generate but fort has zero usable thread (all spider webs)
— thread/soap supply production remains, USE_CASES row 13
updated. Pre-fix zones in a fort stay inert (now visible via
zone_registered; no repair route). Suite 9451 passed, ruff
clean. Proof: proof/hospital-zone-registration/PROOF.md.
Scratch torn down rc=0, check rc=0.

## 2026-12-14 — branch `track/rr4-9-repeat-memory` (RR4-9 cross-turn repetition, UNMERGED; coordinator gates)

Root cause of thr-ade's 53%-failure-by-repetition: M1 driver
outcome feedback was single-turn (cleared on render) and the
observation byte-identical turns 2-4 with no decision history,
so by the repeat turn nothing named the earlier failure; the
live planner already had LoopDetector + history, the driver had
neither. Fix in scripts/m1_driver.py: run-long failure memory
(signature = action + canonical kwargs, count dropped) rendered
every prompt, unchanged re-proposals within 3 turns dropped
before execution (action_dropped_repeat, noted in outcomes),
success clears, guidance-off D strips both. Live scratch
:182/5082/8882, same brew-warn-base + qwen4-35b-a3b 1-day M1:
12 executed 8 ok / 4 failed (33% vs 53%), zero executed repeats,
turn-4 task:farm re-proposal dropped live (prompt memory alone
did not stop the proposal; suppression stopped the execution).
Suite 9379 passed, ruff clean. Pre-push self-review done: one
finding fixed (malformed last_turn sort guard), no other issues.
Proof: proof/rr4-9/PROOF.md. Scratch torn down rc=0, check rc=0.

## 2026-12-14 — branch `track/relief-meal-value-gate` (EatGoodMeal value gate, UNMERGED; coordinator gates)

Relief cooking no longer re-orders meals that cannot satisfy
EatGoodMeal (>20☼/unit or preferred). stocks.lua reads
good-meal units and each cookable stack's superior-quality
predicted meal value (clean base best 17, cheese 24, elephant
meat 29); stress_relief.meal_value_gate silences the whole
relief route when a good meal already exists or nothing can
plausibly cross, and caps orders to valuable stacks.
Production kitchen build no longer suppressed in the
unsatisfiable case; idle lines name the gate. Live scratch
:195/5095 VALUE-GATE-OK: cheap-only 4 slices zero relief
steps; elephant meat staged (disclosed) reopened the route,
orders x2/x2 capped, no order while a good meal was in stock,
cohort focus −60000 → +397/+400/+397. Honest residuals: cook
still picks the stack (cheap first live; good meal came from
a quality roll), preferred ingredients unread, cheap stock
crossing only on exceptional rolls is no longer chased.
LP-26/VG-49 stay OPEN. Proof
proof/relief-meal-value-gate/PROOF.md; scratch torn down
verified rc=0.

## 2026-12-14 — branch `track/register-refresh-4` (gap register re-audit vs 6a44113, UNMERGED; coordinator gates)

All 27 OPEN/IN PROGRESS/DEFERRED rows re-audited. Flips to
CLOSED with in-row proof: RR3-1, R2-21, R2-31, THR-D, THR-E,
VG-12; THR-A split out of THR-E's row as its own CLOSED row
(bar-3 remainder RR4-8). New rows RR4-5 (reachability
remainder), RR4-6 (diary pet-death owner), RR4-8, RR4-9
(cross-turn repetition), RR4-10 (per-task wait budgets);
RR4-5/6 reuse unused proposal numbers, original text never
recorded. Counts 189 rows = 163 CLOSED / 16 OPEN / 2 IN
PROGRESS / 8 DEFERRED. Queue survival-first in
proof/register-refresh4/PROOF.md (RR3-5 first, LP-26/VG-49
second). Cited-hash check: 53 hashes in non-CLOSED rows, all
ancestors of main except 85c4783 (R2-21 refresh3 note, not an
object in this repo, flagged in-row). Docs-only; no scratch
stack started. Suite 9359 passed/3 skipped exact AGENTS
invocation, ruff clean, pre-push self-review done, no
findings.

## 2026-12-14 — branch `track/rr3-5-remainder2` (safety-net extremis band, UNMERGED; coordinator gates)

Rules 1d2 last-dwarf-insane, 1e0 imminent-break guard,
1d no-able-worker, 1e2 construction boundary and 1e3
game-suspended construction moved into the safety net:
decide() blocks extracted verbatim into shared helpers
(full-output parity vs origin/main scripted over 8
staged states), net runs them in decide() order after
threat, before the level chains; diagnosis logs journal
on model ticks (distress precedent, 1e3 rate-limited by
tick()'s logged set); ghost/slab/logged/reachable
threaded to the net. Empty-model live scratch
:197/5097/8897 brew-warn-base: 1e2 suspend executed
id 5 tick 372321 (+ resume id 11), 1e3 resume executed
id 21 tick 374474 (blocked log offline-pinned —
reachable site produces the resume), 1e0 guard log
id 24 tick 376372, 1d brew executed id 37 tick 378233
at drink 0 all-category-0 (death re-key), 1d2 log
id 51 tick 389351 sole Berserk citizen. Lua staging
disclosed in proof. Suite 9428 passed, ruff clean,
teardown+check rc=0. RR3-5 stays OPEN for
animal/fishing/kitchen, mood, justice,
production/clothing/beds/industries, expansion/farm
scaling, trade depot. Proof
`proof/rr3-5-remainder2/PROOF.md`.

## 2026-12-14 — branch `track/rr3-5-remainder` (safety-net trend/death/distress/hospital, UNMERGED; coordinator gates)

Trend 2b2 (+ trend-warn barrel top-up), death-diagnosis
2d, distress 2c and hospital 2e moved into the safety
net: decide() blocks extracted verbatim into shared
helpers, net runs them after the level chains at
decide() priorities, held logs filtered except the
rate-limited distress log, deaths/refuted/hospital/
distress threaded to the net, family-level model
suppression for trend/death variants, gather gate,
hospital zone/staffing suppression. Empty-model live
scratch :196/5096/8896 brew-warn-base: distress log id 1
tick 372321, hospital zone executed id 17 tick 390609
(zone deconstructed staging disclosed; staffing held —
no DIAGNOSE candidate in fort), thirst-death brew
executed id 22 tick 392544 at drink 32 (above warn),
trend-warn barrel top-up id 24 + trend-critical brew
id 26 tick 394285 at drink 45. Seeded death/trend
samples disclosed in proof. Suite 9385 passed, ruff
clean, teardown+check rc=0. RR3-5 stays OPEN for
1d2/1d/1e2/1e3, animal/fishing/kitchen, mood, justice,
production/clothing/beds/industries, expansion/farm
scaling, trade depot. Proof
`proof/rr3-5-remainder/PROOF.md`.

## 2026-12-14 — branch `track/mood-meal-siege` (meal satisfaction + siege use case, UNMERGED; coordinator gates)

Meal leg completed live scratch :194/5094: decide() with the
real nobles probe appointed manager 5407, kitchen built,
PrepareMeal order #0 validated (job 89, worker 5412), cohort
EatGoodMeal focus -60000 -> +394/+395/+394 after eating a
>20/unit meal; cheap 12/unit biscuits eaten earlier did NOT
satisfy (value gate, wiki >20 or preferred). Crimes 0,
category-1 held, mean stress +51 over ~12.6k ticks — trend
bar still not met, USE_CASES row 3 stays Partial. Fix:
ensure_manager_office no-ops ok below population 20 (probe_
nobles carries living-citizen count; office validation starts
at pop 20 — before, it queued a chair, waited 600 ticks and
failed on every fresh fort while orders validated anyway).
Siege leg: 3 real invader units, far detection (73 tiles),
Shelter burrow+alert executed, 7/7 inside, near tier (7
tiles, teleport disclosed — staged units have no army
controller and do not approach), stand-down executed,
survivors 7/7. Natural army invasion event UNVERIFIED.
LP-26/VG-49 stay OPEN. Proof proof/mood-meal-siege/PROOF.md;
scratch torn down verified rc=0.

## 2026-12-14 — branch `track/hospital-chain` (hospital chain + diary pet-death owner, UNMERGED; coordinator gates)

Diary pet-death owner naming PROVED live end-to-end
(proof/hospital-chain): units.lua livestock carries owner
(animal's Pet slot), poller resolves owner_name from the
previous snapshot, day_events pet_deaths (not wildlife),
diary prompt names "<owner>'s pet", validator rejects a
wrong owner, found-dead announcement deduped. Hospital
chain PARTIAL: health_flags triage (syndrome wounds are
not patients), zone site surface fallback, Civzone
furniture-overlap exemption, Bed/Table/Chest furnishing
in-zone, unskilled staffing fallback, CMD appointment,
and recovery+diagnosis at a UI-designated zone all
live-proved; a lua-created hospital zone is inert even
with is_room=true (UI parity), so treatment completion
(suture/supply hauling) is UNVERIFIED and USE_CASES
row 13 says so. Remainders: lua zone registration,
traction-bench make spec, soap production, furniture
item auto-production, CMD planner step, probe_depot
Civzone overlap. Scratch torn down verified.

## 2026-12-14 — branch `track/r2-21-milk-completion` (R2-21 milk-completion + guard reachability + pet direction, UNMERGED; coordinator gates)

Milk-completion closed live: direct MakeCheese job
disproved (bare jobs vanished, milk untouched — the
exploration conversion was the manager order
dispatching), planner orders MakeCheese whenever milk is
known in stock at any food level (MAKE_CHEESE labor
beside it, pending order/job gates); live milk 2 -> 0,
cheese_units 0 -> 2, buckets freed. No butter job in
0.47.05. json.lua pet direction fixed generally:
relationship_ids slots hold UNIT ids (spouse slot 10124
rendered histfig "Avuz" instead of Uvash Berkat; owners
rendered no pet; work dog rendered a bogus pet) — slots
resolve as units, citizen pets reverse-scan, animal
renders pet_owner, probe_unit relations for animals too,
pet multi-valued in dwarves. Guard-post reachability:
chain #25 never drew a haul (same dog chained on #22 in
~20 s; #25 has one non-building floor neighbour, #22
four) — probe_animals reachable = >=2 stand tiles
walking to a citizen, planner/summary skip
known-unreachable; live planner posted on #22, chained.
Proof proof/r2-21-milk-completion/PROOF.md; scratch
:191/5091 torn down rc=0 (first stack killed by runtime
restart mid-guard-leg, guard re-ran rc=0). R2-21
closable on gate (milk was the last named remainder).
Follow-up: diary pet-death owner naming.

## 2026-12-14 — branch `track/r2-21-animal-history` (R2-21 per-animal history + work-animal/restraint, UNMERGED; coordinator gates)

Owner-slot direction root-caused and fixed: an animal's
OWN relationship_ids.Pet holds the owner id (cat 10206
Pet=10205, owner slot -1); the harness reverse-scanned,
so every owner read nil and pet refusals never fired
(remainder2 caged the pet cat). Fixed probe_animals/
probe_unit/act_animal. New actions assign_restraint/
unassign_restraint (Chain assigned pointer; pasture
cleared first; jail/occupied/owned/caged refused;
unassign clears ONLY assigned — clearing chained too
orphans the animal, hit live and re-proved) and
assign_work_animal (trained only, Pet slot + histfig
pet_owner link, irreversible, planner never proposes).
Planner guard-post rule posts a trained unowned animal
on an empty non-jail restraint (P3, reversible).
Per-animal history: Store animal_history daily samples
in _derive_animals, GET /v1/animals/history (list +
samples/derived events); live event diff pasture 6->none,
restraint none->25 (dog 10297, ticks 424240356 ->
424311201). GET /v1/animals now returns all sections.
Catalog cap 51,000 -> 51,800 (measured full 51,734 /
live 50,916; 17,267 accountant tokens < 18,000 budget).
Proof proof/r2-21-animal-history/PROOF.md; scratch
:190/5090/8890 torn down rc=0 (first stack killed by VM
restart, verified DOWN). R2-21 stays OPEN
(milk-completion). Follow-ups: json.lua pet relation
direction, diary pet-death owner naming, guard-post
restraint reachability (chain #25 boxed in never drew a
haul job in ~60k ticks).

## 2026-12-14 — branch `track/vg49-lp26-claim-mood` (VG-49/LP-26 claim leg + mood-spiral recovery, UNMERGED; coordinator gates)

Claim leg PROVEN live scratch :192/5092 (staged category-0
HERBALIST pair disclosed): idle-hands read 0 holders, toggled
able 5408, decide() stripped breaking pair to COOK only, able
5408 claimed waiting GatherPlants job 88. Relief-side holder
copies fixed: stress_relief/slab _has_labor exclude category-0
(able candidate preferred, sole-citizen fallback kept).
Root-cause correction: the relief track's claim-leg DF death
was dismiss_current with no allowlist guard dismissing
viewscreen_dwarfmodest itself on dwarfmode/Default (DF died on
next unpause), NOT memory pressure; guard landed (refuses
non-dismissable, no Lua, audit refused=true). Overlapping
workshop-site claims fixed in planner._first_free_site
(footprint overlap; live-found kitchen site-not-free; shared
test fixtures' mutually-overlapping sites corrected).
Mood-spiral recovery PARTIAL: category-1 cohort (band probed
25000-49750) craft/socialize focus reset -60000 to positive,
category held 1, kitchen built + PrepareMeal order placed
(unvalidated in proof, meal focus unmet), but mean stress
level rose +312 over ~26k ticks and the unrecovered
category-0 pair produced 4 tantrum crimes and a death
(Zulban suffocated). USE_CASES row 3 updated, not closed.
LP-26/VG-49 stay OPEN (PrayOrMeditate no route; category-0/
sole-citizen recovery unproven). Suite 9357 passed, 2 skipped,
ruff clean, scratch torn down verified rc=0.
Proof: proof/vg49-lp26-claim-mood/PROOF.md.

## 2026-12-14 — branch `track/r2-21-yield-unverified` (R2-21 yield + UNVERIFIED audit, UNMERGED; coordinator gates)

Yield-stack MEASURED live scratch :187/5087 (gen2
1051-03-01): two 3x3 poor-soil RYE plots, fertilized 3/3
first-harvest stacks 1,4,3,4,2,3,1 (mean 2.57/tile) vs
control 0/3 stacks 2,2,2,1,1,1 (mean 1.50) — fertilizing
roughly doubled per-tile yield at skill 2-3. Spawn
condition root-caused across 3 runs: FertilizeField hauls
only when a crop is set for the incoming season before the
boundary (no crop set = 0/3 across a boundary, potash in
stock; post-boundary crop set also spawns nothing).
UNVERIFIED audit: seed caps closed live (d_init 200/3000),
sheep grazer closed (3363 live raw, table row added),
pregnancy closed (pregnancy_timer readable), kitchen
permissions closed, red-crop narrowed (no named flag in
live FarmPlot struct), /v1/farm + new-animal briefing
audited unbuilt; remaining marks honest in
proof/r2-21-yield/PROOF.md. R2-21 stays OPEN
(milk-completion, per-animal history, work-animal/
restraint). Docs+proof only, scratch torn down rc=0.

## 2026-12-14 — branch `track/rr4-7-catalog-budget` (RR4-7 catalog cap growth guard, UNMERGED; coordinator gates merge/deploy)

Catalog cap had been raised 51,400 -> 52,800 -> 55,200 ->
57,100 with no tie to snapshot token cost. Measured:
live catalog 56,152 chars = 18,717 accountant tokens
(62% of the 30,000 snapshot target) / 14,038 wire;
system + catalog + target-size snapshot = 50,352
accountant tokens vs the 60,000 warning threshold.
Guard general, in decision_llm: CATALOG_BUDGET_TOKENS =
60% of TARGET_TOKENS (18,000; the cap itself must fit it,
so a cap raise past the budget fails the test),
PROMPT_BUDGET_TOKENS = WARNING_TOKENS for system +
catalog + snapshot, prompt_budget_report() measures by
part (accountant + wire), ModelDecider.decide and
GET /v1/decider/prompt refuse catalog_over_budget loud
(same as catalog_incomplete) and the prompt route carries
prompt_budget on every served prompt. Safe trims, compact
rendering only (full /v1/catalog truthful): harness
wait-bound timeout/*_timeout params (all 57 actions),
required:false / default:null, ensure_ascii=False.
Full 56,975 -> 50,427 / live 56,152 -> 49,609 chars
(16,536 accountant, 55.1% of target), nothing omitted;
cap lowered 57,100 -> 51,000. Live scratch :188/5088
(recorded HTTP 8818, no daemon) brew-warn-base Zokunthob
tick 373492 paused: snapshot 9,375 chars / 3,125
accountant tokens, prompt total 21,296 accountant /
15,971 wire within both budgets; padded-catalog leg
refused catalog_over_budget before any provider call.
proof/rr4-7-catalog-budget/PROOF.md; teardown + check
rc=0 (DF 4118, Xvfb 4099 gone, ports free). Honest
limit: accountant/wire counts are the harness's own
estimators, not a provider tokenizer; the 60% share is a
stated policy bound, re-derivable only by changing the
guard with its reason, never by moving the cap alone.

## 2026-12-14 — branch `track/r2-31-r2-32` (R2-31 observations + R2-32 step-11 remainder, UNMERGED; coordinator gates)

R2-31 CLOSABLE: R10 design pass done (docs/DIARY.md) and built.
Story beats (game-originated, edge-triggered, named actor or
fort-level consequence) now reach the diary feed: typed bus
beats (strange_mood, caravan/departed, invasion, crime,
punishment, mandate/expiring, flood) via day_events.story_beats
rendered "Noted: ..."; journal beats (liaison_meeting,
flood_detected/cleared, world_announcement) join the daily
summary observations beside distress. Root causes fixed:
read_day_events had no branch for typed beats; flood journal
rows carried absolute ticks and liaison rows none, so the
diary day filter could never place them (now year-local tick
+ year). Beat-only day lifts the quiet-day cap. Live scratch
:186/5086/8866 (gen2 1051-03-01): forced Secretive mood on
Rakust Alnistun -> poller bus strange_mood evt-16 tick 67924
-> feed story_beats + prompt Noted line; world_announcement
beat ("withdraws from society...") in observations beside
distress in the same feed. proof/r2-31-r2-32/PROOF.md,
scratch torn down rc=0.

R2-32 remainder: use-case enumeration written
(docs/USE_CASES.md, 14 cases with detection/read/route/
verify/proof; forgotten beast, mood-spiral recovery, hospital
chain, natural siege honestly UNVERIFIED) and the dfkit
See/Target/Act/Verify scorecard scored in docs/EVALUATION.md
(no axis 0-1; hospital/knowledge Act = 2 frontier). Meeting
read live on scratch: real focus dwarfmode/Default, depot
False, leader True -> describe_liaison_meeting honest
no-meeting; agreement presentation from the real planner tick
(elf caravan, cloth/wood requests, warnings, options,
recommendation drop_warned_items) and snapshot trade line
read clean. Honest limit: no liaison was present on this
fort/season, so a live in-meeting read is still unproven;
row stays OPEN for that + the UNVERIFIED use cases.

## 2026-12-14 — branch `track/r2-21-irrigation` (R2-21 irrigation remainder, UNMERGED; coordinator gates merge/deploy)

Irrigation built generally and live-proved; R2-21 stays OPEN
(yield-stack, milk-completion, remaining UNVERIFIED marks,
per-animal history, work-animal/restraint). Live facts first:
pond zone on the floor cancels FillPond "Inappropriate
building" (must sit over open space above the target);
without a water_source zone over real water FillPond is
never claimed (4500 ticks; claimed ~200 ticks after the zone
existed — and create_zone could not place one on water);
a 3x3 pond zone muddied only 6/9 tiles in ~27000 ticks
(pours land at the dwarf's edge); mud IS readable as
material spatter mat_type 12 amount (25-unit dustings),
closing FARMING_PLAN 7.3. Landed: probe_irrigation.lua +
act_irrigation.lua, actions.irrigate (preconditions refused
unwritten with named fixes, soil skipped, idempotent,
one tile at a time, pond zone always removed verified,
3/7 flood abort in rect/ring, success = mud read back on
every stone tile), create_zone water_source/pond site rules
+ is_pond, probe_site mud_tiles, daemon underground farm
summary + ready-rank, planner/safety-net/outcome-escalation
irrigate-before-build on dry stone, outcome enabling,
catalog + cap 57,100 (full 56,975/live 56,152). Live scratch
:184/5084/8864 fresh Zokunthob copy: dig stairs/rooms,
refusals (no open above, no water source, pond on floor),
water_source #14, irrigate 8/8 stone muddy (15 FillPond,
max 1/7, zones gone), HTTP irrigate idempotent + catalog,
plot #23 built on mud (mud_tiles 8, dark, poor_soil false),
plump helmet summer crop planted grow_counter 2. Flood/
timeout paths unit-pinned, not live-staged. Suite 9282 passed, 2 skipped, 13 deselected, 1973 subtests (exact AGENTS invocation);
ruff clean; teardown rc=0/check rc=0 (daemon 7648, DF 7466,
Xvfb 845 gone, ports free). Pre-push self-review done:
probe payload strict-validated, zone removal restricted to
pit_pond, malformed-input table pinned, no stale mud prose
left in FARMING/FARMING_PLAN; one noted minor: pit_pond/
water_source site probe needs a ring, so a zone flush to
the map edge now refuses named instead of placing.

## 2026-12-14 — branch `track/thr-ade-throughput` (THR-A/D/E, UNMERGED; coordinator gates merge/deploy)

Root cause of all three rows staying open was observability,
not behaviour: batch/per-action verification and the rendered
Work queue were never journaled. Fixed generally: planner
journals one `verification` event per action tick (collects,
collect_ms, batch/per_action verdicts, failed_not_verified);
daemon journals `workqueue_render` per snapshot (pending,
oldest age, per-domain; None=null). Stale driver cap-2 prose
fixed to 6. Live scratch :176/5076/8876 brew-warn-base, torn
down rc=0/check rc=0: THR-A batch 3 actions 1 collect
(35072 ms) all pass, interfering pair per-action, failed-first
frees slot + survivors batch (bar-3 postcondition-fail half
unit-pinned only, no natural staging); THR-E deferred age
0->1520 rendered + summary agree; THR-D cap-6 M1 day
(qwen4-35b-a3b, $0.0071): turns 5/5/4/4, 15 executed 7 ok,
5426 prompt tokens/action (cap-2 counterfactual >=10173),
1.38/min wall (not better than cap-2 baseline; collect/task
waits dominate), 53% failure by cross-turn repetition, 0
drops. Verdicts: THR-A/E/D closable on merge/deploy with the
stated remainders (proof/thr-ade/PROOF.md). Suite 9243 passed,
2 skipped, 13 deselected, 1973 subtests; ruff clean.
Pre-push self-review done, no issues (malformed verdict/queue
rows pinned; ui/log/pause correctly uncounted; workqueue row
bounded per snapshot).

## 2026-12-14 — branch `track/game-tick-waits` (game-tick-bounded task waits, UNMERGED; coordinator gates merge/deploy)

R2-1 cadence collapse fixed generally; row stays IN
PROGRESS (single-run block+change still owed). Every
`_wait_for_paused` wait is bounded by game ticks first
(wall timeout x 5; 120 s task wait = 600 ticks, half a
day) with the wall timeout as safety cap — slow fort:
wall binds first, unchanged. Explicit tick_budget
overrides; None opts out (workshop construction keeps
its 38,000-tick budget). Reason strings name both
bounds. Advance window ends on tick target alone
(planner_interval no longer a minimum unpaused window;
poll default 0.5 s). Live scratch :184/5084/8814
(Zokunthob 1050-11-24, 17 citizens, ~100 ticks/s):
before advance interval10/target100 = 1,017 ticks,
brew-shape wait 4,194 ticks/45 s wall, cook-shape
832/54 s; after advance 116 ticks/1.4 s, brew wait
tick-budget fired 628 ticks/7.0 s, cook wait 727/54.2 s,
legitimate cook ok inside budget (416 ticks before,
112 after), rule-decider cadence run 1,217 ticks /
3 decision ticks + 4th in progress = 2.96/day.
Suite 9224 passed, ruff clean. Proof
`proof/game-tick-waits/PROOF.md`; scratch torn down
rc=0, check rc=0. Watch post-deploy: brew/cook
timeouts at 600 ticks for jobs completing in
600-2800 ticks — per-task budgets are the follow-up
if loop blocks rise. Register R2-1 remainder refined.

## 2026-12-14 — branch `track/r2-6-r2-35-benchmark` (R2-6/R2-35 benchmark, UNMERGED; coordinator gates merge/deploy)

First scored multi-day benchmark beyond 1-day smoke: scripted
season-tier anchor baseline, S0 pristine, 84d, window 600
(recorded in log; model tiers keep 150), v1 87.5 valid,
7->16 citizens, wealth 5418->11068, drink 38->19, food
32->2, competence 0 (33 repeated task:cook failures, no
kitchen — assembler suggests cook without kitchen build).
R2-6 stays IN PROGRESS (two-year headline + S1-S5 matrix
owed), R2-35 stays OPEN (model multi-day/siege-through
owed; scripted baseline is not a model benchmark).
Blockers fixed generally: scratch-targeted eval no longer
hijacks live fort via supervisor reload (verify-only anchor
on scratch, live pair only for supervisor; reload-request
path + store/events state-dir derivation + model attribution
+ worktree venv + baselines --tier/--window + driver
--state-dir quicksave passthrough); driver fresh snapshot
per tick (cached peek froze under paused loop, run could
never end); scripted parse of explicit build/stockpile/farm
suggestions (could never start S0 before). Suite 9233
passed exact AGENTS invocation, ruff clean. Proof:
`proof/r2-6-r2-35-benchmark/PROOF.md`. Scratch :183/5083/
8813 torn down verified DOWN (check rc=0). VM replacement
mid-track killed all stacks incl. live supervisor inactive
— not touched by this track.

## 2026-12-14 — branch `track/rr4-3-r2-28-synthesis-capture` (R2-28 model synthesis + capture breadth, UNMERGED; coordinator gates merge/deploy)

Model-written synthesis + production capture breadth built +
live-proved; R2-28 stays OPEN (remainder: acted-where-no-
suggestion / idle-tick capture, routes with no direct
stock/building count). Reflection synthesis: one validated
model call per run under llm decider (config
reflection_model_synthesis, default on; rule/external never
call a provider), strict shape/bounds/by_event-kind
validation, counts/deviations carried from the deterministic
record, any model failure falls back deterministic with
model_error named. Outcome tracker gains verification-only
production routes (beds/coffins/cages/slabs/charcoal/
furniture/buckets/blocks/mechanisms/chains/parts/nest
boxes/ash/potash/lye/cloth/garments/weapons/bars/
millstones/querns/wood/workshop builds) judged on direct
stock/building counts, deliberately no ladder/ban-drop;
capture tags coffins/slabs/cages/charcoal to their
briefings. Hot-journal root fix: reflection journal read is
rw-connection (mode=ro refused crash-left hot journal).
Live VM scratch :98/5001/8770, external decider: build_still
suggestion, task:make_bed deviation x2, production:beds
bed_items 0->1 and 1->2 distinct verdicts,
dev-task-make-bed-cd5a88c6d7 promoted (Erushtathtat
rr43-clean, abs ticks 50501323-50511028), tick
101323->111236; real model synthesis llm:qwen4-35b-a3b over
live lessons + raising-transport fallback named. Suite 9223
passed (2 skipped, 13 deselected, exact AGENTS invocation),
ruff clean. Proof:
`proof/rr4-3-r2-28-synthesis-capture/PROOF.md`. Scratch
torn down verified DOWN (teardown+check rc 0); main fort
untouched (5000/8766 listening).

## 2026-12-14 — branch `track/rr4-4-stock-reachability` (general stock reachability, UNMERGED; coordinator gates merge/deploy)

RR4-4: reachable stock generalised beyond textiles
(RR3-1 limit). Probe per-type over stocks usable
population: wood, stone (BOULDER+ROUGH+BLOCKS) with
blocks/boulder/rough-gem subsets, loose corpses, loose
garments by slot; container/holder spot resolution.
Every decision consumer reads reachable when known:
planner summary/seal/supply reasons, materials/
affordances, suspended-job, clothing on-hand, burial
need, industries chains/gem floor/ore cap, moods,
trading, traps/diagnose, daemon chop-box + probe cache
key/zero-shortcut/failure-unknown, snapshot/observe
gloss naming stranded (incl. gems/corpses/garments).
Postcondition/diary/history keep headline. Live scratch
(:184/5084, torn down rc=0, check rc=0): baseline wood
40/38 reachable; +5 wood/5 boulder/3 rough/4 blocks/
3 pants cavern-staged → headlines rose, reachable did
not, planner/materials/industries/mood/clothing all
excluded stranded; make_barrel consumed reachable wood
(headline 45→43, reachable 38→36, stranded 7 untouched);
corpse fort need 1 → cavern need 0 stranded named →
fort need 1. Suite 9213 passed (rebased b47d036), ruff clean. Proof:
`proof/rr4-4-stock-reachability/PROOF.md`. Limits:
per-material reach capped at aggregate only;
drink/food/bars etc still headline-only. Register
RR4-4 added CLOSED (pending merge/deploy).

## 2026-12-14 — branch `track/rr4-2-metal-cage` (metal-cage production route, UNMERGED; coordinator gates merge/deploy)

Metal-cage production CLOSED (R2-16 remainder). Jail cage
must be metal but make_cage only made wooden; now
make_metal_cage (MakeCage 120, BLACKSMITH, named-metal
manager order, 3 bars + 1 fuel at forge, bare order refused
steering wooden to queue_job), industries bar pick
(cheapest-common metal), planner rule 5 forges when jail
short + forge/bars/fuel/manager ready (held piece named
otherwise; MakeCage labor/materials workshop-determined in
suspended_job). Live VM scratch :183/5083/8813 fresh clean
fort: planner emitted MakeCage IRON on live collect, order
validated after ensure_manager_office, iron cage #1451
forged (iron 8->5, fuel 4->3), Cage #10 built +
designate_jail True/True/True, jail_inventory 1/1/0,
mandate criminal 5407 jailed chain=10 serving
10080->9272. Suite 9193 passed, ruff clean. Proof
`proof/rr4-2-metal-cage/PROOF.md`; scratch torn down rc=0,
check rc=0, main untouched. Register updated same change.
R2-16 stays OPEN: justice_active flip, interrogation,
guild/export modes, literal Zokunthob crime.

## 2026-12-14 — branch `track/fort-watch-lineage-anchor` (stale anchor fixed generally, UNMERGED; coordinator merges + deploys)

SURVIVAL: live fort-watch/df-main/install/prune anchors all
pinned retired gen2-region7-00332-01-15 while pointer
lineage is gen2-region6-* (pointer
gen2-region6-01050-0-01052-11-06) — a crash restore would
find no backup. Fix: anchor DERIVED from pointer lineage
(save_pointer.derive_lineage_anchor; unique on-disk base
matching backup stem, ambiguity refuses, explicit --save
still pins for scratch/operator). Units/install/prune carry
no save pin; fort_watch re-derives every poll; missing
pointer refuses naming install-supervisor.sh --save
(bootstrap). Scratch proof on real region6 save copies:
old anchor newest backup None, install-supervisor scratch
pre-flight derives region6 + installed units pin-free,
fort_watch status derives base + finds 11-06 backup,
staged crash restore via derived anchor restores base from
10-20 backup (sha256 match, aside kept, pointer
repointed), pruner derives. No DF load leg (restore
mechanics unchanged; disclosed in proof). Suite
suite 9188 passed, ruff clean, no scratch stack started,
scratch copies removed, live units untouched.
DEPLOY OWED: merge, then reinstall supervisor / restart
fort-watch + df-main so live units drop the pin — until
then the live watcher still anchors on region7.
Proof: `proof/fort-watch-lineage-anchor/PROOF.md` +
`rig.py`/`rig-log.txt`. Register ANCHOR-1.

## 2026-12-14 — branch `track/vg12-backoff-fall` (VG-12 pointer-folder variant fixed + scratch live proof, UNMERGED; coordinator gates merge/deploy)

VG-12 closable pending coordinator gate. The 2026-11-30 fix
(2c93a9c) keyed backoff suppression on the base folder still
being the restored copy; the live-save pointer (2026-12-11)
reopened the blind spot: quicksave moves the pointer to a
dated backup, the supervisor loads that folder, its fall
leaves the base restored copy untouched — invisible inside
the 1800s backoff, and after it the restart-only retry
rewound to the older base restore instead of evaluating the
fresh fall. Fix: fresh-crash evidence (death evidence +
loaded/pointer folder dat_only/missing) computed before
Branch A and wins over suppression and retry at any age;
same-crash suppression/H7/N=3 unchanged. Live scratch rig
:98/5001, two real falls, restore+failed restart into
backoff, pointer move, fall 2 at 84s into backoff: old code
detect_crash None on that exact state, new code detected
now (H7 escalation journaled, pending cleared). dat_only
shape staged by rename after each real fall (scratch
load-save leaves world.sav; live signature is dat_only) and
systemd injected — both disclosed in proof. Suite 9165
passed, ruff clean, teardown+check rc=0, main untouched.
Proof: `proof/vg12-backoff-fall/PROOF.md` + `rig.py`/`rig-log.txt`.
SIDE FINDING for coordinator: live urist-fort-watch unit
still pins --save gen2-region7-00332-01-15, pointer lineage
is gen2-region6-*, no region7 folders in live save dir — a
live crash restore would find no backup in that lineage.
Not touched by this track.

## 2026-12-14 — branch `track/r2-1-m1-day` (R2-1 full M1 day attempt, UNMERGED; coordinator gates merge/deploy)

R2-1 remainder NOT closed. Five scratch attempts
(:182/5082/8812, brew-warn-base copy, decider llm, disclosed
forbid staging) ran full model-driven days; every time the
model changed course after a single failure (farm/cook) —
failure-memory surfacing + snapshot guidance prevent the
loop reaching the block, and wall-bounded task waits
(120 s cook/brew) at ~100 t/s collapse a 1200-tick day to
2-6 decision ticks. Root cause found + fixed: detector
keyed on full kwargs, so model count jitter (cook x3 then
x2 scratch; live cook/brew x3-x6) split one loop into
sub-threshold keys — failed attempts now drop `count` from
the loop key (succeeding keep it; 5 tests grounded in
live/scratch values, suite in proof). Fix not live-verified
by a firing block. Block mechanism itself already
live-proven (live journal loop_blocked farm/gather/craft).
Proof: `proof/r2-1-m1-day/PROOF.md`; scratch torn down
rc=0, check rc=0. Register R2-1 stays IN PROGRESS;
remainder refined in proof (multi-day run, combined-evidence
call, or game-tick-bounded task waits as own track).

## 2026-12-13 — branch `track/rr3-11-barrel-refill` (RR3-11 live leg + parallel barrel refill, UNMERGED; coordinator gates merge/deploy)

RR3-11: live leg verified — standing barrel floor
(c0f5f08) fires post-deploy (decisions 1009-1184,
drink 422-798u, brews executing, none blocked), but
refill is one bench serial (~1 barrel/2000 ticks,
scratch jobs 1349-1351 with 3 holders; empties drain
to 0-2 behind x5-x7 batches). Fix: top-up splits
across every Carpenters (per-shop goal keys), want
capped at wood - queued (scratch decision 1
guaranteed-failure queue), standing step builds a
second carpenter on deep deficit (want >= 4, 8+
citizens, verified site) + CARPENTER staffing toggle,
idle-hands maps the barrel queue to CARPENTER.
Scratch :181/5081 live proof: second carpenter #27
built, planner split 2+2 (jobs 1621-1624), both
benches claimed simultaneously (ticks 397421/398938),
empties 4 -> 10 floor met. Suite 9177 passed (rebased on 47e39d4), ruff
clean. Proof: `proof/rr3-11-barrel-refill/PROOF.md`;
scratch torn down rc=0, check rc=0. Register RR3-11
CLOSED (pending merge/deploy; post-deploy live check
owed for the second-carpenter build + split queue).

## 2026-12-13 — branch `track/rr4-1-ages` (RR4-1 deferred ages + loop memory survive daemon restart, UNMERGED; coordinator gates merge/deploy)

RR4-1: deferred ages rebuilt at Planner construction from the
journal's still-open deferred episodes (latest-batch rows,
first-seen = abs_tick − journalled age_ticks; closed episodes
never resurrect), rewind-guarded before decide() on the first
live tick with a durable `deferred_age_cleared` event.
`loop_block_history` (newest-1000) and `craft_futility_history`
(oldest-200 — fresh engagements past 200 marker rows were
invisible) now return the newest window PLUS still-open
openers, the outcome_history RR3-10 shape. Live scratch
:176/5076/8876, real daemon + external decider, seeded
deferral history disclosed (craft age 26544 live shape,
aged-cage 15000): daemon1 executed starved craft (job 1438),
aged-cage re-deferred at age 15000; daemon1 SIGKILLed, daemon2
executed aged-cage ahead of fresh P1 (job 1449) and refused
the loop-blocked barrel as blocked. Suite 9148 passed, 2
failures proven pre-existing/environmental (catalog pin fails
identically on clean origin/main; dfh pid test passes
isolated), ruff clean. Proof: `proof/rr4-1-ages/PROOF.md`;
scratch torn down rc=0, check rc=0. Register RR4-1 row added
CLOSED (pending merge/deploy).

## 2026-12-13 — branch `track/lp26-vg49-relief` (LP-26/VG-49 relief lever, UNMERGED; coordinator gates merge/deploy)

LP-26/VG-49 stay OPEN. Landed: holder counting excludes
category-0 holders everywhere it decides hands (idle-hands
+ planner `_able_holder` PLANT/labor-want/MINE/§11/forge;
category 1 counts, unreadable fails closed) and rule 1h2
labor strip (`idle.labor_strip_step`, safety net, guard
boost): a sane breaking dwarf's non-relief labors toggled
off one per tick — instant, needs nothing from him, the
relief lever executable on a non-working dwarf. Relief
labors exempt. Temple/prayer route live-refuted on
scratch (~110k ticks, zero Prayer activities, all-in
variant killed scratch DF; do not hand-build locations);
needs carry `deity_id`, civzones carry location fields,
intervention line honest. Live proof :180/5080 (staged
category-0 pair, disclosed): idle-hands read 0 HERBALIST
holders and toggled able dwarf; decide() stripped 6
labors via act(), read back COOK only. Claim leg cut by
scratch DF death under memory pressure — stated limit.
Proof: `proof/lp26-vg49-relief/PROOF.md`. Remainder:
PrayOrMeditate route, able-dwarf halves.

## 2026-12-13 — branch `track/thr-b-live-obs` (THR-B live observation + RR3-6/7/9 flips, UNMERGED; coordinator gates merge)

THR-B CLOSED: merged-main (`c9656ef`, incl. `47b719c`)
scratch observation — needs:craft at live age 26544 executed
ahead of two fresh P1 production rows with threat P1 shelter
alert first (MakeCrafts job 1438 + alert idx 2 verified);
age 3215 leg still defers. Live journal read-only: starved
rows only pre-fix (ids 971/1019), none since — ages reset on
restart, stated limit. RR3-6/9 CLOSED on seal-hardening
(`b259ada`) + seal-limits (`acc4c7c`) merged proof (straggler
wall/admission 7/7, real migrant wave 11/11 re-walled;
admission >25-tile limit deliberate); RR3-7 CLOSED merged
(`c9656ef`). Proof: `proof/thr-b-live-obs/PROOF.md`.
Register flipped in gap-register.md same change.

## 2026-12-13 — branch `track/seal-limits` (seal-hardening remainder limits, UNMERGED; coordinator gates merge/deploy)

Destroyer flag now comes from the caste raw
(`caste.misc.buildingdestroyer`, carried on hostile
records by units.lua/units_lite.lua): forgotten beasts,
demons, titans and night creatures flag like trolls; race
list is fallback only. Shelter rule fires on a lone
destroyer at any distance (count tiers never fired for
one FB). Shelter door rebuild falls back to a stone door
at the mason (`make_stone_door`, ConstructDoor 69) when
carpenter/wood is gone. Live scratch (:174/5074, torn
down rc=0, check rc=0): lone FB shelters, lone goblin
does not; FB 20 tiles out + straggler out → destroyer-tier
wall built, FB held out, 7/7 alive; door+carpenter
destroyed → stone door made at mason, granite door placed
in doorway. Proof: `proof/seal-limits/PROOF.md`. Limits:
admission still needs hostiles >25 tiles (deliberate);
rebuild waits if both workshops/materials gone.

## 2026-12-13 — branch `track/r2-16-dungeon` (R2-16 dungeon positive, UNMERGED; coordinator gates merge/deploy)

Dungeon positive CLOSED. Root cause: designate_jail set
only is_room; a jail cell also needs flags.justice (no
reserved-count field in ui/viewscreen_justicest, parents/
children 0/0 jailed — both candidates closed). Second
cause: wooden cage ineligible even with both bits; cage
must be metal, rope chain eligible. designate_jail now
sets+verifies both bits, buildings emits justice/is_metal,
jail_inventory counts designated eligible cells only
(ineligible list, planner never re-designates wooden
cage), postcondition both bits. Live VM scratch
:174/5074/8864 fresh clean fort, idle sheriff: A rope
Chain #9 jailed serving 6707->5797; C ash cage both bits
downgraded; E iron cage #8 jailed (CageLargeCreature
escort) serving 10080->9359; API fresh Chain #10
designated via fixed action, jailed serving 6720->6222
(ChainAnimal escort), jail_inventory designated 3/free
1/missing 0. Suite 9116 passed, ruff clean. Proof
`proof/r2-16-dungeon/PROOF.md`; scratch torn down rc=0,
check rc=0, main untouched. R2-16 stays OPEN:
justice_active flip, interrogation, guild/export modes,
metal-cage production route, literal Zokunthob crime.

## 2026-12-13 — branch `track/r2-21-remainder3` (R2-21 seed-reserve/milk/lye, UNMERGED; coordinator gates merge/deploy)

Seed reserve + milk completion + lye potash route built +
live-proved (proof/r2-21-remainder3/PROOF.md); R2-21 stays
OPEN (remainder: irrigation, yield-stack measurement,
remaining UNVERIFIED marks, per-animal history,
work-animal/restraint assignment; soap making itself not
wired). Seed: reserve = plot tiles + 5 bank per grown
crop; K-seed P2 cook ban at/below reserve (live: RYE
seeds 10 vs reserve 14, ban set, K3 clear held off);
kitchen.lua now emits non-brewable cook bans too. Milk:
known-zero buckets make a bucket first; no known MILK
holder enables MILK beside the queue (lite collect has
no labors field — unknown reads as no holder; live
milk_units 0->1, CREATURE:YAK:MILK). Lye: make_lye
JOB_SPEC 188 (per-item ASH token), planner rule 6
un-dormanted; direct MakePotashFromLye queue_job
DISPROVED live (all shapes cancelled/vanished) — planner
orders it via manager (lye 2->1, potash 0->1, one lye
kept for soap); resolve_material grounds index -1 in a
live item (LYE 11/-1 vs item 11/0); fertilizer counting
ignores suspended jobs; stocks lye_units/milk_units.
Catalog 55,090/54,267 cap 55,200 unchanged. Suite 9133 passed, 2 skipped, 13 deselected
(exact AGENTS invocation), ruff clean. Scratch :173/5073 torn down
verified (teardown+check rc=0); main fort untouched.

## 2026-12-13 — branch `track/r2-28-capture` (R2-28 capture/synthesis/briefing, UNMERGED; coordinator gates merge/deploy)

Automatic candidate capture + deterministic synthesis +
briefing fold-in built + live-proved; R2-28 stays OPEN
(remainder: model-written synthesis, capture beyond
outcome-verified food/drink routes, acted-where-no-suggestion
/ idle-tick capture). Planner journals fort/save_dir/abs_tick
on suggestion_offered; capture.py mints a candidate from a
worked deviation (verbatim params/reason, refusals named,
same verdict = one success, watermark-scoped so dropped
candidates stay dropped), second distinct verdict promotes;
reflection writes synthesis (headline/lines/by_event) and
returns capture report; promoted skills + deviation lessons
+ synthesis lines fold into attention briefings (2/2/2 per
kind, candidates never). Live VM scratch :98/5001/8770,
external decider: build_still suggestion, task:gather
deviation x4, eat_now 32->35 and 35->37 distinct verdicts,
dev-task-gather-808be97d7f promoted (Erushtathtat
r228c-clean, abs ticks 50501323-50510155), synthesis run 5,
staged low-food (18 items forbidden, disclosed) snapshot +
attention briefing carried Verified skill/Lesson/Synthesis
lines, tick 101323->113707. Suite 9090 passed (2 skipped, 13 deselected), ruff clean.
Proof: `proof/r2-28-capture/PROOF.md`. Scratch torn down
verified DOWN (teardown+check rc 0; daemon SIGKILL after
SIGTERM grace); main fort untouched (5000/8766 listening).

## 2026-12-13 — branch `track/r2-21-remainder2` (R2-21 training/cage/taming/clutch, UNMERGED; coordinator gates merge/deploy)

Training, cage assignment/taming, clutch forbidding
landed. Probe carries trainable_war/hunting (no generic
TRAINABLE caste flag live), profession, caged/cage,
training assignment, training zones, built cages, wild
caged, eggs_forbidden. assign_training war/hunting/tame/
none writes ui.equipment.training_assignments; planner
war-trains surplus adults (breeding female kept),
pastures or zones first (unpastured dog sat untrained
live), enables ANIMALTRAIN only when a candidate/wild
animal waits. Live: dogs 10300 TRAINED_WAR, 10301
TRAINED_HUNTER; cat 10206 caged in #23 then released;
10-egg clutch in nest box #24 forbidden through 180s
window, collected after unforbid; wild wolf 10312
(capture state staged, disclosed) tamed level 9 -> 0
after meat supplied by slaughtering a surplus cat (no
meat in fort was the stall). War/hunting dogs excluded
from slaughter candidates. Catalog cap 55,200 (full
55,042 / live 54,219). Proof proof/r2-21-remainder2/
PROOF.md; scratch :172/5072 torn down rc=0, check rc=0. Suite 9106 passed, ruff clean. R2-21 stays
OPEN: irrigation, seed-reserve, lye route, yield-stack
measurement, milk-completion, remaining UNVERIFIED
marks, per-animal history, work-animal/restraint
assignment.

## 2026-12-14 — branch `track/r2-21-remainder` (R2-21 eggs/shear/gelding/fertilizer, UNMERGED; coordinator gates merge/deploy)

Restart track (first agent errored on runtime restart;
uncommitted work + leg-A logs audited, rebased onto
1209e7a, fertilizer leg finished live after a second VM
restart wiped the scratch state). Eggs: nest boxes in
probe_animals/summary/guidance, make_nest_box (MakeTool
218 TOOL/'nest box') + build_furniture NestBox
(subtype-aware precondition), planner make/place route.
Live shear: planner queues shear_creature for shear-ready
animals (thread 3474 -> 3479, sheep 10167). Gelding:
mark_gelding + geld_animal (231); planner queues only
already-marked; yak 10235 gelded live, female/citizen
refusals live. Fertilizer: set_fertilize +
make_potash_from_ash (191, ASH-token BAR) + planner 2b3b
+ construct_blocks_wood; live chain dig -> furnace/ashery
-> ash 2 -> potash 2 -> flag set -> potash 2 -> 0,
current_fertilization 2/3 across the season boundary
(FertilizeField spawns seasonally, not on flag set).
Hen staged via create-unit (no female poultry on any
save; disclosed in proof). Catalog cap 52,800 (full
52,694 / live 51,871). Proof proof/r2-21-remainder/
PROOF.md; scratch :170/5070 torn down rc=0, check rc=0.
R2-21 stays OPEN: training, cage assignment/taming,
clutch forbidding, irrigation, seed-reserve, lye route,
yield-stack measurement, milk-completion, remaining
UNVERIFIED marks.

## 2026-12-13 — branch `track/r2-16-remainder` (R2-16 jail designation, UNMERGED; coordinator gates merge/deploy)

Restart track (previous agent died on runtime restart; its
uncommitted work audited and reused, its central claim
corrected). Landed: `actions.designate_jail` (is_room + 3x3
Interior extents on Chain/Cage, buildings re-read verified;
non-restraint refused), `buildings.lua` is_room/room_desc
emission, `jail_inventory` designated-cell counting
(inside_dungeon = designated, None on old collect),
planner rule 5 designates an undesignated restraint directly,
catalog/briefings/postcondition/typed-ids wiring, catalog cap
51,400. Live VM scratch :171/5071/8861: Cage #8 + Chain #9
designated and re-proved after undesignating, jail_inventory
designated 2 / missing 0, room_desc empty live (fixture
pinned). DUNGEON POSITIVE STILL FAILS: every staged prison
sentence downgraded to a beating across ten variants
(is_room extents 1/3, allbits ActivityZone, guard squad +
officer labors off, CaptiveRoom, DungeonCell, owner=captain,
plain undesignated, officer forced to captain — captain never
punishes; sheriff is the officer, officer -1 when sheriff is
criminal). Designation presumed necessary, not proven
sufficient; missing piece unidentified (candidates in proof).
R2-16 stays OPEN: dungeon positive, justice_active flip,
interrogation, guild/export modes, literal Zokunthob crime.
Suite 9055 passed + 1 flaky dfh zombie-pid failure (passes isolated), ruff clean. Proof: `proof/r2-16-remainder/PROOF.md`. Scratch torn down
verified DOWN (teardown+check rc 0, ports 5071/8861 free);
main fort untouched.

## 2026-12-13 — branch `track/r2-28-remainder` (R2-28 deviation detection, UNMERGED; coordinator gates merge/deploy)

Automatic deviation detection built + live-proved; R2-28 stays
OPEN (remainder: automatic candidate capture from a detected
deviation, model-written synthesis, folding pre-fetched
skills/lessons into attention briefings). Planner journals
`suggestion_offered` (suggestion + extracted job) before every
model-decider tick; `deviation.detect` joins model rows to it
(followed/deviated/worked/failed/pending + §8.2 rates; worked
only on outcome-verified metric rise, first-verdict route
attribution, hashed task goal_key bridged via
outcome_expected); reflection distils `deviation_worked`
lessons (reason verbatim + parsed metric evidence, no candidate
minted — journal has no fort identity/absolute tick) and
GET /v1/reflection carries deviation counts. Live VM scratch
:98/5001/8770, external decider: suggestion build_still,
deviated task:gather x2 ok, eat_now 32->33 verified, lesson
count 2, tick 101323->108312. Two live finds fixed + pinned
(earliest-mention job extraction; hashed goal_key bridge).
Suite 9048 passed (2 skipped, 13 deselected), ruff clean. Proof:
`proof/r2-28-remainder/PROOF.md`. Scratch torn down verified
DOWN (teardown+check rc 0); main Zokunthob untouched
(5000/8766 still listening).

## 2026-12-13 — branch `track/thr-b-aged-promotion` (THR-B bar 2 aged promotion, UNMERGED; coordinator gates merge/deploy)

Root cause: aging saturates at effective P1 in one planner
tick, so the R2-5 static tiebreak let each tick's fresh P1
production beat an aged P4 forever in the one non-survival
slot (live needs:craft ages 3215→13712→26544). Fix:
`_decision_sort_key` tiers — survival first (existing order),
then starved non-survival rows (deferred ≥10,000 game ticks,
oldest first), then the R2-5 order. Budgets/journal shape
unchanged. Live scratch (:163/5063, brew-warn-base, torn down
rc=0, check rc=0): age 3215 craft deferred behind fresh P1;
age 13712 craft executed ahead of fresh P1 with threat P1
shelter alert first (MakeCrafts job 1438, alert idx 2
verified in game). Age seeded to live-journal values
(disclosed); merge/sort/budgets/act/journal production path.
Proof: `proof/thr-b-aged-promotion/PROOF.md`. THR-B bar 2
closed on scratch; post-deploy live observation owed to
coordinator deploy verification.
## 2026-12-13 — branch `track/thread-reachability` (RR3-1 usable textile = reachable, UNMERGED; coordinator gates merge/deploy)

Probe generalised: THREAD+CLOTH over the stocks usable
population (IN_PLAY, not forbidden/container-forbidden/
trader-held — the old probe counted raw items.all), anchored
on loom else clothier/building/citizen so reach is known
before a loom stands. Every consumer now reads reachable
stock when known: clothing weaveable/makeable + bottleneck,
planner loom/clothier builds + labor wants, materials
preconditions (weave/garment), affordances, attention
empty-stock, hospital, mood demands, trading cloth floor,
suspended-job diagnosis, industries adamantine cap,
snapshot/observe gloss naming unreachable separately.
Live scratch (:167/5063, torn down rc=0, check rc=0):
1182 cavern webs 0 reachable → weave blocked everywhere;
+15 staged reachable → weave decision, live weave cloth
5→6 reachable 15→14; staged forbidden → reachable 0;
+3 cavern cloth → cloth 9 (6 reachable, 3 unreachable).
Proof: `proof/thread-reachability/PROOF.md`. Limit: other
cavern stock (wood/stone/gems) still headline-only; probe
mechanism is per-type general, wiring is textile-only.

## 2026-12-13 — branch `track/seal-hardening` (RR3-6/7/9 straggler/destroyer/migrant seal, UNMERGED; coordinator gates merge/deploy)

Wall-seal no longer waits for every citizen: hostiles ≤8
tiles from the doorway with ≥1 inside, or a building
destroyer ≤25 tiles with ≥half inside, walls whoever is in.
Admission: alert up, citizen outside within 12 tiles,
hostiles >25 away → remove wall + unlock, re-wall once all
inside (stragglers and mid-siege migrants). Destroyer race
list completed (level 1 + 2). Destroyed shelter door is
rebuilt in the doorway derived from the room, not the moved
dig site. Live scratch (:161/5061, torn down rc=0, check
rc=0): troll smashed locked wooden door, route rebuilt it;
destroyer-tier wall with straggler out; admission + re-wall;
real 4-dwarf migrant wave admitted 11/11 and re-sealed;
troll held by constructed wall 4×1500 ticks, entered=[];
stand-down removed wall. Proof: `proof/seal-hardening/PROOF.md`.
Limits: no admission while hostiles ≤25 from doorway;
FB/demon/werebeast destroyers unflagged by race.

## 2026-12-13 — branch `track/cheap-closures` (RR3-10 outcome window fix; THR-B bars 3+5 and LP-14 boundary checked live, UNMERGED; coordinator gates merge/deploy)

RR3-10: `Journal.outcome_history` returns the newest 1000
outcome rows PLUS every still-open ban/pending opener row
however old (`outcome.open_state_row_ids`, sharing the
rebuild parse; ≤2 extra rows/route) — a still-open ban can
no longer age out of the window and vanish on restart.
Journal-fixture proof (live S2 detail shapes, ban+pending
under 1500 filler verdicts, fresh-Planner restart leg) +
live-journal copy rebuilds identically. THR-B bar 3 closed
live (both P1-threat ticks executed threat first) and bar 5
(deferred ages 3215→13712→26544); bar 2 (aged row promoted
into execution) remains — THR-B stays OPEN on that alone.
LP-14 CLOSED: live 1050→1051 boundary check, trends/
unit_history/deaths rows both sides, sampler continuous,
no clear. No scratch stack started (read-only live DB +
journal fixture). Proof at `proof/cheap-closures/PROOF.md`.
## 2026-12-13 — branch `track/food-buffer-verify` (sustained food-buffer verification, register queue #2, proof-only, UNMERGED; coordinator gates merge)

Verdict: buffer SUSTAINS. Scratch copy of live pointer save
`gen2-region6-01050-0-01051-12-12` (tick 383295, 19 cit,
eat_now 19 = warn), rule decider, 101,635 ticks to 484930
(20 cit, eat_now 34 = 1.7x warn, cookable 18). Series:
19→26→22→18→16→25→48→34; min 16 (critical 5), below warn
2/8 censuses, recovered unaided via warn cook+gather
(executed 3+3); rotten 0 at every census, dead 0,
hunger_max ≤40098 (<50k line). Advance raised to
12000/planner tick after 2 ticks (planner collect
202–306 s; 10-day cadence, conservative vs live 1-day,
disclosed). VM restart killed first stack; rebuilt from
same save, baseline identical. `expansion:farm` deferred
7/7 (not needed; gather+existing plot carried it) — first
place to look if buffer ever binds. Drink 433→350, no brew
needed. No code change. Suite/ruff in
proof/food-buffer-verify/SELF-REVIEW.md; scratch torn down
verified (daemon 17536/DF 2173/Xvfb 2142 gone, ports
5060/8850 + :160 free, check rc=0). Proof at
`proof/food-buffer-verify/PROOF.md`.

## 2026-12-13 — branch `track/safety-net-drink` (drink/food chains + survival labors in safety net, RR3-5 head, UNMERGED; coordinator gates merge/deploy)

Rules 2/2b (brew/cook/gather/barrels/Still critical P1 +
warn P2), 1b labors (HERBALIST/BREWER/COOK/MILK/BUTCHER,
all wants on distinct dwarves in net; PLANT stays farm),
1c MINE, and 1e/1e4 eat/drink boundary extracted verbatim
into shared blocks riding the safety net on model ticks;
before this the escalation ladder was the only route (one
candidate/tick after 2 ignored ticks). 1b also fires at
warn lines (zero BREWER holders capped brew affordable at
0, warn chain stalled whole band). Model family suppression
+ ladder skips net-covered candidates (no double-fire);
gathers keep VG-35/backlog gates; held logs rule-tick only.
Live scratch empty-model proof (brew-warn-base staged drink
18/eat 12 warn, HERBALIST/BREWER/COOK stripped): toggles,
cook order, gather, brew all executed as safety_net rows,
drink 18→24 (dip 15), eat_now 12→27, zero escalation
events; budget contention behind shelter/farm P2s measured.
Suite/ruff in proof/safety-net-drink/SELF-REVIEW.md;
scratch torn down verified (daemon 50402/DF 50240/Xvfb
50226 gone, ports 5058/8848 + :158 free, check rc=0).
RR3-5 remainder (trend/death/kitchen/animal/fishing/
construction boundary/production/depot) stays open.
Proof at `proof/safety-net-drink/PROOF.md`.

## 2026-12-13 — branch `track/register-refresh3` (gap register refresh 3, UNMERGED; coordinator gates merge)

Register re-audited against main `dc1716a`: 168 rows
(139 CLOSED / 16 OPEN / 3 IN PROGRESS / 10 DEFERRED) to
179 rows (145 / 22 / 3 / 9). Flips with proof in-row:
R2-9 clean-machine CLOSED (`dc1716a`), LP-25 Store/bus
voiding CLOSED (`b751a32`, register had lagged the gate
merge), R3-P2-5 milestones DEFERRED to CLOSED (evidence-
gated detectors, farm/trade live-proved). 18 flips rejected
with remainders named (diary-gated R3-P1-4/LP-18/VG-39/
THR-D behind new gate row RR3-8 diary cutover pending
Mikey; R2-1 persistence fixed but full M1 day owed; R2-6
S0-S6 verified, headline suite owed; R2-21/R2-28 partials;
LP-26/VG-49; THR-E/B ages/promotion/threat-ordering).
New rows RR3-1..11 from recent PROOF limits: thread
reachability, drink:gather CLOSED, wood/stone CLOSED,
safety-net decide-only remainder, wall-seal stragglers,
building-destroyers, mid-siege migrants, outcome_history
1000 window, barrel chain binding live. Queue: barrel
throughput + net drink chain/labors, sustained food-buffer
verification, seal hardening. Proof:
`proof/register-refresh3/PROOF.md`. No scratch stack started.
Note: Dec 12-13 HANDOVER headings still read UNMERGED for
merged/deployed tracks — coordinator to flip on merge.

## 2026-12-13 — branch `track/barrel-throughput` (standing barrel supply, UNMERGED; coordinator gates merge/deploy)

Root cause (live journal): at drink 331u the brew-warn barrel
floor never fired (warn/critical/trend branches only; safety
net had wood/stone but no barrels), model brew batches x3/x5/x6
drained empties to 0 and brewing blocked (973/980/989) with
plants/wood/idle carpenter on hand. Fix: standing barrel
supply at needs P2 in decide() + safety net, gated on Still +
brewable plants + citizens + wood not known 0, floor one brew
batch per Still (5, cap 10) counting queued MakeBarrel jobs;
bed wood reserve = floor deficit. Live scratch proof
(brew-warn-base, drink 45 empty 0): top-up x10 executed
(decision 29), three brew cycles over ~20k ticks, drink
45 -> 103, empties never 0 after refill began, second top-up
executed (72); carpenter ~1 barrel/1450 ticks, pile claim
minor (1 empty in pile at census), wood refilled in parallel.
Suite/ruff in proof/barrel-throughput/SELF-REVIEW.md; scratch
torn down verified (daemon 43044/DF 38840/Xvfb 38826 gone,
ports 5057/8847 + :157 free, check rc=0). Proof at
`proof/barrel-throughput/PROOF.md`.
## 2026-12-13 — branch `track/outcome-classify-audit` (outcome classification audit, UNMERGED; coordinator gates merge/deploy)

Root cause (brew-warn proof, live): `outcome:drink:gather`
classified as FOOD gather (classify read only a "drink"
goal prefix) — expectation judged eat_now, brewable-only
yield false-failed and banned the food gather route while
drink gather was never verified/banned. Audit of every
catalog action/job/task/workshop kind/labor/manager
job_type/planner goal_key found the same shape in
outcome:drink:farm, outcome:drink:barrels carpenter build,
kitchen:buffer:gather, capitalised workshop kinds,
task:make_barrel/stock_drink, manager MakeBarrel,
slaughter/mark, still/kitchen builds, survival labor
enables; metric mismatches (carpenter build on
total_barrels, fishery/FISH labor on eat_now); planting
ban-dropped as a repeat (remedy excluded itself). Fix:
segment goal-need parsing, full classify coverage,
per-action honest metrics (infrastructure builds move
building counts, yield steps move stock; rebuild accepts
the route's metric set only), enabling steps
(planting/labor/mark) classify but never record or
ban-drop, completeness test enumerating catalog/planner
shapes vs classify with explicit allowlists (queue_job
cook and milk/pasture deliberately unclassified, reasons
pinned). Live scratch proof (brew-warn-base copy, drink
staged 23->18, seeded brew+barrels bans): ladder escalated
to gather, decision 9 outcome:drink:gather executed,
outcome_expected drink:gather brewable_units > 127,
outcome_verified 127 -> peak 148 at tick 367472. Suite
8955 passed (+1 test_dfh stale-pid flake, passes alone,
no diff file touched), ruff clean; scratch torn down
verified
(daemon 29354/DF 28696/Xvfb 28672 gone, ports 5053/8843 +
:151 free, check rc=0). Proof at
`proof/outcome-classify-audit/PROOF.md`.
## 2026-12-13 — branch `track/clean-machine-rehearsal2` (clean-machine rehearsal end to end, UNMERGED; coordinator gates merge/deploy)

Parked `track/clean-machine-rehearsal` (cac24b6 + prep
23b93b2/c5575ee) audited and cherry-picked onto main 1d114f1
(conflicts: embark launch-env refactor merged with the
DFHACK_PORT fix; install-supervisor hermetic tests already on
main). New gaps fixed generally: (1) documented first fort
required a full-history gen (~86 min) — README/SETUP quickstart
now uses `--preset "SMALL REGION 250Y"` and `generate_world`
ensures that preset block itself (moved from screen_seeds,
re-exported; other undefined presets still fail loud);
(2) xdotool required by embark but listed optional — now
required in SETUP apt list + README. Live proof from a clean
directory (`git archive HEAD`, no network clone per the earlier
security block; no .venv/DF tree/state, bundled tarballs,
sha256s match): venv+pip, DF install, Xvfb :141, embark --full
250Y rc=0 in 8m30s (-gen DF on RPC 5041 not 5000), fort
Mersethnish year 250, 7 citizens, drink 60, paused, quicksaved;
observe rc=0 tick 16801; daemon 8841 healthy, health/status/
snapshot OK, rule-decider decisions landing (5 made, 2 ok),
tick advanced to 19952. Teardown verified: stack.json
(:141/5041/8841, df 29116, daemon 29682, xvfb 28469) teardown
rc=0, check rc=0, ports/display free. Proof at
`proof/clean-machine-rehearsal/PROOF.md`.

## 2026-12-13 — branch `track/stone-supply` (stone reserve chain, UNMERGED; coordinator gates merge/deploy)

Root cause (decisions 900/901 stone 0 blocking mason/smelter/
forge/wood furnace, model improvising dig): planner dug only
at stone exactly 0, expansion P5, decide()-only — safety net
carried no dig on model ticks; no reserve floor (mason/
kitchen/wood furnace/smelter/forge/slab/mechanisms/shelter
wall/craft relief drew to zero); no stone stockpile; nobody
ensured HAUL_STONE. Fix mirrors wood-supply:
`stone_supply.STONE_FLOOR=12`, below-floor needs-P2 dig
(`expansion:dig`)/MINE toggle/stone stockpile/HAUL_STONE in
rule 2a3 + safety net, held log naming any dig block, craft
relief burns only surplus and waits while the other material
is in its reserve band, model digs/stone piles derive P2.
Live-found dig-chain fixes: pile candidate boxes best-first
(third site was the occupied fort centre), deep column never
on building-occupied floor (FarmPlot #17), deep room box
centre-open-but-solid is dug not exhausted, fresh columns
prefer floor over undug stone and may column dug floor beside
the room box. Proof (scratch live-save copy, empty model
actions, safety-net rows): stone 0 -> 12 floor at tick 73139,
stone stockpile #22 created, wood furnace #25 and mason #28
built from reserve, dig resumed below floor after mason
build; mason job queue + pile census lost to a VM restart
(13:13 UTC) that wiped the recorded stack — teardown check
rc=0, stack DOWN. Suite 8924 passed, ruff clean. Proof at
`proof/stone-supply/PROOF.md`.

## 2026-12-13 — branch `track/suspended-job-churn` (ancient suspended-job janitor, UNMERGED; coordinator gates merge/deploy)

Root cause: GatherPlants #625/#847/#872 eat-suspended,
eat-resumed, never re-taken, auto-suppressed — but the
suppression registry is per-run, so each daemon restart
re-presented them as plain suspended and the model burned
decisions 880/885/886/888/890 clearing flags at ages
214k–276k ticks (deferred by the non-survival cap). Fix:
daemon janitor in `_diagnose_suspended_jobs` (paused, before
planner): orphan suspended job older than 9600 ticks (Store
age) resumed if viable holder + target, cancelled by
designation-clear if stale, quarantine-adopted into the
suppression registry if stale with no safe cancel (never
removeJob, VG-21). Planner-owned (VG-35), ConstructBuilding
(1e3), quarantined, worker-held, all-holders-blocked (VG-49)
never touched. Proof (scratch copy of live save, tick
142935, disclosed staging: seeded ages, #872 eat-owned,
HERBALIST strip): janitor resumed #847 age 217138 unaided,
#872 untouched; freed tile re-marked, fresh job #1824 worked
by 10123; then #872 cancelled age 217255, designation clear,
remainder quarantined inert. Suite 8899 passed, ruff clean;
scratch torn down verified (DF 44612/Xvfb 43735 gone, ports
5045/8835 + :143 free, check rc=0). Proof at
`proof/suspended-job-churn/PROOF.md`.
## 2026-12-13 — branch `track/safety-net-threat` (threat/seal steps in safety net, UNMERGED; coordinator gates merge/deploy)

Threat block lived in decide() only: on model ticks
(qwen4 primary) burrow/alert/lock/wall/stand-down and the
sealable-shelter route fired only if the model chose them
(daemon siege window = more frequent model ticks, not
deterministic steps; escalation candidates are food/drink
only; route P2 threat sat in the non-survival budget
behind aged craft relief). Measured on scratch collect:
main net threat [] vs decide burrow+alert. Fix: threat
block extracted verbatim into shared `_threat_decisions`;
net carries actionable half first in net order (seal
locks, burrow, alert, lock+wall, stand-down, route step;
logs/pause stay rule-tick), model copies suppress net
copies (lowering alert does not suppress raise), threat
P2 joins survival budget, escalation injects behind
threat steps, route work holds while alert up (live:
dig under alert never claimed). Proof (external decider,
empty model actions, staged 5 goblins ~95 tiles out on
scratch copy of live save): burrow+alert ok tick 142935,
18/18 inside by 145875; stand-down ok 147706; route
make/build door, retarget underground, reserve stockpile
unaided; second siege alert ok 152167, 18/18 inside room
153083, lock ok (wall placed, not constructed in 120s;
service restart killed stack before retry). Proof:
`proof/safety-net-threat/PROOF.md`; scratch stack DOWN
verified (check rc=0, ports 5046/8836 + display :144 free).

## 2026-12-13 — branch `track/stocks-forbidden-audit` (usable-stock definition, UNMERGED; coordinator gates merge/deploy)

Audit of every planner-trusted stock count on scratch copy
of the live save (tick 373492): only wood/blocks/well-parts/
brewable-plants excluded forbidden — drink 20u incl. 3u
forbidden (17u in_job with no referencing job, so in_job is
NOT a general exclusion), seeds 142 incl. 9 planted in farm
plot #17, barrels 41 incl. 29 forbidden, stone/bed/coffin/
cloth/metal/fuel/anvil/quern/garments/by_material all raw.
ANY_EDIBLE_RAW contains prepared meals (meal 10529):
edible_raw included it and eat_now added it again (102 for
99). Fix: one usable() in stocks.lua (not forbidden, not
rotten if perishable, not construction, not in a forbidden
container) feeds every headline, by_material, garments and
by_type usable_*; edible set filters FOOD; planner
items_by_type / item_count / clothing / cookable fallbacks
read usable with old-collect raw fallback. Live staged:
forbidden barrel (9u drink) drink 17→8, forbidden meal+cloth
food 230→227 cloth 5→0, 5 forbidden boulders+bed stone/bed
0 (old-count shape fires STONE_CRAFT craft-relief on phantom
stone). Gaps: thread headline still counts cavern webs
(weave gated on reachable probe); category_stacks raw by
design. Proof: `proof/stocks-forbidden-audit/PROOF.md`;
scratch stack DOWN verified (check rc=0, ports 5043/8833
free).
## 2026-12-13 — branch `track/safety-net-farm` (safety-net farm step + PLANT labor, UNMERGED; coordinator gates merge/deploy)

Residual from farm-planting closed: the farm rule lived in
decide() only (`farm_plan` never passed to the safety net),
so on model ticks no farm step fired deterministically —
live food 0 edible (decision 860), PLANT model-improvised
(859). Fix: farm block extracted verbatim into shared
`_farm_decisions`; net carries its P2 survival half (fallow
seeded crop set, urgent underground build) plus PLANT toggle
(want 1, 2 while critical; rule 1b ranking/goal key), model
copies suppress net copies, merge dedup covers
`build_farm_plot`. Order measured live on scratch: crop set
is ripen-windowed (growdur 300 = 25 days) — run 1 deferred
it 3 ticks behind wood/escalation and the season plan then
named no crop; farm now precedes wood in net order and crop
set precedes plot build. Proof (external decider, empty
model actions, disclosed staging: plot #5 fallowed, PLANT
stripped): net set_farm_crop RYE ok tick 67718, PLANT on
10201, planted 2 seeds grow_counter 19,5 by tick 71828.
Audit of remaining decide()-only survival areas in
`proof/safety-net-farm/PROOF.md`. Suite 8878 passed, ruff
clean; scratch stack torn down verified (PIDs
38115/38038/29587 gone, ports 5044/8834 + display :142 free).

## 2026-12-13 — branch `track/farm-planting` (farm planting never lands, UNMERGED; coordinator gates merge/deploy)

Four stacked defects, all measured live on scratch copy of the
live save (1051-02-19, plot #5 7 swamp + 2 glacier tiles):
(1) all-biomes gate in farm_plan + set_farm_crop — no crop grows
in GLACIER, so the plot was permanently biome-dead (34 failed
task:farm, 0 ever planted); DF plants per tile, RYE grew on all
9 tiles glacier included. (2) SURFACE_CANDIDATES excluded the
actual seed stock (RYE 29 / WHITE_MILLET 25 / QUINOA 21); daemon
now probes every seeded raw and the plan ranks unlisted crops
as variety. (3) Farm-task success guard waited for a plant
OBJECT; a planted crop is a SEEDS item in the plot with
grow_counter, so the guard could never pass — probe now reports
planted seeds and the guard counts those. (4) outcome.classify
did not map task:farm, so repeats never met a route ban. Proof:
harvest leg rye plant units 16 → 25; daemon leg task:farm ok,
RYE 9/9 tiles, plants_found 9. Residual: safety net carries no
farm step (underground build only via decide()/escalation).
Proof at `proof/farm-planting/PROOF.md`; scratch stack torn
down verified (check rc=0, ports 5041/8831 free).

## 2026-12-12 — branch `track/brew-warn-priority` (drink/brew warn priority + barrel supply, UNMERGED; coordinator gates merge/deploy)

Root causes measured on scratch copy of live save (tick
331246, 17 citizens, drink 224, empty barrels 8/31, brewable
9 fresh/13 rotten): staged warn (drink 18, 0 empty barrels)
old planner proposed NO brew and NO barrel step (warn brew P3
non-survival; no warn step for 0 barrels/0 plants/no Still;
barrels only at critical 0, x3 no queued guard; trend/K1/K4
P3; model make_barrel production P3; thirst-death only logged
the barrel block). Live during fix: food pile (max_barrels 9)
claims every new empty barrel — brews cancelled "Needs empty
food storage item" with empty barrel 10387 idle in pile #15,
so `empty_barrels` now means brew-available (not forbidden/
in_job/stockpile-resident); outcome escalation gathered with
23-48 brewable stacks in stock instead of making barrels, so
drink ladder is brew -> barrels -> gather -> farm (metric
total barrels; available-empties metric false-failed live).
Fix: warn chain P2 parallel (brew/gather/barrel top-up to
3-floor counting queued MAKE WOODEN BARREL jobs/Still build),
shared `_barrel_step` at warn/critical/trend/death/outcome,
K1/K4/trend-warn P2, model make_barrel needs P2. Live scratch
final code: drink 10 -> brew x2 P2 -> 19 -> barrel top-ups P2
-> brew x1 -> 28, held 28/27/26 above warn 20 to tick 364279.
Suite 8812 passed, ruff clean; scratch stack DOWN verified (check rc=0,
ports free; first stack wiped by VM restart, rebuilt).
Proof: `proof/brew-warn-priority/PROOF.md`. Gaps: survival
budget contention still defers chain steps some ticks; wood
supply not addressed (1u left at proof end);
`outcome:drink:gather` misclassifies as food gather.

## 2026-12-13 — branch `track/wood-supply` (wood reserve/felling/hauling, UNMERGED; coordinator gates merge/deploy)

Root cause measured on scratch copy of live save (tick
364643, 17 citizens, wood 1u, empty barrels 0, no wood pile,
1,392 trees z55): no planner rule ever emitted
`designate_chop` — wood only arrived when the model thought
of it, while craft relief (stone 0) and beds burned the last
log and barrel making stalled. Fix: `wood_supply.py` reserve
floor 10u; below it needs-P2 parallel steps (CUTWOOD toggle,
designate_chop on daemon tree-probed box via compact
`probe_trees.lua` field, standing wood stockpile, HAUL_WOOD
recovery) riding the safety net; craft relief/charcoal burn
only surplus above floor, beds draw only above the 3-log
barrel reserve; model chop/wood-pile derive needs P2;
forbidden logs no longer count as usable wood (stocks.lua).
Live scratch final code (staged usable wood 1u): chop x3
trees + wood pile #21 executed tick 368713, wood 9u then
40u, 9 logs hauled into pile, make_barrel + brew x2 executed
tick 373492. Suite 8863 passed, ruff clean; scratch DOWN
verified (teardown+check rc=0, ports 5033/8822 free).
Proof: `proof/wood-supply/PROOF.md`. Gap: stone_units has
the same forbidden-count shape, noted not fixed.

## 2026-12-13 — branch `track/shelter-sealing` (sealable shelter audit/completion, UNMERGED; coordinator gates merge/deploy)

Audit: live Zokunthob had no door/burrows/alert; journal decision
548 built the shelter door at a WALL tile (96,95,54) ok=0 because
the daemon deep branch assumed `shelter_stage="dug"` — doorway/room
never dug. Also: surface Shelter burrow read as complete (no bbox
probe), open doorway flank = walk-around, lock rule sealed empty
rooms (hostile-to-gatherer tier), 1200-tick cadence, and live on
scratch: **a forbidden door is not a seal** — citizens clear the
bit by touching it and a staged goblin at the landing followed one
into the room within 7 re-lock cycles; a hostile on the door tile
captures it. Fix: derived shelter stage/flank probe, burrow bbox +
`retarget_burrow`, `build_wall`/`remove_wall` (traffic-restrict +
unsuspend vs "Creature occupying site"), route walls flank, stocks
food + wood reserve, completion read from door+bbox; lock metric =
hostile-to-doorway + inside fraction (all-inside / ≤25 tiles +
≥half / ≤8 tiles), and with everyone inside the room tile beside
the door is WALLED (emitted even if door locked/captured);
stand-down lowers alert then removes wall; daemon siege window
150 ticks/5 s while unsealed; dead invaders no longer count as
hostiles (stand-down never fired). Live proof PASS on scratch
(staging disclosed): route completed unaided from deep+surface-
burrow shape, room stocked WOOD=1 BARREL=4, far gatherer in after
1069 ticks, wall+lock, 4 goblin invaders (one at landing) 4x1500
ticks entered=[] citizens 7/7, stand-down removed wall, citizens
left. Suite 8817 passed, 2 skipped, 13 deselected; ruff clean;
scratch DOWN teardown+check rc=0 (df 30377, xvfb 30363). Proof:
`proof/shelter-sealing/PROOF.md`.
## 2026-12-12 — branch `track/hunger-preemption` (hunger/thirst preemption of long jobs, UNMERGED; coordinator gates merge/deploy)

Root causes (live decisions 698/699: hunger ~39k mid-GatherPlants,
model-improvised suspends ok=0 "flag set but worker still on it"):
(1) `dfhack.job.removeWorker(job, cooldown)` only detaches a
WORKSHOP job's worker — second arg is a cooldown, returns false
for GatherPlants; every eat-suspend of a claimed gather job
failed (also 509-511, 544-546), earlier ok=1s were unclaimed
refs. Scratch-proven paused (Mestthos GatherPlants #89, hunger
staged 39041): removeWorker false, ref+current_job unchanged.
Fix in `act_job_suspend.lua`: try removeWorker, then unlink
UNIT_WORKER general_ref(s) + clear current_job; detail carries
`detach`/`worker_after`, Python verification unchanged.
(2) No thirst rule, and Drink does NOT preempt (scratch: thirst
26001→26935 across GatherPlants #101, Drink2 at boundary only,
drank to 162; idle drink line ~20000). New rule 1e4
`drink_boundary_actions` mirrors eat (suspend thirst ≥30000 with
drink in stock, re-suspend chain, resume all <5000; own resume
map, journal rebuild, prune).
(3) Ladder never took over in model mode: eat-suspend credited
the "food" family, so landed cook/gather (decisions 700/701)
reset its counter, and only the top supply candidate was
tracked. Boundary needs are now own families ("eat"/"thirst"),
tracked ahead of supply candidates, fired on the first
unaddressed tick (exact-target model suspend still holds).
Live scratch rule loop: eat arm suspends #100/#103 ok=1 detach
unlink, Eat hunger 40564→27, resumes #100/#103 ok=1; drink arm
suspend #106 ok=1, Drink2 thirst 31151→303 (VM wipe before its
resume; re-run on fresh scratch: suspend #90 ok=1, Drink2
30690→650, resume #90 ok=1). Suite 8774 passed, 2 skipped, 13 deselected, 1948 subtests; ruff clean;
scratch stacks DOWN verified (first wiped by VM restart,
second teardown+check rc=0, ports free). Proof:
`proof/hunger-preemption/PROOF.md`.
## 2026-12-12 — branch `track/food-buffer-rot` (food buffer / rotten stock, UNMERGED; coordinator gates merge/deploy)

Root cause measured: live fort had NO stockpile at all
(scratch probe of live save tick 267926: zero stockpiles,
eat-now 5, 12 rotten PLANT stacks/25u on the ground at gather
sites); the food-stockpile rule was expansion P5, proposed
6 times in 701 journal decisions, deferred every time by the
non-survival budget, and absent from model ticks. Three more
defects found live on scratch: site derivation fell through to
an unverified fixed-offset box when no free 5x5 exists (action
rejected it twice), `act_stockpile` left `max_barrels=0` (3x3
pile held 5 loose stacks, rotten brewable climbed 2→6), and
warn cook/gather was P3 cook-or-gather-exclusive (cook
deferred 4 of 5 ticks at eat-now 13–15/17 citizens). Fix:
buildings collect carries stockpile categories + max_barrels;
tri-state food-stockpile detection (unknown abstains); shared
needs-P2 storage step in decide() + safety net + model
priority derivation; verified 5x5→3x3 site fallback, box is
verified-or-None; food piles get barrels; warn cook/gather P2
in parallel, gather with meal in flight, cook cap x4;
snapshot suggestion names the missing pile. Live scratch
(rule decider, live-save copy): pile created by planner at
276205, recreated with barrels at 294864 (#15, categories
['food'], max_barrels 9); eat-now 5 → 20, food 55 → 71,
brewable 9 fresh/11 rotten → 21 fresh/4 rotten (old far-site
stacks, flat), drink 190, buffer held above threshold to tick
306828. Suite 8781 passed + 2 skipped (exact AGENTS
invocation), ruff clean; scratch stack DOWN verified (check
rc=0, ports free), DF tree removed. Proof:
`proof/food-buffer-rot/PROOF.md`. Gaps: warn brew still P3,
far rotten stacks never cleared, one pile only.

## 2026-12-12 — branch `track/gather-box-cost` (gather_box probe 21-90 s/tick, UNMERGED; coordinator gates merge/deploy)

Root cause measured on scratch Zokunthob copy (tick 361371,
3,449 shrubs z55): one `probe_plants.lua` call per candidate
level returning a JSON object per shrub — Lua-side JSON
encoding 19.0 CPU-s of a 40-78 s wall probe (z54 another 29 s),
classification uncached 0.78 CPU-s, tile reads 1.02, scan 0.04,
Python scoring 1.4-1.6 s; and the cross-tick cache keyed on the
jobbed set, missing every tick while gathering. Fix:
`probe_shrubs.lua` one scan for all levels returning a compact
field string (64,919 bytes for 5,465 shrubs vs 404 KB for z55
alone; species/block caches in Lua), field cache keyed on
levels/building-count/season with jobbed/centre/picked-out
applied fresh in Python, prefix-sum scoring (food-chain
edible+brewable semantics unchanged, live field symdiff 0 vs
old probe). Live scratch: derivation miss 4.3-7.4 s, hit
82-212 ms, jobbed-change hit 27 ms (was 21-90 s/tick); derived
box held 7 live edible + 12 brewable, designate spawned 21
jobs, +2,544 ticks edible_raw 7->27, food 13->64. Suite 8735
passed + 2 contention flakes passing isolated; ruff clean;
scratch stack DOWN verified (check rc=0, ports free), DF tree
removed. Proof: `proof/gather-box-cost/PROOF.md`.
## 2026-12-12 — branch `track/outcome-bans-restart` (outcome bans / failure memory across restarts, UNMERGED; coordinator gates merge/deploy)

Root cause: loop blocks already rebuilt from the journal
(LP-6), but outcome bans + pending expectations and the
LoopDetector's history/episodes were per-daemon-run — every
restart forgot every ban and re-ran the known-failing route
for another full window; recovery clears were not journaled
at all. Fix: `outcome.rebuild_outcome` replays `outcome_*`
journal rows at Planner construction (ban until verdict abs
tick + 2 windows; expiry is tick-derived, so downtime expiry
reads expired; a pending window elapsed wholly unobserved
drops unverifiable, never failed); `outcome_cleared`
journaled on recovery and on rewind prune (LP-25: a ban from
a rewound-away timeline is dropped + journaled, never
poisons the restored one); LoopDetector state snapshotted
atomically to `loop-detector-state.json` beside `journal.db`
after every observation, restored at construction, dropped
on a rewound clock (`loop_detector_reset`). Live scratch
proof (`proof/outcome-bans-restart/PROOF.md`): ban
established on the starving Zokunthob copy, scratch daemon
restarted twice with `outcome_failed_routes ['food:gather']`
rebuilt at startup, planner restart dropped the repeat,
expiry leg re-executed gather after ban_until, rewind leg
pruned the void ban + executed gather. Suite 8726 passed +
18 environmental failures (quota ENOSPC / sparse checkout)
rerun green; ruff clean; scratch stack torn down verified
(DF 37881, Xvfb 25054, ports free).

## 2026-12-12 — branch `track/fishery-route` (fishing food route, UNMERGED; coordinator gates merge/deploy)

The outcome ladder's fish route was a stub ("no fishery workshop
kind or fishing action in the harness"). Now built end to end:
probe_fishing.lua viability (revealed surface water by kind +
dry shore + local VERMIN_FISH population matching the kind —
the embark fort's murky pools are fishless, "nothing to catch
in the central swamps", and the probe says so with the missing
population named), planner rule 2b4 (next missing link: prepare
raw fish / build fishery / FISH + CLEAN_FISH labors; water
chain at food warn/critical, raw-fish cleaning at any level),
fishery workshop kind + prepare_raw_fish job (PrepareRawFish
106), outcome fish route + classify, daemon _derive_fishing
(food-low gated, 600 s cache), GET /v1/fishing wired. Live
proof on S2 embark scratch (pool + POND_TURTLE 2017): fishery
#1 built stage 3, raw 3→1, prepared 15→18, eat_now 45→48;
direct queue_job leg prepared 18→19, eat_now 49; route leg
200 viable / 400 bad query. Proof: `proof/fishery-route/PROOF.md`.
River/ocean kinds and cavern fishing not live-proved (no river
save; cavern explicitly not claimed). Suite 8718 passed,
2 skipped; ruff clean; scratch stack DOWN verified
## 2026-12-13 — branch `track/prune-scratch-bulk` (scratch prune reclaims the bulk, UNMERGED; coordinator gates merge/arming)

First prune_scratch dry-run reclaimed 0.28 GiB of 122 GB:
the 14-day whole-tree guard kept everything (every scratch
df/ tree's newest save <14d). Root cause sampled: bulk is
save folders inside copied df/ trees — 55 trees, 4,061 save
folders (~150 inherited dated backups each, 30-46 MB);
binaries hardlinked, state dirs ~100 KB. Fix: three grains
— save thinning inside unprotected/unoccupied df/ trees
(newest 3 saves + 3-day guard; current/protected/no-
world.sav never thinned), whole df/ trees at 7 days
(re-extractable), state/config dirs keep 14 days; all prior
guards preserved + checkpoints/ hard keep, delete-time
recheck recomputes the save plan, reclaim counts only
single-hardlink files, live DF tree resolved from git
common dir (worktree invocations had no live guard).
Real dry-run (no --delete): 22 trees + 1,850 save folders
= 96.13 GiB reclaimable (was 0.28). Synthetic --delete
proof: 16/16 guard checks, exactly 40.0 MiB reclaimed.
Suite 8705 passed + 6 environmental rerun green, ruff
clean. No scratch stack started. Arming --delete on the
real tree is coordinator-owned; note thinning covers the

## 2026-12-13 — branch `track/event-replay-contamination` (phantom deaths from watch-log replay, UNMERGED; coordinator gates merge/deploy)

Root cause: offset-lost/truncated drains replay the whole
shared watch log from byte 0 (M7 recovery); the poller
republished every historical record as a fresh bus event —
ring dedup (1000) cannot hold a tens-of-thousands burst and
LP-25 voiding only removes future-dated rows, so past-dated
phantom deaths (live: unit 10280 year-243 death republished
4x on 2026-12-12, read as current on Zokunthob; embark
decision 649 "three deaths") rendered in the snapshot Events
section with no date filter. Fix: durable watcher identity
(type/dedup_key/year/tick) remembered for the whole journal,
rebuilt at load and after LP-25 voids (rewound timelines can
re-reach events; M7 corroboration unchanged; old
`unit_death:{uid}` keys canonicalized), occurrence-carrying
unit_death dedup keys, and a 14-day snapshot Events recency
window vs the fort clock. Live scratch proof (:127/5026/
8810, clean base): phantom + 1200-job burst journaled once,
offset-deleted restart replay republished nothing (phantom
1, jobs 1200/1200 distinct), snapshot clean; genuine watcher
death (citizen 5413, blood_count=0 staging) journaled once
and rendered P1. Suite 8701 passed, ruff clean, teardown
verified rc=0 (second stack killed by VM restart, check
rc=0). Proof: `proof/event-replay-contamination/PROOF.md`.

## 2026-12-13 — branch `track/live-checkpoint` (scheduled live checkpoints + scratch disk guard, UNMERGED; coordinator gates merge/deploy)

Live Zokunthob save LOST 2026-12-13 when `third_party/df_47_05`
vanished (VM replacement / disk-quota churn; scratch 122 GB):
R2-29 checkpoints existed but were never scheduled for live.
Fix: daemon checkpoints the verified save OUTSIDE the DF tree
(`<state-dir>/checkpoints`) after every verified quicksave
(pointer-write hook), on a startup thread (immediate check,
then `live_checkpoint_interval` 1800 s — tick tail alone is not
a schedule under load, proven on scratch), and on the tick
tail; sha256-manifest verified, deduped by world.sav hash,
torn-copy discarding, bounded retention `live_checkpoint_keep`
8 (manual checkpoints never pruned, corrupt kept+journaled).
`checkpoint.py create-live/restore-latest/prune-live` recovery
handles. Scratch disk guard `scripts/prune_scratch.py` +
weekly dry-run `urist-prune-scratch.timer` (install-supervisor
copies+enables; arming `--delete` coordinator-owned): old
scratch df/state + config state dirs, never live/proofs/
scenario/retired/crash/young/occupied. Live proof scratch
:120/5020/8805: daemon checkpoint at startup + stop-quicksave
hook checkpoint, DF-tree save deleted, restore-latest +
reload identical tick 101323 / citizens 7. One manual
create-live checkpoint of the live pointer save
`gen2-region6-01050-01-15` taken 2026-12-13
(`live-20261213-022835`, 46.6 MB, in the live state dir) —
scheduled mechanism deploys with daemon merge/restart.
Proof: `proof/live-checkpoint/PROOF.md`. Offline: 8678 passed + 10 fixed/environmental re-run green (99 targeted); full-suite gate re-run owed (see PROOF).

## 2026-12-12 — branch `track/tick-throughput` (guaranteed advance window, UNMERGED; coordinator gates merge/deploy)

Live Zokunthob frozen at tick 369497 across decisions 597-609
(0-3 ticks/cycle): paused tick body 200-700 s, only advance was
the fixed 30 s unpaused `planner_interval` window, which under
contention bought ~no game ticks; GatherPlants never completed.
Fix: `Daemon._advance_window` between ticks waits for BOTH the
interval AND `advance_target_ticks` (1200 = 1 in-game day)
game ticks, capped 240 s wall, watchdog re-unpause (guarded,
max 3) on a flipped pause flag, modal/critical-event/loop-pause/
task/stop break early, every window journals measured
`advance_window` (stalled_cap never silent). Flood scan cadence
moved to game ticks (12000) with persisted last-scan tick —
planner-tick modulo rescanned 16-19 s on every daemon restart
(ticks resets to 0). Live scratch proof (:119/5019/8804, clean
base + 9 designated gather jobs; live save unavailable mid-track,
live tree absent): before (target 0, 2 s interval) 1055
ticks/cycle, edible flat 32, gather 9->7; after (target 1200)
windows 1221/1225/1222 ticks in ~12.2 s, 2372-3096 ticks/cycle,
gather 7->0 completed, edible_raw 32->35, food 32->38, flood
probe 7/0/0/0 ms across restart. Suite 8661 passed + 8 known
worktree install-supervisor + 5 sparse-cone evaluation failures
(evaluation rerun green with scenarios in cone), ruff clean,
teardown rc=0 + check rc=0. Proof:
`proof/tick-throughput/PROOF.md`.

## 2026-12-12 — branch `track/collect-blindness` (collect latency / section-timeout blindness, UNMERGED; coordinator gates merge/deploy)

Food-chain audit survival critical path #2. Profiled on
scratch (:116/5016/8801, Zokunthob 1051-11-28 copy, food 1):
units.lua 80.5 s and stocks.lua 78.6 s under contention,
every other helper ≤1.5 s — the flat 30 s section timeout is
a cliff on exactly the survival helpers; pre-fix both timed
out, survival abstained on unknown levels, expansion still
fired. Fix: (1) blindness gate — a collect that attempted
stocks/units and failed/degraded emits survival-only
(threat P1, needs P1/P2) + logs, with a `collect:blind-hold`
log naming held decisions; tick() re-gates after all
injections and journals held rows blocked + a
`collect_blind_hold` event (model/safety-net/rule alike);
partial collects scope via new `meta.sections`. (2) failed
survival helper on a full-budget collect retries once at
90 s after reset (`meta.section_retries`); fast polls never
retry. Live proof under 6 CPU burners: degraded collect
blind on both sections → decide() 0 non-survival, tick()
held expansion+production blocked/journaled, survival log
fired; retry collect recovered drink/food/citizens,
blind=[], expansion emitted again. Suite 8573 passed + 8
known worktree install-supervisor failures (1 quota
mkdir failure rerun green), ruff clean, teardown rc=0 +
check rc=0. Proof: `proof/collect-blindness/PROOF.md`.
## 2026-12-12 — branch `track/animal-planner` (animal routes + underground staple in planner/snapshot, UNMERGED; coordinator gates merge/deploy)

Planner rule 2b3 (`animal_planner.py`) wires the r2-21 animal
routes into decide()/snapshot: pasture starving grazers
(capacity assign, else create pen_pasture on the daemon's
verified grass site via new `probe_grass_site.lua` with size
fallbacks to 3x3, else partial assign into an undersized
pasture, else held log), milk-ready at food warn/critical
(queue milk_creature, build farmer's shop P2 when critical),
slaughter surplus non-pets at food critical only (breeding
core kept: 2 females + 1 adult male per race, pregnant/pets
never; mark, build butcher's P2, queue beside built shop).
Underground farm staple: biome-dead surface plot or
food/drink critical → underground plot P2 (was P5), seeds≥1,
no still gate; daemon site search over dug levels,
subterranean, soil-first; no site = held log. Snapshot
Animals section, MILK/BUTCHER labor wants, escalation keys.
Live scratch :118/5018/8803 on a copy of Zokunthob
1051-11-19 (edible 0, yak 7/sheep/goose/chicken, 8 grazers
unpastured, 3 milk-ready, slaughter candidates [] — no
surplus, route rightly silent): farmer's #10 and underground
plot #11 built by planner decisions, pasture zone #12 (4x4,
no 5x5 grass rect exists within r45) created and yak 10133
assigned into it, milk_creature x2 queued (jobs 3170/3171).
Proof: `proof/animal-planner/PROOF.md`. Remainder: milk job
completion + crop planting on the new plot not live-proved
here (contention; r2-21 proved the jobs), shear/eggs/gelding/
training still open from R2-21.

## 2026-12-12 — branch `track/food-chain` (Zokunthob food chain, MERGED+DEPLOYING)

Root cause of edible-0 starvation (decisions 538-577) was
observation semantics, not season/labor: gather derivation
scored brewable shrubs only (edible CABBAGE/LEEK never
targeted, inedible RYE/GRAPE/RASPBERRY gathered), task:gather
bypassed the verified box for a sparse first-shrub box,
kitchen K2 brew-forbade inedible RYE and K3 never cleared it
(drink deadlock), brewable_stacks counted the brew-forbidden
stack ("1 more brews possible"), raw_food_stacks counted the
inedible RYE as cookable (PrepareMeal orders 28/29/30 pended,
cook blocked "-11 free"), blocked craft-relief re-emitted
every tick, farm plot #5 biome-dead with no butcher/fishery/
depot route. Fix: stocks.lua cookable_stacks +
brewable_excluded_stacks + per-species edible/brew_excluded/
cook_excluded flags, probe_plants edible flag, gather scoring
edible+brewable minus travel, task:gather on the derivation,
K2 bans only edible species, K3 clears inedible/drink-critical
brew bans and food-critical cook bans, cook semantics unified
on cookable_stacks, blocked relief not re-emitted. Live
scratch proof (copy of 1051-11-19 save, :114/5014/8799):
tick 360302 edible 0/drink 57/max-hunger 52185 -> tick 384764
edible_raw 5 stacks/12u, cookable 5 vs raw 12, drink 53 after
brew x3 (35->64), orders_left 12->3, citizens 26, hunger>40k
9->0, two derived gather boxes. Planner-tick leg degraded
under CPU contention (collect sections ~30s each); decide()
on real collected state clean. Proof:
`proof/food-chain/PROOF.md`. Death unit 10280 not established
(year-243 event replay contaminates the journal).
## 2026-12-12 — branch `track/r2-21-farming` (R2-21 animal handling breadth, UNMERGED; coordinator gates merge/deploy)

Farming core was already solved; animal handling was zero.
Landed: probe_animals.lua (sex/age/owner/grazer/milk+shear
readiness/pregnancy/marks/pasture, dead excluded), animals.py
validation + capacity + guidance, assign_pasture /
unassign_pasture / mark_slaughter actions (pets refused),
queue_job milk_creature/shear_creature/slaughter_animal,
GET /v1/animals. Live VM scratch :115/5015/8800 clean base:
route flagged yak+buffalo unpastured + milk-ready, pasture
zone #8 assigned both (yak led inside), over-capacity
guidance fired, farmer's #9 + butcher's #10 built, buffalo
milked (milk item read back), dog 5414 marked and slaughtered
(PET_DEATH tick 137113, dog fat x13). Suite 8571 passed (8 worktree-only
install-supervisor failures, pass in main), ruff clean;
proof/r2-21-farming/PROOF.md. Scratch torn down verified
DOWN (teardown+check rc 0); main Zokunthob untouched
(5000/8766 still listening). R2-21 stays OPEN: fertilizer/
irrigation/seed-reserve, gelding, training, cages, eggs,
planner/snapshot animal wiring, live shear.

## 2026-12-12 — branch `track/r2-28-reflection` (R2-28 reflection/dreaming, MERGED)

Reflection/dreaming slice built + live-proved; R2-28 stays OPEN
(remainder: automatic deviation detection, model-written
synthesis, folding pre-fetched skills/lessons into attention
briefings). Deterministic, no model call: daemon's own
dfh-reflection thread (reflection_interval_s/threshold config)
runs importance-triggered passes over journal+history+skill
library outside the planner tick; lessons (repeated_failure,
shared_cause, skill_proposal with needs_evidence — never a
minted candidate, skill_reinforced, history_pattern) upserted
into <state_dir>/reflection.json, offered at GET /v1/reflection,
POST /v1/reflection/run forces. Only named important daemon
events weigh (startup arrival flood/chatter zero — first live
run proved counting them fires empty passes). Live VM scratch
:98/5001/8770, loop running: planner played tick 101323→108171,
reflection thread ran 3 passes on importance alone, distilled
repeated_failure ui:appoint_noble x2 (decisions 4+14), forced
re-run idempotent, malformed 400. Suite 8534 passed + 8 known worktree install-supervisor failures (10 passed in main), ruff clean. Proof:
`proof/r2-28-reflection/PROOF.md`. Scratch torn down verified
DOWN (teardown+check rc 0); main Zokunthob untouched
(5000/8766 still listening).

## 2026-12-12 — branch `track/lp8-diary-feed` (LP-8 diary feed residual holes, MERGED)

First LP-8 fixes were already on main (catch-up e9dcd51,
day-bounded feed 1c5f969); this closes the residuals: daemon
diary gate dropped every ended day when a tick spanned the
year boundary into day 0 (year-local tick >= 1200 gate; also
malformed tick, and bool year_tick crashed the season write
before the diary block); catch-up back-stamp listed newcomers
alive on missed days + carried population/buildings backwards
(now known-citizens only); stale curr record listed as today
(now in-day curr + in-day relation state; sampled population
in-day/in-year only); baby mood survived the lite shape in
feed + open_threads (strip on full-sample profession;
is_minor normalised); _dead_uids/record_citizens malformed
identity hardening. Live VM scratch :112/5012/8797: clean base
125-04-01 tick 101323, real advance +3032 ticks to 04-03,
catch-up days [04-02, 04-03], missed feed 6 living (dead äs
absent, newcomer absent, composed baby mood none, pop 6),
current feed 7 (newcomer present, pop 7), year-boundary
wiring enqueued [04-01, 04-02] at year_tick=100. Suite 8533
passed + 8 known worktree install-supervisor failures (10
passed in main), ruff clean. Proof:
`proof/lp8-diary-feed/PROOF.md`. Scratch torn down verified
DOWN (teardown+check rc 0); main Zokunthob untouched
(5000/8766 still listening, diary still off on live).
LP-8 rows closable on merge; entry-content bar waits for
diary cutover.

## 2026-12-12 — branch `track/next-step5` (R2-28 skill event pre-fetch, MERGED+DEPLOYING)
## 2026-12-12 — branch `track/r2-30-battle` (R2-30 battle play-by-play, MERGED)

Battle play-by-play persistence built + live-proved: change-only
`battle.BattleTracker` over threat assessments (spawn/tier/gone/
clear/fort-fall, deterministic dedupe keys, seed-from-journal
restart/rewind consistency), observed at planner tick + poller
paused collects, journal dedupe/replay merging shelter decisions
+ Store deaths, `GET /v1/history?battle=1`, season records gain
`battle`/`shelter` events. Live VM scratch :113/5013/8798: clean
base 125-04-01, 3 staged invaders 109 tiles out — spawn x3 +
tier none->far + shelter alert/burrow/dig at tick 101323, tier
far->near 101810 with a merged death, gone x3 + clear 139856,
bad combos 400, season record battle 5/shelter 4/death 1.
Fort-fall pinned offline only. Suite 8538 passed + 8 known worktree install-supervisor failures, ruff clean.
Proof: `proof/r2-30-battle/PROOF.md`. Scratch torn down verified
DOWN (teardown+check rc 0); main Zokunthob untouched.

## 2026-12-12 — branch `track/next-step5` (R2-28 skill event pre-fetch, UNMERGED; coordinator gates merge/deploy)

Event pre-fetch half of R2-28 offering built + live-proved;
row stays OPEN (remainder: automatic deviation detection,
reflection/dreaming, folding pre-fetched skills into attention
briefings). Capture may declare `events` (briefing kinds,
validated; dead/duplicate tags refused, pre-tag records load
`events: []`); `skills.prefetch_for_event` +
`GET /v1/skills?event=<kind>` offer promoted skills only —
candidates never pre-fetched, unknown kind 400 not silent
empty. Live VM scratch :98/5001/8770: clean base 125-04-01
tick 101323, make_barrel job 87 captured candidate tagged
low_drink (pre-fetch count 0), advanced to 101438, job 88
promoted (pre-fetch low_drink count 1 with both successes,
invasion 0, bad event combos 400). Suite 8524 passed + 8 known worktree install-supervisor failures (10 passed in main), ruff clean. Proof:
`proof/next-step5-r2-28/PROOF.md`. Scratch torn down verified
DOWN (teardown+check rc 0); main Zokunthob untouched
(5000/8766 still listening).

## 2026-12-12 — branch `track/next-step4` (R2-28 skill library first slice, MERGED+DEPLOYING)

Skill-library capture/promotion/offering built + live-proved;
R2-28 stays OPEN (remainder: automatic deviation detection,
reflection/dreaming, event pre-fetch). `skills.py` store at
`<state_dir>/skills.json`: candidate = catalog-validated action
sequence + preconditions + verification (metric/direction) +
verbatim reason + mechanical before/after evidence;
non-improving success evidence refused; promotion only on a
second distinct (fort, tick_start) success; failed re-test
drops a candidate, promoted skill keeps failures; corrupt/
inconsistent store fails loudly. Routes GET/POST /v1/skills,
GET /v1/skills/<name>, POST .../success|failure (400/404/409,
never 500); offering on demand only, nothing in the snapshot.
Live VM scratch :98/5001/8770: clean base 125-04-01 tick
101323, queue_job make_barrel on Carpenters #7 (job 87, barrel
jobs 0->1 read back) captured candidate 201, same success 400
(no promotion), game advanced to tick 101367, sequence re-run
(job 88, 1->2) promoted to skill with 2 successes, failed-
retest candidate dropped (GET 404), malformed legs 400/409.
Suite 8522 passed + 8 known worktree install-supervisor
failures (10 passed in main), ruff clean. Proof:
`proof/next-step4-r2-28/PROOF.md`. Scratch torn down verified
DOWN (teardown+check rc 0); main Zokunthob untouched
(loop_paused, 5000/8766 still listening).

## 2026-12-12 — branch `track/sealable-shelter` (sealable shelter route, MERGED+DEPLOYING)

Planner builds the seal before any siege (P2, regardless of
stone): stair, doorway, 3x3 room behind it (direction probed
by daemon with the dig gate — slope breach east of clean-base
stair), make+build door, underground Shelter burrow; §5 dig
stands down while route digs. Siege trigger locks the door
once citizens are inside (at once near/critical), re-locks if
bit clears. Live-proved VM scratch :98/5001 clean base:
full route built, citizens 7/7 inside on alert, 3 staged
goblin invaders never entered, door final forbidden=true;
teardown check exit 0. Limits: spawned invaders never moved
(no orders) — seal rests on geometry + forbidden bit;
drink/food stockpile in room is follow-up; verify no
pre-existing surface Shelter burrow at resume. Resume ready
pending merge+deploy. Proof: `proof/sealable-shelter/PROOF.md`.

## 2026-12-12 — branch `track/siege-defense` (Zokunthob fell to undead siege; shelter rule, MERGED+DEPLOYING)

Diagnosis: 28 undead spawned tick 303966 ~99 tiles out read
tier "far" -> no threat decision; next decide 14,258 ticks
later with 8 dead; model-improvised surface burrow + alert
(decisions 487/488, re-raised 499 on resurrection replay)
could not stop hostiles walking into a doorless surface
camp. Fort conquered 19:22 UTC, replay fell 19:36 UTC,
restored 1051-09-24 PAUSED. Fix: deterministic shelter rule
in planner.decide() — siege-scale hostiles (>=3) at any
distance emit create_burrow (unassigned) + civilian alert,
clear map lowers it. Live-proved on VM scratch
(:121/5021, teardown check exit 0); see PROOF.md. NOT a
seal: resume only after merge/deploy + a sealable
underground/door exists.

## 2026-12-12 — branch `track/r2-27-producers` (R2-27 history event producers, MERGED+DEPLOYING)

Producers for birth/mood/siege/trade/liaison history events
landed + mood leg live-proved with stronger causal rules;
remainder: live staging of birth/siege/trade/liaison
themselves (pinned offline on live-grounded shapes).
`_season_bus_events`: strange_mood → mood (dwarf_id identity),
baby citizen_new → birth (baby as unit), invasion → siege,
typed BIRTH_CITIZEN/LIAISON_ARRIVAL reports → birth/liaison
(type-first, live-phrasing fallback, animal births never);
`_season_journal_events`: ok trade_confirm → trade (sequence
link, no invented caravan id). One-happening dedup: birth
announcement vs baby diff (2 d), siege report vs invasion
(1 d). Live VM scratch :98/5001/8770: clean base 125-04-01,
forced Fey mood unit 5407 → bus strange_mood tick 101802,
mood cleared + job removed + thirst raised → Drink2
completion 102498; run-end partial Summer 125 (1 mood),
causal count 4 incl. mood_outcome same_unit gap 696 and
need_relieved same_unit gap 585. Suite 8499 passed + 8 known
worktree install-supervisor failures, ruff clean. Proof:
`proof/r2-27-producers/PROOF.md`. Scratch torn down verified
DOWN; main Zokunthob untouched by the track (5000 not
listening at teardown check, 8766 under a new pid — main
restart outside this track).

## 2026-12-12 — branch `track/r2-27-causal` (R2-27 causal linking first slice, MERGED+DEPLOYING)

Causal slice of R2-27 built + live-proved; row stays OPEN
(remainder: producers for birth/mood/siege/trade/liaison
history events — linkable when recorded, nothing records them
yet). `history.causal_links` + `GET /v1/history?causal=1`
derive links across season records at query time (never
persisted, rewind-consistent), absolute (year, year_tick)
timeline, nearest satisfying predecessor per rule:
distress→death, need-relieved (thirst/hunger/sleepiness →
Drink2/Eat/Sleep completion), mood→completion/cancellation,
caravan→trade/departure (caravan_id else sequence),
siege-window death (temporal_only candidate), arrival/birth→
same-unit later (precondition). Strength/basis/tick_gap on
every link; unprovable identity never links. Root-cause
identity fixes in `_season_bus_events`: completion worker_id →
unit_id, caravan id → caravan_id, citizen_new → arrival,
wrong-year bus events excluded. Live VM scratch
:98/5001/8770: clean base 125-04-01 citizens 7 drink 38,
causal empty before any record, two loop windows (rule, 0
actions), run-end partial Summer 125 tick_end 102691 (32
arrivals, 5 completions with unit_id+dwarf live, 2 deaths, 2
wound distress correctly not need-relieved), restarted daemon
causal=1 count 2 same_unit_later arrival→death (units
5488/5492, gaps 203/612, endpoints verbatim in record),
filters narrow, bad combos 400. Suite 8498 passed + 8 known
worktree install-supervisor failures (10 passed in main),
ruff clean. Proof: `proof/r2-27-causal/PROOF.md`. Scratch
torn down verified DOWN; main Zokunthob untouched.

## 2026-12-12 — branch `track/next-step3` (R2-27 general question retrieval, MERGED+DEPLOYING)

Retrieval half of R2-27 built + live-proved; row stays OPEN
(full causal linking remains). `history.search_history` +
`GET /v1/history?q=` answer general questions deterministically
from season records: stopwords dropped, accents folded, plurals
stripped, synonyms mapped to record vocabulary (die→death),
every term must match, hits carry matched_terms/matched_in/
evidence events+buildings, no-match is empty, malformed and
q+kind/dwarf/summary are 400 (blank query values now reach
validation via keep_blank_values). Live VM scratch
:98/5001/8770: clean base 125-04-01 citizens 7 drink 38, q
empty before any record, run-end partial Summer 125 (30
arrivals, unit_id not dwarf name), restarted daemon's
"When did arrivals happen in Summer 125?" hits exactly that
record with its 30 arrival events, no-match empty, bad combos
400. Suite 8494 passed + 8 known worktree install-supervisor
failures (10 passed in main), ruff clean. Proof:
`proof/next-step3-r2-27/PROOF.md`. Scratch torn down verified
DOWN; main Zokunthob untouched.

## 2026-12-12 — branch `track/next-step2` (R2-27 yearly rolling summaries, MERGED+DEPLOYING)

Yearly half of R2-27 built + live-proved; row stays OPEN
(general question retrieval + full causal linking remain).
`history.build_year_summary` / `query_year_summaries` derive
one rolling summary per year from the season records at query
time (never persisted: rewind-consistent, no yearly file for
the season listing to misread); `GET /v1/history?summary=year`
with year/limit filters, other summary values and per-season
filters against the aggregate are 400. Partial years name the
recorded seasons; None evidence stays None. Root-cause fix
found live: `_season_end_values` read `status.population` as
a bare int — live it is `{"citizens": n}`, so every real
season record had population end None; HistoryWiringTests
fixture corrected to the live dict shape. Live VM scratch
:98/5001/8770: clean base 125-04-01 citizens 7 drink 38,
summary empty before any record, run-end partial Summer 125
(population end 7 post-fix), restarted daemon's yearly
summary aggregates that record exactly with end values
matching the live RPC read, bad filters 400. Suite 8488
passed + 8 known worktree install-supervisor failures (10
passed in main), ruff clean. Proof:
`proof/next-step2-r2-27/PROOF.md`. Scratch torn down verified
DOWN; main Zokunthob untouched.

## 2026-12-12 — branch `track/next-step` (R2-29 save checkpoints, UNMERGED; coordinator gates merge)

Save checkpoints outside the DF save dir built + live-proved:
`checkpoints.py` (create/verify/list/restore, manifest with
per-file sha256, atomic create, verify-before-touch restore
with temp-sibling re-verify + swap, root-inside-save-tree /
existing-name / symlink / malformed-manifest refusals) +
`scripts/checkpoint.py` CLI + `docs/CHECKPOINTS.md`. Live VM
scratch :98/5001/8770: clean base tick 101323 citizens 7
drink 38 checkpointed (505 files, 18,283,240 B), fort advanced
to tick 101969 + quicksaved over the save, corrupt-checkpoint
restore refused with destination untouched, restore +
reload_fort returned tick/citizens/drink/date identical to
checkpoint state. Hazard found + documented: stop the daemon
before restoring over the live save (shutdown quicksave would
overwrite restored files). Suite 8481 passed + 8 known
worktree install-supervisor failures (10 passed in main),
ruff clean. R2-29 closable pending gate.
Proof: `proof/next-step-r2-29/PROOF.md`. Scratch torn down
verified DOWN; main Zokunthob untouched.

## 2026-12-12 — branch `track/lp25-void` (LP-25 Store/bus voiding, MERGED+DEPLOYING)

Store/bus-journal residue past the rewound clock is now voided
on the rewind path (poller/tick/start halves), scoped so the
ancestor timeline survives: Store tick rows deleted past the
tick (spanning building clamped, snapshot/areas/survey/
job-accounting caches cleared whole), bus journal rows removed
by atomic rewrite with ring/dedup prune and a `timeline_void`
marker keeping seq monotonic; residue alone proves a rewind
(restart after diary/season already voided); derived memory
(recent events, recorded deaths, ghost names, detector seeds)
prunes/re-bases with the files. Live VM scratch :135/5035/8835:
run A tick 107494 residue (trends 25, unit 35, deaths 8, bus
25) voided by the poller with loop paused, ancestor sample
preserved, run-A day feed clean, tick + restart-seed legs
voided, re-reach span rows all new-timeline (VM replacement
killed the driver during the E tick wait after B/C/D passed;
E verified from preserved state). Suite 8422 passed + 8 known
worktree install-supervisor failures (10 passed in main),
ruff clean. LP-25 closable pending gate. Proof:
`proof/lp25-void/PROOF.md`. Scratch torn down verified DOWN;
main Zokunthob untouched by the track (down after the VM
replacement — coordinator recovery).

## 2026-12-12 — branch `track/r2-23-rewind` (R2-23 live rewind proof + poller half, MERGED+DEPLOYING)

Live rewind on VM scratch :134/5034/8834 (clean base, run A tick
113546, reload pristine 101323 via reload_fort, daemon up, loop
paused): pre-fix /v1/status followed the poller to 101323 but
/v1/snapshot served the void 113546 snapshot (age 64.5 s), health
named void absolute tick 50513546, detector journaled 13 spurious
new_arrival rows — rewind check ran only at start/tick. Fix: poller
backward-clock detection (absolute ticks, malformed fails closed)
resets detector to fresh baseline (reset_for_rewind: arrivals void,
announced/present units known, completed ids void) and calls
_check_rewind_from_status before the diff; cache drop also resets
tick-watch + drops waiting external decision. Fixed rerun PASS all
checks: rewind_void journaled by poller before any tick, snapshot/
status/health on rewound timeline, zero spurious arrivals, tick +
restart legs void diary/seasons. Suite 8410 passed, 2 skipped, 13 deselected, 1941 subtests; 8 failed, all test_install_supervisor.py::TestInstallSupervisorStep2 — the known worktree-env failures (same file: 10 passed in the main checkout, verified this track), ruff clean.
R2-23 closable pending gate. Proof: `proof/r2-23-rewind/PROOF.md`.
Scratch torn down verified DOWN; main Zokunthob untouched.

## 2026-12-12 — branch `track/r2-33-embark` (R2-33 embark live test end to end, UNMERGED; coordinator gates merge)

`test_embark_live.py` run end to end on VM scratch (:133/RPC 5033, pristine S2 seed-110276 `world.dat` backup as sole save, no fresh gen): first run 3/4 — rect move failed, rect stuck (12,12) wanting (12,13). Root cause live-probed: rect key movement caps at rect_max 15 (rect_min 12 for 4x4), finder leaves rect at cap, test unconditionally moved down. Fixes: test moves cursor/rect in a direction with headroom and is env-parameterised (`DFH_TEST_PORT`/`DFH_TEST_DISPLAY`/`DFH_EMBARK_DF_DIR`, live markers :99/5000 refused); `move_rect_to` fails fast after 12 no-movement rounds naming overlay/cap (live-verified 7.3 s at cap); `scripts/embark.py` launch env pins `SDL_VIDEODRIVER=x11` (2026-12-06 Wayland follow-up). Second run 4/4 in 19.79 s from the cap. Suite 8405 passed + 8 known worktree install-supervisor failures (10 passed in main), ruff clean, stack recorded + torn down DOWN (teardown+check rc 0), main Zokunthob untouched. R2-33 closable pending coordinator gate. Proof: `proof/r2-33-embark/PROOF.md`.

## 2026-12-12 — branch `track/thr-eb` (THR-E/THR-B post-deploy proof, UNMERGED; coordinator gates merge)

Proof-only, live Zokunthob read-only (journal mode=ro + ONE
cached snapshot GET, fresh=false; no pause/mutate/restart, no
scratch stack). thr-measure instrumentation verified populated
live: 38 deferred rows carry detail {age_ticks,
effective_priority, budget} (0 budget mismatches vs the
survival definition), 47 tick_timing rows carry game tick +
per-tick counts (45/47 windows exact vs decision rows; 2
orphan-row windows from un-timed ticks). Deferred-tick
snapshot match PASS: tick 10 (game tick 106574) deferred 1
(row 345, needs:craft P4, age 0); next tick's snapshot
renders "Work queue: 1 pending across 1 domains (oldest 0
ticks)" with the same item — THR-E bar (1) passes live.
THR-B bars (1) and (4) now pass exact per-tick (5 ticks with
>=2 survival + >=1 other executed, 2 of them while survival
items were deferred; executed <=3 on all 47 counted ticks).
NEITHER row closable yet: every detail row has age_ticks 0 /
effective = static (no consecutive-tick deferral since
deploy), so THR-E (2) ages advancing, THR-B (2) aged
promotion and (5) ages advancing remain — first age_ticks>0
row + a snapshot on such a tick closes them; THR-B (3)
threat ordering still blocked (0 threat rows ever). Suite
8401 passed + 8 proven worktree-environment
install_supervisor failures, ruff clean. Full numbers:
proof/thr-eb/PROOF.md.

## 2026-12-12 — branch `track/vg35-attempt5` (VG-35 bar met live, MERGED+DEPLOYING)

Journaled suspend → re-suspend → resume-all on VM scratch
:98/5001/8770: decisions 20 (suspend haul #88, tick 101664),
27 (re-suspend haul #89, 101795), 32+33 (resume both, 101903),
mechanic #10 stage 3, one Mechanics workshop, no prune.
Two root causes fixed: (1) flag-only stockpiles accept
nothing — create_stockpile now populates category sub-vectors
(settles STOCKPILES.md §3.2; planner food stockpile was inert);
(2) suspend flag does not interrupt the worker — suspend_job
now detaches via dfhack.job.removeWorker(job, 0) and verifies
no worker remains (attempts 1–4 "vanish" was completion).
Suite 8400 passed + 8 proven worktree-environment
install_supervisor failures, ruff clean. VG-35 closable
pending gate. Full numbers: proof/vg35-attempt5/PROOF.md.
Scratch torn down verified DOWN; main fort down since VM
replacement ~13:50 UTC, untouched by this track.

## 2026-12-12 — branch `track/vg21-zombie` (VG-21 mechanism proven + repair, MERGED+DEPLOYING)

VG-21 is not a zombie: workshop dispatch is head-of-line, and
`dfhack.job.removeJob` does not remove an unclaimed job (cancel
vmethod — items detach, listing/dispatch remain; zero scalar
diff live). FireCatapult head at Carpenters #7 blocked make_bed
9,124 ticks before removeJob and 9,077 after, carpenter idle,
no SIEGEOPERATE citizen; erase head → bed claimed/completed.
Suspended head does not block; mismatched claimable head clears
itself; a SIEGEOPERATE migrant claimed three heads (labor-gated
dispatch). Fix: `repair_workshop_jobs` scan (strict poison
only: siege-engine job on non-SiegeEngine building, or
building job absent from world list; claimed poison untouched;
erase + world-node unlink, struct never deleted) wired into
daemon start/planner/tick-end gates (never pauses loop),
act_job.lua siege guard, false zombie claims corrected.
Live: shipped repair removed 3 heads, bed dispatched; daemon
restart startup scan removed poison head, journaled
`workshop_jobs_repaired`, bed completed. VG-21 closable
pending gate. Full numbers: proof/vg21-zombie/PROOF.md.
Scratch stack :98/5001/8770 torn down verified DOWN; main fort
untouched.

## 2026-12-12 — branch `track/next-open` (VG-32 residual, MERGED+DEPLOYING)

VG-32 job-gone shape was already fixed (already_gone); the
moved-on shape (job listed, dwarf idle/on new job) still
poisoned the goal with 180 s backoff + loop-detector failure.
Fix: tick-start (unit, job) evidence from state units,
daemon-owned like known_jobs; proven race carries
detail stale_race, planner skips backoff/loop feed, row stays
honest failure, rule re-fires next tick. Live scratch
:98/5001/8770: baseline detail={} vs fixed stale_race
(current_job_id named), planner tick1 blocked_goals=[] tick2
suspend of current job landed flag True, resume cleanup.
Suite/ruff in proof/vg32-stale-race/PROOF.md. Scratch torn
down verified DOWN; main Zokunthob untouched. VG-32 closable
pending gate.

## 2026-12-12 — branch `track/thr-measure` (THR-B/D/E measurement pass, MERGED+DEPLOYING)

Measured the throughput steps from actual journals (Zokunthob
live read-only, 176 decisions/qwen4; archived Mörulethad,
4,964 decisions) via new `scripts/throughput_measure.py`
(mode=ro). Cost model: executed non-task median 2.5 s
(Zokunthob) / 6.9 s (Mörulethad), mean 8.6/13.7 s; task:*
median 54 s executed, 129 s failed; collect median 11.4 s;
tick body median 97.7 s vs 30 s planner_interval (tick-bound,
not interval-bound); ~36 executed/hour back-to-back. The old
~1 s/action + ~3 s collect traced model is wrong by ~10x.
THR-B bar 1 evidenced live (4 Zokunthob + 168 Mörulethad
groups with 2 survival + >=1 other executed), bar 4 clean on
Zokunthob; THR-E's zero-deferred blocker is gone (24 deferred
rows Zokunthob, 1,089 Mörulethad). NONE of THR-B/D/E is
closable yet: rendered Work queue text and job ages are not
journaled (snapshot events carry token counts only), effective
priority was never journaled, no P1-threat ordering tick
exists, and THR-D still needs a cap-6 M1 run (blocked while
diary writing is off; cap-2 baseline 1.5-4.6 actions/min,
85% ok, no token baseline in the old logs). Instrumentation
fixed with tests: deferred rows journal detail
{age_ticks, effective_priority, budget}; collect/tick_timing
journal the year-local game tick (all 87 existing timing rows
had tick NULL) and tick_timing carries planner-tick record
counts. Live proof of the new journal fields owed after
deploy; one deferred-tick snapshot read then closes THR-E
1/2 and THR-B 2/5. Full numbers: proof/thr-measure/PROOF.md.
No scratch stack started, live fort untouched.

## 2026-12-12 — branch `track/register-audit2` (stale-row audit flips, UNMERGED; coordinator flips register)

Register at audit: 168 rows = 130 CLOSED / 25 OPEN / 3 IN
PROGRESS / 10 DEFERRED (its Refresh section counts are stale).
Flagged five verified vs HANDOVER/proof/git ancestry: **none
closable today** — all merged, each owes a named remainder.
R3-P1-4 (`55d8af4`+`8bcca61`): exhaustive bar unmet, judgement
classes named in proof SELF-REVIEW; closable only on a
coordinator bar-reframe to mechanical subset + R2-24 deferral.
LP-8 both rows (`32287a0`, `1c5f969`): content live bar owed,
diary off. LP-18 (`11db7e7` async): live cutover leg owed,
diary off; tick-stall watchdog unbuilt. VG-35 (`7d7752c`):
attempts 1–4 never met reframed bar, no attempt 5; `ec880ec`
design now runnable (G3 material blocker stale) — tractable.
VG-12 (`2c93a9c`, deployed): live proof needs a fall during
1800 s backoff, opportunistic. Remaining 28 OPEN/IN PROGRESS
grouped tractable 9 / blocked 11 / design-scale 8 in
proof/register-audit2/PROOF.md; no other closable-unflipped row
found (R2-23 note stale, live bar unmet; THR-B/D/E still
unclosable after thr-measure). No DF/scratch started; register
not edited; main fort + clean-machine clone untouched.

## RESUMED ON VM — 2026-12-11 ~17:29 PT (Mikey: development completely on HAL's VM, never stops; do not use his computer for developing Urist)

Supersedes the Dec 8 wrap-up and every local-machine arrangement. His stack stopped+disabled by HAL; files pulled to `~/workspace/urist-pull-2026-12-11/` + `refs/mikey/*` (trade @ `1412ef8`). No SSH to his machine without his say-so. Live fort now on VM: save `gen2-region7-00332-0-00341-04-05` loaded paused (341-04-05, citizens=1 Zuglar dying thirst/hunger, drink 72, food 2-3), pulled S2 state installed (config host/df_dir fixed to VM, loop_paused, decider external, diary off), daemon 8766 health ok, DF RPC 5000 PROBE-OK. Manual stack (Xvfb :99 + DF + daemon); supervisor NOT installed — units pin stale save `gen2-region7-00332-01-15`, vm-stack-recovery track fixing pin + recover.sh apt-proxy hang. Decider: FreeInference qwen4-35b-a3b replaces Free Pi fallback (track qwen4-decider `d67a55e`, live call verified; both legs share one $2/day FreeInference quota — a quota 429 takes out both, do not reintroduce Free Pi).
- garment-job-crash-fix MERGED `8c3dec8` (branch `c70fc77`, suite 7820 CI-simulated, ruff clean): SIGABRT root cause was garment jobs queued with item_type/item_subtype -1 (DF renders raws.itemdefs.<type>[-1], abort ~8s after unpause; Mikey's uncommitted patch). Product pair on queue + act_job/act_order/manager-order guards + daemon repair scan of existing jobs/orders before any unpause (unrepairable pauses loop). Live proof on paused 341 fort: repair scan 52 jobs/216 orders clean; make_shirt job 33147 ARMOR/shirt subtype 4, make_trousers job 33148 PANTS/trousers subtype 0, queue ok. HAL_DECIDER_WORKER doc hunk split out, still in pull patch. Remaining -1 risk: bare manager orders for other Make* types (MakeShield etc.) unverified.
- qwen4-decider MERGED (branch rebased `6d04d54`, suite 7807 CI-simulated on base + focused 284 after rebase, ruff clean): primary FreeInference deepseek-v4-flash, fallback FreeInference qwen4-35b-a3b ($0.08/$0.28/$0.02 cache-hit/$0.02 cache-write per M, ctx 1,048,576); Free Pi out of live chain (kept for M1/eval defaults). Cache-write cost modelled as upper bound (no verified write-count usage field; live usage carries cache_read_tokens). Shared $2/day quota caveat above. Live call verified qwen4-35b-a3b served; live decider tick at deploy.
- qwen4-primary MERGED (Mikey 18:13 PT: qwen4 PRIMARY ~$0.44/day vs deepseek ~$2.32/day at ~330 calls/day; deepseek fallback; suite 7829). Fallback-serving day likely exhausts shared quota and suspends — recorded, not fixed. Fort live: tick1 decisions 4928/4929 ok=0, tick2 4930 ok=1, game tick 106783->109868 advancing, no SIGABRT after unpause. CI green both Dec 11 merges.
- Supervisor handover done (pointer 341-04-11 loaded, daemon healthy) BUT fort_watch acted on stale game_over 20753, stopped daemon, restart timed out — fort-watch-stale-game-over + tick-collect-latency MERGED (stale game_over guard verified in status: 20753 stale, unhandled empty; poller collects suppressed during planner ticks + collect/tick timing journal — ticks were 360-452s). qwen-action-envelope + small-fixes-dec11 MERGED (envelope keys promoted from kwargs; dead MakeShirt/MakeTrousers names fixed; MakeShield/Ammo/TrapComponent/Toy/Tool bare-order guards, live check owed on scratch).
- derive-sites-cache + justice-probe-timeout + gap-register-refresh MERGED (gap audit: 36 closed-with-proof stale, 43 still open, 10 deferred, 6 superseded of 95). Qwen live: decisions 4934/4935 ok, tick 309s collect 60s pre_snapshot 158s planner 83s.
- corpse-burial-route + daemon-startup-probe-backoff + stocks-probe-timeout MERGED (live scratch proof owed for burial; early HTTP bind; stocks bounded). Justice live 13.4s (was 30s timeout), stocks then timed out 30s.
- burial-live-proof (branch `track/burial-live-proof`, NOT merged — coordinator gates): G1/VG-37 live proof PASS full bar incl. 3-month ghost window (death t101912 -> t203630, ghosts 0) on scratch :98/5001/8770, teardown+check rc 0. Five root causes fixed: stocks.lua invented in_container crashed collect on any corpse; ConstructCoffin manager orders complete vacuously bare AND material-named (now refused; direct make_coffin/make_casket queue_job by workshop); burial_mode real fields allow_burial/no_citizens/no_pets; is_room=true blocks burial queue (cleared); insane-sole-citizen abstain. Proof: `proof/corpse-burial-route/PROOF.md` live section. Suite 8347 passed, 8 worktree install-supervisor failures + vg15 fixed/re-run green; ruff clean.
- wells-live-proof (branch `track/wells-live-proof`, NOT merged — coordinator gates): R2-12 well route live PASS on scratch :98/5001/8770 (planner mason->ConstructBlocks job100 blocks 0->4, mechanic->mechanism, build_well decision 22 Well #17 over 7/7; job 151 dump exactly TRAPPARTS+CHAIN+BUCKET+BLOCKS mat-bound; Drink job 190 BUILDING_WELL_TAG; 5 negatives refused named). Four root causes fixed: probe_material counted forbidden items + lye buckets accessible; stocks well counts ignored forbidden; bare MakeChain orders complete vacuously (now refused unnamed, well route names the metal; iron order forged chain 1788); shallow-water refusal hid its cause. Pumps/reservoirs stay OPEN breadth. Proof: `proof/wells-water-security/PROOF.md` live section. Suite 8354 passed, 8 known worktree install-supervisor failures; ruff clean; scratch torn down verified (teardown+check rc 0).
- r2-12-pumps (branch `track/r2-12-pumps`, NOT merged — coordinator gates): R2-12 pumps/reservoirs breadth live PASS on scratch :98/5001/8770 (planner mason #10 -> ConstructBlocks job111 -> make_pipe_section job117 -> make_corkscrew job134 -> build_pump decision 43 ScrewPump #16 input [95,109,175] east/FromWest over intake 7/7 through grate #8, discharge over reservoir pit; contained exactly pipe+corkscrew(subtype1)+granite block; OPERATE_PUMP labor enabled unit 5411, operate_pump manual, OperatePump job146, intake 7->0 reservoir 0->7; 6 negatives refused named incl. spiked-ball-only corkscrew subtype). Automatic route is reservoir-fill only, operating never automatic. Powered/stack/magma unverified. Proof: `proof/r2-12-pumps/PROOF.md`. Suite 8445 passed, 8 known worktree install-supervisor failures; ruff clean; scratch torn down verified (teardown+check rc 0, main :99/5000/8766 untouched).
- task-live-proof (branch `track/task-live-proof`, NOT merged — coordinator gates): G6 task:* live PASS on scratch :98/5001/8770 — hal task:brew decision 2 executed drink 33->43; broken-precondition twin (empty barrels forbidden) exposed stocks.lua counting forbidden empty barrels (brew queued+cancelled instead of have/need fail-fast), fixed + pin test, twin rerun decision 11 failed naming 'need 1 empty barrel, have 0'; real llm tick decision 14 llm:qwen4-35b-a3b task:brew count 2 executed drink 42->92, fallback_reason null throughout, no rule fallback. smelt/weapon kwargs breadth not run (ui:appoint_noble fails headless 'no DF window on :98', no manager). Proof: `proof/task-actions-live-loop/PROOF.md` live section. Ruff clean; scratch torn down verified (teardown+check rc 0). G6 closable, register flip coordinator's.
- pre-snapshot-latency MERGED (probe_ms timing, nobles/depot/item-values/thread/dig/gather caches). VM replaced ~03:36 UTC: units gone, recover+install-supervisor HANDOVER-OK, stack active save 341-04-11. CI-red brewable test fixed a11b423 (decode-helper anchor), CI check pending.
- pre-snapshot-latency MERGED (probe_ms, nobles/depot/thread/dig/gather caches; item-values keeps VG-5 attempt-stamp, monotonic-reset init fixed). VM replaced ~03:36 UTC: recover+install-supervisor HANDOVER-OK, stack active 341-04-11. CI-red brewable fixed a11b423.
- CI GREEN eaa4c26 (Offline+Lint). Red chain fixed forward: brewable decode anchor a11b423, catalog caps f7f2dcc, typed-id+burial-living-gate eaa4c26. Burial rule live: decision 4947 held no manager. probe_ms: trading 126s dominates pre_snapshot; stocks.lua 1.9s. Tracks running: task-actions-live-loop, wells, trading-probe-latency.
- trading-probe-latency + wells-water-security + task-actions-live-loop MERGED (item-values walk bounded, well route, task:* live). .venv self-symlink found/recreated.
- r2-25-tensions (branch `track/r2-25-tensions`, NOT merged/deployed — coordinator gates): register claim "stall-counter reset bug still present" was STALE (fixed 8525087, live-proved 2026-12-08); real remainder fixed — fallback task returning ok:False or a malformed result no longer resets the stall counter or counts as an action (`fallback_succeeded()`, 9 stall tests). PROTOCOL.md drift reconciled to code (r8, RPC 5000, real dfh lifecycle, invented /blocks//scan//screen removed, /snapshot+/catalog added); HARNESS_ROLE cap 6/opportunities/stall facts corrected, waiting_for + fallback_unavailable + daemon fallback policy marked UNVERIFIED/not built; MISTAKES.md marked design-not-built. Suite 8140 passed + 8 environmental install-supervisor failures in worktree (10/10 in main checkout), ruff clean. Live proof of the ok:False remainder UNVERIFIED (offline only) — R2-25 not closable on uniform bar until a scratch before/after runs. Proof: `proof/r2-25-tensions/PROOF.md`.
- r2-25-live (branch `track/r2-25-live`, NOT merged/pushed/deployed — coordinator gates): R2-25 ok:False/malformed remainder LIVE-PROVED on VM scratch :98/5001/8770 (+fault proxy 8771), clean base 125-04-01, still #8 built via API, real brew suggestion, stub idle model only. Before (8301d8a^ driver): ok:False and malformed {ok:"true"} each reset stall seq [1..6,1..6,1..4] and counted 2 actions. After (main 3286571): ok:False, malformed-ok, malformed-list and query-malformed each seq [1..16], 11 fallback retries, actions_taken 0, FAILED logged not raised, escalation on calls 3-15; query fallback on real unit 5407 (completed dict, no ok field) resets + counts. Stack recorded + torn down DOWN (check rc 0); main Zokunthob :99/5000/8766 untouched. R2-25 closable on uniform bar pending coordinator gate. Proof: `proof/r2-25-tensions/PROOF.md` live section.
- vg6-live (branch `track/vg6-live`, NOT merged/pushed/deployed — coordinator gates): VG-6 sell-list reserve guard LIVE-PROVED on VM scratch :98/5001/8770, daemon loop-paused, both forts paused, sell-list surface (no depot on either fort, so daemon probe gate skips by design; exact _derive_sell_list pieces run directly). Leg A Udibendok copy 243-12-18 (3099 records): current daemon-filtered list offers 0 refuse groups / no anvil/picks/drink/food (sole steel anvil, both copper picks, 69 refuse groups, wine 18<reserve60 all refused with guard reasons); pre-fix efe4940^ on identical live goods offers 47 refuse groups + sole anvil (unfiltered also both picks). Leg B clean base 125-04-01: iron anvil/both picks/both axes/drink38/food32/Remains all refused; old offers anvil+9 Remains (+picks/axes unfiltered). Leg C manufactured surplus (createItem steel anvil+iron pick, rum stack 5->80): old offers rum[80], current refuses (80 of 113, reserve70); surplus anvils/pick/small drink offered, copper picks still refused. Side-evidence VG-2/3/4: material_value 2953/3099 non-null, value_match 2849T/250F/0None, copper pick 44=44, no weight refusals. Suite 8365 passed + 8 known worktree install-supervisor failures (pass in main), ruff clean, stack torn down DOWN (teardown+check rc 0), main Zokunthob untouched. VG-6 closable pending coordinator gate. Proof: `proof/vg6-live/PROOF.md` + `probe_vg6.py`.
- vg46-live (branch `track/vg46-live`, NOT merged/pushed/deployed — coordinator gates): VG-46 modal-specific live proof DONE on VM scratch :98/5001/8770, clean base 125-04-01, daemon loop-paused, proof-only (no code change, no defect exposed). Tick-end (`Daemon._unpause_at_tick_end`, real journal) and action waits (`_wait_for_paused` bursts) with a real textviewer up and with a fresh-announcement MADE_ARTIFACT BOX up: space_fallbacks delta 0 every leg (focus journalled), pause flag sticks/restores as designed, clock frozen behind textviewer, box untouched by tick-end/wait then capture-then-dismissed (world_announcement before dialog_dismissed). Guard live-blocks both shapes (`blocked: focus` textviewer / `blocked: fresh-announcement` age 0). Register's open question answered live: one deliberate Space into the textviewer and into the BOX changed nothing (focus/paused/clock/popups unchanged) — Space cannot dismiss either modal. No refusal manufacturable on clean base (3 loads, first unpause stuck every time; neither modal refuses), so stuck-unpause loud failure stays unit-pinned with guard inputs live-read. Suite 8365 passed + 8 known worktree install-supervisor failures (pass in main), ruff clean. Stack recorded + torn down DOWN (teardown+check rc 0), main Zokunthob untouched. VG-46 OPEN Space-fallback row closable pending coordinator gate. Proof: `proof/vg46-live/PROOF.md` + `bringup.py`/`probe_vg46.py`.
- lp-vg-live (branch `track/lp-vg-live`, NOT merged/pushed/deployed — coordinator gates): LP-5/LP-7 + VG-1/VG-5 live bars DONE on VM scratch :98/5001/8770, clean base 125-04-01, daemon loop-paused, proof-only (no code change, no defect exposed). LP-7: queue make_barrel x2 [87,88], queue x1 (89), sibling 87 really completes -> after [88,89] count 2->2; current verify pass by identity (new 89, gone 87), pre-fix d90cd23^ fail on identical states. LP-5: barrel backlog aged 2789 ticks under manufactured stress 100000 -> 8x breaking_point job_stuck journal rows naming sole CARPENTER holder Lòr (category 0); stress reset + Lòr manufactured Rest patient (wound_count 7) -> 8x no_able_worker journal rows naming patient; pre-fix diagnose_job silent (None) on patient state. VG-1: health 2.16-2.76s starting/connecting, /v1/status 503 DAEMON_STARTING while starting, ready 25-32s (register baseline health empty ~115s); SIGTERM during startup (connecting, 0.31s) exited 0.70s, no daemon_started/planner tick/quicksave rows; respawn snapshot 200. Large-journal backfill variant not re-staged (named residual). VG-5: injected failing probe, 6 tick-equivalent _derive_sell_list calls = 1 probe attempt, 1 trading_error row, calls 2-6 0.00s with retry-in-597s status; recovery real probe 7.31s sell list derived. Suite 8369 passed + 8 known worktree install-supervisor failures (pass in main), ruff clean, stack torn down DOWN (teardown+check rc 0). NOTE VM restart mid-track took main Zokunthob down too (units inactive); coordinator recovery owed, this track never touched main. All four closable pending coordinator gate. Proof: `proof/lp-vg-live/PROOF.md` + `bringup.py`/`probe_lp.py`/`probe_vg.py`.
- vg234-r216 (branch `track/vg234-r216`, NOT merged/pushed/deployed — coordinator gates): VG-2/3/4 closure bar checked + R2-16 next-crime leg on VM scratch :98/5001/8770, clean base 125-04-01, daemon loop-paused. VG-2/3/4 CLOSABLE: vg6 side-evidence (2953/3099 material_value, 2849T/250F/0None) plus confirming leg 656 records — plain q0/no-deco 602/602 value_match True, copper pick base=value=estimate 44 (mat 2, no double-count), material_value 572/656 (nulls REMAINS/FISH UNKNOWN only), iron anvil INORGANIC:IRON mat 10 labelled metal, weight-0 372 records with zero weight refusals and light goods offered at clamped weight. R2-16 next-crime PASS: sheriff appointed (documented route), Olon stress-forced tantrum -> crime id 0 mode 5 at tick 102483, justice_event fired once (no re-fire), snapshot + P1 attention; but crime was UNDISCOVERED (discovered False, 0 witnesses, still so ~18k ticks later) and pre-fix surfacing falsely claimed awaiting player conviction / sentenced — fixed (discovered/sentenced carried through detect/summarize/attention/briefing/planner, prospective-sentence wording, live-shape tests), live-reverified on same crime. R2-16 row stays OPEN: mandate readback+expiry, dungeon positive, punishment-event live firing, Cage, guard/interrogation probes remain. suite 8376 passed + 8 known worktree install-supervisor failures (pass in main), ruff clean, stacks torn down DOWN (teardown+check rc 0), main Zokunthob pid 8192 untouched. Proof: `proof/vg234-r216/PROOF.md`.
- r2-16-rest (branch `track/r2-16-rest`, NOT merged/pushed/deployed — coordinator gates): R2-16 justice remainder on VM scratch :98/5001/8770, clean base 125-04-01, daemon loop-paused. MANDATE readback+expiry PASS: mayor row-fill alone issued nothing in ~35k ticks until the histfig position link was inserted (`df.new(df.histfig_entity_link_positionst)` type-object route — string name fails); live mandate has no id/flags, mode 0=Export/1=Make, counter once per 10 frames, punishment compound; export expiry clean, Make expiry unfulfilled = mode-0 violation crime discovered+sentenced (only with justice_active true — appointments+links did not flip it, set by lua as recorded manufacture; flip mechanism still open). PUNISHMENT-EVENT firing PASS live after fixes: p.beating is an int counter (0/10) the bool validator rejected, dropping the section; prison_counter in dedup key re-fired mid-sentence; crime mode 0 was misnamed Bribery from df.crime_type enum (now Violation of Production Order, enum names 0-3 removed); mandate dedup key excluded ticking timeout_counter (mandates.lua now emits unit_id/item names/punishment). CAGE PASS: new make_cage spec (MakeCage 120 carpenter 1 wood) -> Cage #8 built; build_furniture hint names kind's own make-job. GUARD: captain appointment creates no squad; constructed squad reads back squad_count 1/first_name Fortress Guard (first_name pointer-string fixed). DUNGEON positive FAIL: two prison sentences downgraded to beatings with Chain+Cage inside raw-96 civzone (second with guard squad), chain -1 — raw-96 not honoured. INTERROGATION bounded only (job 242, UI initiation, no open case). VM restarted mid-track killing both stacks; main urist-stack.target inactive after, left untouched for coordinator; scratch rebuilt and torn down DOWN (teardown+check rc 0). R2-16 row stays OPEN: dungeon route, justice_active flip, interrogation flow, Guild/export-violation modes, literal Zokunthob crime. Proof: `proof/r2-16-rest/PROOF.md`.
- diary-async + flood-probe-latency MERGED. CI green 246f1f9 before merge; verify after push. Tick: trading 126->50s, pre_snapshot 169->55s, flood 31s next.
- suspended-postcondition-fixes (LP-5/LP-7) + valuation-fixes (VG-2/3/4/6) MERGED 6d48ee3, focused 601 passed. CI verify after push.
- Tracks done offline, gate/live owed: trade-caravan-leg `61b2990` (live rehearsal owed), vm-stack-recovery MERGED (live-save pointer replaces stale supervisor pin; recover.sh apt bounded+proxy-aware; suite 7845, focused 179 post-rebase; supervisor handover owed), clean-machine-rehearsal `23b93b2` (rebase+live embark rehearsal owed). Parked depot-plan-radius superseded by trade branch.
- vg28-loop-paused MERGED 4d3a6fa (offline, live owed at next stack start): explicit config `loop_paused` now survives daemon start on every reproduced reset path — unhonourable config (malformed JSON / bad `decider`/`diary_writer`) fails closed paused instead of defaulting to running and being overwritten false by the startup save; malformed `loop_paused` values normalise to paused (strict bool); dfh start/daemon reload config at save time so an edit during start checks is not clobbered by a stale copy; `save_config` atomic. Pause/resume API unchanged; fort_watch post-resurrection resume untouched (by design). Live proof owed at next stack start: config true while daemon down → start → config + `/v1/control/daemon` still true, no tick; POST resume → ticks. Proof: `proof/vg28-loop-paused/PROOF.md`.
- df-clean-exit-classification MERGED (proof/df-clean-exit/PROOF.md; proof/df-clean-exit/PROOF.md on branch): fort-falls loop root cause was DF exiting cleanly on Withered game-over while run_df exited 1, so systemd (15 s) reloaded the doomed save forever ahead of fort_watch (60 s). run_df now classifies death from log tails (signal notice Killed/Aborted/Segfault/Bus wins; onMapUnload + no notice = clean_exit signal 0; watch-start byte offsets + 12-line dfhack window keep a previous launch's stale Killed out), clean exit → wrapper exit 4, both DF units `RestartPreventExitStatus=2 4`, resurrection left to fort_watch; record_df_crash falls back to log-tail signal when coredumpctl missing (absent on VM — why signal was null), record gains exit_class/signal_source/evidence. Live scratch proof (:141/RPC 5019, region5 citizens=1): induced fall → game-over → clean exit, run_df exit 4, record clean_exit/0/log_tail; SIGKILL leg → exit 1, signal 9; 4 preserved 2026-12-12 log pairs all classify clean_exit. Suite 8126 passed + 8 pre-existing worktree-env failures (test_install_supervisor step2, fail on clean base in worktree, pass main checkout), ruff clean, scratch torn down verified. Deploy owed after merge: install-supervisor so units pick up exit 4.

- vg49-diagnoser (branch `track/vg49-diagnoser`, NOT merged — coordinator gates; offline only, no scratch stack): VG-49/LP-26 mechanism re-verified — sane category-0 dwarf claims zero work jobs because of game-side breakdown cycling (tantrum/depression/oblivious cancel jobs, then insanity), NOT harness labor candidacy (rank_candidates only gates new toggles; relief labors are toggled onto him) and NOT the claim path (queue_job lands, game never assigns). Main diagnoser misattribution was already fixed (`1628fe4` breaking_point; archived S2 journal shows it live on Mörulethad, 58 rows); residual hole fixed: `suspended` verdict (3,565/4,168 archived job_stuck rows, 3,048 GatherPlants) now names the dwarf-side block when every possible taker is breaking/insane/patient-resting and a suspended construction drops the 'Could not find path' assertion on that evidence. Relief lever verdict: sole category-0 dwarf — none that relieves (only preconditions execute); category-1 prevention and multi-dwarf meal/slab are the executable levers, craft is maker-only. Proof + named live bar: `proof/vg49-diagnoser/PROOF.md`. VG-49/LP-26 stay OPEN until able-dwarf game halves land live.
- MÖrulethad RETIRED, NEW FORT ZOKUNTHOB LIVE 2026-12-12 ~07:04 UTC (Mikey decision 2026-12-11 23:00 PT: retire 1-citizen food-critical fort, fresh embark VM, qwen4 primary). Old fort archived not deleted: `~/workspace/urist-retired-morulethad-2026-12-11/` (626M: save gen2-region7-00332-0-00341-04-11 + state-s2 + RETIRED.md restore steps; live dir renamed `~/.config/df-agent-harness-scratch-s2.retired-morulethad-20261211`). New fort: S1 forested-flux-metal scenario (seed 20261128, verified gen2 embark save `gen2-region6-01050-01-15`, fort Zokunthob, 1050-01-15, citizens=7, tick 16801 at load), fresh state dir (same scratch-s2 path, decider llm/qwen4 primary, diary off), supervisor install `--save gen2-region6-01050-01-15` HANDOVER-OK all units active. VG-28 live proof landed on this start: config loop_paused=true survived, /v1/control/daemon true, planner ticks 0; POST resume -> loop_paused false persisted. Live advancing: tick 16801->23067, planner 3 ticks/5 decisions, qwen4 decisions #2/#4 task:gather executed ok, GatherPlants completions landing. Note snapshot drink/food read 0u at embark (wagon goods not loose-counted) — survival route gathering shrubs first.
- small-fixes-live (branch `track/small-fixes-live`, NOT merged — coordinator gates): bare Make* live check owed from small-fixes-dec11 DONE on VM scratch :98/5001/8770, fresh prepared save copy per type. MakeShield/MakeAmmo/MakeTrapComponent bare orders dispatch -1/-1 0-item jobs and DF dies ~10s after dispatch (ABORT types); MakeToy/MakeTool bare orders complete vacuously "Make unknown material Toy/Tool", no product, no crash. Named orders via daemon all produce with a recipe-accepted material (iron shield/bolts/spike, granite puzzlebox, iron cauldron; willow toy/nest-box and mat -1 named orders are vacuous, 0 job_items). Garment cancel names: game says "Make unknown material shirt/trousers", derived was armor/pants — jobs.lua now derives the subtype-def noun, live read-back matches. Code: guard stays for all five (refusal wording split abort vs vacuous), repair_itemdef_jobs extended to abort types (bare order removed, bare job unrepairable; Toy/Tool not scanned), act_job.lua direct-job refusal gains Shield/Ammo/TrapComponent. Repair live-verified paused: 5 bare orders -> exactly the 3 abort orders removed, Toy/Tool left, second scan idempotent. Suite 8365 passed + 8 known worktree install-supervisor failures, ruff clean, scratch torn down verified (teardown+check rc 0). Proof: `proof/small-fixes-live/PROOF.md`. NOTE: VM replacement ~09:58 UTC 2026-12-12 killed the main Zokunthob stack too (supervisor units gone, live-save pointer gen2-region6-01050-0-01050-09-07); coordinator recovery owed (recover.sh + install-supervisor.sh), this track did not touch main.

## 2026-12-09 — branch `track/trade-caravan-leg` (LIVE-PROVEN 2026-12-12, UNMERGED; rebased onto main `932b83e`, origin has it through `d764f06`, everything on top is local and unpushed — coordinator gates merge/deploy)

**Live rehearsal passed 10/10** on a VM scratch stack (Xvfb works
here; the no-display claim below is stale): natural autumn caravan,
broker arrived in 2 s, goods hauled in 14 s, bad offer refused by
the game (`HalfEmptyBroker`), real trade `TradeAccepted` with
ownership-flip proof. Setup (harness-built NW depot, appointed
broker, caravan stay extended via DFHack) and the live-found fixes
(menu-toggle trader request — flag writes post no job; screen
settle on tick; DFHack confirm dialog; char selections; ownership
effect) are in `proof/trade-caravan-leg/PROOF.md` verdict +
`live-proof.jsonl`. Partial-stack trades are named unproven.
`track/depot-plan-radius` remainder is none: proof copied in, only
the owner's r20->r30 escalation decision remains (r30 still finds
no legal site on the clean base; the working depot site is ~106
tiles from fort centre, outside any radius search) — retire the
branch after this merges. The historical offline record follows.

- **Integration fixes 2026-12-11** (local commits on top of `1412ef8`,
  offline only, coordinator owns the live rehearsal): depot `inside`
  is not a gate (Mikey 2026-12-09, the dirty patch); confirm/select
  require EXACT counts and an empty offer is never ok; `trade_enter`
  identity-checks depot/caravan and cleans up every failure path;
  `act_trade.lua` validates modes/counts/ids, rolls back partial
  select/move-goods writes, and no longer defaults unreadable values
  (canTrade, depot items, `has_offer`, merchant attribution); the
  R2-23 rewind drop covers every timeline cache (incl.
  `_depot_plan_at`/`_farm_plan_at`/`_item_values_at`,
  `_last_full_state`, `spatial_cache`) on any backward clock; radius
  and agreement validation is strict and the daemon no longer
  hardcodes `radius_honored=True`; scoring survives malformed log
  entries; the rehearsal sequence can actually pass (clock-running
  trader/goods waits, refused offer before the sell selection,
  select-all, re-enter at step 10, crash resume from step 1, honest
  summary). Detail + live-owed list: `proof/trade-caravan-leg/PROOF.md`
  ("Integration fixes 2026-12-11"). R3-P2-5 and R2-23 stay OPEN
  pending live proof.

- **Caravan-leg trade actions** `0185c7a`: `trade_request_trader`,
  `trade_move_goods`, `trade_enter`, `trade_leave`, `trade_sell`,
  `trade_buy`, `trade_confirm` (+ `trade_caravan.py`, `lua/act_trade.lua`).
  Closes the trading part of the R2-5 row below; the actions are
  offline-tested only. Live steps owed are in
  `proof/trade-caravan-leg/PROOF.md`.
- **Failed live attempt** `cea283e` (recorded, not repeated): DF 0.47.05 +
  DFHack r8 ran headless with RPC live, but Xvfb died (`xkbcomp` missing)
  and no fort can be embarked without a display. Live proof must happen
  on a machine with a display.
- **Three follow-ups** `f4b0b73`: depot-plan radius-20 refusal (the plan
  refuses a radius it cannot honour instead of clamping, and the daemon
  names the radius), agreement plan presentation (headline + named
  options, cached and served on `/v1/trading`), and the `appoint_noble`
  catalog route (no display is a refusal, never `:99`). This closes the
  four trading items the `trade-screen-route` row still owed.
- **R3-P2-5 offline-closed for farm and trade, OPEN pending live proof** `b910f94`: the gap row
  said scoring milestones "farm/trade/mood always False". Mood was
  already the year-tier detector; farm and trade were False only because
  the harness had no farm action and no trade action. Both have landed,
  so `scoring.milestones_from_log` now counts "first farm" from an ok
  farm task (its ok is the plant read-back) and "first trade" from an ok
  `trade_confirm` (its ok is the game's accepted-reply read-back). A
  failed task, a refused offer, a missing `ok` field, or opening the
  trade screen counts nothing. `year_tier` no longer calls first trade
  undetectable. Not earned on any run yet: no run has farmed or traded.
- **Diary rejected text** is fixed and **R2-23 stale-cache
  invalidation** is offline-closed but OPEN pending live proof, in
  this branch's later commits (see the two Queued rows and
  the git log by subject: "diary: keep the rejected entry text in the
  journal", "daemon: drop the old timeline's caches on a rewind").
- **Phase 4 M3+M4 error-surfacing scoping: SKIPPED, still open.** The
  row's briefs (`error-surfacing-m3m4-brief.md` and the M5/M6, M8–M10,
  phase-1/2/3 briefs) live in `hidden_files/` on Mikey's machine, not
  in this repo, and the milestone definitions M1–M10 appear in no file
  in the tree. The row also says "After the M1 proof", which is a live
  run. A Freebuff pass cannot scope it without inventing the
  milestones' meaning; it needs either the briefs copied into the repo
  or the owner's go-ahead to write the definitions from the log.
- **UNVERIFIED debt audited** (see the gap-register row): 5 marks the
  code answers are settled and pinned by
  `tests/test_documented_routes.py`; the rest stay open with their
  reasons in `proof/unverified-audit/PROOF.md`.
- **Live trade rehearsal entry point** (this commit): `scripts/rehearse_trade.py`
  + `src/dfagent_harness/trade_rehearsal.py` — one command starts Xvfb, launches
  DF 0.47.05 + DFHack, loads the save, waits for RPC/fort/PAUSED, then walks the
  ten trade steps through the real actions, one JSONL row per step with the
  game read-back. Fails loudly per gate (display, binary, xdotool, port, RPC,
  fort, depot, caravan, screen); `--dry-run` lists the steps and touches
  nothing; lock file with stale-lock recovery; kills only what it started. The
  known ~8-minute crash window is survived once (`crash_restart` row, resume from
  step 1 after the reload, summary says "one restart survived"); a second crash is a
  loud fail. Proven offline only (37 tests in `tests/test_trade_rehearsal.py`:
  answering fake, each gate refusal, each step refusal, one and two deaths,
  dry run, lock, cleanup); route in `docs/LIVE_TRADE_REHEARSAL.md`, command in
  `proof/trade-caravan-leg/PROOF.md`. Not run against a game — no display here.
- **Trading leg finished offline** (this commit): the six owed items are
  closed offline and live-unproven. `trade_confirm` now verifies the
  approved QUANTITIES both ways from the depot read-back (sold counts
  fall, bought counts rise, a partly sold stack may stay, an unreadable
  count is a refusal), and `act_trade.lua`'s depot probe reads each
  stack size. The rehearsal now drives the real actions: a named refusal
  becomes a row (with the action's evidence), `GameDead` stays a crash,
  and the real probe/screen/job shapes are read (the first version was
  tested only against friendlier fakes, so it could not have passed
  live). The parked `track/depot-plan-radius` audit + live geometry are
  copied in and the clean-base r20/r30 refusal is replayed in
  `tests/test_trading.py`. Item status: 1 offline-proven; 2 offline-proven
  (quantities); 3 offline-proven to the depot read-back (the game's own
  haulers move bought goods on; no stockpile claim); 4 offline-proven
  (flag + 60 s arrival poll); 5 offline-proven (`f4b0b73`); 6
  offline-proven refusal, live state-dependent, escalation r20->r30 not
  built (owner's decision). Tests: focused 215 passed
  (`test_trade_caravan.py` 67, `test_trade_rehearsal.py` 44,
  `test_trading.py` 104; 17 of them new in this commit); full CI-style
  offline suite (`DFH_WIKI_DIR=/nonexistent`, the exact workflow
  command) 7960 passed / 5 skipped / 13 deselected / 1770 subtests,
  rc 0, 340 s; ruff clean. Nothing merged or deployed; nothing was
  pushed at that commit (origin has since advanced to `d764f06`).
- Still open on this branch (not done): merging to main, deploying, and
  every live proof listed above. Suite 7888 passed / 5 skipped / 13
  deselected / 1770 subtests before this scoring change, ruff clean.

## RESUMED ON VM — 2026-12-08 ~12:20 PT (Mikey's order; budget cap: stop at 100M tokens left)

Development back on the VM; live S2 + HAL decider also back on his machine (systemd restarted DF/daemon after the Dec 7 21:38 PT kill; decision 4172, tick 262669, year 340 at 12:21 PT). Normal arrangement: tracks verify on VM scratch, verified merges deploy live under standing approval. store-building-history MERGED `1ccd55b` 2026-12-08 (gate: teardown check DOWN, merge tree identical to branch `d7332a6`, suite 7661 passed/2 skipped/13 deselected, ruff clean; live proof incl. demolished-building persistence + bus completion pos fix). Deploy status recorded in coordinator log. m1-stall-counter-reset MERGED (see below). Scorer/supervisor-user-units/m1-pause-verify remain Mikey's merge/discard decisions.

m1-stall-counter-reset MERGED 2026-12-08 from `track/m1-stall-counter-reset-liveproof` @ `8525087` (rebased name, force-push avoided; old `track/m1-stall-counter-reset` superseded). Live before/after on VM scratch: before stall [1,2,3,4,5,6,1,2] bug reproduced, after [1..8] escalation held. Suite 7665, ruff clean, teardown DOWN. Driver-only change; deployed by pull, no daemon restart needed.

dig-ok1-stone MERGED `afba78d` 2026-12-08 (successor coordinator gate: teardown check DOWN rc=0, branch based on main `eb8a50f`, gate suite 7669 passed/2 skipped/13 deselected exact invocation, ruff clean, merge tree identical to tested branch tree `cb0ec20`). Verdict: stair carves yield no stone by construction (soil floor); deep room yields stone. Two fixes: verify_dig shapes dict tuple keys crashed HTTP json.dumps (now "x,y,z" string keys); deep_column_tile resume tiers stop restart churn carving one soil down-stair per daemon restart (S2 room floor held ten). Live proof on VM scratch, all legs closed. Daemon code — deploy with snapshot-section-starvation.

snapshot-section-starvation MERGED `8158c84` 2026-12-08 (gate: teardown check DOWN rc=0, rebased `392c067` onto `afba78d` clean as `3955168`, gate-worktree suite failed environmentally (fresh worktree, 739 failed); merged-tree suite on main checkout 7685 passed/3 skipped/13 deselected exact invocation, ruff clean, merge tree identical to tested gate tree). Root causes: Attention urgent half uncapped (60 same-briefing items = 14,186 tokens measured) starved Stocks/Buildings/Placement/Jobs/Dig out of the snapshot; cached snapshot had no max age (served at 889.6 s live). Fix: Attention capped 16 urgent + 8 lower, hidden count named, identical briefings once; never-drop core compacts but never drops; cache max age 600 s (snapshot route fresh-collects, prompt route 503 NO_SNAPSHOT/stale), snapshot_age_s on responses, hal_decider worker probes snapshot route to warm a stale cache. Live proof on VM scratch: 29 sections present, flood Attention 877 vs 14,186 tokens, stale cache 503 then refreshed. Daemon code — deploy owed with dig-ok1-stone. README checked at gate: no snapshot-section claims, no change needed. Deploy VERIFIED 2026-12-08 ~13:29 PT: pause 200 (journal max 4207), pull to `7c61ab1`, daemon restarted, health ok df_reachable, resume 200, fresh decision 4213 tick 277085 year 340.

direct-route-tree-dig-verify MERGED 2026-12-08 (gate: teardown DOWN rc=0, suite 7687 passed exact invocation, ruff clean, merge tree identical). Owed check CLOSED: both direct routes (`dig`, `designate_dig`) refuse tree trunks live with the named reason, zero designations, no FellTree queued; legal underground dig still passes. Test-only + proof; nothing to deploy.

daemon-startup-zombie MERGED `ba5e13c` 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7697 passed exact invocation, ruff clean, tree identical). Residual holes after Dec-5 stale-pid fix: squatter HTTP server false-healthy, wrong-state-dir pid file made stop kill another daemon, cleanup edges. All fixed + live-proven before/after on VM scratch. dfh.py — deploy owed with appoint-incidentals.

appoint-incidentals MERGED `329eb96` 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7703 passed exact invocation, ruff clean, tree identical; first gate suite run interrupted by runtime restart, re-run green). All three items real: remote-server.json docs corrected (both keys required if file exists), ui._screenshot no longer silently no-ops (xwd/import/scrot fallbacks, honest False + warning), stale FREEINFERENCE comment corrected. Live-proven on VM scratch. ui.py daemon code — deploy owed. Deploy VERIFIED 2026-12-08: pause 200 (journal max 4236), pull to `093e9cb`, resume 200, fresh decision 4239 tick 283840 year 340.

reload-rpc-port MERGED 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7711 passed exact invocation, ruff clean, tree identical). reload_fort.py gains --df-port/--df-dir/--display (defaults exactly the live stack); missing ./dfhack refuses before killing (exit 5). Live-proven twice on VM scratch incl. kill+relaunch scratch-only. Script-only; ships on next pull, no daemon restart needed.

dfh-status-health MERGED `4907961` 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7719 passed exact invocation, ruff clean, tree identical). `dfh status` relayed raw health/control from the configured port with no identity check: a second state dir on the same port showed running:false beside the first daemon's health.ok:true. Fix: /v1/health carries pid + state_dir identity; status only reports ok for this state dir's own daemon (shape + state_dir + pid cross-check), foreign daemon and non-daemon squatter reported ok:false with the reason named, control only fetched for proven-own daemon. Live-proven before/after on VM scratch (two state dirs, one port, squatter leg). routes_health.py daemon code. Deploy VERIFIED 2026-12-08 ~14:50 PT: pause 200 (journal max 4262), pull to `d3a7716`, daemon restarted (pid 319179, health carries pid/state_dir — new code live), resume 200, fresh decision 4271 after resume. Deploy note: daemon HTTP from the VM fails (egress proxy disconnects, direct connect not permitted) — run the deploy script on his machine via SSH stdin. Two more DF SIGABRTs today (14:16, 14:36 PT; supervisor reload recovered both). Backfill: suggestion-rejection-audit (R3-P2-11) running.

run-end-pause-verify MERGED `b92f4a8` 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7734 passed exact invocation, ruff clean, tree identical). m1_driver run-end/resume pause verification was a 15 s read starved behind rpc_lock during a collect (31.9-79.7 s measured on mature scratch fort), warn-only, rc left 0. Fix: one PAUSE_TIMEOUT_S=120 for pre-flight/resume/run-end, 180 s whole-sequence budget, distinct verified_paused/verified_unpaused/unverifiable verdicts, re-pause retry, rc 0->1 when pause unverified, exit quicksave only on verified_paused. Live-proven before/after on VM scratch (old read timed out twice inside collects; new verified_paused in 47.16 s inside a 49.16 s collect; dead-port unverifiable; CLI end-to-end rc 0). Supersedes parked track/m1-pause-verify `94cf753` (warn-only, fake-daemon proof) — Mikey decision item closed by this merge. Driver-only; ships on next pull, no daemon restart.

suggestion-rejection-audit MERGED `9158c12` 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7747 passed exact invocation, ruff clean, tree identical; gate moved track's root PROOF.md/SELF-REVIEW.md into proof/suggestion-rejection-audit/ and restored root versions). R3-P2-11 CLOSED: rejection trail mostly existed (validator/planner/loop-blocked rows durable in journal.db, REJECTED feedback lines) with four holes — daemon_events had no HTTP/MCP read path (/v1/journal decisions only), parse_model_reply silently skipped junk, _validate dedup silently dropped duplicates, external-decider inbox overwrite vanished. Fix: GET /v1/journal?event_kind=/?events=1 + MCP journal source=events, on_drop journaling, dedup journaling, hal_decision_replaced event naming dropped actions. Live-proven before/after on VM scratch incl. pre-restart rows queryable after daemon restart. Daemon code. Deploy VERIFIED 2026-12-08 ~15:13 PT: pause 200 (journal max 4283), pull to `36049ec`, restart, health ok df_reachable, resume 200, fresh decision 4288 after resume. Backfills running: ra3-advance-clock (RA-3), diary-quality-regression (R3-P1-4). navigate-embark-guard finished, gate next.

navigate-embark-guard MERGED `d107b28` 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7752 passed exact invocation, ruff clean, tree identical). navigate_to_embark_screen had no guard for a fort-bearing DF copy: hand-launched DF on a dirty copy hit "Continue Playing" first and the function pressed Down past it. Fix refuses honestly in two layers: df_dir given (all three script callers now pass it) refuses before any key if a save dir holds world.sav, malformed/missing df_dir refuses by name; df_dir omitted, a probe Return landing on the load screen Escapes to title and refuses. Root cause found live: SCREEN_LOAD never matched (top viewscreen is a generic wrapper, loadgamest is its parent) — _screen_name now walks to the first specific viewscreen_* type. Live-proven on VM scratch: dirty copy refused both ways, screen left at title, no fort loaded; clean copy navigates to choose_start_sitest. Embark/script code, daemon does not import it; ships on next pull, no restart.

ra3-advance-clock MERGED 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7756 passed exact invocation, ruff clean, tree identical). RA-3 CLOSED as ALREADY-FIXED: _advance_clock transport failure propagates as HTTP 503 RPC_ERROR / URLError, all three run() callers log run_end and return 1, no clock_advance summary claims an unread tick, exit pause verification still runs. No retry by design (mid-slice failure is ambiguous; re-posting risks double-advance; run is --resume-able). Live-proven on VM scratch: DF SIGKILLed mid-advance, driver exited rc 1 in 0.2 s, no traceback, zero records after run_end. Added 4 regression tests pinning all call sites (the one real gap). Tests-only; nothing to deploy.

diary-quality-regression MERGED 2026-12-08 (gate: no scratch needed, offline feed->validator proof; branch history contained already-merged Dec-4 commits, coordinator cherry-picked the one new commit onto main; suite 7768 passed exact invocation, ruff clean, tree identical). R3-P1-4 second pass: validator never read recent_entries, and stock/count leads + banned closes passed (all seven degraded cases PASS on base). _check_entry_shape now rejects stock-level and static bare-count leads with no named dwarf, verbatim sentence repeats within the entry or copied from recent_entries, and summary/vow/drink-zero/stock-level closes; numbered/material/named-count leads and stock-change closes pass; malformed feeds never crash. Diary still paused on live S2, cutover pending Mikey's word — this only hardens the validator. diary.py daemon code; deploy with next daemon merge (diary paused, no urgency).

wiki-export-dependency MERGED 2026-12-08 (gate: no scratch, offline vs real export; rebased onto main, suite 7778 passed exact invocation, ruff clean, tree identical). R3-P1-2 CLOSED: wholly-missing export was already a named 503, but missing venv python (hybrid default) and timeouts escaped as 502 RPC_ERROR, malformed rc-0 output passed through/crashed prefetch, briefing failures were swallowed into a lifetime-cached wiki: [] (cache-poisoned even after export returned), and title mode never worked vs the real dfq CLI (fixture hid it). Fix: WikiUnavailableError on every absence path, shape-validated output (empty results = no match only), briefing wiki_unavailable verdict with 300 s failure cache that heals, assembler renders an honest unavailable line, title parses real dfq lines, SETUP.md documents the optional export + DFH_WIKI_DIR. No bundled fallback (repo corpus is a 14-page fixture; FTS is the degraded path). Daemon code. Deploy VERIFIED 2026-12-08 ~15:45 PT: pause 200 (journal max 4311), pull to `c164af7`, restart, health ok df_reachable, resume 200, fresh decision 4315 after resume (also carries diary validator).

ra1-weather-combat-dup MERGED 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7780 passed exact invocation, ruff clean, tree identical). RA-1 CLOSED: snapshot/bus/day-events/diary paths already deduped, but observe.render_text printed announcements and reports verbatim — every announcement twice, second copy under "Combat reports" (live scratch: lists identical 4==4 then 6==6 incl. WEATHER_BECOMES_RAIN). Combat block now shows only reports not already announced, not weather/season (assembler type-first rule), not repeats; malformed dropped. No genuine combat on scratch (stated); combat-still-prints pinned offline with live-shaped records. observe.py; deploy with next daemon merge.

ra2-just-arrived-baselines MERGED 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7783 passed exact invocation, ruff clean, tree identical). RA-2 CLOSED: same-year just-arrived ageing was correct, but ages were bare year_tick subtractions wrapping at the year boundary — a late-December arrival read "It just arrived." into the next year and never aged out of attention; future-dated rewind records did the same. attention.py now computes absolute age (year*403200+year_tick), drops age>window or age<0, names the arrival's own date, cohort keys on year. Live-proven on VM scratch incl. daemon-restart leg (no baseline just-arrived after restart). Daemon code. Deploy VERIFIED 2026-12-08 ~16:07 PT: pause 200 (journal max 4329), pull to `e5bb731`, restart, health ok df_reachable, resume 200, fresh decision 4334 after resume (also carries observe RA-1).

trade-screen-route MERGED `0bb9403` 2026-12-08 (gate: teardown DOWN rc=0, rebased onto main, suite 7794 passed exact invocation, ruff clean, tree identical). R2-5 partial: broker appoint rule 3b — known-absent broker + TradeDepot present proposes ui:appoint_noble (first sane citizen), daemon tri-state broker presence threaded through tick/decide/safety-net. Two live-found fixes: appoint starvation (aging floored every deferred decision at effective P1, aged P4 production preempted manager/broker every tick; sort now effective, static priority, domain) and ui.df_window_id stripped LD_LIBRARY_PATH so extracted xdotool could not load libxdo (every appoint failed "no window"). Live-proven on VM scratch: depot #10 built, manager ok=1, broker appointed ok=1 (äs Oslanlumash, TRADE holder verified), honest tradegoods refusal with no caravan. Trading still owes: caravan leg entirely (trade-screen entry/selection/confirm, buy/sell, move-goods, request-trader), depot-plan radius-20 refusal on clean base (sites at 30; parked track depot-plan-radius), agreement plan presentation, catalog route for appoint_noble. Daemon code — deploy owed.

CI FIX `96c6bd0` 2026-12-08: main Offline tests red since wiki merge — two TestWikiUnavailable tests mocked subprocess.run without patching DFQ/WIKI_DIR, so CI (no export) raised "query tool not found" before the mock; third test had same latent flaw passing for wrong reason. All patch to wiki fixture now. Verified DFH_WIKI_DIR=/nonexistent full offline invocation: 7793 passed/3 skipped. Lesson: gate suite must run CI-simulated (no local export) for environment-dependent tests; local green shipped this.

## WIND-DOWN — 2026-12-08 ~16:23 PT (Mikey: "wrap up development. I'll continue it locally")

Development continues locally on Mikey's machine from origin/main. No VM coordinator successor. Final merges this session: store-building-history, m1-stall-counter-reset, dig-ok1-stone, snapshot-section-starvation, direct-route-tree-dig-verify, daemon-startup-zombie, appoint-incidentals, reload-rpc-port, dfh-status-health, run-end-pause-verify, suggestion-rejection-audit (R3-P2-11), navigate-embark-guard, ra3-advance-clock (RA-3 already-fixed), diary-quality-regression (R3-P1-4), wiki-export-dependency (R3-P1-2), ra1-weather-combat-dup (RA-1), ra2-just-arrived-baselines (RA-2), trade-screen-route (R2-5 partial: broker appoint), loop-detector-intervention (R2-1/LP-6: loop blocks rebuilt from journal across restart; gate suite 7799 CI-simulated, merge `7922f03`). CI: Offline tests went red at the wiki merge (tests assumed local export); fixed `96c6bd0`, verified green on GitHub run 48196937103 (Offline) + 48196937381 (Lint) at `a7cca2a`; final HEAD CI confirmed green (below). Gate lesson: run environment-dependent tests CI-simulated (DFH_WIKI_DIR=/nonexistent) — local green shipped the break.

Parked branches (pushed, NOT merged; pick up cold from proof files):
- `track/clean-machine-rehearsal` @ `cac24b6` (R2-9): README/SETUP made followable from fresh clone + embark.py DFHACK_PORT/gen-timeout fixes, suite 7784 green on branch. NOT proven: embark->observe->daemon health/snapshot end to end (world gen killed at wind-down ~12 min in). Next: fresh clone of branch, follow README literally, let embark --full finish, run documented observe/start/health/snapshot, record; consider generate_world DFHACK_PORT fix (gen DF listens on 5000 regardless of --port — collides with a live fort); then merge. Proof: proof/clean-machine-rehearsal/proof/df-clean-exit/PROOF.md on branch.
- `track/depot-plan-radius` @ `3a0c441` (proof-only, no product code): audit + live geometry done. Finding: no legal depot site exists on clean base (r30 rects placement-verified but wagon/inside refused); r20 refusal is state-dependent. Next: reproduce daemon refusal, escalate _derive_depot_plan search r20->r30 with probe_budget>=30, tests, live proof; do not use radius 40 until empty-render explained. Exact steps in proof/depot-plan-radius/proof/df-clean-exit/PROOF.md on branch.
- Older parked, still Mikey's calls: scorer `f66b593` (track/year-run-336), supervisor-user-units `c88eb9d`, m1-pause-verify superseded by run-end-pause-verify merge. Crop-set keystroke decision and hal-diary-writer cutover still pending Mikey's word. Diary still paused on S2.

Live fort S2 at wind-down (~16:28 PT verified): DF + daemon active, decision 4353+, year 340, HAL decider steering. Crash mode accelerating: 12 SIGABRTs retained today (13:06-16:24 PT), interval shrunk to ~8-11 min since 15:14; supervisor reload recovers each time, tick rollbacks lose game days. Parent/Mikey handle fort/decider/crons from here; coordinator changed no daemon config and stopped nothing. Deploy state: FINAL deploy VERIFIED 2026-12-08 ~16:54 PT — pause 200, pull to `cef1f40`, restart, health ok, resume 200, fresh decision 4382 after resume. Fort left on final HEAD; nothing merged-but-undeployed. CI at cef1f40 green: Offline 48198815872, Lint 48198815673.

## WIND-DOWN — 2026-12-07 ~07:35 PT (development local on Mikey's machine via Freebuff)

Mikey is taking development local on his own machine using Freebuff, same as the Dec 5 handover. The VM-side coordinator stops here; no successor was spawned. **Local AI takes over from this file.** Phase 2 (VM-side, parent order 2026-12-06 ~22:46 PT) is over.

- **At wind-down: HEAD = origin/main = `ef311ec` (324 merges, verified on origin); superseded 2026-12-07 ~07:37 PT by the deploy pull to `903cf09`.** Last merge: lp21-shared-helper `ef311ec`. Working tree clean; no uncommitted work on the VM.
- **Deploy queue: SIXTEEN items — DEPLOYED at handoff 2026-12-07 ~07:37 PT (pull to `903cf09`, daemon 38421 — both confirmed 16:53Z; process code not re-read).** Historical wind-down text follows (his machine was asleep, suspended ~23:10 PT Dec 6; live S2 + year-run-336 paused with it; the "do NOT deploy/do NOT wake" instructions are historical): edem-chain-gap (`ea2da26`), ghost-slab (`b8da10a`), labor-token-guard (`9750820`), insane-dwarf-labor (`dd1141f`), snapshot-pre-tick-guard (`0ce26dc`), craft-futility-journal-memory (`cff935d`), completed-ids-misbucket (`2457e4c`), insane-dwarf-other-selectors (`029fa68`), brewable-units-reasons-kitchen-names (`f4b2eb9`), ghost-slab-chain-stone-zero (`f53e153`), insane-holder-counts (`253ada4`), suggest-food-branch-slab-route (`42ff7c8`), insane-stress-relief-has-labor (`fcec097`), insane-idle-holders (`4bbe63f`), insane-suspended-job-probe-origins (`e7626f3`), lp21-shared-helper (`ef311ec`, pure refactor, no Lua). The insane-dig-allowed merge (`332fb26`) added nothing to deploy (tests-only). **Proof correction 2026-12-07:** 3500/3501 predate `daemon_stopped` (15:38:05.247Z); first new-daemon decision is **3502** 15:42:52Z.
- **On wake (before anything else):** deploy the sixteen queued items live (pull on his machine, restart the daemon per the standing procedure, verify fresh decisions); resume the year-run-336 driver with `--resume` (NOT a fresh start — driver dead since ~04:44 UTC Dec 6, tick_no 58, "model failed 5 ticks in a row"; daemon 3754188 + DF 3754082 healthy, paused with the machine); re-verify the live S2 daemon (4173086, code `6594e37`) and DF came back healthy; quicksave S2 live proof + stall re-measurement for H2's 1800 s step. **[SUPERSEDED 2026-12-07 ~16:50Z: the 16-item deploy is done; the year-run resume needs `--model deepseek-v4-flash-0731`; live S2 daemon is 38421. See Current state.]**
- **Live fort state (last verified before sleep):** S2 Mörulethad, year 338, tick ~386206, decisions through 3477. Food recovering but fragile (85–87 total, rising ~4.4/day at last decider reads ~22:36 PT Dec 6); drink ~422–583 (fine). Population ~24–27 citizens, ghosts 19. Manager appointed (Kib Rakustzim, decision 3147) with an assigned office (chair #47, decision 3242); manager orders create ok=1, but orders #202–#207 sat unvalidated/unworked and **no cooked meal from the new orders is verified yet** — the key thing to watch. The only PrepareMeal job in the snapshot remains the ancient stuck job_16360. Crash count 24 verified (all hash 9cafe43d50bed392); crash-cluster fix live soak: 24 h zero-live-SIGABRT bar runs from the 15:23 PT Dec 6 deploy. HAL was the live decider at wind-down (cutover Dec 6, temporary); diary PAUSED. HAL's live state is in "S2 decider — canonical state" under Current state.
- **Parked branches (pushed to origin, NOT merged — each is partial by the uniform bar, live proof owed; pick up in this order):**
  1. `track/m1-stall-counter-reset` @ `c2e7bf1` (base 126b781) — R2-25, bug REAL, fix applied, offline-proven (4 new tests in `tests/test_m1_driver_stall_counter.py`, suite 7627 on its base, ruff clean). The bug, pinned: the fallback reset sat after the try/except, so a fallback attempt that RAISED reset `stall_ticks` to 0 though nothing executed; the fix moves the reset inside the try, after the completed daemon call. **Still open: the live before/after.** The scratch stack is torn down; successor needs a fresh scratch stack plus re-running `stall_run.py --driver before/after` (~3 min each) and comparing idle_tick stall sequences (the before-run died at tick 1 on a `_tick_rate` AttributeError — runner patched, not re-run live; the still must be rebuilt). Then gate (rebase + full suite) and merge.
  2. `track/store-building-history` @ `5464ef4` (base 126b781) — R3-P1-1, implemented in code, offline-proven (suite 7644, 15 new tests, ruff clean). Scope finding: "Carpenters unmapped" is stale/refuted; the one real consumer is the diary's workshop map, which read M1 run logs only, so live-loop-built workshops never appeared. Built: `building_history` table in the store + `workshop_map_from_store` in day_events.py; diary feed unions the store map with the run-log map. **Still open: the live scratch-fort leg never ran** (stack reached GUARD 1/2 OK, no workshop built before wind-down). Still to prove: build a carpenter's workshop via the harness → store history row with subtype `Carpenters` and build-day first-seen → diary feed `workshops` for that day contains it while the run-log map misses it → a completion at its centre names the carpenter's workshop. Demolished-building persistence also unproven live. Then gate (rebase + full suite) and merge.
  3. `track/dig-ok1-stone` @ `d3eb646` (base 53b7ec7) — PARTIAL, no code changes (proof scripts + PROOF.md + SELF-REVIEW.md only). Verdict: the gap as framed is NOT a false ok — the (92,96,64) down-stair carves the SOIL room floor, which yields no stone by construction; `dig_to_completion` verified the terrain change honestly; merged `ab5fc24` does not cover this shape. **Still open: the up-stair follow-up dug ok=1 in 4.2 s yet stone stayed 0** (boulder uncounted, stocks lag, or up-stair carves yield nothing — unexplained); the deep-room leg (bulk stone) was NOT run. Side findings, not attempted: HTTP dig results unserializable for stair modes (`verify_dig` tuple-keyed `shapes` → `json.dumps` TypeError → client sees `RPC_ERROR`; daemon path unaffected); hypothesis that `deep_xy` is memory-only so each daemon restart re-derives the nearest floor tile and the stage resets to deep_stairs (fits 10 carved down-stairs + no deep room + 36 S2 daemon restarts Dec 6, no restart-cycle test run). Pick up by running the deep-room leg and the up-stair stone accounting first.
- **All VM scratch stacks are DOWN** (verified by PID identity at wind-down: dig-ok1 DF 64459 / Xvfb 64446 gone, ports 5020/8805 free; m1-stall-counter DF 77679 / Xvfb 77664 / daemon 78135 gone, ports 5001/8770 free; store-building-history DF 80560 / Xvfb 80547 / daemon 81283 gone, ports 5021/8797 free; `/tmp/.X11-unix` empty). No track agents running.
- **Still blocked / owed (unchanged):** hal-diary-writer deploy BLOCKED (execution-risk notice / pull-check hash bug; diary cutover still owed; next deploy must compare full hashes); freepi-fallback-alias gate still blocked pending parent clearance; crop-set keystroke decision still pending from Mikey (do not re-ask unprompted); farm root cause stands (PlantSeeds completes, no plant created — UI crop-set struct diff is the only known fix route, gated on that decision); M1 day live proof NEGATIVE (closed as a negative, not passed); year-tier proven still owes the year run (driver dead, resume on wake). Completion estimate delivered to Mikey 2026-12-06 ~16:33 PT: 60% — do not contradict or silently revise it.
- **Coordinator log:** `~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/coordinator-log.md` (complete through this wind-down). Briefs for the parked branches: `hidden_files/dig-ok1-stone-brief.md`, `hidden_files/m1-stall-counter-reset-brief.md`, `hidden_files/store-building-history-brief.md`. Repo coordination copy: `~/workspace/df-agent-harness/` (VM); his machine's repo is `~/urist`.

## Current state (year-run/decisions refreshed 2026-12-07 ~11:16 PT / ~19:16 UTC; other lines retain their stated timestamps)

- **DIRECTION — HAL as the live-loop decider (Mikey, 2026-12-06 ~08:34 PT, top priority):** stop using FreeInference and Free Pi as the live loop's LLM provider. HAL drives the fort himself going forward; the decider becomes HAL, not a DeepSeek call. Design: `hidden_files/hal-decider-bridge-design.md` — Shape B, async inbox, decider never waits (the loop keeps ticking on the rule engine; HAL steers it when a fresh HAL decision is waiting; ~25–50% of ticks at a 5-min worker cadence to start). Build track `hal-decider-bridge` is DONE, MERGED `2bedeaa`, DEPLOYED, and CUT OVER (2026-12-06 ~10:50 PT): config `decider: "external"`, `diary_enabled: false`, daemon 2930482; decider cron `urist-hal-decider` (5 min) was the original setup — **who posts now is in "S2 decider — canonical state" under Current state.** **HAL's decisions (2026-12-06 ~09:46 PT): (1) APPROVED Shape B, async inbox, decider never waits. (2) Diary at cutover: PAUSE diary writes (GAP markers) and build the HAL diary writer as the immediate follow-up track — no DeepSeek carve-out. (3) Interim: keep the DeepSeek decider live until cutover; do not flip to rule-only now. (4) Decider cron cadence: 5 min to start.** First-hour status: cron visit 1 (10:58:53 PT) SUCCEEDED — decision posted (manager_order_create PrepareMeal x10, designate_gather [182,82,65,191,92,65], tick 19384, loop 2) — but the designate-dig deploy's daemon restart DROPPED it from the inbox (restart drops the inbox, by design) before any tick consumed it. Visit 2 (~11:04 PT) FAILED — fetch timed out on GET /v1/snapshot twice; no decision posted; loop rule-only. The snapshot endpoint hangs during post-restart initialization after a DF reload — DIAGNOSED 2026-12-06 ~11:18 PT: the worker's 30 s fetch timeout vs a cold collect that takes minutes (first post-restart tick: resume 19:03:28 UTC → first decisions 19:14:27 UTC). Visits 11:04/11:08 PT timed out; the 11:13 PT visit succeeded once the cache was warm. The loop was never wedged that time. **First HAL rows landed: 2923, 2924 (19:14:27 UTC, tick 15686), 2926, 2928 (19:17:43/19:18:31 UTC, tick 18809), decider `hal`, mixed with rule/safety_net rows — the designed Shape B mix. Early share 4/6, last-20 share 4 hal / 16 rule (20%).** The worker-timeout fix is MERGED `2668366` (Phase 2 gate, suite 7437, ruff clean): `fetch` polls the lock-free prompt route and waits out the cold cache within a 240 s budget; worker-side only, no daemon restart needed — it ships when the repo on his machine is next pulled. Rollback any time by flipping config back to `llm`. The HAL diary writer is MERGED `59d29f6` — the daemon restart blocked by the execution-risk notice has now happened by parent decision (daemon 3078048 on `59e36b2`, restarted 12:26:24 PT), but the diary cutover itself (config `diary_writer: "external"`, diary cron 15 min) is still pending parent clearance; diary remains PAUSED (`diary_enabled: false`, `diary_writer: "llm"`). Appoint-manager-window is MERGED `59e36b2` and its fix is LIVE in the window (see Implemented) — the cook chain unblock is now one appoint attempt away. The diary writer is a SECOND FreeInference consumer in the live loop (`daemon.py` `_write_diary_entry` uses `FreeInferenceClient("deepseek-v4-flash")`) — named in the design, decided separately. **Scope (Mikey, 2026-12-06 ~08:45 PT): temporary
  trial, "just for a while" — not a permanent switch. The provider path stays intact; do not
  rip out the provider code. The trial ends by flipping config back to `llm`.**
  **S2 decider — canonical state (as of 2026-12-07 17:33:38Z):** `decider: "external"`; the rule engine runs every tick and HAL overrides only when a fresh decision waits.

  | Producer | Host / process | Observed cadence | Last observed fetch | Last observed post |
  |---|---|---|---|---|
  | SSH | `muse` (100.64.18.32) -> `sshd-session: mikey@notty` -> `fish -c` -> `.venv/bin/python scripts/hal_decider.py` | ~5 min (2 verified visits: 17:19:00Z, 17:24:00Z) | 17:24:00Z | none observed |
  | Local Freebuff | bun orchestrator PID 1929 -> `fish -c` -> `.venv/bin/python scripts/hal_decider.py` | not established; events 17:06:35Z (post), 17:09:02Z (fetch) | 17:09:02Z | 17:06:35Z |

  **Identity:** `POST /v1/decider/decision` authenticates only by bearer token; the daemon keeps no access log (`Handler.log_message` is a no-op) and the journal carries only `decider='hal'` (no source/route/client field), so the daemon cannot name the submitter.

  **Fallback:** the one-slot inbox returns to the rule engine on empty (`no_hal_decision`), stale (>2 loop ticks, `hal_decision_stale`) or invalid (`hal_decision_invalid`) decisions; the fort never stalls and rule play continues indefinitely.

  **Mix (as of 2026-12-07 17:33:38Z):** 22% hal since 16:00Z (17/77), 29% since 16:48Z (11/38), 35% since 17:00Z (9/26), 13% since 17:19Z (2/16); latest HAL **3624/3625** at 17:28:07Z; latest overall **3630** at 17:32:07Z (rule). The fort is **rule-first with intermittent HAL override**; the poster is **unsupervised** (no local unit/timer/crontab).

  **Snapshot, not a live gauge:** rows keep arriving; the producer table and mix are a snapshot at the timestamp above, not a live gauge. The 3624/3625 rows at 17:28:07Z are unattributed; a `HAL-activity.log` entry at 17:31:38Z says "post", but its producer and HTTP result were not observed; a `HAL-activity.log` visit at 17:28:58Z is likewise unverified as to parent.

  **Provenance and open questions:** the SSH address came from `ss`; journald recorded no `sshd` entries, so it is not corroborated by an auth log. The remote `muse` scheduler was not inspected; the claim is local-only. Which producer wrote any specific row remains unproven.

- **Live fort:** S2 **Mörulethad** (aquifer scenario, seed 110276,
  region 7, gen2 save `gen2-region7-00332-01-15`) on Mikey's machine
  (100.73.234.47, Tailscale). Daemon HTTP `100.73.234.47:8766` (Tailscale bind; `127.0.0.1:8766` refuses), DFHack RPC 5000,
  Xvfb :99, DF `/home/mikey/urist/third_party/df_47_05`, repo
  `/home/mikey/urist`, state dir
  `/home/mikey/.config/df-agent-harness-scratch-s2`.
- **Daemon:** healthy, pid **38421** (unit MainPID 38421, ActiveState=active, NRestarts=0 at 16:53Z; restarted at the 2026-12-07 ~07:37 PT handoff deploy, code `903cf09` per handoff — process code not re-read; previous 4173086 on `6594e37` is superseded). `/v1/health` 200 at `http://100.73.234.47:8766` 16:53Z, `df_reachable: true`; config `loop_paused: false`. **Decider config `external`** — HAL's worker state is in "S2 decider — canonical state" under Current state; the DeepSeek decider is idle; the FreeInference/Free Pi provider chain is untouched in the tree for the flip back. **Diary writing PAUSED** (`diary_enabled: false`, `diary_writer: "llm"`) — the HAL diary writer is MERGED `59d29f6`; the diary cutover (config flip + diary cron) is still pending parent clearance. Thinking ON on decision calls;
  max_tokens cap 8192, budget 90/75/15. The deploy proof is historical (then-latest 3477, tick 386206, rule, at 1796626560 on daemon 4173086, after the deploy resume at 1796626303; fresh decisions 3458–3477 landed with timestamps after the resume). **Deploy proof correction 2026-12-07:** 3500 at 15:38:04.523Z and 3501 at 15:38:05.230Z both predate `daemon_stopped` 15:38:05.247Z; the first decision after `daemon_started` 15:38:08.333Z is **3502** at 15:42:52.030Z (rule, ok=1). The pause never landed on that deploy (401), so that deploy has no `daemon_loop_resumed`; the 15:50:40/15:50:49 pause-resume is separate. When a pause does land, freshness is timestamp-after-`daemon_loop_resumed`, not id-above-pause-max. **HAL status:** see "S2 decider — canonical state" under Current state. The frozen-tick guard engaged 16:41:57Z (tick 136717133, 606s) and disengaged 16:48:34.739Z (tick 136720252); not a decider fault.
  **WIND-DOWN (parent order 2026-12-06 ~22:46 PT):** his desktop suspends (SUSPEND via KDE PowerManagement, not hibernate) on the coordinator's clean-point report; the live daemon + DF pause with the machine and resume on wake. No deploys during wind-down (edem-chain-gap deploy owed on wake). Development relocates to the VM (Phase 2): VM worktrees under `~/workspace/df-agent-harness`, VM scratch stacks; the VM stack target is DISABLED — use recover.sh + install-supervisor.sh if the VM DF stack needs restoring, and verify a VM scratch DF comes up before relocating a track onto it.
  **Year-run-336 — SUPERSEDED SNAPSHOT (2026-12-07 ~16:56Z; canonical record below at 19:29Z).** Worktree `/home/mikey/urist-worktrees/year-run-336`; daemon 8790, DF RPC 5005, Xvfb :105, state dir `/home/mikey/urist/scratch/year-run-336/state`. Driver **84908** alive at tick 91 (snapshot tick 178593, 125-06-09); tick 89 `model_turn` succeeded at 16:55:03Z with 4 actions, tick 90 failed at the cap at 16:56:49Z (consecutive 1), and tick 91's snapshot is at 16:56:58Z. It MUST be resumed with `--model deepseek-v4-flash-0731`: the default resolves to `deepseek-v4.1-flash` → `1017`, which Free Pi serves as `0731` and kills with `model_mismatch`; the `run_resume` row's `model` field is the original 1017, but live `model_call` rows are 0731 — trust those. The flake is unchanged: five consecutive no-content completions at the 8192 cap end the run; live rows 81–83, 88, and 90 read `finish_reason='length', completion_tokens=8192, reasoning_tokens=8192`. **Uncommitted diagnostic edit:** `scripts/m1_driver.py` no-content raise now records `finish_reason` + `reasoning_tokens`; proven live and by canned replay; `git status` shows only `M scripts/m1_driver.py` at 16:55Z; no commit. **601-tick gap:** a failed SYNC relaunch killed the driver after tick 80's quicksave; the game advanced 175910 → 176511 before the pause guard caught it; the last `run_resume` (16:37:47Z) records `prev_last_tick 175910 → resume_tick 176511, tick_gap: 601`. Rollback to checkpoint `region2-00125-04-01-00125-06-07` (tick 175910; world.sav 11,666,868 bytes) is **blocked by design**: `load_resume_state` takes `last_tick` as the max (178593 at tick 91) and `run()` refuses a backward tick; `TestResumeDriverRun::test_resume_refused_on_rewind` passes (rc=2, log unchanged). A clean rollback needs an explicit rollback event + parser support (resume-semantics change, not authorized) or a log fork (not recommended). **Previous record (superseded):** driver 4002605 died 04:44:37Z at tick_no 58, game tick 162794, five consecutive 8192/no-text failures; daemon 3754188 + DF 3754082 + Xvfb :105 were up.

  **Year-run-336 — SUPERSEDED SNAPSHOT (verified 2026-12-07 19:16Z / 11:16 PT; canonical record below at 19:29Z).** Worktree `/home/mikey/urist-worktrees/year-run-336`; daemon 8790, DF RPC 5005, Xvfb :105, state dir `/home/mikey/urist/scratch/year-run-336/state`. Driver **PID 202808** alive. Invocation: `--resume logs/m1-year-run-336.jsonl --daemon-url http://127.0.0.1:8790 --state-dir /home/mikey/urist/scratch/year-run-336/state --model deepseek-v4-flash-0731`. Last `run_resume` **18:11:43Z** recorded `prev_last_tick 221372 → resume_tick 221372, tick_gap 0`; its `model` field is the original `deepseek-v4.1-flash-1017`, while live `model_call` rows are `deepseek-v4-flash-0731` — trust the live calls. Snapshot decision tick **176**; last clock game tick **234634** at 19:16:24Z; last snapshot game tick **234253** at 19:14:50Z, date **125-07-28**. Fort at that snapshot: **18 citizens (10 idle, 2 wounded), 31 animals, 0 hostiles, 57 active units; drink 240, food 78 total (edible raw 72), wood 73, stone 6**. Observed cap-failure rate: **16/57 model calls (28.1%) since the 18:11:43Z resume were 8192-token no-content failures; 41/155 (26.5%) across the whole log**. Last failure tick 175 at 19:14:37Z, consecutive **1**. The self-describing five-failure exit is implemented in the worktree's `scripts/m1_driver.py` (tick/tick_no on the `run_end`) but remains **unproven live**: no five-failure exit has occurred in this segment. The earlier 601-tick gap and the rollback block are recorded in the superseded snapshot above; no rollback was attempted in this pass.

  **Year-run-336 — CANONICAL RECORD (verified 2026-12-07 19:29Z / 11:29 PT; exit event below at 19:33:23Z).** Worktree `/home/mikey/urist-worktrees/year-run-336`; daemon 8790, DF RPC 5005, Xvfb :105, state dir `/home/mikey/urist/scratch/year-run-336/state`. Last driver **PID 202808** (exited at 19:33:23Z; see the event below). Exact documented invocation: `cd /home/mikey/urist-worktrees/year-run-336 && /home/mikey/urist/.venv/bin/python scripts/m1_driver.py --resume logs/m1-year-run-336.jsonl --daemon-url http://127.0.0.1:8790 --state-dir /home/mikey/urist/scratch/year-run-336/state --model deepseek-v4-flash-0731`. The last `run_resume` before the exit was **18:11:43Z** and recorded `prev_last_tick 221372 → resume_tick 221372, tick_gap 0`. The log is multi-segment; the `run_end` count is authoritative in the log. In that segment, the model on the wire was `deepseek-v4-flash-0731`, while that resume row records the original `deepseek-v4.1-flash-1017`; trust the live `model_call` rows. In the last resumed segment (18:11:43Z to the exit), cap failures were **25 of 99 model attempts (25.3%)**, where attempts count `model_call` plus `model_failure` rows; the five-consecutive-failure rule is unchanged (no retries, no cap change). The self-describing five-failure `run_end` (current game tick and `tick_no`) is implemented in `scripts/m1_driver.py`; its first live proof is the dated exit event below, and the log is the authority for whether and how the run ended. The document header's ~20:10Z timestamp records this board update, not a run event; the run facts here were verified at 19:29Z and the exit is dated below.

  **Year-run-336 — EXIT EVENT (2026-12-07T19:33:23.944418Z).** The driver exited on the five-consecutive-failure rule. Verbatim `run_end` row:

```json
{"ts": "2026-12-07T19:33:23.944418+00:00", "tick_no": 188, "kind": "run_end", "reason": "model failed 5 ticks in a row", "tick": 236620}
```

This is the **first live proof** of the self-describing exit: the row carries both `tick: 236620` and `tick_no: 188`; the previous nine `run_end` rows carried `tick_no` but no `tick`. The log is the authority for any later event.

  **Live read — run this from any directory; it prints the last `snapshot` row and the `model_call`/`model_failure` counts after the latest `run_resume`:**

```sh
cd /home/mikey/urist-worktrees/year-run-336 && /home/mikey/urist/.venv/bin/python - <<'PY'
import json
from pathlib import Path
rows=[json.loads(line) for line in Path("logs/m1-year-run-336.jsonl").read_text().splitlines() if line.strip()]
resume=max((r for r in rows if r["kind"]=="run_resume"), key=lambda r:r["ts"])
after=[r for r in rows if r.get("ts","")>resume["ts"]]
last_snapshot=[r for r in rows if r["kind"]=="snapshot"][-1]
print("last_snapshot:", json.dumps(last_snapshot, ensure_ascii=False))
print("after_resume model_call:", sum(r.get("kind")=="model_call" for r in after))
print("after_resume model_failure:", sum(r.get("kind")=="model_failure" for r in after))
print("after_resume cap_failure:", sum(r.get("kind")=="model_failure" and "finish_reason='length'" in str(r.get("error","")) and "completion_tokens=8192" in str(r.get("error","")) for r in after))
PY
```


  **Year-run-336 scorer change set (verified 2026-12-07 19:16Z; committed 20:10Z on `track/year-run-336` as `f66b593`).** The track branch has **8 changed files (612 insertions, 20 deletions), not merged**: `scripts/m1_driver.py` (finish_reason/reasoning_tokens on no-content failures; self-describing failure `run_end` carries current game tick/tick_no), `src/dfagent_harness/scoring.py` (segment-aware model/elapsed/in-progress scoring; post-`run_end` end-record attachment; removes `idle_ticks_total_observed`), `evaluation.py` (in-progress validity and manifest model), `year_tier.py` (in-progress winter/validity), and tests `test_scoring.py`, `test_evaluation.py`, `test_year_tier.py`, `test_m1_driver_helpers.py`. On the real fixture and a driver-order synthetic completed run, the worktree scorer matches the untouched main checkout **field-for-field**: `Score.to_dict` 11/11 fields, `run_summary` 20/20; fixture composite **90.3 / 90.3**, synthetic **92.8 / 92.8** (synthetic population 7→10, wealth 6000). Frozen live log: model 0731, days 102.84, `end_reason in progress`, validity `in_progress`, idle 0, population 11→11, wealth `None`; source keys present. Full offline suite **7314 passed, 2 skipped, 13 deselected**; ruff clean; committed as `f66b593`, not merged. No live driver/daemon restart was performed for this change set.

  **Supervisor user-unit change set (verified 2026-12-07 21:05Z; committed and pushed on `track/supervisor-user-units` as `c88eb9d`, unmerged as of this record).** Eight files: the five `systemd/user/` units for the S2 stack, `scripts/install-supervisor.sh` (`--user`/`--dry-run`, checkout-root refusal, user unit list read from the target's `Wants=`), and `tests/test_supervisor_s2.py` / `tests/test_fort_watch.py`. Offline-proven: the `--user` branch copies all five units and is idempotent in a throwaway HOME with a fake `systemctl`; a worktree checkout is refused; VM/local unit fields match after path normalization (mutation-tested for `RestartSec` and `Wants` drift); watcher recovery argv is `systemctl --user`; focused 19 passed, full offline suite 7656 passed / 3 skipped / 13 deselected / 1708 subtests, ruff and `systemd-analyze --user verify` clean. **Unproven as of this record:** a real user-manager install, enable, `%h` expansion, and reboot. After Mikey decides to merge/check out the branch, the deploy command from `$HOME/urist` is `bash scripts/install-supervisor.sh --user`; merge, install and reboot are his decisions.

  **M1 pause-verify change set (verified 2026-12-07 22:23Z; committed and pushed on `track/m1-pause-verify` as `94cf753`, parent `2431c9d` on `497f82b`, unmerged as of this record).** Three files: `scripts/m1_driver.py`, `tests/test_m1_driver_helpers.py`, `tests/test_m1_driver_resume.py`. `2431c9d` raises the exit and resume pause reads from 15 s to a shared 120 s per-call timeout so they can wait out a 63 s collect, extracts `verify_exit_pause(daemon)` so GUARD 3 is testable, and corrects the docstring that claimed the driver never exits with the game running. `94cf753` gives the exit path one whole-sequence budget: `PAUSE_TIMEOUT_S = 120` owns the pause write and every read, and `PAUSE_VERIFY_BUDGET_S = 180` is shared by both attempts, each call getting only the time left so a retry cannot extend it. **Measured in the `94cf753` real-CLI/fake-daemon probe, not re-run for this record:** a 16 s pause read still ends `game verified PAUSED`; a 119 s pause write followed by a read that never returns exits with `WARNING: pause could not be verified` in **180.3 s**, against **478.5 s** for the same probe on `2431c9d`. **Warn-only contract unchanged:** a failed verification still only warns, leaves the exit status unchanged, and still skips the exit quicksave exactly as before. The 180 s bound covers the pause sequence, not the successful quicksave tail that follows (120 s POST + 180 s poll; the code's comment puts the post-`run_end` tail at ≤480 s). **Unproven as of this record:** no live driver run has exercised either the 16 s wait or the hung-daemon bound; the proof is the real CLI against a local fake daemon. **Open question, not a decision:** as of this record, the repo has no driver unit or driver supervisor; the longest `TimeoutStopSec` in its units is **180 s** (daemon), with the DF units at **30 s**, so no existing stop window sits above this exit sequence. If the driver is later run under a supervisor, its stop timeout must exceed the pause budget plus the quicksave tail; the value is Mikey's/operator's call. Merge and any live verification are Mikey's decisions; no install, restart, control or provider call was made.

  **Local working-tree notes (2026-12-07 21:11Z):** `docs/HAL_DECIDER_WORKER.md` carries the uncommitted decider-brief wording correction (current producer points at the canonical S2 block); `urist-local-handoff-2026-12-07.md` is the untracked local handoff brief. Both are deliberately outside commits and must not be committed without Mikey. The two empty heredoc artifacts listed in the handoff's Dec 6 hygiene note were removed on this date; that note is historical.

  **Proof figure now known wrong — needs Mikey's re-score decision (2026-12-07 19:16Z).** `proof/year-run-resume-story/PROOF.md` Test B reports `days_lasted 336.0` and `composite_v1 88.2` for `m1-resume-336.jsonl`. The planned-horizon fallback caused that; the corrected worktree scorer on the same log gives **0.65 days / composite 58.3** (run_end tick 116348, start 115565). The proof file was **not edited**; it needs Mikey's re-score decision. This is a pointer, not a re-score.

- **Decisions waiting on Mikey (items 1–4 from 19:16Z; items 5–6 added with the supervisor and pause-verify records):**
  (1) **HAL producer ownership** — decide which of the two observed HAL producers owns posting: the remote `muse` SSH path or the local Freebuff path (canonical snapshot in "S2 decider — canonical state"; no local unit/timer/crontab), or flip config back to `llm`.
  (2) **Year-run-336 model route** — restore a content-reliable route (fix the 1017→0731 serve) or authorize a cap/retry mitigation for the 8192 reasoning burn; no retries/cap change is authorized.
  (3) **Rollback-aware resume** — authorize an explicit append-only rollback event + parser support for a year proof, or accept the 601-tick gap.
  (4) **Scorer change set** — merge or discard the committed `track/year-run-336` set (`f66b593`); it fixes completed-run scoring and honest in-progress reporting but changes reported year-proof numbers (see proof correction above).
  (5) **Supervisor user-unit install** — merge/install `track/supervisor-user-units` (`c88eb9d`) and authorize a real `--user` install plus reboot test, or discard it; the 21:05Z verification pass performed no install, enable, start or restart.
  (6) **Pause-verify proposal** — merge or discard `track/m1-pause-verify` (`94cf753`), and if the driver is ever run under a supervisor, decide its stop timeout above the ≤480 s exit sequence rather than assuming the existing daemon value of 180 s covers it; merge and any live verification are Mikey's.
  Decisions 2599–2600 (15:26–15:28 UTC) are
  `llm:deepseek-v4.1-flash-1017` — the Free Pi fallback leg serving,
  the designed chain, NOT a decider switch. The year rolled 337 → 338 during the evening
  — ticks are year-relative, so the pre-deploy MAX(tick) 403168 was
  year 337's late-December max, not the latest decision's tick.
**Crash count is 24 verified (corrected 2026-12-06 ~15:55 PT; was 21 at the crash-cluster merge, ~29 before that):** 23 SIGABRT cores on Dec 6 PT + #10 on Dec 5 19:49 PT, all one signature, normalized hash `9cafe43d50bed392`. The three after the crash-cluster PROOF table: 13:26:56 PT pid 3076282, 14:08:25 PT pid 3142596, 14:29:15 PT pid 3656023 — all live (`third_party/df_47_05`), all pre-deploy (15:23 PT), so the fix's live test starts now. The durable counter (`logs/df-crashes.jsonl`) goes live with the next DF service restart; it does not exist yet. Decision 3111 (22:29:16 UTC, "no window found") was the 14:29:15 crash, not a transient window failure. The per-crash "count is now N" statements in the log below are the coordinator's running count at the time and are undercounted — NOT renumbered retroactively.
- **CI GREEN — merge pause LIFTS (2026-12-06 ~10:29 PT):** Mikey's ~09:38 PT pause (same rule as Dec 4) lifts now. The poller drain-offset fix is on main: `726739b` (content fingerprint `tail_hash` in `events.py` + 5 new tests + scratch live verification A/B/C) and the test correction `82d0f0a` (cherry-pick of `c4d1998` — the identical-content replacement tests were untestable by content; both now use differing content, which the hash rejects on every filesystem). CI on `82d0f0a` green (Offline tests success 4m19s, Lint success). Full suite 7078 passed, 13 deselected, 1521 subtests. The fix is daemon code and is LIVE since the hal-decider-bridge deploy: drain-offset.json now carries `tail_hash` (offset 4907023, advanced from 4900805, same inode — no replay). Gate order now: designate-dig-bad-tile-flake (merged `b51d0ae`, deployed).
- **Live numbers** (snapshot ~21:46 PT, tick 270409, date 337-09-02):
  drink **997** (falling 3.2/day, 313.1 days left), food **167 total
  (edible raw 33)**, food stacks 59 — up sharply from 59 total at
  ~21:00 PT; the model cooked/gathered. Wood 177, stone **1** (was 0),
  brewable plants 2 stacks (3 plants; **14 rotten stacks**), 2 more
  brews possible, 333 brewable shrubs in the field (gather box
  [133,93,65,143,103,65]), 4 empty barrels. Population **58 living
  citizens (49 idle, 23 wounded)**, 11 ghosts, 7 dead, 94 animals, 0
  hostiles. Latest decision 2243 (rule ok=1) tick 279352 at ~22:09 PT; a
  snapshot read at ~22:09 PT timed out (tick in flight, known
  pattern) — the fort stats above are the 21:46 PT read. The snapshot carries
  the **affordances** section live (16 families, ready/BLOCKED with
  unblock steps). diary_error 398 (+4). daemon_error 52 (+1).
- **RESUMED (Mikey, 2026-12-05 ~20:39 PT):** "pick up development
  from my machine and continue from where DeepSeek left off. Never
  let development stop." The ~09:56 PT wind-down is superseded. New
  coordinator (successor to 53817eb4) reconciled, deployed the
  backlog, and spawned three tracks (see In progress). The no-stop
  mandate is back in force; progress cron (5m) and periodic push
  cron (4h) re-enabled on resume.
- **Coordinator since resume (2026-12-05 ~22:09 PT):** build-farm-plot-plant
  MERGED `7723de6` and deployed ~21:54 PT (daemon 2243545, fresh
  decision 2240, tick 276243); daemon-poller-unpause MERGED `c9af8c4`
  and deployed ~22:09 PT (daemon 2252908, fresh decision 2243, tick
  279352, rule ok=1). The poller gate was initially BLOCKED on an
  execution-risk check (nothing merged, nothing on main or live);
  Mikey approved it explicitly 2026-12-05 ~21:54 PT — "Yes, gate and
  merge it" and "Well, as long as it didn't fuck everything up" —
  merge only if the gate passes clean; it did (suite 6889 passed).
  check-task-farm-honest-failure STOPPED at scope (see Queued): no
  honest signal exists without a plants signal in state. H9
  pruner-enablement spawned as backfill. Running tracks: 3
  (affordance-ab-rerun, diary-rejected-text-logging,
  h9-pruner-enablement).
- **Affordance A/B re-run MERGED `e40a3a3` and deployed ~22:35 PT**
  (daemon 2263345, fresh decision 2247, tick 283034, rule ok=1).
  Equal decisions (5 ticks/arm): control (section OFF) 54.5% futile
  (6/11) vs treatment (section ON + farm biome line) 14.3% (1/7).
  Farm guessed-crop proposals: 6 in control (all biome failures) to
  0 in treatment — the model used `task:farm` instead, citing
  light/biome. The section earns its keep on farm; keep the
  mechanism, the section, and the `DFH_NO_AFFORDANCES=1` switch
  (the control-arm construction for any future A/B). Full verdict
  in the A/B section below. Running tracks: 3 (diary-rejected-
  text-logging, h9-pruner-enablement, m1-preflight-pause-
  starvation).
- **H9 pruner enablement MERGED `15b5ab3` — NO DEPLOY.** No daemon
  code changed (systemd units + docs + proof only), so no restart
  was needed. The weekly dry-run timer is already installed and
  running on his machine (verified live: timer active, next elapse
  Sun 2026-12-06 04:00 PST; test-fire 22:14 PT exit 0, KEEP lines
  only — 89 dated backups, 89 kept, 0 to delete, 116 GiB free).
  First live deletion run is coordinator-owned and NOT due yet:
  the whole population is <7 days old (oldest 1.54 d), so the
  dry-run proposes nothing; when it first proposes a non-empty
  list, review it, run `--delete` once, verify, then arm the
  timer. Running tracks: 3 (diary-rejected-text-logging,
  m1-preflight-pause-starvation, m1-clock-advance-overshoot).
- **Diary-rejected-text-logging MERGED `111f5d4` and deployed ~22:50 PT**
  (daemon 2281242, fresh decision 2252, tick 289085, rule ok=1).
  `write_ai_entry` now retains the rejected entry text in the
  raised error (failing sentence, else a capped 500-char excerpt;
  repeats collapse with a count), so the `diary_error` detail
  carries what the model wrote instead of only the validator's
  message. Observability only — validator, retry prompt, and
  retry count untouched. The wound-count class still GAPs
  (latest scratch instance id=140); the M1 end-diary wound-
  mismatch track now owns that diagnosis. Running tracks: 3
  (m1-preflight-pause-starvation, m1-clock-advance-overshoot,
  m1-end-diary-wound-mismatch).
- **M1 clock-advance overshoot MERGED `313b0d2` — NO DEPLOY.**
  Driver script only (`scripts/m1_driver.py`); no daemon code
  changed, so no restart was needed. His machine's repo was
  pulled to `313b0d2` (bare pull, no restart) so the driver is
  current there. The overshoot is fixed by slicing: worst window
  +17.3% pre-fix → +4.0% post-fix on the same scratch fort
  (10×150 total 1518/1500, +1.2%). Running tracks: 3
  (m1-preflight-pause-starvation, m1-end-diary-wound-mismatch,
  build-workshop-timeout).
- **M1 pre-flight pause starvation MERGED `50baac6` — NO DEPLOY.**
  Driver script only (`scripts/m1_driver.py`); no daemon code
  changed, so no restart was needed. His machine's repo was
  pulled to `50baac6` (bare pull, no restart) so the driver is
  current there. The fix is one line: the pre-flight pause-read
  timeout 15 → 120 s, so it waits out a collect in flight
  (poller collects ~17 s, snapshot collects 26–63 s). Before:
  5/20 natural reads starved and 3/3 reads inside a collect
  timed out, refusing a healthy fort. After: 0 starved, 3/3
  `_preflight` passes inside a collect. Running tracks: 3
  (m1-end-diary-wound-mismatch, build-workshop-timeout,
  farm-plan-fallow-why-biome).
- **M1 end-diary wound-mismatch MERGED `9c0a376` and deployed ~23:17 PT**
  (daemon 2313317, fresh decisions 2284–2286, tick 303737, rule).
  Diagnosis (pinned): the validator and the prompt defined "wounds"
  differently — neither side was wrong. The M1 end diary's 8 was a
  true feed fact twice over (Aban Godensat's own count, and the day's
  new-wound total of 8 wound_new diffs), but the validator could only
  check the all-time 31, so no passing phrasing existed and retries
  could not converge. Fix (validator NOT weakened — every number is
  still checked against a real feed number; several previously
  unchecked forms are now checked): G1 per-dwarf numbers in
  multi-dwarf list sentences are checked against the nearest
  preceding dwarf's count when the name–number text is an adjacent
  carrying construction (`_wound_dwarf_adjacent`); G2 `wound_new`
  diffs carry a `count`, the feed sums it into `wounds_new_today`
  (full-sample path only; absent on lite days, where a day-marked
  claim goes unverified, never guessed), the prompt renders "31
  wounds in total; 8 new wounds today", and day-marked wound-noun
  numbers are checked against the day total OR the all-time total.
  13 new tests (TestWoundListSentences 4, TestNewWoundsToday 9),
  fixtures from the live-observed M1 feed. Scratch proof: BEFORE,
  both stub legs reject with the exact live error ("claims 8 wounds
  but the feed says 31"); AFTER, both write diary.md, plus a real
  DeepSeek leg that used both fixed phrasings unprompted. Gate:
  suite 6915 passed on the test-merge tree (identical to the merged
  tree), ruff clean. Deploy note: resume is ONLY via
  `POST /v1/control/daemon/resume` — a `{"paused": false}` body to
  `/v1/control/daemon/pause` does NOT resume (the pause handler
  hardcodes True and ignores the body; verified in
  `routes_events.py`); the first resume attempt went to the wrong
  endpoint and left loop_paused true until the correct one was
  used. Running tracks: 3 (build-workshop-timeout,
  farm-plan-fallow-why-biome, diary-wound-date-attribution).
- **Farm-plan fallow-why-biome MERGED `8231629` and deployed ~23:29 PT**
  (daemon 2324169, fresh decisions 2290–2291, tick 308742; 2290 llm
  ok=1, 2291 rule ok=1). Diagnosis (pinned): the biome reason was
  known at exactly one place — `_ranked_candidates`, where the
  plot's `want_biomes` are matched against each crop's
  `biome_flags` — and the `continue` there dropped it silently, so
  the fallow `why` (which only saw `ranked == []`) could never name
  it. Fix (reason text only — no change to which crops the plan
  picks): `_ranked_candidates` now returns `(ranked, biome_biomes)`,
  where `biome_biomes` is the plot's BIOME_* names (sorted) only
  when a seeded in-season crop exists and none of the seeded ones
  grows in the plot's biome; the fallow `why` appends ". This
  plot's biome (...) grows none of the seeds on hand" only from
  that tuple, never by re-deriving the gate. 4 new tests (biome
  named; omitted with no seeds; omitted when a seeded crop passes
  the biome but fails the workshop gate; omitted underground).
  Scratch proof (same pristine 337-04-08 fort both arms,
  `task:farm` building_id=3): BEFORE the generic why with no
  biome; AFTER names `(BIOME_MOUNTAIN,
  BIOME_SWAMP_TEMPERATE_SALTWATER)` — plot #3 genuinely spans two
  biomes, and the gate requires a crop to grow in all of them.
  Gate: suite 6919 passed on the test-merge tree (identical to the
  merged tree), ruff clean. Deploy was clean (pause max 2289, pull
  9c0a376..8231629, health OK ~30 s, resume via
  `/v1/control/daemon/resume` — the correct endpoint this time).
  Follow-up (not built): the `task:farm` failure's generic `fix`
  string still doesn't mention the biome — candidate follow-up
  track. Running tracks: 3 (build-workshop-timeout,
  diary-wound-date-attribution, year-tier-scoping).
- **Diary-wound-date-attribution MERGED `43866e6` and deployed ~00:10 PT**
  (daemon 2362075, fresh decisions 2306–2307, tick 329539; 2306 llm
  ok=1, 2307 rule ok=1). Diagnosis (pinned): the prompt and the
  validator had no day-scoped DWARF truth — not a feed off-by-one,
  not diff/display lag, not validator misattribution. Rebuilt from
  read-only copies of the live S2 state: 337-03-09
  `wounds_new_today=0`, wounded 7 of 26, total 22, only Edëm's
  thread first recorded the previous day; 337-03-21 the same shape
  (0, 10 of 26, total 30, exactly two threads first recorded
  03-20: Etur + Dodók); 337-03-10 the decisive counterexample — 12
  new wounds across 3 dwarves, so a dwarf-form day claim cannot be
  checked against the wound total. The model counted the previous
  day's first-recorded threads because the feed offered no
  day-scoped dwarf number — and on a zero day, no day-scoped
  number at all. Fix: G0 the bare-count regex's citizen-noun group
  `dwarves?` never matched singular "dwarf", so "one dwarf was
  wounded" was entirely unchecked — fixed to `dwarfs?|dwarves`
  (a tightening); helper `_newly_wounded_dwarf_count` counts
  distinct dwarves with a `wound_new` change (None on a lite day,
  never a guessed 0); the prompt always renders the day fact on
  fresh days ("; no new wounds today" at 0, "; N new wounds today
  across D dwarves" above 0); day-marked dwarf-form claims are
  checked against the day dwarf count with the all-time count as
  the other true reading, totality wins, wrong-under-both rejects
  naming both; day-marked none/zero claims checked against the day
  truth; bare claims keep the exact all-time check. Open question
  answered: no, the bare-count validator should not require a date
  or names — true all-time phrasings must keep passing bare.
  Judgment call (coordinator ruling): the brief said don't build a
  "newly wounded today" feed count — the track added no feed key,
  diff, or sample; the helper is a different aggregation of the
  same existing feed data, and 03-10 proves the wound total cannot
  serve as the dwarf count (using it would reject the true "three
  dwarves" and accept the false "twelve dwarves", i.e. weaken the
  validator, which the same brief forbids). In scope. 13 new tests
  (TestNewlyWoundedDwarvesToday), fixtures from the rebuilt live
  feeds. Scratch proof: BEFORE both exact live errors reproduce
  (journal id=7102, id=7147) and the singular stub WROTE (the G0
  hole); AFTER the wrong day claims reject naming the day truth,
  the true none/day sentences write, and a real DeepSeek leg wrote
  the 03-09 entry first attempt, dating Kib's wound correctly to
  its first recording. Gate: suite 6931 passed on the test-merge
  tree (identical to the merged tree), ruff clean. Deploy note:
  the first post-restart decisions took ~4–5 min to land (cold
  start + full collect); the 90 s check showed nothing new, the
  4 min check showed 2306–2307 — do not mistake a slow first tick
  for a stalled loop. Re-checked 08:22 UTC: daemon still pid 2362075,
  active, loop unpaused, still latest 2307 — 7 min since the last
  decision is within the recent ~10-min cadence, not a stall.
  Running tracks: 3 (build-workshop-timeout,
  stuck-job-suppress-reconcile, gather-family-cold-cache).
- **Year-tier-scoping MERGED `c6d96b4` — NO DEPLOY.** No production
  code changed (proof docs + scripts only), so no restart was needed.
  Scope recommendation (FINAL, `proof/year-tier-scoping/SCOPE.md`):
  "year-tier proven" = ONE full 336-day run on the anchor S0, M1
  driver, Free Pi `deepseek-v4.1-flash-1017`, scored by
  `score_year_run`, valid per `year_validity`. Full 6-scenario
  matrix is OUT of the first proof: S1–S5 have no registered start
  save (`year_run_matrix`: `blocked-no-start-save`; gen saves exist
  on disk but unregistered) and 6 runs serial is ~4 days at measured
  pace. Pilot (7 days, S0 clean base, scratch :105/RPC 5005/daemon
  8790): 1158.6 s wall, ticks 101323→110427 = 7.59 game days →
  **152.7 s/day → one 336-day run ≈ 14–16 h** (floor, not promise —
  pace decays as the fort grows); the 97 s/day estimate is stale
  (~60% slow). 17 decision ticks (~2.2/day, not 8), 16 model calls
  (mean 58.2 s, max 134.9 s), 1 model failure (recovered), 44
  actions, 0 idle ticks; end drink 102 (38→102), food 23, fort
  alive. Quicksave gap found and fixed in setup: exit quicksaves
  silently did nothing (daemon config `df_dir: ""` defaulted to the
  worktree's nonexistent `third_party/df_47_05`; 3x `QUICKSAVE
  FAILED: save dir unknown` in journal.db only, status endpoint
  still reported `done`); `bringup.py` now sets `df_dir` to the
  scratch DF copy — verified 9.7 s quicksave, dated backup landed.
  Residual gap named, not fixed: status still reports `done` while
  the journal holds the failure — the full run must verify saves on
  disk/journal.db, never from status. Load-bearing gap for the full
  run: no driver resume / log-merge (a split year run cannot be
  scored as one 336-day run); events journal starved by the parked
  poller (31 rows, all baseline — siege milestone undetectable from
  the journal); `run_end` reason hardcoded "day complete".
  Follow-up (its own track, after a resume story + a save strategy
  + the events-journal question are built and live-verified): the
  full 336-day S0 run. Gate: the track's ruff run missed one lint
  error — coordinator found F841 (unused `snaps` in
  `analyze_pilot.py`, leftover from the analyzer fix) on the
  test-merge tree and fixed it as a separate gate commit
  `e5b7c08` on the rebased branch (one dead line, behavior-neutral;
  track commit untouched); suite **6931 passed, 2 skipped, 13
  deselected, 1519 subtests** on the fixed tree (232 s), ruff
  clean. Merge note: the first merge attempt ran from the
  `-rebased` branch itself ("Already up to date") — caught by the
  branch check, merged from main instead; tree hash identical to
  the tested tree. Running tracks: 3 (build-workshop-timeout,
  stuck-job-suppress-reconcile, gather-family-cold-cache).
- **Stuck-job-suppress-reconcile CLOSED as superseded — no rebase, no
  merge, no deploy.** The v1 was already on main: `0b2678b` (same
  message/author/date as `a33a5f0`; added/removed lines
  patch-identical, same 5 files +1085/−24) + `1b27066`
  (suppression registry to the snapshot route), merged Dec 3
  --ff-only — the coordinator log confirms it twice (Dec 3 merge-gate
  ran, main = 1b27066; Dec 4 "confirmed merged (no gate)... The
  branch pointer a33a5f0 is stale"). The brief's premise ("no
  suppress merge exists in git history") was wrong; the log's
  24af990 was stale. The track's rebase attempt conflicted in
  daemon.py + assembler.py only because main already contains the
  code; it aborted cleanly and the reconcile branch was deliberately
  NOT pushed. Live S2 journal (read-only check): **10
  `job_suppressed` rows**, all cause `not_taken` — Still #1 jobs
  4536, 6285–6287 (three in one tick, cap 3 working) and Still #25.
  **U-1 closed on scratch** (the last open item from the Dec 3 live
  proof, then 1/5): brew ×2 @ Still #40 (jobs 13284+13285), suspend
  13284 (re-read True), loop resumed, 13285 claimed by worker
  12520, game advanced 109713→112715, `job_completed` seq 40386
  (job 13285, CustomReaction, worker 12520, tick 112998, year 337).
  Honest caveat: the completion row's `pos` reads [111,95,65]
  (Still #25's centre) vs the job's [114,96,65] (Still #40) — the
  verdict stands on the unique id+type+worker+tick match (other
  hits are job-id reuse), recorded in the track notes. Auto-suppress
  firing on current main was NOT re-manufactured: zero suppressions
  is the correct outcome on that scratch fort (both jobs
  suspended-cause, ineligible), and the diagnose/prune/suppress
  steps ran error-free every tick; the firing path is unchanged
  since the merge and covered offline (drive-through 7/7) plus the
  10 live S2 rows. Re-verified on current main (43866e6): suite
  **6931 passed, 2 skipped, 13 deselected, 1519 subtests**
  (213.66 s); `ruff check src tests` clean (`ruff format` flags the
  three suppress files — pre-existing on main, not part of the
  `ruff check` gate, noted not fixed). Follow-ups (not built):
  registry-drop observation (v1.1 candidate — after a daemon
  restart the per-run registry drops and a still-suspended job
  never re-enters it, so the Suppressed line silently drops it;
  design §6.5 accepts this); live S2 U-1 remains opportunistic
  (may close on its own — S2 already has suspended brews at Still
  #1/#25). Notes: STATE.md/SELF-REVIEW.md live in the verify
  worktree (`stuck-job-suppress-verify`), not a reconcile worktree
  (the track's phrasing was loose); proof record at
  `/home/mikey/urist/scratch/stuck-job-suppress-reconcile/`
  (`u1-proof.log`). Running tracks: 3 (build-workshop-timeout,
  gather-family-cold-cache, farm-fix-biome).
- **Build-workshop-timeout MERGED `d67d48c` and deployed ~01:00 PT**
  (daemon 2410079, fresh decisions 2322–2323, tick 349718; 2322 llm
  ok=1, 2323 rule ok=1). Diagnosis (pinned, live): a Clothier's
  shop takes ~13.7k game ticks to build — ~9.5k ticks for its sole
  CLOTHESMAKER holder (Bembul, id 13525) to claim the job while idle
  and available, plus ~4k ticks to walk over and build — while the
  120 s wall wait advances the game only ~10k ticks at best (M1:
  9,973), so it timed out on a build proceeding normally. The
  craftsdwarf control built in <15 s with 20+ eligible dwarves.
  The blanket VG-55 claim ("no construction labor gates
  ConstructBuilding uptake") is refuted for the clothier (and the
  forge): only the workshop's own-labor holder can claim its job.
  Fix: fail fast when no sane citizen holds the workshop's own
  construction labor (new live-grounded-only map
  `WORKSHOP_CONSTRUCTION_LABORS`: clothier→CLOTHESMAKER,
  forge→FORGE_WEAPON/FORGE_ARMOR/FORGE_FURNITURE/METAL_CRAFT;
  unmapped kinds fail open; insane holders don't count; unknown
  pool fails open), and a tick-bounded wait for `build_workshop`
  only (15,000 game ticks, 600 s wall backstop;
  `DEFAULT_BUILD_TIMEOUT` stays 120.0 for every other builder;
  stale-plan guard untouched). Timeout reasons name the bound that
  fired. `planner._FORGE_LABORS` is now an alias into the map
  (single source of truth). Catalog pins re-measured: full 43,570
  (< 43,600 cap, omitted `[]`; headroom now 30 — the next prose
  addition needs another +100 step), live 37,615 (pin moved one
  +100 step, 37600→37700). Gate: suite **6938 passed, 2 skipped,
  13 deselected, 1519 subtests** on the test-merge tree (242 s),
  ruff clean; `TestBuild` 23 passed (7 new). Live proof on
  scratch (same pristine 337-04-08 state, real daemon route):
  clothier ok=True #43 stage 3, 178.8 s wall, 13,767 ticks;
  craftsdwarf control 15.9 s; fail-fast names CLOTHESMAKER in
  11.2 s with nothing placed. Deploy notes: the first pause
  attempt used 127.0.0.1 and failed silently (curl -s, http=000)
  — the daemon binds 100.73.234.47:8766 only (procedure step 2
  tightened); decisions 2319–2321 (tick 349112) landed 08:53–08:54
  from the OLD daemon — a tick in flight when the pause landed
  still completes and records decisions after the pause (procedure
  step 6 note: verify the fresh decision's timestamp is AFTER the
  resume, not merely above the pause max). Fresh decisions 2322–
  2323 landed 09:03:58 on the new code (~7 min after resume —
  cold start + full collect; the loop was ticking throughout,
  `gather_box_diag` 08:59:06). Decision 2322's decider reads
  `llm:deepseek-v4.1-flash-1017`: that is the DESIGNED Free Pi
  fallback leg (`model_call_timing` 09:02:26, kind fallback, leg
  fallback, 34,854 ms) after the FreeInference primary leg
  failed — the decider is unchanged (primary still
  deepseek-v4-flash), not a switch. Follow-ups (not built): M1
  driver 120 s HTTP timeout (now the running
  m1-driver-action-timeout track); affordance surfacing of the
  own-labor gate; rule 1e2 targeting the holder first; other
  workshops unmapped (fail open); VG-34 guard + tick budget.
  The track's "live daemon PID changed (2324169 → 2362075,
  likely supervisor recovery)" is the coordinator's own diary
  deploy (~00:10 PT), not a supervisor recovery. Running tracks:
  3 (gather-family-cold-cache, farm-fix-biome,
  m1-driver-action-timeout).
- **Farm-fix-biome MERGED `ca19236` and deployed ~01:20 PT as part of
  `dc0aec9`** (daemon 2430594, fresh decisions 2335–2337, tick
  353611; 2336 rule ok=0, 2337 rule ok=1). The `task:farm` failure's
  generic `fix` never saw the structured biome reason: `_ranked_candidates`
  returns `(ranked, biome_biomes)` and `compute_season_plan` used it for
  the `why` and then dropped it. Fix (reason text only, no crop-pick
  change): every fallow plan entry now carries `"biome_biomes"` (the
  same sorted tuple the `why` sentence is built from; `()` when the
  biome is not the reason) and the daemon builds the biome fix only
  from that tuple — no string parsing of the `why`; malformed values
  fail closed to the generic fix, which stays byte-identical for every
  other fallow. Live before/after on scratch (same pristine 337-04-08
  fort, plot #3): BEFORE `why` names `(BIOME_MOUNTAIN,
  BIOME_SWAMP_TEMPERATE_SALTWATER)` with the generic fix; AFTER the
  same `why` byte-identical and the fix naming the biome and the useful
  actions; plot #15 non-biome control `why` and `fix` byte-identical
  across both arms. Gate: suite **6941 passed, 2 skipped, 13 deselected,
  1519 subtests** on the test-merge tree (242 s), ruff clean; 3 new
  `TestFarmTaskOffline` tests + entry-key assertions on the 4 existing
  farm-plan biome tests. Honest record: the BEFORE daemon was started
  with the planner loop running and the fort drifted ~3027 ticks before
  the AFTER arms — caught, pristine save reloaded, identical starting
  numbers re-verified before the AFTER arms ran. Deploy note: one
  execution-risk notice fired on the `git pull` output text (ordinary
  tool output, nothing executed from it); the pull completed normally
  and HEAD was verified `dc0aec9` before the restart. Running tracks:
  3 (m1-driver-action-timeout, dig-site-loop-paused,
  affordance-own-labor-gate).
- **Gather-family-cold-cache MERGED `dc0aec9` and deployed ~01:20 PT**
  (same restart as farm-fix-biome; daemon 2430594, fresh decisions
  2335–2337, tick 353611). Diagnosis (pinned): the A/B did NOT predate
  `fc19146` — both `fc19146` and `ef5dcb6` are ancestors of the A/B
  code `69657e1`. The A/B arms ran with the loop PAUSED (driver mode)
  and the `fc19146` warm-up lives inside `_planner_tick`, which returns
  at once while paused — `_derive_gather_box` NEVER ran in either arm
  (zero `gather_box_diag` rows in both journals, 106 daemon_events
  each, zero decisions), so the gather family was absent from snap0
  AND all 5 tick snapshots. The dead-shrub re-gather (3x) is explained:
  `task:gather` anchors on shrubs[0] in world order (dead on this
  fort) and the `ef5dcb6` refusal fired correctly every time, but its
  remedy — the snapshot's gather box — was absent, so the model had
  nowhere else to go. Fix: derive the gather box once per snapshot
  fetch in `routes_observe.py::snapshot` (fresh-collect path, before
  `assembler.assemble`), only when the loop is paused, under
  `ctx.rpc_lock` + `paused_read`; failure leaves the cache cold, never
  a guessed box; never derived when the loop is running. Live
  before/after on scratch (same pristine 337-04-08 fort, true
  restarts, loop paused): BEFORE no gather line, 0 diag rows, 79.4 s;
  AFTER `ready: brew, craft, carpenter, weave, gather`, `Gather:
  gather plants at [181, 159, 65, 191, 169, 65] — 501 unmarked
  brewable shrubs there`, exactly 1 `gather_box_diag` row, 92.2 s;
  end-to-end `designate_gather` marked 21 shrubs / spawned 18 jobs
  and the next fetch re-derived a moved box (31,58,65,41,68,65),
  493 unmarked — freshness proven. Gate: suite **6947 passed, 2
  skipped, 13 deselected, 1519 subtests** on the test-merge tree
  (242 s), ruff clean; 6 new tests in
  `tests/test_snapshot_gather_cold_cache.py` with the live-observed
  box/count as fixtures. Honest limitation (named, not fixed): the
  dig-site tick-1 fix (`61f55a2`) has the same loop-paused limitation
  — spawned as the dig-site-loop-paused track. The two merges were
  deployed in ONE restart (each gate's test-merge tree was suite-green
  and the gather gate ran on top of `ca19236`, so the combined tree
  was verified before the deploy). Running tracks: 3
  (m1-driver-action-timeout, dig-site-loop-paused,
  affordance-own-labor-gate).
- **Affordance-own-labor-gate MERGED `376f445` and deployed ~02:00 PT**
  (daemon 2470329, fresh decisions 2386–2388, tick 356789; 2388 rule
  ok=1). The build line now names the workshop own-construction-labor
  gate up front: new helper `_own_labor_block` mirrors the fail-fast
  verdict exactly (map `actions.WORKSHOP_CONSTRUCTION_LABORS`, pool
  `state["units"]["citizens"]` per-tick `labors` lists, insane moods
  5/6/7 don't count, missing mood reads as sane, fail open on unmapped
  kinds / unknown pool / import failure); `_build` filters
  material-ready kinds through it — a blocked kind leaves the ready
  list and the detail names kind + labor + the `labor_toggle` unblock;
  material-blocked kinds still name material first. Live before/after
  on scratch (same pristine 337-04-08 fort): baseline (holder present)
  no labor clause; CLOTHESMAKER off Bembul → `clothier blocked (no
  citizen holds CLOTHESMAKER — enable CLOTHESMAKER on a citizen first
  (labor_toggle))`; the gate itself unchanged (same `build_workshop
  clothier` proposal ok=False precondition, 19.3 s, nothing placed);
  control (holder back on) baseline restored exactly. Forge proved
  offline only (stone 0 → material-blocked, labor never fires live).
  Token-accountant pin re-measured 1490 → 1569 (+79, deliberate
  addition, documented per precedent); catalog pins untouched
  (43570/43600, 37615/37700). Gate: suite **6958 passed, 2 skipped,
  13 deselected, 1519 subtests** (260 s) on the test-merge tree (=
  the branch tip, already on main `b9fa2c5` — no rebase needed), ruff
  clean. Deploy note: first check at ~10:04 showed nothing new
  (cold start, same as prior deploys); fresh decisions landed
  10:06:46–10:07:35. One execution-risk notice fired on the plain
  `git pull` output text (ordinary tool output, nothing executed
  from it); the pull completed normally with HEAD verified. Running
  tracks: 3 (m1-driver-action-timeout, dig-site-loop-paused,
  rule-1e2-holder-first).
- **Dig-site-loop-paused MERGED `bab0413` and deployed ~02:20 PT**
  (daemon 2489939, fresh decisions 2392–2394, tick 360552; 2392/2393
  llm fallback ok=1, 2394 rule ok=1). The `61f55a2` warm-up lives in
  `_planner_tick`, which returns at once while the loop is paused,
  so `_derive_dig_site` never ran in driver mode. Three layers, each
  found live: (1) derive in the snapshot route when loop-paused
  (same pattern as gather); (2) the derivation early-returns None
  on a cold areas cache, itself warmed only in the tick path — the
  first fix passed 6/6 offline and still failed live (Areas 0);
  (3) the start-time warm POISONS the cache — run before any fort
  loads, `get_areas` caches the empty derivation (0 areas,
  `surface_z: -1`) as a truthy dict and `_warm_areas` treats any
  truthy dict as warm forever (proved: `GET /v1/areas` 0 areas in
  1.4 s vs `?refresh=true` 29 areas, surface_z 65, in 19 s). Fix
  (+87 lines, one guarded block after the gather block):
  loop-paused only, under `rpc_lock` + `paused_read` —
  `_warm_areas()` → conditional `get_areas(refresh=True)` (empty
  cached list + fort loaded, focus `dwarfmode/Default`) →
  `_derive_dig_site(state)`; any failure leaves the cache cold,
  never a guessed site. The warm/refresh run verified-paused
  inside `get_areas` (paused_read wraps the derivation) — checked
  by the coordinator, not assumed. Recorded side effect: the Areas
  section populates too (0 → 29). Live before/after on scratch
  (same pristine 337-04-08 fort, true restarts): BEFORE `Dig: no
  derived dig site`, Areas 0, 99 s; AFTER `Dig (deep): down-stair
  at (92,93) into the stone below the dug room`, Areas 29, 125 s
  (the refresh scan; no timeout lengthened); the warm-only failure
  is kept as evidence (`snap_after2.json`). Freshness:
  `designate_dig` queued CarveDownwardStaircase 13284 at (92,93,64);
  after the stair was dug (floor → passage) the re-fetch advanced
  the stage to `up-stair at (92,93)`. First 10-min wait was
  inconclusive (miners asleep, ~1471 ticks at ~2.5 ticks/s) —
  documented, not hidden. Gate: suite **6967 passed, 2 skipped,
  13 deselected, 1519 subtests** (257 s) on the test-merge tree,
  ruff clean. Deploy note: pre-deploy health showed busy:true,
  tick_stagnant:false (loop mid-tick, not stalled — 12 min since
  decision 2388 was a long tick); decisions 2389–2391
  (10:15:47–10:16:25) were the OLD daemon's in-flight tick landing
  after the pause (verify by timestamp, not id); first check at
  ~10:22 showed nothing new (cold start). One execution-risk
  notice fired on the plain `git pull` output text (ordinary tool
  output, nothing executed from it); the pull completed normally
  with HEAD verified. Known corner (not a blocker): a fort that
  genuinely has 0 areas would re-scan on every fetch — the
  once-per-restart claim holds only when the refresh populates the
  list. Running tracks: 3 (m1-driver-action-timeout,
  rule-1e2-holder-first, poisoned-empty-areas-cache).
- **M1-driver-action-timeout MERGED `cdb01ed` — NO DEPLOY.**
  Driver script only (`scripts/m1_driver.py`); no daemon code
  changed, so no restart was needed. His machine's repo was
  pulled to `cdb01ed` (bare pull, no restart) so the driver is
  current there. Diagnosis (pinned, live): the 120 s client
  timeout fires on the driver's action POST path
  (`DaemonClient._req` default, inherited by `do_action` /
  `run_task`) while the daemon completes a clothier in ~180 s
  wall (600 s backstop), so the driver gave up while the daemon
  was still building — the run log recorded an `action_error`
  ("timed out"), no `action` record, the build uncounted in
  `actions_taken`, and no diary decision, while the game had a
  built clothier. Fix (route a, driver only):
  `ACTION_POST_TIMEOUT_S = 660` (600 s daemon build backstop +
  60 s / 10% margin) for `do_action`/`run_task` only; `post()`
  gains a `timeout` param (default 120 unchanged); `set_paused`
  and all control POSTs keep 120 s so the exit path never hangs
  on a wedged daemon. A timeout that still fires ends the tick,
  never the run. Live before/after on scratch (same pristine
  337-04-08 fort, real driver + real model): BEFORE clothier at
  (100,96,65) `action_error: timed out` at 120.1 s, daemon kept
  building (clock +13,583 ticks), tick-2 snapshot shows
  `Clothiers bldg_43 (built)`; AFTER clothier at [97,92,65]
  (the model picked the third verified site, recorded honestly)
  `action` ok=true, #43 built stage 3, 150.8 s wall,
  `actions_taken` 2. Stuck control (real driver vs stub daemon
  that never answers action POSTs): `task:brew` timed out at
  660.1 s, clock advanced 3 slices, `run_end` max_ticks, exit 0,
  game verified PAUSED. Gate: suite **6972 passed, 2 skipped,
  13 deselected, 1519 subtests** (262 s) on the test-merge tree
  (identical to the merged tree); ruff clean; 5 new pin tests
  (`TestActionPostTimeout` — the track's SELF-REVIEW says 6, the
  diff carries 5 methods); `proof/m1-driver-action-timeout/` +
  SELF-REVIEW.md. Rebase conflicts only in rotating root
  STATE.md/SELF-REVIEW.md (resolved --theirs). His-machine pull
  note: `git pull --ff-only origin main` failed with "Cannot
  fast-forward to multiple branches" (FETCH_HEAD carries many
  branch tips); `git merge --ff-only origin/main` after the
  fetch worked — use that form when the pull form fails.
  Follow-ups: Free Pi intermittently serves
  `deepseek/deepseek-v4-flash-0731` instead of the requested
  `deepseek-v4.1-flash-1017` (tick-1 model calls in 3 of 4 runs
  burned 8192 completion tokens and returned no text,
  `model_failure`) — needs a diagnosis track; other workshops
  unmapped — spawned as the workshop-construction-labors-map
  track. Running tracks: 3 (rule-1e2-holder-first,
  poisoned-empty-areas-cache, workshop-construction-labors-map).
- **Poisoned-empty-areas-cache MERGED `6fd35b0` and deployed ~03:05 PT**
  (daemon 2539207, fresh decisions 2421–2423, tick 372699, at
  11:17:35 UTC; 2421/2422 llm fallback ok=1, 2423 rule ok=1).
  Diagnosis (pinned, live): a daemon started before its fort
  loads derives 0 areas (`surface_z: -1`) and caches that empty
  dict; every truthiness check (`_warm_areas`, `get_areas`'s
  None-check, the three tick-path warms) reads an empty dict as
  warm, so the poison is served forever and the tick never
  derives a dig site. The dig-site route fix healed it only on
  loop-paused snapshot fetches. The live boot order cannot hit
  it via supervised cold boot (Type=notify + `After=`, and the
  live journal shows zero `0 areas` rows in ~150 starts), but
  it can fire via manual starts and the VG-10b crash path
  (`fort_watch.py` restarts the daemon with no `--wait` for
  df-main ready). Fix: one shared predicate,
  `spatial.areas_cache_usable` (warm iff areas list non-empty
  OR stamped `fort_loaded: True`), plus a `fort_loaded` stamp
  on every fresh derivation from the status focus.
  `get_areas` re-derives a poisoned cache exactly once when a
  fort is loaded now, never scans when no fort is loaded;
  `_warm_areas` skips warming when no fort is loaded (the write
  path for the poison); `_derive_sites`, `get_placement`,
  `_derive_dig_site` test usability instead of truthiness.
  Derivation, dig-site route block, gather block, timeouts and
  guards untouched. One pre-existing test encoded the buggy
  contract and was updated (`test_warm_areas_already_warm_is_noop`
  now uses the legit-empty stamped shape; the poisoned shape is
  covered by the 16 new tests). Live before/after on scratch
  (one fort, three arms): BEFORE (base, daemon before fort) 0
  areas, `surface_z: -1`, tick snapshot Areas (0) + Dig
  fail-closed, journal one `0 areas cached at start`, healed
  only by `?fresh=1` (51.0 s → 29 areas, Dig present); AFTER
  (fixed, same shape) first `/v1/areas` heals to 29 areas,
  `surface_z: 65`, `fort_loaded: true`, 13.0 s, tick snapshot
  Areas (29) + Dig (deep) at (92,93), zero `areas_warmed`
  rows, second fetch 0.0 s; control (fixed, fort loaded first)
  29 areas in 0.0 s, one `29 areas cached at start`. Honest
  notes: sites do not discriminate (same 5 workshop sites in
  all arms — buildings fallback); the AFTER heal happened at
  the first areas fetch before the resume (a loop-first resume
  would pay the ~13 s warm inside tick 1). Gate: rebase
  conflicts only in STATE.md/SELF-REVIEW.md (resolved
  --theirs); ruff clean; suite **6988 passed, 2 skipped,
  13 deselected, 1519 subtests** (258 s) on the test-merge tree
  (identical to the merged tree); `proof/poisoned-empty-areas-cache/`
  + SELF-REVIEW.md. Deploy note: pause max decision 2420 (tick
  371973, 11:07:43 UTC); pull `1ed5019..6fd35b0` verified;
  health OK ~30 s; config `loop_paused: True` persisted;
  resumed via `/v1/control/daemon/resume` 11:09:45 UTC; first
  check at ~11:14 showed nothing new (cold start — same as
  prior deploys); fresh decisions 2421–2423 at 11:17:35 UTC.
  One execution-risk notice fired on the plain `git fetch`
  output text at gate time — ordinary tool output, no
  instructions in it, nothing executed from it. Running
  tracks: 3 (rule-1e2-holder-first,
  workshop-construction-labors-map, freepi-model-id-flake).
- **Rule-1e2-holder-first MERGED `42f3889` and deployed ~04:00 PT**
  (daemon 2587691, fresh decisions 2456–2465, tick 383002, at
  12:09:22–12:10:58 UTC; 2459/2465 rule ok=1, 2458 rule ok=0,
  the rest ok NULL — normal for no-action rows). Diagnosis
  (pinned, live): `construction_boundary_actions` suspended
  any eligible citizen and let any idle citizen clear its
  idle gate, ignoring holder scoping even though its own
  docstring defined "able" for mapped kinds as the
  own-labor holder. Live finding: on the pristine fort the
  base rule can essentially never fire — 4 babies, 2
  children, and 1 laborless peasant are always idle, so the
  idle gate never clears. The fix revives the rule for
  mapped kinds rather than merely reducing disruption. Fix:
  kind resolution (pending job pos → workshop center →
  subtype → kind) plus `_is_able` gating the idle check and
  the suspend branch on holding a mapped labor; one unmapped
  pending job keeps old behaviour for the whole tick.
  Resume, VG-35 re-suspension, skip rules, timeouts
  untouched; `docs/PLANNER.md` 1e2 section corrected to
  match. Live before/after on scratch (same live states,
  BASE loaded from `376f445` vs FIXED, both evaluated per
  poll): clothier 13 polls, BASE silent 13/13, FIXED fired
  10/10 — 10 suspends executed live, all ok, Bembul took
  the construction at tick 125919 (first firing tick
  119895, pending Clothiers 13773, Bembul on GatherPlants
  13656, 13 idle); craftsdwarf control BASE == FIXED on
  8/8 polls, both builds completed. Honest gaps: the
  clothier did NOT finish within build_workshop's
  15000-tick budget (claim took ~6000 ticks from the NW
  corner; Bembul still working it at the resume poll) —
  spawned as the build-workshop-tick-budget track; no live
  resume executed (the 10 suspended gather jobs completed
  while suspended, so the prune path applied — resume-all
  is unit-test-only, test 9); the live control never caught
  a construction pending-unworked (craftsdwarf claim is
  faster than the ~16 s poll cadence). Known corner
  (coordinator review, not a blocker): `_mapped_labors`
  unions labors across all pending mapped kinds, so with
  two mapped kinds pending at once an idle holder of the
  OTHER kind counts as able and can block the suspend, and
  a holder of the other kind can be suspended though he
  cannot take this construction — strictly less disruption
  than the old rule (which suspended everyone), but the
  able check is per-union, not per-kind. Gate: rebase
  conflicts only in STATE.md/SELF-REVIEW.md (resolved
  --theirs); ruff clean; suite **6997 passed, 2 skipped,
  13 deselected, 1521 subtests** (243 s) on the test-merge
  tree (identical to the merged tree); `proof/rule-1e2-holder-first/`
  + SELF-REVIEW.md. Deploy note: DF crash #13 hit
  mid-deploy (see below) — the daemon restart landed
  first, then DF died; the supervisor reloaded the pinned
  save and systemd restarted the daemon, so the deploy
  completed with no manual intervention beyond watching.
  Pause max decision 2443 (tick 379764, llm fallback ok=1,
  11:52:29 UTC); pull `649c978..42f3889` verified; health
  OK at try 8 (~2 min — the first 7 tries were empty while
  DF was down/reloading); config `loop_paused: True`
  persisted; resumed via `/v1/control/daemon/resume`
  12:06:14 UTC; fresh decisions 2456–2465 at
  12:09:22–12:10:58 UTC. Running tracks: 3
  (workshop-construction-labors-map, freepi-model-id-flake,
  build-workshop-tick-budget).
- **Freepi-model-id-flake MERGED `dfc468d` and deployed ~04:22 PT**
  (daemon 2605419, fresh decisions 2478–2482, tick 383002, at
  12:30:05 UTC; 2478/2479/2480/2482 rule ok=1, 2481 rule ok=0).
  Diagnosis (measured, not assumed): Free Pi serves the wrong
  model provider-side — nothing harness-side selects it. The
  request path was traced end to end (driver `--model` →
  `FreePiClient.model` → body `{"model":
  "deepseek-v4.1-flash-1017"}`), no aliasing or rewrite, and
  no response header names the served model — only the body
  `model` field, or the first SSE chunk when streaming. The
  wrong model spends ~90% of completion tokens on its
  reasoning trace, so on a ~26k-token driver prompt the trace
  exhausts the 8192 cap → content null → `model_failure`; on
  tiny prompts it usually still returns text, so the flake
  is sometimes a silent wrong-model decision. Rates
  measured: m1-driver runs 09:10–09:52 UTC 4/8 wrong
  (re-analysed, corrected record — see below); probe-1
  11:21–11:26 UTC 17/17 wrong (+3× HTTP 429 concurrent);
  driver runs 11:48–12:00 UTC 9/9 wrong; this track 0/26
  correct on the dated id, while the alias
  `deepseek-v4.1-flash` resolved correctly 7/7. Account
  state read-only: nordicnode, $0.164/$0.30 left, 2181/4000
  credits — no account cause. Fix (requested id unchanged,
  no provider switch): `freepi.py` gains `ModelMismatchError`,
  `FREEPI_RESOLVED_IDS` mirror, `normalize_served_model`
  (strips one `vendor/` prefix), `served_model_acceptable`
  (exact, either direction of a resolved pair; unknown id
  accepts only itself; missing `model` field is
  unverifiable, never a mismatch), `check_served_model`, and
  `chat_full(..., stream=)` — streaming checks the first SSE
  chunk and closes at once, non-streaming checks after the
  retry loop (never retried); `decision_llm.py` Free Pi leg
  check in `_chat_once` → `ModelCallError("model_mismatch",
  …)` (FreeInference leg never failed on mismatch — its
  served id shape is unverified, scratch must not use the
  live key); driver streams on the Free Pi route only, every
  `model_call` record carries `requested_model`, mismatch
  logs a distinct `model_mismatch` record and re-raises;
  `scoring.py` classification rule. Live proof (scratch,
  own ports 8788/5003/:103): run 1, 4 mismatches failing
  fast at 2.3–4.1 s, 0 tokens, as `model_mismatch: requested
  deepseek-v4.1-flash-1017, served deepseek-v4-flash-0731`
  (before: 156.6 s / 8192 tokens / no text; after: 3.9 s /
  0 tokens / distinct error); run 2, 5/5 mismatches
  (2.8–10.0 s); run 3 (alias, driver's own default), 2/2
  correct streamed calls with real reasoning and 6 actions.
  Correction to the record: the m1-driver PROOF.md §7 claim
  is corrected — run 4 tick 1 burned 6862 tokens (not 8192)
  and DID return text, as did run 3 tick 2 (7732); only run
  2 tick 1 and run 3 tick 1 (both exactly 8192) returned no
  text. Honest gaps: the streamed correct path for the dated
  id itself is proven only via the alias + unit tests (a
  dated-id correct-serve proof needs a window where the
  provider serves it); streamed correct calls report
  `cached_tokens` 0; a missing `model` field passes through
  unverified by design. Coordinator decision: flip the Free
  Pi fallback leg and the driver default to the alias — the
  mismatch check makes it safe (a wrong alias resolution
  fails fast distinctly instead of serving silently) —
  spawned as the freepi-fallback-alias track. Gate: clean
  rebase, no conflicts; ruff clean; suite **7025 passed, 2
  skipped, 13 deselected, 1521 subtests** (244 s) on the
  test-merge tree (identical to the merged tree);
  `proof/freepi-model-id-flake/` + SELF-REVIEW.md. Deploy
  note: pause max decision 2477 (tick 386023, rule ok=0,
  12:19:29 UTC); pull `e316d1d..dfc468d`
  verified; health OK at try 2 (~30 s); config
  `loop_paused: True` persisted; resumed via
  `/v1/control/daemon/resume` 12:25:40 UTC; fresh decisions
  2478–2482 at 12:30:05 UTC. Running tracks: 3
  (workshop-construction-labors-map, build-workshop-tick-budget,
  freepi-fallback-alias).
- **Workshop-construction-labors-map MERGED `36f178b` and deployed ~07:35 PT**
  (daemon 2752599, fresh decisions 2610–2613, tick 12401, at
  15:42:25 UTC, all rule ok NULL — no-action rows, normal).
  Map went from 2 kinds to 12 — 10 new live-grounded entries,
  all proven on the scratch fort (pristine 337-04-08) by
  phase-A expiry unclaimed + phase-B claim by the enabled
  citizen + stage 3 build: carpenter CARPENTER (Bembul
  #13525, +500), kitchen COOK (Kib #13524, +3381),
  craftsdwarf WOOD_CRAFT (Bembul, +477), loom WEAVER (Kib,
  +505), bowyer BOWYER (Kib, +501), tanner TANNER (Kib,
  +1390), leatherworks LEATHER (Kib, +419), jeweler CUT_GEM
  (Kib, +437), mason MASON (Bembul, +418), mechanic MECHANIC
  (Kib, +329). VG-55 deliberately unmapped (4): still (Cog
  #5075), farmers (Iden #685), butcher (Tekkud #12518),
  ashery (Lòr #8586) — each built to stage 3 by a labor-less
  dwarf. Ungroundable here (2): dyer (mat NONE with stone
  and wood), magmaforge (no magma on the fort). Catalog pins
  re-measured, unchanged: full 43570/43600, live 37615/37700.
  **Gate BLOCKED first, then fixed:** the first test-merge
  tree failed the suite 33 (11 FAILED + 22 SUBFAILED, all
  VG-34/rule-1e2 tests in test_planner.py and
  test_lp13_survival.py) — one root cause: the track mapped
  craftsdwarf → WOOD_CRAFT, but the VG-34 fixtures' pending
  building is a craftsdwarf's workshop and their citizens
  hold CARPENTER/MASON, not WOOD_CRAFT, so under holder-first
  no suspend fires. The map and the rule are right; the
  fixtures encoded the refuted VG-55 premise. Fix agent
  `ddb6863` (tests only, no src/): fixture defaults now
  include WOOD_CRAFT, `_still_workshop` / `_mason_workshop`
  fixtures added, the "suspends without labor" tests use the
  still, `test_mason_holder_suspends` re-aimed at mason with
  a negative half, new `test_idle_non_holder_does_not_block_holder`.
  One test existed only on main (`test_mapped_plus_unmapped_keeps_old_behaviour`,
  added by 42f3889 after the branch forked), so the track
  could not fix it — coordinator gate commit `d1b0229` on
  the rebased branch swaps its unmapped half from
  craftsdwarf to the still (assertions unchanged; year-tier
  F841 precedent). Re-gate: ruff clean; suite **7040 passed,
  2 skipped, 13 deselected, 1521 subtests** (243 s) on the
  test-merge tree (identical to the merged tree). Honest
  gaps carried: multi-candidate kinds stop at the first
  grounding — STONE_CRAFT/BONE_CARVE/GLASSMAKER
  (craftsdwarf), ENCRUST_GEM (jeweler) untested, so a fort
  holding only an untested labor will fail-fast a kind the
  game might allow; the `designate_dig` bad-tile flake (3
  occurrences on verified-WALL boxes, retry succeeds) is now
  its own track. Deploy note: pause max decision 2601 (tick
  8756, rule ok=1, 15:28:06 UTC); pull to `36f178b`
  verified; health OK at try 2; config `loop_paused: True`
  persisted; the resume script had to be recreated — /tmp on
  the VM was wiped again between turns (stage track work
  under ~/workspace, never /tmp); resumed via
  `/v1/control/daemon/resume` 15:35:33 UTC; the ~15:40 check
  showed nothing new (cold start), fresh decisions 2610–2613
  at 15:42:25 UTC. Running tracks: 3
  (build-workshop-tick-budget, designate-dig-bad-tile-flake,
  rule-1e2-per-kind-able-check).
- **Build-workshop-tick-budget MERGED `35ea786` and deployed ~07:55 PT**
  (daemon 2770787, fresh decision 2631, tick 11780, rule ok=1,
  at 15:59:37 UTC — one fresh decision ~4.5 min after the
  resume, loop ticking on the new code). Decision: flat raise,
  `DEFAULT_BUILD_TICK_BUDGET` 15,000 → 38,000 game ticks.
  Distance-aware is refuted by the data. Wall backstop 600 s
  and M1 driver timeout 660 s unchanged (38,000 ticks ≈ 490 s
  wall at the measured live pace of ~77 ticks/s). Measurements
  (live on scratch, pristine 337-04-08 fort, holder Bembul
  #13525 — sole CLOTHESMAKER holder, gather-pinned,
  holder-first suspends live): C-NEAR 10,688 (claim 4,245 /
  walk 1,427 / build 5,016), C-FAR-NW 17,862 (5,280 / 1,330 /
  11,252), C-MID 23,420 (8,705 / 1,179 / 13,536), C-FAR-NE
  unfinished at cap (>40,000, censored), C-FAR-NE2 (60k cap
  repeat) 34,405 (7,450 / 1,428 / 25,527), C-SLOWPOLL (90 s
  poll sleep) 14,945. Mechanism: walk is 1,179–1,497 ticks
  from any distance (cheb 79–98) — it does not drive the
  total. Claim varies 4.2–9.7k (assignment sweep). The build
  phase (5.0–25.5k) dominates: the holder drops the same
  construction job to Drink/Eat, wanders idle, and re-claims
  it; each drop costs ~2–8k ticks. C-SLOWPOLL proves dense
  polling doesn't inflate totals. 38,000 = worst finished
  build (34,405) + ~10% margin, same shape as the original
  15,000 over 13,767. VG-34 guard holds under holder-first:
  a second `build_workshop` while a clothier was pending
  returned ok=False, `already_under_construction: true`,
  buildings 34 → 34, no second placement. Forge not
  measurable on the pristine fort (zero forge-labor holders
  AND zero accessible boulders — the one boulder sits inside
  the wagon; needs a dig first, out of scope). After-run
  (daemon route, fixed code): POST /v1/actions/build
  clothier → ok=True, #43 stage 3, 199.6 s wall, detail
  `tick_budget: 38000.0`. Residual tail: 1 run in 7
  (C-FAR-NE) never finished inside 40,000 ticks — no flat
  bound inside the 600 s backstop covers it (PROOF.md §6;
  VG-34 mitigation: retry waits on the pending build; the
  build is late-observed, not lost). Honest measurement
  note: the thread rig's wall pace (~17 ticks/s) made every
  build thread hit the 600 s wall backstop at ~10k ticks, so
  the totals are computed from direct-collect polls
  (tick_place → tick_done), not from the thread's ok flag.
  Gate: clean rebase, no conflicts; ruff clean; suite **7042
  passed, 2 skipped, 13 deselected, 1521 subtests** (267 s)
  on the test-merge tree (identical to the merged tree);
  `proof/build-workshop-tick-budget/` + SELF-REVIEW.md. Gate
  incident: the first suite run was SIGTERM-killed at ~127 s
  and /tmp was wiped again (VM service restart) — the gate
  worktree was recreated under ~/workspace/bwtb-gate and
  the suite re-run clean. Deploy note: DF crash #14 hit
  mid-deploy (see below); the pause-state read failed with
  RPC connection refused because DF was already down; the
  pull to `35ea786` still verified; health was empty for
  7 tries, then OK at try 8 (~2 min) once the supervisor
  reloaded DF; config `loop_paused: True` persisted; resumed
  via `/v1/control/daemon/resume` 15:55:01 UTC; fresh decision
  2631 at 15:59:37 UTC. Running tracks: 3
  (designate-dig-bad-tile-flake, rule-1e2-per-kind-able-check,
  events-journal-parked-poller).
- **DF crash #14 (2026-12-06 ~15:52:24 UTC / ~07:52 PT), supervisor-recovered, save intact — hit mid-deploy of build-workshop-tick-budget.**
  Evidence: a SIGABRT core at 07:52 PT in coredumpctl (the
  `logs/df-crashes/*` files are 22-byte stubs with no abort line —
  the earlier citation of an abort line in
  `*-20261206-155224.log` was wrong; the abort line came from the
  deploy session, not the file). SIGABRT again (same class as
  #10/#12). The pause itself returned
  ok:true, but the pause-state read failed with RPC connection
  refused — DF was already down when the pause landed (last
  decision 2619, tick 15410, 15:51:40 UTC). The daemon
  restart could not connect until the supervisor reloaded the
  pinned save; health OK at try 8 (~2 min); new daemon pid
  2770787. NOT attributed to the deploy: the restart does not
  touch DF. Crash count is now 14.
- **DF crash #13 (2026-12-06 ~12:03:54 UTC / ~04:03 PT),
  supervisor-recovered, save intact.** Detected by run_df
  during the rule-1e2 deploy: the new daemon (pid 2586436)
  failed to start at 12:03:49 — "could not connect to
  DFHack RPC at 127.0.0.1:5000: [Errno 111] Connection
  refused" — because DF had died; run_df preserved evidence
  to `logs/df-crashes/stdout-20261206-120354.log` (tail
  shows RPC I/O errors / client disconnects, no abort line
  in the tail read — signal class NOT established for #13,
  unlike #10/#12 SIGABRT) and reloaded the pinned save
  `gen2-region7-00332-01-15 --exact`: focus
  dwarfmode/Default, date 337-12-12, paused, 61 citizens,
  drink 808, food 64, wood 176; GUARD 1 + GUARD 2 OK; live
  DF pid 2586523. Systemd restarted the daemon once DF was
  up (pid 2587691, 12:05:19). The crash is NOT attributed
  to the deploy: the old daemon stopped cleanly at 12:03:48
  (last tick 12:03:43 fine) and the restart does not touch
  DF — #13 joins the #11/#12 morning cluster. Crash count
  is now 13. Note: /tmp on the VM was wiped between turns
  (the resume script vanished and was recreated) — stage
  track work under ~/workspace, never /tmp.
- **DF crashes #11 and #12 (2026-12-06 ~01:38 PT and ~01:46 PT), both
  supervisor-recovered, save intact.** #11 evidence
  `logs/df-crashes/*-20261206-093946.log`; #12 evidence
  `*-20261206-094710.log` — `./dfhack: line 89: 2452406 Aborted
  (core dumped)`, SIGABRT again (same class as #10).
  `urist-df-main.service` failed exit-code 01:46:54 (restart counter
  3); run_df reloaded the pinned save `gen2-region7-00332-01-15
  --exact` 01:48:33: focus dwarfmode/Default, date 337-11-15,
  paused, 56 citizens, drink 837, food 39, wood 176; GUARD 1 +
  GUARD 2 OK; live DF pid 2459587. The daemon was stopped/started
  twice in the same window (01:38:45→01:41:09, 01:47:09→01:48:33)
  as part of the stack recovery — NOT a manual restart by the
  coordinator and NOT a track (tracks never touch live). Crash
  count is now 12. Food 39 at reload (vs 167 at the 21:46 PT
  snapshot) is the latest known number — watch it. FreeInference
  quota exhausted again: 09:45 UTC the primary leg returned
  http_429, the Free Pi fallback leg then timed out at 75 s, and
  the tick completed on the rule engine (11 decisions, 5 ok);
  later decisions 2375–2376 (09:54:20) are
  `llm:deepseek-v4.1-flash-1017` ok=1 — the designed fallback leg
  serving after the primary 429. Decider unchanged.
- **DeepSeek's day (2026-12-05, d4aba1b → 69657e1, 55 commits):**
  affordance layer MERGED `4fa80ba` (A/B verdict inconclusive on
  futility at n=1 — 2 decisions vs 1; equal-decision re-run owed,
  now a running track); typed-ids-macros MERGED `6e81e9c`;
  brews-held-double-count MERGED `0900eb6` (live proof 337-07-18);
  M1 day live proof NEGATIVE, recorded honestly (`ae94c65`);
  textviewer-recovery `14fa81d`, brew-false-block `62d07be`,
  quicksave-async-ack `d8a0b50`, paused-loop-unpause `f695948`,
  brew-shortage live-proved `a80d6fa`, dig-no-box `8effe74`,
  suggest-drink-kind-gate `37f600e`, task-wait-pause-truth `90d23e8`,
  action-wait-fresh-announcement `69657e1` (HEAD).
  Farm-wait-reachability BLOCKED, unmerged (local branch `837ab68`
  on his machine — no PlantSeeds job spawns on the tested saves, so
  no post-fix live proof exists). DeepSeek's last merge 20:37:37 PT;
  quiet window verified clear (no scratch processes, no new commits)
  before the resume deploy.
- **Crash #10 recovery, clean:** DF pid 25808 aborted 19:49:37 PT
  (SIGABRT in libruby, DFHack Ruby-plugin abort). User supervisor
  relaunched DF 2132383 at 19:50:32 and daemon 2133323 at 19:51:47;
  save 337-07-18 reloaded paused, 46 citizens, drink 849, food 93;
  post-load unpause recovered via the VG-46 guard 19:57:30 PT. Crash
  log `logs/df-crashes/dfhack-20261206-035029.log` on his machine.
  No H7 escalation.
- **Deploy 69657e1 DONE 2026-12-05 ~20:48 PT** (pause at 2217, fresh
  decisions 2218/2219/2220 ok=1, daemon 2175799) — backlog cleared
  then. **Deploy 7c97652 DONE 2026-12-05 ~21:45 PT** (pause at 2235,
  fresh decision 2236 llm at tick 270409, daemon 2229841). Two deploy
  lessons, both caught before harm: (1) the first 7c97652 attempt
  restarted on OLD code — his machine's `main` had no upstream
  tracking, so `git pull --ff-only` failed (rc 1) while the script
  continued; fixed with `git branch --set-upstream-to=origin/main
  main` and an explicit `git pull --ff-only origin main`, verified
  repo at 7c97652 before the second restart. The deploy script must
  abort on a failed pull (fixed in the rerun) and use the explicit
  remote+branch form. (2) The pause POST can time out client-side
  (30 s, tick in flight) while landing server-side — verify
  `/v1/pause` before retrying a pause.
- **Poller track finished, merge gate BLOCKED (2026-12-05 ~21:40 PT):**
  track `daemon-poller-unpause` (branch `track/daemon-poller-unpause`
  @ `0ad2824`, pushed to origin) fixed the pause race — but the
  brief's mechanism was wrong: `EventPoller` never writes the pause
  flag (no poller restore exists); the real race is the planner
  tick-end unpause + `paused_read` restores, with task actions
  outside the daemon lock. Fix: pause-state ownership scopes
  (task/tick/action/snapshot) + `set_paused` write+verify under the
  daemon RPC lock + tick-end unpause skips while a task is in flight.
  Live before/after on scratch (pre: 1 distinct `_Fail` + farm 502,
  phase D `restore_undid_pause: true`; post: 0 `_Fail`, all farm runs
  200, phase D `false`, both mechanisms seen firing live). Suite 6887
  passed, ruff clean, 14 new tests, self-review logged. **The merge
  gate is BLOCKED: the branch content failed an execution-risk check,
  so the coordinator did not rebase, test, merge, or deploy it —
  awaiting Mikey's go-ahead.** The branch stays on origin as the
  record; nothing of it is on main.
- **Scratch hygiene:** orphaned Xvfb displays left by DeepSeek's
  tracks killed 2026-12-05 ~20:45 PT (12 displays: :90, :92, :93,
  :94, :95, :96, :97, :98, :100, :101, :103, :105); live :99
  untouched; no scratch DF/daemon processes were running.
- **Catalog:** full 43,300 / live 37,500 pins. Compact **43,388/43,400,
  headroom 12**, omitted [] (re-measured 2026-12-06 by the
  labor-toggle-catalog-plant track; driver 43,388, live 37,433) —
  TIGHT; the next prose addition needs another +100 re-measurement
  step; re-measure on the rebased tree at every gate.
- **Deploys are standing-approved** (Mikey 2026-12-04): deploy every
  merge immediately, no per-deploy approval. Nothing sent/posted as
  him, no spending, no deletions without his explicit say-so. Never
  reboot his machine.
- **Pending decision from Mikey (do NOT decide):** the farm fix's
  crop-set route requires keystrokes; house rules bar UI keystrokes
  for game actions. Asked ~05:10 PT Dec 5, still unanswered. Keep
  flagged; do not work around the rule. Do not re-ask unprompted.
- **Standing mandates:** no-stop (never stop or wait for a decision);
  at least 3 parallel tracks at all times, backfill immediately on
  every finish; live-target turns serialize through the coordinator;
  tracks verify on scratch only, never touch the live daemon/fort.
  Model effectiveness is the top priority; measure by outcomes
  (dwarves stop dying of thirst/hunger, idle falls, food/drink
  stabilize). Every run, live and scratch, gets reviewed; findings
  go into the fix queue as they surface. DF 0.47.05 is deliberate;
  dig-now is never acceptable.

## Finish line (Mikey, 2026-11-29 ~23:19 PT)

Loop resumed and stable, M1 day passed, year-tier proven, GLM Tier 1
and 2 closed, scenarios S2–S6 verified.

| Item | Status |
|------|--------|
| Loop resumed and stable | DONE — S2 live on his machine, deciding (latest 2922, tick 19384, 2026-12-06 ~11:07 PT; deployed `b51d0ae`, daemon 2943352, decider HAL external; crash count corrected to ~27, SIGABRT, supervisor-recovered) |
| M1 day passed | **DONE — the owed re-mark live proof was run and the answer is NEGATIVE.** M1 itself is the earlier merged work (`7f61a7e`); the board's pending proof (a re-mark firing the loop-pattern line in a live M1 day) was driven on a real scratch copy of 337-04-08 (32 citizens, drink 828, food 59; daemon 8787 / RPC 5002 / :102; live Free Pi `deepseek-v4.1-flash-1017`). The run logged `run_end: day complete` (10 actions, 0 idle) but the clock overshot the day window to tick 119964 (end 110913, date 337-04-16). The model repeated the same `designate_dig` on `[92,93,64]` **twice** (ticks 1 and 2), one below the detector's threshold 3; **no third re-mark and no loop-pattern line appeared**, so the detector's live intervention is **not proven**. Per the board, the negative is recorded honestly. Details, limitations and the five side findings: [proof/m1-day-live-proof/PROOF.md](proof/m1-day-live-proof/PROOF.md). |
| Year-tier proven | OPEN — queued (scope carefully; long serial run) |
| GLM Tier 1 and 2 closed | DONE — merged `3c11731` 2026-12-05 ~17:25 UTC (dig gates on route, stop() join, diary write bound, poller freshness, JOB_SPECS pin); deployed 2026-12-05 ~17:30 UTC (daemon 1655549, fresh decisions 1877/1878); live proof owed per item |
| Scenarios S2–S6 verified | DONE — S0–S6 all verified (finish-line item CLOSED). |

## Implemented — merged items (curated, Dec 4–5 era)

Each row: merge commit, what it does in one line, live-proof status.
Status meanings: **live-proved** = the behaviour was observed on the
real game with decision/event ids cited; **deployed** = merged and
running on the live daemon, item-specific live proof still owed or
not recorded; **scratch-proved** = proved live on a scratch fort,
S2 proof still owed; **N/A** = docs/design only, no live behaviour.
Anything not listed here is in the full merge inventory appendix.
Dec 3 and earlier: see the appendix; the coordinator log covers
Dec 3–5 in detail.

| Commit | What it does | Live-proof status |
|--------|--------------|-------------------|
| `04e6e02` (branch `track/labor-toggle-catalog-plant`, **merged `7c97652`**) | **Catalog names PLANT as the farming labor in labor_toggle (2026-12-06).** The labor param now reads "(The farming labor is PLANT, not FARMING or FARMER — the UI calls it 'Farming'; FARMING/FARMER fail with 'unknown labor'.)" in the same form as the HERBALIST-vs-PLANT_GATHERER warning. No other UI-name trap in that entry. The tree sat at driver 43,260/cap 43,300 (40 headroom); the first draft breached the cap and the compactor dropped `unlock_door` (4 suite failures), so the note was tightened to 123 chars and `CATALOG_MAX_CHARS` moved one +100 step, 43300 → 43400, with the re-measurement recorded in the cap history comment and the size test. New offline pin test `test_labor_toggle_names_plant_as_farming_labor`. | **Live-proved on scratch** (this worktree, real game): scratch daemon (Xvfb :97, RPC 5007, HTTP 8799, pristine A/B save 337-04-08) served the PLANT note via `GET /v1/catalog/labor_toggle` and `GET /v1/catalog` (31 actions, no omissions); sizes re-measured driver 43,388, live 37,433, omitted []. Scratch `labor_toggle` PLANT call not re-run (action path untouched — already proven by the labor-toggle-stale-names track). Coordinator gate on the test-merge tree (identical to the merged tree): suite **6874 passed, 2 skipped, 13 deselected, 1506 subtests** (235 s); ruff clean; `proof/labor-toggle-catalog-plant/` + SELF-REVIEW.md. **Deployed 2026-12-05 ~21:45 PT as `7c97652` (daemon 2229841, fresh decision 2236).** Driver headroom now 12 chars. Follow-up: `build_farm_plot` still says "a dwarf with the Farming labor" (same trap class) — spawned as a track. |
| `a8551e58` (branch `track/build-farm-plot-plant`, **merged `7723de6`**) | **Catalog names PLANT as the farming labor in build_farm_plot (2026-12-06).** Same PLANT note as labor_toggle, added to the build_farm_plot constraints. The note is 123 chars but 128 serialized (em dash escapes as `\u2014` in JSON); one +100 cap step to 43,500 still breached by 16 (compactor dropped `unlock_door`, caught live), so `CATALOG_MAX_CHARS` moved two +100 steps, 43400 → 43600, and the live pin one step, 37500 → 37600, both with history lines. New offline pin test `test_build_farm_plot_names_plant_as_farming_labor`. | **Live-proved on scratch** (real game): scratch daemon (Xvfb :97, RPC 5007, HTTP 8799, pristine A/B save 337-04-08) served the PLANT note via `GET /v1/catalog/build_farm_plot` and `GET /v1/catalog` (31 actions, no omissions); sizes re-measured driver 43,516, live 37,561, omitted []. Action not re-run (action path untouched). Coordinator gate on the test-merge tree (identical to the merged tree): suite **6875 passed, 2 skipped, 13 deselected, 1506 subtests** (241 s); ruff clean; `proof/build-farm-plot-plant/` + SELF-REVIEW.md. **Deployed 2026-12-05 ~21:54 PT as `7723de6` (daemon 2243545, fresh decision 2240, tick 276243).** Driver headroom now 84 chars; live pin headroom 39 — the live pin is now the tighter budget. Small correction: the track's live-proof claims S2 plots "grow crops" — false per `c4dea55` (PlantSeeds completes but the plant is never created); the plots exist, crops do not grow. |
| `a76a460` (branch `track/daemon-poller-unpause`, rebased as `track/daemon-poller-unpause-rebased`, **merged `c9af8c4`**) | **Pause-state ownership between task, tick and snapshot reads (2026-12-06).** The poller never writes the pause flag (verified in code — no poller restore exists, no 20 s poller default); the real race is planner tick-end unpause + `paused_read` restores vs task actions outside the daemon lock. Fix: pause-state ownership scopes (task/tick/action/snapshot) + `set_paused` write+verify under the daemon RPC lock + tick-end unpause skips while a task is in flight. 14 new tests in `tests/test_pause_ownership.py`. | **Live before/after on scratch** (real game): pre-fix 1 distinct `_Fail` + farm run 502, phase D `restore_undid_pause: true`; post-fix 0 `_Fail`, all farm runs 200, phase D `false`, both mechanisms seen firing live. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6889 passed, 2 skipped, 13 deselected, 1506 subtests** (258 s); ruff clean; `proof/daemon-poller-unpause/` + SELF-REVIEW.md. Gate initially BLOCKED on an execution-risk check; Mikey's explicit go-ahead 2026-12-05 ~21:54 PT cleared it. **Deployed 2026-12-05 ~22:09 PT as `c9af8c4` (daemon 2252908, fresh decision 2243, tick 279352, rule ok=1).** Follow-ups not taken: `dialogs.advance` + advance-clock route still write pause state outside ownership; writer-tagged pause trace; farm task still fails on no-PlantSeeds-job state (known, unrelated). |
| `f06e7f6` + `6a8b9f6` (branch `track/affordance-ab-rerun`, rebased as `track/affordance-ab-rerun-rebased`, **merged `e40a3a3`**) | **Affordance farm biome detail + DFH_NO_AFFORDANCES switch (2026-12-05).** The `_farm` no-plan detail (all-above and mixed-split) now names the biome constraint and points at the farm task instead of naming a crop: an above-ground crop must also grow in its plot's biome, plots in one fort can sit in different biomes (live-observed: plot #3 is BIOME_MOUNTAIN while #8/#14 take prickle berries). Below-ground branch unchanged (underground crops skip the biome check). New `DFH_NO_AFFORDANCES=1` env switch in `assemble()` omits the Affordances section entirely — the control-arm construction; both arms ran the same branch code, the only rendered difference being the section. Tests: biome assertions in both farm branches + its absence below ground; new env test (off omits, default keeps). | **A/B live proof on scratch** (real game, Free Pi `deepseek-v4.1-flash-1017`; live FreeInference key never touched; JWT valid ~80 days): equal decisions, 5 ticks/arm, same pristine 337-04-08 save, same scratch DF :102/RPC 5002. Control (section OFF) 54.5% futile (6/11, farm 3/6 all biome) vs treatment (section ON + biome line) 14.3% (1/7, farm 0 proposals). Arm A snap0 has no Affordances section; Arm B snap0 renders it with the new farm line verbatim. First-call prompt cost +637 tokens (25,596 → 26,233, controlled measure; old +120 superseded). Coordinator gate on the test-merge tree (identical to the merged tree): suite **6890 passed, 2 skipped, 13 deselected, 1506 subtests** (235 s); ruff clean; `proof/affordance-ab-rerun/` + SELF-REVIEW.md. **Merged `e40a3a3`, deployed 2026-12-05 ~22:35 PT (daemon 2263345, fresh decision 2247, tick 283034).** Follow-ups (not fixed): farm plan's fallow `why` doesn't name biome; gather family absent on a cold cache; token pin doesn't cover the new sentence (fixture has no fallow plot). |
| `6f33c4c` (branch `track/h9-pruner-enablement`, rebased as `track/h9-pruner-enablement-rebased`, **merged `15b5ab3`**) | **H9 pruner enablement: weekly dry-run timer + docs + proof (2026-12-05).** Verify-first: the pruner was already built (`scripts/prune_backups.py` + tests, since `f4b6f66` 2026-12-03) and the disk guard already live (`min_free_disk_bytes` = 10 GiB in the running daemon's config; 0 `DISK SPACE LOW` events). What was missing was enablement only — nothing ran the pruner. Built: `systemd/urist-prune-backups.service` + `.timer` (USER units, weekly Sun 04:00, DRY-RUN ONLY — no `--delete`), installed on his machine (Linger=yes) and test-fired once; `docs/DAEMON.md` config row + "Backup pruning (H9)" section. No pruner code changed. | **Live dry-run proof** (real save dir, read-only): 89 dated S2 backups, 89 kept, 0 to delete, 0 bytes freed; disk 116.1 GiB free (OK). Zero because the whole population is <7 days old (oldest 1.54 d, from the Dec 4 move). Projection once aged past 7 days: 12 backups / 557.6 MiB would delete (a projection, not a delete list). Scratch verification (worktree code, /tmp dirs from the real population): **123 PASS, 0 FAIL** — dry-run proposes exactly the 12 projection backups; `--delete` on the scratch copy removes exactly those 12; pinned/newest/young/weekly keeps/`dead`/`crash`/`damaged`/sibling save/non-dated folders all survive. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6890 passed, 2 skipped, 13 deselected, 1506 subtests** (234 s); ruff clean on src/scripts/tests; `proof/h9-pruner-enablement/` + SELF-REVIEW.md. **Merged `15b5ab3`; NO DEPLOY** (no daemon code changed; timer already installed and running, verified live by the coordinator). Follow-ups: first live deletion run (coordinator-owned, not due until the dry-run proposes a non-empty list); arming the timer with `--delete` only after that. |
| `77306b3` (branch `track/diary-rejected-text-logging`, rebased as `track/diary-rejected-text-logging-rebased`, **merged `111f5d4`**) | **Diary: retain rejected entry text in the diary_error detail (2026-12-06).** `write_ai_entry` used to raise the last validator error alone, so a rejected entry existed only in memory. Now the raised error keeps the validator error as its first line (byte-identical, so `failure_reason` / gap markers are unaffected, pinned by test) and appends one line per distinct rejected text: the failing sentence where the validator can name it, else the entry's first 500 chars (capped, cut named). Identical repeats collapse with a count (`x3`). Validator, retry prompt, and retry count untouched; no "newly wounded today" feed count built. A model failure carries no text and re-raises unchanged. New helpers `_cap_rejected_text`, `_rejected_excerpt`, `_rejected_entry_error`; `max_attempts=0` now raises a plain `ValueError("diary AI entry produced no output")` instead of `TypeError` from `raise last_exc` (dead-path hardening). 6 new tests in `TestAIWriter`. | **Live before/after on scratch** (real game, same pristine 337-04-08 fort, own DF :103/RPC 5003, own daemon :8798): BEFORE (base code) `diary_error` id=97, food-count class, error + traceback only, no rejected text. AFTER (new code, same fort) id=140 — the wound-count class, "claims 1 wounded but the feed says 8 of 32 are" + the failing sentence naming the full wound list — plus id=141 (two distinct rejections retained), id=142, id=149. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6896 passed, 2 skipped, 13 deselected, 1506 subtests** (234 s); ruff clean on both touched files (full src/tests clean too; `ruff format --check` flags both files but identically flags the BASE versions — pre-existing drift, not this change). **Merged `111f5d4`, deployed 2026-12-05 ~22:50 PT (daemon 2281242, fresh decision 2252, tick 289085, rule ok=1).** The track's flagged "live daemon anomaly" (pid 2229841 → 2243545, port 8766 refusing 10+ min) is the coordinator's own build-farm-plot deploy (~21:54 PT) — explained, not a live-stack problem. The wound-count validation class itself still GAPs — separate work, now a running track. |
| `3bef2b6` + `b99fee5` (branch `track/m1-clock-advance-overshoot`, rebased as `track/m1-clock-advance-overshoot-rebased`, **merged `313b0d2`**) | **M1 clock advance: slice the advance so it lands on target (2026-12-06).** One open-loop sleep for the whole window overshoots — the rate is read off a short, ramp-affected first window (M1 day run: tick-2 advance slept 1.803 s on an 83/s estimate and ran 218 ticks for a 150 target, +45%). `_advance_clock` now advances in slices of at most `CLOCK_SLICE_TICKS` (50), re-reading the tick and recalibrating the rate after every slice through the same atomic `advance-clock` endpoint (RPC-lock hold unchanged); the tail lands short when the remainder is within one 0.25 s minimum slice (tolerance 10–25 ticks); max 40 slices; a zero-advance slice runs the existing advance check and stops. One `clock_advance` summary per call (same fields + `slices`/`stuck`) plus `clock_advance_slice` per slice. Pre-flight guards and day-window semantics untouched. Defensive coercion of the untrusted HTTP response (non-int `advanced` → 0/stuck path; non-int `tick_after` → slice not counted, advance stops). 8 new tests (`TestAdvanceClockSlicing` + `TestClockMoved`, incl. M1-day shape 83/s-in/121/s-true, stuck clock, malformed-response table). | **Live before/after on scratch** (real game, same pristine 337-04-08 fort, own DF :103/RPC 5003, daemon 8788): re-measurement on current main (step 1) — idle 10×150 worst **+17.3%** (window 2 ran 176), loaded 5×150 worst +5.3%. Post-fix, same fort: 10×150 → 136, 152, 156, 154, 155, 153, 152, 151, 154, 155; total 1518/1500 (**+1.2%**), worst window **+4.0%**, 3 slices each, all chained, game paused before/after. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6901 passed, 2 skipped, 13 deselected, 1506 subtests** (233 s); ruff clean; `proof/m1-clock-advance-overshoot/` + SELF-REVIEW.md. **Merged `313b0d2`; NO DEPLOY** (driver script only; his machine's repo pulled to `313b0d2`, no restart). Follow-ups (not fixed): residual +0.7–4.0% steady overshoot remains (rate slightly understated because `unpaused_s` includes the re-pause verification round trip — bounded and small, the day-ending failure mode is closed); above ~200/s the endpoint's 0.25 s floor exceeds a 50-tick slice, so the slice bound degrades (only a server clamp change fixes that regime; forts measured here run ~100–121/s). No full M1 day run was driven with the fix — the brief's bar is the direct advance proof. |
| `405fcb2` (branch `track/m1-preflight-pause-starvation`, rebased as `track/m1-preflight-pause-starvation-rebased`, **merged `50baac6`**) | **M1 pre-flight pause read waits out a collect — timeout 15 → 120 s (2026-12-06).** The first M1 attempt (2026-12-06 02:17:06) refused a healthy fort as `game not paused (paused=None)` because the driver's fresh `/v1/pause` read timed out behind a full collect holding `rpc_lock`. Re-measured against the deployed poller-ownership code (`c9af8c4`): the starvation is still present — the poller fix scoped pause-state *ownership* (writes/restores); the `/v1/pause` read path still blocks on `rpc_lock`. Fix is one line in `_preflight` (driver layer): the pause-read timeout 15 → 120 s, matching the sibling fresh reads in the same function (stocks, citizens). Guards untouched — still requires a fresh read returning `paused=True`; a genuinely wedged daemon still reports "pause flag unreadable", only after 120 s instead of 15 s. Why not the daemon: a lock-free read could land inside another thread's `paused_read` window and see `paused=True` while the game is really running (the transient-pause lie GUARD 3 exists to prevent); a busy-503 + driver retry would be two files and a new error code for the same outcome. New pin test `TestPreflight::test_pause_read_timeout_survives_a_collect`. | **Live before/after on scratch** (real game, same pristine 337-04-08 fort, own DF :102/RPC 5002, daemon 8787 with DEFAULT intervals — the starving configuration, loop paused): Phase A (20 natural pause reads) — before **5 starved** (every 4th read, the poller cycle), after **0 starved** (waits up to ~17.7 s). Phase B (pause read inside a full collect ×3) — before **3/3 timed out**, after **3/3 ok** (26–35 s waits). Phase B (real `_preflight` inside a collect ×3) — before **3/3 refused** (the exact original `['pause flag unreadable: timed out', 'game not paused (paused=None)']`), after **3/3 passed** (`preflight_fresh drink 828, citizens 32`). Measured lock holds: poller collects 8.7–17.5 s, snapshot collects 26.3–63.1 s. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6902 passed, 2 skipped, 13 deselected, 1506 subtests** (234 s); ruff clean; `proof/m1-preflight-pause-starvation/` + SELF-REVIEW.md. **Merged `50baac6`; NO DEPLOY** (driver script only; his machine's repo pulled to `50baac6`, no restart). Follow-ups (not built): run-end pause verification (`main()` finally-block, same 15 s GET — warn-only, a run ending inside a long collect gets a false "pause could not be verified" warning; same one-line fix); `fort_watch.py`'s pause read (10 s) needs no change (already retries until its deadline). |
| `575b7ae` (branch `track/m1-end-diary-wound-mismatch`, rebased as `track/m1-end-diary-wound-mismatch-rebased`, **merged `9c0a376`**) | **M1 end diary: check per-dwarf wound counts in lists and day-scoped new-wound totals (2026-12-06).** Diagnosis (pinned): the validator and the prompt defined "wounds" differently — neither side was wrong. The M1 end diary's 8 was a true feed fact twice over (Aban Godensat's own count, and the day's new-wound total of 8 wound_new diffs), but the validator could only check the all-time 31, so no passing phrasing existed (`eight wounds` → vs 31, `eight wounded dwarves` → vs 12, per-dwarf list → vs 31 on the first number) and retries could not converge. Fix (validator NOT weakened — every number still checked against a real feed number; several previously-unchecked forms are now checked): G1 `_wound_dwarf_adjacent` — a wound number in a multi-dwarf list sentence is checked against the nearest preceding dwarf's count when the name–number text is an adjacent carrying construction (`_WOUND_ADJACENT_MIDDLE_RE`: whitespace, optional list comma, optional possessive, optional carrying verb with possessive/article; a possessive with no verb, or another dwarf's name, means the number is not this dwarf's); a wrong per-dwarf number still rejects, naming the true count. G2 `diff_unit_samples` `wound_new` carries a `count`; `build_diary_feed` sums it into `wounds_new_today` (full-sample path only; absent on lite days, where a day-marked claim goes unverified, never guessed); the prompt renders the day part inside the Wounded parens ("31 wounds in total; 8 new wounds today"); a day-marked wound-noun number is checked against the day total or the all-time total, totality words win over the day reading, and a day-marked number equal to neither fails naming both. Sentence slicing extracted to `_sentence_start`/`_sentence_text`, shared by the wound helpers. 13 new tests (`TestWoundListSentences` 4, `TestNewWoundsToday` 9), fixtures from the live-observed M1 feed (12 of 32, total 31, Aban 8, new-today 8). | **Live before/after on scratch** (real game, same pristine 337-04-08 fort, feed rebuilt from read-only copies of the M1 scratch world.db/journal.db/events.jsonl): BEFORE (base code) both stub legs reject with the exact live error ("claims 8 wounds but the feed says 31"); AFTER both write diary.md, plus a real DeepSeek leg (FreeInference) that wrote using both fixed phrasings unprompted ("Eight new wounds came in today… Zuntîr now carries five wounds… Aban… has eight wounds, all from before today"). Coordinator gate on the test-merge tree (identical to the merged tree): suite **6915 passed, 2 skipped, 13 deselected, 1510 subtests** (235 s); ruff clean; `proof/m1-end-diary-wound-mismatch/` + SELF-REVIEW.md. **Merged `9c0a376`, deployed 2026-12-05 ~23:17 PT (daemon 2313317, fresh decisions 2284–2286, tick 303737, rule).** Follow-ups (not built): retention picker can misattribute the failing sentence (scratch id=140); the M1 end-diary route returns the error without journaling it; dwarf-form day claim ("eight dwarves were wounded today" vs all-time 12) out of scope — now the running diary-wound-date-attribution track. |
| `42078bb` (branch `track/farm-plan-fallow-why-biome`, rebased as `track/farm-plan-fallow-why-biome-rebased`, **merged `8231629`**) | **Farm plan's fallow why names the biome (2026-12-06).** Diagnosis (pinned): the biome reason was known at exactly one place — `_ranked_candidates`, where the plot's `want_biomes` are matched against each crop's `biome_flags` — and the `continue` there dropped it silently, so the fallow `why` (which only saw `ranked == []`) could never name it. Fix (reason text only): `_ranked_candidates` now returns `(ranked, biome_biomes)`; `biome_biomes` is the plot's BIOME_* names (sorted) only when a seeded in-season crop exists and none of the seeded in-season crops grows in the plot's biome (a seeded crop that passes the biome but fails workshop/days is not a biome failure); `compute_season_plan` appends ". This plot's biome (...) grows none of the seeds on hand" only from that tuple, never by re-deriving the gate. The seed-count read moved above the biome check inside the loop (same pure computation, same value the ranking uses below it); ranking unchanged. 4 new tests (biome named; omitted with no seeds; omitted when a seeded crop passes the biome but fails the workshop gate; omitted underground). | **Live before/after on scratch** (real game, same pristine 337-04-08 fort both arms, `task:farm` building_id=3, plot #3 the A/B re-run's MOUNTAIN plot): BEFORE (main @50baac6) fails with the generic why, no biome; AFTER names `(BIOME_MOUNTAIN, BIOME_SWAMP_TEMPERATE_SALTWATER)` — plot #3 genuinely spans two biomes, and the gate requires a crop to grow in all of them. Fort state re-verified identical between arms (337-04-08, paused, 32 citizens, drink 828, food 59, wood 199). Coordinator gate on the test-merge tree (identical to the merged tree): suite **6919 passed, 2 skipped, 13 deselected, 1510 subtests** (233 s); ruff clean; `proof/farm-plan-fallow-why-biome/` + SELF-REVIEW.md. **Merged `8231629`, deployed 2026-12-05 ~23:29 PT (daemon 2324169, fresh decisions 2290–2291, tick 308742; 2290 llm ok=1, 2291 rule ok=1).** Follow-up (not built): the `task:farm` failure's generic `fix` string still doesn't mention the biome — candidate follow-up track. |
| `ca33bb8` (branch `track/diary-wound-date-attribution`, rebased as `track/diary-wound-date-attribution-rebased`, **merged `43866e6`**) | **Diary wound-date attribution: day-scoped dwarf counts (2026-12-06).** Diagnosis (pinned): the prompt and the validator had no day-scoped DWARF truth — not a feed off-by-one, not diff/display lag, not validator misattribution. Rebuilt from read-only copies of the live S2 state: 337-03-09 `wounds_new_today=0`, wounded 7 of 26, total 22, only Edëm's thread first recorded the previous day; 337-03-21 the same shape (0, 10 of 26, total 30, exactly two threads first recorded 03-20: Etur + Dodók); 337-03-10 the decisive counterexample — 12 new wounds across 3 dwarves, so a dwarf-form day claim cannot be checked against the wound total. The model counted the previous day's first-recorded threads because the feed offered no day-scoped dwarf number — and on a zero day, no day-scoped number at all. Pattern, not anecdote: 10 `claims 1 wounded` + 3 `claims 2 wounded` diary_error rows in the live journal. Fix: G0 the bare-count regex's citizen-noun group `dwarves?` never matched singular "dwarf", so "one dwarf was wounded" was entirely unchecked — fixed to `dwarfs?|dwarves` (a tightening); helper `_newly_wounded_dwarf_count` counts distinct dwarves with a `wound_new` change (None on a lite day, never a guessed 0); the prompt always renders the day fact on fresh days ("; no new wounds today" at 0, "; N new wounds today across D dwarves" above 0); day-marked dwarf-form claims checked against the day dwarf count with the all-time count as the other true reading, totality wins, wrong-under-both rejects naming both; "two new wounded dwarves" now matches instead of staying unverified; day-marked none/zero claims checked against the day truth; bare claims keep the exact all-time check. Open question answered: no, the bare-count validator should not require a date or names — true all-time phrasings must keep passing bare. Judgment call (coordinator ruling): no new feed key/diff/sample was added — the helper is a different aggregation of the same existing feed data, and 03-10 proves the wound total cannot serve as the dwarf count (using it would reject the true "three dwarves" and accept the false "twelve dwarves", i.e. weaken the validator, which the same brief forbids). In scope. 13 new tests (`TestNewlyWoundedDwarvesToday`), fixtures from the rebuilt live feeds. | **Live before/after on scratch** (real game, feeds rebuilt from read-only copies of the live S2 world.db/journal.db/events.jsonl, one script, same feed/stub/call; BEFORE throwaway worktree at 9c0a376): BEFORE both exact live errors reproduce (`claims 1 wounded but the feed says 7 of 26 are`, journal id=7102; `claims 2 wounded but the feed says 10 of 26 are`, journal id=7147) and the singular stub WROTE (the G0 hole); AFTER the wrong day claims reject naming the day truth (`0 newly wounded today (7/10 wounded in total)`), the true none/day sentences write, 03-10 "three dwarves" writes while "twelve dwarves" rejects naming 3, and a real DeepSeek leg (FreeInference) wrote the 03-09 entry first attempt, dating Kib's wound correctly to its first recording (03-07). Coordinator gate on the test-merge tree (identical to the merged tree): suite **6931 passed, 2 skipped, 13 deselected, 1519 subtests** (232 s); ruff clean; `proof/diary-wound-date-attribution/` + SELF-REVIEW.md. **Merged `43866e6`, deployed 2026-12-06 ~00:10 PT (daemon 2362075, fresh decisions 2306–2307, tick 329539; 2306 llm ok=1, 2307 rule ok=1).** Follow-ups (not built): fronted-today zero claims ("Today, no wounds were taken") still fall through to the all-time check — the second zero site searches only after the match, unlike the first none site which searches the whole sentence; the day-dwarf rule (0 → pass, > 0 → raise, None → skip) now appears in three places (bare-count dwarf block, none-branch, bare-zero dwarf form) — considered, left inline, reconsider if a fourth site appears. |
| `7b2c8cd` + gate fix `e5b7c08` (branch `track/year-tier-scoping`, rebased as `track/year-tier-scoping-rebased`, **merged `c6d96b4`**) | **Year-tier scoping: anchor-only proof, pilot-measured pace, quicksave fix (2026-12-06).** No production code changed (proof docs + scripts only). Scope: "year-tier proven" = ONE full 336-day run on anchor S0, M1 driver, Free Pi `deepseek-v4.1-flash-1017`, scored by `score_year_run`, valid per `year_validity`; full 6-scenario matrix OUT (S1–S5 `blocked-no-start-save`, no registered start save; 6 runs serial ~4 days). Pilot (7 days, S0 clean base, scratch :105/5005/8790): 1158.6 s wall, 7.59 game days, 152.7 s/day → 336-day run ≈ 14–16 h; 97 s/day estimate stale (~60% slow); 17 decision ticks (~2.2/day, not 8), 16 model calls mean 58.2 s, 1 failure recovered, drink 38→102. Quicksave gap found + fixed in setup (`df_dir: ""` → scratch DF copy; verified 9.7 s quicksave + dated backup; status-endpoint `done`-while-failed residual named). Load-bearing gaps for the full run: no driver resume / log-merge, no periodic quicksave, events journal starved by the parked poller (siege undetectable), `run_end` reason hardcoded "day complete". Docstring staleness noted (day-tier mean 89.9 pre-correction vs 87.4 post-correction, verified against LEADERBOARD.md: the 9 scored S0 runs average 87.42). | **Pilot live on scratch** (real game, Free Pi; live FreeInference key never touched): `proof/year-tier-scoping/PROOF.md` + `SCOPE.md`, run logs gitignored in `logs/`. Coordinator gate on the test-merge tree: suite **6931 passed, 2 skipped, 13 deselected, 1519 subtests** (232 s); ruff clean after a coordinator gate fix (`e5b7c08`, one dead line, F841 — the track's ruff run missed it). **Merged `c6d96b4`, NO DEPLOY** (no daemon code). Follow-up: the full 336-day S0 run as its own track, after (1) a resume story, (2) a save strategy, (3) the events-journal question — all built and live-verified on scratch first. |
| `096b701` (branch `track/build-workshop-timeout`, rebased as `track/build-workshop-timeout-rebased`, **merged `d67d48c`**) | **build_workshop timeout: own-labor fail-fast + tick-bounded wait (2026-12-06).** Diagnosis (pinned, live): a Clothier's shop takes ~13.7k game ticks to build (~9.5k for its sole CLOTHESMAKER holder to claim the job while idle, ~4k to walk and build) while the 120 s wall wait advances the game only ~10k ticks at best (M1: 9,973) — the timeout fired on a build proceeding normally. The blanket VG-55 claim is refuted for the clothier (and the forge): only the workshop's own-labor holder can claim its ConstructBuilding job. Fix: fail fast when no sane citizen holds the kind's own labor (new live-grounded-only `WORKSHOP_CONSTRUCTION_LABORS`: clothier→CLOTHESMAKER, forge→4 forge labors; unmapped kinds fail open; insane holders don't count; unknown pool fails open; refusal names the labor and `labor_toggle`); tick-bounded wait for `build_workshop` only (15,000 game ticks, 600 s wall backstop; `DEFAULT_BUILD_TIMEOUT` stays 120.0 for every other builder; stale-plan guard untouched); timeout reasons name the bound that fired (`tick_budget`/`ticks_elapsed` in detail). VG-55 blanket corrected everywhere it taught the refuted claim (actions/catalog/planner/survival/daemon/idle + docs); material-labor claims stand where correctly scoped. `planner._FORGE_LABORS` is now an alias into the map. Catalog pins re-measured: full 43,570 (< 43,600, omitted `[]`), live 37,615 (pin 37600→37700). | **Live before/after on scratch** (real game, same pristine 337-04-08 state, real daemon route): BEFORE clothier → 120 s timeout, 3/3; AFTER clothier ok=True #43 stage 3, 178.8 s wall, 13,767 ticks; craftsdwarf control 15.9 s; fail-fast names CLOTHESMAKER in 11.2 s with nothing placed. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6938 passed, 2 skipped, 13 deselected, 1519 subtests** (242 s); ruff clean; `proof/build-workshop-timeout/` + SELF-REVIEW.md. **Merged `d67d48c`, deployed 2026-12-06 ~01:00 PT (daemon 2410079, fresh decisions 2322–2323, tick 349718; 2322 llm ok=1 via the designed Free Pi fallback leg, 2323 rule ok=1).** Follow-ups: M1 driver 120 s HTTP timeout (merged `cdb01ed`, no deploy — driver script only); affordance surfacing of the own-labor gate (merged `376f445`, deployed 2026-12-06 ~02:00 PT); rule 1e2 targeting the holder first (merged `42f3889`, deployed 2026-12-06 ~04:00 PT); other workshops unmapped (spawned as the workshop-construction-labors-map track); VG-34 guard + tick budget (spawned as the build-workshop-tick-budget track). |
| `b79964f` (branch `track/action-wait-fresh-announcement`; base `09310f3`) | **Action wait recovers a fresh-announcement block through the existing LP-17 resolver (2026-12-06).** `unpause_with_guard` re-raised whenever `space_recovery_guard` returned `fresh-announcement`: the verdict's age is measured in game ticks, which freeze while paused, so a report fresh at the pause stayed fresh for the whole wait (the farm-wait BLOCKED record: `newest_age: 5` then `wanted False, got True`). New `actions.popup_resolver` ContextVar; `Daemon.run_task`, `Daemon._planner_loop` around `_planner_tick`, and the raw action route install `Daemon._resolve_announcement_popup` — the same capture-then-dismiss resolver the daemon's tick-end unpause already uses. A fresh block delegates to it, the text is recorded BEFORE Enter, the popup clears, and the wait retries the plain `set_paused(False, send_space=False)` once; a refused/raising resolver still re-raises the original failure. No second mechanism, no wall-clock age change, no `set_paused` semantics change; outside a resolver scope the old loud failure stands. Tests: resolver success/refusal/error/absent/non-fresh, wait recovery, scope reset, task-scope install/reset. | **Live before/after on the same scratch force-paused state** (05-02, 336-05-11, tick 146775; raw `SetPauseState(False)` refused; a real `showAnnouncement` at the paused tick → guard `{blocked: fresh-announcement, newest_age: 0}`; daemon 8791/8792, RPC 5002, :102): pre-fix (main) `POST /v1/tasks/gather` → `ok:false`, `error_kind: verification`, `"pause flag did not stick: wanted False, got True (Space fallback disabled on this path)"`, **journal empty**, still paused, no job; post-fix (this worktree) the same state → `ok:true`, 3 shrubs marked in `[15,19,65,25,29,65]`, **2 GatherPlants jobs (11368/11369)**, journal `world_announcement` (text first, tick 146776) then `dialog_dismissed` (`attempts=1`), guard after `allowed:true`, clock **146776→146881**. Proof: [proof/action-wait-fresh-announcement/PROOF.md](proof/action-wait-fresh-announcement/PROOF.md). | Gate (worktree): suite **6873 passed, 2 skipped, 13 deselected, 1506 subtests passed** (227 s); ruff clean; SELF-REVIEW.md in the proof; live S2 untouched. |
| `14fa81d` (branch `track/textviewer-recovery`; base `eb7d10e`) | **Textviewer-held fort recovers without a human keypress (2026-12-06).** Root cause: `dialogs.textviewer_gate_decision` ignored a positively identified report textviewer whenever the dialog-tick baseline was absent, treating `baseline=none` as proof of advancement. The baseline's wall-clock max age (`_DIALOG_TICK_MAX_AGE_S`) expires in seconds while a real planner tick takes minutes, so every sighting was a first sighting; the live S2 fort sat at tick 222241 behind a liaison textviewer for ~30 min (journal gate rows 7536/7547/7552, all `baseline=none`, `ignore`). Fix: the gate ignores ONLY with a valid integer baseline and `game_tick > baseline` (observed advancement); a first sighting or malformed baseline engages the existing `dialogs.advance` path, and the existing VG-46 tick-end unpause/Space guard clears the post-dismiss pause. Tests updated (`test_textviewer_gate_decision_table`, `TestVG51ReportTextviewer`); `docs/DIALOGS.md` and the VG-51 integration records corrected. | **Live before/after on the same scratch save (337-04-08, real `viewscreen_textviewerst`, 0 actions):** main code/daemon 8788 logged `gate: ignore — baseline=none`, tick done at 114120, focus `textviewer`, paused, year_tick unchanged; fixed code/daemon 8787 logged `gate: engage — first sighting`, `dialog_dismissed` (`removed=True`), VG-46 `Space retry fired` (`newest age 4124`), focus `dwarfmode/Default`, paused False, **year_tick 113100 → 113359**; DF alive. Proof: [proof/textviewer-recovery/PROOF.md](proof/textviewer-recovery/PROOF.md). The first attempt used a missing page filename and DF aborted (`Text generation failed`), disclosed in the proof; the proof run uses an empty page. **Deployed live by the supervisor restart (see Known gaps):** the live DF aborted at 19:49:37 PT (SIGABRT in libruby); the **user** systemd supervisor relaunched the pinned save at 19:50:32 and the daemon at 19:51:47, after the fix merge (`e7e5d74`, 19:49:34), so the live daemon runs the fixed gate. Live state: 337-07-18, paused on load, 46 citizens, drink 849, food 93; health ok, busy false. No live textviewer event yet; the live post-load unpause did recover through the shared guard at 19:57:30 PT (`vg46_guard`: Space retry fired, newest age 1802, clock 337/222222, focus `dwarfmode/Default`), so the live loop is healthy after the supervisor restart (that is the guard branch, not the textviewer engage branch). Announcement-age check: the guard read stale age 4124 and fired; the frozen-fresh case was not reproduced, and it is not the same root cause (gate baseline is wall-clock; announcement age is game ticks) — the announcement-age row stays queued. | Gate (worktree): suite **6865 passed, 2 skipped, 13 deselected, 1506 subtests**; ruff clean; catalog untouched; self-review logged in the proof. |
| `62d07be` (branch `track/brew-false-block`; base `f022559`) | **Brew "false block" on 337-04-08 — REFUTED, and the real cause fixed (2026-12-06).** The M1 side finding 3 was a misread: on the pristine 337-04-08 state the same route accepts `queue_job brew x2` (jobs 13284/13285; need 3 vs 6 stacks / 8 plants / 4 barrels, 1 held). The M1 refusal was truthful at action time: the 120 s `build_workshop` (Clothiers bldg_43) wait ran the fort from tick 109773 to 119746 (M1 journal: `pause_guard` re-paused at 119746, newcomers arriving then), and the brew at 02:28:50 ran against 337-04-16 with 0 brewable. The real defect was the driver executing the tick's remaining actions after the clock moved. Fix in `scripts/m1_driver.py`: `STALE_ACTION_S = 45.0`; `clock_moved()` (fail-open on an unreadable tick); after any action that ran ≥ 45 s the driver fetches a fresh snapshot and, if the tick moved, logs `stale_tick` plus one `action_skipped` per remaining action and breaks; `_advance_clock` now logs the server's `tick_before`, so the record is consistent. Tests: `TestClockMoved` (moved/backward, same, and the fail-open table). | **Live before/after on the same reloaded pristine 337-04-08 state** (real game, daemon, routes; only the model reply is scripted): Arm A (pre-fix `f022559`): the real `task:brew` ran 120 s, then the stale `queue_job brew x2` **executed** (jobs 13300/13301); Arm B (fixed): the same `task:brew` completed in 119.9 s, then `stale_tick {"decision_tick": 109713, "moved_tick": 113058, "elapsed_s": 119.9, "skipped": ["queue_job"]}` and one `action_skipped` — **no queue_job record**; `clock_advance` 113058→113100 (advanced 42) consistent. Proof: [proof/brew-false-block/PROOF.md](proof/brew-false-block/PROOF.md). Gate: offline suite + ruff on this worktree (see the commit); catalog untouched; scratch DF/Xvfb/daemon torn down; live S2 untouched. |
| `c3cb475` (branch `track/m1-day-live-proof`, **merged `ae94c65`**; base `b5daaa0` tree + the catalog pin `47a7ae7`) | **M1 day live proof — the owed re-mark run, answered NEGATIVE (2026-12-06).** The board's finish-line cell asked for a live M1 day where the model re-marks enough to fire the loop-pattern line (`assembler.detect_loop_patterns`, threshold 3 within 20 decisions). Driven for real on a scratch copy of the pristine `gen2-region7-00332-0-00337-04-08` save (32 citizens, drink 828, food 59; daemon 8787 / RPC 5002 / :102; live Free Pi `deepseek-v4.1-flash-1017`; the live S2 daemon/fort untouched). Run: `run_start` 02:19:21, `start_tick` 109713 → `end_tick` 110913, **`run_end: day complete`, tick 119964, 10 actions, 0 idle**. The model made the same `designate_dig` on `[92,93,64]` twice (ticks 1 and 2), one short of threshold 3; the clock advance then ran past the day end and the run ended at the tick-3 snapshot, so **no loop-pattern line ever rendered** — the detector's live line is not proven. The day itself completed, and the run is an honest negative, not a fix. End state: drink 812, food 26 (edible raw 1u — critical), stone 0; end diary rejected (`8 wounds` vs the feed's 31). Full write-up with the setup, the refused first pre-flight (poller lock starvation), the action table and the limits: [proof/m1-day-live-proof/PROOF.md](proof/m1-day-live-proof/PROOF.md). | **Live on scratch** (real game, real HTTP surface, real model); the live S2 daemon/fort untouched — no deploy needed. Run log local at `logs/m1-20261206-021921.jsonl` (gitignored, as all M1 logs); first refused attempt `logs/m1-20261206-021520.jsonl`. Gate: no production code changed (proof + HANDOVER only); offline suite and ruff on this tree, self-review logged in the proof. |
| `f2effed` (branch `track/quicksave-async-ack`; **merged `d8a0b50`**) | **Quicksave endpoint acks before the save; the save runs on a worker.** The route ran `_quicksave_if_due(force=True)` inside the request under `rpc_lock`, so the 200 could only be written after a 14–200 s save and a 10 s client got HTTP 000. New `Daemon.request_quicksave()` starts a `dfh-quicksave` worker that holds the same `self.lock` (= the server's `rpc_lock`, `create_server(lock=self.lock)`) for the save and returns at once (`accepted/state/already_running/took_ms`); a second request while the worker is alive is deduped; `quicksave_status()` (idle/running/done/error + started/finished/error) is on `GET /v1/control/daemon -> quicksave` without taking the RPC lock; `stop()` joins an in-flight endpoint save (150 s bound) before the stop-time save and skips the stop-time save while one is running; a worker thread that never starts is state `error` + route 503, not a forever-running status. Tests: async/dedupe, worker error, start failure, endpoint-returns-before-save. | **Live-proved on scratch** (real game, real HTTP surface; `proof/quicksave-async-ack/PROOF.md`): scratch fort `gen2-region7-00332-0-00336-05-11` (18 citizens, paused; RPC 5002, Xvfb :102), daemon from this worktree on 8786. `POST /v1/control/quicksave` **200 in 0.001 s**, `accepted:true/state:running/already_running:false`; an immediate second POST **200 in 0.001 s**, `already_running:true`; `GET /v1/health` during the save **200, busy:true, df_reachable:true**; the save's own `started_at→finished_at` = **14.4 s**, polls running at 0–14 s and **done at 16 s** (busy false, error null); new dated backup `.../save/gen2-region7-00332-0-00336-05-11/world.sav` **35,187,256 B at 17:46**; after: health ok/busy false, `event_seq` 41670 in two reads 3 s apart, `GET /v1/jobs` 200 (count 4). Limit: pre-fix no-ack is by construction, not a live pre-fix capture; poller parked for the run (separate farm finding), route/worker untouched by it. | Gate (worktree, rebased on `3ff41fc`): suite **6862 passed, 2 skipped, 13 deselected, 1506 subtests**; ruff clean; focused quicksave 38 passed; catalog untouched; SELF-REVIEW.md on the branch. |
| `8130e74` (branch `track/paused-loop-unpause`, **merged `f695948`**) | **Paused loop leaves the game running — race closed.** `set_loop_paused(True)` sets `_loop_paused` BEFORE it takes `daemon.lock` to pause the game, but `_unpause_at_tick_end` only checked the flag before the lock: a tick that read it false could take the lock after the pause request paused the game and unpause it at the tick's end, and the paused loop never ran again to re-pause it (live 2026-12-05: a scratch fort ran ~40 min / ~30+ game days unpaused). The flag is now re-read inside the lock; either lock order ends paused. Regression test `test_tick_end_unpause_rechecks_pause_under_lock` fails on the pre-fix code (`AssertionError: False is not true`) and passes with the fix. | **Live-proved on scratch** (this worktree, real game): the 336-04-13 fort (18 citizens, drink 5, 42 jobs) on RPC 5002/:102, daemon 8785 with the loop running; `POST /v1/control/daemon/pause` during a real in-flight tick blocked **18.285 s** on the tick's lock and returned `loop_paused:true`; after `tick 1 done: 16 decision(s), 1 ok, game tick 115266, 130700ms` the game stayed paused (`/v1/pause {"paused": true}` at every sample through 00:54:37) and the log read `tick skipped (loop paused or not ready)`; journal row 72 `daemon_loop_paused`. Limit: the live run cannot force the sub-millisecond interleaving; the regression test models it and fails on pre-fix code. Gate: suite **6859 passed, 2 skipped, 13 deselected, 1506 subtests**, ruff clean; `proof/paused-loop-unpause/PROOF.md` + SELF-REVIEW.md. Deployed 2026-12-05 ~20:48 PT as part of `69657e1` (daemon 2175799). |
| `37e6a04` (rule `3f72e04`; **live proof merged `a80d6fa`**) | **Brew-shortage gather injection — LIVE-PROVED 2026-12-06.** When the drink step is critical and brewable stock is in stock but no further brew can land (all stacks held by queued/in-flight brews), the planner emits a priority-1 `gather plants for brewing (brew short on plants)` (`designate_gather`) instead of leaving the model's futile brew unanswered. Proved on the real S2-era state `gen2-region7-00332-0-00336-03-28` driven to **336-04-12, drink 5, 18 citizens, 14 brewable stacks (27 plants), 25 empty barrels, 2 stills** by real play only (real drinking; a real `designate_gather` of 30 shrubs → 29 jobs → brewable 2→15 stacks, food 9→46; no spawns/forbidden/UI). Pre-injection snapshot said “Drink is CRITICAL: 5u left” and suggested the brew task; the real route accepted `queue_job brew x14` (jobs 11254–11267, holding all 27 plants), then refused the next `brew x1` with “need 15 in total …, have 14 — gather plants first”. Fixed arithmetic on that state: held 14, affordable 0, short_on_plants true. Pre-fix `decide()` on the same collect returns **0 drink decisions**; fixed returns **1** priority-1 gather. The real daemon tick executed it: decision **32**, `designate_gather`, ok=1, “marked 27 shrub(s) in [175,99,65,185,109,65]; 25 GatherPlants job(s) spawned” (jobs 11268–11292), daemon log `tick 1 done: 16 decision(s), 1 ok … 92404ms`. | **Live-proved on a scratch copy of the real save** (house scratch rule); live S2 daemon/fort untouched, no deploy needed for this proof. Full write-up and limits: `proof/brew-short-live/PROOF.md`; raw artifacts `/tmp/brew_short_*.json` and `/tmp/brew-short-live-state/`. |
| `43fd6b3` (branch `track/brews-held-double-count`; **merged `0900eb6`**) | **Brews held: a claimed brew counts once** (the audit's live false block): `brews_held`, the planner's `_held_brews`, the `queue_job` fail-fast and the daemon task guard now read one `materials.held_count`, which dedupes the queued and in-flight lists by `df.job` id. A claimed brew stays in the world job list until it starts (the walk to the still), so the old sum counted it twice: on 337-07-18 queued 5 + in-flight 1 (job 13855 in both) read held 6 and affordable 0, while the true distinct held was 5 and 1 brew could land. Id-less jobs are counted on each side (never under-counts); bool ids are not ids. | **Live before/after on the real 337-07-18 save** (46 citizens, drink 849; scratch DF, game paused): main `8fc1b52` snapshot `BLOCKED brew: need 7 ... have 6`, route `brew x1` refused `precondition`; fix `43fd6b3` snapshot `ready: brew` (`enough for 1 more brew`), route accepted `brew x1` (job 13891), post-state held 6 / affordable 0. Raw `/tmp/brew_dedupe_*.json`; full write-up `proof/brew-dedupe/PROOF.md`. Gate: suite **6858 passed, 2 skipped, 13 deselected, 1506 subtests**, ruff clean, catalog 43,260/43,300 headroom 40 omitted [] (unchanged from main); self-review logged in the proof. |
| `2bf223a` (branch `track/affordance-farm`, **merged `afda601`**) | **Affordance farm light from live state** (A/B verdict follow-up, 2026-12-05): the farm family read only the previous planner tick's season plan, so it was absent from every paused-loop / HTTP-route snapshot — and the A/B treatment arm then proposed MUSHROOM_HELMET_PLUMP on sunlit plots twice. New `affordances._farm_light`: a fallow plot's z against the fort's surface (buildings.lua's FarmPlot z; the LP-10/VG-53 definition) says which plots can take underground crops and which are above ground; the assembler falls back to `spatial.ground_building_z` over the state's own building list when the areas cache is cold (no probe, no pause). An empty plan `{}` is treated as no plan content, so the line still renders on the daemon route; a non-empty plan still wins. Not BLOCKED on an all-above-ground fort — an above-ground crop can still be valid and the biome check stays with the action's probe; the line names the constraint instead. Unknown surface/list/crop_index never becomes a verdict. 12 new tests; assembler token pin 1465 → 1490 (+25, documented). | Live BEFORE/AFTER on the same pristine 337-04-08 fort (5 fallow plots at z65, surface 65, same tick): main daemon `8774` section had **no farm line**; fix daemon `8775` renders `farm: all 5 fallow plot(s) are above ground (sunlit) — only above-ground crops can be planted there; underground crops (plump helmets, …) need a plot below the surface (build_farm_plot underground)` (`/tmp/farm_before.json`, `/tmp/farm_fix.json`, `/tmp/farm_ab.txt`). Gate (worktree): suite **6850 passed, 2 skipped, 13 deselected, 1506 subtests**, ruff clean, SELF-REVIEW.md on the branch; the assembler token pin moved 1465 → 1490 with the reason at the pin. |
| `90d23e8` (track `1bbc246`, branch `track/task-wait-pause-truth`) | **Post-load unpause flake no longer fails a task as a transport error.** One shared guard — `announcement_popup.space_recovery_guard` (map focus `dwarfmode/Default` AND reports empty-or-provably-stale AND a readable fresh clock) — now decides the Space recovery for BOTH the daemon's tick-end retry (moved out of `_vg46_space_retry`, same budget/logging) and a new `actions.unpause_with_guard` used by `_wait_for_paused`'s burst unpause and its "restore running" finally. `set_paused` semantics are untouched (VG-42: a `send_space=False` caller still fails loudly by itself); the recovery is explicit at the two call sites. The wait's `_Fail` is now caught in `_run_single_task` and returned as a task envelope (`ok=False`, reason naming the wait + the pause failure, `fix` naming the retry, `evidence.job_ids`) instead of escaping to the HTTP net. `parse_game_date`/`read_game_date` moved to `announcement_popup` (daemon keeps them as aliases) so the guard shares one clock reader. Found by the affordance A/B: Arm A tick 1 `build_workshop` and Arm B tick 1 `task:brew` both hit the pristine load"s `PAUSE_ON_LOAD` flake and reported it as an infrastructure failure | **Live-proved on the scratch pristine load (337-04-08, 2026-12-05):** `paused at load: True` → guard `{allowed: True, focus: dwarfmode/Default, reports_empty: False, newest_age: 736, now: (337, 109713)}` → `dfh actions: set_paused Space fallback suppressed (send_space=False; wanted False, got True)` → `dfh actions: unpause did not stick; Space recovery allowed (focus dwarfmode/Default, reports stale)` → Space fired (count 1), `paused after: False`, `year_tick advanced 109728 -> 109937`, game re-paused. That is the exact shape that used to become a 502. Gate: suite **6758 passed, 2 skipped, 13 deselected, 1506 subtests**, ruff clean; SELF-REVIEW.md on the branch. **Not live-proven: the modal-refusal branch with a manufactured popup** — `dfhack.gui.showPopupAnnouncement`/`showAnnouncement` did not produce a screen/focus change on this build and no live textviewer was manufactured; that branch is the unchanged VG-42/VG-46 path plus unit tests (9 guard cases + the blocked-wait cases). Re-exports keep `daemon._parse_game_date` / `daemon._read_game_date` patchable |
| `37f600e` (track `992b7ed`, branch `track/suggest-drink-kind-gate`) | **The brew/cook suggestions are gated on the attention item's kind, not on a substring of its text.** The P2 distress item's own text says "check drink/food stocks first (the usual cause)", so `"drink" in text` sent every distressed fort to brew: the live snapshot read "Suggested action: run the brew task — the fort is short on drink" while its own Stocks line said drink 828 (affordance Arm B tick 2). New `_is_drink_item` / `_is_food_item`: a real `low_drink` / `low_food` item, or a `dying_dwarf` item whose text names thirst/hunger. The dying-dwarf-with-drink-in-stock route (the slab step) still enters the drink branch, unchanged. Test fixtures that encoded the old substring behaviour with invented kinds (`needs`, `new_arrival`) now carry the real attention kinds | **Live-proved on the same pristine scratch fort (337-04-08, drink 828, the distress item present):** `/v1/snapshot` on the fixed baseline carries **no** `Suggested action` line at all (the false brew nudge is gone) — before/after snapshots saved at `/tmp/sa_armB_fixed.jsonl` (tick 2, pre-fix lie) and `/tmp/sa_f2_after_snapshot.json` (post-fix). A real `low_drink` item still brews (unit-tested; no live drink-low state was manufactured). Gate: suite **6759 passed, 2 skipped, 13 deselected, 1506 subtests**, ruff clean |
| `34ec767` (branch `track/snapshot-affordance-clean`; layer `7b08508`, cook/manager fix `34ec767`; **merged `4fa80ba`**) | **Snapshot affordance layer — per-family AVAILABLE/BLOCKED in the snapshot** (Mikey's top priority, 2026-12-05). New `src/dfagent_harness/affordances.py` (16 families: brew, cook, craft, carpenter, weave, garments, slab, charcoal, smelt, forge, build (per workshop kind), dig, gather, farm, manager_order, depot): each is `ready` or `BLOCKED: <blocker> — <unblock step>`, computed only from ground truth the harness already derives (stocks/brewable truth, workshop presence, verified sites, ghost-mason prerequisite, clothing reachability, manager verdict, dig site, farm season plan, trade). `assemble()` gains the `affordances` section (cut-order 90, compact one-line fallback) and `farm_plan`/`manager_present` inputs; the daemon passes the previous tick's season plan (same convention as dig_site/sites) and the verdict from the probe it already runs; the HTTP snapshot route reads the daemon's cached verdict (`_manager_present_cached`) and never probes while the game may be unpaused. An unknown manager verdict omits cook/manager_order — never "ready" on an unknown. Measured first-call prompt delta **+120 tokens** (A2d 26,038 → B2 26,158); the snapshot text itself grew 1,369 tokens (16,223 → 17,592) and the calls are on different ticks, so this is not a controlled section-only measure. | **A/B verdict written (2026-12-05): inconclusive on futility at n=1 treatment decision** — A2d made 2 decisions (4/12 futile), B2 made 1 (2/6); the equal rates are not an effect. What it licenses: the blockers rendered correctly and the model followed the unblock chain; the farm family was absent from the treatment snapshots (fixed `afda601`). Full table + limitations below; the pre-fix arm (54.2% by the ok=0 rule) is superseded and is not the comparison. Live section proof: pristine 337-04-08 `/v1/snapshot` renders 5 ready families and BLOCKED garments/slab/smelt/forge/charcoal with exact blockers/unblock steps (`/tmp/sa_b2_snap0.json`, 109,240 B); in B2 the model followed the unblock step (designated the deep stair to open the stone → mason → slab chain) and its `manager_order_create` succeeded. Gate (worktree): suite **6840 passed, 2 skipped, 13 deselected, 1506 subtests**, ruff clean, SELF-REVIEW.md on the branch. **Closed by `afda601`:** the farm family now derives each fallow plot's light from live plot z vs surface, so it renders on paused-loop snapshots; live before/after in the farm row above. The A/B still needs an equal-decision re-run before any effect claim. |
| `33639b1` (track `44c0b0f`, fix `e61ade2`, branch `track/daemon-cumulative-row-reconciliation`) | Daemon cumulative row reconciliation (events-cancels finding 1): the id-only bus dedup key `job_completed:{job_id}` dropped the second job's completion when a fort reused the id (13529: PlantSeeds tick 10354, then the CustomReaction barrel tick 24995 — the barrel's completion never published, and the direct detector's "vanished 1" was wrong). Key is now `job_completed:{id}:{type}:{year}:{tick}` (same record replayed still dedups). `_event_counted_ids` now ages out on the same 20-poll `_COMPLETED_MAX_AGE` bound as the corroboration memory, so a same-type id reuse cannot suppress the new job's queued count or swallow its vanishing. The brief's suspect (`_event_counted_ids`) is REFUTED for the incident — the real cause was the bus dedup key. Diff 2 files +107/−12. STATE.md committed on the branch (not merged — working note, per the proof-branch precedent). | Gate (coordinator, rebased tree `44c0b0f` on `d24d8f8`): suite **6726 passed, 13 deselected, 1498 subtests** (track's post-rebase run was 6724 + 2 skipped — the 2 are the anchor tests that skip in worktrees and pass from the main checkout, known pattern); ruff clean; catalog compact unchanged 43,212/43,300, headroom 88, omitted []. Self-review read by the coordinator (real, critical, risks named; did not weaken fix or test to force the comparison). Scratch live proof Phase A PASS — both 13529 `job_completed` events in the scratch daemon's `events.jsonl` (seq 20321 PlantSeeds tick 10354; CustomReaction tick 24995, worker 8171), verified by the coordinator's own read, with the new dedup keys visible in the journal. Phase B literal delta-equality (daemon delta == direct delta on the same transition) CLOSED as unachievable by method, not by fix gap: a two-sample direct detector structurally cannot see a job queued after state1 and gone before state2 with no watcher completion (the documented M7 residual); the daemon, sampling every poll, sees it and its round-2 delta reconciles exactly (queued 2 = barrel 13556 completed via watcher + bed 13557 cancelled, new cancel year 244 time 29935). Resume point if the literal comparison is ever wanted: change the comparison harness (feed the direct detector the daemon's intermediate per-poll collects), not the fix — documented in the branch STATE.md. **MERGED ~18:10 UTC, NOT deployed (wind-down: no deploys — live daemon stays on the snapshot-endpoint code, pid 1681967).** Live proof owed: next live batch where a job id is reused and the second job's outcome is recorded in the daemon's accounting. Findings queued: `_completed_ids` cross-type 20-poll mis-bucket residual + `unit_death:{uid}` same id-only shape (deliberately not fixed — would change pinned untyped-corroboration behavior). Teardown verified by the coordinator: scratch daemon 1684189 and scratch DF 1682980 gone, Xvfb :106 killed, ports 5003/8774 free, live DF 25808 / daemon 1681967 untouched |
| `7406932` (track `55fb608`, branch `track/logs-cleanup-diag`) | Logs cleanup — the brief's core job was already done: `e27107a` (2026-12-03, ancestor of main) untracked all 54 eval logs (`git rm --cached` + `logs/**/*.jsonl` / `logs/**/*.json` in `.gitignore`); `git ls-files logs/` is 0 before and after. The track re-verified the decision (no code or test loads any of the 54 by path; headline scores already recorded in `docs/LEADERBOARD.md` / `docs/EVALUATION.md`; files stay on disk as local artifacts and in git history) and ran the full sweep on origin/main (584 tracked files): `*.log` / `*.db` / `*.sav` / `*.dat` tracked 0 each; `data/` / `scratch/` 0; the only tracked `*.jsonl` are 2 deliberate test fixtures; `*.json` 24, all source; `third_party/downloads` untouched. The one genuine gap found and fixed: `diag/` in the main checkout is untracked AND unignored — ad-hoc diagnostics (Nov 30–Dec 2, VG36/VG40/VG41 watches), 952 MB including a 1.09 GB core dump (`vg36-core-2203077`); nothing writes to `diag/`; one broad `git add` would have swept the core dump into git. This merge is that one line (`diag/` in `.gitignore`). Push note: the remote branch `track/logs-cleanup` already existed at `2f60fe7` (the Dec 3 track's branch, same patch) — the new commit went to fresh branch `track/logs-cleanup-diag` instead; never force-pushed. Coordinator lesson (logged): verify a cleanup premise on current main before spawning, and check remote branch-name collisions at spawn. | Gate (coordinator, merged tree `b3cdcea`, identical to the tested test-merge): suite **6721 passed, 2 skipped, 13 deselected, 1498 subtests**; ruff clean; `git check-ignore -v` confirms `diag/vg36-core-2203077` and `diag/watch.log` ignored via `.gitignore:14`. No daemon code changed — no restart (standing exception); live daemon stays on the snapshot-endpoint code, pid 1681967. No live proof owed (gitignore-only). Findings queued: (1) `docs/LEADERBOARD.md` lines 20–31 and `docs/integrations/INTEGRATION-DOCS1.md:72` cite manifest paths (`logs/eval-day-S0-r1-...jsonl.manifest.json`, "logs/m1-*.jsonl files stay tracked") that no longer exist in a fresh clone — scores are recorded but the cited evidence lives only in git history / local logs; needs a docs pass noting manifests live in git history (e.g. `git show e27107a^:logs/...`) or re-attaching them somewhere deliberate |
| `2e6eb7f` (track `0e99bc0`) | GET `/v1/snapshot` answers from the tick's cached snapshot (candidate (a), decided from measurement). Root cause: the handler did a fresh collect on every call — 30–40 s on a mature fort (items ~15 s, stocks ~10 s, units ~8 s, buildings ~8 s) — so a 30 s client timed out with no server error. The daemon now assembles the tick state a second time in the `live=False` wording on every tick (the "peek" in `_record_snapshot`, ~0.02 s — the collect is already paid) and stashes it; the route serves that cache labelled `fresh:false` with the snapshot's tick and `snapshot_age_s`. `?fresh=1` forces the old fresh-collect path (now labelled `fresh:true`). `assemble()` gains `record_baselines=False` for the peek (a peek that recorded baselines would render every section "unchanged" on the next tick's decider snapshot; one that diffed without recording would render the peek itself as one-liners). Rebase conflict in `assembler.py` (main added `diff_only`, track added `record_baselines`) — kept both, they compose (`record_baselines=False` skips diffing entirely; `diff_only=True` diffs without recording; defaults diff and record). **No in-repo caller changed** — verified each (m1_driver, MCP `_observe`, eval_run reload check, test mocks, fort_watch comments, progress cron checks `/v1/health` only): the cached response is indistinguishable from today's fresh response except the freshness fields, which every caller ignores. Docs updated (`docs/OBSERVE.md`, server docstring). Diff 7 files +309/−14 | Gate (coordinator, merged tree `3fbe776`, identical to the tested test-merge): suite **6721 passed, 2 skipped, 13 deselected, 1498 subtests**; ruff clean; catalog compact 43,212/43,300, headroom 88, omitted []. Scratch proof (track, mature S2 fort, all 2026-12-05): OLD code — 20 attempts at 30 s, **18 timed out** (4/5 loop paused, 14/15 in ticks 1–3); the 2 that made it took 23–24 s; 180 s followups all returned 200 in 32–84 s. FIXED code, loop running — **110 attempts, 110 ok, 0 failed, max latency 0.01 s**; cache tick advanced 373028 → 382365 across ticks; first cached read 200 in 0.001 s, `fresh:false`, age 19.5 s. FIXED code, forced quicksave window — **47 attempts, 47 ok, 0 failed, max 0.01 s**, while two real quicksaves held `rpc_lock` ~34 s and ~26 s. `?fresh=1`: 200 in 25.94 s, `fresh:true`. Re-verified after rebase (suite + ruff above) plus a scratch smoke test of the rebased code (daemon restarted, tick snapshot event id 93, zero `snapshot_error` rows, 3 cached reads at ~0.001 s). Deploying now (standing approval); **DEPLOYED ~17:49 UTC, daemon pid 1681967, healthy; live proof OBTAINED: GET `/v1/snapshot` 200 in 0.0018 s first try (`fresh:false`, tick 120408, age 22.1 s) once the tick cache populated — two earlier attempts right after resume timed out at 30 s because no tick had completed yet and the route fell through to the fresh-collect path by design.** Findings queued: (1) paused loop leaves the game running (candidate — tick 5's `_unpause_at_tick_end` unpaused the game and the paused loop never re-paused it; the scratch fort ran unpaused ~40 min, ~30+ game days); (2) POST `/v1/control/quicksave` has the same timeout shape on a different route (candidate — handler holds `rpc_lock` for the whole poll, so a 10 s client times out; callers need 180 s+ or an async acknowledgement); (3) scratch DF crashed once mid-proof (16:51–16:52, silent, no core dump, no OOM evidence — DF 0.47.05 does this; unrelated, the cache kept answering through the crash, stale-but-labelled, as designed). Finding 4 (live daemon pid file contains `530581655549`, not the daemon's PID 1655549 — likely stale/corrupt) **checked at this deploy and resolved: the string was a misread — two pid files catted together; on disk they hold `53058` (Nov 27) and `42509` (Dec 3), both stale, harmless** |
| `3c11731` (track `092e1ce`, branch `track/glm-tier1-tier2-rebased-3`; original GLM branch `36587d2`, reconcile-1 `497046b`) | **GLM Tier 1 and 2 — MERGED, closing the finish-line item.** Tier 1: dig gates move off `designate_dig` onto the route (`routes_actions.py`, `_dig_gate`): surface/cavern boxes refused at the gate, smuggled values stripped, valid down-stair carves. Tier 2: `stop()` join (graceful stops), diary write bounded (120s production timeout, `_STORE_LOCK` serialises concurrent `_store_entry`), poller freshness (`_section_collected_at`, `freshness()` on `/v1/status`), `postcondition._JOB_SPECS` pinned against `actions.JOB_SPECS`. **Events.py attribution is NOT GLM's**: the single `events.py` conflict on current main was resolved in favour of the merged `d10f437` events-cancels fix (`checkout --ours`, verified byte-identical to main) — GLM's `_normalize_job_key` / `_cancel_job_phrase` / `_cancelled_job_names` / `_diff_jobs` rework is dropped, not hybridised; only GLM's freshness hunks survive in `events.py` (+47/−0). One forced deviation outside `events.py`: GLM's `test_cancel_names_reaction_job_by_display_name` asserted the prefix rule ("Brew Drink" matches BREW_DRINK_FROM_PLANT); the merged rule is equality and the game prints the full live name ("Brew drink from plant", verified live 2026-12-05), so the fixture was reworked to the full live name (`092e1ce`, +7/−3 in `tests/test_events.py`). Composition verified by read: `daemon.py` carries GLM changes + death-cause `f94c031` marker + `cancel_names` import (no local helper duplicates); `diary.py` carries the GLM diary bound + diary-wound per-dwarf validation; `cancel_names.py` present from `8397982`; `d569d81` shape-based verify and `6e8bc3a` compose (ancestors / test-only). Diff 18 files +1411/−54. | Gate (coordinator, merged tree `20f1a67`, identical to the tested test-merge): suite **6716 passed, 2 skipped, 13 deselected, 1498 subtests**; ruff clean; catalog compact 43,212/43,300, headroom 88, omitted []. Reconcile-2 scratch proof (Udibendok, :103 / RPC 5004 / HTTP 8768, loop-paused daemon pid 1630297): cancel attribution PASS — rebased `DiffDetector` on the barrel/bed race gave `CustomReaction {queued 2, completed 0, cancelled 1, vanished 1}` (bed cancelled by its own cancel, barrel vanished with no cancel naming it; old batch-wide rule would have cancelled both; GatherPlants ×3, CleanPatient, DiagnosePatient also stayed vanished despite cancels in the batch); scratch daemon + freshness PASS — `/v1/status` returned the freshness block with real ages (age_s 17.5, all seven sections, `stocks: fresh`). Proof evidence in the worktree at `scratch/rebase-reconcile-2/` (PROOF-SUMMARY.md, proof.json, cancel-proof.py). Earlier scratch proof on the original branch (`4973f46`) and reconcile-1 (`497046b`, suite 6677) stands: dig gate PROVED, stop() join PROVED (5 graceful stops, rc=0), tick RPC lock exercised (two full planner ticks, 91s/8 decisions, 177s/11 decisions, no deadlock), cancel attribution PROVED both sides live, diary bound PROVED (unit + live, 95.0s < 120s — landed as a GAP marker, same caveat class as the original proof; no narrative entry observed live). Deploying now (standing approval); **DEPLOYED ~17:30 UTC, daemon pid 1655549, fresh decisions 1877–1878 at 17:33:29 UTC on the new code**; live proof owed after deploy: dig gate refusing a live surface/cavern dig, stop() join on a live stop, diary bound on a slow live write, cancel attribution at the next real live cancel. GLM stays rejected as a live decider (latency); decider/diary-writer models and the live FreeInference key untouched. Findings: run 1's frozen tick (game paused through the claim wait with no re-pause observed) is unexplained at the fort level — run 2 with the re-unpause guard never saw a re-pause, possibly a one-off post-load pause-state flake of the known `set_paused` class; the 2.8 GB scratch DF dir stays untracked in the worktree under `scratch/rebase-reconcile-2/df/` (not pushed, not deleted) |
| `2654068` (track `9c7295b`) | Daemon-startup-zombie-stale-pid (GLM proof finding 7): a daemon that fails to start leaves a zombie process plus a stale `daemon.pid`, and `dfh start` then refuses. Failure mode pinned (pre-fix repro, old code): two realistic crash sites, same mechanism — Mode A (no display → ValueError) and Mode B (DF down → TransportError): the crashed daemon child became a zombie `[python] <defunct>` (state `Z`), parented to the still-waiting `dfh start` (up to the 600 s health wait). `os.kill(pid, 0)` succeeds for zombies, so a second `dfh start` refused ("already running", rc 1), `dfh status` reported `running:true` with `health:null`, `dfh stop` SIGTERMed the zombie and was still waiting at 20 s (would burn its 180 s wait), and after the first start exited the pid file still held the dead pid. Port-bound mode, worse: `dfh start` false-reported "healthy" (rc 0) because the health check was answered by the *other* daemon on the port; the child then died at bind (`[Errno 98] Address already in use`) after the parent had exited, leaving a stale pid file nothing removed. Fix (startup/teardown only, `scripts/dfh.py`): `_pid_alive` — live = `kill(pid,0)` succeeds AND `/proc/<pid>/stat` state ≠ `Z`; `_pid_is_dfh_daemon` additionally requires the cmdline to name `dfh.py` + the `daemon` subcommand (pid-reuse guard); unreadable `/proc` degrades to kill-only (conservative). `_read_pid`: dead/zombie/wrong-process/unparseable pid is stale — file removed best-effort, `None` returned; `start`/`stop`/`status` never trust the file over the live process. `_wait_healthy(..., proc=None)`: child exit ends the wait at once (`poll()` reaps the zombie); `_cmd_start` then removes its own pid file and reports "daemon exited during startup (exit code N)". A still-alive child at timeout keeps the old 600 s message and its pid file. `_cmd_stop` on stale pid: "no daemon running (stale pid file removed)", exit 1, never success; wait loop uses `_pid_alive` so a zombie counts as stopped. `_port_has_live_daemon` preflight in `_cmd_start`: refuse before spawning when the port already answers `/v1/health` as a dfh daemon (health is unauthenticated by design; `daemon: dfh/phase4` shape check ignores non-daemon servers); also stops a duplicate start against the systemd-run live daemon, which has no pid file | Offline: full suite 6666 passed on the track tree; `tests/test_dfh.py` 38 passed (13 new tests in `TestStalePid`: dead/zombie/wrong-process/unparseable pid, fail-fast child exit, stale stop/status, zombie stop, both preflight cases). Existing `_cmd_start` tests now stub `_http_get` — the suite runs on Mikey's machine where :8766 answers health. Scratch (state dirs `~/.config/df-agent-harness-zombie-proof{,2}`, HTTP 8771, RPC 5002, :102, scratch DF copy of m2-embark, region5-00243-12-18 loaded, loop paused, diary off): failed start (DF down) rc 1 in **2 s** (was up to 600 s), "exit code 1", no pid file, 0 zombies; status `running:false` rc 1; stop "no daemon running" rc 1; second start proceeds with no manual cleanup. Success leg on the same state dir: rc 0 in **17 s**, healthy, pid 1611846 live, status health `ok:true`, `loop_paused:true`; second start correctly refuses ("already running", rc 1). Port-bound leg: refused in **0 s**, rc 1, clear message, nothing spawned, first daemon undisturbed; after stopping the first daemon the retry start succeeded (rc 0, 17 s, healthy, pid 1616109). The pre-fix stale pid file was self-cleaned by `dfh status` via `_read_pid`. Scripts+tests only — no daemon restart (standing exception); live daemon still on the tree-trunk code, pid 1626118. No live proof owed after merge (startup-only path, per brief). Findings: `dfh status`'s `health` field still reflects whatever answers on the configured port, even from another state dir's daemon (SD2 status showed `health.ok:true` from the SD1 daemon while correctly reporting `running:false`) — pre-existing display quirk of shared ports, out of scope. Scratch leftovers on Mikey's machine (not deleted — deletions need his say-so): DF tree `/home/mikey/scratch-daemon-startup-zombie/df` (2.7 GB) plus logs/load scripts, and the two `~/.config/df-agent-harness-zombie-proof*` state dirs |
| `3b08468` (track `361e7a8`; proof evidence stays on the branch at `68117c2`, NOT merged) | Horizontal surface dig vanishing (GLM proof finding): the "surface stone outcrop" at (3,95,50) is a **tree trunk** (tiletype `TreeTrunkPillar`, material `TREE`, shape `WALL`). `column.lua` classified any solid tile by material with a `stone` fallback, so the trunk read as `"stone"` and the gate passed a dig. The game drops a dig designation on a tree-trunk tile within ~1 tick of unpausing and queues an unclaimed **FellTree (chop) job** instead — no Dig job, no cancel announcement. Reproduced 7 times across 5 tiles ((3,95,50), (15,95,50), (18,58,50) 2×2 block, (5,101,50), (20,95,50)); paused control holds the designation 60+ s (tick frozen 9098). Fresh-tile run E3: 0 FellTree jobs before, exactly one new FellTree job (id 13870, unclaimed) after designating. Controls carve fine: down-stairs (7,87,50), (2,76,50); up-stair (7,87,49); underground horizontal dig (8,87,49) soil→floor, carved by t+9.7 s. Each futile designation leaves a permanent stale FellTree job (they never leave `world.jobs`). Fix: `lua/column.lua` TREE material → class `"tree"` (before the `stone` fallback); `column.py` profile says `"tree trunk z51..z50"`; `digging.py` `check_dig_site` refuses any mode on a `"tree"` tile, after the building check and **before** hazards / §7.2 / §7.3 — non-tree tiles reach those exactly as before; §7.2 not weakened; a tree tile no longer counts as an open/standable neighbour. `catalog.py`: model-facing constraint on `designate_dig` ("Surface 'stone outcrops' may be tree trunks: a dig on one vanishes and the game queues a chop job, never a Dig job. Chop it, or dig stone underground."); `docs/ACTIONS.md` records the finding. 9 new tests (5 digging, 4 column). **Compact catalog cap re-measured 43200 → 43300** (smelt-ore precedent: teaching the model needs is not trimmed to a nub; the track's own prose was tightened first, the `dig_to_completion` line dropped as redundant; the old 43200 comment was also stale — it claimed ~789 headroom — and is replaced). Live pin 37500 untouched. Coordinator decision: only the fix commit (`361e7a8`) merged; the proof commit (`68117c2`, 23 files under `scratch/horiz-dig/`) stays on the branch, per the GLM proof-branch precedent — main stays clean of one-off proof artifacts | Scratch proof (post-fix, real fort, `verify-fix.py`, re-run after the rebase — all checks passed): (1) Column (3,95) live: z50=`tree`, z51=`tree`, z49=`stone`, ground=50. (2) Gate refuses `dig` on (3,95,50) with the tree reason (names FellTree); designations 0 before, 0 after. (3) `dig_to_completion` refuses: "dig site refused: tile (x3, y95, z50) is a tree trunk, not stone — …"; 0 designations. (4) Controls pass: down-stair gate on fresh floor (10,87,50); underground dig gate on (8,87,49). (5) Live catalog carries the tree warning (37257 chars, omitted []). Deployed; live proof owed: next live surface dig of that shape refused with the named reason, or the guidance surfacing in a live snapshot. Follow-up (coordinator decision, queued): the route's `dig` action still calls `act(designate_dig)` with no `_dig_gate` in main (GLM Tier 1/2 merge held), so a model calling the direct route can still designate a tree dig — the planner path (`dig_to_completion` → `check_dig_box`) is the gate this fix covers; after the GLM merge, verify the direct route also refuses tree digs |
| `d10f437` (track `8397982`) | events-cancels-same-heuristic: `events.py` `_cancels_in`/`_diff_jobs` had the same batch-wide timing-only heuristic the brew-cancel track fixed in `_run_single_task` — any cancel report in a batch relabelled every uncorroborated vanishing in that batch as cancelled. Fix the same way (job-name match, reusing the `daemon.py` helpers, no duplicated name-matching logic): new shared leaf module `cancel_names.py` (+126, helpers moved verbatim out of `daemon.py` — circular import, since `daemon.py` imports `events.py`); `daemon.py` −58 (imports the helpers); `events.py` `_cancels_in` → `_new_cancels` (the batch's cancel texts) and `_diff_jobs` counts a job `cancelled` only when a batch cancel names it, else `vanished`. No time comparison in the events path (deliberate — `status.lua` precedes `reports.lua`, so a real same-batch cancel can sit after the state's `year_tick`); batch scope from `_seen_reports` (year-keyed) plus name-only attribution makes the year-boundary trap impossible; segment equality, not substring (`Brew drink from plant growth` ≠ brew cancel); malformed reports fall back to substring; a job with no usable name can never count cancelled | Offline repro: on old code (stash) 6 of the new tests fail; on new code all pass. Targeted `TestDiffDetectorJobAccounting or TestJobCancelNames`: 28 passed, 11 subtests passed. Scratch proof (real fort, region5 Udibendok, tick 23349 → 25192): a year-244 cancel naming the bed (`Minkot Seshrakust, manager cancels Make wooden bed: Needs plant logs.`) produced `CustomReaction {queued 2, completed 0, cancelled 1, vanished 1}` — bed cancelled, barrel vanished silently. Old heuristic would have cancelled both. The scratch daemon's own feed independently shows the bed's `job_cancelled` at tick 25192. Deployed; live proof owed: next live batch with an unrelated cancel must attribute it to the job it names only. Open finding (not a disproof): the daemon cumulative row is not fully reconciled — the scratch daemon (same fixed code) ends at `CustomReaction (queued 3, completed 2, cancelled 1, vanished 0)` vs the direct detector's cancelled 1 / vanished 1 on the same transition. The cancelled 1 is provably the bed; the barrel's outcome is absent from the daemon's feed entirely. Most plausible cause is the id-based `_event_counted_ids` memory — the watcher log holds a `JOB_COMPLETED` for the reused id 13529 (`PlantSeeds`, an earlier job), which can swallow the later barrel's vanishing before the cancels branch runs. Pre-existing corroboration-path interaction, outside this track's scope. Stale-replay theory ruled out: `_COMPLETED_MAX_AGE = 20` polls ages those out in ~2–3 min |
| `b87b245` (track `4507fc0`) | Diary wound-count validation (GLM proof finding 2): two defects, both in `diary.py`. (1) The validator counted the fort total; the model wrote per-dwarf counts. `wound_total` = sum of distinct wound ids over all living citizens' latest samples, while the model wrote about individual dwarves ("carrying two old wounds") — a true statement about that dwarf, rejected against the fort total. Live S2 journal: 347 diary_errors, **144 of them bare "N wounds"** (claimed 1/2/3 recurring against totals of 5–46; claimed 11 vs totals 24–27 = attempted sums). (2) The prompt never showed `wound_total`: the Counts section said "Wounded: 3 of 6" while the validator demanded the total (8) — a number the model could only guess by summing scattered per-dwarf lines while told "do not recount", so retries could not converge and Udibendok GAPped 2/2 days. Fix: the Wounded Counts line now reads `Wounded: 3 of 6 (8 wounds in total) — …`, and a bare wound-instance number in a sentence naming exactly one feed dwarf is checked against **that dwarf's own wound count** (still strict — a wrong per-dwarf count raises a per-dwarf message naming the dwarf and the true count). Totality words (`in all`, `between them`, `counted`, …) force the fort-total check; a sentence naming two dwarves, or a dwarf with no wound count in the feed, falls back to the existing fort-total check unchanged. Idle unchanged deliberately: its count IS in the prompt, so the model can verify and retry-converge (336-12-10 GAPped on "19 idle" then wrote on retry); the 57 live idle errors are genuine overgeneralizations (claimed = total population, feed 1–3 less) — not the same bug | New tests `TestPerDwarfWoundCounts` (named-dwarf accept, wrong per-dwarf count still rejected, fort-total claims incl. named+totality, two-dwarf sentence fallback) + prompt assertion for `(6 wounds in total)`. Scratch proof (real Udibendok store, real feed builder, real DeepSeek writer, real validator; scratch state dir `~/.config/df-agent-harness-scratch-diary-wound`, source DBs read-only snapshots): both GAP days now write narrative entries — **244-01-17** (feed 3 wounded of 6, wound_total 8 — the exact GAP numbers) and **244-01-18** (3 of 6, wound_total 7), including the previously rejected per-dwarf statements ("carrying two old wounds", "four wounds", "two wounds"). Scratch diary has 0 GAP markers; no new diary_error rows (the 2 in the scratch journal are the inherited glm-proof ones). No scratch DF or daemon was started (the bug is entirely feed→prompt→validator; the proof replays the real fort's real store through the real writer). Deployed; live proof owed: next live diary day with wounded dwarves should write (no count GAP marker), and the wound-class diary_error rate should fall; the 336-12-11-style "claims 2 wounds but the feed says 46" should stop. Follow-ups: the dwarf-form class ("claims 2 wounded but the feed says 9 of 22 are", 12 live errors) was investigated as track d13ee23f and **CLOSED — premise refuted, no code built** (see Known gaps): the "newly wounded today" reading does not hold on the only two dates where it can be checked (337-03-09 claimed 1 vs feed 7, 337-03-21 claimed 2 vs feed 10 — newly-wounded-today is 0 on both); the claims match dwarves first recorded wounded YESTERDAY (date-attribution failure, not a missing count). Do NOT queue a "newly wounded today" feed count. Open questions queued instead: why the model counts yesterday's first-recorded arrivals as today's, and whether the bare-count validator should require a date or names. Pronoun-only per-dwarf wound statements ("he carried two wounds", no name) still fall back to the fort-total check, with the per-dwarf error message guiding the retry |
| `6e8bc3a` (track `bce7923`) | Live-test-dig-to-completion-stale: decision (a) — the test was wrong, the §7.2 gate is right. `test_dig_to_completion` called `dig_to_completion` with no entrance flag, and the §7.2 gate fails closed on any surface dig with no planned entrance known. Fix is the planner's own LP-1 pattern: the test now derives the planned entrance from the real areas (`derive_dig_site`, the daemon's path) and digs AT it, passing `entrance=(x, y)` with `surface_z`; its own `verify_dig` call passes the before-shapes captured pre-dig, so the d569d81 shape-based verify proves a carve, not a vanished designation. It skips (never falsely passes) when drink ≤ 8 or the entrance is already dug — it proves the first dig, so it needs a freshly restored clean base. No production code changed; the §7.2 gate was not weakened. Same staleness, same file, fixed in the same diff: `test_fort_centre_down_stair_is_ok` now passes `entrance=(97, 97)` (the tile IS the entrance); `test_aquifer_column_single_stair_is_not_a_hazard` passes `allow_new_entrance=True` to isolate the hazard verdict (read-only, nothing designated); `test_act_dig_shape_check_live` finds its floor tile at runtime instead of assuming (97, 97, 175) is undug (the completion test now digs it); `_find_floor_site` restored as a module helper | Live, scratch only (region2 clean base, :96 / RPC 5003, DF 1518841): full file `pytest tests/test_digging_live.py -v` → **7 passed**, including `test_dig_to_completion`. The first run (pre-fix siblings) recorded the same `"no planned entrance is known"` refusal on the two sibling tests. No scratch daemon was ever started (direct RPC only). Test-only change — no daemon restart (standing exception). Merged-tree suite (main checkout, authoritative): **6641 passed, 13 deselected, 1481 subtests** — note the 2 previously-skipped tests now pass from the main checkout (worktree runs skip the anchor test without saves-clean); 0 failures |
| `f94c031` (track `6cb0f98`) | Death-cause misattribution: Cog Kêshshakkilrud (unit 14183, tick 135839226) carried cause 'unknown cause — last report: Bëmbul Libashuzol, Hunter has been found dead.' — the Store attached the most recent death report to Cog's row; Bëmbul (unit 10358) died 63 ticks earlier of `died of wounds (3 wounds in the last sample)`, while Cog's own last sample (tick 135838024: thirst 5910, hunger 6587, sleepiness 45308, wounds [], sane) has no evidence at all. Only 1 of 4053 live death rows carries "last report". Root cause: `store.diagnose_death`'s fallback scanned the fort-global announcements for any "died"/"dead" line and attached it as the cause. Fix (code, not a rewrite of live rows): the reports fallback is removed entirely instead of name-gating it — announcements carry no unit id, DF names repeat, and a matching line would still only restate "unknown cause". `diagnose_death` drops the `reports` parameter (and `_record_recent_deaths` / `record_missing_deaths` drop theirs; `_report_text` deleted), so no future caller can reintroduce a cross-unit cause. A death with no own evidence now gets the plain `unknown cause — no need at threshold, no wounds in the last sample`. All four consumers (planner rule 2d, diary day-events feed, `/v1/memory/why`, death briefing) read `store.deaths()` cause, so the corrected text flows through with no changes there; the legacy "last report" planner fixture stays deliberately, since Cog's live row still exists and must stay non-actionable | Offline: new `TestDiagnoseDeath` cases pin the exact live rows (Cog's sample → plain unknown, exact string, no "Bëmbul"/"last report"; Bëmbul's → `died of wounds (3 wounds…)`); new daemon-level test replays both deaths 63 ticks apart through the real sweep. The 2026-12-02 dict-announcement no-raise property survives at the snapshot level. Scratch (own :102 / RPC 5002 / HTTP 8772, worktree code, rule decider, loop-paused at start): region5 Udibendok loaded (243-12-18, 6 citizens, drink 18); daemon healthy, df_reachable; loop resumed, 10 planner ticks, game to year 244 tick 16813, no `death_record_error`. The two-deaths shape did NOT arise on scratch (no death at all; closest was Minkot thirst 18415, who then drank). Deployed; live proof owed: next live death with no own evidence must carry the plain unknown cause. Cog's live row is NOT rewritten — that needs the coordinator's separate re-diagnosis decision with a dry-run |
| `8e0d999` (track `c3b4304`) | Liaison tick check reads `status.tick`, but the section carries `year_tick` in this collect shape — the check reads None (or the wrong tick). The buggy read lives only in 6 untracked track loaders (gitignored `scratch/`), so the committable fix is the shared form in `dialogs.py`: `_read_status_tick()` — absolute tick from a paused status-only collect via `clock.absolute_tick_from_status` (LP-14: absolute ticks everywhere the timeline is ordered, so a year boundary reads as +1, never a wrap to 0 — not a bare `year_tick` rename); `clear_liaison_meeting()` — the loaders' exact sequence (unpause, 5 rounds of `advance(max_rounds=5, prev_tick=prev)`, 2 s settle, tick-movement check, re-pause), returning `(ok, tick, round_log)` with tick absolute. No liaison behavior change: same route, same thresholds, `advance` failures still propagate. No `status.tick` read exists in the repo's planner/daemon (daemon already uses `absolute_tick_from_state`; `spectator.py:232` reads the `state_summary` shape, which legitimately carries `"tick"` = year_tick — verified, untouched) | Offline: 5 new tests — repro (year_tick shape with `status.tick` None yields the right tick), malformed-collect-is-None, movement, frozen clock, year-boundary. Mutation check: restoring the old `.get("tick")` read makes the repro test fail (1 failed, 4 passed); with the fix all 5 pass. Scratch (own display :112, RPC 5022): two S2-backup loads (239-01-08, 239-07-01) — helper returned `ok=True` in 2 rounds each, ticks advancing (96373547→96373752; 96566631→96566835), focus `dwarfmode/Default`, game re-paused. Honest limit: no liaison meeting presented on either load, so the meeting-resolution leg itself is *not* live-proven by this track — it's unchanged pre-existing code (proven live 2026-11-27). Deployed; live proof owed: next live liaison meeting where the tick check reads correctly |
| `4973f46` (proof branch, no production code) | GLM Tier 1/2 scratch proof (branch `track/glm-tier1-tier2-scratch-proof`, verified GLM @ `36587d2`, base `e520670`, fort region5-00243-12-18 Udibendok, RPC 5020, :93, daemon 8776, decider rule). Per-item verdicts: (1) **Dig gate — PROVED** (valid down-stair carved floor→passage identically on GLM and base; surface box refused at the route gate on GLM while base has no gate on that path — GLM closes a real hole; cavern box refused; smuggled values stripped, base crashes with a transport TypeError). (2) **`stop()` join — PROVED** (5 graceful stops, all rc=0). (3) **Diary write bounded — PROVED, with a caveat** (production timeout 120.0s asserted; slow writer raises TimeoutError at the instance bound; 8 concurrent `_store_entry` calls, no clobbering; live diary write 100.0s < 120s bound — but both live writes failed the diary's own wound-count validation and landed as GAP markers; no narrative entry observed live). (4) **Cheap checks — PARTIALLY PROVED** (GET `/v1/snapshot` read-only proved, but the endpoint failed client-side on 2 of 4 attempts with no server error logged; `/v1/status` freshness proved; cancel attribution **NOT PROVEN live** — no job was ever cancelled in any scratch run, offline tests only). Full evidence: `scratch/glm-proof/PROOF-SUMMARY.md` on the proof branch | Proof only — no production code changed, no deploy. **Superseded: the GLM branch is now MERGED as `3c11731`** (reconcile-2 branch `track/glm-tier1-tier2-rebased-3` @ `092e1ce`); the proof verdicts above stand as the scratch evidence for the merge |
| `d37de22` (track `eeab000`, rebased from `f5149cb`) | **PlantSeeds completion FOUND — the missing state is named (REA, docs-only).** PlantSeeds completion is the branch at `0xdb673f` in the unit job-processing mega-function (0xd9c870–0xdbxxxx), reached from the job_type dispatch at `0xdadc11` (`cmp $0x5d,%ax; je 0xdb673f`), gated by `job+0x24` (completion timer) == 0. For each job_item_ref in `job->items` (+0x68/+0x70) it: (1) scans the plot's `contained_items` (building+0x140) for the seed and flips that entry's use_mode to PERM (2); (2) sets the seed's pos to the job pos and sets `in_building`; (3) calls item vfunc slot 78 (no-op for seeds); (4) rolls planting skill 22 via `mt_trandom` and stores it in the seed's `planting_skill` (+0xb8, vfunc slot 71 = `0xce62b0`). It does **not** create a `df.plant` and does **not** call `building::addItem` — it assumes the seed is already registered in `contained_items` as TEMP and only flips it to PERM. The completion needs: (a) a non-empty `job->items` vector holding a linked job_item_ref for the seed — if empty it exits immediately (`0xdb6750`, `js 0xdafdc5`) having done nothing, job removed silently; and (b) the seed already present in the plot's `contained_items` (TEMP) for the PERM flip — without it the seed never enters the germinate loop (advances seed germinate +1 per 100 ticks, makes the food item at growdur 300). The hunt proves the completion's item-processing never ran on seed 3794: its pos-set is unconditional per job item, and the seed ended at the building center (83,86,49), not the job tile (82,85,49). Seed 3853 surviving 38,000+ ticks without germinating proves it was never in `contained_items`. No harness-side input is wrong by any observable measure (the harness only writes `plant_id[season]`), so still no harness fix to write. **Correction:** the farm path **never** uses `df.plant` (vegst) — it grows seed items into food items; the earlier draft's "growth section iterates a world vector of plant-like objects" was wrong; the germinate loop iterates plot `contained_items` of SEED items. The hunt's direct-vegst test proves only the wild-shrub mechanic, not the farm path | Docs-only, no live proof owed. What remains unknown (do not over-claim): H1 (job->items empty at completion) vs H2 (job removed before reaching the dispatch) is NOT distinguished by static analysis — needs a live trace of one job's items vector + plot `contained_items` from claim to vanish. Also unpinned: identity of the three seed-count vectors (world+0x14528/+0x14b28/+0x14120) and the mega-function's start address. Watch item: an MCP Ghidra session is still running (started 14:33 PT; only `00-open.json` in `scratch/rea/mcp/` so far); a successor should read `scratch/rea/mcp/*.json` when it lands and fold in anything that corrects or confirms the doc. Do NOT start a replacement session while it is alive. Route (a) (UI crop-set struct diff) remains open but needs Mikey's keystroke-rule decision |
| `4dfdfe1` (track `17ce456`, rebased from `f6fc2bf`) | FLAG 2 from the screen-preset-durable-home track: `_clear_other_regions` only removed `region*` names, so dated fort-save dirs survived into gen copies and broke nav the same way the missing-preset bug did (Run 1 nav failure: copy inherited 27 fort-save dirs from the live dir, so "Continue Playing" was first on the title screen). New helper `_is_world_dir()` treats the world file as ground truth: a save dir is removed when its name starts with `region` (as before) **or** it holds `world.sav`/`world.dat`. Catches `gen2-region7-*` preserved saves copied back into `data/save` (verified live: the live DF's save dir holds ~70 of them, each with a real `world.sav`; the `m2-embark` source copy carries 4) and a fort-bearing `current/` (`current/world.sav`); an empty `current` and unknown dirs with no world file are still left alone. Safety: a symlink in the delete set raises `SystemExit` instead of being followed (no symlinks exist in any `data/save` tree, checked), and a post-cleanup re-scan raises if any fort-bearing dir survives. The kept `region{region}` is never touched. No preset logic, screen-method, HANDOVER, or README changes | Scratch-proved, both callers (:96 / RPC 5011, copy of `m2-embark/df` carrying real `gen2-*` fort saves): old-vs-new demo on a planted fixture (old function extracted verbatim from HEAD): old leaves `current` + 3×`gen2-*` + `other-world`; new leaves only `region6` + `notes`. `screen_seeds` caller (`--control --region 9`, seed 20261127): fix cleared all inherited dirs incl. all 4 `gen2-*`; world generated (`region9/world.dat`, fresh); nav `{'ok': True, 'screen': 'viewscreen_choose_start_sitest'}` **first try**; matches **56**, CONTROL **valid=True**. `generate_scenario` caller (`--diagnose --reuse-world`, after re-planting 4×`gen2-*`): cleared all 4, reused `region9/world.dat`, nav first try, **all 7 diagnose verdicts PASS**. No daemon restart — scripts+tests only, no live-daemon code change (standing exception) |
| `17cce5a` (track `4ce441f`) | `task:brew` cancellation misattribution: `_run_single_task` failed a task on the FIRST cancel report after `start_tick`, whatever it named. Now a cancellation only fails the task when it names the task's own job: `jobs.lua` emits a live `name` per job (`dfhack.job.getName` — verified live: brew = `"Brew drink from plant"`, bed = `"Make wooden bed"`; the daemon comment's `"Brew Drink"` example was wrong and is corrected in code + test). The scan matches the cancel's `cancels <Name>:` segment against the queued jobs' display names (live first, derived from reaction code / `wait_job` type as fallback), with segment equality (brew vs brew_fruit-growth is a non-match). Unrelated cancels land in `evidence.ignored_cancels` and never enter the failure memory. Reports now order by **(year, time)**, not time alone — found live: time wraps at the year boundary, so a year-243 cancel passed a year-244 task's filter. Cook/smelt/weapon branches untouched (already scoped) | Scratch-proved: BEFORE (base code) `task:brew` count=2 -> **ok:false**, "the brew job was cancelled: Minkot Seshrakust, manager cancels Drink: Too depressed" — a year-243 go-drink cancel blamed on the brew after a year-boundary wrap, while drink rose 30->62 (brews completed). AFTER (fixed code): same setup -> **ok:true**, "brew x2 completed on building #12", with **both** unrelated cancels (bed + barrel, "Needs plant logs") in `evidence.ignored_cancels`, drink 62->71. Same-job control (fixed code): `task:make_barrel` -> **ok:false**, "the make_barrel job was cancelled: … cancels Make wooden barrel: Needs plant logs" — its own job's cancel still fails the task. Deployed; live proof owed: next live task failure carrying its job-specific fix (audit #2 shape) |
| `d569d81` (track `77996ae`) | `verify_dig` false-positive for down-stair on an existing stair tile: a tile already reading `passage` with zero designations verified complete with no carve, masking a cancelled job as a completed dig. Fix is **shape-based, not the brief's prescribed column-class design** — live probing proved the prescribed design would break the stairwell extension (the column class cannot tell `STAIR_UP` from `STAIR_DOWN`, both read `passage`, and the extension's shape flip lags the job disappearing by up to ~10 s unpaused, so `before=passage` would report a G3 cancel for every legitimate extension). `verify_dig` gains optional `before` mapping tiles to tiletype shapes (`EXPECTED_DIG_SHAPE` table); a tile already in its post-dig shape fails (`already STAIR_DOWN before the dig — no carve observed`); for stair modes the tile must also read a post-dig shape *now* (a cancelled extension leaves `STAIR_UP`, which reads `passage`). `dig_to_completion` captures before-shapes in one batch `tile_shapes` probe and passes them to all six `verify_dig` calls; the claim watch grants a **flip grace** (job-gone + designation-gone + not-yet-flipped stair keeps polling instead of declaring cancel), and the G3 cancel verdict moves to the timeout path when the tile never flips. Channel post-dig shape is `RAMP_TOP` (observed live); the class check stays the guard for channel | Scratch-proved: BEFORE (base `57a6ea0`) bare `verify_dig` on the already-dug stair `(97,97,175)` (class `passage`, 0 designations) -> `complete=True`, "dug (designation gone, terrain changed)" — false positive reproduced. Extension ok in 1.5 s with shape still `STAIR_UP` (premature completion). AFTER (`77996ae`): `verify_dig` with captured before-shapes -> `complete=False`, "(x97, y97, z175) already STAIR_DOWN before the dig — no carve observed". `dig_to_completion` on the already-dug tile fails honestly (game refuses the DownStair designation on a `STAIR_DOWN` tile). Extension under new code (regression leg): up-stair at z172 -> `STAIR_UP`, DownStair extension -> ok=True in 2.6 s, shape `STAIR_UPDOWN` after — no regression. Legit (new code): fresh floor tile -> `dig_to_completion` down-stair ok=1, job `CarveDownwardStaircase`, bare verify complete. Up-stair covered by the extension leg (job 94, new code). Deployed; live proof owed: next live down-stair verification on S2 |
| `4eef0d1` (track `5d824eb`) | Noble appointment targets insane dwarves too (from the craft-toggle finding): planner §3 Nobles now picks the first **sane** working citizen as manager; when the first pick is insane the reason names the skip; when no sane candidate exists it emits a `log` decision (same priority/title/goal_key) and no `ui:appoint_noble` at all. `ui.appoint_noble` fails fast on an insane target **before** sending `'n'` (0 keys, screen never opened) — the backstop for model-proposed appointments. All four failure exits after the chooser is confirmed open (initial selection-read failure, in-loop selection-read failure, 3-stall, never-selected) now dismiss the chooser via `ensure_map_view` and name the outcome in the reason. Closed-loop navigation, VG-57 focus probes, and seat replacement via `'r'` unchanged for sane candidates. The `_is_insane` rule is the same LP-21 mood 5/6/7 / Melancholy/Raving/Berserk check, fail-open on missing/malformed mood. `units.lua` and `worst_need_focus` untouched, as briefed | Scratch-proved: BEFORE (unfixed base) `appoint_noble(manager, 13521)` -> ok=0, "Udib Kinrigòth never selected in the chooser (21 advances)", 27 keys sent, focus left on `layer_noblelist/Appoint` (STUCK=True) — exact reproduction of the brief. AFTER, direct call: same call -> ok=0, "Udib Kinrigòth is Melancholy — insane dwarves never appear in the appoint chooser; refusing to open it", 0 keys, focus stays `dwarfmode/Default`. AFTER, planner path: `decide(manager=False)` on the real collected state -> `ui:appoint_noble` unit 13523 Cog Melbilatöl, reason names Udib (Melancholy) skipped; call ok=1, probe shows Cog seated as manager, focus Default. (A repeat run also exercised the replace-via-`'r'` path on the now-occupied seat: ok=1, "replaced previous holder", Cog still sole holder.) AFTER, daemon loop (scratch daemon, loop resumed): journal decision 4 `ui:appoint_noble` ok=1 with the skip-naming reason; loop kept running (22 decisions, ticks 336334 -> 339342, dig/build actions after the appointment); in-game probe confirms Cog Melbilatöl (13523) seated as manager, focus `dwarfmode/Default`. Deployed; live proof owed: next live noble appointment on S2 landing on a sane dwarf (or failing fast with the named reason, no stuck screen) |
| `b35d83f` (track `8902f79`) | Rotten plants no longer count as brewable: `stocks.lua` `brewable_stacks` now counts only unrotten + unforbidden brewable PLANT items; rotten -> new `brewable_rotten_stacks`, forbidden -> new `brewable_forbidden_stacks`, both emitted. Classification matches the brew-guard probe (`it.flags.rotten` first, then `it.flags.forbid` — an item can be both; it reads as rotten). `add_mat` skips rotten/forbidden PLANT items from by_material units (PLANT-only; food_units and all other totals untouched), so stacks and units cover the same population and can never contradict. Assembler Stocks head renders `unusable brewable stacks: 6 rotten — gather fresh plants` when either key > 0; old collects render nothing. `materials.py` docstrings only. `brews_held` / `check_job` / task:brew fail-fast / planner untouched — they all read the corrected numbers through the same keys | Scratch-proved: BEFORE (main src) ground truth `brewable=6 unrotten=0 rotten=6 forbidden=0`, all plump helmet; old collect `brewable_stacks=6`, by_material PLANT units=15. AFTER (worktree src): `brewable_stacks=0`, `brewable_rotten_stacks=6`, `brewable_forbidden_stacks=0`, by_material PLANT rows=[]. Model-facing snapshot (tick 391673): `brewable plants 0 stacks (0 plants; 1 stack = 1 brew), unusable brewable stacks: 6 rotten — gather fresh plants, 0 more brews possible (fort-wide)`; suggested action is gather-first, both brew rows `have 0`. Fail-fast: `POST /v1/tasks/brew` count=1 -> `ok:false`, "cannot brew: material shortage — need 1 brewable plant stack, have 0 — gather plants first…". Positive control: spawned 1 fresh plump-helmet stack (3 units) via DFHack `createitem` -> collect read `brewable_stacks=1`, units=3; `POST /v1/tasks/brew` -> `ok:true`, "brew x1 completed on building #12", job 13482, 55.6s; drink 18->33 (+15), empty barrels 13->12. Deployed; live proof owed: next live brew cancellation (or lack of one) on the corrected picture; live snapshot should now read 0 brewable while rotten stock sits there |
| `b67fcc8` (track `7b35a28`) | Screen-method rebaseline: the false "250y predicts full-history" claim is removed from `scripts/screen_seeds.py`; the screen is a **dead-seed filter only** (0 at true 250y still means dead — no counter-evidence, no 0-count seed has ever been verification-genned — but a high 250y count does NOT predict a high full-history count). The control is reframed as a **determinism smoke check** (option (b), judged): `CONTROL_EXPECTED_MATCHES = 56`, `validate_control` checks exact equality (0 is now the *failing* value — it is what the MEDIUM ISLAND fallback measured). New `scenarios/screening/calibration-250y-vs-full.json` records the 250y-vs-full pairs for every verified seed. ACCEPT_BAR still 5; 28-70 untouched. Measured: control 20261127 = 56 (5x independently, regions 6 and 7), S1 20261128 = 44, S2 110276 = 4, S3 310031 = 9, S5 510277 = 55 (all fresh 250y gens, gamelog-confirmed preset); full-history: S1 42, S2 6, S3 9, S4 30, S5 55, S6 37 — true 250y tracks full history closely for all six verified seeds except the control (56 -> 0), the one false positive the verification gens exist to catch | Scripts + tests + calibration data only — no live-daemon code changed, so no daemon restart (same call as the docs-only farm merge). Live-proof N/A (screening tooling, not live-loop code) |
| `c4dea55` (track `0185543`) | Farm root-cause hunt — the job completes, the plant is never created (docs-only, `docs/FARMING.md` +43/-3). Autopsy on region5-00239-01-08, plot #5, spring: 13 PlantSeeds jobs (1104-1112, 1338/1339, 1389/1390), all with correct `job_items` (SEEDS, mat 422/172), all vanished silently — zero "cancels Plant Seeds" announcements — and zero plants: none in any poll, none on the whole z=49 level, no plump PLANT items anywhere, no HarvestPlants job. Job 1104 traced end to end: Melbil fetched seed 3794, stood on the tile ~33 s, job vanished, seed left on the job tile held by the plot (`in_building`, `BUILDING_HOLDER 5`), no plant. Discriminator: a `df.plant` created directly on a plot tile via Lua ((84,85,49), material 172, gc 0, is_shrub false) persists and grows (gc 0 -> 1819 -> 3426), wild-shrub control advancing at the same rate — the tile, the plot, and the game's plant processing all accept plants. The failure is in the game's PlantSeeds job-completion step. No harness-side input is wrong by any observable measure (job, seed, crop index 172, plot struct, tile state), so no harness fix is available until one of the two remaining routes names the missing state: (a) UI crop-set struct diff — needs Mikey's keystroke-rule decision (AGENTS.md bars UI keystrokes for game actions); (b) REA on PlantSeeds completion code. Secondary: seeds vanish irregularly afterwards (9 of 11 tracked seeds gone by tick 94274); dwarves-eating-seeds suggested but unproven (vermin is the live alternative); the earlier growdur-timing reading (~30,000 ticks) is withdrawn — seed 3853 survived past 38,000 ticks | Docs-only merge: no live daemon restart (no code changed; a restart would cost ticks for zero effect). Live proof owed: a plant actually growing on S2, or the farm task failing honestly for the newly-named cause — the cause is now named ("PlantSeeds job completes without creating a plant — game-side, see FARMING.md"); the farm-plant-guard already fails the task honestly and should cite it |
| `cac4292` (track `be03cc8`) | Craft-relief toggle skips insane dwarves: the exact break was a sanity mismatch — the citizen list is built by `units.lua` with `dfhack.units.isCitizen(u, true)` (sanity-ignoring, so insane Udib is in it and the pre-check passes him), while `act_labor.lua` loops with bare `dfhack.units.isCitizen(u)` (sane-only) and finds no match: `error = 'no such citizen'`. Fix is selection-side: `_is_insane` (mood 5/6/7 or Melancholy/Raving/Berserk; missing/malformed reads sane — fail open) + `worst_need_focus(..., skip_insane=False)` (default unchanged) + `_neediest_without_labor` skips insane + `craft_step`'s toggle branch falls back to the neediest sane dwarf lacking the labor, naming why in the reason; nobody sane qualifies → falls through to the queue step. Same skip covers cook_step's COOK/construction toggles and the craft construction toggle. `_craft_futility_observe` and the CRAFT_FUTILE branch of `_cause_still_holds` pass `skip_insane=True`, so an insane neediest's ever-falling focus cannot re-engage the block after every fix. Rejected: `isCitizen(u, true)` in act_labor.lua — would "succeed" while setting a labor flag on a dwarf who can never work (a no-op toggle that also clears the futility block) | Scratch-proved: failure reproduced (direct `labor_toggle(13521, WOOD_CRAFT, True)` -> `_Fail: no such citizen`, no state changed); before/after on the identical collected summary: BASE `craft_step` -> toggle on Udib 13521, FIXED -> toggle on Catten Titthalnil 8709 (focus -127105, sane, lacks WOOD_CRAFT); daemon journal decision 25, tick 336828: "enable WOOD_CRAFT on Catten Titthalnil (craft relief)", `labor_toggle`, **ok=1**; independent units-section read after: Catten 8709 holds WOOD_CRAFT, Udib 13521 does not. Deployed; live proof owed: next live craft-relief toggle on a living neediest dwarf executing ok=1 with the labor verified on the dwarf (Catten's ok=1 at decision 1734 already shows the mechanism works for a sane dwarf) |
| `714f06a` (track `5f29a45`) | Clothing-weave-reachability: new per-z-level `canWalkBetween` thread-reach signal from the loom (`probe_thread_reach.lua` + `thread_reach.py`, up to 4 samples/level, 0.39–0.45s live so every planner tick); bottleneck is reachability-aware (`weaveable` counts reachable thread when known, falls back to the headline only while unknown); snapshot line names the reachable count; planner §4c loom/weave/weaver gates on reachable thread; new §5 stairwell rule (`expansion:stairwell`) extends the entrance stairwell one level per tick via `dig_to_completion` when thread is stranded and garments are needed; daemon probes reach + stairwell before the snapshot; `check_dig_site` up-stair now accepts carving from the stair above | Reproduction (244-03-06 fort, before the fix): `Clothing: cloth 7, thread 2345…` / `Chain: chain clear.` — a lie; WeaveCloth cancelled ("Needs 1 unused thread") and the Lua census showed 2,345 thread all at z=27–43, zero at fort level z=50; `canWalkBetween` loom→thread false on all 28 samples. Supply fix PROVED live on the same fort's 243-12-18 backup (the 244 fort died mid-track — ghosts battering the last citizens, fell to 1 citizen Mafol): stairwell extended z=49 → z=39, breach at 543s (`loom->floor39=true loom->thread39=true loom->thread38=true`), reach probe flipped 0 -> 1,067 reachable units (later 1,093), WeaveCloth completed, cloth 10 -> 12 -> 13, census confirming 12 cloth at z=50. Chain line after: `Clothing: cloth 13, thread 2252, 1093 reachable…` / `Chain: chain clear.` — now true, with weaves completing. Deployed; live proof owed: a weave completing on S2 from reachable thread (or the chain line naming stranded thread on S2) |
| `5a78ec4` (track `8032af7`) | _plants_action mislabel: a present-but-unmarked plant (mark consumed, no fresh job) now returns ok=False, `error_kind="mark_consumed"`, with counts in the reason and capped pos/species lists in `detail["job_evidence"]`; `_summarize_seen` never renders anything as "already gathered/felled". A vanished DEAD shrub (gather only) reads as rot, not a harvest — "harvested" now requires a vanished LIVE plant; trees keep the strict rule. Outcome fires only once settled (nothing newly marked remains marked, or shrubs-only only dead shrubs remain marked), so a dead shrub rotting early in a mixed box cannot cut off a live job still to spawn. "Newly marked" keyed off `act_plants` `changed` positions, with fallback to every plant in the rect | **Coordinator call: merged on offline verification + rarity evidence; live proof explicitly CLOSED as not achievable.** The event is a rare outlier with no known mechanism (1 known instance, dead STRING_BEAN (41,44,65), never recurred in ~258k shrub-seconds across 2 whole-field sweeps + 30 rot trials). Before evidence on record: the parent track's exp2.log has the exact mislabel — ok=True "1 plant(s) already gathered/felled" in 59,429ms. The fix is verified by deterministic tests on the real code path (5 new tests: mark-consumed failure, mark-consumed+rot, settled-when-only-dead-marks, rot-alone keeps waiting, live-vanish still harvested; `_summarize_seen` never claims "already gathered/felled"). Waiting for a live trigger that may never come would leave a known lie in place. A live `mark_consumed` demo needs a new trigger idea — queued as a candidate below |
| `bc6351a` (track `d99d0e7`) | Diary brew-completion feed: day-attribution mismatch — the ledger's end is the last sample at or before the NEXT day's end, while completions are windowed day-exact, so a move the ledger reports for this day can be produced by a completion on the next day. `build_diary_feed` now attaches the next day's events as `feed["events"]["completions_next_day"]` (year-boundary handled); `_check_stock_intervals` counts completions + completions_next_day; the prompt still renders only `events["completions"]`, so the model narrates this day only. Validator NOT weakened — it still demands a real recorded completion moving the stock in that direction | Live case re-read from the live DBs: drink 93 -> 103 on day 124's (336-05-13) ledger; the only brew (CustomReaction job 11645 by Aban Godensat) completed tick 150511 on day 125 — validator demanded a `customreaction` in the day's completions, found none -> diary_error 5532/5533. **90 of 317 live diary_errors are this class** (drink-rose 9, drink-fell 24, food-fell 39, food-rose 18); 301 GAP markers in diary.md. Scratch-proved: day 129 ledger drink 87 -> 105 with the brew completing day 130 — claim PASSES with the fix, REJECTS with the pre-fix feed shape (exact 5532/5533 wording); day 130 passes either way; live-data repro agrees (day 124 passes, day 123 still correctly rejects). Deployed; live proof owed: the stock-interval diary_error rate falling on future days (the fix does NOT rewrite history — the 336-05-12/05-13 GAP markers stay) |
| `4fc5dc9` (track `ad14cfd`) | Daemon task:brew guard in-flight gap: `_run_single_task` task:brew guard counted queued PLANT + queued GROWTH only; now uses `materials.brews_held(state)` (queued AND in flight) passed as `already_queued=` to `check_job` — the same number the planner and the `queue_job` fail-fast already use, no third counting convention. `materials.py` `check_job`/`check_requirements` docstrings corrected (held count, not "world job list" count) | Scratch-proved: ALLOW proven live (Udibendok, job 13529 completed — drink 9->24, stacks 4->3, barrels 13->12); BLOCK not achieved live (fort ran out of brewable plants entirely — last stack 1 rotten plump helmet, farm dead, zero seed stacks) so BLOCK rests on the deterministic replay through the real guard code: 4 new TaskBrewGuardTests, both in-flight tests FAILED pre-fix (guard let the duplicate through) and pass post-fix with `cannot brew: material shortage`, `act` never called. Deployed; live proof owed: next live task:brew call with in-flight brews held, where the guard refuses the duplicate |
| `44200c8` (track `c8c59b5`) | Audit #12 — neediest-based craft-labor toggle + futile-craft backoff: `craft_step` toggles the labor for the material the queue will pick (stone -> STONE_CRAFT, wood -> WOOD_CRAFT) on the NEEDIEST dwarf whenever he lacks it, even with an incumbent holder; `_craft_futility_observe` counts executed-ok needs:craft queues against the neediest dwarf's worst focus and at CRAFT_FUTILE_MAX=3 (4th queue) blocks the queue in the failure memory (cause-gated, not a timer) + `_record_failure` so the Blocked section names it; the toggle step is never blocked (it is the fix path). Docs: PLANNER.md rule 1f, STRESS.md §2.5 | Audit corrected its own premise: the jobs do NOT vanish (live S2 job_accounting: MakeCrafts 244 queued, 236 completed, 5 cancelled, 4 vanished) — the loop was per-dwarf need: Cog made every craft (focus ~+350) while Udib's fell -69,585 -> -130,735 because the old gate only toggled when NOBODY held STONE_CRAFT. Scratch-proved end to end (S2 09-07 backup): WOOD_CRAFT toggle on Udib executed (decision 144), 4 executed queues, block engaged (event 154) and held; after a reload the block re-engaged (event 196), then Udib claimed the 4th craft — focus -135,275 -> +385 (a craft RESETS focus to ~+380) — block cleared on the lift (event 200); Catten next neediest got the toggle (decision 291). Deployed; **LIVE, 2026-12-05 ~12:30 UTC: the toggle LANDED on Catten Titthalnil — decision 1734 rule ok=1 (partial live proof: the mechanism works). It still fails on Udib Kinrigòth — decisions 1713/1715/1719/1724/1731 ok=0 "no such citizen" — and Udib is now DEAD: died of thirst while insane (melancholy; thirst 73558, drinks at 20,000 — would not drink; not a supply failure; lay a slab), the 7th diagnosed thirst/hunger death, 12th dead total (population 22 -> 21). The death line is the NEW re-diagnosed form, surfacing live with the /v1/memory/why/13521 route named. ROOT CAUSE FOUND (see `cac4292` above): sanity mismatch between the citizen list (`isCitizen(u, true)`) and `act_labor.lua` (sane-only `isCitizen(u)`) — fix merged and deployed. Live proof owed: Catten claiming a craft and his focus lifting (or the next live toggle on a living neediest dwarf executing ok=1)** |
| Noble appointment targets insane dwarves too (from craft-toggle-no-citizen finding) | **DONE** — merged as `4eef0d1` (see Implemented) |
| Latent same-class exposure: insane dwarves in other selectors (from craft-toggle-no-citizen finding) | **DONE — merged as `029fa68` (see Implemented).** `stress.rank_candidates` now excludes insane citizens the same way it excludes category 0 (covers rules 1b/1c, §11 labor wants, forge toggle); `slab._first_without_labor` skips insane citizens. Key finding: VG-49's "Raving with category 2" is a synthetic fixture — both live insane dwarves are category 0, so planner exposure is latent; the decisive live proof is the slab selector (→ Logem before, → None after). NOT DEPLOYED — deploy on wake. Follow-ups (`dig_allowed`, `_holders`, `_has_labor` holder counts) running as insane-holder-counts. |
| insane-holder-counts | `insane-holder-counts-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-holder-counts` | MERGED `253ada4` (Phase 2 gate suite 7589, ruff clean). `dig_allowed` + planner `_holders` + `slab._has_labor` skip insane citizens; gate reconciled the 1d2 legs in `c6b6913`. NOT DEPLOYED — deploy on wake. |
| Liaison tick check reads status.tick, which is None in this collect shape (from craft-toggle-no-citizen finding) | **DONE** — merged as `8e0d999` (see Implemented) |
| `61f55a2` (track `91a9595`) | Dig-site tick-1 hole (cold-cache follow-up): `_planner_tick` derives `_dig_site` once before `_record_snapshot` while the cache is cold, so tick 1 after a restart carries the Dig section; the post-snapshot derivation is skipped when warmed (the warm-up IS the tick's derivation, not an extra one). Assembler `_dig` docstring + `__init__` comment note the tick-1 exception, mirroring the gather edit | Scratch-proved on a true daemon restart (region5-00243-12-18): BEFORE tick 1 Dig fail-closed ("no derived dig site — Do not propose a dig"), snapshot #2 Dig "down-stair at (7,87,50)"; AFTER tick 1 Dig "down-stair at (7,87,50) — the derived dig site" on the same game tick (10492). Deployed; live proof owed: tick-1 snapshot after the next daemon restart carries the Dig section (checkable at the deploy restart itself) |
| `ef5dcb6` (track `a1f4413`) | Sterile-shrub gather timeout: dead shrubs are ShrubDead (special=DEAD) and never yield a GatherPlants job — `probe_plants.lua` / `probe_site.lua` report `dead` per plant (read by special, not shape); `_plants_action` refuses an all-dead gather box as a precondition BEFORE marking, naming the species; mixed boxes proceed; timeout message names the dead count; `_site_fix_hint` says pick a different site for dead shrubs (dead branch before live-shrub branches); `_derive_gather_box` skips dead shrubs from all pools, per-level outcome includes `dead=N`; docs/ACTIONS.md documents it | Root cause live-grounded: 665/665 dead shrubs never spawned a job in ~4 min / ~83k ticks; live shrubs spawn one in ~1.3s; species/season hypothesis disproved. Scratch proof (20 checks, ALL PASS): brief's shrub (98,109,65) dead STRING_BEAN, `designate_gather` refuses in 62ms (not 60s) naming the species, shrub left unmarked; live shrub gathers; mixed box spawns exactly 1 job at the live tile; `_derive_gather_box` returns brewable_unmarked=171, exactly matching an independent recount. Deployed; live proof owed: next live all-dead gather refusal (or the model gathering from the corrected box instead of burning a timeout) |
| `fc19146` (track `7e05ff1`) | Cold-cache tick-1 Gather gap: `_planner_tick` derives the gather box once BEFORE `_record_snapshot` while the cache is cold after a restart, so tick 1 carries the Gather line; the post-snapshot derivation is skipped that tick (`_gather_warmed_this_tick`), so the derivation still runs exactly once per tick; a None derivation renders no line, never a guessed box | Scratch-proved on region5 Udibendok across two true restarts: BEFORE tick 1 Gather empty (0 chars, the hole live); AFTER tick 1 carries the box (1220 shrubs, then 1222/1224); restart #2 tick 1 same box, 1226. One derivation per tick (gather_box_diag rows). Rule gathered from the tick-1 box: decision 55 (drink:gather, box = tick-1 box, ok=1); 21 GatherPlants live jobs after. **Live-proved on S2** — evidence chain: exactly one gather_box_diag row with tick=0 after this restart (id 6410, 10:38:11 UTC, box (100, 30, 65, 110, 40, 65), 946 unmarked shrubs) — the warm-up derivation ran once on the first tick; the live snapshot carries the Gather section with that exact box and count; code path verified in the diff. Honest gap: tick 0's snapshot TEXT itself was not captured (tick-0 curl timed out mid-tick; the Store keeps only the latest snapshot per section) |
| `588f54a` (track `82783fd`) | Death re-diagnosis: `death_rediag.rediag_stale_deaths` re-runs the live `diagnose_death` on recorded need-death rows and rewrites only when the fresh cause differs AND names insanity ("while insane"); sane rows unchanged, world-history/combat rows never candidates, history-gone rows HELD; dry-run by default, idempotent; CLI `scripts/rediag_deaths.py --db <world.db> [--apply]` (refuses a nonexistent --db) | Verified on a COPY of the S2 world.db: full-table diff shows exactly 4 lines changed, cause field only — Goden, Mistêm, Avuz, Stukos now "died of thirst while insane"; Kib/Kadol (sane) unchanged; all 3,970 world-history rows untouched; `classify_death` on the 4 new strings → mood (was preventable). **Live-applied by the coordinator 2026-12-05 ~10:29 UTC** — dry-run on the live world.db (6 candidates, 4 rewritten, 2 unchanged, 0 held), `--apply` wrote the 4 rows, verified by direct read, second dry-run 0 rewritten (idempotent); deaths total still 3,978. The 2 new "unknown — no history recorded" rows (units 14742, 14884) are world-history noise, NOT new citizen deaths — population still 20. |
| `14ad01b` (track `03f68f5`) | HELD-brews count: `_brew_affordable` and `_brew_short_on_plants` now count HELD brews (queued + in flight, both reactions) via a shared `_held_brews` helper reading `jobs` + `citizen_list` off the summary — the same `materials.queued_count` / `in_flight_count` the fail-fast and `brews_held` use; missing section reads as 0 held (fail-open) | Deterministic decide() replay on the live shape (6 stacks, 6 brews in flight, 0 queued): old code said affordable 6; new code says affordable 0 / short-on-plants true, and the drink rule gathers instead of queueing a doomed brew. 10 new tests. **Live count proved 2026-12-05 on the real S2-era state 337-07-18** (46 citizens, drink 849, 11 brewable stacks / 29 units, 6 empty barrels, 6 brews held — 5 queued + 1 in flight): fixed `_brew_affordable` = **0**, the pre-fix queued-only arithmetic = **1**, and the live route independently refused `brew x1` with "need 7 in total (1 empty barrel each), have 6". That live state also shows the known claimed-but-not-started double count (5 distinct brews read as 6 held; safe under-ask). **The gather INJECTION is now live-proved** on the real S2-era 336-04-12 state (14 held brews, affordable 0, priority-1 gather executed; see the new row above and `proof/brew-short-live/PROOF.md`). The former “still unproven / owed opportunistically” paragraph is retired. Known imprecision (by design, fail-safe under-ask): a GROWTH (fruit) brew counts as holding a plant stack though it holds a barrel + fruit stack — only matters if fruit brews become common. Follow-ups: daemon task:brew guard (daemon.py:11257) counts queued only, no in-flight brews — same hole one layer down (queued); decision_llm.py live-catalog comment figure 36,772 stale vs measured 37,104 (trivial, fix on a future touch) |
| `758ebf1` (track `cb8012e`) | Audit #13: Stocks head prints one entry — "food N total (edible raw M)" — instead of a bare "food N" beside a separate "edible raw M"; old collect without the key reads "food N total". Token pin re-measured 1098 → 1100 (+2, deliberate wording) | Scratch-proved on a real fort, same tick 390621 before/after via /v1/snapshot: BASE "food 281 … edible raw 266" as two entries; NEW "food 281 total (edible raw 266)" as one. **Live-proved on S2** — live snapshot Stocks line reads "food 290 total (edible raw 93)" at tick 273110, ~10:12 UTC |
| `9d96e97` (track `3f0f8f1`) | Audit #11: ghost attention item names the slab prerequisite chain when no mason's workshop exists — no workshop + stone 0 → "dig stone first, then build a mason's workshop"; no workshop + stone in stock → "build one first (stone in stock)"; ghost briefing carries the 1-stone caveat; unknown workshop/stone falls back to the old text, never a guessed stock | Scratch-proved on a real S1 collected state (11 ghost items, stone 0, no workshop: before, all "engrave and place at the mason's workshop"; after, all name the dig-first chain; zero mason-workshop build retries). Deployed; live proof owed: next live ghost item on S2 naming the dig-first chain (and the model actually digging). Partial live evidence 2026-12-05 ~10:29 UTC: decision 1681 (llm) "Dig deeper for stone so we can build a mason's workshop and make memorial slabs to lay the ghosts to rest" — the model acting on the chain; dig execution still owed |
| `c86b6b5` | Brewable-stock-truth: stacks-led Stocks head, live field count, gather-first brew tail, in-flight brews held | Deployed ~06:25 UTC; fresh decisions 1528/1529 ok=1 on new code — 1528 cites "only 2 more brews are possible" (the new fort-wide language landing). Full S2 proof (model gathering before brewing on the corrected picture) still owed opportunistically |
| `ab9ecb5` | Block-rung-visibility: SURVIVAL block mirrors the eat-suspend rung's full trigger | **Live-proved on S2** — decisions 1520/1521 (tick 160248), model suspended two stuck dwarves' jobs the same tick the block named them |
| `396e4fb` | Thirst-death-diagnosis: suggestion routes to the slab step, gather when cooking is impossible | Deployed; live proof decision 1495 (llm queue_job, ok=1). Mechanism scratch-proved: thirst deaths = insanity, sane dwarves vermin-subsist |
| `ce61569` | Screen-preset-durable-home: SMALL REGION 250Y preset gets a durable home in screen_seeds.py | Deployed; 250y preset piece (1) closed |
| `5bdb0ed` | Scenario-S5-verify: S5 harsh-biome verified | Deployed; S5 verified (seed 510277, 55 matches, two live gens agree) |
| `91bcad1` | Audit #6: `_set_job_suspended` resolves a dwarf NAME to its int id from a fresh units read via `_find_citizen` before the int check and VG-26 re-verification; unknown name fails closed as a precondition naming the `unit_<id>` form, writes nothing | Scratch-proved on a real fort (suspend_job + resume_job by name "Minkot Seshrakust" on job 13483, ok=1, flag verified on re-read; unknown name fails closed). Deployed; live proof owed: next live suspend/resume by name succeeding on S2 |
| `8ad833e` (track `d7910bb`) | Scoring-classify-death: `classify_death` precedence is now combat → mood → preventable → other — an insane thirst/hunger death scores mood (−15) instead of preventable (−40); plain "died of thirst" stays preventable, hostile kill stays combat whatever the mood. Rationale recorded in the code comment and SCORING.md's Lives line | Verified on the six recorded S2 cause strings (0/6 change — all plain thirst/hunger, no insanity marker) and on canonical "while insane" strings (preventable → mood). No stored eval changes (stored evals hold zero deaths). Deployed; future evals with an insane need-death score differently |
| `f10b24f` (track `1037767`) | Audit #5: loop severity also rises +1 per 3 verdicts inside one open episode (`ESCALATION_EVERY = 3`) — an unbroken streak reaches severity 2 at its 4th verdict (repeat streak 6, recurring window-count 6); recurrence escalation untouched; `_handle_loop_verdict` clears the per-(kind, goal) log dedup after acting (severity no longer monotonic across episodes); suggestion text says "kept going without a break" for persistence | Deterministic replay of the live S2 journal stream (170 executed/failed rows): before, drink:brew/BILBERRY/nobles:manager counts 3→14/24 all severity 1; after, severity 2 at count 6 (decisions 2300/3443/2396), rising after. Planner block proven (6 unbroken brews → sev-2 event + drink:brew in backoff; 3-brew streak stays severity 1, unblocked). Threshold grounded: legitimate streaks top out at 3, stuck loops run 14–69. Deployed; live proof owed: next live unbroken loop escalating to a sev-2 block on S2 |
| `dd251ae` (track `3dedae6`) | Audit #7: probe_site names the blocking plant kind — "shrub at / tree at / sapling at" (classified by structure, same as act_plants/probe_plants); `_site_fix_hint` says gather for shrubs, chop for trees (names designate_chop + tile), "pick a different site" for saplings (cannot be gathered or chopped; sapling wins even beside a shrub/tree); planner `_cause_still_holds` fail-closed match covers the new strings plus legacy "plant at" | Scratch-proved on an S2 backup (shrub → GatherPlants job 12078, re-probe free; tree → FellTree job 12083, re-probe free; sapling → hint says move, alt site free). Deployed; live proof owed: next live blocked-site failure carrying the kinded hint and the model clearing it by the named action |
| `fcc9883` (track `48a7264`) | Audit #2-general: `diagnose_failure` takes the queued job (`kwargs["job"]` threaded through `act()`), routes `queue_job` material shortages on the job's own JOB_MATERIALS rows with live stocks — smelt_ore names ore + fuel/charcoal, make_weapon bars + fuel, weave_cloth thread, garments cloth, make_craft stone-or-wood with live stocks; brew/cook/barrel reason-text routing untouched and still first | Deterministic diagnose tests on real fail-fast shapes (smelt/make_weapon/weave/make_craft/make_shoes + gate-check test keeping JOB_MATERIALS in step with JOB_SPECS). Deployed; live proof owed: next live `queue_job` failure for a non-brew/cook job carrying its job-specific fix instead of the wood/stone tail |
| `5e82788` (track `6ef3137`) | Audit #9: `assemble(live=True)` strips forbidden query-route pointers from the live snapshot and inlines the facts instead — death item carries the diagnosed cause only, unit_death briefing points at the death line, wiki-route line dropped when live, Placement no-sites line names the lack, catalog param descriptions and `_alternative_site` failure text point at the snapshot's Placement section, omitted-note live-safe | Scratch-proved (live snapshot 8–9 pointers before → 0 after, both placement modes; driver keeps its pointers; rule ticks on fixed code used Placement-section sites, 0 `model_action_rejected`). Deployed; live proof owed: next live snapshot carrying a death/placement item with no query pointer (opportunistic — check the live snapshot text) |
| `96dcd89` | Farm-plant-guard: farm task fails honestly — plant OBJECT verified before success; F2 stuck-job stall detection + suspend recovery | Scratch-proved (Run A: guard fails honestly in 412.9s, plants_found 0 over 10 jobs; Run B: stall detected + jobs suspended at the 45s script window, farm_stuck_job journaled). Deployed; live proof owed: next live farm task failing honestly (or a plant actually growing) |
| `9adebb7` | Audit #3: promote verified alternative before History/Blocked caps | Scratch-proved (deterministic assembler test on decision 771's exact shape: alternative invisible before, visible in History/short-form/Blocked after; cap intact). Deployed; live proof owed: next live placement failure showing the alternative in History |
| `30da14b` | Display-default: UI display plumbed from daemon config, fail loud without one — no UI action anywhere falls back to :99 | Scratch-proved (appoint_noble landed on scratch :90, fail-loud on missing display). Deployed; live proof owed: next live UI action on :99 after deploy |
| `4c5e49e` | Scenario-S6-verify: S6 held-out verified | **S6 verified** (seed 610279, 37 matches, gen1 + gen2 agree on every compared field); held out of the published set, verification runs only — live proof N/A |
| `813d2d8` | Docs-integrations-cleanup-2: move 8 INTEGRATION docs to docs/integrations/, repoint references | Deployed; docs only — N/A |
| `d2bdba0` | Full-industry-chain: forge a weapon end to end via named MakeWeapon manager order | Scratch-proved (gold short sword end to end). S2 smelt/forged-item proof owed — S2 has no smelter, fuel, or ore |
| `9011e3c` | Cook-task-office: cook task ensures the manager office, fails fast without one | Deployed; cook-path evidence landed (decision 1455 PrepareMeal) |
| `f8329aa` | Noble-replace: appoint_noble replaces occupied seats via 'r' | Deployed; live proof per coordinator log |
| `173644a` | Forge-labor-precondition: planner rule 3 fires a forge build only behind a forge-labor precondition | Deployed; live proof per coordinator log |
| `9dea626` | Eval-acceptance-live-url: point eval + acceptance runs at the live S2 daemon (8766) | Deployed; tooling, no fort behaviour — N/A |
| `f9e5f3b` | M1-driver-live-url: point the driver at the live S2 daemon (8766) | Deployed; tooling — N/A |
| `dc23d95` | Appoint-noble-off-by-one: navigate the noble chooser closed-loop | Deployed; live proof per coordinator log |
| `fff0d63` | Forge-anvil-labor-comment: narrow VG-55 correction to the proven forge labor | Deployed with 3bc0172 (fix-up) |
| `3bc0172` | Forge-anvil-ground-truth: FORGE_ANVIL_STEP proven live; VG-55 labor-gate correction | Scratch-proved (forge step at stage 3, anvil consumed). Weapon spec blocked — scratch fort's only pick-wielding dwarf sat frozen ~2h, no bar to spec from |
| `ac5dc29` | Scratch-daemon-defaults: move scratch default off the live port 8766 | Deployed; safety fix, no fort behaviour — N/A |
| `6280388` | Alloy-bar-token: alloy bar token ground truth | Deployed; live proof per coordinator log |
| `338a68f` | Smelt-ore-manager-ground-truth: smelt ore via material-specific manager orders | Scratch-proved (gold boulders 6→5, charcoal 2→1, gold bars 4→8; 1 boulder + 1 fuel → 4 bars). Catalog cap raised deliberately 41000 → 43200 (live pin 36000 → 37500). S2 live smelt owed |
| `b7ba157` | Stocks-boulder-rows: emit BOULDER and ROUGH rows in by_material; metal chain reads ore_on_hand | Deployed; live proof per coordinator log |
| `b3294fb` | Ore-drop-rate-reconciliation: verify mining boulder rates live; fix 25%-flat wording | Deployed; live proof per coordinator log |
| `c6c77c8` | Fort-centre-landmarks: read the overview, slice, and enriched area descriptions from the live fort centre | Deployed in the 9-merge block (fresh decisions 1219/1220 on new code). Item proof per coordinator log |
| `f3b173d` | Drain-flood-two-box-ordering: pin no-stair two-box dig order flood-first | Deployed in the 9-merge block. Live proof owed: next real S2 flood's drain |
| `7139690` | Survey-summary-distances: measure the survey from the live fort centre; name water by the same evidence as its note | Deployed in the 9-merge block (nearest water 35 and 20 tiles from the live centre) |
| `fdf32e1` | Artifact-dialog-gate: capture-then-dismiss the announcement BOX popup | Deployed in the 9-merge block. Live proof owed: next real S2 artifact announcement |
| `2c8d4ef` | Drain-flood-action: drain_flood as a live-loop action (Design A) | Deployed in the 9-merge block. Live proof owed: next real S2 flood's drain (flood pocket isolation proved via flood_watch 4269) |
| `3656ab7` | No-surface-fort-followups: fort region stands in for the surface | Deployed in the 9-merge block |
| `7c139ee` | R2-20-industries: fire-safe furnace rule, charcoal/ash chain, module + wiring | Deployed in the 9-merge block |
| `053c52d` | Area-label-lottery: deterministic fort-centre anchor + surface fallback | Deployed in the 9-merge block |
| `7f11bba` | Systemd-notifyaccess-template: NotifyAccess=all on both Type=notify DF units | Deployed; infra — N/A |
| `0a85cc3` | R2-16-justice: justice observe + surface + planner preparation | Deployed in the 9-merge block. Live proof owed: next real S2 crime |
| `abba88c` | Flood-lived-block-fix: gate the lived-block clause on tile-level connectivity | Deployed; live proof per coordinator log |
| `75ee352` | CI-green-fix: make wiki-dependent offline tests hermetic via fixture | Deployed; CI green, merge pause lifted — N/A |
| `1ebc7ba` | R2-16-justice-design: INTEGRATION-R2-16.md (design only, no code) | Design only — N/A |
| `52eb653` | Planner-farm-rule-alignment: planner farm rule reads the season plan | Deployed; farm planner half PROVEN (decision 943 FINGER_MILLET). Model-follows-suggestion half still owed |
| `e5a21a2` (branch `track/farm-fix-biome`, rebased as `track/farm-fix-biome-rebased`, **merged `ca19236`**) | **Farm task fallow fix names the biome (2026-12-06).** The `task:farm` failure's generic `fix` never saw the structured biome reason: `_ranked_candidates` returns `(ranked, biome_biomes)` and `compute_season_plan` used it for the `why` and then dropped it. Fix (reason text only, no crop-pick change): every fallow plan entry carries `"biome_biomes"` (same sorted tuple the `why` sentence is built from; `()` when the biome is not the reason) and the daemon builds the biome fix only from that tuple — no string parsing of the `why`; malformed values fail closed to the generic fix, byte-identical for every other fallow. 3 new `TestFarmTaskOffline` tests + entry-key assertions on the 4 existing farm-plan biome tests. | **Live before/after on scratch** (real game, same pristine 337-04-08 fort, plot #3): BEFORE `why` names `(BIOME_MOUNTAIN, BIOME_SWAMP_TEMPERATE_SALTWATER)` with the generic fix; AFTER the same `why` byte-identical and the fix naming the biome and the useful actions; plot #15 non-biome control `why` and `fix` byte-identical across both arms. Honest record: the BEFORE daemon was started with the planner loop running and the fort drifted ~3027 ticks before the AFTER arms — caught, pristine save reloaded, identical starting numbers re-verified. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6941 passed, 2 skipped, 13 deselected, 1519 subtests** (242 s); ruff clean; `proof/farm-fix-biome/` + SELF-REVIEW.md. **Merged `ca19236`, deployed 2026-12-06 ~01:20 PT as part of `dc0aec9` (daemon 2430594, fresh decisions 2335–2337, tick 353611).** |
| `3b9b62d` (branch `track/gather-family-cold-cache`, rebased as `track/gather-family-cold-cache-rebased`, **merged `dc0aec9`**) | **Derive gather box on snapshot fetch while loop paused (2026-12-06).** Diagnosis (pinned): the A/B did NOT predate `fc19146` — both `fc19146` and `ef5dcb6` are ancestors of the A/B code `69657e1`. The A/B arms ran with the loop PAUSED (driver mode) and the warm-up lives inside `_planner_tick`, which returns at once while paused — `_derive_gather_box` NEVER ran in either arm (zero `gather_box_diag` rows, 106 daemon_events each, zero decisions), so the gather family was absent from snap0 AND all 5 tick snapshots. The dead-shrub re-gather (3x) is explained: `task:gather` anchors on shrubs[0] in world order (dead on this fort) and the `ef5dcb6` refusal fired correctly, but its remedy — the snapshot's gather box — was absent. Fix: derive once per snapshot fetch in `routes_observe.py::snapshot` (fresh-collect path, before `assembler.assemble`), only when the loop is paused, under `ctx.rpc_lock` + `paused_read`; failure leaves the cache cold, never a guessed box; never derived when the loop is running. 6 new tests in `tests/test_snapshot_gather_cold_cache.py` with the live-observed box/count as fixtures. | **Live before/after on scratch** (real game, same pristine 337-04-08 fort, true restarts, loop paused): BEFORE no gather line, 0 diag rows, 79.4 s; AFTER `ready: brew, craft, carpenter, weave, gather`, `Gather: gather plants at [181, 159, 65, 191, 169, 65] — 501 unmarked brewable shrubs there`, exactly 1 `gather_box_diag` row, 92.2 s; end-to-end `designate_gather` marked 21 shrubs / spawned 18 jobs and the next fetch re-derived a moved box (31,58,65,41,68,65), 493 unmarked — freshness proven. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6947 passed, 2 skipped, 13 deselected, 1519 subtests** (242 s); ruff clean; `proof/gather-family-cold-cache/` + SELF-REVIEW.md. **Merged `dc0aec9`, deployed 2026-12-06 ~01:20 PT (daemon 2430594, fresh decisions 2335–2337, tick 353611).** Follow-up: dig-site tick-1 fix (`61f55a2`) has the same loop-paused limitation — spawned as the dig-site-loop-paused track. |
| `fe21c7c` (branch `track/affordance-own-labor-gate`, **merged `376f445`**) | **Surface the workshop own-construction-labor gate in the build line (2026-12-06).** New helper `_own_labor_block` mirrors the fail-fast verdict exactly (map `actions.WORKSHOP_CONSTRUCTION_LABORS`, pool `state["units"]["citizens"]` per-tick `labors` lists, insane moods 5/6/7 don't count, missing mood reads as sane, fail open on unmapped kinds / unknown pool / import failure); `_build` filters material-ready kinds through it — a blocked kind leaves the ready list and the detail names kind + labor + the `labor_toggle` unblock; material-blocked kinds still name material first. The gate, the map, the build path, and the catalog are untouched (affordance text only). Token-accountant pin re-measured 1490 → 1569 (+79, deliberate addition, documented per precedent); catalog pins untouched (43570/43600, 37615/37700). 5 new TestBuild tests + new TestOwnLabor class. | **Live before/after on scratch** (real game, same pristine 337-04-08 fort): baseline (holder present) no labor clause; CLOTHESMAKER off Bembul → `clothier blocked (no citizen holds CLOTHESMAKER — enable CLOTHESMAKER on a citizen first (labor_toggle))`; the gate itself unchanged (same `build_workshop clothier` proposal ok=False precondition, 19.3 s, nothing placed); control (holder back on) baseline restored exactly. Forge proved offline only (stone 0 → material-blocked, labor never fires live). Coordinator gate on the test-merge tree (identical to the merged tree — branch tip already on main, no rebase): suite **6958 passed, 2 skipped, 13 deselected, 1519 subtests** (260 s); ruff clean; `proof/affordance-own-labor-gate/` + SELF-REVIEW.md. **Merged `376f445`, deployed 2026-12-06 ~02:00 PT (daemon 2470329, fresh decisions 2386–2388, tick 356789).** Follow-up: rule 1e2 targeting the holder first (merged `42f3889`, deployed 2026-12-06 ~04:00 PT). |
| `b0d7acf` (branch `track/dig-site-loop-paused`, rebased as `track/dig-site-loop-paused-rebased`, **merged `bab0413`**) | **Derive dig site on snapshot fetch while loop paused (2026-12-06).** The `61f55a2` warm-up lives in `_planner_tick`, which returns at once while paused, so `_derive_dig_site` never ran in driver mode. Three layers, each found live: (1) derive in the snapshot route when loop-paused (same pattern as gather); (2) the derivation early-returns None on a cold areas cache, itself warmed only in the tick path — the first fix passed 6/6 offline and still failed live (Areas 0); (3) the start-time warm POISONS the cache — run before any fort loads, `get_areas` caches the empty derivation (0 areas, `surface_z: -1`) as a truthy dict and `_warm_areas` treats any truthy dict as warm forever (proved: `GET /v1/areas` 0 areas in 1.4 s vs `?refresh=true` 29 areas, surface_z 65, in 19 s). Fix (+87 lines, one guarded block after the gather block): loop-paused only, under `rpc_lock` + `paused_read` — `_warm_areas()` → conditional `get_areas(refresh=True)` (empty cached list + fort loaded) → `_derive_dig_site(state)`; any failure leaves the cache cold, never a guessed site. Recorded side effect: the Areas section populates too (0 → 29). 9 new tests in `tests/test_snapshot_dig_site_cold_cache.py`. | **Live before/after on scratch** (real game, same pristine 337-04-08 fort, true restarts): BEFORE `Dig: no derived dig site`, Areas 0, 99 s; AFTER `Dig (deep): down-stair at (92,93) into the stone below the dug room`, Areas 29, 125 s (the refresh scan; no timeout lengthened); the warm-only failure is kept as evidence (`snap_after2.json`). Freshness: `designate_dig` queued CarveDownwardStaircase 13284 at (92,93,64); after the stair was dug (floor → passage) the re-fetch advanced the stage to `up-stair at (92,93)`. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6967 passed, 2 skipped, 13 deselected, 1519 subtests** (257 s); ruff clean; `proof/dig-site-loop-paused/` + SELF-REVIEW.md. **Merged `bab0413`, deployed 2026-12-06 ~02:20 PT (daemon 2489939, fresh decisions 2392–2394, tick 360552).** Follow-up: the poisoned empty-areas cache also affects the tick path's on-demand warms — merged `6fd35b0`, deployed 2026-12-06 ~03:05 PT (daemon 2539207). Known corner: a fort that genuinely has 0 areas would re-scan on every fetch. |
| `981cd75` (branch `track/m1-driver-action-timeout`, rebased as `track/m1-driver-action-timeout-rebased`, **merged `cdb01ed`**) | **Action posts wait out the daemon build backstop (2026-12-06).** Diagnosis (pinned, live): the 120 s client timeout fires on the driver's action POST path (`DaemonClient._req` default, inherited by `do_action`/`run_task`) while the daemon completes a clothier in ~180 s wall (600 s backstop) — the driver gave up while the daemon was still building, logging `action_error: timed out` with no `action` record, the build uncounted in `actions_taken`, and no diary decision, while the game had a built clothier. Fix (driver only): `ACTION_POST_TIMEOUT_S = 660` (600 s daemon build backstop + 60 s / 10% margin) for `do_action`/`run_task` only; `post()` gains a `timeout` param (default 120 unchanged); `set_paused` and all control POSTs keep 120 s so the exit path never hangs on a wedged daemon. A timeout that still fires ends the tick, never the run. 5 new pin tests (`TestActionPostTimeout`); the backstop grounding is pinned (`ACTION_POST_TIMEOUT_S > DEFAULT_BUILD_WALL_BACKSTOP_S`, backstop == 600.0). | **Live before/after on scratch** (real driver + real model, same pristine 337-04-08 fort): BEFORE clothier at (100,96,65) `action_error: timed out` at 120.1 s, daemon kept building (+13,583 ticks), tick-2 snapshot shows `Clothiers bldg_43 (built)`; AFTER clothier at [97,92,65] (model's site choice, recorded honestly) `action` ok=true, #43 built stage 3, 150.8 s wall, `actions_taken` 2. Stuck control (real driver vs stub daemon that never answers action POSTs): `task:brew` timed out at 660.1 s, tick ends, run ends normally (`run_end` max_ticks, exit 0, game PAUSED). Coordinator gate on the test-merge tree (identical to the merged tree): suite **6972 passed, 2 skipped, 13 deselected, 1519 subtests** (262 s); ruff clean; `proof/m1-driver-action-timeout/` + SELF-REVIEW.md. **Merged `cdb01ed`, NO DEPLOY (driver script only — his machine's repo bare-pulled to `cdb01ed`).** Follow-ups: Free Pi intermittently serves `deepseek/deepseek-v4-flash-0731` instead of the requested `deepseek-v4.1-flash-1017` (3 of 4 runs, tick-1 calls burned 8192 tokens, no text) — merged `dfc468d`, deployed 2026-12-06 ~04:22 PT (see Implemented); other workshops unmapped — merged `36f178b`, deployed 2026-12-06 ~07:35 PT (see Implemented). |
| `d25d3bf` (branch `track/poisoned-empty-areas-cache`, rebased as `track/poisoned-empty-areas-cache-rebased`, **merged `6fd35b0`**) | **Heal the poisoned empty-areas cache once a fort is loaded (2026-12-06).** Diagnosis (pinned, live): a daemon started before its fort loads derives 0 areas (`surface_z: -1`) and caches that empty dict; every truthiness check (`_warm_areas`, `get_areas`'s None-check, the three tick-path warms) reads an empty dict as warm, so the poison is served forever and the tick never derives a dig site. The dig-site route fix healed it only on loop-paused snapshot fetches. The live boot order cannot hit it via supervised cold boot (Type=notify + `After=`, live journal zero `0 areas` rows in ~150 starts), but it can fire via manual starts and the VG-10b crash path (`fort_watch.py` restarts the daemon with no `--wait` for df-main ready). Fix: one shared predicate, `spatial.areas_cache_usable` (warm iff areas list non-empty OR stamped `fort_loaded: True`), plus a `fort_loaded` stamp on every fresh derivation from the status focus; `get_areas` re-derives a poisoned cache exactly once when a fort is loaded now, never scans when no fort is loaded; `_warm_areas` skips warming when no fort is loaded (the write path for the poison); `_derive_sites`, `get_placement`, `_derive_dig_site` test usability instead of truthiness. Derivation, dig-site route block, gather block, timeouts and guards untouched. One pre-existing test encoded the buggy contract and was updated (`test_warm_areas_already_warm_is_noop` now uses the legit-empty stamped shape); 16 new tests in `tests/test_poisoned_empty_areas_cache.py`. | **Live before/after on scratch** (one fort, three arms, pristine 337-04-08 fort): BEFORE (base, daemon before fort) 0 areas, `surface_z: -1`, tick snapshot Areas (0) + Dig fail-closed, journal one `0 areas cached at start`, healed only by `?fresh=1` (51.0 s → 29 areas, Dig present); AFTER (fixed, same shape) first `/v1/areas` heals to 29 areas, `surface_z: 65`, `fort_loaded: true`, 13.0 s, tick snapshot Areas (29) + Dig (deep) at (92,93), zero `areas_warmed` rows, second fetch 0.0 s; control (fixed, fort loaded first) 29 areas in 0.0 s, one `29 areas cached at start`. Sites do not discriminate (same 5 workshop sites in all arms — buildings fallback); the AFTER heal happened at the first areas fetch before the resume. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6988 passed, 2 skipped, 13 deselected, 1519 subtests** (258 s); ruff clean; `proof/poisoned-empty-areas-cache/` + SELF-REVIEW.md. **Merged `6fd35b0`, deployed 2026-12-06 ~03:05 PT (daemon 2539207, fresh decisions 2421–2423, tick 372699).** |
| `7f5b8c2` (branch `track/rule-1e2-holder-first`, rebased as `track/rule-1e2-holder-first-rebased`, **merged `42f3889`**) | **Suspend only the own-labor holder for mapped workshop kinds (2026-12-06).** Diagnosis (pinned, live): `construction_boundary_actions` suspended any eligible citizen and let any idle citizen clear its idle gate, ignoring holder scoping even though its own docstring defined "able" for mapped kinds as the own-labor holder. Live finding: on the pristine fort the base rule can essentially never fire — 4 babies, 2 children, and 1 laborless peasant are always idle, so the idle gate never clears. Fix: kind resolution (pending job pos → workshop center → subtype → kind) plus `_is_able` gating the idle check and the suspend branch on holding a mapped labor; one unmapped pending job keeps old behaviour for the whole tick. Resume, VG-35 re-suspension, skip rules, timeouts untouched; `docs/PLANNER.md` 1e2 section corrected to match. 9 new tests in `TestConstructionBoundary` with live-grounded fixtures (Bembul 13525, clothier bldg 43 at (101,97,65), forge at (110,82,65)). | **Live before/after on scratch** (same live states, BASE from `376f445` vs FIXED per poll): clothier 13 polls, BASE silent 13/13, FIXED fired 10/10 — 10 suspends executed live, all ok, Bembul took the construction at tick 125919; craftsdwarf control BASE == FIXED on 8/8 polls, both builds completed. Honest gaps: the clothier did NOT finish within build_workshop's 15000-tick budget (claim took ~6000 ticks from the NW corner) — spawned as the build-workshop-tick-budget track; no live resume executed (the 10 suspended gather jobs completed while suspended, so the prune path applied — resume-all is unit-test-only); the live control never caught a construction pending-unworked. Known corner (coordinator review): `_mapped_labors` unions labors across all pending mapped kinds, so with two mapped kinds pending at once an idle holder of the OTHER kind counts as able and can block the suspend — per-union, not per-kind. Coordinator gate on the test-merge tree (identical to the merged tree): suite **6997 passed, 2 skipped, 13 deselected, 1521 subtests** (243 s); ruff clean; `proof/rule-1e2-holder-first/` + SELF-REVIEW.md. **Merged `42f3889`, deployed 2026-12-06 ~04:00 PT (daemon 2587691, fresh decisions 2456–2465, tick 383002).** DF crash #13 hit mid-deploy — supervisor-recovered, save intact (see Current state). |
| `99399e2` (branch `track/freepi-model-id-flake`, rebased as `track/freepi-model-id-flake-rebased`, **merged `dfc468d`**) | **Detect wrong-model serves, fail fast as model_mismatch (2026-12-06).** Diagnosis (measured, not assumed): Free Pi serves the wrong model provider-side — nothing harness-side selects it. The request path was traced end to end (driver `--model` → `FreePiClient.model` → body `{"model": "deepseek-v4.1-flash-1017"}`), no aliasing or rewrite, and no response header names the served model — only the body `model` field, or the first SSE chunk when streaming. The wrong model spends ~90% of completion tokens on its reasoning trace, so on a ~26k-token driver prompt the trace exhausts the 8192 cap → content null → `model_failure`; on tiny prompts it usually still returns text, so the flake is sometimes a silent wrong-model decision. Rates measured: m1-driver runs 09:10–09:52 UTC 4/8 wrong; probe-1 11:21–11:26 UTC 17/17 wrong (+3× HTTP 429 concurrent); driver runs 11:48–12:00 UTC 9/9 wrong; this track 0/26 correct on the dated id, while the alias `deepseek-v4.1-flash` resolved correctly 7/7. Account state read-only: nordicnode, $0.164/$0.30 left, 2181/4000 credits — no account cause. Fix (requested id unchanged, no provider switch): `freepi.py` gains `ModelMismatchError`, `FREEPI_RESOLVED_IDS` mirror, `normalize_served_model` (strips one `vendor/` prefix), `served_model_acceptable` (exact, either direction of a resolved pair; unknown id accepts only itself; missing `model` field is unverifiable, never a mismatch), `check_served_model`, and `chat_full(..., stream=)` — streaming checks the first SSE chunk and closes at once, non-streaming checks after the retry loop (never retried); `decision_llm.py` Free Pi leg check in `_chat_once` → `ModelCallError("model_mismatch", …)` (FreeInference leg never failed on mismatch); driver streams on the Free Pi route only, every `model_call` record carries `requested_model`, mismatch logs a distinct `model_mismatch` record and re-raises; `scoring.py` classification rule. | **Live proof on scratch** (own ports 8788/5003/:103): run 1, 4 mismatches failing fast at 2.3–4.1 s, 0 tokens (before: 156.6 s / 8192 tokens / no text; after: 3.9 s / 0 tokens / distinct error); run 2, 5/5 mismatches (2.8–10.0 s); run 3 (alias), 2/2 correct streamed calls with real reasoning and 6 actions. Correction to the record: the m1-driver PROOF.md §7 claim is corrected — run 4 tick 1 burned 6862 tokens (not 8192) and DID return text, as did run 3 tick 2 (7732); only run 2 tick 1 and run 3 tick 1 (both exactly 8192) returned no text. Honest gaps: the streamed correct path for the dated id itself is proven only via the alias + unit tests; streamed correct calls report `cached_tokens` 0; a missing `model` field passes through unverified by design. Coordinator decision: flip the Free Pi fallback leg and the driver default to the alias — spawned as the freepi-fallback-alias track. Coordinator gate on the test-merge tree (identical to the merged tree): suite **7025 passed, 2 skipped, 13 deselected, 1521 subtests** (244 s); ruff clean; `proof/freepi-model-id-flake/` + SELF-REVIEW.md. **Merged `dfc468d`, deployed 2026-12-06 ~04:22 PT (daemon 2605419, fresh decisions 2478–2482, tick 383002).** |
| `7ecf418` (branch `track/workshop-construction-labors-map`, rebased as `track/workshop-construction-labors-map-rebased`, **merged `36f178b`**) | **Ground 10 workshop kinds live, 4 VG-55, 2 ungroundable (2026-12-06).** `WORKSHOP_CONSTRUCTION_LABORS` went from 2 kinds to 12 — 10 new live-grounded entries, all proven on the scratch fort (pristine 337-04-08) by phase-A expiry unclaimed + phase-B claim by the enabled citizen + stage 3 build: carpenter CARPENTER (Bembul #13525, +500), kitchen COOK (Kib #13524, +3381), craftsdwarf WOOD_CRAFT (Bembul, +477), loom WEAVER (Kib, +505), bowyer BOWYER (Kib, +501), tanner TANNER (Kib, +1390), leatherworks LEATHER (Kib, +419), jeweler CUT_GEM (Kib, +437), mason MASON (Bembul, +418), mechanic MECHANIC (Kib, +329). VG-55 deliberately unmapped (4): still (Cog #5075), farmers (Iden #685), butcher (Tekkud #12518), ashery (Lòr #8586) — each built to stage 3 by a labor-less dwarf. Ungroundable here (2): dyer (mat NONE with stone and wood), magmaforge (no magma on the fort). Catalog pins re-measured, unchanged: full 43570/43600, live 37615/37700. | **Live proof on scratch** (pristine 337-04-08 fort, `proof/workshop-construction-labors-map/verify.jsonl`): all 16 kind verdicts verified by the coordinator directly from the raw log (10 grounded with the exact claimers, 4 VG-55 labor-less, dyer + magmaforge unmapped). **Gate BLOCKED first, then fixed:** the first test-merge tree failed the suite 33 (11 FAILED + 22 SUBFAILED, all VG-34/rule-1e2 tests) — one root cause: the track mapped craftsdwarf → WOOD_CRAFT, but the VG-34 fixtures' pending building is a craftsdwarf's workshop and their citizens hold CARPENTER/MASON, not WOOD_CRAFT, so under holder-first no suspend fires. Fix `ddb6863` (tests only, no src/): fixture defaults now include WOOD_CRAFT, `_still_workshop` / `_mason_workshop` fixtures added, the "suspends without labor" tests use the still, `test_mason_holder_suspends` re-aimed at mason with a negative half, new `test_idle_non_holder_does_not_block_holder`. One test existed only on main (`test_mapped_plus_unmapped_keeps_old_behaviour`), so the track could not fix it — coordinator gate commit `d1b0229` on the rebased branch swaps its unmapped half from craftsdwarf to the still (assertions unchanged). Re-gate on the test-merge tree (identical to the merged tree): suite **7040 passed, 2 skipped, 13 deselected, 1521 subtests** (243 s); ruff clean; `proof/workshop-construction-labors-map/` + SELF-REVIEW.md. Honest gaps: multi-candidate kinds stop at the first grounding — STONE_CRAFT/BONE_CARVE/GLASSMAKER (craftsdwarf), ENCRUST_GEM (jeweler) untested, so a fort holding only an untested labor will fail-fast a kind the game might allow; the `designate_dig` bad-tile flake (3 occurrences, retry succeeds) is now its own track. **Merged `36f178b`, deployed 2026-12-06 ~07:35 PT (daemon 2752599, fresh decisions 2610–2613, tick 12401).** |
| `1c35cb5` (branch `track/build-workshop-tick-budget`, rebased as `track/build-workshop-tick-budget-rebased`, **merged `35ea786`**) | **Raise build_workshop tick budget 15,000 → 38,000 from the measured distribution (2026-12-06).** Decision: flat raise. Distance-aware is refuted by the data. Wall backstop 600 s and M1 driver timeout 660 s unchanged (38,000 ticks ≈ 490 s wall at the measured live pace of ~77 ticks/s). Measurements (live on scratch, pristine 337-04-08 fort, holder Bembul #13525 — sole CLOTHESMAKER holder, gather-pinned, holder-first suspends live): C-NEAR 10,688 (claim 4,245 / walk 1,427 / build 5,016), C-FAR-NW 17,862 (5,280 / 1,330 / 11,252), C-MID 23,420 (8,705 / 1,179 / 13,536), C-FAR-NE unfinished at cap (>40,000, censored), C-FAR-NE2 (60k cap repeat) 34,405 (7,450 / 1,428 / 25,527), C-SLOWPOLL (90 s poll sleep) 14,945. Mechanism: walk is 1,179–1,497 ticks from any distance (cheb 79–98) — it does not drive the total. Claim varies 4.2–9.7k (assignment sweep). The build phase (5.0–25.5k) dominates: the holder drops the same construction job to Drink/Eat, wanders idle, and re-claims it; each drop costs ~2–8k ticks. C-SLOWPOLL proves dense polling doesn't inflate totals. 38,000 = worst finished build (34,405) + ~10% margin, same shape as the original 15,000 over 13,767. | **Live proof on scratch** (`proof/build-workshop-tick-budget/runs-summary.jsonl`, phase table verified by the coordinator directly from the raw log — the phase sums check out: 4245+1427+5016=10688, 7450+1428+25527=34405): VG-34 guard holds under holder-first (second `build_workshop` while a clothier was pending returned ok=False, `already_under_construction: true`, buildings 34 → 34, no second placement). Forge not measurable on the pristine fort (zero forge-labor holders AND zero accessible boulders — the one boulder sits inside the wagon; needs a dig first, out of scope). After-run (daemon route, fixed code): POST /v1/actions/build clothier → ok=True, #43 stage 3, 199.6 s wall, detail `tick_budget: 38000.0`. Residual tail: 1 run in 7 (C-FAR-NE) never finished inside 40,000 ticks — no flat bound inside the 600 s backstop covers it (PROOF.md §6; VG-34 mitigation: retry waits on the pending build). Honest measurement note: the thread rig's wall pace (~17 ticks/s) made every build thread hit the 600 s wall backstop at ~10k ticks, so the totals are computed from direct-collect polls (tick_place → tick_done), not from the thread's ok flag. Coordinator gate on the test-merge tree (identical to the merged tree): suite **7042 passed, 2 skipped, 13 deselected, 1521 subtests** (267 s); ruff clean; `proof/build-workshop-tick-budget/` + SELF-REVIEW.md. Gate incident: the first suite run was SIGTERM-killed at ~127 s and /tmp was wiped again (VM service restart) — the gate worktree was recreated under ~/workspace/bwtb-gate and the suite re-run clean. **Merged `35ea786`, deployed 2026-12-06 ~07:55 PT (daemon 2770787, fresh decision 2631, tick 11780; DF crash #14 mid-deploy, SIGABRT, supervisor-recovered).** |
| `9e52637` (branch `track/events-journal-parked-poller`, rebased as `track/events-journal-parked-poller-rebased`, **merged `600b955`**) | **Parked-poller events journal: advance-clock sample + drain-start offset binding (2026-12-06).** Diagnosis (measured): the parked poller collects once at daemon start then sleeps 86400 s; the driver never runs a planner tick and the snapshot path never diffs, so nothing journals during a driver run — pre-fix control (base code, --days 2, 2,586 ticks): journal frozen at 43,976 rows, drain offset frozen, watcher log still grew +15 undrained; all rows wall-timed in a 3 s window at daemon start. Worse, the daemon-start poll replayed the copied install's whole watcher history (43,975 stale rows); pilot journal: 31,858 rows in the full year-run tick window [101323, 504523], including `invasion` x2 and `hostile_spawn` x3 from other forts — a year run scored against that journal would hallucinate a first siege. Root cause: an offset is meaningless without the file it belongs to (pilot saved offset 0 against a nonexistent watcher file). Fix (collection/journaling path only): (1) `advance_clock` runs one `poller.poll_once()` after the re-pause, under `rpc_lock`, best-effort — `poll_once` never writes the pause flag, collects only while paused, and the poller's lock IS the daemon lock, so the `c9af8c4` race cannot return (verified in code by the coordinator: RLock, reentrant, same object); (2) drain-start offset binds to the log file (`log_dev`/`log_ino`); a fresh state dir starts at the log's current end, a reused state dir keeps the M7 offset-lost replay, and the accounting seed keys off the same predicate. One test re-pinned (`test_fresh_state_dir_no_offset_seeds_empty` — fresh dirs now seed empty, not unseeded). | **Live before/after on scratch** (same stack shape, fresh state dir, pristine S0 save, Free Pi deepseek-v4.1-flash-1017): BEFORE journal 43,976 rows at daemon start (43,975 stale), 0 rows added during the run; AFTER journal 31 rows at start (0 stale), 163 rows added over 12.6 game days (ticks 101323 -> 116450, journal 31 -> 194), end-to-end captures `new_arrival` tick 102723 (MAGMA_CRAB, SPIDER_CAVE_GIANT), `job_completed` tick 101347, `unit_death` tick 101529, `dwarf_distress` tick 102723, `report` ticks 103829/107154, `job_cancelled` tick 103941, `save` 1; negative control zero non-125 rows, zero duplicate dedup keys (162/162). Honest scope: year-milestone classes (`citizen_new`, `invasion`/`threat`/`hostile_spawn`, `season_change`/`year`) did NOT fire naturally in 12.6 days — same proven code paths, but not proven until a season-length run observes one. Coordinator gate on the test-merge tree (identical to the merged tree): suite **7066 passed, 2 skipped, 13 deselected, 1521 subtests** (248 s); ruff check clean (ruff format flags the three src files — pre-existing on main, not the track's). **Merged `600b955`, deployed 2026-12-06 ~09:15 PT (daemon 2848577, fresh decisions 2777–2780, tick 11780).** Live offset file now bound (`{"offset": 4900805, "log_dev": 57, "log_ino": 24380880}` — offset unchanged at EOF, no replay; old-format unbound offsets are trusted, so the live resume was safe). DF crash #15 hit just before the deploy (09:08:41 PT, SIGABRT via libruby `rb_bug` in DFHack `Job::getName`) — supervisor-recovered, save intact. This closes year-tier prerequisite 3 of 3 in SCOPE.md §5 (events-journal question); remaining before the full run: (1) resume story (now its own track) and (2) save strategy. |
| `9c0911c` (branch `track/rule-1e2-per-kind-able-check`, rebased as `track/rule-1e2-per-kind-able-check-rebased`, **merged `de9718e`**) | **Per-kind able check in construction_boundary_actions (2026-12-06).** Each pending construction job resolves to its own kind; a citizen counts as able for THAT job only (fixes the holder-first corner where `_mapped_labors` unioned labors across kinds). Live before/after on scratch (pristine 337-04-08, sole CLOTHESMAKER Bembul #13525, sole CARPENTER Kib #13524): phase 1 BASE silent vs FIXED exactly one suspend (Bembul's GatherPlants #13549); phase 2 mirror (Kib's #13352); both constructions taken and cleared live. 5 new tests (42 TestConstructionBoundary, 54 subtests); mutation check 4/5 fail on BASE. Honest gaps: resume leg never executed live (unit-test-only); mason not covered live (0 accessible boulders; carpenter used instead). | **Deployed 2026-12-06 ~09:33 PT (daemon 2861279, fresh decisions 2807–2810, tick 11780).** |
| `15f4b12`..`726739b` + `82d0f0a` (direct fix on main, fast-forward, no merge commit) | **Drain offset verified by content hash, not just inode (2026-12-06).** The (dev, ino) binding trusted a stale offset when a replaced watcher log reused the freed inode (CI: `test_replaced_log_file_does_not_resume`, 307 != 0). The offset record now also carries `tail_hash` (SHA-256 of the last 1024 bytes before the offset); a record carrying a hash is verified against the current file before the offset is trusted. Old-format records (no hash, incl. the live daemon's) are trusted as before. 5 new tests; mutation check: the wrong-hash test fails on the pre-fix code. CI on the first push still failed both replacement tests — the tests were wrong (identical-prefix replacement is indistinguishable from the same file by any content check), corrected in `82d0f0a` to use differing content. Live verification on scratch (verify-live.py): A — 31 baseline rows, no replay of the 4.9 MB copied log; B — replaced log, offset reset to 0, exactly the 3 marker rows; C — one append resumes, exactly 1 new row. | **On main, NOT YET LIVE (live daemon is on `de9718e`, pre-fix); goes live with the next deploy (hal-decider-bridge gate).** |
| `385c454` (branch `track/hal-decider-bridge`, rebased as `track/hal-decider-bridge-rebased`, **merged `2bedeaa`**) | **HAL external decider, Shape B async inbox (2026-12-06).** Config `decider: "external"` constructs an `ExternalDecider` (one-slot inbox via POST /v1/decider/decision, Bearer; `base_loop_tick` staleness ≤2 loop ticks; actions through the same `_validate` path; decider label `hal`); empty/stale/invalid fall back to rule with distinct reasons (`no_hal_decision` / `hal_decision_stale` / `hal_decision_invalid`); GET /v1/decider/prompt serves the exact model prompt (byte-identical parity proven on the real fort); daemon restart drops the inbox. The `llm` path is untouched except the config value + `_model_decider` branch; the trial ends by flipping config back to `llm`. Gate fix `8689811`: worker CLI default daemon URL is the Tailscale address (127.0.0.1 returns nothing on the live daemon) + `base_loop_tick` pinned to the prompt's loop_tick. Scratch proof: 8 ticks, 2 HAL ticks / 25% share, 5 hal rows; zero provider traffic (HOME=/tmp/hal-nohome, 0 grep hits); suite 7072 on the branch, 7106 on the rebased tree. | **Deployed 2026-12-06 ~10:40 PT (daemon 2925042, fresh decisions 2891–2894, tick 15570) and CUT OVER ~10:50 PT (daemon 2930482, decider external, diary paused; decider cron `urist-hal-decider` 5 min running). Hal rows: 0 as of 19:07 UTC (first decision dropped by the next deploy's restart; second visit failed on a snapshot timeout — see Current state).** |
| `7d4805f` (branch `track/hal-diary-writer`, rebased as `track/hal-diary-writer-rebased`, **merged `59d29f6`**) | **HAL diary writer — HAL writes the diary, daemon validates (2026-12-06).** Config `diary_writer: "llm" | "external"` (default `"llm"`); the daemon's day-boundary trigger fires only when `diary_enabled and diary_writer == "llm"`, so in external mode the daemon never auto-writes and never auto-GAPs — the second FreeInference consumer is stopped. New routes (gated on external, 409 otherwise): GET /v1/diary/pending, GET /v1/diary/feed?date=, POST /v1/diary/entry (rebuilds the feed, validates with the SAME validator the provider path uses, stores with ledger; thin feed 422 DIARY_FEED_THIN + GAP, failed validation 422 DIARY_ENTRY_REJECTED + GAP), POST /v1/diary/gap. A real entry is never overwritten; a GAP may be replaced by a later real entry. Worker CLI `scripts/hal_diary.py` (pending/feed/post/gap, stdlib only, token from env/state-dir file, never printed); runner brief `docs/HAL_DIARY_WORKER.md` (15-min cadence, one day per visit, oldest first; validator phrasing traps learned live: per-dwarf wound counts in the adjacent carrying form, day-scoped claims out of totality sentences). Provider path untouched; rollback is a config flip. Coordinator gate on the rebased tree (identical to the merged tree): suite **7176 passed, 2 skipped, 13 deselected, 1574 subtests** (259 s); ruff clean; 36 new tests in `tests/test_hal_diary.py`. | **Scratch proof** (pristine 337-04-08, diary_writer external + diary_enabled true to prove the gate alone stops auto-writes): 3 real entries (04-08, 04-09, 04-11), 2 deliberate 422 rejections with GAPs, 1 explicit gap replaced by a real entry, 1 live thin-feed 422 (04-12); diary.html regenerated; zero provider traffic (HOME scrubbed, 0 markers). Honest gaps: 04-10 skipped (writable, still pending); 04-13/04-14 thin but unposted; featured dwarves 0 live (vacuous, covered offline). **Merged `59d29f6`; deploy + cutover BLOCKED 2026-12-06 ~12:12 PT by a system execution-risk notice on the deploy pull output — the pull itself had landed (repo at `68ccb2f`), the restart never ran; daemon still on `b51d0ae`, loop resumed on old code (decisions to 2978, incl. HAL row 2977, tick 16613), decider cron re-enabled. Diary cutover (diary_writer external, diary cron 15 min) pending parent clearance. Also: the deploy's pull check compared the full HEAD hash to the short `68ccb2f` and falsely reported a mismatch — the next deploy must compare full hashes.** |
| `cdc8191` (branch `track/appoint-manager-window`, rebased as `track/appoint-manager-window-rebased`, **merged `59e36b2`**) | **Appoint-manager window: WAYLAND_DISPLAY stole the DF window (2026-12-06).** Root cause (named, isolated live on scratch with five experiments): the systemd user units inherit the KDE Plasma session, so a supervised DF gets `WAYLAND_DISPLAY=wayland-1` and SDL2 (via sdl12-compat) picks the Wayland driver, ignoring DISPLAY — the game never maps an X window on Xvfb (only the 10x10 unmapped bootstrap), `df_window_id()` returns None, every X-keystroke ui action fails (appoint_noble 36/36 on live). Manual launches have no WAYLAND_DISPLAY, so they map — which is why scratch proofs passed and live failed. The 2026-12-02 movie-timing theory is disproven (identical focus timelines on collapsing and mapping launches). Fix: one line in `scripts/reload_fort.py::launch_env()` — `env.setdefault("SDL_VIDEODRIVER", "x11")` (same pattern `generate_scenario.py` already had); `wait_title`/`send_space` docstrings corrected. Flagged follow-up (not fixed): `scripts/embark.py::_launch_df` builds its own DF env without the pin. Coordinator gate on the rebased tree (identical to the merged tree): suite **7178 passed, 2 skipped, 13 deselected, 1574 subtests** (261 s); ruff clean; 2 new tests in `tests/test_reload_fort.py`. | **Scratch proof** (:98, region5, WAYLAND_DISPLAY set): window 4194358 mapped 640x600 with key masks; appoint_noble manager ok=1 (Mafol Romektirist 8172, replaced Minkot 8171, read-back [8172]); manager PrepareMeal order created; meal completed (job_type 115, order left the list); food 281 → 279. **Merged `59e36b2`, DF restarted 12:22 PT; live window 4194358 mapped 640x300 on :99 (SDL_VIDEODRIVER=x11 in the live DF environ) — the fix is live in the window. Live proof still owed: appoint-manager ok=1 on live (no attempt since the restart; rule attempts ~every 10 min), cook/manager-order unblocked, PrepareMeal completion. NOTE: the DF restart stopped the daemon (clean exit 0 at 12:24:56 PT, Restart=on-failure does not restart on clean exit); daemon restarted 12:26:24 PT by parent decision (pid 3078048, code `59e36b2`), first post-restart decisions 2994–2998 at 20:35:19 UTC, tick 22747. The diary-writer code is live in the daemon tree but the diary cutover (config flip + cron) has NOT happened — diary still paused.** |
| `8e1f97a` (branch `track/year-run-save-strategy`, rebased as `track/year-run-save-strategy-rebased`, **merged `7f66853`**) | **Year-run save strategy: periodic quicksave for the 336-day run (2026-12-06).** Driver schedules `--quicksave-every-days` (default 7.0 game days = 8400 ticks, 0 disables mid-run, exit save unaffected), daemon saves via the existing `POST /v1/control/quicksave`, driver verifies on disk + `journal.db` via new `src/dfagent_harness/quicksave_verify.py` — never the status field (the pilot proved it lies). Daemon `status()` gains one read-only field, `"save_dir"`, so the driver never guesses the dir. Verdicts: ok / ok_sav_only / skipped_already_saved / failed / failed_overwrite / unverified. Interval defence (pilot numbers): 7 days ≈ 18 min wall between saves, 1–9% overhead, at most 7 game days lost. Coordinator gate on the rebased tree (identical to the merged tree): suite **7217 passed, 2 skipped, 13 deselected, 1574 subtests** (244 s); ruff clean. | **Scratch proof** (`proof/year-run-save-strategy/PROOF.md`, :111/5011/8797, pristine region2-00125-04-01): 5 periodic `ok` saves (5.0–5.1 s), 2 same-date skips, 3 exit `ok` saves, all verified on disk + journal. Two SIGKILL crash reloads: kill 1 loss 150 ticks (inside the 300-tick proof interval), kill 2 loss 654 ticks — exceeds the proof interval because the tick-5 save skipped on the same-date guard; the interval bounds attempts, not loss, and the 7-day production interval cannot skip (successive saves always on different dates). Live-found fix: a same-date skip burned 180.1 s in the disk poll; `wait_for_save_signal` now ends at once on a terminal journal row — live A/B 180.1 s → 5.0 s. Daemon reconnected on its own after both reloads (no restart); run 5's driver survived kill 1 and kept deciding. Caveats: each quicksave's unpause window advances the fort ~600 ticks; one action wait can jump thousands of ticks past a due point and the run end (exit save covers the end); `resolve_save` on a base name ending in a date returns the live folder, not the newest dated backup — `recover_scratch.py` takes an explicit dated folder for recovery. **Merged `7f66853`, NO DEPLOY (driver script + one read-only daemon status field; the live loop never consumes it, and a daemon restart now would risk the unfixed first-tick deadlock — the field goes live with the next deploy that has a real reason). His machine's repo bare-pulled to `7f66853`.** Stack collision: the brief assigned :110/5010/8796, taken first by hal-diary-writer — this track used :111/5011/8797. Scratch stack left up (DF tick 115305 paused, daemon 8797). |
| `d69aab8` (branch `track/scratch-teardown-reliability`, rebased as `track/scratch-teardown-reliability-rebased`, **merged `d8d21d6`**) | **Scratch-teardown reliability (2026-12-06).** Shared helper `scripts/teardown_scratch.py` (stdlib-only): `record` writes the stack file (refuses live markers at record time), `teardown` verifies every PID by cwd/cmdline/display/ports/cgroup, refuses the WHOLE run and kills nothing if any PID is live, supervised, or not the stack's process, then stops daemon (SIGTERM, grace, SIGKILL), DF (SIGKILL), Xvfb (SIGTERM, SIGKILL), re-verifying identity immediately before each signal, then verifies all PIDs gone and ports/display socket free; `check` is the coordinator merge gate (0 down, 1 still up, 2 bad file, 3 refused — kills nothing). AGENTS.md gains teardown as definition-of-done (record at startup, tear down on success or failure, PROOF.md states the verification) and the merge gate in Push rules. Deviation from the brief (flagged, accepted): daemon grace 180 s, not 40 s — repo evidence is `STOP_WAIT_TIMEOUT_S` 180 s and observed graceful stops 53–130 s; a 40 s grace would SIGKILL a healthy daemon mid-quicksave. Coordinator gate on the rebased tree (identical to the merged tree): suite **7246 passed, 2 skipped, 13 deselected, 1601 subtests** (261 s); ruff clean. | **Live proof** (own stack :112/5013/8798, region5, 6 citizens): `check` exit 1 before, `teardown` exit 0 in 13.78 s (daemon graceful SIGTERM, DF SIGKILL, Xvfb SIGTERM), `check` exit 0 after, ports 5013/8798 free, X112 socket gone. **Refusals, all live-resolved, nothing killed:** live DF 2994885 → exit 3, live daemon 3024653 → exit 3, another track's DF (save-strategy 2971394) → exit 3 on cwd mismatch, fully stale pidfile → exit 0 (already down, by design). Honest gaps: enforcement unproven until the next track records a stack file and tears down with it; `record` is manual; a stale X11 socket makes `check` report still-up; only the three recorded PIDs are covered. **Merged `d8d21d6`, NO DEPLOY (scripts + tests + AGENTS.md only). His machine's repo bare-pulled to `d8d21d6`.** Coordinator note (2026-12-06 ~13:25 PT): the track's own stack `check` now returns exit 1 — all three PIDs are down, but port 5013 is listening again because the frozen-tick-guard track started a stack on it. `check` false-positives on port reuse: when all PIDs are down but a port listens, verify the listener's cwd (`ss -ltnp`) before treating it as still up. Also confirmed: hal-diary-writer's DF 2964653 and daemon 2967153 are both gone (track finished/merged, stack down — nothing to do). |
| `d883103` (branch `track/planner-first-tick-deadlock`, rebased as `track/planner-first-tick-deadlock-rebased`, **merged `97aea38`**) | **Planner first-tick deadlock — starvation, not AB-BA (2026-12-06).** The coordinator's hypothesis was WRONG: thread stacks from the new `GET /v1/debug/threads` (token-auth, no lock, `sys._current_frames`) show NO circular wait — one lock the planner starves on, `Daemon.lock` == server `rpc_lock`, plus `DFHackClient._lock` stretching every holder's turn (observed orders consistent, rpc_lock → client._lock; the planner's unguarded trading reads take client._lock alone). Mechanism: the snapshot route's fresh path takes the unfair RLock for a whole cold collect on every fetch while the cache is empty (warmed only by the tick), so dense fetchers barge ahead of the waiting planner indefinitely (live 2026-12-06: 0 decisions in 9+ min across two restarts; scratch repro2: first decision +120 s under dense fetches vs +50 s uncontended). Fix: (1) `_first_tick_in_flight` flag in `daemon.py`, set/cleared by `_planner_loop` around cache-warming ticks (finally-nested, LP-20 logging intact) — the fresh path 503s `COLLECT_IN_PROGRESS` while it is set; (2) the fresh path takes rpc_lock with a non-blocking try-acquire — busy lock → 503 instead of queueing; `_derive_sites`/`get_placement` degrade to no-sites on contention, stale sites never served; cached path untouched. Rebase conflict (handler.py import: routes_diary vs routes_debug) resolved by hand — both imports kept, alphabetical. Coordinator gate on the rebased tree (identical to the merged tree): suite **7253 passed, 2 skipped, 13 deselected, 1601 subtests** (260 s); ruff clean. Merge gate per AGENTS.md: `teardown_scratch.py check` on the track's stack exit 0 (all three PIDs down). | **Scratch proof** (`proof/planner-first-tick-deadlock/PROOF.md`, :106/5006/8791, region2-00125-04-01, 6 concurrent fetchers): before — cache warm +120 s, first decision +120 s, 250,843 fetches all 200; after — cache warm +45 s / +50 s, first decision +60 s / +105 s, 29,612 flag-path 503s in the first-tick window, 51,944–53,439 try-acquire 503s, 6 fresh 200s in the cold window. Tests: 7 pass on the fix, 4 fail / 3 pass on old code (stash-verified). Honest gaps: the flag lifecycle has NO offline test (proven live instead — 29,612 flag-path 503s); new error code `COLLECT_IN_PROGRESS` (503) on the snapshot route, and `?fresh=1` with a warm cache also fails fast under contention — clients already handle 503; scratch collect ~4 s vs live S2's minutes, so the live improvement should be larger than scratch shows. The scratch DF aborted SIGABRT at "Resetting textures" after fixproof2 (the known map-load double-free, not this track). **Merged `97aea38`, DEPLOYED (daemon code — the live loop's first-tick wedge is the thing this fixes; deploy per the standing procedure, watch the first post-restart tick for fresh decisions).** |
| `0936ae9` (branch `track/frozen-tick-guard`, rebased as `track/frozen-tick-guard-rebased`, **merged (gate)**) | **Frozen-tick guard (2026-12-06).** Run-review item 5 (222 decisions on frozen tick 222241 for 6h36m while `tick_stagnant` only alerted). The watch thread engages the guard alongside the alert at the same >600 s threshold: while engaged the planner tick skips decide+act (no rule/model/HAL decision on the frozen tick) while probe/dialog/collect/unpause keep running, so a stalled screen can still clear; a waiting HAL decision is dropped on engage and again on thaw; the first tick completing on a different game tick disengages (the thaw tick itself still makes 0 decisions, fail-closed). `/v1/health` carries `tick_guard_engaged` / `tick_guard_frozen_tick` / `tick_guard_engaged_seconds`. Never kills DF, never touches the save, never pauses the game. `ExternalDecisionInbox.clear()` is the one new method. Scratch proof (textviewer freeze, :113/5013/8799): baseline 26 decisions, tick +16353 in 240 s; freeze confirmed (focus textviewer, tick 50518188 frozen, pause flag clear); guard engaged 600.4 s after freeze confirm, health engaged with frozen tick 50517160, journal `tick_stagnant_guard` (event 72, dropped 1 waiting HAL decision); **0 decisions while frozen**; thaw by programmatic dismiss, 4 decisions on resume, 0 on the frozen tick, journal `tick_stagnant_guard_resumed` (event 75); thaw-tick 0 decisions with the dialog gate already passed (guard isolation). Recheck 22/22. Honest confound: with `dialog_advance=false` the dialog gate's kill-switch also holds decisions during the freeze — the guard is the backstop; its proof is engagement + inbox drops + thaw-tick 0. The brief's MADE_ARTIFACT freeze was wrong (the box does not freeze the tick under the daemon — the tick-end unpause clears it); the textviewer is the working freeze. Scratch DF aborted 3x at the clean-base migrant wave (known Resetting-textures unpause abort, not guard code — recorded as an open observation). Suite on the rebased tree: **7271 passed, 2 skipped, 13 deselected, 1601 subtests** (263 s); ruff clean. Merge gate: `teardown_scratch.py check` on the track's stack exit 0. | **Merged (gate), DEPLOYED (daemon code — the live loop's frozen-tick decision churn is the thing this fixes; deploy per the standing procedure, watch the first post-restart tick for fresh decisions).** |
| `5d5b5ec` (branch `track/appoint-manager-followup`, rebased as `track/appoint-manager-followup-rebased`, **merged (gate)**) | **Appoint manager follow-up (2026-12-06).** Root cause (systematic, reproduced): the hardcoded nobles-screen order was wrong once the fort has a mayor — pre-mayor the manager is row 4; on S2 (61 citizens) it is row 5 (mayor / captain of the guard / dungeon master push it down), so `appoint_noble` sent 4 Downs, landed on the hammerer row, and appointed Kib Rakustzim hammerer twice (live decisions 2999/3046) while the manager read-back stayed `[]`. Fix: new `probe_noble_screen.lua` (rows in display order + active list cursor, refuses unless on the List screen); `ui.appoint_noble` finds the target row by position code (sheriff → SHERIFF/CAPTAIN_OF_THE_GUARD, expedition_leader → EXPEDITION_LEADER/MAYOR), closed-loop Down/Up navigation with stall detection, verify-before-Return, refusal on missing row/malformed probe; `NOBLES_SCREEN_ORDER` deleted entirely. Cadence: rule 3 factored into `_manager_appoint_decision`; the safety net now also appoints the manager on model ticks (skipped in backoff), and named `ui:` failures record the 180 s backoff like `act()` failures (exception-shaped failures never back off — unknown outcome). Scratch proof (:98/RPC 5001, S2 copy): before — S1/S2/S3 all ok=False read-back [] (candidates became hammerer); after — F1 region5 Mafol manager ok=1 (12.7 s), **F2 S2 copy Kib 13524 manager ok=1 (28.2 s, seat [13524]) — the exact 2999 replay**, F3 Bembul (mayor, 2 offices) manager ok=1 (30.4 s, keeps all 3 offices). Suite on the rebased tree: **7287 passed, 2 skipped, 13 deselected, 1617 subtests** (265 s); ruff clean. Catalog route NOT implemented — HAL still cannot post `ui:appoint_noble` (`_validate` rejects it); the rule + safety-net route fixes the cadence without widening the model's action surface (coordinator sign-off required before anyone implements it). Kib holding hammerer live is harmless (multi-office proven); the next appoint makes him manager + hammerer. **Manager office still open** — `ensure_manager_office` failed at decision 3040, orders #192–194 unvalidated; a manager without an office can't validate orders, so the food crisis won't clear on the appointment alone — separate track `manager-office-ensure` spawned. Merge gate: `teardown_scratch.py check` on the track's stack exit 1 on a socket-reuse false positive — both recorded PIDs down, but X11 socket :98 still present because a NEW Xvfb :98 (pid 3691036, started 14:39:55, cwd /home/mikey, PPID 1) took the display after the appoint teardown (~14:20); verified by `ss -ltnp` + /proc cwd, not the appoint stack. | **Merged (gate), DEPLOYED (daemon code — planner safety net + ui backoff + appoint probe; deploy per the standing procedure, watch the next live appoint attempt land ok=1).** |
| `abb10f6` (branch `track/live-df-crash-cluster`, rebased as `track/live-df-crash-cluster-rebased`, **merged (gate)**) | **Live DF crash cluster — getName SIGABRT, root cause found and fixed (2026-12-06).** Run-review item 1. **21 live SIGABRTs verified with stacks** (20 Dec 6 + #10 Dec 5 19:49), ALL one signature, normalized hash `9cafe43d50bed392`: SIGSEGV inside `std::string::append`, reached from DF's job-name code via `DFHack::Job::getName` in a Lua pcall chain, caught by Ruby's signal handler → `rb_bug` → abort. **This CORRECTS the coordinator's ~29 count** — the gap to ~27/~29 is unreconciled (older cores rotated out of coredumpctl before capture); the durable counter below exists so the count never again depends on core retention. Trigger, two layers: (1) `getName` on a MakeShoes job (CLOTH item, mat -1) is (near-)deterministically fatal — 2/2 single calls killed the DF outright, paused, daemon stopped — while the identical call on a fresh MakeCrafts survived 500x and again in the discriminator; the live loop queues `make_shoes` on most ticks, so the batch collect (the walk right after the tick's actions) catches it — crashes land at tick end, ~1 s after the last journaled decision. (2) `getName` on any other job is rarely fatal (~0.04%/call) — same list walks fine dozens of times, then dies once; no distinguishable state separates fatal from safe, so there is no safe way to call it at all. A second signature, hash `acdd3608191d23be` (2 scratch occurrences): same `std::string::append` / same DF helper offset (+0x929106), but the game's MAIN LOOP thread (viewscreen rendering), no Lua, no DFHack — a mat -1 CLOTH job also kills the game's own rendering shortly after unpausing (test A: dead in <15 s; test B: one shoes job with a specific material, pig-tail 422/173, survived 5 min and completed). Fix, two parts: (1) `jobs.lua` no longer calls `dfhack.job.getName` at all — the name is derived in Lua from the job struct (reaction / type / first job_item's material flag), mirroring `cancel_names` exactly; cancel matching preserved (verified end-to-end with zero `getName` calls: MakeShoes → 'make unknown material shoes', MakeCrafts → 'make unknown material crafts'); the shoes live name is INFERRED from the craft pattern, not directly observed (calling `getName` on it crashes the DF) — if wrong, a shoes cancel reads as 'vanished', never a crash. (2) `queue_job` resolves a specific cloth material for the five garment jobs (`resolve_material.lua` via `dfhack.matinfo.find`, most-stocked cloth); a resolution failure refuses the queue rather than sending mat -1. Craft jobs (BOULDER/WOOD mat -1) take DF's 'unknown material' path and never crashed the viewscreen in ~1 h — watch item, not in the fix. Durable counting: `record_df_crash` / path-normalized `crash_stack_hash` in `scripts/supervisor/run_df.py`, appending to `logs/df-crashes.jsonl` (gitignored); live-verified against real coredumpctl for both signatures. Known degradation (stated): a resolved-material garment job's derived name is type-derived ('make shoes') while its live name carries the material — a garment cancel reads as 'vanished' until the material-qualified live form is observed from a natural cancel. Suite on the rebased tree: **7301 passed, 2 skipped, 13 deselected, 1617 subtests** (266 s); ruff clean. Scratch proof: 6 reproductions, all hash `9cafe43d50bed392`; clean run #1 (part 1 only) 12 ticks / ~1 h, zero getName crashes (ended on the viewscreen crash part 2 addresses); clean run #2 (both fixes) IN FLIGHT at merge — DF 3664465 alive 53+ min, zero cores since 22:33 UTC (live MTBF ~18 min). **Coordinator judgment (deviation from the self-review's ship condition, recorded):** the self-review said ship once the §5 [TO BE FILLED] items (clean-run duration, cancel-attribution check, garment-cancel live form) are completed — they are soak-outcome documentation, still accumulating, and the track is finished. The fix's correctness does not depend on the soak: the call is gone (zero `getName` calls, verified by grep on the rebased tree) and mat -1 garment jobs cannot be created (precondition refusal), so both crash classes are eliminated by construction; the soak measures whether something ELSE crashes. The 24 h zero-live-SIGABRT bar is a post-deploy live soak, not a scratch claim. The soak outcome lands as a PROOF.md follow-up commit. Merge gate: NO stack.json exists for this track (it started before the teardown rule) — investigated by hand: the soak stack is deliberately UP (DF 3664465 on RPC 5012, daemon 3683905 on HTTP 8795), owned by the finished track, no code changes pending; do NOT tear it down until the soak outcome is recorded. | **Merged (gate), DEPLOYED (daemon + Lua + supervisor code — the live loop crashes ~20/day on this exact bug; deploy per the standing procedure, watch the live crash rate: the next DF death's stack hash in `logs/df-crashes.jsonl` decides — `9cafe43d…` means part 1 missed a caller, `acdd3608…` means part 2 missed a mat -1 garment job, any other hash is a new separate issue).** |
| `81335cf` (branch `track/edem-suspend-never-resume`, rebased as `track/edem-suspend-never-resume-rebased`, **merged (gate)**) | **Edëm suspend-never-resume — eat rule stops re-suspending and resumes across restarts (2026-12-06).** Run-review item 6. Live S2: Edëm Ulzesttulon (#947) on PickupEquipment #15471 suspended 11× (all ok=1, frozen tick 11780 / hunger 45840), 0 `resume_job` rows ever, `job_stuck` ×2. Two root causes: (1) the suspend branch never checked the job's suspend flag — the only guard was the in-memory map; (2) the resume depends on that map, which restarts wipe. Fix, three parts: (1) `survival.eat_boundary_actions` skips the suspend when the job's `suspend`/`suspended` flag is already set (a job absent from the jobs list does NOT skip — the action fails its precondition loudly); (2) re-adoption from game state — a fed dwarf NOT in the map whose current job is a suspendable type and suspended gets a `resume_job` (after the VG-34 `other` skip; never for non-suspendable types); (3) `Journal.eat_suspend_history` + `Planner.__init__` + `survival.rebuild_eat_suspended` rebuild `_eat_suspended` from the durable journal at construction (replay oldest→newest; ok==1 suspend sets, ok==1 resume pops; malformed rows skipped; journal failure → {}, never kills startup). Suite on the rebased tree: **7316 passed, 2 skipped, 13 deselected, 1621 subtests** (264 s); ruff clean. Scratch proof (:114/5014/8798): baseline restart re-suspend live (Litast 112 → 126 → 132 across a daemon restart); fixed — fresh suspend decision 239 (Mestthos #374, tick 196921, ok=1), restart tick 1 contains NO re-suspend for Mestthos (map rebuilt from journal). Teardown check exit 0 (stack down). Honest gaps: no persisting-job live resume (suspended gathers VANISH from the jobs list, so nothing to resume — the prune is correct for gathers; no PickupEquipment/haul appeared at hunger ≥30000 in ~3 h; resume logic proven at unit level with live-grounded values, needs a follow-up with a PickupEquipment trigger); Fix 1's live demo needs the frozen-snapshot condition (unit-tested); chain gap (a dwarf takes a NEW long job after the first suspend and keeps working past the eat line — Mestthos hit hunger 44722 chaining gathers; VG-35's construction rule already re-suspends each link, the eat rule doesn't); rebuild + save-restore interaction (after a checkpoint restore the journal's job ids are stale — decision 221 fired a resume on a rewound job id; a flag-set precondition on `resume_job` would close it, out of scope). | **Merged (gate), DEPLOYED (daemon code — `survival.py` + `planner.py`; deploy per the standing procedure, verify fresh decisions after the restart).** |
| `1c8fa47` (branch `track/manager-office-ensure`, rebased as `track/manager-office-ensure-rebased`, **merged (gate)**) | **Manager-office chain — appoint arms the office ensure, orders validate (2026-12-06).** Decision 3040 was a true precondition failure (no manager existed); the real bug was the missing ordering. `Planner._manager_office_pending` (bool, per daemon run, never persisted): a successful `ui:appoint_noble` with position manager arms it (in the `ui:` branch, the single place all manager appoints flow through — rule 3 and safety net alike); the next `tick()` with `manager is True` injects `ensure_manager_office` (`nobles:manager-office`, priority 2, decider rule, safety-net fallback) unless the tick already carries one; a landed ensure clears the arm in `_finish_action` (`effective_ok`, any goal key — the office is the one manager's); a failed ensure leaves the arm set and retries after backoff; `manager is False` clears a stale arm; `manager is None` (unknown) neither clears nor injects. No catalog change, no budget change, no new action. A first-tick arm from the manager verdict alone was tried and reverted (it injected an unasked action into every fresh Planner's first tick — 44 offline tick tests broke); a manager appointed before a restart is covered by `task:cook`'s internal office ensure. Suite on the rebased tree: **7322 passed, 2 skipped, 13 deselected, 1621 subtests** (263 s); ruff clean. Scratch proof (:98/5001, fresh S2 copy 00338-01-19, 61 citizens): baseline 0 PrepareMeal jobs, 176 manager orders ALL untouched (never cooked a manager-order meal); P1 reproduces 3040 exactly (ok=0, "no manager appointed"); P2 safety-net appoints Kib 13524 ok=1, tick B1 deferred by the 1/tick "other" budget, tick B2 office ok=1 (chair #45, Meager Office at [112, 99, 65]); first PrepareMeal job 15583 (Aban, `by_manager: true`) ≤ 89.7 s after the office landed; oldest order #16 worked 7 → 2 (**5 meals cooked**, raw stacks 37 → 34), cook swapping Aban → Catten mid-order. P2b honest non-result: post-office order #193 stayed 2/2 after 647 s — it sits behind 177 older orders worked strictly oldest-first, one meal at a time; not a chain failure. Teardown check exit 0 (stack down). Known gaps: restart gap (arm is per-run; a daemon restart between appoint and office loses it — a journal-based re-arm is a possible follow-up); retry loop on a permanently failing ensure (bounded by 180 s backoff, one failure row per period); no test for manager-replaced re-arm; the office-visit mechanism is unproven (Kib never observed near the office — validation follows the office existing, not a visit); `_meal_in_flight` suppression NOT addressed (out of scope — the queue drains ~1 meal per ~90 s, so the cook rule stays suppressed while the backlog drains). **Live implication:** after this deploy, live #192–194 WILL validate, but they sit behind ~176 older orders (~800 meals) — do NOT expect #192 to move in the first ticks; watch for meals completing at all. | **Merged (gate), DEPLOYED (daemon code — `planner.py`; deploy per the standing procedure, verify fresh decisions after the restart; watch for the office ensure firing after the next manager appoint and for meals completing, not for #192 moving).** |
| `f3c4428` (branch `track/designate-dig-bad-tile-flake`, rebased as `track/designate-dig-bad-tile-flake-rebased`, **merged `b51d0ae`**) | **Narrow retry + already-dug for raced dig designations (2026-12-06).** `check_dig_box` never gates on tile shape — `act_dig.lua` is the first shape gate — so a tile mined between verification and designation (R1) or already dug at call start (R2) is refused as a bad tile. On a shape refusal, `dig_to_completion` re-reads the box and designates only the tiles whose CURRENT shape is allowed for the mode (`ALLOWED_DIG_SHAPES`, the Python mirror of the Lua table, pinned by a drift test), dropping the rest; a fully-dug box returns ok "already dug". Pre-dug tiles are dropped from the before-state the completion watch verifies (both the retry and the dedupe paths), so the watch does not fail the box on a carve this call never made; the 2026-12-05 false-positive guard still stands for the narrowed tiles. One retry only, fail closed. Live proof: E6 6/6, E7 6/6, phase F 2/2 narrow retries live (x=122: 3 designated, 1 dropped; x=123: 2 designated, 2 dropped), phase A post-fix 100/100. | **Deployed 2026-12-06 ~11:05 PT (daemon 2943352, fresh decisions 2918–2922, tick 19384, rule no_hal_decision).** |
| `acc2750` (branch `track/stale-suspend`, rebased as `track/stale-suspend-rebased`, **merged (gate)**) | **Stale suspend — already-gone reclassification (2026-12-06).** Mikey 16:21 PT: HAL `suspend_job` failing ok=0 "stale suspend (VG-26 race)" on jobs already gone (live 3174/3202/3204/3205). Root cause: a suspended gather is cancelled by the game once the dwarf abandons it (vanishes ~1100 ticks / ~12 s after the suspend, measured twice on scratch), and a HAL decision from a minutes-old snapshot still names it; ok=0 poisoned the goal with a 180 s backoff (live 3175). Fix: a suspend whose job was in THIS tick's jobs list at collect but is gone by execution returns ok=1 "already gone" (detail `already_gone`) — purpose achieved — at both the missing-job pre-check and the post-write vanish; the planner does not record it in the eat/construction maps (no resume chasing a ghost); resume never reclassifies. Two further defects found while root-causing, fixed in the same change: (1) the validator's existence checks were dead live — `tick()` passed the summary's flat jobs/buildings lists to `_decide_tick` but `_bad_job_id` / `_building_by_id` expect the section dicts, so a hallucinated id sailed through to `act()`; `tick()` now passes the raw section dicts, so a HAL action with an id not in the collect is rejected at validation (fail fast, no backoff). (2) The worker guard never fired live — it compared `ok is True` (the journal returns JSON `1`) and bare-int ids (a posted action carries the typed `"job_144"`); both sides normalised, and `cmd_post` drops a suspend the last 20 journal rows already show suspended ok=1 with no resume since (fail-open on fetch failure; exit 0 with nothing posted when all drop). (3) The worker CLI misdirected to the live daemon — subparser defaults clobbered `--daemon-url` / `--state-dir`; fixed with `default=SUPPRESS` (+3 regression tests). Suite on the rebased tree: **7348 passed, 2 skipped, 13 deselected, 1629 subtests** (262 s); ruff clean. Scratch proof (:112/5013/8799, clean base): Scenario A action level — baseline re-suspend ok=0 stale, fixed ok=1 already-gone, bogus #999999 still ok=0 on both; Scenario B daemon level natural race — baseline row 100 ok=0 + row 101 backoff (the 3175 shape), fixed evidence-absent row 14 ok=0 (gather finished before the collect — correctly fails closed) + row 15 backoff; Scenario C deterministic — stage ok=1 (#127), race ok=1 already-gone, follow-up ok=1 no backoff, no eat-map entry for #127; worker guard drops the re-post (exit 0, nothing posted). Teardown check exit 0 (stack down). Live incident during proof (contained, in PROOF.md): the CLI bug posted four scratch decisions to the live daemon before the fix — verified read-only in the live journal, exactly one executed row (3279, suspend job 127 ok=0 failed, no game effect, backoff long expired); no rows for jobs 144/266 on live. Open gaps: unit-moved-on stale shape still ok=0; guard window is 20 rows; a HAL decision with ids from a stale worker snapshot can now be rejected at validation (intended). | **Merged (gate), DEPLOYED (daemon code — actions/planner/decision_llm + hal_decider worker; deploy per the standing procedure, verify fresh decisions after the restart; watch the next stale suspend land ok=1 already-gone instead of ok=0 + backoff).** |
| `220bd44` (branch `track/stuck-brew-jobs`, rebased as `track/stuck-brew-jobs-rebased`, **merged (gate)**) | **Stuck brew jobs — queue_wait verdict, probed not_taken, 2-per-brewer brew cap (2026-12-06).** Run-review item: the review's "unreachable (no path)" verdict on stuck brews was WRONG — brews were queue waits (2 brewers, ~1500–2800 ticks/brew, 4–6 deep queues drain ~1/2000 ticks, tail jobs cross the 2400-tick gate; a sibling was in progress at each diagnosis tick, proving reachability; batch 2 rotted while waiting). Layer A (`suspended_job.py`): new `queue_wait` cause — a sibling same type + reaction being worked at the same workshop proves reachability, journals as `job_queue_wait` (never `job_stuck`, not suppressible); `not_taken` is now a PROBED verdict only (job must be in the daemon's `probed` set — probed from every idle holder, no path found); unprobed idle-holder jobs fall through to `unknown` with "pathing was not probed". New `probe_candidates(state)`. Layer B (`daemon.py`): `_stuck_job_reachability` — one `probe_site.lua` call per idle holder per candidate, first success stops; probe failure degrades to "not probed" (unknown), never a false no-path, never a dead tick. Layer C (`planner.py`): `_brew_affordable` caps total held brews at 2 per sane BREWER holder (fail-open without labor info; strict 0 with labor info and no brewer — rule 1b enables BREWER when drink is critical). Suite on the rebased tree: **7387 passed, 2 skipped, 13 deselected, 1629 subtests** (263 s); ruff clean. Scratch proof (:110/5010/8796, backups 338-03-07 + 338-02-15): Pair 1 BEFORE reproduces the bug — 6 brews diagnosed `not_taken` / "most likely unreachable (no path)" at 6624 ticks pending (42 job_stuck rows, 0 queue_wait); AFTER kills the false verdict — the 4 surviving brews read `unknown` / "probed reachable" (0 not_taken rows), same for the GatherPlants flood; probe mechanism still #25 reachable=True, solid tile reachable=False. Cap legs on the real S2 state (drink forced to 2 in memory): base 7 brews (5 at still #25 + 2 at #40) → fix 2. Teardown check exit 0 (stack down). **Honest gap: `queue_wait` itself never fired live (0 rows in all 4 legs)** — the brewable plants are rotten on BOTH backups (Aban cancelled brew 15943 at tick 50735 on 02-15, Ustuth at 91935 on 03-07, "Needs unrotten…"), so no brew can start and no sibling is ever in progress; proven by unit tests (live-grounded fixtures) + daemon tests only. A live `queue_wait` needs a fort with fresh brewable plants — owed as a live proof, not a blocker. **CLOSED 2026-12-07 (track queue-wait-live-proof, merged `6ad9524`, proof-only):** live `job_queue_wait` fired on a VM scratch fort with fresh brewable plants — 3 rows (ids 78–80, tick 129970, jobs 170–172, 4033 ticks, sibling 169 in progress at Still #8 by Mestthos Zassezuk), 0 `job_stuck` in the whole journal (coordinator-verified by independent sqlite3 read). Proof in `proof/queue-wait-live-proof/`. Probe leg daemon check (c) failed 3× on fort state (not code); its substance is proven by the AFTER leg's "probed reachable" journal rows. Walled-off-still construction not attempted. | **Merged (gate), DEPLOYED (daemon code — daemon/planner/suspended_job; deploy per the standing procedure, verify fresh decisions after the restart; watch for queue_wait rows and for brew batches capping at 2 per brewer).** |
| `373173b` (branch `track/planner-map-name-suspend`, rebased as `track/planner-map-name-suspend-rebased`, **merged (gate)**) | **Planner map records name-issued suspend/resume under the resolved unit id (2026-12-06).** A model-issued `suspend_job`/`resume_job` by dwarf NAME succeeded in the action but was never recorded in `_eat_suspended` / `_construction_suspended` — `_finish_action` read only `d.kwargs["unit"]`, a string. Fix (shape (a) from the brief): in `_finish_action`'s map block, take the recording unit from `result.detail["unit"]` when it is a valid int — the id the action resolved from the name and verified (VG-26). One site, both maps (eat unit -> job, construction unit -> SET), both actions (suspend records, resume clears). `effective_ok` / `already_gone` gating untouched; `d.kwargs` not mutated (the journal keeps what the decision said). No rebuild change (rebuild replays rule rows only by design). Suite on the rebased tree: **7394 passed, 2 skipped, 13 deselected, 1629 subtests** (267 s); ruff clean. 7 new tests (5 eat, 2 construction; 4 fail on baseline, 3 guard-rails pass on both). Scratch proof (:118/5018/8802, save region2-00125-04-01): baseline full HAL route reproduces the bug — journal row 66, name-suspend ok=1 with detail unit 1714, `eat_suspended_jobs` stayed 0; fixed direct probe with the real `act()` against the live game — eat map {5412: 332} -> {} on resume, construction {5412: {332}} -> {}, live flags verified True/False, unknown name fails closed; baseline control fails exactly at the map assert. Teardown check exit 0. **Honest gap: the fixed leg is direct, not a daemon-loop HAL round trip** (every picked job finished before its tick's decide, 3 attempts); the construction branch has no live model-issued coverage (unit tests only). The baseline full-route leg proves the validator+inbox path delivers a name decision to `_finish_action` with the resolved detail. | **Merged (gate), DEPLOYED (daemon code — `planner.py`; deploy per the standing procedure, verify fresh decisions after the restart; watch for a name-issued suspend landing in the map, and for the resume rule firing for it once the dwarf is fed).** |
| `88ee03b` (branch `track/edem-rebuild-restore`, rebased as `track/edem-rebuild-restore-rebased`, **merged (gate)**) | **Rebuild + save-restore: a resume must not succeed on a job that was never suspended (2026-12-06).** Live decision 221 (tick 181185): a resume fired through the journal rebuild on a job id from the pre-restore journal — after a save restore rewinds the game, the rebuilt `_eat_suspended` map holds a job that EXISTS in the rewound game but was never suspended there, so the old prune (drop only gone jobs) kept it and the resume returned ok=1 for doing nothing. Fix, two parts: (1) prune (primary, planner-level) — `_prune_suspended_map` (shared eat/construction body) now also drops a record whose job exists but whose suspend flag is clear (neither `suspend` nor `suspended` is True); the flag is the game state, so a present-but-unsuspended job is not ours in this game state, exactly like a gone job; drops are journalled like every other prune drop. (2) action precondition (last line) — `_set_job_suspended` on resume only fails closed as a precondition ("not suspended") BEFORE any helper call when the flag is already clear — no flag is written; a failed resume backs its goal off at most once (the prune drops the stale entry next tick). Composition with stale-suspend (`0cc3139`) untouched: already-gone suspends still write no map entry; a failed resume leaves the map untouched for the prune. `survival.py` docstrings only. 6 new tests (3 `TestSuspendResumeJob` in `test_actions.py`, 3 planner prune tests; 2 fail on baseline), 1 fixture corrected (`test_exact_target_suspend_addresses_the_need` now uses the post-suspend fresh collect — replaying the pre-suspend state models a rewind, where dropping the entry is exactly this fix). Suite on the rebased tree: **7399 passed, 2 skipped, 13 deselected, 1629 subtests** (265 s); ruff clean. Scratch proof (:117/5017/8801, save region2-00125-04-01, same journal + same checkpoint both legs): baseline rewind+restart replays the pre-rewind suspend rows, prune drops only the gone job (#849, event 309), and the phantom fires — decision 174, tick 201138, `resume_job` #470 for Ingish ok=1 (he was fed, on #518, never suspended #470 in the rewound game); direct-call baseline `resume_job` on a live unsuspended job returns ok=true with before/after suspend=false; a second manifestation: the stale Litast→#490 entry suppressed his legitimate suspend at tick 4 until #490 vanished. Fixed rewind+restart on the same frozen journal (decision 168 / event 292): prune drops all three stale entries (events 311 gone, 312 #496 "not suspended", 313 #470 "not suspended"), tick 1 decisions 169–174 contain NO resume_job; direct-call fixed `resume_job` on a live unsuspended job fails closed (ok=false, "not suspended", flag NOT written); normal restart with no restore resumes a genuinely suspended job ok=1 (decision 187, tick 201138, resume #518 for Ingish, via re-adoption). Liaison meeting waited out per the coordinator re-scope (daemon's own topicmeeting dismissal, ~4 min stall, no 'meeting' refusal this run). Teardown check exit 0. **Honest gaps: Ber never suspended in the forward run (deferred 3x by the 2/tick survival cap) — no Ber suspend row; the normal-restart check used the re-adoption route (API suspend, no journal row), not a planner suspend + journal row — the gather-vanishes timing makes the planner route a coin flip; the staged batch was ~148 new jobs (pool 296), not ~400+ — shrub supply on z175/z176 caps at ~319, it sufficed.** | **Merged (gate), DEPLOYED (daemon code — `actions.py` + `planner.py`; deploy per the standing procedure, verify fresh decisions after the restart; watch the first post-deploy DF death's stack hash in `logs/df-crashes.jsonl` — `9cafe43d…` = crash-cluster part 1 missed a caller, `acdd3608…` = part 2 missed a mat -1 garment job, other = new issue).** |
| `8bddf0b` (branch `track/edem-chain-gap`, rebased as `track/edem-chain-gap-rebased`, **merged (gate)**) | **Edem chain gap: the eat rule re-suspends each new long job (2026-12-06).** Live: Mestthos #5412 hit hunger 44722 chaining gathers after one eat-suspend, because the single-record `_eat_suspended` map (unit -> job id) never looked at the dwarf's NEW job; the VG-35 construction rule re-suspends each link with a unit -> SET map, the eat rule did not. Fix: the eat map goes unit -> SET of job ids (VG-35 shape) in `eat_boundary_actions`, `Planner._eat_suspended` (tick normalisation, legacy int -> one-element set), and `rebuild_eat_suspended` (suspends accumulate, a resume discards just that job); a still-hungry dwarf already in the map falls through to the suspend branch, so a NEW suspendable long job he took at the boundary the first suspend created gets suspended too; once fed, ALL of his suspended jobs resume, one decision per job id. Guard rails kept: `EAT_SUSPENDABLE_JOBS` allowlist, `NEED_JOB_TYPES` / `EAT_NEVER_SUSPEND_JOBS` never suspended, never re-suspend a job already in the set or whose flag is set, another rule's unit stays that rule's to resume (VG-34). Composition with stale-suspend: an ok suspend whose detail says `already_gone` writes NO map entry (the `_already_gone` guard in `_finish_action` runs before the `setdefault().add()`). 12 new tests (rule-level re-suspend / resume-all / resume-skips-vanished / already-gone composition, live-grounded Mestthos fixtures); the test that pinned the old behaviour (`test_no_second_suspend_while_one_pending`) was replaced by the chain-gap test. Suite on the rebased tree: **7411 passed, 2 skipped, 13 deselected, 1631 subtests** (259 s); ruff clean. Gate fixes in this commit: the planner-map test `test_name_suspend_records_resolved_unit_in_eat_map` expected the old int map (`{15196: 5754}`) — updated to the SET shape (`{15196: {5754}}`); the stale `_prune_suspended_map` comment ("Planner stores ints (eat map)") corrected to sets for both maps. Scratch proof (:116/5016/8800, edem checkpoint): baseline chain reproduced (Mestthos #359 -> #333 -> #237 -> #265, hunger 30910 -> 44668; Zasit chained the same way to 44642); fixed fast/slow runs show the same chaining with zero re-suspends and zero resumes (the dwarf ate by idle luck once the map emptied) — no regression in the survival path. **Honest gap: the re-suspend firing and the resume-all are NOT demonstrated live on scratch.** Measured, not assumed: a suspended gather vanishes in <=308-310 ticks while scratch planner ticks land 300-5000 ticks apart, so the ~50-300-tick re-suspend window is almost never observed (0 in 20+ links across 5 runs, fast/slow/dance); the timing-controlled dance lost the link 3 times (RPC latency + poller unpause erosion). They are proven at the rule level (12 unit tests, live-grounded) and by the VG-35 construction precedent (PickupEquipment #5830 -> #5846 fired live, ~5000 ticks per job). FPS_CAP 10 does not slow the simulation under Xvfb (recorded for the next track). Teardown check exit 0. | **Merged (gate), NOT DEPLOYED (wind-down 2026-12-06 ~22:46 PT: no live deploys during wind-down unless the gate passed before the order — this gate passed after it; deploy on wake. Live proof owed opportunistically after deploy: the first live re-suspend + resume-all in the S2 journal — live tick spacing ~210 ticks should hit the re-suspend window regularly).** |
| `da6fbd3` (branch `track/ghost-slab-stone-zero`, rebased as `track/ghost-slab-stone-zero-rebased`, **merged `b8da10a`**) | **Ghost slab chain digs for stone instead of going silent at stone 0 (2026-12-06).** `slab.next_slab_step` returned None at stone 0 in both the mason-build and make-slab branches, so rule 4a emitted nothing while the ghost kept haunting. Fix: `next_slab_step` gains `dig_plan` / `dig_ready` and a `_stone_step` helper — stone 0 + gates passing (able miner, pick in play) + plan on hand → a `dig_to_completion` step (`slab:dig`, priority 4, domain production) naming the ghost; gates passing but no plan → a `log` diagnosis (`slab:dig:held`); gates failing → None (rule 5's §5 hold log names that blocker that tick). The plan is the shared `stone_dig.next_dig_plan(dig_site)` — never re-derived. Deliberately NO drink yield on the slab dig (budgets are separate, survival 2 / other 1, so the dig cannot displace a drink action; live decision 1504 shows the dig proceeding at drink 19 < 20). The dig-gate computation is hoisted from §5 to before rule 4a as a pure move (single assignment, all §5 uses after it). `_stone_step` validates the whole plan dict before building a step (box exactly 6 ints, bools excluded; mode non-empty str; surface_z int-or-None; entrance exactly 2 ints); a malformed plan reads as no plan → the diagnosis log, never a crash, never a blind dig. 15 new tests (8 slab-level, 7 decide-level, incl. the malformed-plan table and a drink-crisis pin: `drink:brew` AND `slab:dig` both fire). Coordinator gate on the test-merge tree onto origin/main `d5bbd3f`: suite **7426 passed, 2 skipped, 13 deselected, 1637 subtests** (259 s, twice identical); ruff clean; `proof/ghost-slab-stone-zero/` + SELF-REVIEW.md (verdict "ship it"; one nit: a §5 comment's historical parenthetical now points at the hoisted gates block — harmless). Scratch proof (:119/5019/8803, live S2 backup gen2-region7-00332-0-00336-04-18, 6 ghosts, stone 0, no mason's): baseline 2 ticks, 39 decisions, zero `slab:*` rows (silence reproduced); fixed 10 ticks silent → dig (down-stair ok=1) → mason (bldg_44 ok=1) → dig (deep room ok=1) → make_slab (ok=1, building 44), stone 0 → 1 → 0 → 5; both stone-0 branches live. Fold-in resolved: dig ok=1 with stone still 0 is NOT a false ok — the down-stair carves the dug room's soil floor (column probe: z64–65 `floor`, z63 `stone`), which yields no boulder; stone arrives only cutting rock at z63 (up-stair → stone 1, deep room → stone 5). Teardown check exit 0. | **Merged (gate), NOT DEPLOYED (wind-down 2026-12-06 ~22:46 PT — gate passed after the order; deploy on wake).** |
| `e1fe445` (branch `track/labor-token-guard`, rebased as `track/labor-token-guard-rebased`, **merged `9750820`**) | **Labor-token guard: unknown labor tokens fail fast in labor_toggle (2026-12-06).** `labor_toggle` passed the token straight to `act_labor.lua`, where an unknown token died as `(lua command):426: unknown labor: ...` — the model proposed `FARMING`/`FARMER` in the affordance A/B arms (not `df.unit_labor` names; the farming labor is `PLANT`). Fix: `UNIT_LABORS`, a frozenset of the 83 `df.unit_labor` names generated from `tests/fixtures/runtime-enums-0.47.05-r8.json` (probed live 2026-12-04; the brief said 84, the fixture carries 83 — the fixture is the authority, pinned by an equality test), validated by `_validate_labor_token` first in `labor_toggle`, before the units read and before any Lua call. Unknown token → ok=0, `precondition`, naming the token and the closest legal values: case-insensitive exact match or a grounded alias wins (`FARMING`/`FARMER`→`PLANT`, `PLANT_GATHERER`→`HERBALIST`, `MINER`→`MINE` — aliases win over difflib deliberately, since difflib alone suggests PAPERMAKING for FARMING and SHEARER for FARMER), else up to 3 difflib neighbours (cutoff 0.6); no suggestion → a "Valid labors include" sample. Non-string tokens are preconditions, never a TypeError; >80-char tokens truncated in the reason. The Lua check stays as backstop. `docs/ACTIONS.md` precondition bullet updated. 2 new tests (fixture-equality + 15-subtest malformed-input table with a `_helper_or_fail`-never-called spy + valid-token control). Coordinator gate on the rebased tree onto origin/main `2bfdb3f`: suite **7427 passed, 2 skipped, 13 deselected, 1652 subtests** (327 s) + **1 failure proven environmental** (`test_teardown_stops_all_three`: the test's fake daemon is a sleeper that never binds port 8798 — the port was held by the parallel hal-decider track's rebuilt daemon pid 7161, started 23:46:45 PT mid-suite; the test's own three processes all exited, only the foreign port survived; the same test was green in the track's first full run before that daemon existed); ruff clean; `proof/labor-token-guard/` + SELF-REVIEW.md (2 nits fixed in review: long-token truncation, `_LABOR_SAMPLE` hoist). Live proof on a VM scratch stack (:108/5011/8796, clean base region2-00125-04-01, 7 citizens): FARMING/FARMER/`plant` → ok=0 precondition with the named suggestion in 5–84 ms (vs ~8–9 s for real toggles), labors unchanged after the failures, BREWER control ok=1 and restored, 0 journal rows, game left paused; teardown check exit 0. Follow-ups: the insane-dwarf latent (same action, different check — `units.lua` sanity-ignoring vs `act_labor.lua` sane-only) is its own track (spawned); the teardown e2e test hardcodes 8798 and is flaky under parallel tracks (candidate: bind a free port). | **Merged (gate), NOT DEPLOYED (wind-down 2026-12-06 ~22:46 PT — gate passed after the order; deploy on wake).** |
| `591869e` (branch `track/hal-decider-worker-timeout`, rebased as `track/hal-decider-worker-timeout-rebased`, **merged `2668366`**) | **Decider-worker fetch waits out the cold snapshot cache (2026-12-06/07).** The 11:04/11:08 PT Dec 6 visits died on GET /v1/snapshot (30 s timeout vs a cold collect taking minutes); the deadlock fix (97aea38) made cold fetches fail fast with 503 COLLECT_IN_PROGRESS, so merely raising the timeout would not have fixed the visit. Fix (`scripts/hal_decider.py` only, no daemon code): `fetch` polls lock-free GET /v1/decider/prompt first (503 NO_SNAPSHOT while the cache is empty, never takes rpc_lock, never triggers a collect — the probe's 200 IS the prompt) and only then fetches the snapshot; snapshot timeout 30 s -> 120 s (3x the measured 30–40 s warm collect); whole fetch phase bounded by FETCH_BUDGET_S 240 s (measured live cold window ~4–7 min; 240 s + 30 s post stays inside the 300 s cron cadence); retryable: 503 NO_SNAPSHOT / COLLECT_IN_PROGRESS + timeouts; fail fast: connection refused (daemon down, <1 s), 401, CATALOG_INCOMPLETE; post keeps 30 s. `_request` raises FetchError instead of SystemExit; all callers updated. 9 new TestFetchRetry tests incl. a 31 s slow-collect CLI test that fails on old code (mutation-checked via git stash). Coordinator gate on the rebased tree onto origin/main `2fb721c`: suite **7437 passed, 2 skipped, 13 deselected, 1652 subtests** (314 s; the track reported 7435/1637 — the gate tree collects 7439, verified by --collect-only; +2 tests/+15 subtests vs the track's run, direction safe, zero failures either way); ruff clean; `proof/hal-decider-worker-timeout/` + SELF-REVIEW.md (gate fix: the track's review was moved verbatim to proof/ and the root SELF-REVIEW.md restored to base, preserving the edem review). Live proof on a VM scratch stack (:112/5012/8798, pristine region2-00125-04-01): old worker fails in 0.8 s (rc=1, 503 COLLECT_IN_PROGRESS); new worker waits 86.5 s and succeeds (rc=0, tick 102634, loop_tick 1); no-fetch baseline cache-warm +91.5 s vs +90.2 s with the worker polling (no barge delay); connection refused fails fast in 0.9 s. Honest gaps: the 120 s value is stub-proven, not live-proven (scratch collects ~4 s); scratch cold window ~90 s vs live S2 ~4–7 min; ms-wide restart-between-probe-and-fetch barge residual. Follow-up spawned: the teardown e2e test hardcodes 8798 and failed twice under parallel tracks — track teardown-8798-free-port (bind a free port). | **Merged (gate), NOT DEPLOYED as a daemon change — worker-side only; ships when the repo on his machine is next pulled (no daemon restart needed).** |
| `5778d35` (branch `track/insane-dwarf-labor`, rebased as `track/insane-dwarf-labor-rebased`, **merged `dd1141f`**) | **Insane dwarves pass the labor pre-check but fail in Lua — named refusal (2026-12-07).** The labor-token-guard PROOF §5 latent: `units.lua` lists citizens sanity-ignoring (LP-21), so an insane dwarf IS in the snapshot and Python's `_find_citizen` finds him, but `act_labor.lua` matched sane-only `isCitizen(u)`, so the toggle failed `no such citizen` — live precedent on S2: decisions 1713/1715/1719/1724/1726 enabling WOOD_CRAFT on Udib Kinrigòth (Melancholy) all failed that way while the same labor on sane Catten Titthalnil (decision 1734) landed ok=1. Layer decision: **Python owns the sanity rule for this action.** Snapshot unchanged (LP-21 deliberately lists insane dwarves; the record already states mood 5/6/7 + mood_name, so the model is never surprised). `labor_toggle` now refuses an insane citizen as a precondition naming dwarf and mood (`Logem Uzolònul is Raving - insane dwarves cannot take labors`), before any Lua call. `act_labor.lua` keeps sane-only matching (game truth — a toggle on an insane dwarf would be a no-op flag flip) but tracks insane-only matches separately: a sane match wins a name collision, an insane-only match returns the same named refusal; ghosts/dead-not-risen still read as `no such citizen`. `_INSANE_MOODS` is now derived from the single-source `_INSANE_MOOD_ID_TO_NAME` dict; `_insane_mood_name` reads mood id 5/6/7 or mood_name, fail-open on malformed input, never raises. Rejected: filtering the snapshot (LP-21, already rejected by the craft-toggle track) and making the helper accept insane dwarves. Coordinator gate on the rebased tree onto origin/main `f9222bd`: suite **7445 passed, 2 skipped, 13 deselected, 1677 subtests** (302 s, zero failures — including the teardown e2e test); ruff clean; `proof/insane-dwarf-labor/` + SELF-REVIEW.md (gate: the two both-additions rebase conflicts with labor-token-guard resolved keeping BOTH sides — ACTIONS.md bullet and test blocks — and the track's review moved verbatim to proof/ with the root SELF-REVIEW.md restored to base). Live proof on a VM scratch stack (:108/5011/8796, fort region2-00125-04-12-00129-07-03 — the brief's S2 backup gen2-region7-00332-0-00336-04-18 is not on the VM; the substitute holds a live Raving dwarf, Logem Uzolònul id 5073 mood 6, sole living citizen): BEFORE (unfixed base) HTTP toggle by id and by name → `no such citizen` (2592/2886 ms); AFTER named refusal (1043/1127 ms, one units collect, no Lua call), labors identical [BREWER, HERBALIST, MINE, PLANT], 0 journal decisions; ghost probe (Lòr Mebzuthkin) → `no such citizen`; sane control (clean base, äs Oslanlumash) MINE off→on roundtrip lands (18→19 labors). Caught live: em-dash in the Lua message came back mojibake — Lua output strings ASCII-only now, identical wording both layers. 7 new TestLabor tests + 18-case TestInsaneMoodName malformed-input table; fixture values are the live ones (Logem 5073, mood 6 / "Raving"). | **Merged (gate), NOT DEPLOYED (wind-down 2026-12-06 ~22:46 PT — gate passed after the order; deploy on wake).** |
| `fc3b702` (regular commit on main, 2026-12-03 — not a merge; proof merged `a70e71e`) | **Quicksave probe guard: resolve the loaded save dir by existence, not by `region*` name (2026-12-03, re-verified + live-proved on VM scratch 2026-12-07).** The daemon could not verify its own quicksaves on S2: `_quicksave_if_due` and `_vg36c_resolve_save_dir` guarded the save-dir probe with `startswith("region")`, and S2's dir `gen2-region7-00332-01-15` fails it, so the resolver fell back to the stale bare `"region2"` — 5 S2 quicksave attempts on 2026-12-03, 0 verified successes, ~2 min stall per attempt. Fix (fc3b702, on main since Dec 3): a Lua-read name is accepted when it names a real dir under the save root — existence, not a name whitelist; garbage/empty/missing-dir/traversal reads fall back to the last-known dir, never a raise; an unknown dir is a loud `daemon_error`, never a guessed `"region2"`. Both call sites share `_vg36c_resolve_save_dir`; backup matching uses the 20-char truncated stem rule; H8 bonus (d_init AUTOSAVE/AUTOBACKUP logged at daemon start) present. The fix IS in the live daemon's code (ancestor of the deployed `6594e37`), but its S2 live proof is still owed — the machine slept before any post-deploy quicksave could be observed. Re-verification on current main + live proof by track quicksave-probe-guard (proof merged `a70e71e`, gate suite 7445, ruff clean): no remaining `startswith("region")` probe in the daemon (only history comments + a scenario-cleanup heuristic in `scripts/generate_scenario.py:205`, out of scope); loud paths all present (save-dir-unknown, VG-44 overwrite tripwire, QUICKSAVE INCOMPLETE, QUICKSAVE FAILED never-started, no-backup, plus `{"saved": bool}` bus event). Live proof on a VM scratch stack (:113/5013/8799, real S2 base gen2-region7-00332-01-15): probe resolves (journal `save_dir_baseline` names the gen2 dir with a real mtime, no `region2`); verified save x2 — stop-time quicksave → bus evt-54 `{"saved": true}`, mtime 1796365531 → 1796631944, backup gen2-region7-00332-0-00334-07-15 under the truncated stem; forced POST /v1/control/quicksave (5 s poll) → evt-57 `{"saved": true}`, mtime → 1796632113. Loud failure: forced quicksave with DF SIGKILLed 2 s after accept → evt-60 `{"saved": false}` + journal QUICKSAVE INCOMPLETE naming the gen2 dir, mtime unchanged, no backup. Limit: the unknown-save-dir loud path cannot be demonstrated live (daemon refuses to start against a dead DF) — covered by unit tests (`TestQuicksaveGen2SaveDir`). | **Fix on main since 2026-12-03; in the live daemon's code via `6594e37`. Proof merged `a70e71e`. S2 live proof (next quicksave `{"saved": true}`, baselines name the gen2 dir, successful-save tick stall re-measured for H2's 1800 s step) still owed after wake.** |
| `8b813a1` (branch `track/teardown-8798-free-port`, rebased as `track/teardown-8798-free-port-rebased`, **merged `927418a`**) | **Teardown e2e test: ephemeral ports for the fake daemon and DF (2026-12-07).** `tests/test_teardown_scratch.py::TestEndToEnd::test_teardown_stops_all_three` hardcoded HTTP 8798 and RPC 5013, so any foreign scratch stack holding either port made the post-teardown check report the stack up — three false failures in Phase 2 (labor-token-guard gate on the 8798 half, queue-wait gate on the 5013 half, hal-decider-worker-timeout twice on the 8798 half). Fix (test-only, +129/-35, no production code): the fake daemon and DF each hold a real listener on an ephemeral port (bind 127.0.0.1:0, socket handed to the child by fd via `pass_fds`, parent closes its copy — no bind-close-rebind race); `_stack()` allocates ephemeral ports, the six FakeProc daemon tests thread one stack's ports into the fake cmdline + verify call, `test_round_trip` uses a single stack instance, the record test uses ephemeral ports, the malformed-input string "8798" became "12345". The test now asserts both listeners are up before the first check, so a child that failed to hold its socket fails loudly instead of passing vacuously. Coordinator gate on the rebased tree onto origin/main `545e803`: suite **7445 passed, 2 skipped, 13 deselected, 1677 subtests** (345 s, zero failures — the teardown test passes with foreign stacks up); ruff clean; `proof/teardown-8798-free-port/` + SELF-REVIEW.md. Live proof (VM scratch :112/5012/8798): negative controls on old code reproduce BOTH halves (accepting stub on 8798 → `http port 8798 STILL LISTENING`; real foreign DF pid 33321 holding 5013 → `df RPC port 5013 STILL LISTENING`); positive Run A (stack up, foreign holders on both ports) 7428 passed and Run B (stack down) 7428 passed on the track's tree. A non-accepting stub does NOT reproduce the 8798 half (backlog fills, connects time out, `port_free` treats timeout as free — a property of `port_free`, not a bug). Audit of other scratch-range ports in tests: 8780 and 8799 are URL strings / argparse only, never bound or probed — not the collision class. | **Merged (gate), test-only — nothing to deploy.** |
| `7334779` (branch `track/mood-detection-announcement-type`, rebased as `track/mood-detection-announcement-type-rebased`, **merged `9fe2907`**) | **Mood/insanity detection reads announcement_type first — gap R3-P2-10 CLOSED, verdict TYPED (2026-12-07).** The first half of the bar was already done on main (`reports.lua` carries `announcement_type`; `day_events.report_kind` is type-first). The remaining half — `moods.assess_mood_outcome` substring-matching report text — now takes a new keyword-only `reports` param (reports.lua shape) and reads the type first via `INSANITY_ANNOUNCEMENT_TYPES` {`CITIZEN_LOST_TO_STRESS`, `BERSERK_CITIZEN`}; `INSANITY_PHRASES` is fallback only, for reports whose type is missing, malformed, or unrecognised (old collects carry no type). Malformed entries are skipped, never raise (same coercion rule as `day_events`); `notes_text` behaviour unchanged. Live enum evidence (VM scratch, Logem fort region2-00125-04-12-00129-07-03, 1003 announcements scanned): melancholy + "stark raving mad" → CITIZEN_LOST_TO_STRESS (180, 7/7), berserk → BERSERK_CITIZEN (94, 2/2); deliberately excluded STRESSED_CITIZEN (179), CITIZEN_TANTRUM (181), POSSESSED_TANTRUM (283), CANCEL_JOB (103, generic — every cancellation carries it); catatonic has zero occurrences in the corpus, stays text-only. Live proof: Logem Uzolònul verified live (id 5073, mood 6 Raving), typed → `failed_insane` via CITIZEN_LOST_TO_STRESS, type-stripped control → `failed_insane` via heuristic fallback, tantrum-only control → `unknown`. 9 new tests in `tests/test_moods.py` (typed melancholy/berserk, typed reworded text proving the type decides, wrong-dwarf gate, CANCEL_JOB fallback, stressed/tantrum exclusion, malformed table + malformed-input case). Coordinator gate on the rebased tree onto origin/main `b0b78ee`: suite **7453 passed, 2 skipped, 13 deselected, 1677 subtests** (311 s, zero failures — the track reported 7445 on its older base; +8 tests on the newer base, direction safe); ruff clean; `proof/mood-detection-announcement-type/` + SELF-REVIEW.md (already in proof/, no root clobber this time). Teardown check rc=0 (DF 53401, launcher 53390, Xvfb 52301 gone; RPC 5015 free). Note: no production code calls `assess_mood_outcome` today (tests + docs only) — the other live insanity signals already read typed `unit.mood`. Follow-up spawned: day-events-insanity-kind (map 180/94 → "mood" in the day-events feed, which still drops them). | **Merged (gate) — nothing to deploy (no production caller yet).** |
| `b3348bc` (branch `track/snapshot-endpoint-live-proof`, rebased as `track/snapshot-endpoint-live-proof-rebased`, **merged `6f154fa`**) | **Snapshot endpoint live proof across 6 daemon restarts (2026-12-07).** Proof-only (9 files under `proof/snapshot-endpoint-live-proof/`, no src changes). Warm cache PROVEN: 60/60 authenticated `GET /v1/snapshot` fetches after cache-warm answered 200 in 0.0009–0.0565 s, median ~0.001 s — the first deploy's 0.0018 s bar holds on every restart (VM scratch :114/5014/8799, clean base region2-00125-04-01, loop ticking, production intervals). In-flight fail-fast PROVEN 4/4: fetches while the first tick was in flight returned 503 COLLECT_IN_PROGRESS, `first_tick_in_flight: true`, in 0.001–0.021 s, first tick still landed. Prompt route 503 NO_SNAPSHOT in ~0.001–0.002 s throughout every cold window (never takes rpc_lock, never barges). **Real finding (not fixed here, per the brief): the ~50 s pre-tick window after daemon start is unprotected** — the flag is set only ~+51–66 s after start, so fetches at +35/+50 s took the free lock and ran their own fresh collect (200 `fresh=true`, 4.5–9.0 s), delaying cache-warm +7.4/+11.4/+35.8 s vs the 70.7 s no-fetch baseline; one fetch outlasted a 10 s client timeout while its server-side collect kept holding rpc_lock. Same shape as the Dec 6 deadlock, narrowed to the pre-tick window; on a mature fort (30–40 s collect) the cost would be that much. Hal-decider worker unaffected in practice (prompt-probe-first). Reproduction + fix direction (warming flag from daemon/planner-thread start) in PROOF.md §4–5; fix track snapshot-pre-tick-guard spawned. Coordinator gate on the rebased tree onto origin/main `0b5f2ee`: suite **7453 passed, 2 skipped, 13 deselected, 1677 subtests** (306 s, zero failures — the track reported 7437 on its older base f9222bd; +16 tests on the newer base, direction safe); ruff clean on the proof scripts; token verified absent from the diff (coordinator grep). Teardown check rc=0 (all three recorded PIDs down; ports 8799/5014 free, :114 socket gone) — with a lesson: teardown only kills the RECORDED daemon pid, and the probe had restarted the daemon 6 times, so the first teardown pass returned rc=1 with 8799 still listening (live daemon pid 54876, hand-SIGTERMed after cmdline verification, then clean re-check rc=0); tracks that restart their daemon must re-record the stack. | **Merged (gate), proof-only — nothing to deploy.** |
| `6e91273` (branch `track/day-events-insanity-kind`, rebased as `track/day-events-insanity-kind-rebased`, **merged `a9d7200`**) | **Day-events feed: insanity announcements map to "mood" — R3-P2-10 follow-up DONE (2026-12-07).** Map-only change: `"CITIZEN_LOST_TO_STRESS": "mood"` and `"BERSERK_CITIZEN": "mood"` in `day_events._ANNOUNCEMENT_KIND_BY_TYPE` (Moods section, comment carries the live evidence + the deliberate exclusions). Evidence is the mood track's live corpus (1003-announcement scan of the Logem fort: melancholy/raving → 180, 7/7; berserk → 94, 2/2); no new live probe was needed or run. 3 new `TestReportKind` tests: both types → `"mood"` on verbatim corpus texts; `STRESSED_CITIZEN`/`CITIZEN_TANTRUM`/`POSSESSED_TANTRUM` stay `None`; numeric types 180/94 fall back to substring matching (never a raise — `_coerce_announcement_type` accepts name strings only). Coordinator gate on the rebased tree onto origin/main `5f98985`: suite **7456 passed, 2 skipped, 13 deselected, 1680 subtests** (340 s, zero failures — exactly the track's 7448 + 3 new tests + 5 tests from the mood/snapshot merges on the newer base); ruff clean; `proof/day-events-insanity-kind/` + SELF-REVIEW.md (no findings). No scratch stack was started by this track — nothing to tear down (`ps` confirms no DF/Xvfb on the VM). Gap register R3-P2-10 row updated to follow-up DONE (coordinator corrected the cited hash from the pre-rebase `f712042` to the merged `6e91273` / merge `a9d7200`). | **Merged (gate) — nothing to deploy (map-only).** |
| `525ec18` (branch `track/teardown-kill-by-port`, rebased as `track/teardown-kill-by-port-rebased`, **merged `f6642a5`**) | **Teardown kills by the recorded port's listener when the recorded pid is stale (2026-12-07).** The code fix for the snapshot track's teardown lesson: new `port_listeners()` resolves processes listening on the stack's recorded HTTP/RPC ports (excluding recorded pids) and `verify_port_listeners()` verifies each extra listener with the existing `verify_pid` in the port's role (http → daemon, df RPC → DF) — same cwd/cmdline/ports/display/live-marker discipline; a pid on both ports is resolved once. `_cmd_teardown` verifies listeners BEFORE anything is killed: a foreign or live listener refuses the whole run (exit 3, nothing killed), named with pid AND cmdline. Verified listeners are stopped via `stop_one` (re-verified immediately before the signal, SIGTERM + grace then SIGKILL for the daemon); a listener stop failure is a named survivor (exit 1). `check` untouched; no new flags; exit codes 0/1/2/3 unchanged. `AGENTS.md` scratch-stack section updated in the same change ("kills by PID only" became false). No pkill, no kill by name anywhere. 12 new tests in `tests/test_teardown_scratch.py` (9 fake-/proc unit + 3 e2e with real processes/real `ss`/real signals: stale pid torn down to `check` rc=0; foreign listener rc=3 with all processes surviving; live-marker listener rc=3). Live demo on the snapshot track's exact repro (real daemon, :121/5014/8795): daemon restarted once → new daemon 73664, stack still recording 72848; old code rc=1, "http port 8795 STILL LISTENING", survivor alive; new code rc=0, daemon 73664 SIGTERM'd gracefully, then `check` rc=0. Coordinator gate on the rebased tree onto origin/main `0bb881a`: suite **7468 passed, 2 skipped, 13 deselected, 1680 subtests** (366 s, zero failures — exactly the track's 7465 + 3 tests from the day-events merge on the newer base; the track reported 7465 on base 5f98985); ruff clean; teardown file alone 41 passed, 27 subtests; `proof/teardown-kill-by-port/` + SELF-REVIEW.md. NOTE: the first gate-suite attempt was killed by a service restart mid-run (exec dispatched, never completed, no pytest left running) — the suite was re-run from scratch. Teardown check rc=0 on the demo stack (all three recorded PIDs down; note the demo stack file lives in the track worktree's `scratch/`, not the main checkout's). | **Merged (gate) — nothing to deploy (tooling only).** |
| `e2d7577` (branch `track/stukos-fixture-discrepancy`, rebased as `track/stukos-fixture-discrepancy-rebased`, **merged `8e398a8`**) | **Stukos fixture discrepancy: live-S2 thirst is 73909, not 74184 (2026-12-07).** Data-only correction (+11/−9, no logic): live-S2 Stukos Unollorbam (unit 14184, last sample tick 135533373, death tick 135534464, hunger 114113, mood 5 Melancholy) has thirst 73909; 74184 is the scratch fort's Stukos (died melancholy on scratch 336-02-22, hunger 114388). The 928978f commit carried the scratch number into `test_store.py` with a "(live S2)" label; the label was the error. Changed: `tests/test_store.py` (comment + fixture + assertion), `tests/test_planner.py`, `tests/test_llm_death_cause.py`, `planner.py` docstring, `store.py` comment (now attributes 74184 + the walkable-path check to scratch). Untouched: `test_death_rediag.py` / `test_scoring.py` (already 73909), `test_assembler.py` 70301 (different live snapshot value). The verdict does not rest on the number (both clear the 20,000 threshold with mood 5). Caveat in PROOF.md: the VM's world.db copy is stale (3,445 deaths vs 3,978 live), so 73909 is grounded in the Dec-05 copy read + Dec-05/06 live-apply direct read, not a fresh VM re-read. Coordinator gate on the rebased tree onto origin/main `b3c4263`: suite **7468 passed, 2 skipped, 13 deselected, 1680 subtests** (343 s, zero failures — identical to the track's run); ruff clean; `proof/stukos-fixture-discrepancy/` + SELF-REVIEW.md. No scratch stack was started — nothing to tear down. | **Merged (gate) — nothing to deploy (data-only).** |
| `560f5c4` (branch `track/stocks-gloss-observe`, rebased as `track/stocks-gloss-observe-rebased`, **merged `3c41f46`**) | **Stocks gloss in observe.py render_text (audit #13, 2026-12-07).** The stocks line now carries the assembler head's VG-17 gloss, grounded in the computing code (`stocks.lua`: food_units is a total by design; ANY_EDIBLE_RAW is the ground truth for the eat-now subset), not just the assembler's comments. Before: `Stocks: drink 9u (4 stacks), food 346u (187 stacks), edible raw 329u, ...`; after: `Stocks: drink 9u in 4 stacks, food 346u total in 187 stacks (incl. rotten/forbidden/process-only plants + prepared meals), edible raw 329u (eat-now subset: raw edibles only, excl. rotten/forbidden/meals), ...`. No disagreements on what a number means between the two renderings; two deliberate structural differences, both meaning-preserving (observe keeps edible raw as a separate comma entry stating the subset in words; keeps its `u` suffix / inline stacks). Old collects (no `edible_raw_units` key) still read `food 45u total in 9 stacks` with no detail. New `test_observe_gloss_agrees_with_assembler_head` pins both renderings agreeing on the same fixture. Coordinator gate on the rebased tree onto origin/main `cd4012d`: suite **7469 passed, 2 skipped, 13 deselected, 1680 subtests** (367 s, zero failures — identical to the track's run); ruff clean (format drift pre-existing, verified by stash); `proof/stocks-gloss-observe/` + SELF-REVIEW.md (two findings fixed during review). No scratch stack was started — nothing to tear down. | **Merged (gate) — nothing to deploy (rendering-only).** |
| `c5df663` (branch `track/snapshot-pre-tick-guard`, rebased as `track/snapshot-pre-tick-guard-rebased`, **merged `0ce26dc`**) | **Snapshot pre-tick warming window closed (2026-12-07).** The snapshot route's fresh path now 503s `COLLECT_IN_PROGRESS` with `{"warming": true}` while the loop is running and no tick has recorded a snapshot yet, evaluated at fetch time from the cache state — closing the ~50 s pre-tick window the `97aea38` flag missed (fetches at +35/+50 s used to take the free lock and run their own cold collect, delaying cache-warm up to +35.8 s). The now-dead `_first_tick_in_flight` flag is removed from `daemon.py`. Paused-loop fetches still proceed (m1_driver path); `?fresh=1` with a warm cache still collects. Knock-on found by caller verification: `scripts/eval_run.py::_anchor_loaded` fetches right after `_wait_daemon_healthy`, inside the warming window — a retryable 503 now waits (10 s polls, 150 s bound) instead of failing; malformed bodies degrade to not-retryable. `scripts/hal_decider.py` comment only (it already retries `COLLECT_IN_PROGRESS`). Error-surface change: `GET /v1/snapshot` now 503s with `{"warming": true}` anywhere in the pre-first-tick window where it used to return 200 `fresh=true` (same code; all direct callers verified). Live proof (VM scratch :118/5018/8802, pristine 125-04-01): run A — 4/4 fetches at +35/+50 s 503 in ≤0.0196 s, warm +82.2/+84.5 s vs +81.0 s no-fetch baseline; run B — 4/4 in-flight fetches 503 in ≤0.05 s; warm-cache latency 50/50 fetches ≤0.0074 s, median ~0.001 s. Coordinator gate on the rebased tree onto origin/main `8f95efb`: suite **7478 passed, 2 skipped, 13 deselected, 1680 subtests** (322 s, zero failures — the track reported 7462 on its older base 0b5f2ee; +16 tests on the newer base, direction safe); ruff clean; `proof/snapshot-pre-tick-guard/` + SELF-REVIEW.md. Teardown check rc=0 (daemon 27548, DF 22205, Xvfb 22181 down; ports free; :118 socket gone). Open observation from the track (PROOF.md §2): the whole first scratch stack was found dead ~09:50 UTC with no shutdown line in any log; no evidence names the killer — recorded as a watch item, not a finding against any track. | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `4609608` (branch `track/brews-held-worker-exclusion`, rebased as `track/brews-held-worker-exclusion-rebased`, **merged `ffdada2`**) | **Brews-held worker exclusion REJECTED with proof; id dedupe pinned (2026-12-07).** Tests-only (4 files, +359/−2, no production code). The brief's named refinement — exclude `worker != None` from the queued side — was NOT applied: it is unsafe, and the defect is already fixed. The double count (queued 7, in-flight 1, held 8 with 7 real brews) was already fixed on main by commit `43fd6b3` (2026-12-05) via job-id dedupe in `materials.held_count` — the brief was written against a stale premise (second stale-premise spawn this session; the first was planner-map-name-suspend-record). The exclusion is wrong three ways: (1) it under-counts a real brew when the citizen read hasn't landed — held 0 for a worker-set queued brew, flipping the guard's safe direction (would allow a brew that cannot land); (2) the worker field isn't a reliable claim signal — `daemon.py:941`: jobs.lua reports `worker=None` even for a CLAIMED job, so the exclusion wouldn't remove the double count when the ref is absent; (3) on the observed shape it's a no-op when the ref has landed (queued 7→6, in-flight still 1, total still 7). The worker field lives on the queued side only (jobs.lua emits `worker` from the UNIT_WORKER ref; units.lua emits only id/job_type/reaction on current_job). Negative control: exclusion applied temporarily, exactly 2 tests failed (the pre-existing worker-set test + the new guard pin, both reading held 0 instead of 1), then reverted. 4 new regression pins + a `queued_workers` knob on `TaskBrewGuardTests._state`: the brief's exact shape through the real guard (stock 8 → held 7, allows the 8th; stock 7 → held 7, refuses), worker-set queued brew still blocks (held 1, refuses), materials-level claimed-once pin. All named consumers checked (planner `_held_brews`, queue_job fail-fast, daemon task guard, plus assembler/affordances/Materials readers) — all funnel through `held_count`; semantics unchanged. Coordinator gate on the rebased tree onto origin/main `c22119b`: suite **7482 passed, 2 skipped, 13 deselected, 1680 subtests** (350 s, zero failures — the track reported 7473 on its older base 8f95efb; +9 tests from the pre-tick merge, direction safe); ruff clean; `proof/brews-held-worker-exclusion/` + SELF-REVIEW.md. No scratch stack was started — nothing to tear down. | **Merged (gate) — nothing to deploy (tests-only).** |
| `5de337c` (branch `track/remark-duplicate-gather-job`, rebased as `track/remark-duplicate-gather-job-rebased`, **merged `18dfe6c`**) | **Remark-duplicate-gather-job NEGATIVE: the game dedups the duplicate itself (2026-12-07).** Tests-only (FakeGame + 2 tests in `tests/test_actions.py`, +137; no production code). Live scratch fort region2-00125-04-01: the game consumes the designation when the GatherPlants job spawns (marked true→false as soon as the job exists), so a re-mark is a fresh marking and spawns a second job — reproduced cleanly 3× (jobs 92+93, 95+96, 99+100) plus 6 more pairs in run 5. The game dedups on gather: in all 4 gathers the duplicate vanished in the same ≤65-tick poll window as the gather and never lingered; with one herbalist it was never claimed (3 cases); when claimed it served as a retry (run 2: 5412 transferred from vanished job 92 to duplicate 93 and kept walking). The clean waste case (first gathers while second walks) never occurred in 10 duplicate pairs across 5 runs, even with 2 herbalists. Side observation: most GatherPlants jobs vanish ungathered with no announcement (~19% gather success) — best-supported explanation is silent failed skill checks (both herbalists have no Herbalist skill entry, rating 0/Dabbling); only 4 announcements in the fort, all weather. The fake now models the mechanism (tick rule consuming a plant's designation once it has a job; gather removes the plant + all its jobs; unmark of a consumed-mark shrub still removes its GatherPlants jobs on ticks, shrubs only) and `test_remark_jobbed_shrub_duplicates_then_gather_dedups` pins that the harness does NOT skip jobbed shrubs. Coordinator gate on the rebased tree onto origin/main `932aee7`: suite **7484 passed, 2 skipped, 13 deselected, 1680 subtests** (304 s, zero failures — the track reported 7470 on its older base cd4012d; +14 tests from the pre-tick + brews-held merges, direction safe); ruff clean; `proof/remark-duplicate-gather-job/` + SELF-REVIEW.md (review already in proof/, root SELF-REVIEW.md untouched). Teardown verified by PID identity (no stack file survived in the worktree — DF 34182, Xvfb 34168, daemon 34218 all gone; the only scratch listener left is port 5016, the completed-ids track's DF 52097, untouched). | **Merged (gate) — nothing to deploy (tests-only, negative).** |
| `f36db2b` (branch `track/scratch-bus-job-completed`, rebased as `track/scratch-bus-job-completed-rebased`, **merged `6d94ab5`**) | **Scratch bus carries no job_completed rows — NEGATIVE, by design (2026-12-07).** Proof-only (10 files, no `src/` change). The bus only carries rows the daemon's poller drained while running. The exact gate is `drain_start_offset` (`src/dfagent_harness/events.py:2541`, called from `Daemon.start`): a fresh state dir starts the drain at the watch log's current end, so any completion predating daemon start is skipped deliberately (replaying a copied DF install's watcher history poisoned year scoring — 31,858 stale in-window rows, 2026-12-06). The diary-brew-feed scratch observation is that case: its brew completed before its daemon started draining. The feed's dual read (bus + watch log) already covers it, so nothing needs rewiring. Writer trace: watcher Lua `onJobCompleted` → `df/dfh-events.jsonl` (`JOB_COMPLETED`) → `EventPoller._poll_once_locked` (`events.py:2861`) → `WatcherDrainer.drain` → `watcher_record_to_event` → `EventBus.publish` (`events.py:2145`) appends to `state_dir/events.jsonl`. Poller thread started by `Daemon.start`; drains every poll (6 s running / 10 s paused). Loop-paused does not stop the drain; only a stopped daemon does. No scratch-vs-live gate exists — same code, same intervals. Live proof (VM scratch :110 / RPC 5010 / HTTP 8795, save region2-00125-04-01): Phase A (daemon running) — barrel job 88 lands on the bus 1:1 with the watch log (bus 5→8, watch 5→8; seq 51, tick 106362). Phase B (the gate, live) — barrel job 90 completed while the daemon was down; after a fresh-state-dir restart, bus = 0, watch = 9, with `drain-offset.json` offset 3724 == watch-log size 3724; control barrels 91/92 (completed while daemon up) land — job 90 is the only one of 11 watch-log completions absent from the bus. Phase C (real brew) — built still #8 at [96,109,175], brew job 101 completed, drink 32→36; bus row evt-68 `job_completed:101:CustomReaction:125:121839`, identical to the watch-log row. Live S2 comparison (read-only VM copy): 32,997 bus rows, 10,665 `job_completed` — live carries them because its daemon runs continuously on a reused state dir. Coordinator gate on the rebased tree onto origin/main `d5a839b`: suite **7484 passed, 2 skipped, 13 deselected, 1680 subtests** (314 s, zero failures — identical to the track's run on its older base; proof-only, no new tests); ruff clean; `proof/scratch-bus-job-completed/` + SELF-REVIEW.md. Teardown verified by PID identity (daemon 43959, DF 41180, Xvfb 41166 all gone; ports 5010/8795 free; :110 socket gone). Process note from the track: `bringup.py`'s `start_daemon` re-opens `daemon.log` with `"wb"`, so the Phase B restart overwrote the Phase A daemon log — immaterial here (JSON outputs are the evidence), but future bringups should append. | **Merged (gate) — nothing to deploy (proof-only, negative).** |
| `2fd0bb0` (branch `track/craft-futility-journal-memory`, rebased as `track/craft-futility-journal-memory-rebased`, **merged `cff935d`**) | **Craft-futility block is journal-backed (audit #12 finding 2, 2026-12-07).** `planner.py` + 9 new tests (`PlannerCraftFutilityTests`, 25 in the class). `Journal.craft_futility_history()` returns the craft block/unblock events oldest-first (same shape/validation as `eat_suspend_history`); pure `rebuild_craft_futility()` replays `loop_blocked`/`loop_unblocked` events; Planner construction rebuilds (same try/except-never-kills-startup pattern as the VG-23 eat rebuild); `_prune_rebuilt_craft_futility()` rewind guard runs from `tick()` before the backoff set is computed. Scoping (PROOF.md): rebuild uses only the `loop_blocked`/`loop_unblocked` events — the executed-queue decision rows carry no focus, so a partial count (1–2 futile queues) is not recoverable and stays lost; only the engaged block is durable. Threshold (4 queues) and engagement rule unchanged; no other backoff state touched. Rewind: construction can't distinguish same-timeline restart from rewound-save, so the guard settles it on first live ticks — tick before engagement clears exactly that engagement (and journals the clear so a later restart doesn't resurrect it); tick at/past confirms. `_craft_futility_observe` treats an unknown needy (rebuilt records have `needy=None` — the event names the dwarf, never his id) as no-reset, so the post-clear re-test still re-engages 3→4. Stated limits: cross-year-boundary restart can false-clear (bounded, ≤4 re-runs, never a wedge); mid-run rewinds are not covered by the guard (existing cause check stands). No live scratch demo was run — would need a fort engineered into the exact pre-condition plus 4 crafts at ~7 FPS; the offline tests pin the behaviour through the exact code path the daemon uses at start. No scratch stack was ever started, so the teardown condition is vacuous. Coordinator gate on the rebased tree onto origin/main `93974bc`: suite **7494 passed, 2 skipped, 13 deselected, 1684 subtests** (344 s, zero failures — the track reported 7492 on its older base 932aee7; +2 tests on the newer base, direction safe); ruff clean; `proof/craft-futility-journal-memory/` + SELF-REVIEW.md (two findings fixed during review: duplicated empty-state literal; rebuild initially placed before `self._failed` existed, which would have silently no-op'd inside the try/except). The track committed but never pushed; the coordinator merged the local branch (remote track branch never existed — the post-merge remote delete failed benignly, verified by ls-remote). | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `71c59c8` (branch `track/completed-ids-misbucket`, rebased as `track/completed-ids-misbucket-rebased`, **merged `2457e4c`**) | **Completed-ids cross-type mis-bucket fixed (2026-12-07).** `DiffDetector._completed_ids` (`src/dfagent_harness/events.py`) was `dict[int, int]` — bare job id → poll index. It is now `dict[int, tuple[Optional[str], int]]` (id → type key or `None`, poll index). `note_completed` stores `(None, poll)` (wildcard — pinned untyped behaviour preserved); `note_watcher_completions` stores `(key, poll)` on typed branches; `_diff_jobs` corroborates only on a type match (strict on `"?"`) and drops the stale entry on mismatch, falling through to cancels/vanished. `docs/EVENTS.md` updated. Same-type reuse within 20 polls remains a documented residual; `unit_death:{uid}` left untouched (out of scope). Live proof (scratch fort :116/5016/8801, save region2-00125-04-01; same procedure both runs — 44 GatherPlants jobs, ids 96..147, cross-type stale 29, window reconciles 44=outcomes): pre-fix — completed **41** == pre-fix expectation 41 (8 dropped-cross + 33 legit); the 8 dropped cross-type jobs (`[99, 131, 134, 135, 137, 138, 143, 146]`) were counted completed. Post-fix — completed **31** == post-fix expectation 31 (0 dropped-same + 31 legit); all 9 dropped cross-type reuses counted vanished. 3 new tests: typed cross-type reuse → vanished (plus a later reuse), typed same-type → completed, malformed-type table (missing/blank/whitespace/null/non-string × typed/untyped = 10 subtests). Pinned `test_watcher_completion_counts_as_completed` passes. Coordinator gate on the rebased tree onto origin/main `0cbf8b6`: suite **7497 passed, 2 skipped, 13 deselected, 1694 subtests** (322 s, zero failures — the track reported 7448 on its older base 6a2a761; +49 tests from the craft-futility + remark + scratch-bus merges, direction safe); ruff clean (`ruff format` diffs are pre-existing style; CI runs `ruff check` only); `proof/completed-ids-misbucket/` + SELF-REVIEW.md. Teardown verified by PID identity (daemon 63886, DF 63499, Xvfb 62088 all gone; ports 8801/5016 free; no :116 socket). Three findings worth knowing (all in PROOF.md): (1) a fresh state dir never replays — its first drain starts at the log's end, so the new daemon never sees stale completions; the repro only fires on the offset-lost path (old state dir + `drain-offset.json` deleted). (2) GatherPlants jobs don't leave the list on unmark (the docs' "cleanup" reading is wrong — exits are gathers); the duplicate-drop (mark/unmark/mark) is the exit that produces row-less vanishings. (3) The corroboration window is 20 polls — the gather run must finish inside it, hence the small shrub box and the Dig-corridor fattening. | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `7ab5ec8` (branch `track/loop-detector-count-discrepancy`, rebased as `track/loop-detector-count-discrepancy-rebased`, **merged `3c60bcf`**) | **Loop-detector count discrepancy reconciled: artefact, not a defect (2026-12-07).** Proof-only (3 files, no code touched). The audit's "needs:craft ×16" and the "live journal copy had 6 rows" count different things from different snapshots. `journal.db` is append-only by construction, so a cumulative count can only grow — 16 can never become 6 under the same filter. No rows lost, no counter under-counts, no rotation drops live evidence. The numbers: **16** — cumulative `loop_detected` rows with `goal=needs:craft` in the live post-move journal on Mikey's machine, counted by the coordinator Dec 5 ~03:42 UTC; proven to be the live journal, not the VM copy — it cites daemon_events row id **5300**, while the VM copy's max event id is **3844**. **6** — reproduced exactly from the VM journal copy (`~/.config/df-agent-harness-scratch-s2/journal.db`, last write Dec 4 16:21:48 UTC): `SELECT COUNT(*) FROM daemon_events WHERE kind='loop_detected'` = **6**, of which `... LIKE '%goal=needs:craft%'` = **0**. All six are other goals (5× needs:farm-crop recurring, 1× unrelated queue_job cycle). It is an unfiltered total from a stale pre-move snapshot that predates the tight needs:craft loop entirely — its 25 needs:craft decisions are spaced thousands of ticks apart with other decisions between, so no repeat streak could ever form (correct behaviour, not missing data). Rotation refuted: `Journal` only INSERTs; codebase grep finds no `DELETE FROM daemon_events/decisions` anywhere in `src/`; daemon startup only opens the file. Restarts add `daemon_started` rows (80 in the VM copy) and reset only in-memory detector state — they grow the cumulative loop-row count. "109 daemon restarts": not reproducible from the VM (80 `daemon_started` rows in the copy) and immaterial — no restart count can explain a 16→6 drop; stated as unverified in the proof. Offline replay (real `LoopDetector` against the VM copy's actual 949-decision stream, mirroring `_feed_loop_detector`/`_handle_loop_verdict` exactly): **0 needs:craft verdicts** even with restarts removed (most permissive), while reproducing the actual rows' shapes — including the cycle row 1278's ticks exactly. A second simulation of the live paired `[brew, craft]` loop yields ~0.75 needs:craft rows/tick and severity 3 within 4 ticks, and a mid-loop restart removes nothing (5 rows → 10) — so the live 16 is the expected product of ~21 ticks of paired looping across restarts. Residual uncertainty stated in the proof: the audit #12 track's exact query for "6" is unrecorded and the live journal is unreachable (machine asleep), so the live 16 can't be re-counted row-by-row from here. The verdict doesn't depend on it (monotonicity + replay). Coordinator gate on the rebased tree onto origin/main `8d40463`: suite **7497 passed, 2 skipped, 13 deselected, 1694 subtests** (360 s, zero failures — identical to the track's run; proof-only, no new tests); ruff clean; `proof/loop-detector-count-discrepancy/` + SELF-REVIEW.md (pre-push gate PASS, no blocking findings). No scratch stack was started (offline replay + read-only journal copy only) — nothing to tear down. | **Merged (gate) — nothing to deploy (proof-only, answered question).** |
| `818f711` (branch `track/scratch-daemon-worktree-df-dir`, rebased as `track/scratch-daemon-worktree-df-dir-rebased`, **merged `f7f3700`**) | **Scratch-daemon worktree DF dir guard fixed (2026-12-07).** The guard's refusal was an over-broad path assumption — and unsafe in the other direction too. `main_df_dir()` was `repo_root()/third_party/df_47_05`, where `repo_root` is the script's own checkout, so "the live tree" meant "this checkout's tree": false positive (reproduced pre-fix) — a worktree's own `third_party/df_47_05` copy was refused as "the main DF tree" (exit 1); false negative (worse, reproduced pre-fix) — from a worktree, the real live tree passed the identity guard entirely (the only error was the incidental region5 absence; if region5 were ever restored into the live tree, nothing would stop a scratch daemon being pointed at the live fort). The fix: `main_df_dir()` now resolves `<main checkout>/third_party/df_47_05` via `git -C <repo> rev-parse --git-common-dir` (a linked worktree's common dir is the main checkout's `.git`; pattern follows the existing `evaluation.py` precedent). All failure modes (no git, non-repo, non-`.git` common dir, unparseable output) fall back to the old behaviour — fail-closed. `validate_setup` logic untouched. Symlinks to the live tree still refused via `resolve()`. Live proof (VM, post-fix): `init --df-dir <worktree>/third_party/df_47_05` → exit 0, config written with the worktree path; `init --df-dir <live tree>` → exit 1, "IS the main DF tree"; `init --df-dir <symlink → live tree>` → exit 1; `init --state-dir ~/.config/df-agent-harness` (live state dir) → exit 1, live-state-dir guard intact, validation runs before any write so the live config was never touched. `scripts/scratch_daemon.py` (+59/−1), `tests/test_scratch_daemon.py` (+146, 8 new tests in `TestLiveDfDirResolution`: both directions mocked, symlink, no-git fallback, non-`.git` rejection, unmocked worktree-only test). Coordinator gate on the rebased tree onto origin/main `6798281`: suite **7505 passed, 2 skipped, 13 deselected, 1694 subtests** (314 s, zero failures — identical to the track's run); ruff clean (`ruff format --check` flags both files, but flags the identical files at HEAD too — CI enforces `check` only; no reformat applied to avoid a ~600-line unrelated diff); `proof/scratch-daemon-worktree-df-dir/` + SELF-REVIEW.md (pre-push self-review passed; one review finding fixed — `ValueError` from a NUL byte in git output now caught). No scratch stack was ever started (only `init` + pure `validate_setup` calls; no DF, daemon, or Xvfb) — nothing to tear down. Follow-up noted in PROOF.md §2: `scripts/teardown_scratch.py::default_live()` has the identical worktree flaw — taken as the next track (see below). | **Merged (gate) — nothing to deploy (tooling only).** |
| `0d6ef7f` (branch `track/teardown-default-live-worktree`, rebased as `track/teardown-default-live-worktree-rebased`, **merged `4ac2f56`**) | **Teardown `default_live()` worktree flaw fixed (2026-12-07).** Same fix as the scratch-daemon track, for `scripts/teardown_scratch.py` (+70/−3, nothing else touched): new `_git_common_dir()` + `default_live()` now resolves `<main checkout>/third_party/df_47_05` via `git rev-parse --git-common-dir`, falling back to the old behaviour when git cannot answer. The helper is deliberately duplicated from `scratch_daemon.py`, not shared — both scripts are stdlib-only, import-independent CLIs; the docstring says so and says to keep the two in sync. The track verified the helper logic is byte-identical to the source fix; only the docstring differs. Defect reproduced live pre-fix from the worktree: `default_live()` resolved the live DF tree from the script's own checkout, so it refused the worktree's own `third_party/df_47_05` as "the main DF tree" (rc=2) and recorded a stack naming the real live tree without complaint (rc=0, stack file written). Live proof, both directions, unfixed → fixed: worktree DF dir now records (rc=0) and the whole `check` path accepts it (rc=0, stack DOWN); real live tree refused at `record` (rc=2, "IS the main DF tree") and at `check` load-time for a hand-written stack (rc=2). Fallback verified live: no git on PATH → `_git_common_dir` None → old behaviour; non-repo dir → None. 9 new tests (`TestDefaultLiveResolution` ×7, `TestDefaultLiveVerifyPid` ×2); 7 of 9 fail against the unfixed code (verified by stashing only the script change), all 9 pass with the fix. File suite: 50 passed. Coordinator gate on the rebased tree onto origin/main `f7f3700`: suite **7514 passed, 2 skipped, 13 deselected, 1694 subtests** (358 s, zero failures — the track reported 7506 on its older base 6798281; +8 tests from the scratch-daemon merge, direction safe); ruff clean; `proof/teardown-default-live-worktree/` + SELF-REVIEW.md (pre-push self-review done as a critic, no findings). The track committed but never pushed; the coordinator merged the local branch (remote track branch never existed — the post-merge remote delete failed benignly, verified by ls-remote). No scratch stack was started (live proof used only `record`/`check` against dead PIDs and /tmp stack files, since removed) — nothing to tear down. Correction from the track: the source fix is not merged at `3c60bcf` (that merges `track/loop-detector-count-discrepancy`); it lived unmerged on `origin/track/scratch-daemon-worktree-df-dir` at `ae6f762` until this session's `f7f3700` merge — the brief's citation was wrong, the fix is real. | **Merged (gate) — nothing to deploy (tooling only).** |
| `3d70d91` (branch `track/focus-jumps-are-resets`, rebased as `track/focus-jumps-are-resets-rebased`, **merged `41a4046`**) | **Focus jumps are resets to +400, no harness change (2026-12-07).** Proof-only (7 files, no code touched). The reset law — confirmed, sharper than "~+380": satisfying a need resets its focus to exactly +400, regardless of depth or need level. Six worker-attributed craft completions (live, raw game reads, VM scratch forts): Olon #5409 −6,260 → 396 (+6,656); äs #5407 −7,695 → 396 (+8,091); Cattenaval #5408 −8,775 → 387 (+9,162); Udib #13521 (gen2) −71,810 → 396 (+72,206); Udib 2nd craft +380 → 392 (+12); **Kib #13524 (gen2) −20,925 → 397 (+21,322)**. One craft resets four needs at once (CraftObject, StayOccupied, BeCreative, PracticeSkill). **Decay law pinned: −level per 70 ticks when negative, −1 per 70 ticks when positive**, zero-crossing observed exactly at tick 31,423. **Kib's +19k jump:** the reset shape at his own depth band — Kib himself went −20,925 → +397 (+21,322) via MakeCrafts #6449. Two explanations remain: (a) coarse daemon-loop sampling missing a craft (parsimonious), (b) the strange-mood artifact route — Kib is in a Secretive mood (StrangeMoodCarpenter #6463) on the 334-07-15 save at CraftObject −21,150, so a mood completion would read +21.5k and is not a MakeCrafts job. (b) is identified but **not live-proven**: the 07-15 save is stuck on a `topicmeeting` screen the track was forbidden to touch, and no save between 07-11 and 07-15 exists. The bounded hunt (~121k ticks, 98 jumps ≥ +100) found **zero CraftObject resets without a MakeCrafts job**; the non-craft reset class that exists is social (Socialize/Argue/CauseTrouble/ThinkAbstractly/BeWithFriends/HelpSomebody/AdmireArt, no job needed). **Harness audit:** nothing treats focus as an increment — all reads are absolute thresholds/comparisons or worst-first sorts; the only delta use (diary need_met/need_unmet, NEED_BIG_MOVE=25) narrates a reset correctly. No fix at any layer. Coordinator gate on the rebased tree onto origin/main `202954d`: suite **7514 passed, 2 skipped, 13 deselected, 1694 subtests** (404 s, zero failures — the track reported 7484 on its older base d5a839b; +30 tests from the intervening merges, direction safe); ruff clean on the proof dir; `proof/focus-jumps-are-resets/` + SELF-REVIEW.md (one stale docstring fixed — reload script said 07-15, loads 07-11). Teardown verified by PID identity (DF 17717 SIGKILLed, Xvfb 6910 SIGTERM'd; ports 5017/8802 free; :117 socket gone). Flag from the track: the raw sample JSONL files (~11 MB) were deliberately left uncommitted and untracked in the worktree; `evidence.jsonl` is the committed record — the files live at `proof/focus-jumps-are-resets/samples-*.jsonl` in the track worktree, which is left in place per convention. | **Merged (gate) — nothing to deploy (proof-only, answered question).** |
| `824f01b` (branch `track/labor-token-guard-labor-toggle`, rebased as `track/labor-token-guard-labor-toggle-rebased`, **merged `2389ab4`**) | **Labor-token guard: already implemented, re-verified live (2026-12-07).** Proof-only (2 files, no code change). Third stale-premise spawn this session (after planner-map-name-suspend-record and brews-held-worker-exclusion): the brief's job is already on `origin/main` at commit `003f258` ("labor-token-guard: fail fast on unknown labor tokens in labor_toggle") with its own proof at `proof/labor-token-guard/` — coordinator verified independently (`003f258` is an ancestor of origin/main; `_validate_labor_token` at `actions.py:3966`, called first in `labor_toggle` at line 4008, before any read or Lua call; `UNIT_LABORS` 83 names, fixture-grounded + pinning test; `_LABOR_ALIASES`; untouched Lua backstop). Rebuilding it would have duplicated merged work, so this track made no code change and re-proved the guard live with legs the first proof didn't have. Live proof (VM scratch :114 / RPC 5012 / HTTP 8797, clean base, 7 citizens, dwarf äs Oslanlumash id 5407), 13/13 checks pass (`verify.jsonl` in `scratch/labor-token-guard-labor-toggle/`): before-leg, reproduced live — direct `_run_helper(act_labor.lua, FARMING)` (guard bypassed) returns `(lua command):426: unknown labor: FARMING`; after — FARMING/FARMER/`plant` → `unknown labor '…' — did you mean PLANT?`; MINER → `did you mean MINE?`; XYZ → `Valid labors include MINE, CARPENTER, BREWER, PLANT, HERBALIST.`; non-string `42` → precondition naming the type. All ok=0, `error_kind: precondition`, 36–95 ms vs 7.7–8.3 s for real toggles. Distinguishability: valid labor + nonexistent dwarf → `no citizen matching 'No Such Dwarf'` (5,918 ms, a real read) — distinct from the unknown-labor and insane-dwarf refusals. Valid tokens land: BREWER on/off roundtrip (19→20→19 labors, fresh-snapshot verified) and MINE by-id roundtrip on Rakust Cattenaval id 5408. Journal 0 decisions; game still paused at end. Coordinator gate on the rebased tree onto origin/main `d628c4b`: suite **7514 passed, 2 skipped, 13 deselected, 1694 subtests** (379 s, zero failures — identical to the track's run; proof-only, no new tests); ruff clean; `proof/labor-token-guard-labor-toggle/` + SELF-REVIEW.md. Teardown verified by PID identity (daemon 29607, DF 27935, Xvfb 25849 all gone; ports 5012/8797 free; :114 socket gone). Scratch-start gotcha from the track (also seen by live-shrub): `reload_fort.launch_env()` returns no `LD_LIBRARY_PATH` from a worktree (deblibs live only in the main repo's `scratch/deblibs`), so the first start died on `libSDL-1.2.so.0`; fixed in the track's scratch script only by setting it explicitly from the main repo's deblibs. | **Merged (gate) — nothing to deploy (proof-only, already implemented).** |
| `2459be0` (branch `track/mark-consumed-trigger-idea`, rebased as `track/mark-consumed-trigger-idea-rebased`, **merged `3277d5c`**) | **Mark-consumed-without-job: no trigger found, answered question (2026-12-07).** Proof-only (9 files, no code change). No probe reproduced mark-consumed-without-job. All seven mechanisms in the brief's list are ruled out at stated exposures; best remaining hypothesis is a rare designation-sweep consumption (labeled a hypothesis, not a finding). The harness handling is right — `_plants_action`'s `mark_consumed` failure branch correctly reports a real, rare, unexplained game event — so nothing was fixed. Probe 1 — high-frequency watch (save `gen2-region7-00332-0-00334-06-21`, whole z=65 field, 498 polls over 312 s, 10,764 ticks, across the Limestone boundary at year_tick 201600): 0 unmark-candidates, 0 jobs at dead tiles, 0 boundary clustering. Exposure: 59,337 dead-shrub-seconds + 484,377 live-shrub-seconds. 4 dead rots all read as direct vanishes (no preceding unmarked-standing poll); 4 live→dead flips mid-season; all 1551 live unmarks were job-consumed. Two-tier polling was needed: full `probe_plants` costs 10.5 s (pure-Lua JSON encoder), so jobs were sampled every ~0.3 s and plants every 10th iteration. Probe 2 — save/reload: marks survived 5/5, job ids stable 5/5 (6334–6338, same pos), job count identical (1316) across quicksave + process restart + load-save. Side findings: `load-save` is title-screen-only from dwarfmode, and a save blocks the RPC server for tens of seconds (needs a 300 s timeout, not the 5 s default). Probe 3 — overlapping designations: re-mark clears nothing, chop over the same rect leaves shrub marks untouched (284→284), unmark/remark toggles exactly. Side finding for the coordinator: sterile-live re-measure was 0/1551 on this save, vs the sibling track's sterile CELERY on 334-07-15 whose retrial advanced 0 ticks in 240 s — their sterility reading may be a stuck-clock artifact; flagged, not concluded. The known instance's `exp2.log` is not on this VM (lived on Mikey's machine), so the instance was re-read from HANDOVER.md + code comments, noted in PROOF.md. Coordinator gate on the rebased tree onto origin/main `c5eb3ce`: suite **7514 passed, 2 skipped, 13 deselected, 1694 subtests** (310 s, zero failures — the track reported 7505 on its older base f7f3700; +9 tests from the teardown-default-live-worktree merge, direction safe); ruff clean; `proof/mark-consumed-trigger-idea/` + SELF-REVIEW.md (self-review pass, no findings requiring change). Teardown verified by PID identity (DF 27883 SIGKILLed, Xvfb 16577 exited; ports 5019/8805 free; :113 socket gone). | **Merged (gate) — nothing to deploy (proof-only, answered question).** |
| `c51adfb` (branch `track/insane-dwarf-other-selectors`, rebased as `track/insane-dwarf-other-selectors-rebased`, **merged `029fa68`**) | **Insane dwarves excluded from other selectors (2026-12-07).** `stress.rank_candidates` now excludes insane citizens (mood 5/6/7 Melancholy/Raving/Berserk, LP-21) the same way it excludes category 0. One fix covers all four planner call sites — rules 1b/1c, §11 labor wants, and the forge toggle. `idle.py` is behaviorally unchanged (pool already `_is_workable`-filtered). `docs/STRESS.md` §2.1 + wiring line and the 1b/1c comments updated. `slab._first_without_labor` now skips insane citizens (new module-local `_is_insane`, VG-49 drift test). With no sane candidate the chain falls through to the work step — the existing no-candidate behavior. `labor_toggle` item 3 needed no code — dd1141f already did it; re-verified live, not re-implemented. Three pre-existing tests pinned the bug (slab chain emitting `enable MASON on Logem Uzolònul`, Berserk) and were updated to the corrected behavior (chain goes straight to the mason build; ghost-naming assertions preserved on the build step). The finding that reshaped the track: VG-49's "Raving with category 2" is a **synthetic test fixture**, not a live dwarf. Both live insane dwarves are category 0 — Logem (129-07-03, stress 100000) and Fikod Mistêmseng (gen2 334-05-23, stress 54111, found by a targeted probe). So the planner selectors' exposure is **latent, masked by the category-0 exclusion** on every VM fort (decide() lists byte-identical before/after on both forts). The decisive live before/after is the slab selector: `_first_without_labor` on the live 129-07-03 record went **MASON/DETAIL → Logem (5073) before, → None after**. Sane control on the clean base: all 7 citizens ranked, MINE off→on roundtrip lands (19→18→19 labors). Coordinator gate on the rebased tree onto origin/main `42ab806`: suite **7533 passed, 2 skipped, 13 deselected, 1694 subtests** (368 s, zero failures — identical to the track's run); ruff clean; `proof/insane-dwarf-other-selectors/` + SELF-REVIEW.md (critic pass; caught and fixed a typo, a misplaced test block, and two wrong test comments before commit). Teardown verified by PID identity (all 10 lifecycle PIDs gone — 129-before daemon 21229 / DF 20461 / Xvfb 20448; gen2 daemon 23693 / DF 22918 / Xvfb 22901; 129-after daemon 34114 / DF 32898 / Xvfb 32869; clean daemon 38176; ports 5011/8796 free; :108 socket gone). Open items flagged in PROOF.md, not fixed — out of brief scope: same-class latent exposures (`stress.dig_allowed` counts an insane category-2 MINE holder as able; the planner's `_holders` counts count insane holders toward the want; `slab._has_labor` counts an insane holder) — taken as the next track (see below). Also: the LP-21 rule now exists in six copies (drift-tested where the pattern exists) — a shared helper is a bigger refactor, flagged not done. | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `3c58efb` (branch `track/brewable-units-reasons-kitchen-names`, rebased as `track/brewable-units-reasons-kitchen-names-rebased`, **merged `f4b2eb9`**) | **Stacks-led brew reasons + Kitchen names with in-stock units (2026-12-07).** `materials.brewable_plant_units()` (new, per-species); `planner._brewable_plant_units` delegates to it (duplicate killed). `planner._brew_stock_txt` / `_brew_short_why` now read e.g. "3 brewable plant stacks (12 units)", "0 brews affordable (1 stack, 1 held by queued/in-progress brews; 5u in stock)"; units-only fallback on old collects. `survival._as_context` gains opt-int `brewable_stacks` / `brews_affordable`; trend reason stacks-led + affordable when known. `assembler._kitchen`: "MUSHROOM_HELMET_PLUMP (12u)" / "(0u — none in stock)"; bare names when stocks unknown (never an invented zero); 8-name cap unchanged. Rule-2 brew, brew-short (critical/warn/death), and trend-critical reasons fixed; K1/K4 units-correct and unchanged; no decision, count, or cap changes anywhere. Verdicts, all live-proved on VM scratch (clean base region2-00125-04-01): stock-class split RIGHT (forbidding 12u/3 stacks moved the whole population, 0u/0 stacks, 3 forbidden; Stocks head read it correctly); Kitchen stale name WRONG, fixed (exclusion row kept naming MUSHROOM_HELMET_PLUMP after all 12u forbidden); live "8 brewable plants" UNPROVABLE, not wrong — no S2 journal/snapshot copy exists on the VM (world.db/journal.db are on Mikey's asleep machine); leading candidate the old units-first Stocks head line (stock could genuinely have been 8u at decision ticks, falling to 3u/1 stack by tick 64523 as brews consumed 2 stacks); planner/trend reasons and model self-echo ruled out as sources (History never renders reason text); what would prove it is documented in PROOF.md §1. Side finding: a brew yields 5 drink per unit in the consumed stack (plump drink 4→39 after stacks of 2u+5u brewed), not 5 per stack. Coordinator gate on the rebased tree: suite **7545 passed, 2 skipped, 13 deselected, 1694 subtests** (323 s); ruff clean; proof + SELF-REVIEW.md (one finding fixed before push: three comments misattributed live evidence to "live S2", corrected to "live scratch fort"). Teardown verified by the track (daemon 47377, DF 45832, Xvfb 45720 gone; check exit 0, ports 8795/5010 free, no :107 socket). | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `931eea8` (branch `track/ghost-slab-chain-stone-zero`, rebased as `track/ghost-slab-chain-stone-zero-rebased`, **merged `f53e153`**) | **Ghost-slab chain, one step down (2026-12-07).** Rule 4a was already fixed by merged `b8da10a`; the remaining hole was the other two `next_slab_step` call sites, still in the old form (no dig plan, no gates), going silent at stone 0: planner 1d2 logged "no slab route: stone 0u — no slab can be made and no mason's workshop built — the fort is lost" in the same tick rule 4a queued the slab dig (a contradiction, a false workshop claim, no unblock named); the assembler slab suggestion returned None at stone 0, so `suggest()` fell through to gather+brew / farm-plot — the exact wrong step the slab suggestion exists to prevent (S2 decisions 1435–1441). Fix, following the merged precedent: new shared `stone_dig.dig_gate()` — the single definition of the stone-0 dig gates (able miner, pick in play) + the §5 plan, used by both `decide()` (1d2, 4a, §5) and the suggestion; `ready` stays True when the gates pass even with no plan, so the no-site case yields the held diagnosis, not silence (caught by test during review). Gate computation hoisted above 1d2 (pure move); 1d2 passes the plan/gates and its stone-0 text now names the dig and the true gate blocker; rule 4a's outcome unchanged. `suggest()`/`assemble()`: the daemon's `dig_site` threaded through; at stone 0 the suggestion is the concrete dig (or the held diagnosis with no site); gates failing still falls through, as before. `slab.py`: docstring only. Checked and not holes: `affordances._slab` already names the dig unblock; an in-flight `ConstructSlab` job + stone 0 is covered by the generic §5 dig. Live proof, VM scratch (:112/5015/8800): S1 save 129-07-03 (Logem Raving, 11 ghosts, stone 0, no mason's) — baseline 3 ticks 1d2 in the old form, snapshot suggests gather+brew for a dwarf who will not drink; fixed 2 ticks 1d2 names the dig and the true blocker ("no miner able to dig — Logem … breaking point"), suggestion correctly unchanged (gates fail live — no able miner). S2 save 334-07-15 baseline tick: rule 4a queues `slab:dig` for Kivish Alåthudiz (merged fix intact). NOT proved live, stated in PROOF.md: the workshop-present variant (neither fort has a mason's workshop) and the gates-passing dig suggestion (no save presents dying-insane + drink in stock + able miner + stone 0) — both pinned offline. Coordinator gate on the rebased tree: suite **7564 passed, 2 skipped, 13 deselected, 1694 subtests** (388 s); ruff clean; 19 new tests (baseline check 8 failed, 1 passed — the stone-present control). Teardown verified by the track (teardown exit 0, check exit 0; baseline worktree removed; only recorded PIDs touched, no bare pkill). Follow-up flagged in PROOF.md, not fixed: the food branch of `suggest()` still doesn't route a dying dwarf to the slab suggestion — running as suggest-food-branch-slab-route. | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `bb41c35` (branch `track/insane-holder-counts`, rebased as `track/insane-holder-counts-rebased`, **merged `253ada4`**) | **Insane dwarves excluded from holder counts (2026-12-07).** All three holder-count sites fixed, live-proven: (1) `stress.dig_allowed` skips insane miners (reused the existing `_is_insane`, relocated above `dig_allowed`); `dig_block_reason` names the mood (Raving, insane) instead of the stress category when the worst holder is insane. (2) `planner.py` — `and not _is_mood_insane(c)` in the four `_holders` comprehensions (rule 1b, rule 1c, §11, forge); the §5 dig-gate `_mine_holders` unchanged (feeds `dig_allowed`, fixed at site 1). (3) `slab.py` — new module-local LP-21 copy (`_is_insane`, text-identical to the merged sibling block); `_has_labor` skips insane citizens; VG-49 drift test against planner's sets. `docs/STRESS.md` §2.2 updated to the corrected `dig_allowed` contract. 27 new tests (fail-on-base verified: 12 fail on the unfixed base; slab base/fixed pair checked directly — base `_has_labor` True + build step vs fixed False + toggle on 5407). Live proof on VM scratch (:108/5011/8796): Logem 5073 Raving cat 0 (129 fort), Fikod 4070 Raving cat 0 (gen2 fort). Site 1 latent-only (category-0 mask); sites 2/3 decisive on composed live records (1b BREWER toggle on Rakust Cattenaval 5408, 1c MINE toggle, slab MASON toggle on äs Oslanlumash 5407); `decide()` on both unmodified snapshots identical before/after. Sane control on the clean base identical, MINE off→on roundtrip lands (19→18→19 labors). Coordinator gate on the rebased tree: suite **7589 passed, 2 skipped, 13 deselected, 1694 subtests** (352 s); ruff clean. Gate interaction (real, reconciled by the coordinator, commit `c6b6913` on the rebased branch): the fix changed the ghost-slab-chain 1d2 legs — the sole citizen is insane, so the dig gate never passes in the genuine 1d2 shape and the four legs now pin the miner blocker ("no miner able to dig — Udil Sodelkosh is Melancholy (insane, takes no orders)") instead of the dig; behaviour verified coherent by a live probe on the gate tree (no `slab:dig`, no `slab:dig:held`, 1d2 row and `expansion:dig:held` agree; the false "no mason's workshop built" claim stays gone). Rebase conflicted in the three test files only (src merged clean) — resolved by keeping both sides' tests. Teardown verified by the track (final check exit 0 — daemon 61102, DF 60689, Xvfb 60674 gone, ports free). Out-of-scope same-class sites audited, not fixed: `idle._holders` (idle.py:342), `stress_relief._has_labor` (stress_relief.py:341), `suspended_job._labor_holders` (suspended_job.py:565), `military.py:877` (draft-blocking direction) — `stress_relief._has_labor` running as insane-stress-relief-has-labor. LP-21 mood sets now exist in TEN modules (verified by grep); the shared-helper refactor remains flagged-not-done. Disclosure: on the track's base, after the fix the slab chain emits a labor-toggle step for an insane dwarf when he's the lowest-id citizen lacking the labor, and `labor_toggle` refuses him named (dd1141f); the sibling's merged `_first_without_labor` fix completes that chain. | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `64bb6f2` (branch `track/suggest-food-branch-slab-route`, rebased as `track/suggest-food-branch-slab-route-rebased`, **merged `42ff7c8`**) | **Food branch of `suggest()` routes a dying dwarf to the slab step (2026-12-07).** The food branch of `suggest()` `continue`d past a breaking `dying_dwarf` with food in stock instead of routing to the slab step like the drink branch does — the exact wrong step the slab suggestion exists to prevent. Fix (`assembler.py` only): the food branch now tries `_slab_step_suggestion(state, sites, live=live, dig_site=dig_site)` first and returns it when non-None, `continue`ing only when it returns None — a line-for-line mirror of the drink branch in its post-merge form (with `dig_site` threaded through). No change to the drink branch, planner rules, or `_slab_step_suggestion`. 6 new tests in `TestSuggest` (stone-500 slab live + offline, stone-0 digs, stone-0 no-site held diagnosis, stone-0 mason-missing dig, stone-0 gates-fail fall-through); baseline check (src stashed) 5 failed, 1 passed (the gates-fail guard-rail); with the fix 6 passed. Mid-task rebase: origin/main moved under the track (ghost-slab-chain-stone-zero merged `f53e153`); the track rebased onto `278229a`, resolved a tests-only conflict by keeping upstream's `_slab_stone_zero_state`/`_dig_site` helpers and three drink stone-zero tests, and re-added the food tests after them, reworked. Coordinator gate on the rebased tree: suite **7595 passed, 2 skipped, 13 deselected, 1694 subtests** (376 s); ruff clean (ruff format flags both touched files, but their HEAD versions flag identically — not the gate). Live leg on VM scratch (:113/5017/8801, S1 save 129-07-03, tick 204217 paused): 1 citizen (Logem Uzolònul, raving, stress category 0), 11 named ghosts, stone 0, drink 25, eat-now 325, no Kitchen, no mason's; attention has both halves, priority 0 (dying of thirst 60200, starving hunger 89912, both insane with stock in hand). `dig_gate` on the live summary: `ready False` with and without a §5 site ("no miner able to dig — Logem Uzolònul at breaking point"). Fixed and baseline `suggest()` byte-identical live (gather-brewing-materials suggestion), both live variants, identical again post-rebase with a dig site set — the food branch is reached live, attempts the slab route, gets None (gates fail), and falls through: the designed blocked-route behaviour. LIVE GAP, stated plainly in PROOF.md: no available save presents the slab-routing leg (dying-insane dwarf + food in stock + named ghost + dig gates passing); S1 has the dwarf, food, and ghosts but the gates fail; S2 334-07-15 has no dying-dwarf item (not re-loaded here). Routing pinned offline only. Two out-of-scope observations in PROOF.md: a transient ~5-min RPC wedge that recovered on its own, and the `last_living_citizen` item saying "0 ghost(s)" while 11 ghosts are listed. Teardown verified by the track (teardown exit 0 — daemon 12622 SIGTERM graceful, DF 10745 SIGKILL, Xvfb 10732 SIGTERM; check exit 0; 0 of 3 PIDs alive at handoff, ports 5017/8801 free, no X113 socket; the insane-dig-allowed track's DF pid 2431 never touched). | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `b5b3cfd` (branch `track/insane-stress-relief-has-labor`, rebased as `track/insane-stress-relief-has-labor-rebased`, **merged `fcec097`**) | **Insane COOK/construction holder does not count as hands for relief (2026-12-07).** `stress_relief._has_labor` now skips insane citizens (mood 5/6/7, LP-21) using the module's existing `_is_insane` — no new mood-set copy, no shared-helper refactor (stays flagged-not-done, per the brief). Closes the hole at all three call sites: the craft/kitchen construction-labor toggles and the meal COOK toggle. When no sane citizen qualifies, the step stays silent (existing no-candidate behaviour) instead of toggling the insane holder. `docs/STRESS.md` §2.5 records the corrected contract. 13 new tests in `TestHasLaborInsane`, including the VG-49 drift test. Baseline check: with `src/` stashed, 10 failures (7 test methods + 3 subtests of the direct table); the 5 passing methods pin conventions, not the fix. Coordinator gate on the rebased tree: suite **7608 passed, 2 skipped, 13 deselected, 1700 subtests** (334 s); ruff clean. LIVE GAP, stated plainly in PROOF.md: no available save presents the case — Logem (129 fort, id 5073, mood 6 Raving, stress 100000/0, CraftObject −73600 / EatGoodMeal −29440) holds BREWER/HERBALIST/MINE/PLANT only; Fikod (gen2 fort, id 4070, mood 6 Raving, stress 54111/0) holds MILLER + hauling only. Live `_has_labor` values identical before/after on all three forts (129, clean base, gen2). Composed decisive pair (Logem's live record + one labor token; sane 5407 äs Oslanlumash's live clean-base record; only the token staged): before → after at all four sites — meal COOK: `manager_order_create` (a meal nobody can cook) → `labor_toggle COOK on 5407`; craft MASON / craft CARPENTER / kitchen CARPENTER: `build_workshop` (no working mason/carpenter) → `labor_toggle` on 5407; insane-only COOK: `manager_order_create` → `None` (silent). Game stayed paused throughout; 0 decisions executed; live S2/year-run stacks never touched; neighbouring :116 insane-dig-allowed stack left running untouched. Teardown: three lifecycles (129, clean, gen2) on :118/5018/8803, each torn down; final check exit 0 (daemon 38110, DF 37528, Xvfb 37515 gone; ports 5018/8803 free, :118 socket gone). Caveats: one gen2-after verifier run returned a partial collect (0 citizens) and was discarded; the re-run completed cleanly (attempt 2, 25 citizens). Logem's live need focuses on this load (−73600/−29440) drift slightly from the 2026-11-30 fixture values — both deeply unmet, composed checks used the live-collected values. | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `1d1af22` (branch `track/insane-idle-holders`, rebased as `track/insane-idle-holders-rebased`, **merged `4bbe63f`**) | **Insane dwarves excluded from `idle._holders` (2026-12-07).** One-line fix in `idle.py` — skip insane citizens via the module's existing `_is_insane` — which fixes all three uses at once: `idle_hands_step`'s want gate (was staying silent when the only holder was insane); `_need_route` craft gate (idle.py:619) and meal gate (idle.py:653) — both were sending the breaking dwarf to queue work nobody could do; they now name the missing labor ("nobody holds STONE_CRAFT" / "nobody holds COOK"). No new LP-21 copy was needed (idle.py already had one); a VG-49 drift test against planner's sets was added. No shared-helper refactor, per the brief — now running as lp21-shared-helper. Out-of-scope sites untouched: `stress_relief`, `suspended_job._labor_holders`, `military.py:877`. 13 new tests: `TestHolders` (8, incl. VG-49 drift test), `TestIdleHandsStep` (3), `TestBreakingInterventions` (2). Baseline check: 9 of the 13 fail with the src fix stashed; the 4 that pass on base are controls/conventions. Coordinator gate on the rebased tree: suite **7621 passed, 2 skipped, 13 deselected, 1708 subtests** (382 s); ruff clean (ruff format flags both files, but base fails identically — pre-existing drift). Live proof on VM scratch (:120/5020/8804): 129 fort (Logem Uzolònul, 5073, mood 6 Raving, stress 100000/cat 0, sole citizen) — live `_holders` on HERBALIST/PLANT/MINE/BREWER read 1 before → 0 after; live `idle_hands_step` is None both phases (mass idleness can't fire with 1 citizen). Composed divergence (disclosed staging only: COOK/STONE_CRAFT token on Logem's live record, idle=True on five clean-base sane copies, needs on the breaking-dwarf copy): before → no step / "queue a stone craft… (idle, no craft queued)" / "order a meal… (idle, no meal queued)"; after → "enable COOK on äs Oslanlumash" (5407), "only 0 holder(s) (want 1)" and both gates flip to "nobody holds…". Compose pool cross-checked: a fresh clean-base collect reproduced the holder-counts track's `sane-citizens.json` exactly. Gen2 (Fikod Mistêmseng, 4070, Raving, Miller, holds MILLER + hauling only): all counts all==sane both phases; `idle_hands_step` None both phases (mass idleness fires 14/17, but BREWER/FISH wants are met by sane holders). Clean base: identical before/after on all counts and steps. STATED LIVE GAP: no available save presents the `idle_hands_step` divergence live (129: sole citizen; gen2: Fikod holds no counted labor; clean: no insane dwarf). The live divergence is the `_holders` count itself; the step divergence is pinned on composed live records, per the brief. Teardown verified by the track (final check exit 0: daemon 40004, DF 39673, Xvfb 39660 gone; ports 5020/8804 free; :120 socket gone; lifecycles 129 daemon 36592 / DF 35268 / Xvfb 35255; gen2 38930 / 38616 / 38603; clean 40004 / 39673 / 39660; neighbouring stacks :116/5016, :118/5018, :8803 daemon, DF 2431 in the insane-dig-allowed scratch left untouched; live S2 / year-run-336 never touched; 0 decisions executed; game stayed paused throughout). | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `a7537b0` (branch `track/insane-dig-allowed`, rebased as `track/insane-dig-allowed-rebased`, **merged `332fb26`**) | **Insane dwarf CAN be category >= 2 via failed mood — merged dig_allowed fix re-verified live (2026-12-07).** Question: can an insane dwarf (mood 5/6/7) be category >= 2 at all, i.e. is the `dig_allowed` exposure real or fully masked by the category gates (both live insane dwarves were category 0)? Live proof on VM scratch (:116/5016/8801, clean base region2-00125-04-01): E1 — classifier pinned live twice over (category >= 2 ⟺ stress level <= 24999; `getStressCategoryRaw` + `getStressCutoffs()`; mood-independent by construction). Corollary: VG-49's "Raving at level 50000 / category 2" fixture is NOT a reachable state (level 50000 reads category 0 live). E2 — stress route does NOT open the window: Äs Oslanlumash (5407) at stress ~100000 went Raving at tick 174893 after ~73k ticks (repeated temporary Oblivious breakdowns escalating), post-insanity stress stayed ~98500–99160, category 0 throughout, then died of thirst (predicted by the trajectory). E3c — decisive: calm dwarf Litast Aknûnònul (1700, stress 3842/cat 3) granted a real Fey mood via `strangemood -force`; his workshop was destroyed via the harness's own `actions.deconstruct_building` (the raw `dfhack.buildings.deconstruct` call was a silent no-op on a mood-claimed workshop — the `almost_deleted` flag is what removes it); he went **Melancholy (mood 5) at stress level 3291, category 3**, announcement tick 329300, stable for 5 polls. The game does NOT spike stress on mood failure. So an insane dwarf CAN be category >= 2, and the old category-only gate reads such a MINE holder as able — demonstrated live (True on the composed Litast+MINE record). Verdict: **YES — the gap is real, and the fix was already merged: RE-VERIFIED / ALREADY-IMPLEMENTED.** The fix is the sibling's merged `253ada4` (insane-holder-counts); this track fast-forwarded to it and re-verified it live (before/after legs: composed Litast+MINE True → False, `dig_block_reason` "Litast Aknûnònul is Melancholy (insane, takes no orders)"; composed + sane able holder → True / None). This track's own code: 2 live-grounded tests in `tests/test_stress.py` using Litast's reachable values (Melancholy, mood 5, level 3291, category 3). Coordinator gate on the rebased tree: suite **7623 passed, 2 skipped, 13 deselected, 1708 subtests** (399 s); ruff check clean (ruff format flags `test_stress.py` + `stress.py`, but base fails identically — pre-existing drift). Teardown verified by PID identity (no stack file survives in the worktree: DF 2431, Xvfb 2395, daemon 3657 all gone; ports 5016/8801 free; :116 socket gone). Disclosures: liaison meeting resolved via the harness's programmatic `dialogs.advance()`/`resolve_topicmeeting()` route (no keystrokes, no game-committing choice); the sibling track's merged tests still use the VG-49 level-50000/category-2 fixture — valid as a unit test of the exclusion logic, not a reachable game state. | **Merged (gate), tests-only — nothing to deploy.** |
| `127b2b5` (branch `track/insane-suspended-job-probe-origins`, rebased as `track/insane-suspended-job-probe-origins-rebased`, **merged `e7626f3`**) | **Insane holders excluded from suspended-job probe origins (2026-12-07).** The last audited same-class site: `probe_candidates` (`suspended_job.py:1765`) counted every holder via `_labor_holders` with no insanity filter, so a stuck job whose only idle holder was insane became a probe candidate and the daemon probed a path for a dwarf who takes no orders (wasted probe + misattribution risk). Fix: one predicate — the idle-holder comprehension now requires `not _is_mood_insane(h)` (the module's existing LP-21 copy, no new copy, no shared-helper refactor). Docstrings updated to "idle sane holder" (`probe_candidates`, daemon `_stuck_job_reachability`, the four `probed`-set contract wordings); the user-facing `not_taken` verdict strings deliberately left alone (they name every idle holder in the mixed case while the probe runs only from sane origins — substance stays true, disclosed in PROOF.md). `diagnose_job`'s "no worker" verdict audited and LEFT ALONE: the VG-49 dwarf-side check already makes it right (idle insane holder → `breaking_point` naming the dwarf; busy insane holder → no diagnosis, not a wrong verdict), pinned by 2 new audit tests. 6 new tests on composed live records (Logem 5073 Raving, live labors/stress; Fikod 4070 Raving, BREWER token the one staged field); baseline with src stashed: 4 probe tests fail, 2 audit tests pass. Coordinator gate on the rebased tree: suite **7629 passed, 2 skipped, 13 deselected, 1708 subtests** (352 s); ruff clean. Live proof on VM scratch (:118/5018/8803, 129-07-03, Logem Uzolònul 5073 Raving, stress 100000/cat 0, sole citizen, 57 unassigned GatherPlants jobs): game advanced 204216 → 208656 (delta 4440), all 57 jobs still unassigned; `probe_candidates` BEFORE 57 (every origin Logem) → AFTER 0; `diagnose_job` on live job 5757 `breaking_point`, identical on both trees. No decisions executed, no modals, no keystrokes. Process note: the scratch daemon's GUARD 4 re-pauses the game while its loop is paused, so the track stopped the scratch daemon to advance the clock (recorded in PROOF.md). Teardown verified by PID identity (no stack file survives in the worktree: Xvfb 48532, DF 48547, daemon 49150 all gone; ports 5018/8803 free; :118 socket gone). `military.py:877` re-checked, not a hole, untouched. | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code).** |
| `2d4c7eb` (branch `track/lp21-shared-helper`, rebased as `track/lp21-shared-helper-rebased`, **merged `ef311ec`**) | **One canonical insane check — LP-21 shared-helper refactor (2026-12-07).** The LP-21 rule (mood 5/6/7 = Melancholy/Raving/Berserk) existed as a separate copy in seven modules; now `moods.py` holds the one rule (`INSANE_MOOD_ID_TO_NAME`, derived `INSANE_MOOD_IDS`/`INSANE_MOOD_NAMES`, `is_insane(citizen)`, `insane_mood_name(citizen)`), and each local name is an import alias of `moods.is_insane` (idle, planner `_is_mood_insane`, slab, stress, stress_relief, suspended_job `_is_mood_insane`, ui). Import sites retargeted (daemon, survival's 7 deferred planner imports → 1 top-level moods import — moods imports nothing, so the deferral cycle is gone); constants/label readers unified (actions, affordances, stress `dig_block_reason`, planner/ui label helpers). Audit finding: all seven copies shared exact title-case semantics except idle/stress had no non-dict guard and raised AttributeError on non-dict input; canonical takes the five-copy behaviour (False) — the ONLY semantic difference, strictly safer. Trap found: `moods.py`'s pre-existing `_INSANE_MOOD_NAMES` was LOWERCASE (case-insensitive `detect_moods` use) — it was renamed `_INSANE_MOOD_NAMES_LOWER` and the canonical set is title-case. Stays copied, with reasons in PROOF.md: `store.py`'s lowercase reader (diagnosis strings, case-insensitive match), `detect_moods`' inline check (different question), the two int-only checks (actions 4150, affordances 743 — widening would change behaviour), and the pre-existing label-order split (planner/ui name-first vs moods/actions id-first, differing only on inconsistent records the collect never produces). 4 VG-49 drift tests replaced with import-identity tests; 14 new tests in `tests/test_moods.py`. Track suite 7622 passed, 2 skipped, 13 deselected, 1700 subtests; ruff clean. Live proof on VM scratch (:119/5019/8804, three forts): `decide()` byte-identical before/after on the live 129 snapshot (6 decisions, both dig variants), gen2 334-05-23 (7 decisions, 8 with dig site), and the clean-base control (3/5) — every `_holders`/relief/slab/`dying_citizens`/`detect_moods` read identical; the automated diff reports every step IDENTICAL except the two expected items (`baseline` predicate_notes, `predicates_non_dict` idle/stress raise → False). Game stayed paused; 0 decisions executed. Coordinator gate on the rebased tree: first suite FAILED on 1 test (`tests/test_idle.py::TestHolders::test_insane_moods_agree_with_planner` — a VG-49 drift test that landed on main with the insane-idle-holders merge, AFTER this track's base; it imports the now-deleted `planner._INSANE_MOOD_IDS`/`_INSANE_MOOD_NAMES`). Behaviour probed coherent on the gate tree (both aliases ARE the canonical helper; Raving → True, sane → False, non-dict → False); the coordinator replaced the test with the identity test in gate commit `dbf165b`, mirroring the track's own replacement in the other three files. Full gate suite re-run from scratch on the final tree: **7643 passed, 2 skipped, 13 deselected, 1708 subtests** (348 s), zero failures. Teardown verified by the track (check exit 0: 129 daemon 58455 / DF 56502 / Xvfb 56476; gen2 64300 / 62780 / 62767; clean 68450 / 68150 / 68137; ports 5019/8804 free; :119 socket gone) and by the coordinator via the stack file (check exit 0; all 9 PIDs gone). | **Merged (gate), NOT DEPLOYED — deploy on wake (daemon code, pure refactor, no Lua).** |
| `058ab82` (branch `track/live-shrub-sterility-residual`, rebased as `track/live-shrub-sterility-residual-rebased`, **merged `ebbeeca`**) | **Live-shrub sterility residual: no stable sterile class, no fix (2026-12-07).** Docs-only (`docs/ACTIONS.md` residual paragraph updated with the re-measurement; no harness code changed). The exp3 save is not on the VM (`gen2-region7-00332-0-00336-09-04` doesn't exist here); re-measured on the closest available save, `gen2-region7-00332-0-00334-07-15` (same region/fort, ~2 game-years earlier). Whole-field re-sweep: **0 residuals out of 1,584 live shrubs** (1,868 total, 284 dead); every live shrub got a GatherPlants job over +2,080 ticks to plateau. Of the 4 exp3 residuals: (39,48,65) and (106,68,65) hold **no plant at all**; (171,176,65) CRANBERRY and (173,179,65) CELERY are **fertile at normal latency** — jobs in one ~3 s burst, 309–312 ticks, vs 303–322 for same-species controls. No distinguishing feature: targets and controls are identical on every readable field (tile, growth timings — LEAVES always in season, FLOWERS/FRUIT out of season for both — water, traffic, biome, grow_counter, hitpoints). Two dump limits stated in PROOF.md: DFHack 0.47.05-r8 has no `plant.growths` field (timings live on the raw), and bitfield values don't stringify, so anonymous flag bits weren't compared. Transience confirmed: 8 of 14 historical residuals proved fertile on re-measure, 2 more are gone plants, 4 of the earlier 10 have no recorded re-measure — none stands as a known-sterile instance. Harness verdict: no timeout change, no new sterile-shrub branch; current behaviour (treat residuals as unknown) stands. Coordinator gate on the rebased tree onto origin/main `3e2b26a`: suite **7514 passed, 2 skipped, 13 deselected, 1694 subtests** (350 s, zero failures — identical to the track's run; docs-only, no new tests); ruff clean; `proof/live-shrub-sterility-residual/` + SELF-REVIEW.md (pre-push self-review done; caught and fixed one arithmetic error in PROOF.md's historical tally). Teardown verified by PID identity (daemon 6479 already gone, DF 5720 SIGKILLed cwd-verified, Xvfb 4460 gone; ports 5018/8803 free; :118 socket gone). Findings for the queue (all in PROOF.md): (1) duplicate-job corroboration — re-marking a jobbed shrub duplicates GatherPlants jobs (3,168 jobs for 1,584 shrubs); job counts must be read as distinct tiles. (2) Scratch daemons start with the loop RUNNING — `dfh.py start` doesn't pause it; must `POST /v1/control/daemon/pause` by hand (the track's ran 2 planner ticks before it caught it; audited in `journal.db` — no plant/gather actions in any daemon decision, so the sweep attribution is clean, but its tick cycle drove much of the sweep's tick advance and its `pause_guard` later fought the bursts; clean latencies are the daemon-down retrial3 figures). (3) The 334-07-15 save carries a pending liaison meeting that freezes the game even unpaused; the daemon's built-in dialog advance clears it (track resumed the loop ~2 min for exactly that, then paused again; resumed tick repeated tick 1's decisions, no plant actions). No keystrokes, no dialog code changed. (4) Worktree has no `scratch/deblibs` — launching DF from a worktree gets `LD_LIBRARY_PATH=None` and dies on `libSDL-1.2.so.0`; `start_scratch.py` now falls back to the main checkout's deblibs. (5) RPC handshake timeout: the 5 s default `DFHackClient` timeout trips when the game is busy creating jobs; scripts here use 30 s + retry. `pkill -f <pattern>` matches your own shell — kill by exact PID. | **Merged (gate) — nothing to deploy (docs-only).** |

Proof-only tracks (no code change, nothing merged): breaking-dwarf-proof
(1h/1g/1e0 fire on scratch; breaking dwarf never handed labor; relief
landed), survival-escalation-proof (ladder fires on eat-suspend rung
4×; SURVIVAL block never appeared; supply rungs never fired),
observation-layer-audit (inventory-only, 14 ranked findings — see
Queued), clothing-chain (garment leg proved end to end on scratch;
weave link broken — see Queued).

### A/B verdict — snapshot affordance layer (2026-12-05)

Design: same pristine save (`scratch/snapshot-affordance-layer/pristine-save/gen2-region7-00332-0-00337-04-08`, 337-04-08, drink 828, 32 citizens), same model (`deepseek-v4.1-flash` via Free Pi), same driver flags (`--days 2 --window 150`), same scratch DF (`:102`, RPC 5002). Only the daemon code differs: Arm A = main without affordances, Arm B = the branch.

| Arm | Code | Decision ticks | Attempt records | Futile (ok=0) | Rate | Failures |
|---|---|---|---|---|---|---|
| A2d (`/tmp/sa_armA2d.jsonl`) | main `377536f` | 2 | 12 | 4 | **33.3%** | farm 4/6: 3x MUSHROOM_HELMET_PLUMP on a sunlit plot, 1x BERRIES_PRICKLE wrong biome; plus one `build_workshop` timeout (`action_error`, not counted) |
| B2 (`/tmp/sa_armB2.jsonl`) | branch `34ec767` | 1 | 6 | 2 | **33.3%** | farm 2/2: MUSHROOM_HELMET_PLUMP on sunlit plots; plus one `build_workshop` timeout (not counted) |

B2's single decision is one `model_call`/`model_turn`/`clock_advance`; its second snapshot is the run-end snapshot, not a decision.

Not comparable, recorded so they are not confused with the above: the first A/B's Arm A (`/tmp/sa_armA_fixed.jsonl`, 48 actions, **26 ok=0 = 54.2%** by the ok=0 rule; 16 snapshots, 15 model calls) and its Arm B (`/tmp/sa_armB_fixed.jsonl`, 18 actions + 2 errors, 7 ok=0) ran before `90d23e8` (unpause flake → 502) and `37f600e` (false "short on drink"); both are superseded. The 40.5% figure from the earlier write-up is not reproducible from either artifact; by the ok=0 rule the pre-fix arm is 54.2%, not 40.5%.

Findings:

1. Futility is 4/12 vs 2/6, but the denominators are **2 decisions vs 1** — B2's 2/6 is one decision's worth of proposals. At n=1 this is **inconclusive on futility**, not evidence for or against the section.
2. The dominant failure family is farm, and the treatment arm still proposed the exact futile crop twice. Cause: the `farm` family reads `farm_plan`, the previous planner tick's season plan. With the planner loop paused there is no plan, so the family is omitted — the snapshot B2's model read had no `farm:` line at all.
3. Day-window arms are latency-bound, not decision-bound: one decision cycle spans ~9 game days at ~200 ticks/s (snapshot collection is ~37 s). A2d fit 2 decisions; B2 fit **1** (its 2-day window ended after the first decision; the second snapshot is the run-end snapshot). A futility comparison needs an equal decision count — a long enough day window plus the driver's `--max-ticks N` (a decision counter in practice) on both arms.
4. Prompt cost: the first-call model prompt grew +120 tokens (A2d 26,038 → B2 26,158); the snapshot text itself grew 1,369 tokens (16,223 → 17,592) and the calls are on different ticks, so +120 is not a controlled measure of the section alone.
5. What the section does prove live: the pristine snapshot renders 5 ready families and BLOCKED garments/slab/smelt/forge/charcoal with correct blockers and unblock steps (`/tmp/sa_b2_snap0.json`), and B2's model acted on them — it cited the stone → mason → slab chain, designated the deep stair as the unblock step, and its `manager_order_create` succeeded.

Disposition: **keep the mechanism and the section** — it is the requested information layer, its blocker text is correct wherever it renders, and the single treatment decision shows the model using it; the A/B is **inconclusive on futility (n=1)**, not a negative result. The farm family defect is fixed (`afda601`); the remaining farm gap is biome, which the light line does not cover. Next: re-run with equal decision counts (long window + `--max-ticks N`) and add the biome detail before making any effect claim. Do not re-run day-window arms for this comparison.

### A/B re-run — equal decisions (2026-12-05, track `track/affordance-ab-rerun`)

Design: same pristine save (`scratch/snapshot-affordance-layer/pristine-save/gen2-region7-00332-0-00337-04-08`, 337-04-08, drink 828, 32 citizens, start tick 109713 both arms), same model (`deepseek-v4.1-flash` via Free Pi), same driver flags (`--days 60 --window 150 --max-ticks 5`), same scratch DF (`:102`, RPC 5002), fresh state dirs per arm. Both arms on the same branch code; the ONLY rendered difference is the section: Arm A runs the daemon with `DFH_NO_AFFORDANCES=1` (new switch, `assembler.py`), Arm B with the section on, including the new farm biome line (an above-ground crop must also grow in its plot's biome; plots in one fort can sit in different biomes — plot #3 is BIOME_MOUNTAIN while plots #8/#14 take prickle berries — so do not guess a crop, run the farm task). 5 decision ticks each; both ended `max_ticks reached` (the 60-day cap never bound).

| Arm | Code | Decision ticks | Attempt records | Futile (ok=0) | Rate | Failures |
|---|---|---|---|---|---|---|
| A — control (`proof/affordance-ab-rerun/armA.jsonl`) | branch, section OFF | 5 | 11 | 6 | **54.5%** | farm 3/6, all biome (MOUNTAIN ×2, SWAMP_TROPICAL ×1); dig 3/4 |
| B — treatment (`proof/affordance-ab-rerun/armB.jsonl`) | branch, section ON + biome line | 5 | 7 | 1 | **14.3%** | dig 1/5; farm 0 proposals |

Findings:

1. Farm: the treatment arm proposed **zero** `set_farm_crop` (vs 6 in control) and used `task:farm` twice, citing light/biome in its reasoning. The guessed-crop failure mode is gone in this sample. In control, tick 3 even shows the exact generalization the line targets: "FINGER_MILLET was just proven to grow in this plot's mountain biome" — proven on plot #14, wrong on the mountain plot, failed twice.
2. `task:farm` itself failed twice in B (plot #3, MOUNTAIN — the plan truthfully finds no plantable crop there), counted under "other": tasks sit outside the pre-registered covered-families metric, as in the first A/B. The model did the sanctioned thing; the harness's plan is what fails, and its why doesn't name biome — follow-up candidate (see SELF-REVIEW.md).
3. Dig 4/3 → 5/1 is NOT attributed to the section (n=5/arm; the dig line only says ready).
4. Prompt cost: first-call **+637 tokens** (25,596 → 26,233, same start tick, same code, section on/off) — the controlled measure; the old +120 was across different ticks and is superseded.
5. Limits: n=5 decisions per arm is still small; proposal mixes differ (11 vs 7 covered); the treatment arm's overall ok=0 (7/14 vs 9/17) barely moved because failures shifted to tasks (`task:cook` 1, `task:farm` 2, `task:gather` 3 — the gather failures are the known cold-cache gap: no gather line in snap0).

Disposition: the section earns its keep on farm — the biome line plus the farm-task pointer eliminated guessed-crop proposals in this sample. Keep the mechanism, the section, and the switch (it is the control-arm construction for any future A/B). Proof: `proof/affordance-ab-rerun/` (armA/B.jsonl, analysis txts, snap0s). Coordinator gate on the test-merge tree (identical to the merged tree): suite **6890 passed, 2 skipped, 13 deselected, 1506 subtests** (235 s); ruff clean; SELF-REVIEW.md on the branch. **Merged `e40a3a3`, deployed 2026-12-05 ~22:35 PT (daemon 2263345, fresh decision 2247).** Follow-ups: the farm plan's fallow `why` now names the biome (merged `8231629`) and the `task:farm` fix names it too (merged `ca19236`); the gather family cold-cache gap is fixed (merged `dc0aec9` — the A/B's dead-shrub re-gather is explained: `task:gather` anchors on shrubs[0], dead on this fort, and the refusal's remedy, the snapshot gather box, was absent); the token pin doesn't cover the new sentence (fixture has no fallow plot; pin stays 1490) — a test-improvement candidate. **2026-12-05 ~21:00 PT: track spawned** (`affordance-ab-rerun-brief.md`, worktree `/home/mikey/urist-worktrees/affordance-ab-rerun`).

## In progress — Phase 2 (VM-side, 2026-12-06 ~23:30 PT)

**Phase 2 in effect (parent order 2026-12-06 ~22:46 PT).** Development is back on the VM; his desktop is asleep. No live deploys until wake. One worktree per track; coordinator merges; scratch verification only, never the live fort. VM worktrees under `~/workspace/df-agent-harness-worktrees/`, VM scratch stacks under `~/workspace/df-agent-harness/scratch/`.

**Open local proposals:** `track/supervisor-user-units` (`c88eb9d`) is pushed and unmerged as of this record; merge, install and reboot are Mikey's decisions. `track/m1-pause-verify` (`94cf753`) is pushed and unmerged as of this record; merge and any live verification are Mikey's decisions — see Current state.

| Track | Brief | Worktree | Status |
|-------|-------|----------|--------|
| queue-wait-live-proof | `queue-wait-live-proof-brief.md` | `~/workspace/df-agent-harness-worktrees/queue-wait-live-proof` | MERGED `6ad9524` (proof-only, Phase 2 gate suite 7436 + 1 proven-environmental failure, ruff clean). Closes the stuck-brew-jobs live `job_queue_wait` proof; nothing to deploy. |
| quicksave-probe-guard | `quicksave-probe-guard-brief.md` | `~/workspace/df-agent-harness-worktrees/quicksave-probe-guard` | MERGED `a70e71e` (proof-only, Phase 2 gate suite 7445, ruff clean). Re-verifies + live-proves on VM scratch the probe-guard fix `fc3b702` (on main since Dec 3); S2 live proof + stall re-measurement still owed after deploy. |
| completed-ids-misbucket | `completed-ids-misbucket-brief.md` | `~/workspace/df-agent-harness-worktrees/completed-ids-misbucket` | MERGED `2457e4c` (Phase 2 gate suite 7497, ruff clean). `_completed_ids` keyed by (type, poll); live-proved before/after on VM scratch (pre-fix 41 completed with 8 dropped cross-type jobs counted completed; post-fix 31, all 9 dropped cross-type reuses vanished). NOT DEPLOYED — deploy on wake. |
| live-shrub-sterility-residual | `live-shrub-sterility-residual-brief.md` | `~/workspace/df-agent-harness-worktrees/live-shrub-sterility-residual` | RUNNING (spawned ~03:22 PT Dec 7). Sterile-shrub finding: 4/2,070 live shrubs stayed sterile with no known cause; re-measure the residuals, test the transience hypothesis, decide what it means for the harness (timeout decision stays separate). |
| hal-decider-worker-timeout | `hal-decider-worker-timeout-brief.md` | `~/workspace/df-agent-harness-worktrees/hal-decider-worker-timeout` | MERGED `2668366` (Phase 2 gate passed on the VM, suite 7437, ruff clean). NOT DEPLOYED as a daemon change — worker-side only, ships on next pull. |
| labor-token-guard | `labor-token-guard-brief.md` | `~/workspace/df-agent-harness-worktrees/labor-token-guard` | MERGED `9750820` (Phase 2 gate passed on the VM, suite 7427 + 1 proven-environmental failure, ruff clean). NOT DEPLOYED — deploy on wake. |
| insane-dwarf-labor | `insane-dwarf-labor-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-dwarf-labor` | MERGED `dd1141f` (Phase 2 gate passed on the VM, suite 7445, ruff clean). NOT DEPLOYED — deploy on wake. |
| snapshot-endpoint-live-proof | `snapshot-endpoint-live-proof-brief.md` | `~/workspace/df-agent-harness-worktrees/snapshot-endpoint-live-proof` | MERGED `6f154fa` (proof-only, Phase 2 gate suite 7453, ruff clean). Warm cache ~1 ms proven across 6 daemon restarts on VM scratch; in-flight 503 fail-fast proven 4/4; real finding: the ~50 s pre-tick window is unprotected (fetches barge, delay cache-warm up to +35.8 s) — fix track snapshot-pre-tick-guard running. Nothing to deploy. |
| snapshot-pre-tick-guard | `snapshot-pre-tick-guard-brief.md` | `~/workspace/df-agent-harness-worktrees/snapshot-pre-tick-guard` | MERGED `0ce26dc` (Phase 2 gate suite 7478, ruff clean). The snapshot route now 503s with `{"warming": true}` while the loop runs and no tick has recorded a snapshot yet; the dead `_first_tick_in_flight` flag is gone; eval_run anchor check waits out the warming window. NOT DEPLOYED — deploy on wake (daemon code). |
| brews-held-worker-exclusion | `brews-held-worker-exclusion-brief.md` | `~/workspace/df-agent-harness-worktrees/brews-held-worker-exclusion` | MERGED `ffdada2` (Phase 2 gate suite 7482, ruff clean). Tests-only: the named worker exclusion is REJECTED with proof (unsafe — under-counts a real brew when the citizen read hasn't landed, and the worker field is unreliable anyway); the double count was already fixed by the `43fd6b3` id dedupe, now pinned by 4 regression tests. Nothing to deploy. |
| scratch-bus-job-completed | `scratch-bus-job-completed-brief.md` | `~/workspace/df-agent-harness-worktrees/scratch-bus-job-completed` | MERGED `6d94ab5` (Phase 2 gate suite 7484, ruff clean). NEGATIVE, proof-only: the bus carries only rows the poller drained while running; a fresh state dir starts the drain at the watch log's current end (`drain_start_offset`), so pre-start completions are skipped by design. The feed's dual read already covers it. Nothing to deploy. |
| focus-jumps-are-resets | `focus-jumps-are-resets-brief.md` | `~/workspace/df-agent-harness-worktrees/focus-jumps-are-resets` | MERGED `41a4046` (Phase 2 gate suite 7514, ruff clean). ANSWERED QUESTION, proof-only: focus resets to exactly +400 on need satisfaction (Kib −20,925 → +397); decay law pinned; nothing in the harness treats focus as an increment. No fix. Nothing to deploy. |
| labor-token-guard-labor-toggle | `labor-token-guard-labor-toggle-brief.md` | `~/workspace/df-agent-harness-worktrees/labor-token-guard-labor-toggle` | MERGED `2389ab4` (Phase 2 gate suite 7514, ruff clean). ALREADY IMPLEMENTED (`003f258`), re-verified live (13/13 checks); proof-only, no code change. Nothing to deploy. Do not re-brief. |
| ghost-slab-chain-stone-zero | `ghost-slab-chain-stone-zero-brief.md` | `~/workspace/df-agent-harness-worktrees/ghost-slab-chain-stone-zero` | MERGED `f53e153` (Phase 2 gate suite 7564, ruff clean). 1d2 + slab suggestion now dig for stone at stone 0; shared `stone_dig.dig_gate()`. NOT DEPLOYED — deploy on wake. |
| teardown-8798-free-port | `teardown-8798-free-port-brief.md` | `~/workspace/df-agent-harness-worktrees/teardown-8798-free-port` | MERGED `927418a` (test-only, Phase 2 gate suite 7445, ruff clean). The teardown e2e test no longer hardcodes scratch ports; nothing to deploy. |
| mood-detection-announcement-type | `mood-detection-announcement-type-brief.md` | `~/workspace/df-agent-harness-worktrees/mood-detection-announcement-type` | MERGED `9fe2907` (Phase 2 gate suite 7453, ruff clean). Gap R3-P2-10 CLOSED (verdict TYPED): `moods.assess_mood_outcome` reads `announcement_type` first (CITIZEN_LOST_TO_STRESS 180 / BERSERK_CITIZEN 94, live-proved on VM scratch); text phrases are fallback only. No production caller yet — nothing to deploy. Follow-up spawned: day-events-insanity-kind (map 180/94 -> "mood" in the day-events feed). |
| day-events-insanity-kind | `day-events-insanity-kind-brief.md` | `~/workspace/df-agent-harness-worktrees/day-events-insanity-kind` | MERGED `a9d7200` (Phase 2 gate suite 7456, ruff clean). R3-P2-10 follow-up DONE: CITIZEN_LOST_TO_STRESS (180) and BERSERK_CITIZEN (94) -> "mood" in the day-events feed; map-only, nothing to deploy. |
| teardown-kill-by-port | `teardown-kill-by-port-brief.md` | `~/workspace/df-agent-harness-worktrees/teardown-kill-by-port` | MERGED `f6642a5` (Phase 2 gate suite 7468, ruff clean). Teardown now also stops a verified port listener when the recorded daemon pid is stale (same cwd/cmdline verification, foreign/live refusals, exit 3 kills nothing); live demo on the snapshot track's exact repro. AGENTS.md scratch-stack section updated in the same change. Nothing to deploy (tooling only). |
| stukos-fixture-discrepancy | `stukos-fixture-discrepancy-brief.md` | `~/workspace/df-agent-harness-worktrees/stukos-fixture-discrepancy` | MERGED `8e398a8` (Phase 2 gate suite 7468, ruff clean). Data-only: live-S2 Stukos thirst is 73909, not 74184 (74184 was the scratch fort's Stukos); no logic, nothing to deploy. |
| stocks-gloss-observe | `stocks-gloss-observe-brief.md` | `~/workspace/df-agent-harness-worktrees/stocks-gloss-observe` | MERGED `3c41f46` (Phase 2 gate suite 7469, ruff clean). The stocks line in observe.py render_text now carries the assembler head's audit #13 gloss (food total, edible raw as eat-now subset); rendering-only, nothing to deploy. |
| remark-duplicate-gather-job | `remark-duplicate-gather-job-brief.md` | `~/workspace/df-agent-harness-worktrees/remark-duplicate-gather-job` | MERGED `18dfe6c` (Phase 2 gate suite 7484, ruff clean). NEGATIVE, tests-only: the game dedups the duplicate itself (re-mark spawns a second job because the mark is consumed at spawn; the duplicate vanishes in the same poll window as the gather, 4/4 gathers). No harness change. Nothing to deploy. |
| craft-futility-journal-memory | `craft-futility-journal-memory-brief.md` | `~/workspace/df-agent-harness-worktrees/craft-futility-journal-memory` | MERGED `cff935d` (Phase 2 gate suite 7494, ruff clean). Journal-backed craft-futility block + count with a rewind guard; threshold (4) and engagement rule unchanged. NOT DEPLOYED — deploy on wake. |
| loop-detector-count-discrepancy | `loop-detector-count-discrepancy-brief.md` | `~/workspace/df-agent-harness-worktrees/loop-detector-count-discrepancy` | MERGED `3c60bcf` (Phase 2 gate suite 7497, ruff clean). ANSWERED QUESTION, proof-only: the ×16 vs 6 gap is an artefact (different snapshots, append-only journal); no defect. Nothing to deploy. |
| scratch-daemon-worktree-df-dir | `scratch-daemon-worktree-df-dir-brief.md` | `~/workspace/df-agent-harness-worktrees/scratch-daemon-worktree-df-dir` | RUNNING (spawned ~03:31 PT Dec 7). Audit #12 finding 5: `scratch_daemon.py` init refuses worktree DF dirs; fix the guard if it can distinguish a worktree dir from the live tree, or document the workaround as the supported path. |
| ghost-slab-stone-zero | `ghost-slab-stone-zero-brief.md` | `/home/mikey/urist-worktrees/ghost-slab-stone-zero` | MERGED `b8da10a` (Phase 2 gate passed on the VM, suite 7426, ruff clean). NOT DEPLOYED — deploy on wake. |

**2026-12-07: the 16-item deploy is DONE (pull to `903cf09`, daemon 38421). The "awaiting deploy" labels in this paragraph are the wind-down record.**

Done, awaiting deploy on wake: edem-chain-gap merged `ea2da26` (NOT DEPLOYED — wind-down rule; live proof of the first re-suspend + resume-all owed opportunistically after deploy). ghost-slab-stone-zero merged `b8da10a` (NOT DEPLOYED — wind-down rule; deploy on wake). labor-token-guard merged `9750820` (NOT DEPLOYED — wind-down rule; deploy on wake). hal-decider-worker-timeout merged `2668366` (NOT DEPLOYED as a daemon change — worker-side only; ships when the repo on his machine is next pulled). queue-wait-live-proof merged `6ad9524` (proof-only; closes the stuck-brew-jobs live `job_queue_wait` proof, nothing to deploy). insane-dwarf-labor merged `dd1141f` (NOT DEPLOYED — wind-down rule; deploy on wake). quicksave-probe-guard merged `a70e71e` (proof-only; fix `fc3b702` on main since Dec 3 and in the live code via `6594e37`; S2 live proof + stall re-measurement still owed after deploy). teardown-8798-free-port merged `927418a` (test-only; nothing to deploy). mood-detection-announcement-type merged `9fe2907` (Phase 2 gate suite 7453, ruff clean; gap R3-P2-10 CLOSED, verdict TYPED — the mood/insanity detector now reads `announcement_type` first; no production caller yet, nothing to deploy; day-events feed follow-up running as day-events-insanity-kind). snapshot-endpoint-live-proof merged `6f154fa` (proof-only, Phase 2 gate suite 7453, ruff clean; warm cache + in-flight 503 proven across 6 restarts, pre-tick-window finding recorded — fix track snapshot-pre-tick-guard running; nothing to deploy). day-events-insanity-kind merged `a9d7200` (Phase 2 gate suite 7456, ruff clean; R3-P2-10 follow-up DONE — 180/94 -> "mood" in the day-events feed; map-only, nothing to deploy). teardown-kill-by-port merged `f6642a5` (Phase 2 gate suite 7468, ruff clean; teardown kills a verified port listener when the recorded pid is stale; live demo on the snapshot repro; tooling only, nothing to deploy). stukos-fixture-discrepancy merged `8e398a8` (Phase 2 gate suite 7468, ruff clean; data-only — live-S2 Stukos thirst 73909, not 74184; no logic, nothing to deploy). stocks-gloss-observe merged `3c41f46` (Phase 2 gate suite 7469, ruff clean; rendering-only — the observe stocks line now carries the assembler head's audit #13 gloss; nothing to deploy). snapshot-pre-tick-guard merged `0ce26dc` (Phase 2 gate suite 7478, ruff clean; the snapshot route 503s while the cache warms, closing the pre-tick window; NOT DEPLOYED — deploy on wake). brews-held-worker-exclusion merged `ffdada2` (Phase 2 gate suite 7482, ruff clean; tests-only — the worker exclusion is REJECTED, the `43fd6b3` id dedupe already fixed the double count and is now pinned; nothing to deploy). remark-duplicate-gather-job merged `18dfe6c` (Phase 2 gate suite 7484, ruff clean; NEGATIVE, tests-only — the game dedups the duplicate itself; no harness change, nothing to deploy). scratch-bus-job-completed merged `6d94ab5` (Phase 2 gate suite 7484, ruff clean; NEGATIVE, proof-only — the bus skips pre-start completions by design; nothing to rewire, nothing to deploy). craft-futility-journal-memory merged `cff935d` (Phase 2 gate suite 7494, ruff clean; journal-backed craft-futility block + count with a rewind guard; NOT DEPLOYED — deploy on wake). completed-ids-misbucket merged `2457e4c` (Phase 2 gate suite 7497, ruff clean; `_completed_ids` keyed by (type, poll), live-proved before/after; NOT DEPLOYED — deploy on wake). loop-detector-count-discrepancy merged `3c60bcf` (Phase 2 gate suite 7497, ruff clean; ANSWERED QUESTION, proof-only — the ×16 vs 6 gap is an artefact, not a defect; nothing to deploy). scratch-daemon-worktree-df-dir merged `f7f3700` (Phase 2 gate suite 7505, ruff clean; live DF tree resolved from the git common dir; tooling only, nothing to deploy). teardown-default-live-worktree merged `4ac2f56` (Phase 2 gate suite 7514, ruff clean; same fix for `teardown_scratch.py::default_live()`; tooling only, nothing to deploy). live-shrub-sterility-residual merged `ebbeeca` (Phase 2 gate suite 7514, ruff clean; NO STABLE STERILE CLASS, docs-only — no timeout change, no new branch; nothing to deploy). focus-jumps-are-resets merged `41a4046` (Phase 2 gate suite 7514, ruff clean; ANSWERED QUESTION, proof-only — focus resets to exactly +400; nothing in the harness treats focus as an increment; no fix, nothing to deploy). labor-token-guard-labor-toggle merged `2389ab4` (Phase 2 gate suite 7514, ruff clean; ALREADY IMPLEMENTED as `003f258`, re-verified live 13/13; proof-only, no code change, nothing to deploy). mark-consumed-trigger-idea merged `3277d5c` (Phase 2 gate suite 7514, ruff clean; ANSWERED QUESTION, proof-only — no probe reproduced mark-consumed-without-job; nothing to fix, nothing to deploy). insane-dwarf-other-selectors merged `029fa68` (Phase 2 gate suite 7533, ruff clean; `rank_candidates` + `slab._first_without_labor` now exclude insane citizens; NOT DEPLOYED — deploy on wake). brewable-units-reasons-kitchen-names merged `f4b2eb9` (Phase 2 gate suite 7545, ruff clean; stacks-led brew reasons, Kitchen names carry in-stock units, live "8 brewable plants" unprovable not wrong; NOT DEPLOYED — deploy on wake). ghost-slab-chain-stone-zero merged `f53e153` (Phase 2 gate suite 7564, ruff clean; 1d2 + slab suggestion now dig for stone at stone 0; NOT DEPLOYED — deploy on wake). insane-holder-counts merged `253ada4` (Phase 2 gate suite 7589, ruff clean; `dig_allowed` + planner `_holders` + `slab._has_labor` skip insane citizens; gate reconciled the 1d2 legs in `c6b6913`; NOT DEPLOYED — deploy on wake). suggest-food-branch-slab-route merged `42ff7c8` (Phase 2 gate suite 7595, ruff clean; food branch routes a dying dwarf to the slab step, live routing leg has a stated gap, pinned offline; NOT DEPLOYED — deploy on wake). insane-stress-relief-has-labor merged `fcec097` (Phase 2 gate suite 7608, ruff clean; `stress_relief._has_labor` skips insane citizens, live gap stated, proved on composed live records; NOT DEPLOYED — deploy on wake). insane-idle-holders merged `4bbe63f` (Phase 2 gate suite 7621, ruff clean; `idle._holders` skips insane citizens, live counts proved on the 129 fort; NOT DEPLOYED — deploy on wake). insane-dig-allowed merged `332fb26` (Phase 2 gate suite 7623, ruff clean; RE-VERIFIED / ALREADY-IMPLEMENTED, tests-only — the gap is real and the merged `253ada4` fix was re-verified live; nothing to deploy). insane-suspended-job-probe-origins merged `e7626f3` (Phase 2 gate suite 7629, ruff clean; `probe_candidates` excludes insane holders, live 57 → 0 on the 129 fort; NOT DEPLOYED — deploy on wake). lp21-shared-helper merged `ef311ec` (Phase 2 gate suite 7643, ruff clean; one canonical `moods.is_insane`, seven copies deleted, `decide()` byte-identical on three forts; NOT DEPLOYED — deploy on wake). edem-rebuild-restore merged `6594e37`, DEPLOYED daemon 4173086 (verified: fresh decisions 3458–3477 tick 386206). **At wind-down:** Year-run-336 driver DEAD (run_end 04:44:37 UTC, tick_no 58, game tick 162794, "model failed 5 ticks in a row" under 0731); daemon 3754188 + DF 3754082 + Xvfb:105 still up; resumable with --resume after wake — **superseded; see Current state for the live run and the 601-tick gap.** All his-machine scratch stacks verified DOWN except year-run-336's. Hal-diary-writer merged `59d29f6` (diary cutover still pending parent clearance). Freepi-fallback-alias gate STILL BLOCKED pending parent clearance. Run-review DONE (report in `hidden_files/run-review-2026-12-06.md`, 27.8 KB).

## Queued — every owed item, in priority order

Brief paths are under
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/`
unless noted. "Unbriefed" means no brief file exists yet — write one
from the cited evidence before spawning. Priority: deaths/survival
first, then model-effectiveness, then the rest (closure mandate:
merged, deployed, live-proved where owed, or explicitly closed with
the reason logged).

**Open proposals:** `track/supervisor-user-units` (`c88eb9d`) is a pushed, unmerged proposal as of this record; merge/install/reboot are Mikey's. `track/m1-pause-verify` (`94cf753`) is pushed and unmerged as of this record; merge and any live verification are Mikey's — see Current state.

### Observation-layer audit findings (ranked; #14 is a constraint)

| # | Item | Brief / status |
|---|------|----------------|
| #3 | History outcome 300-char cap cuts the verified-alternative tail | **DONE** — merged as `9adebb7` (see Implemented) |
| #8 | Snapshot never names a gather box except in the LOOP line | **DONE** — merged as `886fd9c` (see Implemented) |
| #2-general | diagnose.py brew/cook branches unreachable — route `queue_job` failures by `kwargs["job"]` | **DONE** — merged as `fcc9883` (see Implemented) |
| #4 | Loop detector keys on free-text rationale | **DONE** — merged as `2b522dd` (see Implemented) |
| #7 | Site hint: probe_site must name shrub/tree/sapling | **DONE** — merged as `dd251ae` (see Implemented) |
| Scoring-classify-death insanity order (from audit #1+#10 follow-up) | **DONE** — merged as `8ad833e` (see Implemented). `scoring.classify_death` checks "thirst" before "insane", so an insane thirst death still scores as "preventable" in evals. Fixing it means reordering the classifier's checks — a deliberate eval-semantics change, needs its own small track |
| Sterile-shrub gather timeout (from audit #7 finding 1) | **DONE** — merged as `ef5dcb6` (see Implemented). Root cause was dead shrubs (ShrubDead), not species/season |
| #9 | Live snapshot carries forbidden query-route pointers | **DONE** — merged as `5e82788` (track `6ef3137`, see Implemented) |
| #6 | resume_job/suspend_job invite a dwarf NAME (smallest) | **DONE** — merged as `91bcad1` (see Implemented) |
| #13 | Stocks "food N" gloss (smallest) | **DONE** — merged as `758ebf1` (see Implemented). First attempt c22e5606 died on a system execution-risk notice before any work; re-dispatched as b7333fa3 |
| #5 | Persistent loops never escalate | **DONE** — merged as `f10b24f` (see Implemented) |
| Cold-cache tick-1 Gather gap (from audit #8 finding 1) | **DONE** — merged as `fc19146` (see Implemented) |
| Death re-diagnosis (from scoring finding 1) | **DONE** — merged as `588f54a` (see Implemented). **Live-applied** by the coordinator 2026-12-05 ~10:29 UTC (4 rows rewritten in the live world.db, verified, idempotent) |
| #12 | needs:craft vanishing MakeCrafts job | **DONE** — merged as `44200c8` (see Implemented). Audit corrected its own premise: the jobs do NOT vanish (236/244 completed) — the loop was the neediest dwarf never gaining the labor while an incumbent made every craft |
| Planner-map gap for name-suspend/resume (from audit #6 finding 1) | **DONE — merged as `764f5c1` (see Implemented), DEPLOYED daemon 4089213.** A model-issued suspend/resume by NAME now records in `_eat_suspended` / `_construction_suspended` from `result.detail["unit"]` (route 1). A duplicate track (`track/planner-map-name-suspend-record`, spawned 2026-12-07 ~01:42 PT from this still-open Queued row) found the fix already on main, verified it independently (7 name tests pass, full suite 7456, ruff clean), and closed with zero changes — the Queued row was stale. Lesson: check the Implemented section before spawning from a Queued row. |
| #11 | Ghost item assumes mason's workshop exists | **DONE** — merged as `9d96e97` (see Implemented) |

### Model-effectiveness and follow-ups

| Item | Brief / status |
|------|----------------|
| Farm-root-cause-hunt (investigation) | **DONE** — merged as `c4dea55` (see Implemented). Verdict: the job completes, the plant is never created — game-side failure in the PlantSeeds job-completion step. Route (b) REA **DONE** — merged as `d37de22` (see Implemented): the completion needs a non-empty `job->items` vector AND the seed already in the plot's `contained_items` (TEMP) for the PERM flip; the farm path never uses `df.plant`. Route (a) UI struct diff still needs Mikey's keystroke-rule decision; H1-vs-H2 live trace still open |
| Farm-wait reachability (from farm-plant-guard finding 4) | **BLOCKED — not fixed, not merged.** The defect is real and was reproduced live: the driver-shaped farm call at the old 120 s timeout aborted while the daemon still had **6 live PlantSeeds jobs on plot #8** (a 180 s retry also outlived the task's appear+finish waits). The proposed fix (farm task default wait 480 s, farm-call budget 660 s, per-task route default) is code-complete and offline-tested on the **unmerged** local branch `track/farm-wait-reachability` (commit `837ab68`), but its post-fix live proof is not obtainable on the reloadable save tested: on the 05-02 save and its 05-28 continuation, with a live PLANT farmer (unit 544, Zuntîr) and the crop in the correct summer slot (`plant_id[1]=23`; 9 finger-millet seed items in plot #8), the crop set spawned **no PlantSeeds job** — 0 after the task's 60 s burst wait and 0 after 10 s of continuous unpause — and at 05-28 all five plots held **0 plants** (`probe_farm_plants.lua` ok, empty). With no live job to wait on, a call that waits >120 s and finishes cannot be produced, so no post-fix live proof exists. `proof/farm-wait-reachability/BLOCKED.md` on the branch records the routes and artifacts. The farm crop-set keystroke question (UI struct route) remains **flagged for Mikey**; nothing was decided or acted on. |
| Daemon poller can unpause the game under an in-progress task (from the farm-wait investigation) | **DONE — merged `c9af8c4`, deployed 2026-12-05 ~22:09 PT (daemon 2252908, fresh decision 2243, tick 279352). Mechanism CORRECTED: `EventPoller` never writes the pause flag — no poller restore exists, and no 20 s poller default exists (defaults: fast 6 / paused 10 / slow 60 / planner 30). The race that reproduces is the same class via the other writers (planner tick-end unpause + `paused_read` restores, task actions outside the daemon lock). Fix: pause-state ownership scopes (task/tick/action/snapshot) + `set_paused` write+verify under the daemon RPC lock + tick-end unpause skips while a task is in flight. Live before/after on scratch (pre: 1 distinct `_Fail` + farm 502, phase D `restore_undid_pause: true`; post: 0 `_Fail`, phase D `false`, both mechanisms seen firing live). Suite 6887 passed, ruff clean, 14 new tests, proof `proof/daemon-poller-unpause/`. The original symptom (repeated `set_paused(True): wanted True, got False` at `_wait_for_paused`, 01:19:54/01:23:08/01:24:07) stands; the poller-restore explanation is withdrawn. |
| Post-load announcement age freezes while paused, so the Space guard refuses forever (from the farm-wait investigation) | **QUEUED — recorded, not started**. Evidence (2026-12-06 scratch): after `load-save`, `space_recovery_guard` read `{allowed:false, blocked:'fresh-announcement', newest_age:5, now:(336,136768)}` while the game was paused; the age is in game ticks, which freeze while paused, so `unpause_with_guard` re-raised `wanted False, got True` (01:38:09) on every attempt. One manual Space unpause moved the clock and the guard then read `newest_age:36, allowed:true`. Candidate fix to scope later: age the announcement by paused wall time (or exempt the load announcement) and verify no modal is up, with live proof. **2026-12-06 check:** not the same root cause as the textviewer gate (`14fa81d`); in that track's live scratch run the guard read `newest age 4124` (stale) and fired, so this frozen-fresh case was not reproduced. The tick-end caller already recovers a fresh-announcement block via `_resolve_announcement_popup` (LP-17 capture+dismiss); the gap is the action wait's `unpause_with_guard`, which re-raises. **2026-12-05 ~21:00 PT: action-wait half CLOSED by `69657e1` (`b79964f`)** — the wait now recovers a fresh-announcement block through the LP-17 resolver instead of re-raising; the wall-time-ageing candidate is superseded by that route. Deployed 2026-12-05 ~20:48 PT (daemon 2175799); S2 live proof of a fresh-announcement recovery still owed. |
| _check_task_farm honest failure (from farm-plant-guard finding 3) | **STOPPED at scope, 2026-12-05 ~22:00 PT (track check-task-farm-honest-failure, no branch, no code).** No honest FAIL exists: the check is a pure function of (kwargs, before, after) and states carry no plants section; FAIL on seeds-consumed would false-fail successes (seeds-decrease + jobs-gone is exactly what a successful planting looks like), and downgrading to UNVERIFIABLE is the weaken-the-check the brief forbids. The false pass is currently unreachable in both live paths: the daemon never calls `_verify_task_postcondition` for farm (it returns `_run_farm_task`'s result directly), and the planner verifies only ok actions while the farm-plant-guard gates ok on `plants_found >= 1` — so the failure is already surfaced honestly where it matters (task ok:false, `farm_no_plant` journal event). Latent exposure only: direct `verify("task:farm", ...)` consumers and the offline test `test_farm_seeds_decrease_passes` (expects PASS). Bigger change owed: a plants signal in state (e.g. plot-scoped plant count in `observe.collect` built on `probe_farm_plants.lua`), with the REA `d37de22` question settled first — if the working farm path never creates a `df.plant`, a `world.plants.all`-based signal could never confirm success either. Coordinator decision owed: bigger change vs accepting UNVERIFIABLE for the seeds branch as the documented honest limit. |
| Diary-brew-completion-feed (investigation) | **DONE** — merged as `bc6351a` (see Implemented). The break was a day-attribution mismatch, not a missing feed: brew completions DO reach the feed under the right kind; the ledger spans into the next day while completions are day-exact |
| Diary stock-interval errors will shrink, not vanish (from diary-brew-feed finding) | Watch item. Catch-up observation can bleed a move up to a full planner tick past the ledger's next-day reach, and those will still fail honestly. The 336-05-12/05-13 GAP markers stay — the daemon does not backfill failed days |
| Scratch bus carries no job_completed rows (from diary-brew-feed finding) | **DONE — answered by `6d94ab5` (see Implemented), do not re-brief.** NEGATIVE, proof-only, by design: the bus carries only rows the daemon's poller drained while running; a fresh state dir starts the drain at the watch log's current end (`drain_start_offset`), so completions predating daemon start are skipped deliberately. The feed's dual read (bus + watch log) already covers it; nothing to rewire. The Queued row predated the answer. No track spawned on this item (coordinator check 2026-12-07 ~07:14 PT). |
| Reaction drink exists ~15 ticks before JOB_COMPLETED (from diary-brew-feed finding) | Note, no action. Trend sample at 155999 already read 105; event at 156014 — inside the fix's window either way |
| _stock_change_pairs only matches integer endpoints (from diary-brew-feed finding) | Trap for future repro authors. Claims built from float trend values ("87.0") pass vacuously. Use ints |
| Paused loop leaves the game running (from snapshot-endpoint finding 1) | **DONE** — merged as `f695948` (fix `8130e74`, branch `track/paused-loop-unpause`, see Implemented). The race is closed under the tick-end lock; live scratch proof on the real 336-04-13 fort. Deployed 2026-12-05 ~20:48 PT as part of `69657e1`. |
| POST /v1/control/quicksave timeout shape (from snapshot-endpoint finding 2) | **DONE** — merged as `d8a0b50` (see Implemented; track `f2effed`). Live: ack 0.001 s while the save ran 14.4 s; health busy during, clean after |
| Diary wound date-attribution (from diary-dwarf-form finding, d13ee23f) | **DONE — merged as `43866e6` (see Implemented)**. Track `diary-wound-date-attribution`, brief `diary-wound-date-attribution-brief.md`, spawned 2026-12-05 ~23:18 PT (backfill for the merged M1 end-diary track). The dwarf-form claims match dwarves first recorded wounded YESTERDAY (337-03-09 claimed 1 = Edëm Ulzesttulon first recorded 03-08; 337-03-21 claimed 2 = Etur Koloddom + Dodók Edëmathel first recorded 03-20) — the model counts the freshest `(first recorded DATE)` thread lines and drops the date. Open question: why, and whether the bare-count validator should require a date or names alongside a wound total. Update 2026-12-05 ~23:17 PT: `wounds_new_today` now EXISTS (M1 end-diary track, `9c0a376` — it sums wound_new diff counts); on the two checkable dates it is 0, so the d13ee23f conclusion stands (the claims still would not have been accepted as day totals). The track must use it, not duplicate it |
| Gather family absent on a cold cache (affordance A/B follow-up, `e40a3a3`) | **DONE — merged `dc0aec9`, deployed 2026-12-06 ~01:20 PT (daemon 2430594).** Diagnosis (pinned): NOT pre-`fc19146` — both `fc19146` and `ef5dcb6` are ancestors of the A/B code `69657e1`. The A/B arms ran with the loop PAUSED and the warm-up lives inside `_planner_tick`, which returns at once while paused — `_derive_gather_box` never ran in either arm (zero `gather_box_diag` rows). Fix: derive once per snapshot fetch in the route, loop-paused only. Live before/after on scratch: BEFORE no gather line; AFTER `Gather: gather plants at [181, 159, 65, 191, 169, 65] — 501 unmarked brewable shrubs there`, plus designate end-to-end (21 shrubs marked, 18 jobs, box re-derived moved). The dead-shrub re-gather is explained, not a handler bug: `task:gather` anchors on shrubs[0] (dead on this fort), the refusal fired correctly, its remedy was absent. Follow-up: dig-site tick-1 fix (`61f55a2`) has the same loop-paused limitation — merged `bab0413`, deployed 2026-12-06 ~02:20 PT (daemon 2489939). The poisoned empty-areas cache also affects the tick path's on-demand warms — merged `6fd35b0`, deployed 2026-12-06 ~03:05 PT (daemon 2539207) |
| M1 driver 120 s HTTP timeout (build-workshop-timeout follow-up) | **DONE — merged `cdb01ed`, NO DEPLOY (driver script only; see Implemented).** Fix landed: `ACTION_POST_TIMEOUT_S = 660` (600 s daemon build backstop + 60 s margin) for `do_action`/`run_task` only; control POSTs keep 120 s. Live before/after on scratch: BEFORE clothier `action_error: timed out` at 120.1 s while the daemon completed the build (bldg_43 built); AFTER `action` ok=true, 150.8 s wall, counted in `actions_taken`. Stuck control: stub daemon that never answers → timeout at 660.1 s, tick ends, run ends normally, exit 0, game paused. Follow-ups: Free Pi intermittently serves `deepseek/deepseek-v4-flash-0731` instead of the requested `deepseek-v4.1-flash-1017` (3 of 4 runs, tick-1 model calls burned 8192 tokens, no text, `model_failure`) — merged `dfc468d`, deployed 2026-12-06 ~04:22 PT (see Implemented; the PROOF.md §7 record is corrected there: run 4 tick 1 burned 6862 and DID return text); other workshops unmapped — merged `36f178b`, deployed 2026-12-06 ~07:35 PT (see Implemented) |
| Rejected diary entry texts are never logged (from diary-dwarf-form finding, d13ee23f) | **DONE 2026-12-09** — commit "diary: keep the rejected entry text in the journal" on `track/trade-caravan-leg` (UNMERGED, offline only). Premise was half stale: `write_ai_entry` already raised with the rejected text (`_rejected_entry_error`) and the daemon already journaled it, but that path was untested and the HAL route dropped the text — it returned the validator's message to the poster, wrote a GAP marker holding one line, and kept nothing in the journal. Fix: `diary.rejected_text_note` builds the bounded one-line note (failing sentence, else first 500 chars), shared with the writer's own error, and `POST /v1/diary/entry` journals it as a `diary_error` row. A stored entry leaves no rejection row. Tests: 3 for the note (sentence, capped excerpt, empty text) + the HAL route's reject-and-retain leg + the store-succeeds-no-row leg. Still unproven: no live rejection has passed through the new journal row (diary is paused on S2). Small, well-scoped, as recorded |
| Clothing-weave-reachability | **DONE** — merged as `714f06a` (see Implemented). Caveat: the proof moved forts mid-track (244 died, 243-12-18 backup used); the UpStair mechanism failed on the dying 244 fort (designations consumed, no job — miners depressed/dead) but works on the healthy 243 fort; documented in the commit message, not fixed in code |
| verify_dig false-positive for down-stair on an existing stair tile (from clothing-weave finding) | **DONE** — merged as `d569d81` (see Implemented) |
| Cloth-stockpile planner rule (from clothing-weave finding) | Deliberately skipped by the track. The weave itself proves thread reaches the fort level (weaver carries it to the loom); a stockpile would only make it persistent. The brief's mechanism list names it as an option, not a requirement |
| Dig-ok1 stone | **PARKED at wind-down 2026-12-07 ~07:35 PT — branch `track/dig-ok1-stone` @ `d3eb646` on origin (PARTIAL, no code changes).** Verdict: not a false ok — the (92,96,64) down-stair carves the soil room floor, which yields no stone by construction; `dig_to_completion` verified the terrain change honestly; merged `ab5fc24` does not cover this shape. Still open: up-stair ok=1 yet stone still 0 (unexplained); deep-room leg not run; HTTP tuple-key crash + deep_xy-restart hypothesis. See the Wind-down section for pickup steps. |
| GLM Tier 1/2 | **MERGED `3c11731` 2026-12-05 ~17:25 UTC — finish-line item CLOSED.** Reconcile-2 track (7c3235c7) completed: branch `track/glm-tier1-tier2-rebased-3` @ `092e1ce`, base origin/main `64db772` (main moved twice mid-track: 330b3e6 → 64db772 → 2654068; the pushed branch was not rebased again — merge previewed clean and verified with a throwaway test-merge `9ab37c9`: 6716 passed, ruff clean). Diff 18 files +1411/−54. Exactly one conflict (`events.py` at the 9752418 replay), resolved with `checkout --ours` (verified ours == main's `events.py` byte-for-byte) — GLM's attribution dropped, only the freshness hunks survive in `events.py` (+47/−0); outside `events.py` the rebased diff is content-identical to `497046b`. One forced deviation: GLM's reaction cancel test asserted the prefix rule; reworked to the full live announcement name ("Brew drink from plant") in `092e1ce`. Coordinator gate on the merged tree (`20f1a67`): suite **6716 passed, 2 skipped, 13 deselected, 1498 subtests**; ruff clean; catalog compact 43,212/43,300, headroom 88. Scratch proof (reconcile-2): cancel attribution PASS (`CustomReaction {queued 2, completed 0, cancelled 1, vanished 1}`), daemon + freshness PASS (`/v1/status` freshness block, age_s 17.5). Deploying now under standing approval. GLM stays rejected for live latency; decider/diary-writer models and the live FreeInference key untouched. **DEPLOYED 2026-12-05 ~17:30 UTC: new daemon pid 1655549, healthy, df_reachable; fresh decisions 1877 (llm ok=1) and 1878 (rule ok=1) at 17:33:29 UTC on the new code; `/v1/status` serves the freshness block live (`age_s` 30.4).** Live proof still owed after deploy: dig gate, stop() join, diary bound, cancel attribution at the next real live cancel |
| Year-tier | **RUNNING — track `year-tier-scoping`, brief `year-tier-scoping-brief.md`, spawned 2026-12-05 ~23:30 PT** (backfill for the merged farm-plan track; finish-line item). `r2-6-year-tier` (2446534) merged year tier as pure logic; what is owed is proving it live. Scope first: what counts as proven (anchor-only vs full 6-scenario matrix), driving route (M1 driver vs live daemon loop), a short pilot with measured pace — do NOT launch the full 336-day run in this track |
| Appoint incidentals | Unbriefed. remote-server.json allow_remote note; ui._screenshot xwd no-op on his machine; stale FREEINFERENCE_DEFAULT_MODEL comment in m1_driver.py ~75 |
| Planner brewable-units reasons + Kitchen name lists | **DONE — merged as `f4b2eb9` (see Implemented).** Stacks-led brew reasons + Kitchen names with in-stock units; live "8 brewable plants" UNPROVABLE, not wrong (no S2 journal/snapshot copy on the VM). NOT DEPLOYED — deploy on wake. |
| HELD-brews count (from brew-shortage handoff) | **DONE** — merged as `14ad01b` (see Implemented) |
| Stuck-craft job_13392 silencing rule 1f | **DONE — already handled, do not re-brief.** docs/PLANNER.md:320 and docs/STRESS.md:358 (both on main) record job_13392 as "already handled by the stuck-job suppressor, not this backoff" — a job that sits unworked and silences the rule is the suppressor's case. No track spawned (coordinator check 2026-12-07 ~05:35 PT). |
| Deaths-fort-attribution | **DONE — already fixed as `c562f1d` (see Implemented), do not re-brief.** `store.deaths` gained the `fort` column at write time (2026-12-04) and the diary feed filters deaths to the current fort, falling back to the year filter for unattributed rows. Verified 2026-12-07 by the coordinator (`git merge-base --is-ancestor c562f1d origin/main` passes; the `fort` column in `store.py` and the fort filter in `diary.py` are present on main). The Queued row was stale — the ~30 unit_death rows for units 10763–10781 predate the column. No track spawned on this item (coordinator check 2026-12-07 ~07:06 PT). |
| Ghost slab chain, workshop-present + stone 0 (from audit #11 finding 1) | **DONE — merged as `f53e153` (see Implemented).** The 1d2 + slab-suggestion legs of the chain now dig for stone at stone 0; workshop-present variant not live-proved (neither fort has a mason's workshop) — pinned offline, stated in PROOF.md. NOT DEPLOYED — deploy on wake. |
| Daemon task:brew guard in-flight gap (from held-brews finding 2) | **DONE** — merged as `4fc5dc9` (see Implemented). BLOCK proof is test-only (live BLOCK not achieved — fort ran out of plants); live proof owed at the next live task:brew call with in-flight brews held |
| Rotten plants counted as brewable (from daemon-task-brew-guard finding 1) | **DONE — already fixed 2026-12-05, entry was stale (corrected 2026-12-06 ~20:05 PT).** `stocks.lua` DOES exclude rotten/forbidden PLANTs from brewable stock: `add_mat` returns early on `it.flags.rotten or it.flags.forbid`, and `brewable_stacks` counts only unrotten/unforbidden plants, reported separately as `brewable_rotten_stacks` / `brewable_forbidden_stacks` (see `materials.py:506`); the Queued entry predates the fix. The stuck-brew legs still saw rotten-plant brew cancels because the STACKS were rotten at queue time on those backups — the filter counts them as not-brewable, it does not make them fresh. No track spawned on this item. |
| Cancellation misattribution in task:brew (from daemon-task-brew-guard finding 2) | **DONE** — merged as `17cce5a` (see Implemented) |
| brews_held transiently double-counts claimed-but-not-started brews (from daemon-task-brew-guard finding 3) | **DONE — already fixed 2026-12-05 as `43fd6b3` (id dedupe in `materials.held_count`), now pinned by 4 regression tests merged as `ffdada2` (see Implemented).** The worker-exclusion refinement is REJECTED with proof: it under-counts a real brew when the citizen read hasn't landed (flips the guard's safe direction) and the worker field is unreliable (`daemon.py:941`: jobs.lua reports `worker=None` even for a CLAIMED job). Do not re-brief it. |
| Stukos fixture discrepancy (from death-re-diagnosis finding 2) | **DONE — merged as `8e398a8` (see Implemented).** The comment was wrong; the stored S2 row was right: live-S2 Stukos thirst is 73909, 74184 was the scratch fort's Stukos. 5 files, +11/−9, no logic. |
| Dig-site tick-1 hole (from cold-cache finding 1) | **DONE** — merged as `61f55a2` (see Implemented). Finding 3 (`_sites_cache` / `_placement_cache` stay previous-tick) judged OUT of this change: the snapshot degrades to no site (never a guessed build), every build re-verifies at build time, and `_derive_sites` is the wedge-prone derivation (12+ min RPC wedge 2026-12-03) — moving it before the snapshot would put a wedged tick before any snapshot is recorded. Separate change, separate risk |
| Craft-futility block is in-memory only (from audit #12 finding 2) | **DONE — merged as `cff935d` (see Implemented).** The block + count are rebuilt from the journal at Planner construction (`loop_blocked`/`loop_unblocked` events); a rewind guard on the first live ticks clears exactly a rewound engagement. Threshold (4) and engagement rule unchanged; only the engaged block is durable (a partial 1–2 count stays lost). NOT DEPLOYED — deploy on wake. |
| Focus jumps are resets, not increments (from audit #12 finding 3) | RUNNING as focus-jumps-are-resets (spawned ~03:01 PT Dec 7). A craft sets the maker's focus to ~+380 regardless of depth. Explains Kib's unexplained +19k jump in the scratch run (same mechanism, non-craft route unknown) |
| Loop-detector count discrepancy (from audit #12 finding 4) | **DONE — merged as `3c60bcf` (see Implemented).** ANSWERED QUESTION, proof-only: artefact, not a defect — the audit's ×16 (live post-move journal, cumulative `loop_detected` with `goal=needs:craft`) vs the copy's 6 (unfiltered total from a stale pre-move snapshot, 0 of them needs:craft). `journal.db` is append-only; no rotation drops live evidence. |
| scratch_daemon.py init refuses worktree DF dirs (from audit #12 finding 5) | **DONE — merged as `f7f3700` (see Implemented).** `main_df_dir()` resolves the live tree from the git common dir; worktree DF copy passes, live tree refused from any checkout. Follow-up (`teardown_scratch.py::default_live()`, same flaw) also DONE — merged as `4ac2f56`. |
| teardown-default-live-worktree | `teardown-default-live-worktree-brief.md` | `~/workspace/df-agent-harness-worktrees/teardown-default-live-worktree` | MERGED `4ac2f56` (Phase 2 gate suite 7514, ruff clean). Same git-common-dir fix for `teardown_scratch.py::default_live()` (deliberately duplicated helper). Tooling only; nothing to deploy. |
| mark-consumed-trigger-idea | `mark-consumed-trigger-idea-brief.md` | `~/workspace/df-agent-harness-worktrees/mark-consumed-trigger-idea` | MERGED `3277d5c` (Phase 2 gate suite 7514, ruff clean). ANSWERED QUESTION, proof-only: no probe reproduced mark-consumed-without-job; all seven candidate mechanisms ruled out; best remaining hypothesis is a rare designation-sweep consumption. Nothing to fix. Nothing to deploy. |
| brewable-units-reasons-kitchen-names | `brewable-units-reasons-kitchen-names-brief.md` | `~/workspace/df-agent-harness-worktrees/brewable-units-reasons-kitchen-names` | MERGED `f4b2eb9` (Phase 2 gate suite 7545, ruff clean). Stacks-led brew reasons; Kitchen names carry in-stock units; live "8 brewable plants" unprovable, not wrong. NOT DEPLOYED — deploy on wake. |
| Scratch DF unexplained exit (from audit #12 finding 6) | Watch item. Scratch DF died in run 2 with no crash signature in gamelog, no OOM; daemon kept running. Planner-only change, died between ticks during normal simulation — worth a watch, not attributable to this change |
| _plants_action mislabels mark-consumed-without-job (from sterile-shrub finding) | **DONE** — merged as `5a78ec4` (see Implemented). Live proof explicitly closed as not achievable (rare outlier, 1 instance) — see the Implemented row for the coordinator call |
| Live mark_consumed demo needs a new trigger idea (from plants-action-mislabel finding) | **DONE — merged as `3277d5c` (see Implemented).** ANSWERED QUESTION, proof-only: no probe reproduced mark-consumed-without-job; all seven candidate mechanisms ruled out at stated exposures; best remaining hypothesis is a rare designation-sweep consumption (hypothesis, not a finding). The harness handling is right — `_plants_action`'s `mark_consumed` branch correctly reports a real, rare, unexplained game event. Nothing to fix. |
| Planner brewable-units reasons + Kitchen name lists | **DONE — merged as `f4b2eb9` (see Implemented).** Same merge as the brewable-units-reasons-kitchen-names track row above. |
| Re-marking a jobbed shrub duplicates the GatherPlants job (from plants-action-mislabel finding) | **DONE — answered by `18dfe6c` (see Implemented), do not re-brief.** NEGATIVE, tests-only: the game dedups the duplicate itself — re-marking spawns a second GatherPlants job because the mark is consumed at spawn, but the duplicate vanishes in the same poll window as the gather (4/4 gathers, never lingers). No harness change; nothing to fix. The Queued row predated the answer. No track spawned on this item (coordinator check 2026-12-07 ~07:14 PT). |
| Whole-field gather waits slow as the job queue grows (from plants-action-mislabel finding) | Note, no action. First-job latency 27–48s in the whole-field box, ~10–21s in the 50×50 box — poll overhead against a large job list, worth knowing for future sweep-style trials |
| S2-backup save drift (from plants-action-mislabel finding) | Note, no action. Save drifted since exp3 (2063 shrubs at load vs 2070 in exp3's snapshot; 2 of 4 residuals gone) — later tracks should not assume the exp3 snapshot is current |
| Live-shrub sterility residual (from sterile-shrub finding) | **DONE — merged as `ebbeeca` (see Implemented).** NO STABLE STERILE CLASS, docs-only: whole-field re-sweep found 0 residuals out of 1,584 live shrubs; 2 of the 4 exp3 residuals hold no plant at all, the other 2 are fertile at normal latency. No timeout change, no new sterile-shrub branch; current behaviour (treat residuals as unknown) stands. |
| insane-dwarf-other-selectors | `insane-dwarf-other-selectors-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-dwarf-other-selectors` | MERGED `029fa68` (Phase 2 gate suite 7533, ruff clean). `rank_candidates` + `slab._first_without_labor` now exclude insane citizens; VG-49's category-2 Raving is a synthetic fixture, planner exposure latent. NOT DEPLOYED — deploy on wake. |
| insane-holder-counts | `insane-holder-counts-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-holder-counts` | MERGED `253ada4` (Phase 2 gate suite 7589, ruff clean). `dig_allowed` + planner `_holders` + `slab._has_labor` skip insane citizens; gate reconciled the 1d2 legs in `c6b6913`. NOT DEPLOYED — deploy on wake. |
| insane-dig-allowed | `insane-dig-allowed-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-dig-allowed` | RUNNING (spawned ~05:35 PT Dec 7, backfill for the merged brewable track). The `dig_allowed` open item from the insane-dwarf-other-selectors merge: can an insane dwarf be category >= 2 and pass the MINE-holder gate? OVERLAP: `dig_allowed` is now fixed by the merged insane-holder-counts track (`253ada4`) — coordinator heads-up sent ~06:00 PT: re-verify live and close as re-verified/already-implemented if nothing further is found, or report any gap the fix misses. `_holders`/`_has_labor` stay with the insane-holder-counts track; LP-21 refactor out of scope. |
| insane-stress-relief-has-labor | `insane-stress-relief-has-labor-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-stress-relief-has-labor` | MERGED `fcec097` (Phase 2 gate suite 7608, ruff clean). `stress_relief._has_labor` skips insane citizens; live gap stated, proved on composed live records. NOT DEPLOYED — deploy on wake. |
| insane-idle-holders | `insane-idle-holders-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-idle-holders` | MERGED `4bbe63f` (Phase 2 gate suite 7621, ruff clean). `idle._holders` skips insane citizens; live counts proved on the 129 fort, step divergence on composed live records. NOT DEPLOYED — deploy on wake. |
| dig-ok1-stone | `dig-ok1-stone-brief.md` | `~/workspace/df-agent-harness-worktrees/dig-ok1-stone` | PARKED at wind-down 2026-12-07 ~07:35 PT. Branch `track/dig-ok1-stone` @ `d3eb646` on origin (PARTIAL, no code changes). Verdict: not a false ok — the (92,96,64) down-stair carves the soil room floor, no stone by construction. Still open: up-stair ok=1 yet stone still 0 (unexplained); deep-room leg not run; HTTP tuple-key crash + deep_xy-restart hypothesis. See the Wind-down section. |
| store-building-history | `store-building-history-brief.md` | `~/workspace/df-agent-harness-worktrees/store-building-history` | DONE — merged `1ccd55b` 2026-12-08, live-proved on VM scratch incl. demolished-building persistence; suite 7661. See RESUMED section. |
| m1-stall-counter-reset | `m1-stall-counter-reset-brief.md` | `~/workspace/df-agent-harness-worktrees/m1-stall-counter-reset` | PARKED at wind-down 2026-12-07 ~07:35 PT. Branch `track/m1-stall-counter-reset` @ `c2e7bf1` on origin. Bug REAL, fix applied, offline-proven (4 new tests, suite 7627 on its base, ruff clean). Still open: live before/after not run (before-run died at tick 1 on `_tick_rate` AttributeError; runner patched, not re-run). See the Wind-down section. |
| insane-suspended-job-probe-origins | `insane-suspended-job-probe-origins-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-suspended-job-probe-origins` | RUNNING (spawned ~06:37 PT Dec 7, backfill for the merged insane-stress-relief-has-labor track). The last audited same-class site: `suspended_job._labor_holders` as used by `probe_candidates` — an insane-only idle holder makes a stuck job a probe candidate (wasted probe + misattribution risk); also audits the `diagnose_job` :1255 use. `military.py:877` ruled OUT as a hole by the coordinator (draft block only ever applies to the insane dwarf's own drafting — harmless). |
| lp21-shared-helper | `lp21-shared-helper-brief.md` | `~/workspace/df-agent-harness-worktrees/lp21-shared-helper` | RUNNING (spawned ~06:45 PT Dec 7, backfill for the merged insane-idle-holders track). The flagged-bigger refactor: the LP-21 rule exists as a separate copy in SEVEN modules with VG-49 drift tests each; canonical home `moods.py`. Must prove behaviour unchanged (decide() byte-identical on both forts). |
| suggest-food-branch-slab-route | `suggest-food-branch-slab-route-brief.md` | `~/workspace/df-agent-harness-worktrees/suggest-food-branch-slab-route` | MERGED `42ff7c8` (Phase 2 gate suite 7595, ruff clean). Food branch routes a dying dwarf to the slab step; routing leg has a stated live gap, pinned offline. NOT DEPLOYED — deploy on wake. |
| Stocks gloss in observe.py render_text (from audit #13 finding) | **DONE — merged as `3c41f46` (see Implemented).** The observe stocks line now carries the assembler head's gloss; a new agreement test pins both renderings on the same fixture. |

### Gated / blocked / verifying

| Item | Brief / status |
|------|----------------|
| Screen-method-rebaseline | **DONE** — merged as `b67fcc8` (see Implemented). Coordinator decisions on the track's findings (2026-12-05): (1) ACCEPT_BAR stays 5 — S2 screens 4 at true 250y (below the bar) yet verifies at 6, so the bar is unvalidated at true 250y, but no marginal (1-3) seed has been verification-genned, so lowering it would be guessing; the next screen hitting 4 gets verification gens rather than being walked past. (2) 28-70 stays as the FLAG 1 precedent (judgment for entering verification, not a script bar) — its endpoints are fallback-era counts (S2 70, S3 28); true-250y accepted range is 4-55, full-history verified range 6-55; do not cite 28-70 as a measured range. (3) Trivial: the `screen_seeds.py` comment says the control was "measured independently four times" but lists five measurements — fix on a future touch. |
| Clear-other-regions-fort-saves | **DONE** — merged as `4dfdfe1` (see Implemented) |
| H9 merge-gate + pruner enablement | **MERGED `15b5ab3` 2026-12-05 ~22:45 PT; NO DEPLOY** (no daemon code changed). Timer installed and running (weekly Sun 04:00, dry-run only). First live deletion run is coordinator-owned, NOT due yet: the dry-run proposes 0 (whole population <7 days old). When it first proposes a non-empty list: review the exact `to_delete` list, run once with `--delete`, verify pinned/newest/crash-evidence survive, then arm the timer (add `--delete` to the service's `ExecStart` in the installed copy AND the repo copy, daemon-reload). |
| Quicksave probe-guard completion; H2 1800s step | `quicksave-probe-guard-brief.md`, `reliability-h2-1800-brief.md`. Probe-guard fix **DONE** — `fc3b702` on main since 2026-12-03, re-verified + live-proved on VM scratch (proof merged `a70e71e`, see Implemented). H2's 1800s step still waits on the S2 live proof + a re-measurement of the successful-save tick stall after wake |
| Stuck-job suppress v1 | **DONE — SUPERSEDED, already merged Dec 3 as `0b2678b` + `1b27066`** (see Current state). The reconcile track (spawned 2026-12-06 ~00:15 PT) found the v1 patch-identical on main, aborted its rebase cleanly, and closed the last open proof item instead: **U-1 proven on scratch** (brew ×2 @ Still #40, suspend one, the sibling completes — `job_completed` seq 40386, job 13285, CustomReaction, worker 12520, tick 112998). Live S2 journal holds 10 `job_suppressed` rows (Still #1/#25, all `not_taken`). No Implemented row: the Dec 3 merge predates the curated Dec 4–5 era table (and `0b2678b`/`1b27066` are regular commits, not merges, so they are correctly absent from the merge inventory). Follow-ups: registry-drop observation (v1.1 candidate); live S2 U-1 opportunistic |
| Reliability H7 | `reliability-h7-brief.md` |
| Watcher-install + supervisor repoint to S2 | `supervisor-s2-repoint-brief.md`. recover.sh re-installed urist-stack.target with the OLD region2 config; the S2 loop is MANUAL and a VM reboot would start the wrong fort |
| Phase 4 M3+M4 scoping | `error-surfacing-m3m4-brief.md` (also m5/m6, m8/m9/m10, phase1-m2, phase2-m7, phase3-m1 briefs exist). After the M1 proof |
| Typed IDs + semantic macros | **DONE — merged `6e81e9c`** (branch `track/typed-ids-macros`, HEAD `432f3ad`): prefixed IDs + `lock_door`; the branch tip is an ancestor of `origin/main`. |
| Logs cleanup | **DONE** — merged as `7406932`. `logs-cleanup-brief.md`. 54 eval log files tracked under logs/ despite .gitignore; untrack, verify with git ls-files |
| README architecture diagram | **DONE — already on main, no work needed.** Track 309d18d4 (spawned during wind-down, closed at the STOP) verified the README on origin/main `66f0d11` already contains the exact diagram in `## How it does it` (lines 43–61), landed as `9f383dc` ("README: add architecture diagram to How it does it", 2026-12-03, re-commit of `cec2bf0`). Shape re-verified against current code: MCP = 6 tools (`observe, act, query, catalog, wiki_search, journal`), driver↔daemon over HTTP (`GET /v1/snapshot`, actions posted), daemon↔DF over DFHack RPC, rule fallback = planner rule engine. ASCII, no render check needed. No worktree remains (created then removed by the track). Housekeeping: stale remote branch `track/readme-diagram` (`cec2bf0`, Dec 3) is now redundant — deletion needs Mikey's say-so, left in place |
| Affordance farm family absent in paused snapshots | **CLOSED** — fixed on `track/affordance-farm` (merge recorded at close): the farm family now derives the fallow plots' light from their z vs the surface (`ground_building_z`, no areas cache), renders on the paused-loop/HTTP path, and treats an empty plan as no plan content. Live before/after on 337-04-08 in the merge entry |
| designate_dig missing-box transport failure | **CLOSED — fixed on main `8effe74`** (`Dig: honour the snapshot's no-box designate_dig on the HTTP route`): the route maps the daemon's derived site into the box when the model omits it, and refuses a malformed derived site as a precondition. Found by affordance Arm A; not re-observed in the fixed-baseline arms (A2d/B2 passed boxes) |
| labor_toggle stale citizen names | **CLOSED — premise REFUTED** (track `labor-toggle-stale-names`, branch `track/labor-toggle-stale-names` @ `3abdde2`, proof `proof/labor-toggle-stale-names/` merged): the 3/4 ok=0 is unknown labor tokens, not stale names — the model proposed `FARMING`/`FARMER`, which are not `df.unit_labor` names; the farming labor is `PLANT`. All 5 failures across all A/B arms are `(lua command):426: unknown labor: FARMING/FARMER`; zero name failures; the snapshot never contained FARMING/FARMER. Scratch repro: exact replays fail identically, PLANT controls succeed and land on re-read, unknown-name control fails differently (`no citizen matching`). `labor_toggle` already resolves names fresh at action time, so no fresh-resolution fix applies. Follow-ups: (1) catalog fix DONE — merged `7c97652`, deployed 2026-12-05 ~21:45 PT (daemon 2229841, fresh decision 2236); `build_farm_plot` follow-up spawned as a track; (2) possible labor-token guard in `labor_toggle` (candidate, not built); (3) latent insane-dwarf pre-check/Lua mismatch (candidate, below). |
| Labor-token guard in labor_toggle (from labor-toggle finding) | **DONE — already implemented as `003f258` (see Implemented), do not re-brief.** `_validate_labor_token` (against the `UNIT_LABORS` 83-name enum) runs before the Lua call; re-verified live by track labor-token-guard-labor-toggle, merged `2389ab4` (13/13 checks). Verified 2026-12-07 by the coordinator (`actions.py:3966` + call site `:4008` on main). The Queued row predated the guard. No track spawned on this item (coordinator check 2026-12-07 ~07:14 PT). |
| Insane dwarves pass the labor pre-check but fail in Lua (from labor-toggle finding) | **DONE — merged `dd1141f` (see Implemented).** Python owns the sanity rule: `labor_toggle` refuses an insane citizen as a precondition naming dwarf + mood before any Lua call; `act_labor.lua` names an insane-only match instead of lying `no such citizen`; snapshot unchanged (LP-21). Live-proved on a VM scratch fort with a real Raving dwarf (Logem Uzolònul, mood 6). |
| _completed_ids cross-type 20-poll mis-bucket residual | **DONE — fixed by `2457e4c` (see Implemented), do not re-brief.** The entry now carries its type + poll and the bucket check uses it, so a different-type job reusing the id within 20 polls is no longer mis-bucketed as completed (live-proved before/after on VM scratch: pre-fix 41 completed with 8 dropped cross-type jobs counted completed; post-fix 31, all 9 dropped cross-type reuses counted vanished). The Queued row predated the fix. No track spawned on this item (coordinator check 2026-12-07 ~07:14 PT). |

### Explicitly NOT queued (do not pick up)

Removing `third_party/downloads/` (the two tarballs are the DF +
DFHack installers, tracked deliberately so a fresh clone runs) and a
public read-only mirror of the live fort / spectator (exposes the
live machine; out of scope). Both declined by Mikey.

## Live proofs still owed (opportunistic — do not manufacture)

- Real smelt on S2 (no smelter, no fuel, no ore — needs wood furnace
  → charcoal → smelter → mined ore first).
- Real forged item on S2 (forge step proven on scratch; weapon spec
  blocked — no bar to spec from, no guessing allowed).
- Artifact-dialog-gate: next real S2 artifact announcement.
- Survival-escalation ladder firing on S2 on a need the model keeps
  futilely "addressing" (ladder-futile-proposals track).
- Brewable-stock-truth: model gathering before brewing on the
  corrected in-stock vs gatherable picture (partial evidence:
  decision 1528 cites "only 2 more brews are possible").
- Daemon cumulative row: next live batch where a job id is reused and
  the second job's outcome is recorded in the daemon's accounting
  (fix merged `33639b1`, **deployed 2026-12-05 ~20:48 PT as part of
  `69657e1`** — live proof can now land; Phase A scratch proof already
  passed).
- Audit #1+#10: an insane death diagnosed as insanity, not supply
  failure.
- Breaking-dwarf response on S2 (scratch CLOSED).
- Farm: model following the suggestion + farm task planting it
  (planner half PROVEN, decision 943 FINGER_MILLET). **BLOCKED —
  planting proven NOT to work:** farming follow-through
  VERIFY-FAILED (42 jobs, 0 plants). Root cause FOUND 2026-12-05
  (see `c4dea55`): the PlantSeeds job completes but the plant is
  never created, game-side in the job-completion step; no harness
  fix is available until route (a) UI struct diff (needs Mikey's
  keystroke-rule decision) or route (b) REA on the completion code
  names the missing state. Live proof owed: a plant actually growing
  on S2, or the farm task failing honestly for the newly-named cause.
- Next real S2 crime (justice live proof).
- Next real S2 flood's drain (flood pocket isolation proved via
  flood_watch 4269).
- Dig-ok1 stone: stone dug and mason workshop built on S2.
- Clothing: weave completing / garment replacement on S2.
- Diary gap markers: next real failed S2 day must leave a marker
  (gap register R3-P2-1).
- Planner death diagnoses: next real death-by-thirst/hunger must
  produce the escalated planner response (`:death` goal key)
  (gap register R3-P2-2).
- M1 day re-mark proof — **NEGATIVE, recorded** (2 of 3 repeats; no loop
  line; see `proof/m1-day-live-proof/PROOF.md`).

## Known gaps and open questions
- **M1 pre-flight pause read starves behind the daemon poller (M1 day run finding, 2026-12-06):** with the default 10 s paused interval, a full collect (~37 s) holds `rpc_lock` and the driver's fresh `/v1/pause` read times out; the first M1 attempt refused `game not paused (paused=None)` at 02:17:06. Parking the intervals fixed the retry. Same lock-contention class as the poller-unpause row. Re-measured against the deployed poller fix and **MERGED `50baac6` 2026-12-05 ~23:15 PT; NO DEPLOY** (driver script only): the starvation was still present (the poller fix scoped ownership, not the read path) — fixed by the pre-flight pause-read timeout 15 → 120 s. Before: 5/20 natural reads starved, 3/3 inside a collect timed out; after: 0 starved, 3/3 `_preflight` passes inside a collect. Follow-up: run-end pause verification (`main()` finally, same 15 s) is warn-only and still unfixed.
- **M1 clock advance overshoots the day window (M1 day run finding, 2026-12-06):** the driver's `_advance_clock` unpaused for 1.803 s and the game ran 10,191 ticks (109773 → 119964) because the unpause window outlived the 150-tick target at ~120.9 tick/s; the one-day run ended at 337-04-16 and only had two re-mark chances. **MERGED `313b0d2` 2026-12-05 ~23:05 PT; NO DEPLOY** (driver script only). Slicing bounds the overshoot to one slice: worst window +17.3% pre-fix → +4.0% post-fix (10×150 total 1518/1500, +1.2%). Residual +0.7–4.0% steady overshoot remains; above ~200/s the slice bound degrades (server clamp only).
- **Brew `queue_job` "false block" on the 337-04-08 state — REFUTED; the real cause fixed (2026-12-06).** The M1 refusal was truthful at action time. The 120 s `build_workshop` (Clothiers bldg_43) wait ran the fort from tick 109773 to 119746 (M1 journal: `pause_guard` re-paused at 119746; newcomers at 119746), and the brew action at 02:28:50 ran against 337-04-16, whose snapshot has 0 brewable. On the pristine 337-04-08 state the same route accepts `queue_job brew x2` (jobs 13284/13285; need 3 ≤ 6 stacks / 8 plants / 4 barrels, 1 held). The real defect was the driver running the tick's remaining actions after the clock moved; fixed by the stale-plan guard in `scripts/m1_driver.py` (see Implemented). Proof: [proof/brew-false-block/PROOF.md](proof/brew-false-block/PROOF.md).
- **Live S2 crash and automatic recovery (2026-12-06 19:49:37 PT).** The live DF (pid 25808) aborted while the textviewer-recovery scratch proof was being written; the coredump `core.Dwarf_Fortress.1000.7dde52929e2d48089500b4fdf9461b30.25808.1796528977000000.zst` shows `SIGABRT`, with thread 1 in `rb_bug`/`abort` from `hack/libruby.so` — a DFHack Ruby-plugin abort, not the dialog path. The live daemon's next planner tick logged `could not connect to DFHack RPC at 127.0.0.1:5000` (journal row 7819); at 19:50:29 it logged `daemon_stopping`, failed the stop-time quicksave, and `daemon_stopped: graceful` (rows 7822–7825). **The user systemd supervisor** (`systemctl --user`, `urist-*` units — the system-level `systemctl` has no such units, which is why my first read missed them) relaunched DF **2132383 at 19:50:32**, reloaded `gen2-region7-00332-01-15` (337-07-18, paused, 46 citizens, drink 849, food 93), and started daemon **2133323 at 19:51:47** — after the textviewer fix merge `e7e5d74` (19:49:34), so the live daemon now runs the fixed gate. Health: `ok:true`, `df_reachable:true`, `busy:false`; ports 5000/8766 listen. I did not kill or restart any live process; live health read `df_reachable:true` at 19:48:01, one minute before the crash, and the scratch teardown named only scratch PIDs whose cwd was confirmed. The crash is not claimed as fixed by the textviewer change; the live stack simply recovered through its own supervisor. No live textviewer has appeared since the restart, so the scratch proof remains the fix's live evidence.
- **Live S2 stall diagnosis (2026-12-06 03:12Z, before the crash):** the live fort was at 337-07-18, tick 222241, paused True, focus `textviewer`; the cached snapshot and the journal's repeated same-tick decisions showed the loop running (`loop_paused:false`, `df_reachable:true`) but the game had not advanced for ~30 min. The health's `tick_stagnant` is a pause-gated detector, not a raw tick counter: it read true (1339 s) while the last pause read was unpaused and cleared to false (174 s) once a paused read landed — the fixed tick itself was real. The game was sitting on a full-screen textviewer, which blocks time. Journal gate rows 7536/7547/7552 show the cause: `ignore — report textviewer held; clock advancing with it up; baseline=none`; the dialog-tick baseline ages out between multi-minute ticks, so every sighting was a first sighting. **Fix merged `14fa81d`, now live via the supervisor restart:** a first sighting now engages the existing dismiss path; live scratch before/after in [proof/textviewer-recovery/PROOF.md](proof/textviewer-recovery/PROOF.md). The live stack is back at 337-07-18 (bullet above); no Escape is needed.
- **M1 end diary wound-count mismatch (M1 day run finding, 2026-12-06):** the model's end entry claimed 8 wounds where the feed says 31 and the validator rejected the POST (503), so the run has no diary entry. Same class as the existing diary wound-count follow-ups. **Spawned 2026-12-05 ~22:48 PT as m1-end-diary-wound-mismatch** (diagnose the mismatch mechanism first, using the rejected text the diary change now retains; fix only the side the diagnosis pins).
- **`build_workshop` timeout (M1 day run finding, 2026-12-06):** the action timed out at 120 s in tick 2; the model's later actions continued. **Spawned 2026-12-05 ~23:02 PT as build-workshop-timeout** (diagnose the timeout mechanism first; fix only the side the diagnosis pins; do NOT lengthen the timeout or weaken the stale-plan guard).
- **dfh status health quirk (zombie-track finding, out of scope):** `dfh status`'s `health` field still reflects whatever answers on the configured port, even from another state dir's daemon (SD2 status showed `health.ok:true` from the SD1 daemon while correctly reporting `running:false`). Pre-existing display quirk of shared ports — flagging, not fixing.
- **Scratch leftovers (zombie track, not deleted):** DF tree `/home/mikey/scratch-daemon-startup-zombie/df` (2.7 GB) plus logs/load scripts, and the two `~/.config/df-agent-harness-zombie-proof*` state dirs. Deletions need Mikey's say-so; left in place.
- **Direct-route tree-dig gap (horizontal-surface-dig finding, coordinator decision):** GLM Tier 1/2 is now MERGED (`3c11731`), so the route's `dig` action now goes through the `_dig_gate` — the check owed is to verify the direct route refuses a tree dig (scratch or live evidence), not to open a separate track for it now. The planner path (`dig_to_completion` → `check_dig_box`) was already covered by the tree fix (`3b08468`).
- **GLM reconcile findings (first reconcile track):** Xvfb :96 died mid-proof (socket gone, scratch DF spinning ~62% CPU, RPC handshake timeout) — recovered via pristine restore + Xvfb restart + DF relaunch; displays on this machine die silently. Reports drain on read: a second `collect(reports)` minutes later returns 0 — proof scripts must read reports immediately after the event. Brewable plants get eaten raw: pristine fort has 0 brewable stacks; gathered wild plants are eaten before the brewer claims the job (5 stacks gone in minutes); a brew whose reagents are eaten vanishes SILENTLY (no announcement) and is caught by the postcondition backstop, not the cancel scan — matches the brew-cancel v4 finding. Phase-1 502 (loop-live task race): POST /v1/tasks/brew 502'd when the loop was live — `_wait_for_paused` re-pause failed ("pause flag did not stick", Space fallback disabled) while the planner's tick held the game unpaused; known set_paused flake, pre-existing, not GLM; tasks work fine loop-paused. Daemon poller writes nothing while loop-paused on a fresh state dir: `world.db` snapshots stayed empty across 11 gather cycles — scripts must poll via direct `collect()`, not world.db, when the loop never ticked.
- **Daemon cumulative row (events-cancels finding):** **FIX MERGED as `33639b1`** (see Implemented). The brief's suspect (`_event_counted_ids`) was refuted — real cause was the id-only bus dedup key; the barrel genuinely completed and the direct detector's "vanished 1" was wrong. Scratch Phase A passed (both 13529 completions in the journal). Phase B literal delta-equality closed as unachievable by method (M7 residual). Residual findings queued: `_completed_ids` cross-type 20-poll mis-bucket + `unit_death:{uid}` same shape. Live proof owed: next live reused-id batch (needs a deploy first — wind-down holds deploys).
- **Scratch-driver notes (events-cancels finding):** heavy concurrent RPC drivers starve the daemon's polls; the daemon's `pause_guard` re-pauses roughly every 30 s while loop-paused, so drivers must re-assert unpause each round. Region5's reports tail still carries stale year-243 cancels from the brew track's session — harmless (baselined as seen).
- **Teardown trap (live-test finding):** killing the `./dfhack` wrapper PID does not kill the game — the orphaned DF survives. Kill the `Dwarf_Fortress` PID (cwd-confirmed); SIGTERM is ignored, SIGKILL is required. SIGKILL also leaves a stale X socket + lock (`/tmp/.X11-unix/X<N>`, `/tmp/.X<N>-lock`) that must be removed or the next start on that display fails. A mid-task service restart re-dispatched the track's loader exec, which is how duplicate scratch DFs arose — future tracks that see mystery extra DFs should check for that.
- **Cog's live row NOT rewritten (death-cause finding):** unit 14183 still carries 'unknown cause — last report: Bëmbul Libashuzol, Hunter has been found dead.' in the live world.db. Rewriting it needs the coordinator's separate re-diagnosis decision with a dry-run (same as the death-re-diagnosis apply). The 5 live "while insane" rows are confirmed: 4 rewritten by the re-diagnosis apply (ticks 135100519–135534464) + Udib (unit 13521, tick 135818732, after the apply) written natively by the Store's own classifier — no confirmation from the death-re-diagnosis track needed.
- **Wrong key still in scratch loaders (liaison finding):** the wrong `status.tick` key still lives in 6 loaders' `clear_liaison` (craft-toggle-no-citizen, farm-root-cause-hunt, noble-appointment-insane, plants-action-mislabel, rotten-brewable, sterile-shrub-gather) plus `plants-action-mislabel/proof.py:66` — untracked scratch, not committable. Those tracks should switch to `dialogs.clear_liaison_meeting`.
- **Trap for future tracks (liaison finding):** a copied DF dir bakes its RPC port in `dfhack-config/remote-server.json` (farm's copy = 5012) — a first launch listens on the baked port, not the intended one.
- **Diary wound-count validation (GLM proof finding 2):** **DONE** — merged as `b87b245` (see Implemented). Follow-ups: the dwarf-form class was investigated as track d13ee23f and **CLOSED — premise refuted, no code built**: the "newly wounded today" reading does not hold (337-03-09 claimed 1 vs feed 7, 337-03-21 claimed 2 vs feed 10 — newly-wounded-today is 0 on both by two feed-native signals plus a raw-SQL check; the claims match dwarves first recorded wounded YESTERDAY — a date-attribution failure, not a missing count). Do NOT queue a "newly wounded today" feed count. Rejected entry texts were not retained on the HAL path when that track ran (CLOSED 2026-12-09: `write_ai_entry` now raises with the text and the HAL route journals it via `rejected_text_note` — see the Queued row) — step 1 as literally written ("read the rejected entry texts") was unfulfillable; the track grounded the claim by rebuilding feeds instead. Two findings queued: (a) why the model counts yesterday's first-recorded arrivals as today's (date dropped from thread lines) and whether the bare-count validator should require a date or names alongside a wound total; (b) rejected diary entry texts are never logged — log the rejected text (or the failing sentence) in the diary_error detail so future investigations can read it. Retrospective feed rebuilds are polluted by the LP-14 modulo rule (year wrap pulls next-year samples into old-date feeds — T inflated 24→39 etc.; the live daemon never sees this, but old-date reconstructions are unreliable; the two 337-03 dates match exactly because no year boundary intervenes). The bare-count check only fires on number-before-keyword in one clause, so "the wounded count is down to five" passes unchecked even when the feed says 9. Evidence: recon scripts + DB copies in `/tmp/diary-wound-recon/` on Mikey's machine (ephemeral — `/tmp` does not survive a VM replacement; the numbers are in the track handoff in the coordinator log).
- **/v1/snapshot intermittent client-side failure (GLM proof finding 3):** **DONE** — merged as `2e6eb7f` (see Implemented). Root cause was the fresh collect (30–40 s on a mature fort), not the tick: 18 of 20 attempts timed out at 30 s on old code. Fix: cached answer labelled stale (`fresh:false` + tick + age), `?fresh=1` forces the old path. **Live proof OBTAINED at the deploy: 200 in 0.0018 s first try once the cache populated** (two earlier attempts right after resume timed out — no tick had completed yet, fresh path by design). Follow-ups queued from the track: (1) paused loop leaves the game running (candidate); (2) POST `/v1/control/quicksave` has the same timeout shape (candidate); (3) live daemon pid file — checked at the deploy, resolved as a misread (two stale pid files catted together).
- **Horizontal surface dig vanishes (GLM proof finding 1):** horizontal dig on the surface stone outcrop (3,95,50) vanishes within ~15s of unpausing (no job, no cancel, tile unchanged) — 5 reproductions, identical on base. Game-side, cause open. Down-stairs execute fine.
- **Daemon startup zombie (GLM proof finding 7):** a daemon that fails to start leaves a zombie + stale `daemon.pid`, and `dfh start` then refuses. Candidate (daemon startup robustness).
- **Port/display pressure (clear-other-regions finding 1):** at proof time displays :90–:95, :97–:102 were all in use and RPC 5000/5002/5020 were listening; the track used :96/5011, the only free pair it could confirm. Tracks should keep claiming distinct ports per the HANDOVER discipline — the free pool is thin.
- **Not fixed (clear-other-regions finding 3):** `navigate_to_embark_screen` still has no guard for a fort-bearing copy — the fix makes that unreachable via the two script callers, but a hand-launched DF on a dirty copy would still hit "Continue Playing" first. If a third caller ever appears, it must call `_clear_other_regions` first.
- **Same-heuristic exposure (brew-cancel finding):** **DONE** — merged as `d10f437` (see Implemented). Open finding: the daemon cumulative row is not fully reconciled (id-based `_event_counted_ids` memory may swallow a reused job id's vanishing — the barrel's outcome is absent from the daemon's feed; pre-existing corroboration-path interaction, outside the track's scope).
- **Silent job vanish (brew-cancel finding):** a workshop job whose reagents vanish while **unclaimed and the game is running** can vanish silently (no cancel announcement, no event) — seen live for barrel 13487.
- **Lua quirk (brew-cancel finding):** `dfhack.job.removeJob` returns true but doesn't remove the job from the world list in 0.47.05-r8; `dfhack.items.remove` unlinks from gameplay but items linger in `world.items.all` until GC.
- **Live test stale (verify-dig finding 2):** **DONE** — merged as `6e8bc3a` (see Implemented). Decision (a): the test was wrong, the gate is right; the test now digs the derived entrance (LP-1 pattern).
- **Watch item (verify-dig finding 3):** stair flip lag (~10 s observed) vs the 30 s claim timeout bounds the flip grace; a flip lagging >30 s would misreport as cancelled.
- **Udibendok note (verify-dig finding 4):** the 2026-12-02 "extension carve completed" claim (job 12924) was likely itself a premature ok=True from the old verify — the carve is real but lagged.

- **Six S2 citizens dead (4 children), 11 dead total** — six
  diagnosed thirst/hunger deaths (Goden, Mistêm, Avuz, Kib, Kadol,
  Stukos), 6 ghosts + 5 unburied corpses. Flag for Mikey, still
  unreported at last update — tell him at next report, not via the
  5-min cron. Mechanism known: thirst deaths = insanity (Stukos
  died melancholy with drink in stock); sane dwarves vermin-subsist.
- **Live child hunger deaths (Kib 54214, Kadol 57924) NOT
  reproduced** by sane starvation — open question.
- **Food/drink recovered and surging (2026-12-05 ~09:17 UTC):**
  drink 257, food 178 (was 205/73 at 08:52 UTC, 160/31 at the
  trough). Watch whether the recovery holds.
- **Farm feature broken end to end (VERIFY-FAILED 2026-12-05):**
  42 controlled PlantSeeds jobs, 0 plants ever grown; season,
  freshness, and slot-0 all ruled out. The planner's farm rule
  fires on a feature that grows no food. Guard merged
  (farm-plant-guard: task fails honestly when no plant object
  appears); root-cause hunt queued behind it.
- **"Pause flag did not stick" flake** on the designate_gather
  path, Space fallback disabled (decision 1518, one occurrence).
  Queue if it recurs.
- **diary_error 281** and counting (validation rejections; the
  validator is doing its job, diary still writes — diary-quality
  watch, not a crisis).
- **Catalog headroom TIGHT** — re-measure at every gate.
- **Scratch traps (audit #7):** loading an S2 backup immediately
  presents the outpost liaison meeting — force-pauses the game,
  clock frozen, TOTAL-JOBS 0 (looks like broken job creation).
  Clear with three rounds of `dialogs.advance()`; check
  `probe_focus` + tick movement before trusting any job-wait
  result. A tree's own tile reads shape WALL, not TREE — never
  match `"is TREE"` for trunk tiles; trunk footprints span tiles
  and centred 3x3 rects fail reachability (trunk tile unwalkable),
  so site search must try off-centre placements.
  `scripts/reload_fort.py::wait_rpc` hardcodes port 5000 — a scratch
  reload must not use it as-is; a `--df-port` parameter would remove
  the trap (audit #11 finding 2).
- **Gap register open items** (register lags the log — re-check
  each against the log before acting): R3-P1-1 (no building
  history in Store), R3-P1-2 (live wiki shells out to an external
  export), R3-P1-4 (diary quality bar has no automated regression
  protection),   R3-P2-5 (scoring milestones farm/trade always False —
  offline-closed 2026-12-09 on branch `track/trade-caravan-leg`
  `b910f94`, OPEN pending live proof:
  farm and trade now read their own verified action ok; mood was
  already the year-tier detector), R3-P2-6 (clean base is a single 19 MB gitignored copy),
  R3-P2-7 (plain-reboot survival unproven), R3-P2-10 (reports.lua
  has no announcement-type field — CLOSED 2026-12-07 by
  mood-detection-announcement-type, merged `9fe2907`, verdict
  TYPED; day-events feed follow-up running as
  day-events-insanity-kind), R3-P2-11 (suggestion
  rejection-reason audit trail, UNVERIFIED), R2-1 (loop detector
  intervention — M1 day still owed), R2-5 (trade-screen route),
  R2-6 (evaluation framework — day tier done, S2–S6 live twice
  each + two-year headline suite still open), R2-9 (clean-machine
  rehearsal), R2-10..R2-21 (breadth systems: military, hospital,
  wells/pumps, traps, flood, burrows, justice, moods, engraving,
  clothing, industries, farming/animal breadth — several since
  landed in part; check the log),   R2-22..R2-35 (Free Pi JWT expiry,
  stale-cache invalidation — R2-23 offline-closed 2026-12-09 on
  `track/trade-caravan-leg`, OPEN pending live proof, commit "daemon: drop the old timeline's
  caches on a rewind": the snapshot cache already had a 600 s max
  age, and what was still missing was the rewind path, which voided
  the diary and season records but left the placement, sites, moods,
  thread-reach, trade, nobles, ghosts, flood and last-snapshot
  caches naming the future the fort no longer had —   diary validator gaps, HARNESS_ROLE /
  MISTAKES tensions, step remainders, design-doc UNVERIFIED debt —
  AUDITED 2026-12-09 on `track/trade-caravan-leg` (commit "docs:
  settle the UNVERIFIED marks the code answers"): 5 marks settled by
  code (the `GET /v1/history` wiring, the season-boundary trigger,
  the run-end partial write, `GET /v1/trading` in TRADING.md §13.2,
  the absent `GET /v1/scores`), 542 remain and stay open for the
  reasons in `proof/unverified-audit/PROOF.md` — game behaviour,
  unbuilt routes, measurements, live-only bars) |, RA-1/RA-2/RA-3 (reopened by the uniform-bar audit:
  weather/combat duplication, stale "just arrived" baselines,
  _advance_clock transport exception), LP-13 (the Udibendok
  fort-survival emergency — historical; the fort fell, the stress
  protocol merged + wired + deployed + partially live-proved).
- **S1 and S3 are dead** (S1 fell 2026-12-02 ~21:05 PT, Fikod
  killed by a reanimated corpse; S3 fell ~21:53 PT, zombie
  outbreak). State dirs never reused. Mikey chose a new fort both
  times; restores declined.
- **Scratch-DF / memory watch:** 5 scratch DFs = crash #9's count
  (crash #9 hit at 7.08/7.9 GB with five scratch DFs). His machine
  was at 10.2 used / 5.7 available at 05:47 UTC. Tracks must check
  the live count before starting a scratch DF; S4/S6 gen DFs are
  transient and free their slots when generation finishes.
- **Process note (2026-12-05 ~06:50 UTC): dirty main checkout flag,
  investigated, NOT a track violation.** The 22:50 PT progress check
  found the VM main checkout dirty across the display-default files
  and flagged it as a track editing the main checkout directly. The
  coordinator investigated: the edits were the coordinator's own
  in-progress merge staging (`git merge --no-ff --no-commit` of
  `track/display-default`, staged, awaiting the suite result) — the
  track itself worked only in its own worktree
  (`/home/mikey/urist-worktrees/display-default`, commit `30da14b`).
  Evidence: merge `b4302f0` has parents `560a555` (main) and
  `30da14b` (track branch); the tree is clean after the commit; no
  track touched the main checkout. Mikey's direction that night
  (redo the work in the track's worktree, log the violation, keep
  the gate closed) therefore had no target — the work WAS done in
  the track's worktree and passed the full bar (suite 6412 green on
  the merged tree, ruff clean, critic read, scratch proof). Lesson:
  a dirty main checkout with staged changes and a MERGE_HEAD present
  is a coordinator merge in progress, not a track violation — check
  for that before flagging. Merge --no-commit windows are kept
  short.

## How to use this file (new AI)

1. Read this file — including "How to test and verify" and
"Running on Mikey's machine" below, which stand alone as the
test/verification procedure and the his-machine operating facts.
Then read the repo's `AGENTS.md` for the full uniform bar and
project layout (where it disagrees with this file, this file
wins — `AGENTS.md` is partly VM-era). 2. Read the coordinator log tail (it is the
   running record; timestamps run ~15–35 min ahead of real UTC —
   trust `date -u`). 3. Check `git log --merges` and the live
   daemon health before believing any status here. 4. If a status
   here contradicts the log or the live game, the live evidence
   wins — fix this file in the same change. 5. When you merge
   anything, update this file in the same change (maintenance rule
   above). 6. Never claim the model used information until a
   decision shows it; report the gap alongside the win.

## How to test and verify

This section stands alone. A new AI on Mikey's machine should be
able to gate and deploy from here without reconstructing anything
from the log. Where the repo's `AGENTS.md` disagrees with this
section, this section wins — `AGENTS.md` is partly VM-era (see
"Where AGENTS.md is out of date" under "Running on Mikey's machine").

### The uniform bar (Mikey, 2026-11-27 ~19:20 PT)

One consistent bar across all harness work. A thing is either
working, verified live against the real game with real mechanics,
or it is not done. No weaker pass for any area; every closed item
cites its proof. **A claim without proof stays open** — a code
reference, a commit hash, or a docstring is not live proof.

Any code change, minimum, all four:

1. **Live verification** against the real game with real mechanics
   (scratch fort — never the live fort; see below).
2. **The offline suite green**, with the EXACT invocation from
   `AGENTS.md` — copy it, do not paraphrase, do not improvise it:

   `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`

   Do NOT use `-k "not live"`: `-k` matching is case-insensitive,
   so "live" also deselects the scoring tests whose names contain
   "lives" (silently dropping 3 tests). The full suite takes ~6
   minutes. Worktrees have no `.venv` — run the suite with the
   main checkout's venv from the worktree dir.
3. **Pre-push self-review logged.** Before ANY push, the authoring
   agent re-reads the full diff as a critic — not as the author —
   and checks: every function taking untrusted input (model
   replies, HTTP bodies, Lua JSON) validates types; every error
   path ends the right thing (tick vs run, 400 vs 502); no
   duplicated blocks; no stale comments or docs; every new public
   endpoint has an OFFLINE test that hits it, not only a live
   test. Log the gate in the coordinator log for each push
   ("pre-push review done, no issues" or the findings). A push
   without the gate logged is a process violation. Any function
   parsing untrusted input gets a malformed-input test table
   (non-dict kwargs, non-list actions, prose-wrapped JSON, fenced
   blocks — and the same rule for HTTP body coercions and Lua JSON
   consumers as they are touched).
4. **Ruff clean** (`check` only; `format --check` flags
   pre-existing drift and is not a gate).

Also: **dig-now is NEVER an acceptable dig mechanism** (digging
goes through the harness's dig action with real designations,
verified live). **Everything through the harness API** — no UI
keystrokes or screenshots for game actions (embark and save-load
keystrokes are pre-game setup, quarantined — the only exception).
**Do NOT modify dfkit** (read-only reference at most). **Fix the
root cause, not the symptom; address the issue, do NOT sidestep
it** (do not route around `queue_job`, do not avoid workshop
jobs, do not make the model stop queueing jobs). **Test fixtures
encoding game values must be grounded in live-observed values,
not assumed** (a suite passing while sharing the code's wrong
assumption proves nothing). **A planner rule that queues a job
with no JOB_SPEC fails every tick** — gate-check every job name a
new planner rule queues against JOB_SPECS. **Catalog headroom is
TIGHT** (compact 43,131/43,200 at the last measure) — re-measure
on the rebased tree at every gate.

Git rules: fetch first; **never force-push**; never discard
commits; commit with tests; never `git add -A` (stage files by
name). Commits as nordicnode, `-c` BEFORE the subcommand:
`git -c user.name=nordicnode -c user.email=nordicnode@users.noreply.github.com commit`.
README is user-facing, NOT a changelog (no per-merge entries, no
VG/LP numbers) — checked at each gate. A track's checkpoint commit
can carry uncommitted-by-rule files — verify tracked-ness with
`git ls-tree origin/main <path>`, never `git ls-files`.

Live-loop invariants (do not change without Mikey's word):
decider `deepseek-v4-flash` on FreeInference (GLM tried and
reverted 2026-12-03 — too slow: median ~42s/call vs DeepSeek
1.3–2.9s); diary writing ON, diary writer explicitly
`deepseek-v4-flash`; thinking stays ON on decision calls;
max_tokens cap 8192, budget 90/75/15. **Single-consumer rule on
the live FreeInference key** — only the live daemon (plus the
reconciliation worker) uses it; tracks run pytest only and never
touch the key. FreeInference/Free Pi are dev-only providers; the
harness stays provider-agnostic.

### Scratch verification procedure

- **One worktree per track.** The coordinator merges; tracks
  never merge each other. A track owns its files only.
- **Scratch forts only — never touch the live daemon or the live
  fort, not even read-only live tests.** Live-target turns
  (deploy, live proof, any daemon/DF touch on S2) serialize
  through the coordinator, one at a time.
- **Scratch daemons start loop-paused** (`loop_paused: true`),
  and stay paused until the track explicitly resumes for a
  verification run.
- **Port / display discipline — claim distinct ports per track.**
  Two DFs on the same RPC port cause split-brain navigation
  (keys to one window, screen reads from the other DF) — this
  bit the S6 track on port 5005. Scratch daemons/DFs seen live:
  displays :91/:92/:93, RPC 5006/5009/5017, daemon ports
  8779/8787. Check what is already listening before starting
  yours.
- **Slot guard: 5 scratch DFs = crash #9's count.** Crash #9 hit
  at 7.08/7.9 GB with five scratch DFs up. Check the live count
  (and memory) before starting a scratch DF; code first, DF only
  when a slot frees. S4/S6 gen DFs are transient and free their
  slots when generation finishes.
- **Teardown at the gate** (finished tracks' scratch daemons AND
  scratch DFs must be stopped): daemon via the worktree
  `dfh.py stop --state-dir...`, SIGTERM the pid directly if the
  pid file is stale — **the daemon ignores SIGTERM, allow ~30s
  before SIGKILL** (TimeoutStopSec=180). DF by PID only via
  `reload_fort.kill_df`, cwd-confirmed SIGKILL — **DF ignores
  SIGTERM**. **Never bare-pkill a display server or a DF by
  name** — it matches by process name and kills every DF at once
  (it killed the main fort while targeting a scratch DF on
  2026-11-27). Never trust a pgrep/ps `-f` match whose pattern
  appears in the invoking command — verify via the listening
  port (8766 for live).
- **Verify against the live game, not a mock.** A mock or a unit
  test alone is not verification. For a scratch proof, cite the
  decision/event ids and the before/after state (stocks, jobs,
  ticks). Never claim the model used information until a decision
  shows it.

### Deploy procedure (standing-approved, 2026-12-04 ~14:59 PT)

Deploys need no per-deploy approval from Mikey. Deploy every
merge immediately. Standing limits still hold: no spending,
nothing sent/posted as him, no deletions without his explicit
say-so. All daemon HTTP calls are issued from his machine via
SSH (the VM cannot reach the daemon's HTTP port at all).

1. Record the max decision id in the live journal (python3
   sqlite3 on the S2 state dir's `journal.db` — the sqlite3 CLI
   is NOT installed on his machine).
2. Pause: `POST /v1/control/daemon/pause` with
   `Authorization: Bearer <token from ~/.config/df-agent-harness-scratch-s2/token>`
   (query-param token is rejected). ALL daemon HTTP calls
   (pause, health, resume, `/v1/pause`) go to
   `http://100.73.234.47:8766`, never `127.0.0.1` — the daemon
   binds the Tailscale IP only, and a 127.0.0.1 curl fails
   silently (`-s`, http=000), which cost the 2026-12-06 ~01:00 PT
   deploy one wasted pause attempt (nothing landed; the loop was
   never paused by it).
3. On his machine: `git pull --ff-only origin main` (his local
   `main` has no upstream), verify HEAD is the merge commit.
4. `systemctl --user restart urist-daemon.service` (user unit —
   see below). A supervisor restart after a crash/replacement IS
   a deploy of whatever HEAD is.
5. Poll `/v1/health` up to 10 minutes (cold daemon start takes
   ~1–7.5 min). After a crash recovery the daemon may stay
   INACTIVE — `systemctl reset-failed + start urist-daemon.service`.
   `loop_paused: true` persists in the state dir's `config.json`
   across restarts — a recovered daemon starts paused and needs an
   explicit resume POST; check every time.
6. Resume: `POST /v1/control/daemon/resume` with the same Bearer
   token. This is the ONLY way to resume — a `{"paused": false}`
   body to `/v1/control/daemon/pause` does NOT resume: the pause
   handler hardcodes True and ignores the body entirely
   (`routes_events.py`: `daemon_pause` → `_daemon_pause(ctx,
   handler, True)`, `daemon_resume` → `...False`). The 2026-12-05
   ~23:17 PT deploy's first resume attempt went to the wrong
   endpoint and left loop_paused true until the correct one was
   used. Verify a fresh decision landed on the new code (id
   above the pause max, ok=1) and zero new daemon errors.
   A tick in flight when the pause lands still completes and
   records decisions AFTER the pause (2026-12-06 ~01:00 PT:
   decisions 2319–2321 landed 08:53–08:54 from the old daemon's
   in-flight tick, 4–6 min after the pause) — so a fresh
   decision's TIMESTAMP must be after the resume
   (`daemon_loop_resumed`), not merely its id above the pause
   max. First post-restart decisions take ~4–5 min (cold start +
   full collect); a 90 s check showing nothing new is not a
   stalled loop (this deploy: fresh decisions 2322–2323 at
   09:03:58, ~7 min after resume, loop ticking throughout).
   (`daemon_events` kind `daemon_error` — 46 total, all pre-move,
   none since the move to his machine; quote it that way, never
   bare "46").

**2026-12-07 corrections (local Freebuff session).** (1) The pause 401 was not auth: the Bearer value was built with an inline `(cat …)` inside fish quoting, so the literal text was sent; one attempt also read the wrong state-dir token file. The documented path is unchanged: read `~/.config/df-agent-harness-scratch-s2/token` into a variable, then `POST /v1/control/daemon/pause` with `Authorization: Bearer $TOKEN` at `http://100.73.234.47:8766` (query-param token rejected). Not re-exercised this pass; no auth defect is indicated. (2) "Fresh decisions 3500/3501" is invalid proof: 3500 at 15:38:04.523Z and 3501 at 15:38:05.230Z both predate `daemon_stopped` at 15:38:05.247Z; the first decision after `daemon_started` 15:38:08.333Z is **3502** at 15:42:52.030Z (rule, ok=1). The pause never landed on that deploy, so there is no deploy `daemon_loop_resumed`; the 15:50:40/15:50:49 pause-resume is separate. When a pause does land, use timestamp-after-`daemon_loop_resumed`, not id-above-pause-max. (3) HAL's live decider state is in "S2 decider — canonical state" under Current state; the old "HAL is not a local worker" text is superseded.
7. Log the deploy in the coordinator log (pause max, pull HEAD,
   health poll time, new pid, NRestarts, resume, fresh decision
   ids) and report the live-proof status.

## Running on Mikey's machine

The live fort runs on Mikey's own machine, not the VM. The VM
stack is disabled and VM replacements no longer affect the live
fort. **Never reboot his machine.** His machine is his — code on
the VM, push to GitHub, run the game on his machine.

### Working directly ON this machine (local agent)

Everything above in this section is written from the VM
coordinator's point of view (SSH proxy route, HAL-activity.log,
"code on the VM"). A fresh AI working directly on Mikey's
machine does NOT use any of that. All paths below were verified
live on the machine 2026-12-05 ~18:00 UTC; do not copy them from
memory.

- **Work directly in `/home/mikey/urist`.** That is the live
  repo (origin `nordicnode/urist`) — no SSH proxy, no
  HAL-activity.log, no VM coordination. The VM copy
  (`~/workspace/df-agent-harness` on the VM) is just a copy, not
  the live repo: never treat it as authoritative, never merge
  from it without checking it matches origin/main first.
  **Pull before working:** at verification the local checkout
  was at `9da456d` while origin/main was `7406932` (a HANDOVER
  commit behind) — always `git fetch` and compare HEAD with
  origin/main before starting.
- **DF itself:** `/home/mikey/urist/third_party/df_47_05`.
  Launch with `./dfhack`, NEVER `./df` (`./df` runs vanilla DF
  with no DFHack loaded). Xvfb **:99** (unit
  `urist-xvfb-main.service`, pid 15920, running since Dec 4).
  DFHack RPC **5000** — verified live:
  `PROBE-OK df=v0.47.05 linux64 dfhack=0.47.05-r8`.
  The live game is pid 25808, cwd the DF dir, up 1 day 1 h at
  verification.
- **Start/stop the stack with the user units.** Unit files live
  in `/home/mikey/.config/systemd/user/`:
  `urist-stack.target` (active since Dec 4 08:36 PST),
  `urist-xvfb-main.service` (:99),
  `urist-df-main.service` (pins
  `gen2-region7-00332-01-15 --exact --force`),
  `urist-daemon.service` (port 8766, RPC 5000, S2 state dir).
  Use `systemctl --user stop/start/restart <unit>` — or the
  target for the whole stack. Never re-install units from the
  repo blindly: `recover.sh` once installed the old region2
  config. `fort-watch` stays OUT of the stack. Scratch
  displays have their own units (`urist-xvfb-scratch.service`,
  :98).
- **Reach the live daemon from the machine itself:**
  `http://100.73.234.47:8766` with the Bearer token from
  `/home/mikey/.config/df-agent-harness-scratch-s2/token`
  (0600 — never print the value). The daemon binds the
  Tailscale IP only: **`127.0.0.1:8766` does NOT answer**
  (verified). `/v1/health` needs no auth;
  `/v1/snapshot` needs the token and answers from the tick
  cache in ~1 ms (verified 200 in 0.001 s).
- **Check the live fort directly** in
  `/home/mikey/.config/df-agent-harness-scratch-s2/`:
  `journal.db` (decisions, daemon events),
  `diary.md` (the diary, incl. GAP markers),
  `events.jsonl` (event bus), `world.db` (trends, deaths,
  snapshots), `config.json`, `token`. All verified present
  (diary.md 888,914 bytes, journal.db 3.76 MB, world.db 329 MB
  at verification). Never query the live sqlite files in place
  for analysis — copy first (`sqlite3 .backup` or `cp`).
  `trends` is `(metric, tick, value)` in **world.db**;
  `daemon_events` has a `detail` column, not `message`;
  `decisions.at` is an epoch — use it, not id order, to tell
  what landed after a restart.
- **Run the offline suite from the local repo:**
  `/home/mikey/urist/.venv/bin/python` (Python 3.14.10,
  pytest 9.2.0, verified) with the exact AGENTS.md invocation
  (never `-k "not live"`):
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`.
  Worktrees have no `.venv` — run the suite with the main
  checkout's venv from the worktree dir.
- **Scratch-fort pattern:** one worktree per track under
  `/home/mikey/urist-worktrees/<track>`, own display, own RPC
  port, own state dir, scratch daemon started loop-paused.
  Displays :90–:102 were mostly in use at verification — check
  before starting anything, and never start a scratch DF while
  5 are already up. Kill a scratch DF by PID only,
  cwd-confirmed (`/proc/<pid>/cwd`), SIGKILL — DF ignores
  SIGTERM, and killing the `./dfhack` wrapper PID does NOT kill
  the game. Never bare-`pkill` by name (it kills every DF at
  once). Remove the stale X socket + lock after a SIGKILL
  (`/tmp/.X11-unix/X<N>`, `/tmp/.X<N>-lock`) or the next start
  on that display fails.
- **Where a local agent logs its work:** the VM-side
  coordinator log does NOT exist on this machine (verified
  absent). **HANDOVER.md + `git log` are the source of truth**
  for a local agent. Log every merge, deploy, and decision in
  HANDOVER.md at the gate, per the maintenance rule at the top
  of this file; keep the coordinator log's role (running record)
  in HANDOVER.md itself until a local log location is agreed.

- **Host:** Tailscale `100.73.234.47` (`cachyos-x8664`).
  SSH only via `~/workspace/tools/ssh-via-proxy.sh` with `mikey@`
  as the host (first arg) — direct Tailscale SSH from the VM is
  blocked; the proxy path is the only route. Log every session in
  `~/urist/HAL-activity.log` on his machine.
- **Repo:** `/home/mikey/urist` (origin `nordicnode/urist`).
  Track worktrees: `/home/mikey/urist-worktrees/<track>`.
- **Live fort:** S2 Mörulethad, save
  `gen2-region7-00332-01-15` (aquifer scenario, seed 110276,
  region 7). State dir
  `/home/mikey/.config/df-agent-harness-scratch-s2`. Daemon port
  **8766**, DFHack RPC **5000**, Xvfb **:99**. DF install
  `/home/mikey/urist/third_party/df_47_05`.
- **Units are USER units** (`systemctl --user ...`), verified
  live 2026-12-05: daemon —
  `/home/mikey/urist/.venv/bin/python /home/mikey/urist/scripts/dfh.py daemon --port 8766 --df-port 5000 --state-dir /home/mikey/.config/df-agent-harness-scratch-s2`
  (no `EnvironmentFile`); df-main —
  `/home/mikey/urist/.venv/bin/python /home/mikey/urist/scripts/supervisor/run_df.py --df-dir /home/mikey/urist/third_party/df_47_05 --display :99 --reload-cmd /home/mikey/urist/.venv/bin/python /home/mikey/urist/scripts/reload_fort.py gen2-region7-00332-01-15 --exact --force --name main`
  (df-main pins the base save `--exact --force`; a bare reload
  must never silently resolve to the newest dated backup).
  `fort-watch` stays OUT of the user stack.
- **Fish shell:** his shell is fish — wrap remote commands in
  `bash -c "..."` or ship a script file and run `bash -s` with
  stdin. Fish limits: no bash for-loops, no heredocs, `$status`
  not `$?`, no `$VAR` meant for the remote shell inside a
  double-quoted SSH command (use `bash -s` + stdin script).
- **Suspend (only if Mikey asks):**
  `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus qdbus6 org.freedesktop.PowerManagement /org/freedesktop/PowerManagement org.freedesktop.PowerManagement.Suspend`
  (the KDE `suspendToRam` method does not exist on this Plasma
  version; the freedesktop `Suspend()` does). Hibernate() is a
  no-op: the machine has zram-only swap (15.5G /dev/zram0, no
  disk swap), so hibernate-to-disk is impossible — use Suspend().
  Sleep is an expected pause for the live loop: flag it plainly,
  never wake the machine.
- **Keys/tokens — paths only, NEVER values:**
  FreeInference key `~/.freeinference/api_key.txt` (0600);
  S2 daemon token
  `~/.config/df-agent-harness-scratch-s2/token`; Free Pi JWT
  `~/.free-pi/agent/jwt.txt` (0600). Never reproduce a key or
  token value in chat, memory, or files.
- **Do NOT set AUTOSAVE:SEASONAL** on the live DF — LP-22 stands
  (DF's own save path crashes this DF; the harness saves on
  demand; AUTOSAVE=NONE, AUTOBACKUP=YES).
- **Do not re-raise:** debt repayment, California divorce,
  immigration-lawyer consult, Ben Discord/battery, rentals
  (paused 2026-10-22), killed background checks, Vyce (account
  disabled, never touch), removing `third_party/downloads/` or a
  public live-fort mirror (both explicitly NOT queued). Never
  message Jenn on his behalf. Never frame the England move as his
  choice. The letter to Jenn is save-only, private, never sent.

### Where AGENTS.md is out of date (VM-era — do not copy it)

- **Daemon address:** AGENTS.md says HTTP on `127.0.0.1:8765`
  by default. The live daemon binds the Tailscale IP only
  (`100.73.234.47:8766`); the VM cannot reach it at all. All
  daemon HTTP calls go through SSH from his machine.
- **Supervisor / recovery:** AGENTS.md describes system units
  in `/etc/systemd/system` and recovery after a VM replacement
  via `recover.sh` + `install-supervisor.sh`. That is the VM
  stack, which is disabled. On his machine the units are USER
  units in `/home/mikey/.config/systemd/user/` (see above);
  `urist-stack.target` is active since Dec 4 08:36 PST with the
  correct S2 units (verified Dec 5) — the loop is NOT manual
  any more. `recover.sh` re-installed the target with the OLD
  region2 config once, so a stack target must never be blindly
  re-installed. VM replacements no longer affect the live fort.
- **M1 model:** AGENTS.md says DeepSeek V4.1 Flash via Free Pi.
  Stale. The live decider is `deepseek-v4-flash` via
  FreeInference; Free Pi is a fallback. GLM 5.3 Flash was tried
  and reverted the same day (too slow).
- **Performance claims:** "The game runs at ~7 FPS on this VM"
  is VM-era; his machine is the live host now.
- **Daemon restarts:** "restart it with `dfh.py start`" is
  VM-era; on his machine use the user unit
  (`systemctl --user restart urist-daemon.service`).
- **Token location:** AGENTS.md's `~/.config/df-agent-harness/token`
  is the default/scratch token; the S2 token lives in the S2
  state dir (`~/.config/df-agent-harness-scratch-s2/token`).
- **Default port 8765** in AGENTS.md is the scratch default; the
  live daemon is on 8766 and scratch daemons must use other
  ports.

What is still current in AGENTS.md: the exact offline pytest
invocation, the uniform acceptance criteria, the
live-verification discipline, the M1 workflow guards, the
pre-push self-review gate, the DF 0.47.05 pin, the dig-now ban,
and the project layout. Read it alongside this section; where
they disagree, this section wins.

## Appendix — full merge inventory (all 303 merges, from git log)

Every merge on origin/main, newest first. Subject lines are the
merge messages verbatim. Live-proof status for each is in the
curated Implemented section above where established; anything not
there has its status in the coordinator log, not here.
- `4bbe63f` (2026-12-07) Merge branch 'track/insane-idle-holders-rebased'
- `332fb26` (2026-12-07) Merge branch 'track/insane-dig-allowed-rebased'
- `e7626f3` (2026-12-07) Merge branch 'track/insane-suspended-job-probe-origins-rebased'
- `ef311ec` (2026-12-07) Merge branch 'track/lp21-shared-helper-rebased'
- `fcec097` (2026-12-07) Merge branch 'track/insane-stress-relief-has-labor-rebased'
- `42ff7c8` (2026-12-07) Merge branch 'track/suggest-food-branch-slab-route-rebased'
- `253ada4` (2026-12-07) Merge branch 'track/insane-holder-counts-rebased'
- `f53e153` (2026-12-07) Merge branch 'track/ghost-slab-chain-stone-zero-rebased'
- `f4b2eb9` (2026-12-07) Merge branch 'track/brewable-units-reasons-kitchen-names-rebased'
- `029fa68` (2026-12-07) Merge branch 'track/insane-dwarf-other-selectors-rebased'
- `3277d5c` (2026-12-07) Merge branch 'track/mark-consumed-trigger-idea-rebased'
- `2389ab4` (2026-12-07) Merge branch 'track/labor-token-guard-labor-toggle-rebased'
- `41a4046` (2026-12-07) Merge branch 'track/focus-jumps-are-resets-rebased'
- `ebbeeca` (2026-12-07) Merge branch 'track/live-shrub-sterility-residual-rebased'
- `4ac2f56` (2026-12-07) Merge branch 'track/teardown-default-live-worktree-rebased'
- `f7f3700` (2026-12-07) Merge branch 'track/scratch-daemon-worktree-df-dir-rebased'
- `3c60bcf` (2026-12-07) Merge branch 'track/loop-detector-count-discrepancy-rebased'
- `2457e4c` (2026-12-07) Merge branch 'track/completed-ids-misbucket-rebased'
- `cff935d` (2026-12-07) Merge branch 'track/craft-futility-journal-memory-rebased'
- `6d94ab5` (2026-12-07) Merge branch 'track/scratch-bus-job-completed-rebased'
- `18dfe6c` (2026-12-07) Merge branch 'track/remark-duplicate-gather-job-rebased'
- `ffdada2` (2026-12-07) Merge branch 'track/brews-held-worker-exclusion-rebased'
- `0ce26dc` (2026-12-07) Merge branch 'track/snapshot-pre-tick-guard-rebased'
- `3c41f46` (2026-12-07) Merge branch 'track/stocks-gloss-observe-rebased'
- `8e398a8` (2026-12-07) Merge branch 'track/stukos-fixture-discrepancy-rebased'
- `f6642a5` (2026-12-07) Merge branch 'track/teardown-kill-by-port-rebased'
- `a9d7200` (2026-12-07) Merge branch 'track/day-events-insanity-kind-rebased'
- `6f154fa` (2026-12-07) Merge branch 'track/snapshot-endpoint-live-proof-rebased'
- `9fe2907` (2026-12-07) Merge branch 'track/mood-detection-announcement-type-rebased'
- `927418a` (2026-12-07) Merge branch 'track/teardown-8798-free-port-rebased'
- `a70e71e` (2026-12-07) Merge branch 'track/quicksave-probe-guard-rebased'
- `dd1141f` (2026-12-07) Merge branch 'track/insane-dwarf-labor-rebased'
- `6ad9524` (2026-12-07) Merge branch 'track/queue-wait-live-proof-rebased'
- `2668366` (2026-12-07) Merge branch 'track/hal-decider-worker-timeout-rebased'
- `9750820` (2026-12-06) Merge branch 'track/labor-token-guard-rebased'
- `b8da10a` (2026-12-06) Merge branch 'track/ghost-slab-stone-zero-rebased'
- `e6abc61` (2026-12-06) Merge branch 'track/ghost-slab-stone-zero' (gate test-merge, landed as part of the rebased branch — tree identical to the tested tree)
- `ea2da26` (2026-12-06) Merge track/edem-chain-gap: eat rule re-suspends each new long job (unit -> SET map)
- `6594e37` (2026-12-06) Merge track/edem-rebuild-restore: rebuild + save-restore — a resume must not succeed on a job that was never suspended
- `764f5c1` (2026-12-06) Merge branch 'track/planner-map-name-suspend'
- `b53e64e` (2026-12-06) Merge branch 'track/stuck-brew-jobs-rebased'
- `0cc3139` (2026-12-06) Merge branch 'track/stale-suspend-rebased'
- `172b7c9` (2026-12-06) Merge branch 'track/manager-office-ensure-rebased'
- `80bd884` (2026-12-06) Merge branch 'track/edem-suspend-never-resume-rebased'
- `cfe1ff7` (2026-12-06) Merge branch 'track/live-df-crash-cluster-rebased'
- `7e17867` (2026-12-06) Merge branch 'track/appoint-manager-followup-rebased'
- `594ea6a` (2026-12-06) Merge branch 'track/frozen-tick-guard-rebased'
- `59e36b2` (2026-12-06) Merge branch 'track/appoint-manager-window-rebased'
- `7f66853` (2026-12-06) Merge branch 'track/year-run-save-strategy-rebased'
- `d8d21d6` (2026-12-06) Merge branch 'track/scratch-teardown-reliability-rebased'
- `97aea38` (2026-12-06) Merge branch 'track/planner-first-tick-deadlock-rebased'
- `59d29f6` (2026-12-06) Merge branch 'track/hal-diary-writer-rebased'
- `5405278` (2026-12-06) Merge branch 'track/year-run-resume-story-rebased'
- `b51d0ae` (2026-12-06) Merge branch 'track/designate-dig-bad-tile-flake-rebased'
- `2bedeaa` (2026-12-06) Merge branch 'track/hal-decider-bridge-rebased'
- `de9718e` (2026-12-06) Merge branch 'track/rule-1e2-per-kind-able-check-rebased'
- `600b955` (2026-12-06) Merge branch 'track/events-journal-parked-poller-rebased'
- `35ea786` (2026-12-06) Merge branch 'track/build-workshop-tick-budget-rebased'
- `36f178b` (2026-12-06) Merge branch 'track/workshop-construction-labors-map-rebased'
- `dfc468d` (2026-12-06) Merge branch 'track/freepi-model-id-flake-rebased'
- `42f3889` (2026-12-06) Merge branch 'track/rule-1e2-holder-first-rebased'
- `6fd35b0` (2026-12-06) Merge branch 'track/poisoned-empty-areas-cache-rebased'
- `cdb01ed` (2026-12-06) Merge branch 'track/m1-driver-action-timeout-rebased'
- `43866e6` (2026-12-06) Merge track/diary-wound-date-attribution-rebased: diary wound-date attribution, day-scoped dwarf counts
- `c6d96b4` (2026-12-06) Merge track/year-tier-scoping-rebased: year-tier scoping, anchor-only proof, pilot-measured pace, quicksave fix
- `d67d48c` (2026-12-06) Merge track/build-workshop-timeout-rebased: build_workshop timeout, own-labor fail-fast + tick-bounded wait
- `ca19236` (2026-12-06) Merge track/farm-fix-biome-rebased: farm task fallow fix names the biome
- `dc0aec9` (2026-12-06) Merge track/gather-family-cold-cache-rebased: derive gather box on snapshot fetch while loop paused
- `376f445` (2026-12-06) Merge track/affordance-own-labor-gate: surface the workshop own-construction-labor gate in the build line
- `bab0413` (2026-12-06) Merge track/dig-site-loop-paused-rebased: derive dig site on snapshot fetch while loop paused
- `8231629` (2026-12-06) Merge track/farm-plan-fallow-why-biome-rebased: farm plan fallow why names the biome
- `9c0a376` (2026-12-06) Merge track/m1-end-diary-wound-mismatch-rebased: M1 end diary checks per-dwarf wound counts in lists and day-scoped new-wound totals
- `50baac6` (2026-12-06) Merge track/m1-preflight-pause-starvation-rebased: M1 pre-flight pause read waits out a collect (timeout 15 -> 120s)
- `313b0d2` (2026-12-06) Merge track/m1-clock-advance-overshoot-rebased: M1 clock advance — slice the advance so it lands on target
- `111f5d4` (2026-12-06) Merge track/diary-rejected-text-logging-rebased: diary — retain rejected entry text in the diary_error detail
- `15b5ab3` (2026-12-06) Merge track/h9-pruner-enablement-rebased: H9 pruner enablement — weekly dry-run timer + docs + proof
- `e40a3a3` (2026-12-06) Merge track/affordance-ab-rerun-rebased: affordance farm biome detail + DFH_NO_AFFORDANCES switch
- `c9af8c4` (2026-12-06) Merge track/daemon-poller-unpause-rebased: pause-state ownership between task, tick and snapshot reads
- `7723de6` (2026-12-06) Merge track/build-farm-plot-plant: catalog names PLANT as the farming labor in build_farm_plot
- `7c97652` (2026-12-06) Merge track/labor-toggle-catalog-plant: catalog names PLANT as the farming labor
- `69657e1` (2026-12-05) Merge track/action-wait-fresh-announcement: action wait recovers fresh announcement
- `e402d60` (2026-12-05) Merge track/textviewer-recovery: HANDOVER correction (user supervisor restart)
- `a01c709` (2026-12-05) Merge branch 'track/textviewer-recovery': record the live S2 crash
- `e7e5d74` (2026-12-05) Merge branch 'track/textviewer-recovery': recover forts held by a textviewer
- `eb7d10e` (2026-12-05) Merge branch 'track/brew-false-block': refute the brew block, guard stale plans
- `f022559` (2026-12-05) Merge branch 'track/m1-day-live-proof': cite the proof commit
- `ae94c65` (2026-12-05) Merge branch 'track/m1-day-live-proof': M1 day re-mark negative
- `d8a0b50` (2026-12-05) Merge track/quicksave-async-ack: ack quicksaves before the save runs
- `f695948` (2026-12-05) Merge track/paused-loop-unpause: close the paused-loop unpause race
- `a80d6fa` (2026-12-05) Merge track/brew-short-live-proof: live-proved brew-shortage gather injection
- `0900eb6` (2026-12-05) Merge track/brews-held-double-count: count a claimed brew once + live 337-07-18 proof
- `afda601` (2026-12-05) Merge track/affordance-farm: derive the farm affordance light from live state (paused-loop snapshots)
- `4fa80ba` (2026-12-05) Merge track/snapshot-affordance-clean: per-family AVAILABLE/BLOCKED affordances + fixed-baseline A/B verdict
- `37f600e` (2026-12-05) Merge track/suggest-drink-kind-gate: gate the brew/cook suggestions on the attention item's kind
- `90d23e8` (2026-12-05) Merge track/task-wait-pause-truth: recover a stuck unpause behind the VG-46 guard, end it as a task failure
- `6e81e9c` (2026-12-05) Merge track/typed-ids-macros: audit the missed create_burrow.citizen_ids typed parameter
- `8effe74` (2026-12-05) Merge track/dig-no-box: honour the snapshot's no-box designate_dig on the HTTP route
- `33639b1` (2026-12-05) Merge track/daemon-cumulative-row-reconciliation: fix job-completion dedup key + bound _event_counted_ids by age (events-cancels finding 1)
- `7406932` (2026-12-05) Merge track/logs-cleanup-diag: ignore diag/ diagnostic scratch (1.09 GB core dump was one broad add away from git); 54 eval logs already untracked by e27107a
- `2e6eb7f` (2026-12-05) Merge track/snapshot-endpoint-intermittent-failure: GET /v1/snapshot answers from the tick's cached snapshot (fresh:false + age), ?fresh=1 forces the old path
- `3c11731` (2026-12-05) Merge track/glm-tier1-tier2-rebased-3: GLM Tier 1+2 (dig gates on route, stop() join, diary write bound, poller freshness, JOB_SPECS pin) with events.py attribution kept as merged d10f437
- `2654068` (2026-12-05) Merge track/daemon-startup-zombie-stale-pid: stale pid files can no longer block a start
- `3b08468` (2026-12-05) Merge track/horizontal-surface-dig-vanishing: refuse digs on tree trunks (fix commit only; proof evidence stays on the branch at 68117c2)
- `d10f437` (2026-12-05) Merge track/events-cancels-same-heuristic: attribute cancels to the job they name, not the whole batch
- `b87b245` (2026-12-05) Merge track/diary-wound-count-validation: per-dwarf wound counts in the diary validator + wound total in the prompt
- `6e8bc3a` (2026-12-05) Merge track/live-test-dig-to-completion-stale: test digs the derived entrance (LP-1), gate not weakened
- `f94c031` (2026-12-05) Merge track/death-cause-misattribution: death cause from the unit's own evidence only, never another dwarf's announcement
- `8e0d999` (2026-12-05) Merge track/liaison-tick-check-year-tick: shared clear_liaison_meeting with absolute tick (year_tick, not status.tick)
- `d37de22` (2026-12-05) Merge track/farm-plantseeds-rea: PlantSeeds completion found (0xdb673f) — registers seed in contained_items, never creates df.plant
- `4dfdfe1` (2026-12-05) Merge track/clear-other-regions-fort-saves: clear fort saves from gen copies by world file, not name
- `17cce5a` (2026-12-05) Merge track/task-brew-cancel-misattribution: cancel only on the task's own job (name match + year-aware scan)
- `d569d81` (2026-12-05) Merge track/verify-dig-down-stair: confirm the carve by tiletype shape, not column class
- `4eef0d1` (2026-12-05) Merge track/noble-appointment-insane: appoint sane manager, fail fast on insane target, dismiss stuck chooser
- `b35d83f` (2026-12-05) Merge track/rotten-brewable: rotten/forbidden plants no longer count as brewable
- `b67fcc8` (2026-12-05) Merge track/screen-method-rebaseline: control is a determinism smoke check (56), screen is a dead-seed filter only
- `c4dea55` (2026-12-05) Merge track/farm-root-cause-hunt: job completes, plant never created (docs)
- `cac4292` (2026-12-05) Merge track/craft-toggle-no-citizen: craft-relief toggle skips insane dwarves
- `714f06a` (2026-12-05) Merge track/clothing-weave-reachability: reachable thread signal, stairwell extension, honest chain line
- `5a78ec4` (2026-12-05) Merge track/plants-action-mislabel: a consumed mark with no job is a failure, not a harvest
- `bc6351a` (2026-12-05) Merge track/diary-brew-feed: count next-day completions in stock-interval check
- `4fc5dc9` (2026-12-05) Merge track/daemon-task-brew-guard: guard counts held brews, not queued only
- `44200c8` (2026-12-05) Merge track/audit-vanishing-craft: neediest-based craft-labor toggle + futile-craft backoff
- `61f55a2` (2026-12-05) Merge track/dig-site-tick1: derive the dig site before the first snapshot after a restart
- `ef5dcb6` (2026-12-05) Merge track/sterile-shrub-gather: fail fast on dead shrubs
- `fc19146` (2026-12-05) Merge track/cold-cache-gather: derive the gather box before the first snapshot after a restart
- `588f54a` (2026-12-05) Merge track/death-re-diagnosis: re-diagnose stale need-deaths through live diagnose_death
- `14ad01b` (2026-12-05) Merge track/held-brews-count: planner brew arithmetic counts HELD brews (queued + in flight)
- `758ebf1` (2026-12-05) Merge track/audit-stocks-gloss: gloss Stocks food as total with edible-raw subset (audit #13)
- `9d96e97` (2026-12-05) Merge track/audit-ghost-mason-prereq: ghost names the slab prerequisite chain when no mason's workshop exists (audit #11)
- `4bff74b` (2026-12-05) Merge track/scoring-classify-death: insanity wins over thirst/hunger in classify_death
- `c54898a` (2026-12-05) Merge track/audit-loop-escalation: escalate severity on sustained repetition in one episode (audit #5)
- `23f3c19` (2026-12-05) Merge track/audit-probe-site-kind: probe_site names the blocking plant kind (audit #7)
- `17ad559` (2026-12-05) Merge track/audit-diagnose-by-job: route queue_job failures by kwargs[job] (audit #2-general)
- `7799bb8` (2026-12-05) Merge track/audit-forbidden-routes: strip forbidden query-route pointers from the live snapshot (audit #9)
- `9ba60a3` (2026-12-05) Merge track/audit-resume-name: resolve dwarf name to unit id in _set_job_suspended (audit #6)
- `94eb035` (2026-12-05) Merge track/audit-gather-box-line: Gather section names the derived gather box every tick (audit #8)
- `ca6139c` (2026-12-05) Merge track/audit-loop-key: loop detector keys failures on the failure cause (audit #4)
- `19bb8ca` (2026-12-05) Merge track/ladder-futile-proposals: ladder counts landings, not proposals
- `a871d5a` (2026-12-05) Merge track/scenario-s4-verify: S4 verified (metal-poor, seed 410031, region 9)
- `37e6a04` (2026-12-05) Merge track/brew-shortage-gather-injection: rule 2/2d inject a gather when no brew can land for lack of plants
- `d873b74` (2026-12-05) Merge track/audit-death-diagnosis-insanity: insane need-deaths are not supply failures (audit #1+#10)
- `19c86e8` (2026-12-05) Merge track/farm-plant-guard: farm task fails honestly, F2 stuck-job recovery
- `4632f1d` (2026-12-05) Merge track/audit-history-outcome-cap: promote verified alternative before History/Blocked caps (audit finding #3)
- `b4302f0` (2026-12-05) Merge track/display-default: plumb the UI display from daemon config, fail loud without one
- `ac0152a` (2026-12-05) Merge track/scenario-s6-verify: S6 held-out VERIFIED (seed 610279, two live gens agree)
- `ce3b7d6` (2026-12-04) Merge origin/main into track/scenario-s6-verify
- `4dbceaa` (2026-12-04) Merge origin/main (S5 VERIFIED) into track/scenario-s6-verify
- `c86b6b5` (2026-12-05) Merge track/brewable-stock-truth: stacks-led Stocks head, live field count, gather-first brew tail, in-flight brews held
- `ab9ecb5` (2026-12-05) Merge track/block-rung-visibility: SURVIVAL block names the eat-suspend rung trigger
- `396e4fb` (2026-12-05) Merge track/thirst-death-diagnosis: route the suggestion to the slab step and gather when cooking is impossible
- `ce61569` (2026-12-05) Merge track/screen-preset-durable-home: SMALL REGION 250Y preset gets a durable home
- `5bdb0ed` (2026-12-05) Merge track/scenario-s5-verify: S5 harsh-biome VERIFIED (seed 510277, two live gens agree)
- `813d2d8` (2026-12-05) Merge track/docs-integrations-cleanup-2: move 8 INTEGRATION docs to docs/integrations/, repoint references
- `d9a9a77` (2026-12-04) Merge origin/main (d2bdba0 full-industry-chain) into track/docs-integrations-cleanup-2
- `d2bdba0` (2026-12-05) Merge track/full-industry-chain: forge a weapon end to end via named MakeWeapon manager order
- `9011e3c` (2026-12-04) Merge track/cook-task-office: cook task ensures the manager office, fails fast without one
- `f8329aa` (2026-12-04) Merge track/noble-replace: appoint_noble replaces occupied seats via 'r'
- `173644a` (2026-12-04) Merge track/forge-labor-precondition: planner rule 3 fires a forge build only behind a forge-labor precondition
- `9dea626` (2026-12-04) Merge track/eval-acceptance-live-url: point eval + acceptance runs at the live S2 daemon (8766) with --daemon-url/--token-path/--state-dir flags
- `f9e5f3b` (2026-12-04) Merge track/m1-driver-live-url: point the driver at the live S2 daemon (8766) with --daemon-url/--token-path/--state-dir flags
- `dc23d95` (2026-12-04) Merge track/appoint-noble-off-by-one: navigate the noble chooser closed-loop
- `fff0d63` (2026-12-04) Merge track/forge-anvil-labor-comment: narrow VG-55 correction to the proven forge labor
- `3bc0172` (2026-12-04) Merge track/forge-anvil-ground-truth: FORGE_ANVIL_STEP proven live; VG-55 labor-gate correction
- `ac5dc29` (2026-12-04) Merge track/scratch-daemon-defaults: move scratch default off the live port 8766
- `6280388` (2026-12-04) Merge track/alloy-bar-token: read bar/thread reagents as INORGANIC, not METAL
- `338a68f` (2026-12-04) Merge track/smelt-ore-manager-ground-truth: smelt ore via material-specific manager orders (ground truth job #1271)
- `b7ba157` (2026-12-04) Merge track/stocks-boulder-rows: emit BOULDER and ROUGH rows in by_material; metal chain reads ore_on_hand
- `b3294fb` (2026-12-04) Merge track/ore-drop-rate-reconciliation: verify mining boulder rates live; fix 25%-flat wording
- `c6c77c8` (2026-12-04) Merge track/fort-centre-landmarks: read the overview, slice, and enriched area descriptions from the live fort centre
- `f3b173d` (2026-12-04) Merge track/drain-flood-two-box-ordering: pin no-stair two-box dig order flood-first
- `7139690` (2026-12-04) Merge track/survey-summary-distances: measure the survey from the live fort centre; name water by the same evidence as its note
- `fdf32e1` (2026-12-04) Merge track/artifact-dialog-gate: capture-then-dismiss the announcement BOX popup
- `2c8d4ef` (2026-12-04) Merge track/drain-flood-action: drain_flood as a live-loop action (Design A)
- `3656ab7` (2026-12-04) Merge track/no-surface-fort-followups: fort region stands in for the surface
- `7c139ee` (2026-12-04) Merge track/r2-20-industries: fire-safe furnace rule, charcoal/ash chain, module + wiring
- `053c52d` (2026-12-04) Merge track/area-label-lottery: deterministic fort-centre anchor + surface fallback
- `7f11bba` (2026-12-04) Merge track/systemd-notifyaccess-template: NotifyAccess=all on both Type=notify DF units
- `0a85cc3` (2026-12-04) Merge track/r2-16-justice: justice observe + surface + planner preparation
- `abba88c` (2026-12-04) Merge track/flood-lived-block-fix: gate the lived-block clause on tile-level connectivity
- `75ee352` (2026-12-04) Merge track/ci-green-fix: make wiki-dependent offline tests hermetic via fixture
- `1ebc7ba` (2026-12-04) Merge track/r2-16-justice-design: INTEGRATION-R2-16.md (design only, no code)
- `52eb653` (2026-12-04) Merge track/planner-farm-rule-alignment: planner farm rule reads the season plan
- `a472afd` (2026-12-04) Merge track/quicksave-check-grace: one grace re-list before the stop-time quicksave check declares failure
- `d41ad40` (2026-12-04) Merge track/ldpath-stale-fix: single deblibs source of truth, delete stale ldpath files
- `70b3212` (2026-12-04) Merge track/flood-area-precision: lived-room test stops P1 on isolated wet pockets (S2)
- `c87915d` (2026-12-04) Merge track/runtime-enums-fixture: re-derive runtime-enums fixture from live DF (index == live value)
- `4aacb65` (2026-12-04) Merge track/flood-edge-outlet: map-edge outlets truncate to a sump; claim watch names the cancel
- `282f3ce` (2026-12-04) Merge track/r2-19-clothing: make the clothing chain visible and actuatable
- `a41e8ec` (2026-12-04) Merge track/r2-21-farming-phase1: farming Phase 1 (season plan + crop choice)
- `3c314d3` (2026-12-04) Merge track/cook-manager-orders: cook through manager orders
- `63189f7` (2026-12-04) Merge track/r2-14-flood-wiring: wire flood module into the live loop
- `ab5fc24` (2026-12-04) Merge track/dig-ok1-no-designation: fix dig-site ground-level overshoot so the fort can dig for stone
- `faba0d4` (2026-12-04) Merge track/r2-18-engraving: designate_smooth + designate_engrave actions, verified live on scratch
- `10ace67` (2026-12-04) Merge track/vg46-planner-path: log the Space-retry guard decision; resolve fresh-announcement refusals at once
- `69f5ee5` (2026-12-04) Merge track/r2-17-moods: strange-mood handling — probe, mood-start event, attention, planner rules
- `5e7e0e1` (2026-12-04) Merge track/r2-15-burrows: burrow creation + civilian alerts, wired end to end
- `94e8fbd` (2026-12-04) Merge track/bare-plain-jobs: material job_items for slab/craft/engrave; cook disproved
- `02773c2` (2026-12-04) Merge track/cancels-reorder: watcher-corroborated completion beats batch-wide cancels
- `34f7235` (2026-12-04) Merge track/death-backfill-stale-replay: gate the death backfill on attribution to the running fort
- `ccfebbd` (2026-12-04) Merge track/survival-escalation: P0 SURVIVAL block + escalation ladder
- `33d10ba` (2026-12-04) Merge track/hospital-healthcare: hospital planning into the live loop (R2-11)
- `7300966` (2026-12-04) Merge track/breaking-dwarf-early-response: safety net + early band for breaking dwarves
- `7719001` (2026-12-04) Merge track/region5-derive-sites-stall: bound _derive_sites with a shared slice cache and a 120s deadline
- `acb46c9` (2026-12-04) Merge track/shutdown-quicksave-flake: dismiss blocking dialogs, poll the real save duration
- `6bd0755` (2026-12-04) Merge track/planner-prerequisite-chain: dig stone before a stone-blocked build, and make the slab
- `ceda77e` (2026-12-04) Merge track/idle-and-breaking-dwarf: idle hands + breaking-dwarf intervention path
- `199c655` (2026-12-04) Merge track/verified-sites-and-gather: harness-side memory for blocked sites and picked-out gather areas
- `41ae950` (2026-12-04) Merge track/military-invasion-response: seal the fort and stand down (R2-10)
- `8e7f86d` (2026-12-04) Merge track/reports-announcement-type: carry the game's announcement type through reports (R3-P2-10)
- `9307c87` (2026-12-04) Merge track/llm-death-cause: the model learns WHY a dwarf died
- `55d8af4` (2026-12-04) Merge track/diary-quality-regression: machine-check the three diary re-check 8 blind spots (R3-P1-4)
- `f13f3f5` (2026-12-03) Merge origin/main (standalone-urllib 28d824b) into track/jobs-hardening
- `f100ce2` (2026-12-03) Merge origin/main (stop-timeout c175dc9) into track/jobs-hardening
- `28d824b` (2026-12-03) Merge origin/main (stop-timeout c175dc9) into track/standalone-urllib
- `c3d6964` (2026-12-03) Merge origin/main (probe-guard fc3b702) into track/jobs-hardening
- `61cf824` (2026-12-03) Merge origin/main (probe-guard fc3b702) into track/standalone-urllib
- `89817af` (2026-12-03) Merge track/dig-readback-nilguard: nil-guard getTileBlock reads (live S1 dig read-back failure)
- `171d753` (2026-12-03) Merge track/reliability-h456: watcher as S1 user unit, dead-end denylist, backup integrity check
- `ef428f9` (2026-12-03) Merge track/small-followups: chop fix wording, gather surface derivation, diary threat episodes
- `0a3c193` (2026-12-03) Merge track/spectator-gui-p1: spectator dashboard phase 1 (generated spectator.html + serving route)
- `6810892` (2026-12-03) Merge track/error-surfacing-m2: designate spawn evidence as a count; history outcomes capped at 300 chars
- `bbff785` (2026-12-03) Merge track/readme-rewrite: terse README with real screenshots and live decision log
- `ff62f2c` (2026-12-03) Merge track/death-diagnosis-tick-kill: dict announcements no longer kill planner ticks
- `d8e9821` (2026-12-03) Merge track/threat-hold-fix: hold-and-decide (threat hold no longer freezes the game)
- `0a09a3e` (2026-12-02) Merge track/stuck-job-visibility: stuck-job visibility in the decider snapshot
- `163c05a` (2026-12-02) Merge track/decider-queued-backoff: queued-job counts + backoff visibility in the decider snapshot
- `cc00e1f` (2026-12-02) Merge track/runaway-guard: max_tokens cap 8192 + budget 90/75/15 + response-id capture
- `61b7bd0` (2026-12-02) Merge track/scratch-init-preserve-config: scratch_daemon init merges config instead of clobbering it (G7)
- `eaccf1b` (2026-12-02) Merge track/decider-information: give the LLM decider the information it needs (Buildings map, Dig section, Placement, derived priority/domain, live catalog without tasks/query, budget 30/20/10)
- `e9e5fdd` (2026-12-02) Merge track/z174-doc-scrub: scrub stale Udibendok-era z-levels from docstrings/comments
- `7f601cf` (2026-12-02) Merge track/llm-call-timing: time every model-call attempt (model_call_timing journal event + log line)
- `9683f05` (2026-12-02) Merge track/g5-deep-dig-llm: let the LLM decider dig a deep site
- `11cbd2a` (2026-12-02) Merge track/llm-live-play-step2: ModelDecider + fallback contract (LLM live play step 2)
- `9983afb` (2026-12-02) Merge track/g4-deep-dig-stage-stuck: G4 deep-dig stage advances on tile classes, not job observation
- `080251d` (2026-12-02) Merge track/g3-dig-site-cancelled: G3 game cancels the derived dig site — the embark wagon stands on it
- `269318b` (2026-12-02) Merge track/g2-ghost-seed-fresh-dir: G2 ghost seed treats missing events.jsonl as 'no ghosts yet'
- `ec880ec` (2026-12-02) Merge track/vg35-reattempt-s1: VG-35 re-attempt design for S1 (forbid-item timing control)
- `680e7c4` (2026-12-02) Merge track/vg57-option-modal: dismissable Esc menu + nobles list; appoint_noble focus guards
- `b226149` (2026-12-02) Merge track/forbid-item-action: forbid/unforbid item action (set_item_forbidden, VG-35b trigger enabler)
- `e4d48c9` (2026-12-02) Merge track/urvad-stressor: Urvad stressor investigation — dig blocked on ghosts, not on the protocol
- `6d9d53d` (2026-12-02) Merge track/vg35b-trigger: VG-35b trigger design — no safe controlled trigger exists on Udibendok
- `f4955f0` (2026-12-02) Merge track/bed-count-fix: count only placeable beds as bed stock
- `fc5395a` (2026-12-02) Merge track/vg55-labor-gating: construction labor does not gate ConstructBuilding uptake
- `b2a97a9` (2026-12-02) Merge track/vg35b-suspended-construction: wire the reachability probe into the planner tick
- `18c4c42` (2026-12-02) Merge track/stocks-stone-fix: exclude construction material from usable stone/wood stocks
- `07e4947` (2026-12-02) Merge track/slab-diagnosis: slab job types ConstructSlab 212 / EngraveSlab 213 (live values)
- `0953537` (2026-12-02) Merge track/vg50-gametype-fix: fort_loaded_world gametype DWARF -> DWARF_MAIN
- `9f36a79` (2026-12-02) Merge track/vg46-space-fallback: stop the set_paused Space fallback firing outside the dialog advance
- `12eb2fd` (2026-12-02) Merge track/pick-sticks: census-accurate claim-watch reason + stairwell descent fix
- `6a600cb` (2026-12-02) Merge track/df-window-keys: wait for the title screen before skipping the intro
- `76e2ed2` (2026-12-02) Merge track/dig-completion: no miner holds a pick (subtype 7); claim watch + pick census
- `aa86c4c` (2026-12-02) Merge track/appoint-readback: never return the X root window from df_window_id fallback
- `4c78e4c` (2026-12-02) Merge track/runb-gather-stall: stop re-designating jobbed shrubs; gate gather backlog; scale HERBALIST want
- `7cf48ec` (2026-12-02) Merge track/ui-window-lookup: geometry fallback for df_window_id when the game window has no WM_CLASS
- `019382d` (2026-12-01) Merge track/vg53-ground-level-fix: highest corroborated building z, not the modal
- `864d54a` (2026-12-01) Merge track/vg53-gather-box-diag: one gather_box_diag journal row per derivation
- `812f9ac` (2026-12-01) Merge track/vg53-food-gather-fallback: gather fallback when the kitchen exists but has nothing to cook
- `d7af388` (2026-12-01) Merge track/vg52-kitchen-controls: kitchen controls (set_kitchen_exclusion + planner rules 2b1)
- `c1c7d5b` (2026-12-01) Merge track/lp26-udibendok-proof: LP-26 Udibendok proof vehicle (second daemon instance + run plan)
- `4a35a88` (2026-12-01) Merge track/vg49-breaking-point-dwarf: breaking-point diagnoser verdict + LP-26 bars re-spec
- `13ddc38` (2026-12-01) Merge track/throughput-step-d: M1 driver cap 2 -> 6, drop logging, matching outcome feedback
- `c074687` (2026-12-01) Merge track/throughput-step-b: per-domain budgets + aging + domain tiebreak
- `6ea843a` (2026-12-01) Merge track/throughput-step-a: batch verification (one postcondition collect per tick)
- `63dc02a` (2026-12-01) Merge track/vg51-followup: VG-51 gate decision journaling; force-pause clock semantics; capture failure modes
- `8f249f7` (2026-12-01) Merge track/throughput-step-e: throughput step E pending-work observability (Work queue, P12 attention split, P9 job ages)
- `2458b67` (2026-12-01) Merge track/decision-log-window: decision-log window steps 2-3 (Journal lock T2a, GET /v1/decisions, decisions.html)
- `15b2721` (2026-12-01) Merge track/vg51-dialog-exit: VG-51 ignore combat-report textviewers; phase-name the tick read; bus-report fallback
- `2a1e333` (2026-12-01) Merge track/vg50-menu-stall: VG-50 world-based fort-loaded check, DFHack menu dismiss, menu_stalled journal
- `2ee6caa` (2026-12-01) Merge track/vg35b-suspended-construction: VG-35b game-suspended construction is visible to the rule loop
- `de296c2` (2026-12-01) Merge track/vg48-tick-regression: VG-48 tick regression was the New Year wrap
- `c53d3b8` (2026-12-01) Merge track/vg47-brew-fix: VG-47 brew queue — cap count at fail-fast affordable, skip postcondition on failed actions
- `3d70db1` (2026-12-01) Merge track/lp26-stress-fix: LP-26 wood kitchen/craft, slab-chain labor toggles, imminent-break guard
- `d014bb2` (2026-12-01) Merge track/vg35-audit: VG-35 suspend/resume journaling audit (read-only report)
- `a825999` (2026-12-01) Merge track/decision-log-step4: M1 reasoning per turn + model_call/tick join (decision-log window step 4)
- `a896bee` (2026-12-01) Merge track/decision-log-step1: journal kwargs + statuses + tick index (decision-log window step 1)
- `063cc83` (2026-12-01) Merge track/diary-disable: diary_enabled kill-switch skips the live-loop diary write (Mikey 2026-11-30)
- `6b18a08` (2026-12-01) Merge track/diary-nits: single ledger line; ghost parents dropped from the feed (diary nits)
- `edb8e88` (2026-12-01) Merge track/llm-liveplay-p3p1: catalog cap fits all actions; snapshot carries decisions/events (LLM live play P3+P1)
- `193ac16` (2026-12-01) Merge track/vg42-space-hole: set_paused Space fallback never fires inside the dialog advance (VG-42)
- `92b550c` (2026-12-01) Merge track/vg36e-mtime-fallback: failure-path save-dir mtime falls back to last-known dir, never bare region2 (VG-36e)
- `46a3aaa` (2026-11-30) Merge track/vg44-quicksave-backup-collision: quicksave must never overwrite an existing dated backup (VG-44)
- `cb22d20` (2026-11-30) Merge track/vg43-lp16-gameover-capture-handling: capture held game-over text + fort-ended detection and clean stop (VG-43/LP-16)
- `b9d61a2` (2026-11-30) Merge track/vg36c-no-unpause-advance: no-unpause dialog advance (VG-36c)
- `6807b00` (2026-11-30) Merge track/vg36d-dialog-instrumentation: dialog-advance step instrumentation + kill-switch
- `66c551c` (2026-11-30) Merge track/vg41-durable-death-refutation: durable death refutation via journal
- `21fbfc4` (2026-11-30) Merge track/vg40-diary-feed-death-gate: corroboration gate on diary-feed death events
- `41be6cc` (2026-11-30) Merge track/diary-death-gate: corroboration gate on death recording
- `b77b890` (2026-11-30) Merge track/vg36b-dialog-focus: H8 quicksave warning + VG-36b dialog-advance focus logging
- `10c346a` (2026-11-30) Merge track/h3-preflight: H3 pre-flight save check + stop the blind relaunch churn
- `7d7752c` (2026-11-30) Merge VG-35: construction-boundary re-suspension + gather gate
- `c9b7392` (2026-11-30) Merge VG-34: construction-job starvation — suspend to create the idle boundary, guard against duplicate placement
- `51b1f35` (2026-11-30) Merge VG-33: build_workshop fails fast on missing construction labor; LP-26 relief rule enables it
- `0cc3f7e` (2026-11-30) Merge LP-26: stress relief — craft orders, cooked meals, slab specs
- `d8393c7` (2026-11-30) Merge VG-30: verify trap material after construction, not at placement
- `8919267` (2026-11-30) Merge VG-29 + VG-26: widen rule 1e to long hauling/gather jobs; fix suspend stale-race
- `d2ab991` (2026-11-30) Merge VG-25: build_trap probes TRAPPARTS, not TRAPCOMP, for the construction material
- `f8af5d1` (2026-11-30) Merge VG-23: create an eat boundary — suspend a hungry dwarf's PickupEquipment job so Eat can fire, resume after the meal
- `d8568d1` (2026-11-30) Merge lever-wiring (LEVER-1 §6): plan_link job steps, pull/link/build_lever actions, Lever snapshot section, Trap read-back
- `96232cd` (2026-11-30) Merge LP-23 diagnosis: fort falls at 219020 because Logem dies at 219017
- `af25c38` (2026-11-30) Merge LP-21 fix: harness sees (and saves) an insane dwarf
- `149943d` (2026-11-30) Merge VG-10b: crash recovery restarts the daemon; retry when df-main is up but daemon is down
- `f403608` (2026-11-29) Merge LP-21 diagnosis: planner goes silent when the sole citizen goes insane
- `4beeab3` (2026-11-29) Merge GLM Phase 0 (P4): benchmark scoring measures lives/needs
- `0addbcc` (2026-11-29) Merge VG-10: LP-19 watcher fires when DF dies with the daemon
- `2446534` (2026-11-29) Merge track/r2-6-year-tier: year tier as pure logic (R2-6)
- `59a362f` (2026-11-29) Merge track/trading-value-read: per-item value read (probe_item_values.lua + valuation.py)
- `c59732c` (2026-11-29) Merge track/lp20-tick-freeze: planner tick frozen by list(None) in _derive_sites + LP-15 diary date_words crash
- `62a0b2e` (2026-11-29) Merge track/lp17-announcement-popup: in-dwarfmode announcement popup capture-then-dismiss
- `4af6413` (2026-11-29) Merge track/trading-depot-site: depot site derivation with a wagon probe
- `32287a0` (2026-11-29) Merge track/lp8-diary: LP-8 diary half (missed-days catch-up + fresh per-dwarf feed)
- `0fc23c1` (2026-11-29) Merge origin/main (embark dialog fix, S2 gen 1 record, S2 verification) into main
- `8f2dd0d` (2026-11-29) Merge LP-14: absolute game clock so the year boundary stops wiping the timeline
- `7034c31` (2026-11-29) LP-13 fort survival: trend rules, distress gate, deep-stone dig, slab route
- `85cada5` (2026-11-29) Merge track/embark-e-probe (38a5cf6): confirm the embark warning dialog
- `26e07ca` (2026-11-29) Merge track R2-13 traps (bbb5ca5)
- `1bb2464` (2026-11-29) Merge track R2-10 military / invasion response (7ed6d02)
- `25801af` (2026-11-29) Merge origin/main b2426f0 (generate_scenario --diagnose mode)
- `12097c1` (2026-11-29) Merge track/trading (trading implementation: depot, buy/sell, pipeline, offer, agreement, liaison, animals)
- `1a086f1` (2026-11-29) Merge track/fortress-history (fortress history: one record per season)
- `000bcde` (2026-11-29) Merge track/r2-5-trade-screen (R2-5 trade-screen route)
- `41605ba` (2026-11-29) Merge track/r2-8-perf-scale (R2-8 performance at scale)
- `cfcc1bb` (2026-11-29) Merge track/r2-4-watcher (R2-4 watcher continuity)
- `4a09cec` (2026-11-29) Merge track/r2-3-suspended-job (R2-3 suspended-job diagnosis)
- `6a3e951` (2026-11-29) Merge track/r2-2-postcondition (R2-2 postcondition verifier)

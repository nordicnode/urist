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

- Last updated: 2026-12-07 ~10:05 UTC (2026-12-07 ~02:05 PT). HEAD = origin/main = `8e398a8` (300 merges. edem-rebuild-restore merged `6594e37`, DEPLOYED daemon 4173086 — pause max 3457, pull verified by full hash, restart healthy, resumed 06:51:43 UTC, fresh decisions 3458–3477 tick 386206 with timestamps after the resume. edem-chain-gap merged `ea2da26`, NOT DEPLOYED (wind-down: no live deploys during wind-down unless the gate passed before the 22:46 PT order — deploy on wake; live proof of the first re-suspend + resume-all owed after deploy). ghost-slab-stone-zero merged `b8da10a` in Phase 2 (gate passed on the VM, suite 7426), NOT DEPLOYED (wind-down rule — deploy on wake). labor-token-guard merged `9750820` in Phase 2 (gate passed on the VM, suite 7427 + 1 proven-environmental failure), NOT DEPLOYED (wind-down rule — deploy on wake). hal-decider-worker-timeout merged `2668366` in Phase 2 (gate passed on the VM, suite 7437, ruff clean), NOT DEPLOYED as a daemon change — worker-side only, ships when the repo on his machine is next pulled. queue-wait-live-proof merged `6ad9524` in Phase 2 (proof-only, gate suite 7436 + 1 proven-environmental failure) — closes the stuck-brew-jobs live `job_queue_wait` proof, nothing to deploy. insane-dwarf-labor merged `dd1141f` in Phase 2 (gate passed on the VM, suite 7445, ruff clean), NOT DEPLOYED (wind-down rule — deploy on wake). quicksave-probe-guard merged `a70e71e` in Phase 2 (proof-only, gate suite 7445, ruff clean) — re-verifies + live-proves on VM scratch the probe-guard fix `fc3b702` (on main since 2026-12-03); the fix itself needs no deploy (already on main), the S2 live proof + stall re-measurement is still owed after deploy. teardown-8798-free-port merged `927418a` in Phase 2 (test-only, gate suite 7445, ruff clean) — the teardown e2e test no longer hardcodes scratch ports; nothing to deploy. mood-detection-announcement-type merged `9fe2907` in Phase 2 (gate suite 7453, ruff clean) — gap R3-P2-10 CLOSED (verdict TYPED): the mood/insanity detector now reads `announcement_type` first (CITIZEN_LOST_TO_STRESS 180 / BERSERK_CITIZEN 94, live-proved on VM scratch); no production caller yet, nothing to deploy; day-events feed follow-up running as day-events-insanity-kind. snapshot-endpoint-live-proof merged `6f154fa` in Phase 2 (proof-only, gate suite 7453, ruff clean) — warm-cache latency ~1 ms proven across 6 daemon restarts on VM scratch, in-flight 503 fail-fast proven 4/4, but a real finding: the ~50 s pre-tick window after daemon start is unprotected (fetches at +35/+50 s barge and run their own collect, delaying cache-warm up to +35.8 s); fix track snapshot-pre-tick-guard running. day-events-insanity-kind merged `a9d7200` in Phase 2 (gate suite 7456, ruff clean) — the R3-P2-10 follow-up: CITIZEN_LOST_TO_STRESS (180) and BERSERK_CITIZEN (94) now map to "mood" in the day-events feed; map-only, nothing to deploy; teardown-kill-by-port running as the backfill. teardown-kill-by-port merged `f6642a5` in Phase 2 (gate suite 7468, ruff clean) — teardown now also stops a verified port listener when the recorded daemon pid is stale; live demo on the snapshot track's exact repro (old code rc=1 survivor alive, new code rc=0). stukos-fixture-discrepancy merged `8e398a8` in Phase 2 (gate suite 7468, ruff clean) — data-only: live-S2 Stukos thirst is 73909, not 74184 (74184 was the scratch fort's Stukos); no logic, nothing to deploy. PHASE 2 IN EFFECT (parent order 2026-12-06 ~22:46 PT): development back on the VM; his desktop ASLEEP (suspended ~23:10 PT, SUSPEND not hibernate); live S2 + year-run-336 paused with it; NO live deploys until wake. 3 tracks running on the VM: completed-ids-misbucket, snapshot-pre-tick-guard, stocks-gloss-observe. A runtime restart ~23:42 PT killed all VM processes (gate suite run interrupted, outcome unknown, re-run from scratch); track agents survived, worktrees/branches intact, scratch stacks rebuilt by the tracks. Year-run-336 DRIVER DEAD (run_end 04:44:37 UTC, tick_no 58, game tick 162794, "model failed 5 ticks in a row" under 0731 — 8192 tokens, no text; daemon 8790 + DF 5005 still up; resumable with --resume after wake). Live S2 daemon 4173086 on code `6594e37` (chain-gap + ghost-slab + labor-token-guard + hal-decider-worker-timeout + insane-dwarf-labor NOT live yet; probe-guard fix `fc3b702` IS on the live code's ancestry — it landed Dec 3, before the `6594e37` deploy base — but its S2 live proof is still owed). Diary cutover still pending parent clearance; freepi-fallback-alias gate still blocked; crash count 24 verified, watch the first post-deploy DF death's stack hash in logs/df-crashes.jsonl).
- Sources: git history (`git log --merges`, 295 merges, 1180 commits),
  the coordinator log (16,037 lines), the per-track briefs in
  `~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/`,
  and the gap register (`hidden_files/gap-register.md`, which lags
  the log — the log is the source of truth). Every entry below was
  checked against one of those sources; where a status is not
  recorded anywhere it says so instead of guessing.

## Current state (2026-12-06 ~23:08 PT / 2026-12-07 ~07:08 UTC)

- **DIRECTION — HAL as the live-loop decider (Mikey, 2026-12-06 ~08:34 PT, top priority):** stop using FreeInference and Free Pi as the live loop's LLM provider. HAL drives the fort himself going forward; the decider becomes HAL, not a DeepSeek call. Design: `hidden_files/hal-decider-bridge-design.md` — Shape B, async inbox, decider never waits (the loop keeps ticking on the rule engine; HAL steers it when a fresh HAL decision is waiting; ~25–50% of ticks at a 5-min worker cadence to start). Build track `hal-decider-bridge` is DONE, MERGED `2bedeaa`, DEPLOYED, and CUT OVER (2026-12-06 ~10:50 PT): config `decider: "external"`, `diary_enabled: false`, daemon 2930482; decider cron `urist-hal-decider` (5 min) running. **HAL's decisions (2026-12-06 ~09:46 PT): (1) APPROVED Shape B, async inbox, decider never waits. (2) Diary at cutover: PAUSE diary writes (GAP markers) and build the HAL diary writer as the immediate follow-up track — no DeepSeek carve-out. (3) Interim: keep the DeepSeek decider live until cutover; do not flip to rule-only now. (4) Decider cron cadence: 5 min to start.** First-hour status: cron visit 1 (10:58:53 PT) SUCCEEDED — decision posted (manager_order_create PrepareMeal x10, designate_gather [182,82,65,191,92,65], tick 19384, loop 2) — but the designate-dig deploy's daemon restart DROPPED it from the inbox (restart drops the inbox, by design) before any tick consumed it. Visit 2 (~11:04 PT) FAILED — fetch timed out on GET /v1/snapshot twice; no decision posted; loop rule-only. The snapshot endpoint hangs during post-restart initialization after a DF reload — DIAGNOSED 2026-12-06 ~11:18 PT: the worker's 30 s fetch timeout vs a cold collect that takes minutes (first post-restart tick: resume 19:03:28 UTC → first decisions 19:14:27 UTC). Visits 11:04/11:08 PT timed out; the 11:13 PT visit succeeded once the cache was warm. The loop was never wedged that time. **First HAL rows landed: 2923, 2924 (19:14:27 UTC, tick 15686), 2926, 2928 (19:17:43/19:18:31 UTC, tick 18809), decider `hal`, mixed with rule/safety_net rows — the designed Shape B mix. Early share 4/6, last-20 share 4 hal / 16 rule (20%).** The worker-timeout fix is MERGED `2668366` (Phase 2 gate, suite 7437, ruff clean): `fetch` polls the lock-free prompt route and waits out the cold cache within a 240 s budget; worker-side only, no daemon restart needed — it ships when the repo on his machine is next pulled. Rollback any time by flipping config back to `llm`. The HAL diary writer is MERGED `59d29f6` — the daemon restart blocked by the execution-risk notice has now happened by parent decision (daemon 3078048 on `59e36b2`, restarted 12:26:24 PT), but the diary cutover itself (config `diary_writer: "external"`, diary cron 15 min) is still pending parent clearance; diary remains PAUSED (`diary_enabled: false`, `diary_writer: "llm"`). Appoint-manager-window is MERGED `59e36b2` and its fix is LIVE in the window (see Implemented) — the cook chain unblock is now one appoint attempt away. The diary writer is a SECOND FreeInference consumer in the live loop (`daemon.py` `_write_diary_entry` uses `FreeInferenceClient("deepseek-v4-flash")`) — named in the design, decided separately. **Scope (Mikey, 2026-12-06 ~08:45 PT): temporary
  trial, "just for a while" — not a permanent switch. The provider path stays intact; do not
  rip out the provider code. The trial ends by flipping config back to `llm`.**
- **Live fort:** S2 **Mörulethad** (aquifer scenario, seed 110276,
  region 7, gen2 save `gen2-region7-00332-01-15`) on Mikey's machine
  (100.73.234.47, Tailscale). Daemon port 8766, DFHack RPC 5000,
  Xvfb :99, DF `/home/mikey/urist/third_party/df_47_05`, repo
  `/home/mikey/urist`, state dir
  `/home/mikey/.config/df-agent-harness-scratch-s2`.
- **Daemon:** healthy, pid **4173086** (restarted 2026-12-07 ~06:47 UTC for the edem-rebuild-restore deploy; code `6594e37` — the edem-chain-gap merge `ea2da26` is on main but NOT deployed, per the wind-down order), NRestarts=0. **Decider HAL (external) since the ~10:50 PT cutover** — the DeepSeek decider is idle; the FreeInference/Free Pi provider chain is untouched in the tree for the flip back. **Diary writing PAUSED** (`diary_enabled: false`, `diary_writer: "llm"`) — the HAL diary writer is MERGED `59d29f6`; the diary cutover (config flip + diary cron) is still pending parent clearance. Thinking ON on decision calls;
  max_tokens cap 8192, budget 90/75/15. The loop ticks on the rule engine and steers only when a fresh HAL decision waits (latest verified 3477, tick 386206, rule, at 1796626560 on daemon 4173086, after the deploy resume at 1796626303; fresh decisions 3458–3477 landed with timestamps after the resume).
  **WIND-DOWN (parent order 2026-12-06 ~22:46 PT):** his desktop suspends (SUSPEND via KDE PowerManagement, not hibernate) on the coordinator's clean-point report; the live daemon + DF pause with the machine and resume on wake. No deploys during wind-down (edem-chain-gap deploy owed on wake). Development relocates to the VM (Phase 2): VM worktrees under `~/workspace/df-agent-harness`, VM scratch stacks; the VM stack target is DISABLED — use recover.sh + install-supervisor.sh if the VM DF stack needs restoring, and verify a VM scratch DF comes up before relocating a track onto it.
  **Year-run-336: DRIVER DEAD, daemon + DF up.** The driver (was pid 4002605) exited on its own at 04:44:37 UTC (`run_end`, tick_no 58, game tick 162794, "model failed 5 ticks in a row" — Free Pi's 0731 returned 8192 tokens with no text, 5th consecutive failure; 41 model_failure rows in the log). Daemon 3754188 (127.0.0.1:8790) + DF 3754082 (RPC 5005) + Xvfb:105 still up and healthy. The run is resumable with `--resume logs/m1-year-run-336.jsonl` after wake — do NOT restart from scratch.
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
| Latent same-class exposure: insane dwarves in other selectors (from craft-toggle-no-citizen finding) | Unbriefed candidate. Planner rules 1b/1c + forge toggle via `stress.rank_candidates` (excludes category 0 only, not insane — VG-49 notes Raving with category 2), and `slab._first_without_labor` (no insane filter). idle.py's toggle is safe (`_is_workable` filters insane). `labor_toggle`'s pre-check uses the sanity-inclusive list, so any future insane-targeting emitter still gets the misleading "no such citizen" string; a fail-fast naming insanity would help diagnosis |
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

| Track | Brief | Worktree | Status |
|-------|-------|----------|--------|
| queue-wait-live-proof | `queue-wait-live-proof-brief.md` | `~/workspace/df-agent-harness-worktrees/queue-wait-live-proof` | MERGED `6ad9524` (proof-only, Phase 2 gate suite 7436 + 1 proven-environmental failure, ruff clean). Closes the stuck-brew-jobs live `job_queue_wait` proof; nothing to deploy. |
| quicksave-probe-guard | `quicksave-probe-guard-brief.md` | `~/workspace/df-agent-harness-worktrees/quicksave-probe-guard` | MERGED `a70e71e` (proof-only, Phase 2 gate suite 7445, ruff clean). Re-verifies + live-proves on VM scratch the probe-guard fix `fc3b702` (on main since Dec 3); S2 live proof + stall re-measurement still owed after deploy. |
| completed-ids-misbucket | `completed-ids-misbucket-brief.md` | `~/workspace/df-agent-harness-worktrees/completed-ids-misbucket` | RUNNING (spawned ~00:40 PT Dec 7). `_completed_ids` keyed by bare id mis-buckets a vanished job as "completed" when a different-type job reuses the id within 20 polls; re-keying must preserve the pinned untyped-corroboration behaviour. |
| hal-decider-worker-timeout | `hal-decider-worker-timeout-brief.md` | `~/workspace/df-agent-harness-worktrees/hal-decider-worker-timeout` | MERGED `2668366` (Phase 2 gate passed on the VM, suite 7437, ruff clean). NOT DEPLOYED as a daemon change — worker-side only, ships on next pull. |
| labor-token-guard | `labor-token-guard-brief.md` | `~/workspace/df-agent-harness-worktrees/labor-token-guard` | MERGED `9750820` (Phase 2 gate passed on the VM, suite 7427 + 1 proven-environmental failure, ruff clean). NOT DEPLOYED — deploy on wake. |
| insane-dwarf-labor | `insane-dwarf-labor-brief.md` | `~/workspace/df-agent-harness-worktrees/insane-dwarf-labor` | MERGED `dd1141f` (Phase 2 gate passed on the VM, suite 7445, ruff clean). NOT DEPLOYED — deploy on wake. |
| snapshot-endpoint-live-proof | `snapshot-endpoint-live-proof-brief.md` | `~/workspace/df-agent-harness-worktrees/snapshot-endpoint-live-proof` | MERGED `6f154fa` (proof-only, Phase 2 gate suite 7453, ruff clean). Warm cache ~1 ms proven across 6 daemon restarts on VM scratch; in-flight 503 fail-fast proven 4/4; real finding: the ~50 s pre-tick window is unprotected (fetches barge, delay cache-warm up to +35.8 s) — fix track snapshot-pre-tick-guard running. Nothing to deploy. |
| snapshot-pre-tick-guard | `snapshot-pre-tick-guard-brief.md` | `~/workspace/df-agent-harness-worktrees/snapshot-pre-tick-guard` | RUNNING (spawned ~01:15 PT Dec 7). Fix the pre-tick window: a warming flag from daemon/planner-thread start so snapshot fetches at +35/+50 s after start 503 instead of barging; re-run the proof track's run A timing (503s at +35/+50 s, warm ≈ baseline). |
| teardown-8798-free-port | `teardown-8798-free-port-brief.md` | `~/workspace/df-agent-harness-worktrees/teardown-8798-free-port` | MERGED `927418a` (test-only, Phase 2 gate suite 7445, ruff clean). The teardown e2e test no longer hardcodes scratch ports; nothing to deploy. |
| mood-detection-announcement-type | `mood-detection-announcement-type-brief.md` | `~/workspace/df-agent-harness-worktrees/mood-detection-announcement-type` | MERGED `9fe2907` (Phase 2 gate suite 7453, ruff clean). Gap R3-P2-10 CLOSED (verdict TYPED): `moods.assess_mood_outcome` reads `announcement_type` first (CITIZEN_LOST_TO_STRESS 180 / BERSERK_CITIZEN 94, live-proved on VM scratch); text phrases are fallback only. No production caller yet — nothing to deploy. Follow-up spawned: day-events-insanity-kind (map 180/94 -> "mood" in the day-events feed). |
| day-events-insanity-kind | `day-events-insanity-kind-brief.md` | `~/workspace/df-agent-harness-worktrees/day-events-insanity-kind` | MERGED `a9d7200` (Phase 2 gate suite 7456, ruff clean). R3-P2-10 follow-up DONE: CITIZEN_LOST_TO_STRESS (180) and BERSERK_CITIZEN (94) -> "mood" in the day-events feed; map-only, nothing to deploy. |
| teardown-kill-by-port | `teardown-kill-by-port-brief.md` | `~/workspace/df-agent-harness-worktrees/teardown-kill-by-port` | MERGED `f6642a5` (Phase 2 gate suite 7468, ruff clean). Teardown now also stops a verified port listener when the recorded daemon pid is stale (same cwd/cmdline verification, foreign/live refusals, exit 3 kills nothing); live demo on the snapshot track's exact repro. AGENTS.md scratch-stack section updated in the same change. Nothing to deploy (tooling only). |
| stukos-fixture-discrepancy | `stukos-fixture-discrepancy-brief.md` | `~/workspace/df-agent-harness-worktrees/stukos-fixture-discrepancy` | MERGED `8e398a8` (Phase 2 gate suite 7468, ruff clean). Data-only: live-S2 Stukos thirst is 73909, not 74184 (74184 was the scratch fort's Stukos); no logic, nothing to deploy. |
| stocks-gloss-observe | `stocks-gloss-observe-brief.md` | `~/workspace/df-agent-harness-worktrees/stocks-gloss-observe` | RUNNING (spawned ~01:58 PT Dec 7). Queued audit #13 candidate: gloss the stocks line in observe.py render_text the same way as the assembler head (units vs stacks, food vs edible raw), so the two renderings agree. |
| ghost-slab-stone-zero | `ghost-slab-stone-zero-brief.md` | `/home/mikey/urist-worktrees/ghost-slab-stone-zero` | MERGED `b8da10a` (Phase 2 gate passed on the VM, suite 7426, ruff clean). NOT DEPLOYED — deploy on wake. |

Done, awaiting deploy on wake: edem-chain-gap merged `ea2da26` (NOT DEPLOYED — wind-down rule; live proof of the first re-suspend + resume-all owed opportunistically after deploy). ghost-slab-stone-zero merged `b8da10a` (NOT DEPLOYED — wind-down rule; deploy on wake). labor-token-guard merged `9750820` (NOT DEPLOYED — wind-down rule; deploy on wake). hal-decider-worker-timeout merged `2668366` (NOT DEPLOYED as a daemon change — worker-side only; ships when the repo on his machine is next pulled). queue-wait-live-proof merged `6ad9524` (proof-only; closes the stuck-brew-jobs live `job_queue_wait` proof, nothing to deploy). insane-dwarf-labor merged `dd1141f` (NOT DEPLOYED — wind-down rule; deploy on wake). quicksave-probe-guard merged `a70e71e` (proof-only; fix `fc3b702` on main since Dec 3 and in the live code via `6594e37`; S2 live proof + stall re-measurement still owed after deploy). teardown-8798-free-port merged `927418a` (test-only; nothing to deploy). mood-detection-announcement-type merged `9fe2907` (Phase 2 gate suite 7453, ruff clean; gap R3-P2-10 CLOSED, verdict TYPED — the mood/insanity detector now reads `announcement_type` first; no production caller yet, nothing to deploy; day-events feed follow-up running as day-events-insanity-kind). snapshot-endpoint-live-proof merged `6f154fa` (proof-only, Phase 2 gate suite 7453, ruff clean; warm cache + in-flight 503 proven across 6 restarts, pre-tick-window finding recorded — fix track snapshot-pre-tick-guard running; nothing to deploy). day-events-insanity-kind merged `a9d7200` (Phase 2 gate suite 7456, ruff clean; R3-P2-10 follow-up DONE — 180/94 -> "mood" in the day-events feed; map-only, nothing to deploy). teardown-kill-by-port merged `f6642a5` (Phase 2 gate suite 7468, ruff clean; teardown kills a verified port listener when the recorded pid is stale; live demo on the snapshot repro; tooling only, nothing to deploy). stukos-fixture-discrepancy merged `8e398a8` (Phase 2 gate suite 7468, ruff clean; data-only — live-S2 Stukos thirst 73909, not 74184; no logic, nothing to deploy). edem-rebuild-restore merged `6594e37`, DEPLOYED daemon 4173086 (verified: fresh decisions 3458–3477 tick 386206). Year-run-336 driver DEAD (run_end 04:44:37 UTC, tick_no 58, game tick 162794, "model failed 5 ticks in a row" under 0731); daemon 3754188 + DF 3754082 + Xvfb:105 still up; resumable with --resume after wake. All his-machine scratch stacks verified DOWN except year-run-336's. Hal-diary-writer merged `59d29f6` (diary cutover still pending parent clearance). Freepi-fallback-alias gate STILL BLOCKED pending parent clearance. Run-review DONE (report in `hidden_files/run-review-2026-12-06.md`, 27.8 KB).

## Queued — every owed item, in priority order

Brief paths are under
`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/`
unless noted. "Unbriefed" means no brief file exists yet — write one
from the cited evidence before spawning. Priority: deaths/survival
first, then model-effectiveness, then the rest (closure mandate:
merged, deployed, live-proved where owed, or explicitly closed with
the reason logged).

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
| Scratch bus carries no job_completed rows (from diary-brew-feed finding) | Unbriefed candidate. At proof time the scratch bus (`state/events.jsonl`) carried NO `job_completed` rows at all — the watch log is the feed's source here; the bus drain lags or only carries rows the daemon processed. Not investigated further; the feed reads both |
| Reaction drink exists ~15 ticks before JOB_COMPLETED (from diary-brew-feed finding) | Note, no action. Trend sample at 155999 already read 105; event at 156014 — inside the fix's window either way |
| _stock_change_pairs only matches integer endpoints (from diary-brew-feed finding) | Trap for future repro authors. Claims built from float trend values ("87.0") pass vacuously. Use ints |
| Paused loop leaves the game running (from snapshot-endpoint finding 1) | **DONE** — merged as `f695948` (fix `8130e74`, branch `track/paused-loop-unpause`, see Implemented). The race is closed under the tick-end lock; live scratch proof on the real 336-04-13 fort. Deployed 2026-12-05 ~20:48 PT as part of `69657e1`. |
| POST /v1/control/quicksave timeout shape (from snapshot-endpoint finding 2) | **DONE** — merged as `d8a0b50` (see Implemented; track `f2effed`). Live: ack 0.001 s while the save ran 14.4 s; health busy during, clean after |
| Diary wound date-attribution (from diary-dwarf-form finding, d13ee23f) | **DONE — merged as `43866e6` (see Implemented)**. Track `diary-wound-date-attribution`, brief `diary-wound-date-attribution-brief.md`, spawned 2026-12-05 ~23:18 PT (backfill for the merged M1 end-diary track). The dwarf-form claims match dwarves first recorded wounded YESTERDAY (337-03-09 claimed 1 = Edëm Ulzesttulon first recorded 03-08; 337-03-21 claimed 2 = Etur Koloddom + Dodók Edëmathel first recorded 03-20) — the model counts the freshest `(first recorded DATE)` thread lines and drops the date. Open question: why, and whether the bare-count validator should require a date or names alongside a wound total. Update 2026-12-05 ~23:17 PT: `wounds_new_today` now EXISTS (M1 end-diary track, `9c0a376` — it sums wound_new diff counts); on the two checkable dates it is 0, so the d13ee23f conclusion stands (the claims still would not have been accepted as day totals). The track must use it, not duplicate it |
| Gather family absent on a cold cache (affordance A/B follow-up, `e40a3a3`) | **DONE — merged `dc0aec9`, deployed 2026-12-06 ~01:20 PT (daemon 2430594).** Diagnosis (pinned): NOT pre-`fc19146` — both `fc19146` and `ef5dcb6` are ancestors of the A/B code `69657e1`. The A/B arms ran with the loop PAUSED and the warm-up lives inside `_planner_tick`, which returns at once while paused — `_derive_gather_box` never ran in either arm (zero `gather_box_diag` rows). Fix: derive once per snapshot fetch in the route, loop-paused only. Live before/after on scratch: BEFORE no gather line; AFTER `Gather: gather plants at [181, 159, 65, 191, 169, 65] — 501 unmarked brewable shrubs there`, plus designate end-to-end (21 shrubs marked, 18 jobs, box re-derived moved). The dead-shrub re-gather is explained, not a handler bug: `task:gather` anchors on shrubs[0] (dead on this fort), the refusal fired correctly, its remedy was absent. Follow-up: dig-site tick-1 fix (`61f55a2`) has the same loop-paused limitation — merged `bab0413`, deployed 2026-12-06 ~02:20 PT (daemon 2489939). The poisoned empty-areas cache also affects the tick path's on-demand warms — merged `6fd35b0`, deployed 2026-12-06 ~03:05 PT (daemon 2539207) |
| M1 driver 120 s HTTP timeout (build-workshop-timeout follow-up) | **DONE — merged `cdb01ed`, NO DEPLOY (driver script only; see Implemented).** Fix landed: `ACTION_POST_TIMEOUT_S = 660` (600 s daemon build backstop + 60 s margin) for `do_action`/`run_task` only; control POSTs keep 120 s. Live before/after on scratch: BEFORE clothier `action_error: timed out` at 120.1 s while the daemon completed the build (bldg_43 built); AFTER `action` ok=true, 150.8 s wall, counted in `actions_taken`. Stuck control: stub daemon that never answers → timeout at 660.1 s, tick ends, run ends normally, exit 0, game paused. Follow-ups: Free Pi intermittently serves `deepseek/deepseek-v4-flash-0731` instead of the requested `deepseek-v4.1-flash-1017` (3 of 4 runs, tick-1 model calls burned 8192 tokens, no text, `model_failure`) — merged `dfc468d`, deployed 2026-12-06 ~04:22 PT (see Implemented; the PROOF.md §7 record is corrected there: run 4 tick 1 burned 6862 and DID return text); other workshops unmapped — merged `36f178b`, deployed 2026-12-06 ~07:35 PT (see Implemented) |
| Rejected diary entry texts are never logged (from diary-dwarf-form finding, d13ee23f) | **IN PROGRESS — track spawned 2026-12-05 ~22:00 PT** (brief `diary-rejected-text-logging-brief.md`, worktree `/home/mikey/urist-worktrees/diary-rejected-text-logging`). diary_error detail is only `diary write failed: <exc>` + traceback; GAP markers carry the error message only; `write_ai_entry` keeps the rejected text in memory only. No retained text exists anywhere to investigate a rejected entry. Fix: log the rejected text (or at least the failing sentence) in the diary_error detail so future investigations can read it. Small, well-scoped |
| Clothing-weave-reachability | **DONE** — merged as `714f06a` (see Implemented). Caveat: the proof moved forts mid-track (244 died, 243-12-18 backup used); the UpStair mechanism failed on the dying 244 fort (designations consumed, no job — miners depressed/dead) but works on the healthy 243 fort; documented in the commit message, not fixed in code |
| verify_dig false-positive for down-stair on an existing stair tile (from clothing-weave finding) | **DONE** — merged as `d569d81` (see Implemented) |
| Cloth-stockpile planner rule (from clothing-weave finding) | Deliberately skipped by the track. The weave itself proves thread reaches the fort level (weaver carries it to the loom); a stockpile would only make it persistent. The brief's mechanism list names it as an option, not a requirement |
| Dig-ok1 stone | Unbriefed. dig_to_completion ok=1 but stone still 0; the model dug a down-stair at (92,96,64) for the slab chain |
| GLM Tier 1/2 | **MERGED `3c11731` 2026-12-05 ~17:25 UTC — finish-line item CLOSED.** Reconcile-2 track (7c3235c7) completed: branch `track/glm-tier1-tier2-rebased-3` @ `092e1ce`, base origin/main `64db772` (main moved twice mid-track: 330b3e6 → 64db772 → 2654068; the pushed branch was not rebased again — merge previewed clean and verified with a throwaway test-merge `9ab37c9`: 6716 passed, ruff clean). Diff 18 files +1411/−54. Exactly one conflict (`events.py` at the 9752418 replay), resolved with `checkout --ours` (verified ours == main's `events.py` byte-for-byte) — GLM's attribution dropped, only the freshness hunks survive in `events.py` (+47/−0); outside `events.py` the rebased diff is content-identical to `497046b`. One forced deviation: GLM's reaction cancel test asserted the prefix rule; reworked to the full live announcement name ("Brew drink from plant") in `092e1ce`. Coordinator gate on the merged tree (`20f1a67`): suite **6716 passed, 2 skipped, 13 deselected, 1498 subtests**; ruff clean; catalog compact 43,212/43,300, headroom 88. Scratch proof (reconcile-2): cancel attribution PASS (`CustomReaction {queued 2, completed 0, cancelled 1, vanished 1}`), daemon + freshness PASS (`/v1/status` freshness block, age_s 17.5). Deploying now under standing approval. GLM stays rejected for live latency; decider/diary-writer models and the live FreeInference key untouched. **DEPLOYED 2026-12-05 ~17:30 UTC: new daemon pid 1655549, healthy, df_reachable; fresh decisions 1877 (llm ok=1) and 1878 (rule ok=1) at 17:33:29 UTC on the new code; `/v1/status` serves the freshness block live (`age_s` 30.4).** Live proof still owed after deploy: dig gate, stop() join, diary bound, cancel attribution at the next real live cancel |
| Year-tier | **RUNNING — track `year-tier-scoping`, brief `year-tier-scoping-brief.md`, spawned 2026-12-05 ~23:30 PT** (backfill for the merged farm-plan track; finish-line item). `r2-6-year-tier` (2446534) merged year tier as pure logic; what is owed is proving it live. Scope first: what counts as proven (anchor-only vs full 6-scenario matrix), driving route (M1 driver vs live daemon loop), a short pilot with measured pace — do NOT launch the full 336-day run in this track |
| Appoint incidentals | Unbriefed. remote-server.json allow_remote note; ui._screenshot xwd no-op on his machine; stale FREEINFERENCE_DEFAULT_MODEL comment in m1_driver.py ~75 |
| Planner brewable-units reasons + Kitchen name lists | Unbriefed candidates (brewable handoff follow-ups). The live "8 brewable plants" citation is suspect, unproven |
| HELD-brews count (from brew-shortage handoff) | **DONE** — merged as `14ad01b` (see Implemented) |
| Stuck-craft job_13392 silencing rule 1f | Candidate, unbriefed |
| Deaths-fort-attribution | `deaths-fort-attribution-brief.md`. ~30 unit_death rows for units 10763–10781 with no history; those units do not exist in the game's unit list (verified via Lua) — world-history death noise surfaced as fort deaths |
| Ghost slab chain, workshop-present + stone 0 (from audit #11 finding 1) | Unbriefed candidate. Workshop present + stone 0 keeps the old engrave-and-place form — the make-slab step is also blocked at stone 0, so the same hole exists one step further down the chain |
| Daemon task:brew guard in-flight gap (from held-brews finding 2) | **DONE** — merged as `4fc5dc9` (see Implemented). BLOCK proof is test-only (live BLOCK not achieved — fort ran out of plants); live proof owed at the next live task:brew call with in-flight brews held |
| Rotten plants counted as brewable (from daemon-task-brew-guard finding 1) | **DONE — already fixed 2026-12-05, entry was stale (corrected 2026-12-06 ~20:05 PT).** `stocks.lua` DOES exclude rotten/forbidden PLANTs from brewable stock: `add_mat` returns early on `it.flags.rotten or it.flags.forbid`, and `brewable_stacks` counts only unrotten/unforbidden plants, reported separately as `brewable_rotten_stacks` / `brewable_forbidden_stacks` (see `materials.py:506`); the Queued entry predates the fix. The stuck-brew legs still saw rotten-plant brew cancels because the STACKS were rotten at queue time on those backups — the filter counts them as not-brewable, it does not make them fresh. No track spawned on this item. |
| Cancellation misattribution in task:brew (from daemon-task-brew-guard finding 2) | **DONE** — merged as `17cce5a` (see Implemented) |
| brews_held transiently double-counts claimed-but-not-started brews (from daemon-task-brew-guard finding 3) | Unbriefed candidate. Claimed jobs stay in `world.jobs.list` until they start (observed queued=7, in-flight=1, held=8 with 7 real brews; persists ~1200 ticks, the walk to the still). Guard can transiently over-refuse during the walk phase (safe direction). Future refinement could exclude `worker != None` from the queued side — deliberately not done by the track |
| Stukos fixture discrepancy (from death-re-diagnosis finding 2) | **DONE — merged as `8e398a8` (see Implemented).** The comment was wrong; the stored S2 row was right: live-S2 Stukos thirst is 73909, 74184 was the scratch fort's Stukos. 5 files, +11/−9, no logic. |
| Dig-site tick-1 hole (from cold-cache finding 1) | **DONE** — merged as `61f55a2` (see Implemented). Finding 3 (`_sites_cache` / `_placement_cache` stay previous-tick) judged OUT of this change: the snapshot degrades to no site (never a guessed build), every build re-verifies at build time, and `_derive_sites` is the wedge-prone derivation (12+ min RPC wedge 2026-12-03) — moving it before the snapshot would put a wedged tick before any snapshot is recorded. Separate change, separate risk |
| Craft-futility block is in-memory only (from audit #12 finding 2) | Unbriefed candidate. The block (`_last_failure`) is never reloaded from the journal — every daemon restart wipes it AND the futility count, so the loop re-runs up to 4 futile queues after each restart before re-engaging (same on a save reload, plus the rewind-clear). Journal-backed failure memory would fix this, but that is a bigger change to the whole backoff system, out of the audit track's scope |
| Focus jumps are resets, not increments (from audit #12 finding 3) | Open question, unbriefed. A craft sets the maker's focus to ~+380 regardless of depth. Explains Kib's unexplained +19k jump in the scratch run (same mechanism, non-craft route unknown) |
| Loop-detector count discrepancy (from audit #12 finding 4) | Open question, unbriefed. Audit said needs:craft ×16, the live journal copy had 6 rows (possibly rotation across 109 daemon restarts) |
| scratch_daemon.py init refuses worktree DF dirs (from audit #12 finding 5) | Unbriefed candidate. The guard assumes `repo_root/third_party/df_47_05` is the live tree — hand-written `config.json` + direct `dfh.py` start is the established workaround |
| Scratch DF unexplained exit (from audit #12 finding 6) | Watch item. Scratch DF died in run 2 with no crash signature in gamelog, no OOM; daemon kept running. Planner-only change, died between ticks during normal simulation — worth a watch, not attributable to this change |
| _plants_action mislabels mark-consumed-without-job (from sterile-shrub finding) | **DONE** — merged as `5a78ec4` (see Implemented). Live proof explicitly closed as not achievable (rare outlier, 1 instance) — see the Implemented row for the coordinator call |
| Live mark_consumed demo needs a new trigger idea (from plants-action-mislabel finding) | Unbriefed candidate. Mark-consumed-without-job is a rare outlier with no known mechanism (1 known instance, never recurred in ~258k shrub-seconds). A live demo needs a new trigger idea |
| Re-marking a jobbed shrub duplicates the GatherPlants job (from plants-action-mislabel finding) | Unbriefed candidate. Re-marking a jobbed shrub spawns a DUPLICATE GatherPlants job (12401 + 14040 at (0,1,65)). Whether the game dedups them later (one completes, the other cancels?) is unobserved — possible wasted dwarf labour |
| Whole-field gather waits slow as the job queue grows (from plants-action-mislabel finding) | Note, no action. First-job latency 27–48s in the whole-field box, ~10–21s in the 50×50 box — poll overhead against a large job list, worth knowing for future sweep-style trials |
| S2-backup save drift (from plants-action-mislabel finding) | Note, no action. Save drifted since exp3 (2063 shrubs at load vs 2070 in exp3's snapshot; 2 of 4 residuals gone) — later tracks should not assume the exp3 snapshot is current |
| Live-shrub sterility residual (from sterile-shrub finding) | Unbriefed candidate. 4/2,070 live shrubs stayed sterile with no known cause (BILBERRY 39,48,65; FINGER_MILLET 106,68,65; CRANBERRY 171,176,65; CELERY 173,179,65) — not dead, not one species, not one growth-timing pattern; live-shrub sterility is at least partly transient (6 of 10 earlier residuals later proved fertile). The track deliberately did NOT shorten the gather timeout — fertile latency ~1.3s but live-loop load risk + this unexplained class make it a separate decision |
| Stocks gloss in observe.py render_text (from audit #13 finding) | Unbriefed candidate. Same confusion lives in a second rendering: `observe.py:814-824` prints "food 346u (187 stacks), edible raw 329u" with no gloss. Follow-up: gloss it the same way as the assembler head |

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
| Labor-token guard in labor_toggle (from labor-toggle finding) | Unbriefed candidate. Validate the labor token against the live enum before the Lua call, so a guessed token fails fast with a named error instead of a Lua unknown-labor failure. Separate decision, not built by the track. |
| Insane dwarves pass the labor pre-check but fail in Lua (from labor-toggle finding) | **DONE — merged `dd1141f` (see Implemented).** Python owns the sanity rule: `labor_toggle` refuses an insane citizen as a precondition naming dwarf + mood before any Lua call; `act_labor.lua` names an insane-only match instead of lying `no such citizen`; snapshot unchanged (LP-21). Live-proved on a VM scratch fort with a real Raving dwarf (Logem Uzolònul, mood 6). |
| _completed_ids cross-type 20-poll mis-bucket residual | Finding from daemon-cumulative-row (STATE.md, deliberately not fixed): `_completed_ids` is keyed by bare id — a stale entry + a different-type job reusing the id and vanishing within 20 polls would be mis-bucketed as "completed" instead of vanished/cancelled (wrong bucket, not absent outcome). Re-keying would change pinned untyped-corroboration behavior (`note_completed([7])` must still corroborate a typed FellTree job). Same id-only shape on `unit_death:{uid}` — noted, out of scope |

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
- **Diary wound-count validation (GLM proof finding 2):** **DONE** — merged as `b87b245` (see Implemented). Follow-ups: the dwarf-form class was investigated as track d13ee23f and **CLOSED — premise refuted, no code built**: the "newly wounded today" reading does not hold (337-03-09 claimed 1 vs feed 7, 337-03-21 claimed 2 vs feed 10 — newly-wounded-today is 0 on both by two feed-native signals plus a raw-SQL check; the claims match dwarves first recorded wounded YESTERDAY — a date-attribution failure, not a missing count). Do NOT queue a "newly wounded today" feed count. Rejected entry texts are never retained anywhere (diary_error detail is only exception+traceback; GAP markers carry the error message only; `write_ai_entry` keeps the text in memory only) — step 1 as literally written ("read the rejected entry texts") was unfulfillable; the track grounded the claim by rebuilding feeds instead. Two findings queued: (a) why the model counts yesterday's first-recorded arrivals as today's (date dropped from thread lines) and whether the bare-count validator should require a date or names alongside a wound total; (b) rejected diary entry texts are never logged — log the rejected text (or the failing sentence) in the diary_error detail so future investigations can read it. Retrospective feed rebuilds are polluted by the LP-14 modulo rule (year wrap pulls next-year samples into old-date feeds — T inflated 24→39 etc.; the live daemon never sees this, but old-date reconstructions are unreliable; the two 337-03 dates match exactly because no year boundary intervenes). The bare-count check only fires on number-before-keyword in one clause, so "the wounded count is down to five" passes unchecked even when the feed says 9. Evidence: recon scripts + DB copies in `/tmp/diary-wound-recon/` on Mikey's machine (ephemeral — `/tmp` does not survive a VM replacement; the numbers are in the track handoff in the coordinator log).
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
  protection), R3-P2-5 (scoring milestones farm/trade/mood always
  False), R3-P2-6 (clean base is a single 19 MB gitignored copy),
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
  landed in part; check the log), R2-22..R2-35 (Free Pi JWT expiry,
  stale-cache invalidation, diary validator gaps, HARNESS_ROLE /
  MISTAKES tensions, step remainders, design-doc UNVERIFIED debt —
  104 marks), RA-1/RA-2/RA-3 (reopened by the uniform-bar audit:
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

## Appendix — full merge inventory (all 300 merges, from git log)

Every merge on origin/main, newest first. Subject lines are the
merge messages verbatim. Live-proof status for each is in the
curated Implemented section above where established; anything not
there has its status in the coordinator log, not here.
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

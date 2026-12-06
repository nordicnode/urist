# STATE — build_workshop timeout (track/build-workshop-timeout)

Base: origin/main `313b0d2` (M1 clock-advance slicing merged).
Worktree: `/home/mikey/urist-worktrees/build-workshop-timeout`.
Scratch only; live S2 daemon/fort untouched. Live DF PID 2132383
(RPC 5000) + live daemon 8766 verified running and left alone;
scratch uses display `:102`, RPC `5002`, HTTP `8787`,
state dir `/tmp/bw-timeout-state`.

## Step 1 — diagnosis (in progress)

### What the 120 s is (code path, pinned)

The 120 s is the action's own bounded wait, not the daemon's and
not the driver's:

- `actions.DEFAULT_BUILD_TIMEOUT = 120.0`
  (`src/dfagent_harness/actions.py:730`).
- `build_workshop` places via `act_build.lua`, then waits in
  `_wait_construction` → `_wait_for_paused` (1 s unpause bursts,
  re-pause, read while paused) until no `ConstructBuilding` job
  remains at the building's center, the building vanishes
  (cancelled), or the 120 s wall deadline expires → `ok=False`,
  `error_kind="timeout"`.
- The driver ALSO has a 120 s HTTP timeout (the M1 log records the
  same event as `action_error: timed out`), but the daemon-side
  wait is the 120 s that burns: the action itself ran the full
  120 s.

### What the game was doing (log evidence, all three events)

Three `build_workshop` timeouts on the same pristine state
(`gen2-region7-00332-0-00337-04-08`, 337-04-08, 32 citizens):

1. M1 day run, tick 2 (`logs/m1-20261206-021921.jsonl` line 24,
   `action_error` at 02:27:52): **Clothiers bldg_43**, fresh
   placement at site `(100,96,65)` (center `(101,97,65)` — the
   first site the tick-2 snapshot's Placement section listed).
   Tick-2 snapshot (tick 109773) lists NO clothier; tick-3
   snapshot (tick 119964) lists `Clothiers bldg_43 (under
   construction) at (101,97,65)`. The wait ran the fort from
   tick 109773 to **119746** — ~9,973 game ticks in 120 s wall —
   and the workshop still had not finished. Stone was 0, so the
   catalog order (BOULDER then WOOD) means it built from WOOD.
2. Affordance A/B arm A2d, tick 2 (`/tmp/sa_armA2d.jsonl` line 24):
   same shape, 2nd action after a `designate_dig`, model
   reasoning "start cloth production".
3. Affordance A/B arm B2, tick 1 (`/tmp/sa_armB2.jsonl` line 10):
   same shape, 2nd action after a `designate_dig`.

So the wait is NOT broken (the game ticked ~10k ticks during
it) and the game did NOT cancel the job (the building still
stood under construction afterwards). The `ConstructBuilding`
job persisted unworked for ~10k ticks.

### Candidates

- **H1 — workshop's own construction labor gates uptake
  (leading).** The harness currently believes VG-55: "no
  construction labor gates ConstructBuilding uptake — any idle
  dwarf builds it" (catalog `build_workshop` constraints;
  `survival.py` rule 1e2). But the forge-anvil track proved the
  opposite for the forge live 2026-12-04: its
  `ConstructBuilding` job sat unclaimed 15+ min with MASON
  only, claimed 20 s after FORGE_WEAPON was enabled. By the
  same rule a Clothier's shop would gate on CLOTHESMAKING.
  The fort's profession list (tick-3 snapshot) has NO Clothier
  (Dwarven Baby 5, Animal Caretaker 5, Woodcutter 4, Herbalist 3,
  Bone Carver 3, Miner 2, Dwarven Child 2, Carpenter 1) — but
  profession != labor, so this needs a live labor census, not
  the snapshot.
- **H2 — idle boundary (VG-34/35).** No dwarf ever went idle
  during the wait (all 32 chained on long jobs). VG-34 proved
  this shape on a 1-citizen fort (16k ticks, labor held, dwarf
  never idle); on a 32-citizen fort for 10k ticks it is
  implausible but untested — the probe counts idle dwarves
  per sample.
- **H3 — claimed but stalled.** A dwarf took the job but never
  finished (cannot reach the site / fetch the material item).
  Distinguished live by the job's `worker` field: H1/H2 read
  `worker: null` the whole wait; H3 reads a worker id with a
  stuck stage.
- **H4 — wait broken / game paused (REFUTED).** The clock
  advanced 109773 → 119746 during the wait, so bursts did
  unpause the game.

### Experiment (scratch, pristine 337-04-08 state)

`proof/build-workshop-timeout/probe_build.py`:

- Phase 0 (paused baseline): labor census — who holds
  CLOTHESMAKING / CARPENTER / MASON; idle citizens; stocks
  (wood/boulder); pending ConstructBuilding jobs.
- Phase 1 (reproduce): `build_workshop("clothier",
  (100,96,65), build_timeout=30)` — same code path, short
  bound; expect `ok=False`, `error_kind="timeout"`.
- Phase 2 (observe ~150 s): burst loop (2 s unpause, re-pause,
  read) sampling building stage, the ConstructBuilding job's
  `worker`/`suspend`, idle citizens + their labors, tick.
- Phase 3 (causal test, only if the job sits unclaimed with
  idle dwarves present): enable CLOTHESMAKING on one idle sane
  citizen, watch for a claim; if none, CARPENTER, then MASON,
  then a suspend-one-long-job idle-boundary test. A claim
  following a labor enable within seconds pins H1 and names
  the labor.

### Fix (only after the probe pins the mechanism)

Not yet written. Expected shape if H1 pins: fail fast with a
named reason when no citizen holds the workshop's own
construction labor (same family as the forge gate), and/or
surface the blocker in the snapshot before the model proposes
it. Do NOT lengthen the timeout; do NOT weaken the stale-plan
guard (`STALE_ACTION_S = 45.0`).

## Verification (pending)

- Scratch live proof on the same pristine state (before/after).
- Offline suite with the exact AGENTS.md invocation + ruff.
- Proof under `proof/build-workshop-timeout/`.

## Scratch inventory

- Shared scratch DF tree:
  `/home/mikey/urist/scratch/snapshot-affordance-layer/df`
  (never `third_party/df_47_05`, never the live fort).
- Pristine save copy:
  `/home/mikey/urist/scratch/snapshot-affordance-layer/pristine-save/gen2-region7-00332-0-00337-04-08`
  (also present as a dated backup in the main save dir;
  the pristine copy is the one restored, never played in place).
- Scratch display `:102`, RPC `5002`, daemon HTTP `8787`,
  state dir `/tmp/bw-timeout-state`, poller parked
  (intervals 86400) while probing.

## Probe 3 — claim latency is the game's assignment pace, not Bembul's availability (2026-12-06 00:29 PT, exit 0)

`proof/build-workshop-timeout/probe3.py` (fresh pristine reload, clothier at
(100,96,65), 15 s place bound, then 2 s burst-observations until claim,
600 s wall cap). `probe3.jsonl` 28 rows, `probe3-summary.json`.

- Place at tick ~109713 (same pristine state). **Claim at tick 119245,
  t_wall_since_place 373.2 s — claim latency 9,532 ticks.** Third
  consistent measurement (probe2 phase B: 9,375–9,743; probe1: ~9.5k
  wall-implied). Claimant again Bembul (13525), the sole CLOTHESMAKER.
- Bembul took exactly ONE other job in the whole window: a Drink2 at
  [111,95,65] in the first two samples (t=13–26 s). From t≈39 s to the
  claim at t≈355 s he was `idle=True`, `other_jobs=[]`, parked at
  [3–5,16–18,66] (surface, map edge / wagon-meeting area), n_idle 20–27.
- The pending-job mix the whole time was tiny (~10–14 jobs total:
  Sleep 3–8, Eat 2–7, Drink2 1–6, ConstructBuilding 1, CustomReaction 1,
  occasionally SeekInfant/Clean). The fort is nearly jobless — Bembul is
  genuinely idle with nothing to do, and the game still takes ~9.5k
  ticks to assign him the one pending construction job.
- Full record at claim-1 (tick 118897): no current job, no mood
  (mood -1), goal "Create Great Artwork", stress category 6 level
  -64001 (very low), counters hunger 18478 / sleepiness 14159 /
  thirst 8127 (rising slowly — he is not eating/drinking/sleeping
  either). Needs dominated by deeply-unmet CraftObject (focus -41120,
  level 5) — a need, not a blocker. No break/party/social state is
  visible in the record. Emotions show a GhostHaunt HORROR (strength
  50) at ticks 118532/119136 — incidental, 10 ghosts in the fort.
- **Verdict: the ~9.5k-tick claim latency is NOT about Bembul's
  availability. He is idle and available the whole time.** It is the
  game's own assignment pace for this job with a single eligible
  dwarf. The craftsdwarf control (probe2 phase B, 20+ eligible
  dwarves) claimed+built in <15 s, so the sweep is not slow for
  construction jobs in general — the latency scales with the
  eligible pool. (Whether the internal period is per-dwarf or
  per-job is not directly observed, and does not change the fix.)

## Pinned mechanism (final)

1. A Clothier's shop's `ConstructBuilding` job is claimable only by a
   dwarf holding CLOTHESMAKER — the workshop's OWN construction labor.
   Bembul, the sole holder, claimed it 3/3 reproductions. This
   refutes the blanket VG-55 claim ("no construction labor gates
   ConstructBuilding uptake — any idle dwarf builds it", in
   `catalog.py` build_workshop constraints and `survival.py` rule
   1e2): VG-55 holds for the craftsdwarf's workshop (proven by the
   <15 s control) but NOT for the clothier's shop — same family as
   the forge finding (forge-anvil track, live 2026-12-04: forge job
   sat unclaimed 15+ min with MASON only, claimed 20 s after
   FORGE_WEAPON enabled).
2. With a single eligible dwarf the claim takes ~9.5k game ticks
   (9,375–9,743 probe2B; 9,532 probe3), plus ~4k ticks to walk over
   and build (3,972 probe2A; 4,005 probe2B) — **~13.7k ticks total
   placement→completion** — while the 120 s wall wait advances the
   game only ~10k ticks at best on this fort (M1: 9,973). The race
   is lost on the claim leg alone; the build leg adds ~4k more.
3. The wait is NOT broken (the game ticked ~10k ticks during it)
   and the game did NOT cancel the job (the building stood under
   construction afterwards, stage 0).

## Fix (to implement)

Two faces of the same gate, both named by the diagnosis:

1. **Fail fast when the workshop's own construction labor is held by
   nobody** (the job can never be claimed). Live-grounded map only:
   clothier→CLOTHESMAKER (this track, 3 reproductions),
   forge→FORGE_WEAPON/FORGE_ARMOR/FORGE_FURNITURE/METAL_CRAFT
   (forge-anvil track). Unmapped kinds fail open (old behaviour).
   Count only sane holders (insane dwarves don't construct, VG-14);
   fail open when the mood field is missing.
2. **Re-base the construction wait from wall seconds to game ticks**
   for `build_workshop`: bound 15,000 game ticks (measured
   13.5–13.75k + ~9% margin), with the wall timeout retained only
   as a dead-game backstop (600 s). This is the brief's "wait is
   bounded to the game's actual build pace" — NOT a longer wall
   number: the bound is the measured claim+build pace in ticks.
   `DEFAULT_BUILD_TIMEOUT` stays 120.0 for every other builder.
   The M1 driver's 120 s HTTP timeout is a separate, already-known
   limitation (same class as task:brew) — it will still report a
   client timeout while the daemon completes the action; hand to
   the coordinator as a follow-up, do not change the driver here.
3. Correct the stale VG-55 blanket claims in the comments that
   teach it: `actions.py` (docstring + VG-55 block +
   CONSTRUCTION_LABOR_BY_ITEM_TYPE comment), `catalog.py`
   build_workshop constraints, `survival.py` rule 1e2,
   `planner.py` (the two "able is any sane citizen" comments),
   `daemon.py` probe-origin comment, `idle.py` JOB_LABORS comment.
   Material-labor claims (no MASON/CARPENTER gate) stand and are
   left alone.

## Verification plan (uniform bar)

- Offline suite (exact AGENTS.md invocation) + ruff + pre-push
  self-review in SELF-REVIEW.md.
- Scratch live proof on the same pristine state, via the real
  daemon route with a long client timeout (the M1 driver's 120 s
  client timeout would fire first — use a direct route call):
  BEFORE (old code, probes 1–3): clothier → 120 s timeout.
  AFTER (fixed code): (a) clothier with Bembul holding
  CLOTHESMAKER → ok=True, ~13.7k ticks, ~3 min wall; (b) clothier
  with CLOTHESMAKER disabled on Bembul (sole holder) → fast
  precondition naming CLOTHESMAKER, nothing placed; (c)
  craftsdwarf control still fast.
- Proof under `proof/build-workshop-timeout/` (PROOF.md).

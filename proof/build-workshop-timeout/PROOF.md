# PROOF.md — build_workshop timeout (build-workshop-timeout track)

Branch `track/build-workshop-timeout`, base `origin/main` @ `313b0d2`.
Worktree `/home/mikey/urist-worktrees/build-workshop-timeout` (Mikey's
machine). Scratch only; the live daemon / live fort S2 were never
touched.

## 1. The mechanism (pinned, live)

The 120 s that burned was the action's own wait
(`actions.DEFAULT_BUILD_TIMEOUT = 120.0`): `build_workshop` places
via `act_build.lua`, then waits in 1 s unpause bursts until no
`ConstructBuilding` job remains at the building's center. Three
independent timeouts (M1 day run tick 2, affordance A/B arms A2d
and B2) all hit the same shape on the same pristine state
`gen2-region7-00332-0-00337-04-08` (337-04-08, 32 citizens):
**Clothiers bldg_43** at site `(100,96,65)`.

Live reproductions on that state (probes 1–3, `probe*.jsonl`):

- A Clothier's shop's `ConstructBuilding` job is claimable **only
  by a dwarf holding CLOTHESMAKER** — the workshop's OWN
  construction labor. Bembul Ustuthvúsh (id 13525), the sole
  holder, claimed it 3/3. This refutes the blanket VG-55 claim
  ("no construction labor gates ConstructBuilding uptake — any
  idle dwarf builds it"): VG-55 holds for the craftsdwarf's
  workshop (control below) but NOT for the clothier's shop —
  same family as the forge finding (forge-anvil track, live
  2026-12-04).
- With a single eligible dwarf the **claim takes ~9.5k game
  ticks** (9,375–9,743 probe 2; 9,532 probe 3), during which
  the eligible dwarf is idle and available (probe 3: idle 316 s
  wall, no other job after one Drink2, parked at the meeting
  area, pending-job mix only ~13 jobs). It is the game's
  assignment pace, not the dwarf's availability.
- After claim, walk + build takes **~4k ticks** (3,972 / 4,005).
  **Total placement→completion ≈ 13.7k ticks**, while the 120 s
  wall wait advances the game only ~10k ticks at best on this
  fort (M1: 9,973). The race is lost on the claim leg alone.
- Control: a craftsdwarf's workshop on the same fort, same
  tick, with 20+ eligible dwarves, claimed + built in **<15 s**.

## 2. The fix

`src/dfagent_harness/actions.py` (+ comment corrections in
`planner.py`, `catalog.py`, `survival.py`, `daemon.py`,
`idle.py`, `docs/ACTIONS.md`, `docs/PLANNER.md`,
`docs/STRESS.md`; `--build-timeout` help/default in
`scripts/dfh-act.py`):

1. **Fail fast when the workshop's own construction labor is
   held by nobody** — the job can never be claimed. New
   live-grounded-only map `WORKSHOP_CONSTRUCTION_LABORS`:
   `clothier -> (CLOTHESMAKER,)`,
   `forge -> (FORGE_WEAPON, FORGE_ARMOR, FORGE_FURNITURE,
   METAL_CRAFT)` (forge tuple moved here from `planner.py` —
   single source of truth, `planner._FORGE_LABORS` is now an
   alias). Unmapped kinds fail open (old behaviour). Only sane
   holders count (insane dwarves don't construct, VG-14);
   missing mood reads as sane; an unknown pool (units read
   failed) fails open. The refusal names the labor and the fix
   (`labor_toggle` first).
2. **The construction wait is bounded by game ticks, not wall
   clock** (new `_wait_construction_ticks`, used by both the
   VG-34 guard path and the fresh-placement path — the
   duplicated `_construction_done` closure is deleted):
   bound `DEFAULT_BUILD_TICK_BUDGET = 15000` game ticks
   (measured 13.5–13.75k + ~9% margin); the wall timeout is
   retained only as a dead-game backstop
   (`DEFAULT_BUILD_WALL_BACKSTOP_S = 600.0`). This is the
   brief's "wait bounded to the game's actual build pace" —
   NOT a longer wall number: the bound is the measured
   claim+build pace in ticks. `DEFAULT_BUILD_TIMEOUT` stays
   120.0 for every other builder. Timeout reasons name the
   bound that fired and the ticks elapsed, with `tick_budget` /
   `ticks_elapsed` in the detail.
3. The stale VG-55 blanket is corrected everywhere it taught
   the refuted claim (see SELF-REVIEW.md). Material-labor
   claims stand and were left alone where correctly scoped.

## 3. Live proof — AFTER (same pristine state, real daemon route)

`proof/build-workshop-timeout/verify_fix.py` +
`verify_failfast.py`, via POST `/v1/actions/build` on the
scratch daemon (8787, RPC 5002, display :102), fresh pristine
reload, game paused. BEFORE (probes 1–3, old code): clothier
→ 120 s timeout, 3/3.

| Step | Result |
|---|---|
| Clothier at (100,96,65) (the M1 site) | **ok=True, #43 built, stage 3, 178.8 s wall, 13,767 ticks** (tick 109713 → 123480) |
| Craftsdwarf at (109,88,65) (control) | **ok=True, #44 built, stage 3, 15.9 s wall** |
| Fail-fast (CLOTHESMAKER off on Bembul, clothier at (110,82,65)) | **ok=False, error_kind=precondition, 11.2 s wall, nothing placed** — "no citizen holds CLOTHESMAKER — a clothier workshop's construction job can only be claimed by a dwarf with one of those labors; enable CLOTHESMAKER on a dwarf first (labor_toggle) and retry" |

Raw: `verify.jsonl`, `verify-summary.json`,
`verify-failfast.jsonl`, `verify-failfast-summary.json`.
Game left paused; Bembul's CLOTHESMAKER re-enabled after each
toggle. The daemon log shows the known post-load Space-recovery
flake firing once during the builds (guard recovered it) — the
same flake probe 1 saw, handled, not part of this diagnosis.

Two proof-script lessons, both fixed in the scripts and worth
knowing: (a) `/v1/snapshot` returns rendered text sections —
tick/paused/sites come from its top-level `tick`, `/v1/pause`,
`/v1/status`, `/v1/sites`; (b) `/v1/sites` candidates are not
guaranteed free — a shrub at (98,93) sat inside both (97,92,65)
and (97,91,65), and the action's named alternatives ping-pong
between them; the fail-fast script filters candidates and tries
them in score order.

## 4. Gates

- Offline suite (exact AGENTS.md invocation): 6908 passed,
  2 skipped, 13 deselected, 1506 subtests passed (final full
  run on the committed tree; see suite log).
- `ruff check` on all changed files: clean. (`ruff format
  --check` is not the repo's gate — HEAD itself is not
  format-clean.)
- `TestBuild`: 23 passed (7 new: clothier/forge fail-fast,
  clothier/forge with-holder builds, insane sole holder,
  tick-budget expiry on both wait paths).
- Catalog pins re-measured: full compact catalog 43,570
  (< 43,600 cap, omitted `[]`); live catalog 37,615 (pin moved
  one +100 step, 37600 -> 37700, per precedent).
- Pre-push self-review: `SELF-REVIEW.md`, no open findings.

## 5. Follow-ups (for the coordinator, not this track)

- **M1 driver 120 s HTTP timeout.** The live loop is
  in-process (no HTTP) and benefits fully, but `m1_driver.py`
  posts actions with a 120 s client timeout: it will still
  log `action_error: timed out` at 120 s while the daemon
  completes the clothier at ~180 s (same class as task:brew).
  The driver's timeout needs raising (or the driver needs to
  poll for the outcome) before M1 can observe the completion.
- **Affordance surfacing.** The affordance layer's `build`
  line reuses `materials.check_workshop` (stocks + buildings,
  no units), so the own-labor gate is not yet surfaced in the
  snapshot before the model proposes a build. The fail-fast
  reason now names the fix; wiring the gate into the
  affordance build line is a follow-up.
- **Rule 1e2 targeting.** The suspend rule creates an idle
  dwarf but does not target the own-labor holder specifically;
  it reaches his job within a few ticks (one suspend per
  citizen per tick). Targeting the holder first would be
  faster for mapped kinds.
- **Other workshops are unmapped.** Only clothier and forge
  are live-grounded. Mason, carpenter, still, kitchen, loom,
  etc. fail open until each is grounded live — never assume a
  mapping from the wiki or the workshop's name.
- **VG-34 guard + tick budget.** A re-ordered build for a
  pending workshop waits a fresh 15,000-tick budget from the
  guard, not from the original placement. Correct (the guard
  cannot know the placement tick), but a build re-ordered late
  can still time out on the guard path even when the original
  wait would have covered it.

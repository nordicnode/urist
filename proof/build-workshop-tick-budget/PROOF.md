# PROOF.md — build-workshop-tick-budget

Branch `track/build-workshop-tick-budget`, base `origin/main` @
`42f3889` (rule-1e2-holder-first merged). Worktree
`/home/mikey/urist-worktrees/build-workshop-tick-budget` (Mikey's
machine). Scratch only; the live daemon / live fort S2 were never
touched.

## 1. Decision

**Flat raise: `DEFAULT_BUILD_TICK_BUDGET` 15,000 → 38,000 game
ticks. The 600 s wall backstop and the M1 driver timeout
(`ACTION_POST_TIMEOUT_S = 660`) do not move. Distance-aware is
refuted by the data (walk is ~1.2–1.5k ticks from any distance).**

38,000 = worst finished build (34,405 ticks, run C-FAR-NE2) +
~10% margin — the same shape as the original 15,000 over the
13,767-tick measurement. At the measured live pace (~77 ticks/s
wall, daemon route) 38,000 ticks is ~490 s wall, inside the 600 s
backstop, so the tick budget stays the binding bound on a healthy
fort and the driver timeout still outlasts it with ~170 s margin.

## 2. Measurements (live on scratch, pristine 337-04-08 fort)

Rig: own scratch DF tree, display :107 / RPC 5007, fresh pristine
reload per run. Holder = Bembul Ustuthvúsh (id 13525), the sole
CLOTHESMAKER holder on the fort (census-verified every run).
Each run gather-pins the holder (HERBALIST + gather box), executes
the live `construction_boundary_actions` holder-first suspends
each poll, places a clothier at the M1 site (100,96,65) via the
real `build_workshop` in a thread (default budgets), and polls to
completion or a 40,000-tick cap (60,000 for C-FAR-NE2). Phases:
claim = placement → holder takes the ConstructBuilding job;
walk = claim → holder within cheb 2 of the site centre
(101,97,65); build = arrival → stage 3. Poll resolution
~300–550 ticks per poll (one collect per ~15–35 s wall).

| run | claim (holder pos at claim, cheb/manh) | walk | build | total |
|---|---|---|---|---|
| C-NEAR | 4,245 ((18,30,66), 83/151) | 1,427 | 5,016 (1 drop) | **10,688** |
| C-FAR-NW | 5,280 ((14,23,66), 87/162) | 1,330 | 11,252 (3 drops) | **17,862** |
| C-MID | 8,705 ((22,30,66), 79/147) | 1,179 | 13,536 (2 drops) | **23,420** |
| C-FAR-NE | 8,210 ((3,16,66), 98/180) | 1,497 | unfinished at cap | **>40,000 (censored)** |
| C-FAR-NE2 (60k cap) | 7,450 ((17,25,66), 84/157) | 1,428 | 25,527 (3 drops) | **34,405** |
| C-SLOWPOLL (90 s poll sleep) | not observed (3 polls) | — | — | **14,945** |
| G-VG34 (guard run) | not observed (broke after guard check) | — | — | finished within 15k, ok=True |
| verify_fix (build-workshop-timeout track, idle holder, clean daemon route) | ~9,500 | ~4,000 walk+build | — | **13,767** |
| rule-1e2 live case (prior track) | ~6,000 | — | — | **>15,180 unfinished** |

Raw: `<tag>.jsonl` (every poll) + `<tag>-summary.json` per run;
`runs-summary.jsonl` aggregates them. (F-NEAR has a `.jsonl` but
no summary — it was killed mid-run once the forge diagnosis
below was established; see §5.)

### What drives the total

- **Walk is cheap and distance-insensitive: 1,179–1,497 ticks**
  across claim distances cheb 79–98 (manh 147–180), and 0 ticks
  in the after-run where the holder claimed already at the site.
  Walk varies by ~300 ticks while totals vary by ~24k. A
  distance-aware bound would be fitting noise — refuted.
- **Claim varies 4,245–9,743 ticks** (suspended-busy 4.2–8.7k
  here, idle ~9.5k in the timeout track, ~6k in rule-1e2). It
  is the game's assignment sweep, not distance: in every run
  the holder claimed from the NW map area (cheb 79–98) whatever
  the pin box was — he wanders there while idle/gathering, and
  the pin boxes only bias, never fix, his position.
- **Build phase varies 5,016–25,527 ticks and dominates the
  total.** The mechanism is visible in the poll transitions
  (same construction job id throughout, stage stuck at 0, then
  0→1→3 in C-FAR-NE2): the holder works the construction for
  ~1,000–1,300 ticks, **drops the job to Drink/Eat**, wanders
  idle (usually to the NW corner), and re-claims it later.
  Each drop costs ~2–8k ticks (re-walk ~1.3k + wander/reclaim
  lag 0.5–9k). Drops per run: C-NEAR 1, C-FAR-NW 3, C-MID 2
  (Drink2, then Eat), C-FAR-NE 3+, C-FAR-NE2 3 (Drink2, Eat,
  Drink2). This is genuine tick-domain game behavior — no probe
  action makes a dwarf drink or eat, the CBA suspends fired
  only pre-claim (6 in C-FAR-NW, 10 in C-FAR-NE, all on gather
  jobs, none after claim), and the drop windows do not align
  with gather designations (one top-up vs three drops in
  C-FAR-NW).
- **The distribution is heavy-tailed by construction:** each
  need interruption lengthens the run, which gives time for
  another interruption. One run in seven (C-FAR-NE) was still
  at stage 0 past 40,000 ticks. No flat bound that stays inside
  the 600 s wall backstop covers that tail — see §6.

### Controls

- **C-SLOWPOLL (14,945 ticks):** same setup as C-NEAR but the
  poll loop sleeps 90 s between polls, so the game runs mostly
  free (only 3 polls; phases coarse, total exact). The total
  lands inside the dense-poll range — dense polling does not
  inflate the totals. The totals are the game's own
  distribution, not a probe artifact.
- **C-FAR-NE2 (34,405 ticks):** repeat of the censored C-FAR-NE
  setup with a 60,000-tick cap. It finished, pinning the tail's
  scale: a second run of the same setup finished at 34,405
  after 3 need interruptions, where the first never finished
  inside 40,000. Same setup, 34k vs >40k — the tail is
  variance, not a different regime.

### Rig artifact (wall backstop)

The probe's own collects hold the game paused most of the wall
time (~17 ticks/s wall), so every build thread in measure.py
hit the 600 s wall backstop at ~10k ticks — the 15,000-tick
budget never fired in the rig. That is a rig artifact, not a
live-loop property: on the daemon route the same action runs at
~77 ticks/s wall (verify_fix: 13,767 ticks in 178.8 s). Tick
counts are unaffected by wall pace. The `build_thread`
timeouts in the run summaries all read "within the 600s wall
backstop (game advanced ~10k ticks)" for this reason; the
totals above come from the poll ticks, not the thread verdicts.

## 3. VG-34 guard still holds (G-VG34)

While a clothier (#43, stage 0) was pending, a second
`build_workshop` for the kind at (109,88,65) with a 200-tick
budget returned **ok=False, error_kind=timeout,
`already_under_construction: true`**, buildings 34 → 34, one
Clothiers building — no second workshop placed. The guard
holds under the holder-first rule. (That run's own build then
completed ok=True within 15,000 ticks.)

## 4. BEFORE / AFTER budget outcome

| finished total | vs old bound 15,000 | vs new bound 38,000 |
|---|---|---|
| 10,688 (C-NEAR) | completes | completes |
| 13,767 (verify_fix) | completes | completes |
| 14,945 (C-SLOWPOLL) | completes (by 55 ticks) | completes |
| 17,862 (C-FAR-NW) | **times out** | completes |
| 23,420 (C-MID) | **times out** | completes |
| 34,405 (C-FAR-NE2) | **times out** | completes |
| >40,000 (C-FAR-NE, censored) | times out | **still times out (residual tail, §6)** |

### Live-route AFTER check (after_verify.py)

One clothier build through the real scratch daemon route
(POST /v1/actions/build, daemon 8793, fixed code), holder
busy-gathering, sidecar executing the holder-first suspends:
**ok=True, #43 built stage 3, 199.6 s wall, detail
`tick_budget: 38000.0`** — the daemon ran the fixed code and
the build completed on the live route. Its total was
~8,800–10,700 ticks (placed ≈121,180 from direct-collect
polls; claim 125,614, walk 0 — the holder claimed already at
the site — done between the last stage-0 poll at 129,978 and
the POST return), so it would also have passed under 15,000:
it confirms the new code end to end but does not by itself
discriminate the bound — the discrimination is the table
above. Two caveats recorded: (a) the daemon's `/v1/snapshot`
tick lags the live game by thousands of ticks (planner ticks
take 160–290 s), so the after-run's total is bounded from the
sidecar's direct-collect polls, not from snapshot ticks
(`tick_place`/`tick_after` both read 118,291 from the stale
snapshot); (b) the sidecar's 30 s poll cadence missed the
stage-3 poll — completion is evidenced by the POST outcome,
not by a sidecar `done` record.

## 5. Forge: not measurable on the pristine fort

The brief's second mapped kind could not be run. Census: zero
forge-labor holders (FORGE_WEAPON was enabled on Bembul, as the
forge-anvil track did) **and zero accessible boulders**:
`probe_material` BOULDER → accessible 0 / total 1 (the one
boulder sits inside the embark wagon and does not count).
`build_workshop` raises deterministically
(`diagnose_forge.py`): `_Fail('no accessible material for a
forge workshop (needs 1 stone) — dig for stone first …')`.
The forge is BOULDER-only (fire-safe rule), so no material
substitution exists. F-NEAR polled 19k ticks with no building
ever placed and was killed once the diagnosis was established;
F-FAR-NW was not run — the blocker is site-independent. A
forge measurement would first need a dig for stone, which is
out of this track's scope; the forge's numbers would in any
case sample the same distribution (same sole holder, same
need-interruption mechanics) and would not change the decision.

## 6. Residual failure mode (documented honestly)

A build can still exceed 38,000 ticks: one run in seven did
(C-FAR-NE, still stage 0 past 40,000). The mechanism is
unbounded in principle — each Drink/Eat interruption adds
~2–8k ticks and buys time for another one. When it happens,
the action returns ok=False `timeout` while the game continues
building; the consequence is bounded by the VG-34 guard: a
retry waits on the pending construction instead of placing a
second workshop, and a later retry observes the completion.
The build is not lost, just late-observed. Raising the bound
to chase the tail (44k+) would collide with the 600 s wall
backstop at live pace (44k ticks ≈ 530–570 s wall) and turn
the tick budget into a wall timeout by another name — that is
why the bound stops at the worst finished build + margin.

## 7. Gates

- Offline suite (exact AGENTS.md invocation): **6,999 passed,
  2 skipped, 13 deselected, 1,521 subtests passed** (220.60 s).
- `ruff check` on changed files: clean.
- New tests: `TestBuildTickBudgetGrounding` (2 tests) — the
  bound covers the worst finished build (34,405) and stays
  inside the wall backstop at the measured live pace
  (38,000/77 < 600). Both pass.
- `TestBuild`: all pass (incl. tick-budget expiry tests, which
  use explicit small budgets and are unaffected).
- `TestActionPostTimeout` (driver 660 > backstop 600): unchanged
  and passing — the backstop and driver did not move.
- Catalog pins re-measured: full compact catalog cap 43,600 and
  live pin 37,700 both held in the suite run — no cap moves.
- Pre-push self-review: `SELF-REVIEW.md`, no open findings.

## 8. Files in this directory

- `measure.py` — the measurement runs (G-VG34, C-*, F-*, controls)
- `start_scratch.py` — own scratch DF (:107 / RPC 5007)
- `census.py` — holder / anvil census
- `clean_control.py` — clean-route control (not run: the
  timeout track's verify_fix already supplies that data point,
  13,767 ticks; C-SLOWPOLL is the stronger control)
- `diagnose_forge.py` — forge placement failure reproduction
- `after_verify.py` — daemon-route AFTER check (+ `after_verify.jsonl`,
  `after-verify-summary.json`)
- `<tag>.jsonl`, `<tag>-summary.json`, `runs-summary.jsonl` —
  per-run evidence

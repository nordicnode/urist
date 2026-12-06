# STATE — build-workshop-tick-budget

## Branch / base
- Branch: `track/build-workshop-tick-budget`, worktree
  `/home/mikey/urist-worktrees/build-workshop-tick-budget`
- Base: `origin/main` 42f3889 (rule-1e2-holder-first merged).
- No merge by this track; coordinator gates and merges. No
  deploy, no live daemon touch.

## Task (brief: hidden_files/build-workshop-tick-budget-brief.md)
`build_workshop`'s tick budget is 15,000 game ticks (600 s wall
backstop), set from one clothier measurement (~13,767 ticks).
The rule-1e2 track showed it can be too tight. Measure claim /
walk / build live on scratch across holder starting positions
for the clothier and at least one other mapped kind, then
decide: raise the flat 15,000, make it distance-aware, or keep
it and document the residual failure mode. If the 600 s wall
backstop moves, `ACTION_POST_TIMEOUT_S = 660` moves with it.
Verify the VG-34 guard still holds under holder-first.

## Rig
- Own scratch DF tree `/home/mikey/urist/scratch/
  build-workshop-tick-budget`, display :107, RPC 5007, logs
  /tmp/bwtb-*.log. Pristine save
  gen2-region7-00332-0-00337-04-08 reloaded fresh per run.
- Probe: `proof/build-workshop-tick-budget/measure.py` — one
  run per tag, gather-pins the own-labor holder (HERBALIST +
  gather box), executes the live `construction_boundary_actions`
  holder-first suspends each poll, places via the real
  `build_workshop` in a thread (default budgets), polls to
  completion or a 40,000-tick cap (60,000 for C-FAR-NE2),
  splits claim / walk / build from the holder's polled position
  and job. Poll cadence ~one collect per ~15-35 s wall,
  ~300-550 ticks — phase times carry that resolution.
- Rig wall pace is SLOW (~17 ticks/s wall: the probe's own
  collects hold the game paused most of the wall time), so a
  build thread can hit the 600 s wall backstop at ~10k ticks.
  That is a rig artifact, NOT a live-loop property (live daemon
  route: ~77 ticks/s, 13,767 ticks in 178.8 s). Tick counts are
  unaffected; the wall-backstop firings in the summaries are
  annotated as such in PROOF.md.

## Measurements so far (clothier, site (100,96,65), holder Bembul 13525)
| run | claim | walk | build | total |
|---|---|---|---|---|
| C-NEAR (pin near; holder actually NW at claim, cheb 83) | 4,245 | 1,427 | 5,016 (1 drop) | 10,688 |
| C-FAR-NW (claim cheb 87) | 5,280 | 1,330 | 11,252 (3 drops) | 17,862 |
| C-MID (claim cheb 79) | 8,705 | 1,179 | 13,536 (2 drops) | 23,420 |
| C-FAR-NE (claim cheb 98) | 8,210 | 1,497 | NOT FINISHED, >30k at the 40k cap | >40,000 (censored) |
| verify_fix (timeout track, idle holder, clean route) | ~9,500 | ~4,000 walk+build | — | 13,767 |
| rule-1e2 live case | ~6,000 | — | — | >15,180 unfinished |

## Findings
- VG-34 guard HOLDS under holder-first (G-VG34): second call
  while a clothier was pending returned ok=False timeout with
  `already_under_construction: true`, buildings 34 -> 34, one
  clothier building, no second placed. (That run's own build
  then completed within 15k ticks, ok=True.)
- Walk is CHEAP and distance-insensitive: 1,179-1,497 ticks
  from claim distances cheb 79-98 (manh 147-180). Distance-aware
  bound is NOT supported by the data.
- Claim varies 4,245-9,743 ticks (suspended-busy 4.2-8.7k,
  idle ~9.5k) — assignment sweep, not distance.
- Build phase varies 5,016-13,536+ ticks, driven by NEED
  interruptions: the holder drops the SAME construction job
  (job id persists, stage stays 0) to Drink/Eat, wanders idle
  (usually to the NW corner), and re-claims it later. Each drop
  costs ~2-8k ticks (re-walk ~1.3k + wander/reclaim lag).
  C-MID's transitions show Drink2 then Eat drops explicitly;
  C-FAR-NE had 3+ drops and was still stage 0 at the 40k cap.
  This is genuine tick-domain game behavior (needs), not the
  probe: no probe action makes a dwarf drink or eat, and the
  CBA suspends fired only pre-claim (6 in C-FAR-NW, 10 in
  C-FAR-NE, all on gather jobs).
- Forge NOT measurable on the pristine fort: zero forge-labor
  holders (FORGE_WEAPON enabled on Bembul as the forge-anvil
  track did) AND zero accessible boulders (probe_material:
  BOULDER accessible 0 / total 1 — the one boulder sits inside
  the wagon). `build_workshop` raises `_Fail('no accessible
  material for a forge workshop ...')` deterministically
  (diagnose_forge.py). F-NEAR was killed mid-run once that was
  established (no building ever placed, 19k ticks polled);
  F-FAR-NW not run — same blocker at any site. A forge
  measurement would first need a dig for stone, out of scope.
- Controls running: C-SLOWPOLL (same setup as C-NEAR, 90 s
  poll sleep — tests whether dense polling inflates totals)
  then C-FAR-NE2 (same setup as C-FAR-NE, 60k tick cap — pins
  the tail's actual finish).

## Decision (confirmed by the controls)
- Flat raise 15,000 → 38,000 ticks (worst finished 34,405 +
  ~10% margin), not distance-aware (walk 1,179–1,497 ticks
  from any distance). Wall backstop 600 s and driver 660 s
  unchanged (38,000 ticks ≈ 490 s wall at the live ~77
  ticks/s pace). The censored >40k run is the documented
  residual tail (need interruptions; VG-34 guard mitigates).
  Forge not measurable on the pristine fort (no holder, no
  accessible boulder). Full evidence in
  `proof/build-workshop-tick-budget/PROOF.md`.

## Status
- 2026-12-06 ~07:30 PT: measurements complete (5 clothier
  runs + guard + slow-poll control + 60k tail repeat + daemon
  AFTER run). Code changed (38,000), grounding tests added,
  docs updated. Full offline suite green (6,999 passed),
  ruff clean, catalog pins held. SELF-REVIEW.md written, no
  open findings. Ready for the coordinator's merge gate:
  commit + push next.

# thr-b-live-obs — THR-B live observation + register flips

Branch `track/thr-b-live-obs` off origin/main `c9656ef`
(contains thr-b-aged-promotion merge `47b719c` and seal-limits
merge `c9656ef`/`acc4c7c`). VM only; live fort untouched
(read-only journal query only). Scratch stack :175 / RPC 5075 /
recorded HTTP 8875 (no daemon; proof drives `Planner.tick`
directly), own DF copy under `scratch/thr-b-live-obs/df`, save
`brew-warn-base`. Stack file:
`~/workspace/df-agent-harness/scratch/thr-b-live-obs/stack.json`.
Log: `~/workspace/df-agent-harness/scratch/thr-b-live-obs/live-proof.log`.
Drivers: `bringup.py`, `live_proof.py` in this dir.

## Live-fort check first (read-only)

Live journal (`mode=ro`, latest id 1202): starved deferred
rows exist only pre-fix (needs:craft age 26544 id 971,
gather:brewable age 26724 id 1019); no starved row since, so
no live-fort starved execution has been observed yet — ages
reset on daemon restart and no deferral chain has rebuilt.
The owed observation is therefore done on scratch against the
merged main code, with the live journal's own ages/shapes.

## Live scratch proof (merged code)

Real `Planner.tick` on the scratch fort (1050-12-18, tick
423751170, paused); stub model decider returns live-shape
decisions (needs:craft P4 `queue_job make_craft` Craftsdwarfs
#10; fresh P1 production `make_barrel` / `make_cage` at
Carpenters #3 — make_cage is the live jail:cages shape,
journal id 1188; threat P1 `set_civilian_alert` Shelter).
Disclosed staging: deferral age seeded in
`_deferred_first_seen` to the live journal's actual
needs:craft ages (3215, then 26544) instead of advancing the
scratch game ~26k ticks between legs.

- Leg 1, age 3215 (below `STARVED_AGE_TICKS`=10000):
  `production:fresh-1` executed (barrel job 1437);
  `needs:craft` deferred `{age_ticks: 3215,
  effective_priority: 1, budget: other}`.
- Leg 2, age 26544 (starved) + threat P1 + TWO fresh P1
  production rows: executed order `threat:shelter_alert`
  first, then `needs:craft` (MakeCrafts job 1438 at
  Craftsdwarfs #10 pos [101,90,55], verified in re-collect);
  both `production:fresh-2` and `production:fresh-3`
  deferred age 0. Safety-net `drink:barrels` P1 failed
  between them (its own failure, survival budget; threat
  still first, craft still took the non-survival slot).
  Alert verified: `civ_alert_idx=2`, Shelter Alert burrows
  [0]. Paused at end.
- `PROOF-OK thr-b live observation on merged main`, rc=0.
  First run: fresh-3 identical kwargs to fresh-2 deduped in
  merge (only one fresh row journaled) — fixed to the
  distinct make_cage shape, stack torn down (rc=0/check
  rc=0), re-run clean on a fresh save restore.

## Register flips (honest verdicts)

- **THR-B CLOSED.** Bars 1+4 live (thr-eb), 3+5 live
  (cheap-closures), bar 2 scratch (thr-b-aged-promotion) +
  this merged-main observation. Limit stands: ages reset on
  daemon restart; a restart loop shorter than ~10k game
  ticks of deferral can still starve a row.
- **RR3-6 CLOSED** (seal-hardening merged `b259ada` +
  seal-limits `acc4c7c`): wall-seal fires with straggler out
  (≤8 tiles ≥1 inside; destroyer ≤25 ≥half inside, incl.
  generated destroyers via caste raw), admission re-walls
  behind the straggler (7/7), FB-at-20-tiles leg 7/7 alive.
  Deliberate limit: no admission while hostiles ≤25 tiles.
- **RR3-7 CLOSED** (was "pending merge/deploy"): seal-limits
  merged in `c9656ef`; caste-raw destroyer flag, lone
  destroyer shelters, stone-door rebuild live-proven.
- **RR3-9 CLOSED**: real 4-dwarf migrant wave admitted
  mid-seal, 11/11 inside, re-walled (seal-hardening leg 4);
  same ≤25-tile admission limit as RR3-6.

## Tests / suite / teardown

- No production code change (proof + register/HANDOVER only);
  existing `StarvedPromotionTests` cover the mechanism.
- Full offline suite + ruff: see SELF-REVIEW.md.
- Teardown: df pid 86349 SIGKILLed, xvfb pid 86335 SIGTERM
  exited, stack DOWN (all pids gone, ports free),
  `teardown_scratch.py check` rc=0. First stack (df 85561 /
  xvfb 85513) likewise torn down rc=0/check rc=0.

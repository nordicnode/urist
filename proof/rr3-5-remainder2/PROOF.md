# rr3-5-remainder2 — proof

Branch `track/rr3-5-remainder2` off `origin/main`
(`98ec939`). VM only; live fort untouched (all game work
on scratch display :197 / DF RPC 5097 / HTTP 8897, own
DF copy under `scratch/rr3-5-remainder2/df` in the main
checkout, save `brew-warn-base`). Stack file:
`~/workspace/df-agent-harness/scratch/rr3-5-remainder2/stack.json`.

## Scope

Highest-survival subset of the RR3-5 remainder: the
extremis band at the top of decide() — 1d2
last-dwarf-insane, 1e0 imminent-break guard, 1d
no-able-worker, 1e2 construction boundary, 1e3
game-suspended construction. These lived in decide()
only: on model ticks the guard reason boosted relief
but never journaled, a no-able-worker fort's P1
cook/brew/gather waited for the escalation ladder, a
pending workshop construction never got its boundary
suspend, a game-suspended construction stayed silent,
and a last-dwarf-insane fort died unjournaled.

RR3-5 remainder after this track (honest, still OPEN):
animal routes 2b3 (+ fertilizer 2b3b), fishing 2b4,
kitchen exclusions 2b1, strange mood 2f, justice 2g,
production/clothing/beds/industries, expansion digging
+ farm scaling, trade depot.

## Fix

- Extracted decide() blocks 1d2/1e0/1d/1e2/1e3 verbatim
  into shared `_last_dwarf_insane_decisions`,
  `_break_guard_decisions` (returns guard reason + rows),
  `_no_able_worker_decisions`,
  `_construction_boundary_decisions`,
  `_suspended_construction_decisions`, plus
  `_effective_ghost_name` (the ghost-name derivation
  decide() and the net now share). Scripted extraction;
  transformations limited to `decisions.append` ->
  `out.append`, section-gate/shared reads recomputed
  from the summary, slab dig-gate values passed in, and
  1d's prior-decisions list passed in. decide() calls
  them whole at the same positions — full-output parity
  vs origin/main verified by script over 8 staged states
  (healthy, 1d brew/cook/gather, 1d2, 1e0, 1e2, 1e3):
  identical rows including reasons.
- Net runs them in decide() order after threat, before
  the level drink/food chains (1d's brew/cook/gather
  suppresses the level copy via
  `_model_suppresses_survival`, as decide()'s sort-dedup
  kept the 1d copy), at decide() priorities. Threaded
  into the net: ghost_name/engraved_slabs/slab_site/
  logged_suspended_constructions/suspended_reachable
  (`_decide_tick` passes what decide() already got); the
  slab dig gates recompute via `stone_dig.dig_gate`,
  decide()'s own read. The 1e0 guard reason is captured
  for the relief boost instead of recomputing
  `break_imminent` a second time.
- Diagnosis logs journal on model ticks (distress
  precedent): 1d2/1e0/1d-held/1e3-blocked are the
  families, not held logs. 1e3's blocked log is
  rate-limited by tick()'s logged set, which records it
  off the merged list whichever path proposed it.
  Gathers respect `_gather_gate_open`; blocked goal keys
  skip; model suspend/resume of the same job and model
  brew/cook/gather suppress the net copy (existing
  `_model_suppresses_survival`); each family isolated in
  its own try/except; malformed slab/logged/reachable
  inputs fail closed (pinned by test).

## Live scratch proof (model mode, empty model actions)

Scratch copy of brew-warn-base (Zokunthob, 17 citizens,
tick 372321, year 1050; drink 23, eat_now 3, barrels 2).
Daemon `decider="external"`, advance 600; driver posted
`actions=[]` every poll. Every row below is
`rule`/`safety_net`; zero model actions. DF v0.47.05 /
DFHack 0.47.05-r8 probe OK.

Disclosed staging (scratch only): Still #23 and
Clothiers #24 placed via Lua `constructBuilding`
(placement only — the legs are the net's suspend/log/
resume; sole CLOTHESMAKER holder Tulon #10126 was
mid-StoreItemInStockpile #1269); construction job 1271
suspend flag set via Lua (twice — the game cleared the
first suspension before the deferred resume executed,
id 16 failed ok=0, disclosed); citizen stress_level
set to 100000 via Lua (first citizen, then all —
category 0 read back live); drink stacks metered to
3u via Lua stack_size (a contained-item remove errored,
disclosed in the leg log); non-keeper citizens'
blood_count zeroed via Lua for the 1d2 leg (keeper
Kûbuk #10122 mood set Berserk; the other two survivors
went Raving/Melancholy from the stress staging itself).

Run (journal ids):
- 1e2: id 5, tick 372321, `needs:construction-suspend:10126`
  suspend_job executed ok=1 — holder Tulon mid-
  StoreItemInStockpile #1269 suspended so he can take
  clothier construction job 1271. Bonus: id 11, tick
  373038, `needs:construction-resume:10126` resume_job
  executed ok=1 once no construction pended.
- 1e3: id 6, tick 373038,
  `needs:construction-suspended-resume:1271` deferred;
  id 21, tick 374474, executed ok=1 after re-suspend
  staging (reachability probe verdict threaded through
  the net). The blocked-log row did not fire live — the
  site was reachable, so the resume is the row this
  state produces; the log + tick() rate-limit are
  pinned offline.
- 1e0: id 24, tick 376372, `needs:break-guard` log
  logged — "breaking imminent: Kûbuk Ildomdumat —
  tantrum risk (stress level 100000 (category 0))".
  (The tantrum_risk event landed tick 375395; the guard
  journaled on the next planner tick, inside its
  1200-tick freshness window.)
- 1d: id 37, tick 378233, brew queue_job executed ok=1
  at drink 0 with all 16 citizens category 0 — reason
  is 1d's ("no citizen able to work … brew at still #12
  now, it stands for any recovery or the next migrant");
  death escalation re-keyed the row `drink:brew:death`
  (1 dwarf had died of thirst during the leg).
- 1d2: id 51, tick 389351, `survival:last-dwarf-insane`
  log logged — "only 1 living citizen left: Kûbuk
  Ildomdumat Ishen is Berserk — insane … no slab route:
  no ghost is known by name — the fort is lost". No
  brew/cook/gather queued for him that tick.

Honest limits: 1e3 blocked-log leg not executed live
(reachable site produces the resume instead; log pinned
offline, tick() recording read in code); 1d cook/gather
branches pinned offline, brew branch live; planner
ticks ran minutes apart under CPU contention (other
tracks' scratch DFs), so game time advanced in large
steps between ticks and the fort degraded across legs
(17 -> 1 citizens) — each leg's staging is disclosed
above.

## Tests

`tests/test_safety_net_remainder2.py`: 24 tests, live
observe dump fixture with healthy-by-default staging.
Covers 1d2 log + chain gating + blocked + sane silence,
1e0 log + no-trigger/insane silence, 1d brew (single
copy, level suppressed)/cook/gather/held log/able
silence/model suppression/blocked, 1e2 suspend/resume/
model suppression/blocked, 1e3 blocked log/already-
logged silence/resume/no-resume-without-verdict,
malformed-input fail-closed, decide() row parity.
Full offline suite (exact AGENTS invocation, main
checkout venv, worktree src): **9428 passed, 2 skipped,
13 deselected, 1989 subtests** (624s under contention).
Ruff clean.

## Teardown

Scratch stack recorded (`stack.json` in
`scratch/rr3-5-remainder2/`): daemon 76704, DF 76298,
Xvfb 76277, display :197, HTTP 8897, RPC 5097.
`teardown_scratch.py teardown` + `check` rc=0: stack
DOWN, all PIDs gone, ports 5097/8897 free (daemon
SIGTERM graceful, DF SIGKILLed, Xvfb SIGTERM). Live
stack untouched.

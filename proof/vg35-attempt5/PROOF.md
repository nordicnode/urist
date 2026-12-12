# VG-35 attempt 5 — journaled suspend → re-suspend → resume-all, live on scratch

Verdict: **bar met; VG-35 closable pending coordinator gate.**
Two root causes were exposed and fixed on the way; neither was
the one attempts 1–4 chased.

## The chain (journal ids, baseline decisions > 7, events > 46)

Scratch only: Xvfb :98 / DFHack RPC 5001 / daemon HTTP 8770,
fresh copy of `saves-clean/region2-00125-04-01-clean` as
`vg35-clean`, loaded paused tick 101323, 7 citizens. Daemon:
this worktree, loop paused at start, diary off, decider `rule`,
survival budget 2, other budget 0, planner interval 1.0 s,
pollers parked. Stack recorded (Xvfb 19728, DF 19742, daemon
19775). Setup through shipped actions only: `create_stockpile`
wood (95,82,176) 5x5 → stockpile #8, detail
`settings_populated=['wood.mats']`, `vector_size=922`; loop
resumed; Rakust Cattenaval (5408, sole MECHANIC) took
StoreItemInStockpile #88; `build_workshop` mechanic
(94,100,175) `build_timeout=1.0` → workshop #10 placed stage 0,
ConstructBuilding #94 pending unworked.

| decision | tick | goal_key | ok | job |
|---|---|---|---|---|
| 20 | 101664 | needs:construction-suspend:5408 | 1 | StoreItemInStockpile #88 |
| 27 | 101795 | needs:construction-suspend:5408 | 1 | StoreItemInStockpile #89 (new job, re-suspend) |
| 32 | 101903 | needs:construction-resume:5408 | 1 | #88 |
| 33 | 101903 | needs:construction-resume:5408 | 1 | #89 |

Mechanic #10 reached stage 3 (observed tick 102969, Rakust on
haul #104; final paused read tick 103191 stage 3, exactly one
Mechanics workshop). No `construction_suspended_pruned` event,
no eat-resume, no second workshop. Resume fired when pending
cleared in code terms — pending = unworked, so Rakust claiming
ConstructBuilding #94 emptied the pending list and resume-all
journaled at tick 101903 while construction was in progress;
the workshop then completed. That is the shipped rule's
trigger, stated plainly rather than dressed as
resume-after-completion.

## Root cause 1: flag-only stockpiles accept nothing

`create_stockpile` set only `settings.flags.<category>`.
constructBuilding leaves every category sub-vector empty and
every bool sub-field false. Live: a flag-only wood stockpile
spawned zero StoreItemInStockpile jobs in 2000+ ticks with 123
loose logs; filling `settings.wood.mats` (vector<char>, log
mat_type 420, mat_index = plant index, 224 plants) spawned
haul jobs immediately. This settles the open sub-vector
question in act_stockpile.lua / docs/STOCKPILES.md §3.2: empty
sub-vector blocks hauling. The planner's food stockpile was
equally inert.

Fix (`act_stockpile.lua`): populate the chosen category — each
vector<char> resized to the largest raw count it could be
indexed by (plants 224 / inorganics 307 / creatures 922 /
itemdefs 522, read live, never hardcoded; size 922 here) and
filled with 1, bool sub-fields true, quality bool[7] all-true.
Live struct quirks handled: `corpses` is a flag with no
sub-struct (vector is `settings.refuse.corpses`); `ore` is not
a flag (stone flag + `settings.ore.mats`).
`create_stockpile` now verifies `flag_set` and non-empty
`settings_populated`, else verification failure naming the
flag-only shape. `settings_populated`/`vector_size` ride in
detail. Oversizing past a vector's own raw count is deliberate
(game bounds-checks the looked-up index; one live-derived size
covers plant/inorganic/creature/itemdef indexing without a
per-field table). Save/reload persistence of oversized vectors
was not separately proven — stated as a residual, not hidden.

## Root cause 2: suspend flag does not interrupt the worker

First attempt run (same setup, before this fix): rule 1e2
flag-suspended Rakust's haul jobs #88/#114/#135/#140 (decisions
20/53/66/77, ok=1); he worked every one to completion, took
the next haul instead of the pending mechanic construction,
each completed job was pruned from the resume map (events
86/96/117/133), mechanic sat at stage 0. The docstring claim
"the dwarf abandons it and goes idle" is false for a job in
progress. This also reframes attempts 1–4's "suspended jobs
vanish": a flag-suspended job with its worker attached is
simply completed (gather #113 gone by +293 ticks, haul #98 by
+321 — completion walks, not cancellation).

Probe (direct Lua, disclosed as probe setup, not shipped-action
evidence): `dfhack.job.removeWorker(job, unit)` rejected
("integer expected"); `removeWorker(job, 0)` detached Rakust
from suspended haul #148, job stayed listed suspended
unworked, Rakust took ConstructBuilding #94 within 40 ticks.

Fix (`act_job_suspend.lua` + `actions._set_job_suspended`):
suspend sets the flag and detaches the worker via
`removeWorker(job, 0)`; verification fails if a worker was on
the job before and is still on it after. Resume clears the
flag only. `worker_removed` rides in detail.

## Tests

New, live-grounded fixtures (job ids/ticks above):
`test_suspend_detaches_worker`,
`test_suspend_worker_still_attached_is_verification`,
`TestCreateStockpileSettings` (populated ok / flag-only
verification failure / unknown category precondition).
FakeGame mirrors both helpers.

Suite (exact AGENTS.md offline invocation; worktree has no
.venv, run with main checkout's .venv python): 8400 passed, 2 skipped, 9 failed — 8 are test_install_supervisor.py worktree-environment failures (same test passes in main checkout, verified this run; known shape from VG-32 proof) and 1 was this track's TestLuaHelpersSyntax hash-line in act_stockpile.lua, fixed and re-run green (51 passed focused). No other failures..
Ruff: clean (src/ tests/ proof/vg35-attempt5/).

## Environment notes

VM replacement ~13:50 UTC 2026-12-12 wiped every stack
including main; at every check in this track no listener on
5000/8766 (main down, coordinator's recovery, never touched
by this track; clean-machine clone untouched). Scratch stacks
were torn down verified DOWN between runs (daemon/DF/Xvfb pids
gone, ports free, `teardown_scratch.py teardown` + `check`
rc=0 each time). Final teardown: stack DOWN verified (daemon 19775, DF 19742, Xvfb 19728 gone, ports free, teardown+check rc=0; no listeners on 5000/5001/8766/8770 at final check).

Files: bringup.py, common.py, attempt.py, probe_*.py in this
directory; raw logs under
~/workspace/df-agent-harness/scratch/vg35-attempt5/
(attempt.log = pre-fix run, attempt2.log = bar run).

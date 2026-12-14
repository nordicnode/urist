# rr3-11-barrel-refill — proof

Track: RR3-11 live leg + barrel refill rate. Branch
`track/rr3-11-barrel-refill` off main `4ece143` (restart:
previous agent errored on runtime restart with the fix
uncommitted in the worktree; audited, citations corrected to
observed values, wood cap added, proof completed here).
VM only; live fort read-only journal query.

## Live leg (barrel-throughput c0f5f08 after deploy)

Live journal (read-only): standing barrel supply fires
repeatedly post-deploy — decisions 1009/1021/1053/1124/
1127/1148/1154/1184 executed top-ups, empties 0-7 at fire
time, drink 422-798u, model brews x2-x7 executing
(1182 x7, 1206 x2, 1216 x4), no brew blocked for empty
barrels in the window. The floor works; refill rate is
the residual: empties repeatedly drain to 0-2 between
top-ups (1068 deferred at 0 empties, drink 567u) because
one Carpenters bench refills serially behind x5-x7 brew
batches. Drink buffer is large, so this is throughput,
not survival — but the register bar (sustained empties
above zero / scratch throughput proof + live leg) was
not met by the floor alone.

## Contention measured (scratch, pre-restart agent)

Brew-warn-base, 3 CARPENTER holders (toggles on
10124/10166), 3 make_barrel queued at Carpenters #3
(jobs 1349-1351): exactly one job claimed at a time,
claims at ticks 393197/395203/397211 — ~1 barrel per
2000 ticks, extra holders at one bench do not
parallelize. Daemon leg (rule decider, same scratch):
decision 10 idle-hands enabled CARPENTER for the barrel
queue (5 queued, 1 holder, want 2); decision 28 queued
x4; decision 29 built a second carpenter (#28) on the
deep deficit. Decision 1 exposed a second flaw: want 3
behind 5 queued with 7 wood failed the material
precondition ("need 8 in total, have 7") — queue_job
counts already-queued jobs against wood.

## Fix

- `planner.py`: `_barrel_steps` splits the top-up across
  every Carpenters workshop (per-shop goal keys
  `drink:barrels:<id>`; single shop keeps plain
  `drink:barrels`), want capped at wood - queued (the
  decision-1 guaranteed-failure queue). Standing step
  (`parallel=True`) builds a second carpenter on a deep
  deficit (want >= 4, 8+ citizens, verified site, wood
  not 0) and toggles CARPENTER so holders match shops
  (cap 2). Drink warn/critical/trend/death branches and
  the safety net all ride the split; per-shop failure
  backoff cannot stall the other bench.
- `idle.py`: waiting-work counts MAKE WOODEN BARREL
  jobs; idle-hands maps the queue to CARPENTER (want 2
  at 3+ queued).
- `docs/PLANNER.md` updated.

## Live scratch proof (this restart)

Scratch: Xvfb :181, DF RPC 5081, df_dir
`scratch/rr3-11/df`, state `scratch/rr3-11/state`,
recorded `scratch/rr3-11/stack.json`. Brew-warn-base
(17 citizens, 2 Stills -> floor 10, empties 2, wood 7,
5 barrel jobs queued at #3). Disclosed staging via the
harness API: second carpenter built at [88,92,55]
(building #27, stage 3), CARPENTER toggled on 10122,
chop designated (wood 7 -> 31). Planner `_barrel_steps`
on the live collect then emitted the split
`drink:barrels:3` x2 (jobs 1621-1622) +
`drink:barrels:27` x2 (jobs 1623-1624), both executed.
Polls: tick 397421 job1351@bldg3 worker10122 AND
job1623@bldg27 worker10125 claimed simultaneously;
tick 398938 job1622@bldg3 + job1624@bldg27 both
claimed; tick 400448 queue drained. Final census:
empties 10 (floor met, from 4 pre-split), drink 127u.
Refill parallelizes across benches; one bench alone
was ~1/2000 ticks.

## Tests

- New `tests/test_barrel_refill_rate.py` (14 tests):
  split across benches + per-shop keys, single-shop
  plain key, queued-job counting, wood cap (decision-1
  shape), safety-net split + per-shop backoff, deep-
  deficit second-carpenter build, shallow/two-shop/
  no-site negatives, staffing toggle, idle-hands barrel
  queue, malformed-input tables.
- `tests/test_brew_warn_priority.py`: staged wood set
  to the documented 20 (fixture has 3; RR3-11 wood cap
  otherwise shrinks the floor-sized counts).
- Full offline suite (exact AGENTS invocation): see
  SELF-REVIEW.md.
- Ruff: `ruff check src/ tests/ scripts/` clean.

## Teardown

`teardown_scratch.py teardown` on the recorded stack
(DF 3090 SIGKILL cwd/display verified, Xvfb 3039
SIGTERM): "stack 'rr3-11-barrel-refill' is DOWN (all
pids gone, ports free)", `check` rc=0. Scratch tree
remains under `scratch/rr3-11/` in the main checkout
for the coordinator; remove after merge.

## Register

RR3-11 flipped CLOSED (pending merge/deploy): live leg
verified post-c0f5f08, contention measured, parallel
refill scratch-proven. Post-deploy live check owed:
second carpenter built on the live fort when a deep
deficit next fires, split queue in the journal.

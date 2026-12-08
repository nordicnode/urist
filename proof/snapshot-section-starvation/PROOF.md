# PROOF — snapshot section starvation + stale cache

## Status: COMPLETE — implemented, live-proven on VM scratch, suite green

Base: `origin/main` @ `ca09834`. Branch
`track/snapshot-section-starvation`. Not merged, not deployed
(coordinator merges/deploys). No SSH to Mikey's machine.

## Root causes (both code defects, neither already fixed)

HANDOVER Implemented checked first: snapshot-pre-tick-guard
(`0ce26dc`) covers only the warming window; nothing capped
Attention or aged the cache.

1. **Section starvation.** The P0/P1 half of Attention was
   uncapped (`_attention_items` capped only P2/P3 at 8), and
   per-citizen/per-hostile P1 items each repeat the same
   ~700-1000 char briefing. Attention is never-cut, so it grew
   without bound — 60 same-briefing P1 items measured
   **14,186 accountant tokens** on the old code — and
   `TokenAccountant.fit()` then compacted/dropped every
   cuttable section trying to reach the 30K target; past
   COMPACTION (100K) it dropped them outright, leaving
   header/attention/status — the exact live shape (Attention
   flood + Population, no Stocks/Buildings/Placement/Jobs/Dig).
   Placement's cut form was `""`, dropped first under any
   pressure.
2. **Stale cache.** The cached snapshot path had no max age:
   a paused/stalled loop or a peek failure left the old entry
   served indefinitely (live: same tick across 5-minute visits,
   age 889.6 s). The decider prompt route served the same
   entry with no age label at all.

## Fix

- `assembler.py`: Attention capped in both halves
  (16 urgent, P0 ranked first, + 8 lower-priority; hidden count
  named, urgent-hidden distinguished), identical briefings
  rendered once. `NEVER_DROP = stocks/buildings/placement/
  jobs/dig`: compact under pressure, never dropped — including
  the aggressive-compaction and second passes; a cut returning
  `""` keeps the first line. Placement's cut form is itself
  (already bounded: ≤3 sites × 8 kinds).
- `server/helpers.py`: `SNAPSHOT_CACHE_MAX_AGE_S = 600`
  (two decider visits / twenty planner intervals; healthy
  cache is seconds-to-minutes old), age/stale helpers with
  malformed-stamp handling (unknown age = stale).
- `server/routes_observe.py`: stale cache falls through to a
  fresh collect (retryable 503 while a tick holds the lock);
  a fresh collect restashes the cache. Pre-tick warming gate
  untouched.
- `server/routes_decider.py`: stale cache 503s `NO_SNAPSHOT`
  with `stale` detail; fresh responses carry `snapshot_age_s`.
- `scripts/hal_decider.py`: on `NO_SNAPSHOT` the worker probes
  the snapshot route once per poll (pre-tick guard makes it
  safe while warming; a stale/paused cache fresh-collects and
  restashes there), then re-probes the prompt.
- `docs/OBSERVE.md` updated. Fixtures grounded:
  `assembled_at: 0.0` stubs (ancient monotonic = stale) now
  stamp `time.monotonic()` like the real daemon; the 600 s
  age-label test moved inside the bound.

## Offline tests

New `tests/test_snapshot_section_starvation.py` (16): attention
cap/rank/dedupe, malformed-input table (items + briefings +
cache stamps), fit never-drop (aggressive, floor-over-target,
second pass, empty cut), assemble flood end-to-end, stale
routes (fresh served, stale collect+restash, stale lock-held
503, prompt stale 503, prompt age label). Updated:
`test_hal_decider.py` (cold-prompt probe counts, stale
recovery, real stamps), `test_server.py` (age label inside
bound).

Full offline suite, exact AGENTS.md invocation, main-checkout
venv from the worktree: **7678 passed, 2 skipped, 13
deselected, 1708 subtests passed**. Ruff clean
on all changed files.

## Live proof — VM scratch only

Stack: Xvfb :123 (pid 37098), DF RPC 5022 (pid 37112, cwd
`~/workspace/df-agent-harness/scratch/snapshot-section-starvation/df`,
pristine `region2-00125-04-01`, paused, tick 101323), daemon
HTTP 8798 (pid 37465, loop paused, diary off), recorded at
startup with `teardown_scratch.py record`
(`scratch/snapshot-section-starvation/stack.json` in the main
checkout). Ports/display verified free first. Driver:
`bringup.py` + `probe.py --stale-wait`
(`probe-results.json`, PROBE-OK):

- `GET /v1/snapshot`: 200, fresh, tick 101323, 3595 tokens,
  29 sections — stocks/buildings/placement/jobs/dig all
  present. Stocks head: "drink 38, food 32 total (edible raw
  32), wood 123, stone 0, brewable plants 3 stacks…".
  Placement carries verified sites, e.g. furniture
  (93,103,175), stockpile (92,87,176). Attention 718 tokens.
- `GET /v1/decider/prompt`: 200, `snapshot_age_s` 0.1.
- **Flood on the live collect**: 60 hostiles injected into the
  live state (live pos shape) through real `build_attention`
  + `assemble`: Attention **877 tokens** (old code shape:
  14,186 for the items alone), hidden line "(+44 more items
  not shown, including 44 urgent)", all critical sections
  present, no cuts, stocks head intact.
- **Stale cache, real time**: loop paused, cache aged past
  the bound. At age **619.6 s** the prompt route answered
  503 `NO_SNAPSHOT` with `stale: true`; the snapshot route
  then fresh-collected (`fresh: true`, tick 101323) and
  restashed; the prompt answered 200 again
  (`snapshot_age_s` 0.0). No duplicate tick served.

## Teardown

`teardown_scratch.py teardown --stack
~/workspace/df-agent-harness/scratch/snapshot-section-starvation/stack.json`
rc=0: daemon 37465 SIGTERM exited gracefully, DF 37112
SIGKILLed, Xvfb 37098 SIGTERM exited — "stack
'snapshot-section-starvation' is DOWN (all pids gone, ports
free)". `teardown_scratch.py check` rc=0, DOWN. Independent:
ports 5022/8798 free, `/tmp/.X11-unix` empty. Stack file path
for the merge gate:
`~/workspace/df-agent-harness/scratch/snapshot-section-starvation/stack.json`.

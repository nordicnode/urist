# Brew dedupe — live proof (2026-12-05)

Track: `track/brews-held-double-count`, fix commit `43fd6b3` (rebased
on `8fc1b52`), merged in this change.

Issue: `brews_held`, the planner's `_held_brews` and the
`queue_job` fail-fast summed queued + in-flight brews, but a claimed
brew stays in the world job list until it starts (the walk to the
still), so the same `df.job` counted twice. On the live 337-07-18
state that read held 6 / affordable 0 while only 5 distinct brews
existed and 1 brew could land — a live false `BLOCKED brew`.

## State (game paused throughout)

Scratch DF `scratch/snapshot-affordance-layer/df`, save
`gen2-region7-00332-0-00337-07-18`, Xvfb `:102`, RPC 5002. Loaded
with DFHack `load-save`; `focus=dwarfmode/Default`, date 337-07-18,
46 citizens, drink 849, food 93.

True arithmetic from the live collect:

| quantity | value |
|---|---|
| brewable plant units | 29 |
| brewable stacks | 11 |
| empty barrels | 6 |
| queued brews (world jobs) | 5 (13855, 13856, 13857, 13889, 13890) |
| in-flight brews (citizens) | 1 (job 13855, Aban Godensat) |
| overlap | job 13855 in both lists |
| distinct held | **5** |
| affordable = min(29-5, 6-5, 11-5) | **1** |

The buggy sum read held 6, so the barrel cap was 6-6 = 0.

## Before — main `8fc1b52`, scratch daemon 8780

- `GET /v1/snapshot?fresh=1` HTTP 200, 100.5 s
  (`/tmp/brew_dedupe_before_snapshot.json`):
  ```
  BLOCKED brew: need 7 in total (1 empty barrel each), have 6 — queue make_barrel at the carpenter #33 ...
  Stocks: ... 6 brews already queued or in progress
  ```
- `POST /v1/actions/queue_job {"building_id":25,"job":"brew","count":1}`
  HTTP 200, 46.7 s (`/tmp/brew_dedupe_before_route.json`):
  `ok:false`, `error_kind:"precondition"`, reason
  `cannot queue brew x1 on building #25: material shortage — need 7 in total (1 empty barrel each), have 6 ...`
- Game still `paused:true`, drink 849; no state change.

## After — fix `43fd6b3`, scratch daemon 8781

The same loaded state; the before daemon was killed (not stopped), so
no stop-time quicksave touched it.

- `GET /v1/snapshot?fresh=1` HTTP 200, 99.8 s
  (`/tmp/brew_dedupe_after_snapshot.json`):
  ```
  ready: brew, craft, carpenter, weave, dig
  - Brew: need 1 brewable plant + 1 empty barrel per drink — have 29 plants in 11 stacks, 6 empty barrels (enough for 1 more brew ...; 5 already queued or in progress)
  ```
  No `BLOCKED brew`.
- `POST /v1/actions/queue_job {"building_id":25,"job":"brew","count":1}`
  HTTP 200, 48.6 s (`/tmp/brew_dedupe_after_route.json`):
  `ok:true`, reason `queued brew x1 on building #25 (jobs [13891])`,
  `job_ids:[13891]`, `before.job_count 16`, `after.job_count 17`.
- Post-state collect (`/tmp/brew_dedupe_state_after.json`): queued 6
  (includes 13891), in-flight 1 (13855), distinct held 6,
  affordable 0. The count moves exactly as the arithmetic says.

## Gate

- Offline suite (AGENTS invocation): **6858 passed, 2 skipped,
  13 deselected, 1506 subtests** in 223.61 s, rc 0.
- `ruff check .`: All checks passed.
- Compact catalog: 43,260 / 43,300, headroom 40, omitted [] —
  identical to main `8fc1b52`; the fix does not touch the catalog.
  (The older 43,212/88 pin in earlier rows predates the farm merge.)
- Pre-push self-review, as critic: no issues. `held_count` validates
  malformed/untrusted sections (None, {}, non-list, non-dict jobs,
  bool ids); it dedupes only across the two sides and counts an
  id-less job on each side, so it never under-counts a real brew.
  The planner, the `queue_job` fail-fast, the snapshot and the
  daemon task guard all read the one count; the direct sums are
  gone from the brew paths; malformed-input tests cover the new
  function.

## Cleanup

Scratch daemons 8780/8781, scratch DF 1924164 and Xvfb `:102`
stopped; ports 5002/8780/8781 free. The live fort/daemon
(5000/8766) was never touched. Raw artifacts:
`/tmp/brew_dedupe_before_snapshot.json`,
`/tmp/brew_dedupe_before_route.json`,
`/tmp/brew_dedupe_after_snapshot.json`,
`/tmp/brew_dedupe_after_route.json`,
`/tmp/brew_dedupe_state_before.json`,
`/tmp/brew_dedupe_state_after.json`.

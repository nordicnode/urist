# STATE — M1 pre-flight pause read starves behind the daemon collect

Branch `track/m1-preflight-pause-starvation`, from origin/main `c85f0f9`
(the poller-unpause fix `c9af8c4` is in history; the live daemon runs it).
Worktree `/home/mikey/urist-worktrees/m1-preflight-pause-starvation`.

## Verdict: STARVATION REPRODUCED on current code, then FIXED

Re-measurement (brief step 1) showed the starvation is still
there on the deployed poller-ownership code — so the fix was
built, and proven live before/after on the same scratch fort.
Full record: `proof/m1-preflight-pause-starvation/PROOF.md`.

## The fix (one line, driver layer)

`scripts/m1_driver.py`, `_preflight`: pause-read timeout
**15 s → 120 s** (+ comment with the measurement). The read
still holds `rpc_lock` — semantics unchanged, it only waits
longer for the lock. 120 s matches the sibling fresh reads in
the same function (stocks, citizens) and exceeds the longest
lock hold measured live (63.1 s snapshot collect). Guards NOT
weakened: still requires a fresh read returning `paused=True`.

Why not the daemon: a lock-free pause read could land inside
another thread's `paused_read` window and see `paused=True`
while the game is really running (the transient-pause lie
GUARD 3 exists to prevent); a busy-503 + retry would be two
files and a new error code for the same outcome.

Test: `TestPreflight::test_pause_read_timeout_survives_a_collect`
pins the timeout at 120 (`_StubDaemon` now records `get()`
timeouts).

## Measurement (same scratch fort, default 10 s paused interval)

Pristine `gen2-region7-00332-0-00337-04-08` (337-04-08, 32
citizens, drink 828), scratch DF `:102`/RPC 5002, scratch
daemon `8787`, state dir `/tmp/m1-preflight-state`.
Runner: `proof/m1-preflight-pause-starvation/run_repro.py`.

| | before (15 s) | after (120 s) |
|---|---|---|
| Phase A: 20 natural pause reads | **5 starved** | **0 starved** (waits up to ~17.7 s out) |
| Phase B: pause read in a collect (x3) | **3/3 timed out** | **3/3 ok** (26–35 s waits) |
| Phase B: real `_preflight` in a collect (x3) | **3/3 refused** (`pause flag unreadable: timed out` + `game not paused (paused=None)`) | **3/3 passed** (`preflight_fresh drink 828, citizens 32`) |

Poller collects 8.7–17.5 s; snapshot collects 26.3–63.1 s.
Records: `results.json` (before), `results-after.json` (after).

## Scratch setup (mine, never the live fort)

- Fort: pristine save restored from
  `scratch/snapshot-affordance-layer/pristine-save/` into the
  shared scratch DF tree
  (`/home/mikey/urist/scratch/snapshot-affordance-layer/df`).
- Display `:102`, DFHack RPC `5002`, daemon HTTP `8787`,
  state dir `/tmp/m1-preflight-state` (fresh, DEFAULT intervals:
  fast 6 / paused 10 / slow 60 / planner 30, loop paused, diary
  off), daemon code = this worktree, `.venv` from `/home/mikey/urist`.
- Live S2 (DF pid 2132383, daemon 8766, :99/5000) untouched.
  Other tracks' scratch work (:103/5003/8798,
  diary-rejected-text-logging) untouched.
- Teardown done: scratch daemon stopped, scratch DF killed by
  PID after cwd check, Xvfb `:102` stopped; live S2 verified
  healthy afterwards.

## Status

- [x] Scratch DF up, save loaded, GUARD 1 verified
- [x] Scratch daemon up on 8787 with default intervals
- [x] Phase A + B measured (before: starvation reproduced)
- [x] Fix built (driver timeout 15 → 120, guards untouched)
- [x] Phase A + B re-measured (after: 0 starved, 3/3 pre-flights pass)
- [x] Offline suite (exact AGENTS.md invocation) green: 6890 passed, 2 skipped, 13 deselected, 1506 subtests passed
- [x] Ruff clean, pre-push self-review logged (SELF-REVIEW.md)
- [ ] Coordinator merges (I do not merge)

## Follow-ups (for the coordinator — NOT built here)

1. Run-end pause verification (`scripts/m1_driver.py`,
   `main()` finally-block): same `GET /v1/pause` at timeout
   15 s. Retries once, only warns on failure — a run ending
   inside a long collect gets a false "pause could not be
   verified" warning. Same one-line fix.
2. `fort_watch.py`'s pause read (timeout 10 s): no change
   needed — it already retries until its deadline and treats
   an unreadable read as transient.

# Paused loop leaves the game running — race fix and live proof

2026-12-06. Track `track/paused-loop-unpause`, worktree
`/home/mikey/urist-worktrees/paused-loop-unpause`.

## Defect

`Daemon.set_loop_paused(True)` sets `_loop_paused` **before** it takes
`self.lock` (the server's `rpc_lock`) to pause the game. The tail
`Daemon._unpause_at_tick_end` checked `_loop_paused` only **before**
taking the same lock. A tick that read the flag false could therefore
take the lock after the pause request had paused the game and unpause
it at the tick's end — and the paused loop never runs again to put it
back.

Observed live on 2026-12-05: after a pause request during an in-flight
tick, the scratch fort ran unpaused for ~40 minutes (~30+ game days),
which also produced dated quicksaves on the wrong dates.

## Fix

`_unpause_at_tick_end` re-reads `_loop_paused` **inside** `self.lock`.
Whichever order the two sides get the lock in, the game ends paused:

- pause request gets the lock first: the tick sees the flag set and
  leaves the game alone;
- tick gets the lock first: the pause request's own `set_paused(True)`
  runs after it and wins.

The outer check is kept (it avoids the lock in the common paused case);
the in-lock check is the authoritative one.

## Regression test

`tests/test_daemon.py::TestFortEnded::test_tick_end_unpause_rechecks_pause_under_lock`
models the exact interleaving: the flag becomes true at the moment the
tick acquires the lock (i.e. after its early check and before its
`get_paused` read).

- Pre-fix `src/dfagent_harness/daemon.py` (checked out, test re-run):
  `FAILED … AssertionError: False is not true` — `client.paused` was
  False, i.e. the tail unpaused the game after the pause.
- With the fix: `2 passed, 398 deselected` for
  `-k "tick_end_unpause"`; ruff clean on the two files.

## Live proof (scratch, real game, real HTTP API)

Fort: the scratch DF copy on RPC 5002 / Xvfb `:102`, loaded save
`gen2-region7-00332-0-00336-03-28` (in-game 336-04-13, 18 citizens,
drink 5, 42 jobs, 5 farm plots) — the same real 336 state used by the
brew-shortage proof. Daemon: this worktree's code, HTTP 8785, loop
running (`loop_paused: false`).

Timeline (UTC, daemon log + `/v1/control/daemon` + `/v1/pause`):

- `00:51:10` daemon running; planner tick 1 in flight (poller
  `poll_count: 3`, `last_poll_ms: 14321`, planner `ticks: 0`).
- `00:52:12` `POST /v1/control/daemon/pause`. The handler blocked
  **18.285 s** on the in-flight tick's lock and returned
  `{"ok": true, "loop_paused": true}` at `00:52:30`.
- `00:53:41` daemon log: `tick 1 done: 16 decision(s), 1 ok,
  game tick 115266, 130700ms`.
- `00:53:04`–`00:54:37` `/v1/control/daemon`: `loop_paused: true`,
  planner `ticks: 1`; `/v1/pause`: `{"paused": true}` at every sample.
  Daemon log at `00:54:16` and `00:54:36`: `tick skipped (loop paused
  or not ready)`.
- Scratch journal `daemon_events` row 72: `daemon_loop_paused`,
  `loop_paused=True`, at `1796518350.4988205` (= `00:52:30.5`).

So a pause that lands while a real 130 s tick is in flight ends with
the game paused after that tick finishes, and the paused loop does not
unpause it again.

## Limit

The live run cannot force the sub-millisecond interleaving (the pause
request sets the flag before waiting for the lock, so a tick that has
not yet taken the lock sees it). What the live run proves is the
surface invariant across a real in-flight tick; the regression test
proves the exact interleaving and fails on the pre-fix code.

## Gate

Exact AGENTS offline invocation on this worktree:
`6859 passed, 2 skipped, 13 deselected, 1506 subtests passed`
(the one extra test over main's 6858 is the new regression), 215 s.
Ruff clean. No catalog change. Not deployed: the live S2 daemon stays
on the snapshot-endpoint code under the wind-down rule.

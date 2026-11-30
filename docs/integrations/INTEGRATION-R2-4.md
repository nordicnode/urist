# R2-4 watcher continuity — integration notes for the coordinator

Module: `src/dfagent_harness/watcher.py` (`WatcherContinuity`,
`record_identity`). Tests: `tests/test_watcher.py` (28 tests).
Pure logic, no DFHack/RPC, zero harness imports. The live proof is
the coordinator's job after merge — this track touched no live game.

(Note: the worktree-root `INTEGRATION.md` already exists — it is the
R2-1 loop detector's note, merged into main as 95845d1. This file
is the R2-4 note; do not merge the two.)

## What it does

`WatcherContinuity` sits between the drainer and the bus and answers
one question per drain cycle: **is the watcher stream still
continuous?** It tracks the drain offset, the last record tick, a
bounded window of recently-seen record identities, and stall
counters — persisted to a JSON state file after every drain, so a
daemon restart resumes without replays or skips.

`note_drain(offset_before, offset_after, events, game_tick, now)`
returns a report dict:

```python
{"status": "ok" | "gap",
 "kind": None | "log_truncated" | "watcher_stalled" | "tick_regression",
 "detail": str,            # always present, human-readable
 "needs_reinstall": bool,  # True for watcher_stalled / tick_regression
 "events_new": int, "duplicates_dropped": int,
 "polls_since_record": int, "ticks_since_record": int,
 "offset": int}
```

Findings, in priority order: `tick_regression` (a new record arrived
with a tick below the last-seen tick — the game was reloaded; the
Lua re-install hook is untested, so verify by reinstalling, which is
idempotent) > `log_truncated` (the drainer reset its offset — the log
file was rotated; replayed records are deduped and counted, no
reinstall needed) > `watcher_stalled` (no new records for 30 drains
while the game tick advanced ≥3000 ticks — the watcher likely died
on a reload; reinstall it). Both stall conditions must hold, so a
paused game never triggers. Duplicates are always counted in
`duplicates_dropped`, never silently swallowed.

## Where to wire it

1. **Construct** one `WatcherContinuity` in `Daemon.start`
   (`src/dfagent_harness/daemon.py`), next to the `WatcherDrainer`
   construction, with `state_path=self.state_dir /
   "watcher-continuity.json"`. Log `continuity.resume_report()` on
   start (it names whether state was restored, and why not).
2. **Call** it in `EventPoller._poll_once_locked`
   (`src/dfagent_harness/events.py`), around the existing drainer
   block: read `self.drainer.offset` before the drain, call
   `self.drainer.drain(...)`, read the offset after, then call
   `continuity.note_drain(offset_before=..., offset_after=...,
   events=<the drained events>, game_tick=<tick from
   self.last_state status year_tick, or None>)`. The drained events
   are the converted events the drainer already returns — no
   drainer changes needed.
3. **Act** on the report: if `needs_reinstall`, call
   `install_watcher(self.client, self.watch_log)` (same call
   `Daemon.start` already makes) and journal a `watcher_reinstalled`
   event with the report's `kind` and `detail`. If `kind` is
   `log_truncated` or `duplicates_dropped > 0`, journal a
   `watcher_gap` event with the detail (the replay was caught, but
   the operator should know it happened). On `status == "ok"` do
   nothing.
4. **Do NOT** call it from `actions.act()`, the `/v1/act` route, or
   the M1 driver. Do NOT use it to gate the poller's diff path —
   the poll-diff detector is the fallback and must keep running
   even while the watcher is stalled (that is the point of having
   two sources).

## What it does NOT cover (known bounds, documented in the module)

* **Replay older than the identity window (1000 records).** The
  dedup window is bounded to match the bus ring. A full replay of a
  >1000-record log after rotation re-delivers the oldest records;
  the bus dedup is the backstop there. Realistic rotations are
  small (the rotated log is short), so the window covers them.
* **The DiffDetector baseline on daemon restart.** The diff
  detector is in-memory and re-baselines on the first snapshot
  after a restart — by design, not a gap in this module. A
  restart therefore cannot double-fire a diff event, and the
  watcher stream (this module's concern) is unaffected.
* **Historical June/July events.** The gap register already notes
  these are unrecoverable either way — the log ended ~06-14 and
  the events are gone. This module prevents the next silent end;
  it does not recover the past.

## Live proof bar (coordinator, after merge)

1. Reload the fort (or restart the daemon with the game running)
   and confirm: the watcher is reinstalled (or the Lua hook fires),
   `note_drain` reports no stall, and events keep flowing — no
   `watcher_stalled` finding while the game runs.
2. Kill the watcher in-game (`uninstall_watcher` via Lua), let the
   game run ~3000 ticks, and confirm `watcher_stalled` fires with
   `needs_reinstall=True` and the daemon reinstalls it.
3. Truncate/rotate `dfh-events.jsonl` and confirm `log_truncated`
   is reported and the replayed records are dropped (counted in
   `duplicates_dropped`), not re-published.
4. Restart the daemon mid-run and confirm the resumed tracker
   drops already-seen records (no duplicates in the event stream).

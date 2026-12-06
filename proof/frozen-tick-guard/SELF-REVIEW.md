# SELF-REVIEW.md — frozen-tick guard (pre-push self-review gate)

Author re-read the full diff as a critic (base `59e36b2` →
worktree, 6 files, 592 insertions / 53 deletions) before pushing.
Date: 2026-12-06.

## Gate checks (repo AGENTS.md)

- **Untrusted input:** no new untrusted-input surface.
  `ExternalDecisionInbox.clear()` takes no arguments; the guard
  reads only internal daemon state and the module inbox; no new
  HTTP endpoint (the `/v1/health` fields extend an existing one
  and use `.get()` defaults, so a daemon without the detector
  reads disengaged, never errors). The HAL POST route is
  unchanged. No new parsing, so no malformed-input table is owed
  by this change.
- **Error paths:** engage is try/except-wrapped (guard state
  survives a journal failure, fail-closed engaged). The
  `_planner_tick` gate is a print + `records = []` (cannot raise).
  `tick_watch_status` is pure reads. The health route degrades to
  defaults. **One real find (fixed, see below):** the disengage
  block in `_tick_watch_note_tick` journaled unguarded.
- **Duplicated blocks:** none — engage/disengage share the one
  `_drop_waiting_external_decision` helper; the threshold is the
  single `TICK_STAGNANT_AFTER_S` (no second threshold).
- **Stale comments/docs:** `docs/DAEMON.md` H10 section rewritten
  to match the code (guard, no-kill/no-save/no-pause, health
  fields); the "(alert only)" section header and the alert detail
  tail updated consistently; the `tick_stagnant` detail keeps
  the "alert only" substring the existing test asserts.
- **New public endpoint / offline test:** no new endpoint; the
  new health fields are covered by `test_health_carries_guard_fields`
  and `test_health_without_guard_defaults_disengaged` (offline).
- **Fixtures grounded in live values:** the end-to-end
  `_drive_tick` harness uses absolute tick `403200 + 100000`
  (year 1 — `parse_clock` needs a year, else the tick-end note
  never disengages); the advancing-tick test checks at +599 s,
  not +660 s (which is stagnant).

## Finding (fixed before push)

1. **`_tick_watch_note_tick` disengage journaled unguarded.**
   The method promises "Never raises", but the disengage block
   called `journal.log_event` with no try/except — a locked
   journal DB would have raised out of the tick end and failed
   the tick (the guard state was already cleared, so only the
   record would be lost, but the contract was broken). Fix:
   the journal + print are now inside a try/except that prints
   a fallback line; the state change stays outside it. New test
   `test_disengage_never_raises_when_journal_fails` (journal
   mocked to raise; guard still disengages, no exception, no
   resumed event recorded).

## Checked, no issue

- `_engage_frozen_tick_guard` sets the flag before journaling
  and never raises; a journal failure leaves the guard engaged
  (fail-closed), not half-engaged.
- `_tick_watch_note_tick` disengage only fires on a tick
  differing from the frozen one; a rewind disengages (fresh
  state), an equal tick changes nothing.
- The `_planner_tick` gate prints `self._tw_last_tick`; while
  the guard is engaged that always equals
  `_tw_guard_frozen_tick` (the note disengages the guard the
  moment a differing tick is seen), so the printed tick is the
  frozen tick. Left as-is.
- Most `TestFrozenTickGuard` tests do not call `_close()` on the
  daemon (same pre-existing pattern as `TestTickWatch`);
  harmless on Linux (temp dirs clean up with open fds). Left
  as-is.
- `ruff format --check` fails on untouched files too (e.g.
  `actions.py`); the repo's `ruff.toml` states CI lint runs
  `ruff check` only, and `ruff check` is clean on all changed
  files. Format is not enforced; not touched.

## Verdict

Gate passed with one finding fixed (above). No other issues.

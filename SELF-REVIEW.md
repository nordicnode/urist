# SELF-REVIEW.md — events-journal-parked-poller (pre-push gate)

Gate run 2026-12-06, before the second push (PROOF.md, STATE.md,
driver logs, suite.log). Re-read the full diff `4394e60..9e52637`
plus the new proof files as a critic, per the standing pre-push
self-review rule. The first push (9e52637) was made before this
gate was written up — the review below covers that diff in full
before the second push, and the gate's verdict applies to both.

## What the diff does

- `server/routes_events.py`: new `_sample_events_after_advance`
  helper + one call in `advance_clock` after the re-pause and the
  `tick_after` read, inside `with ctx.rpc_lock:`.
- `events.py`: `_log_file_identity`, `_saved_offset_record`,
  `saved_drain_offset_for_log`, `drain_replay_expected`,
  `drain_start_offset`; `WatcherDrainer` takes `initial_offset`
  and `_save_offset` writes the log identity.
- `daemon.py`: drainer constructed with
  `initial_offset=drain_start_offset(...)`;
  `_accounting_restart_seed` keys off `drain_replay_expected`.
- `tests/test_daemon.py`: one test renamed/rewritten to pin the
  new fresh-dir behaviour (seeds empty instead of unseeded).
- New `tests/test_events_journal_parked_poller.py` (24 tests).

## Checks

- **Untrusted input / type validation.** The only new parser is
  the drain-offset JSON file (`_saved_offset_record` /
  `saved_drain_offset_for_log`): never raises (OSError /
  ValueError caught, non-dict rejected); non-int offset returns
  None; malformed identity (non-int or half-present dev/ino) is
  treated as unbound, not a mismatch; missing log file returns
  None. Malformed-input cases are covered by tests
  (missing/corrupt/non-int offset, malformed identity, bound
  mismatch, bound offset + missing log). One leniency noted, not
  a bug: `int(record.get("offset", 0))` accepts a numeric string
  or float (truncates) — the file is written by the daemon
  itself as an int, and any accepted value is a valid byte
  offset. No model-reply, HTTP-body, or Lua-JSON parsing was
  touched; no new public endpoint was added.
- **Error paths end the right thing.** `_sample_events_after_
  advance` swallows poller failure (journal is advisory; the
  advance is not) and cannot raise out of the handler — a failed
  sample never fails the advance, and the game was already
  re-paused before the call. `advance_clock`'s 400 path for bad
  `sleep_s` is untouched (sample not called there — verified in
  test). `drain_start_offset` / `drain_replay_expected` never
  raise (OSError caught). The daemon still starts on a corrupt
  offset file.
- **Pause ownership (the load-bearing property).** The sample
  call sits inside the existing `with ctx.rpc_lock:` block, after
  the re-pause; `poll_once` never writes the pause flag and
  collects only while paused; the poller's lock IS the daemon
  lock, so no lock-order hazard and no re-entry of the `c9af8c4`
  race. Verified live: the verification and continuation runs
  exited with the game verified PAUSED, and the driver never
  reported a pause conflict.
- **No duplicated blocks.** The offset-record parsing is shared
  by `saved_drain_offset_for_log` and (via it)
  `drain_replay_expected` / `drain_start_offset`; the two
  callers do not re-implement the file read. `drain_start_offset`
  calls `saved_drain_offset_for_log` twice (once directly, once
  inside `drain_replay_expected`) — two file reads at daemon
  start only; trivial, left as-is.
- **No stale comments or docs.** The `WatcherDrainer` class
  docstring and the `_accounting_restart_seed` comment were
  updated to the new behaviour; the old "no saved drain offset:
  first drain replays" comment is replaced, not left. The
  `test_fresh_state_dir_no_offset_is_unseeded` rename carries a
  comment explaining the behaviour change. `STATE.md` and
  `PROOF.md` record the control and verification numbers.
- **Dead code.** `read_saved_drain_offset` is no longer imported
  by `daemon.py` but still exists in `events.py` (other callers
  use it); grep confirms no remaining reference in `daemon.py`.
  No dead imports in the changed files (ruff clean).
- **Tests hit the changed code offline.** 24 new tests cover the
  offset binding, drain-start decisions, drainer initial offset,
  the sample helper, and the advance-clock handler (mocked
  `set_paused` / `paused_read`, fake handler capturing `_json`).
  No new endpoint, so the "every new endpoint has an offline
  test" rule does not apply.
- **Live verification.** Real game, real mechanics, scratch only:
  pre-fix control (base code, --days 2) reproduced the starvation
  and the replay; post-fix verification (--days 7 + continuation,
  12.6 game days) shows the journal growing 31 -> 194 with six
  classes captured end to end and a clean negative control. The
  year-milestone classes (`citizen_new`, `invasion`/`threat`,
  `season_change`) did not fire naturally and are reported as
  unproven, not claimed. No `dig-now`, no UI keystrokes, no live
  daemon/fort touched, Free Pi only for scratch LLM work.

## Findings

- None blocking. The `int()` leniency and the double
  `saved_drain_offset_for_log` read are noted above and accepted.

## Gate verdict

Pre-push review done, no blocking issues. Second push (proof +
STATE.md + logs) approved.

# INTEGRATION.md — VG-10b: the crash recovery restarts the daemon too

Track: `vg10b-daemon-start` (base `0addbcc`, merge of VG-10).
Worktree: `~/workspace/df-agent-harness-worktrees/vg10b-daemon-start`.
Status: **implemented + offline tests green; NOT proven live.**
VG-10 stays OPEN in the gap register until the live-proof bar
below runs — this track closes the hole VG-10 left, it does not
prove the recovery end to end.

## 1. The finding (proven live 2026-11-29, coordinator's review of VG-10)

The VG-10 crash path restores the save and restarts only
`urist-df-main.service`, then waits for daemon health in
`recover_after_restart` gate 1. But the daemon does NOT
auto-start when df-main restarts. Proven by timestamps: df-main
came up 23:32:58 UTC, the daemon started only at 23:33:26 via a
manual `systemctl start urist-daemon.service`
(`ActiveEnterTimestamp`). The comment in
`systemd/urist-daemon.service` claiming "systemd restarts it
fresh once the DF is reloaded" is wrong for a plain df-main
start/restart — `Requires=` stops the daemon when DF stops, it
does not start it when DF starts — and
`scripts/supervisor/run_df.py` never starts the daemon either
(its only "daemon" mention is a comment).

Consequence on the next fall: the watcher restores the save,
gate 1 times out, recovery fails at "health", and the watcher
never retries — `detect_crash` Branch A required the df-main
unit == "failed", but it is active — so the fort ends up loaded
but daemon-down and unticked. The save-restore half works; the
stack does not come back on its own.

## 2. The fix

Two changes, both in `scripts/fort_watch.py`, crash path only:

### (a) The crash path restarts the daemon explicitly

In `handle_crash`, after the df-main restart succeeds and
before `recover_after_restart` waits for daemon health, the
watcher restarts the daemon unit through the same generic
restarter (`ctx.restarter`, i.e. `systemctl restart <unit>`):

- New `WatchContext.daemon_unit` field, default
  `"urist-daemon.service"` (`DEFAULT_DAEMON_UNIT`), and a
  matching `--daemon-unit` CLI option — the service entrypoint
  configures it the same way it configures `--df-unit`
  (same default; no unit-file change needed).
- A **restart**, not a start, so the step is idempotent
  whether the daemon is down or stale-running (a stale-running
  daemon holding a dead RPC connection is restarted fresh,
  which is what you want after a DF death).
- A daemon-restart failure is retryable like any other
  recovery failure: it journals one `fort_resurrection_failed`
  event naming the daemon unit, keeps the pending crash
  (restore already landed, count unchanged), and retries after
  the backoff.
- Scoped to the crash path only. The `game_over` path
  (`handle_event`) is untouched — the daemon is alive there,
  and it restarts exactly the DF unit and nothing else (proven
  by test, §4).

### (b) Branch A also retries when df-main is active and the daemon is down

`detect_crash` Branch A (restart-only retry of a pending
resurrection whose restore already landed) previously fired
only while the df-main unit was still `failed`. It now also
fires when df-main is `active`/`activating` and the daemon
unit reports `inactive`/`failed` — exactly the state a failed
daemon start leaves behind (df restart succeeded, daemon start
did not, gate 1 timed out). Everything else about Branch A is
unchanged:

- The 1800 s backoff still applies first (a retry inside the
  backoff returns None).
- The N=3 shared guard still applies (`decide_crash` with
  `already_counted=True` — a retry never recounts).
- The base must still be the restored copy (recorded
  `world.sav` mtime_ns/size match) — the retry restarts, it
  never re-restores.
- The deliberate-stop distinction holds: a deliberate stop
  leaves df-main `inactive` and the daemon `inactive` with NO
  pending restore, and Branch A requires a pending restore
  with `restored_backup` — so it can never fire. An `inactive`
  df-main matches neither Branch A arm even with a pending
  record (proven by test, §4). A daemon state lookup failure
  (unknown) also never fires: "down" needs a positive
  `inactive`/`failed` read.
- The retry goes through the normal `handle_crash`
  `restored_already` path, so it restarts the DF unit and then
  the daemon unit again — the DF restart is harmless (it
  reloads the already-restored pinned save) and keeps the
  retry to one code path instead of two.

The retry therefore converges: first attempt restarts DF, then
the daemon; if the daemon start fails, the next poll after the
backoff sees df-main active + daemon down and retries both
restarts; once the daemon comes up, gate 1 passes and the
recovery completes.

## 3. What was deliberately NOT done

- **No supervisor unit change.** No `PartOf`/`Restart`
  change to `urist-daemon.service` — that would be a global
  behavior change; the watcher owns this. The wrong comment
  in `urist-daemon.service` ("systemd restarts it fresh once
  the DF is reloaded") was NOT corrected either — the unit
  file is not an owned file for this track. It is wrong and
  should be fixed by the coordinator (or a track that owns
  the unit files) so the next reader is not misled the same
  way.
- **No `run_df.py` change.** The watcher restarts the daemon
  itself after the df-main restart returns; `run_df.py` still
  owns only the DF reload sequence.
- **No daemon / planner / scoring change.** Nothing.
- **No `game_over`-path daemon restart.** The daemon is alive
  there; restarting it would be pointless churn.
- **No new Branch A arm for a daemon-down with a healthy
  df-main and NO pending restore.** A daemon that dies on its
  own (no crash, no pending restore) is not this watcher's
  job — the daemon unit's own `Restart=on-failure` covers
  that. Branch A only ever retries a pending crash restore.

## 4. What changed, per file

- **`scripts/fort_watch.py`** (only production file changed)
  — `DEFAULT_DAEMON_UNIT = "urist-daemon.service"`;
  `WatchContext.daemon_unit` (default as above);
  `handle_crash`: daemon restart between the df-main restart
  and `recover_after_restart`, with a `fort_resurrection_failed`
  journal event + pending-crash return on failure; `detect_crash`
  Branch A: daemon-down arm (`active`/`activating` df-main +
  `inactive`/`failed` daemon, unknown daemon state never
  fires); module docstring + `handle_crash`/`detect_crash`
  docstrings updated; `--daemon-unit` CLI option, wired in
  `main()`; `cmd_status` crash block now also reports
  `daemon_unit_state` (best-effort, like `df_unit_state`).
- **`tests/test_fort_watch.py`** (60 tests, all offline) —
  new `TestDaemonRestartVG10b` (7 tests): (a) the daemon unit
  is restarted after a successful df-main restart in the crash
  path, in order, by unit name (incl. a custom
  `--daemon-unit` name being honoured); (b) a daemon-start
  failure records a pending crash and the retry fires while
  df-main is active and the daemon is down — no re-restore
  (one aside folder), no recount, and no retry inside the
  backoff; (c) an already-running daemon is still restarted
  (idempotent); (d) a deliberate stop after a pending crash
  never fires; (e) the `game_over` path restarts the DF unit
  only, and the VG-10 trigger conditions are unchanged (the
  pre-existing VG-10 poll tests still pass, updated only
  where the restart-call list gained the daemon call:
  `test_failed_unit_dat_only_live_fort_restores`,
  `test_sustained_absent_under_active_unit_fires`,
  `test_recovery_failure_after_restore_retries_restart_only`,
  `test_drink_below_floor_pauses_loudly_without_loop`,
  `test_game_over_failure_escalates_to_crash_restore_once`).
  No malformed-input table was needed: no function parsing
  untrusted input was touched (`Continuity.from_dict` and the
  journal readers are unchanged).
- **`INTEGRATION-VG10b.md`** (this file).

Not touched, deliberately: `scripts/supervisor/run_df.py`,
`src/dfagent_harness/*` (daemon, planner, scoring,
`fort_reload.py`), `systemd/*`, any Lua helper, any live test,
dfkit.

## 5. Wiring the coordinator must do

1. **Nothing, for the code.** No unit change is needed: the
   shipped `urist-fort-watch.service` runs
   `fort_watch.py --save region2-00125-04-12 run` from the
   repo root, and `--daemon-unit` defaults to
   `urist-daemon.service`. After the merge, deploy as usual
   (the watcher picks the new code up on its next restart).
2. **Check the trigger state:** `fort_watch.py status --save
   region2-00125-04-12` now prints `daemon_unit_state` in the
   `crash` block alongside `df_unit_state`.
3. **Fix the stale comment** in `systemd/urist-daemon.service`
   ("systemd restarts it fresh once the DF is reloaded") —
   it is wrong for a plain df-main start/restart and was the
   reason this hole existed unnoticed. Not done here: the unit
   file is outside this track's owned files.

## 6. Live-proof bar (UNVERIFIED — coordinator's call)

Against a **real** DF-death fall (do NOT manufacture one —
there is no spare fort to kill; wait for a genuine fall,
pending the fort reaching tick 219020). All of the following
must hold, in order (extends VG-10 §6, which still applies
for the restore half):

1. DF dies with the daemon; no `game_over` is written; the
   base folder is `world.dat`-only.
2. The watcher logs the crash, restores the base from the
   newest dated backup, and restarts `urist-df-main`
   (journal: `fort_resurrected`, state file shows
   `resurrections: 1`).
3. The watcher then restarts `urist-daemon.service` with no
   human running systemctl — visible in
   `journalctl -u urist-daemon.service` (a start/restart
   after the df-main restart, not before it) and in the
   watcher's log line order (df restart, daemon restart,
   "recovery: daemon healthy").
4. `GET /v1/health` reports DF reachable, `GET /v1/status`
   shows citizens > 0, paused, drink ≥ 10, and the watcher
   logs `RESURRECTED-OK-CRASH`; the planner loop resumes
   (`loop_paused: false`) and the fort plays on with no human
   action.
5. The state + continuity files survive the restart (count
   still 1 after the daemon comes back).

Daemon-failure retry proof (needs a genuine fall where the
daemon start fails, so it may take a while — do not fake one):

6. After a daemon-start failure, the watcher journals one
   `fort_resurrection_failed` naming `urist-daemon.service`,
   the continuity file holds a pending crash with
   `restored_backup` set, and after the 1800 s backoff the
   watcher retries while df-main is active and the daemon is
   down — restarting both units, without re-restoring (one
   `<save>-dead-*` folder) and without recounting — and the
   recovery then completes.

Until (1)–(5) run, VG-10 stays OPEN and this doc stays
marked UNVERIFIED. A unit test alone is not verification
(repo rule).

## 7. Follow-ups / known limitations

- **Resume-stage recovery failure still does not retry.**
  If the restart+load succeed and the daemon is up but only
  the resume step fails, the fort is loaded and paused and
  Branch A does not fire (the daemon is not down) — same
  intentional asymmetry as VG-10 §7. A human resumes it.
- **A deliberately stopped daemon alone, while a pending
  crash exists, would be restarted.** Branch A cannot tell
  "operator stopped the daemon on purpose" from "the daemon
  start failed": a pending restore means the watcher owns an
  unfinished resurrection, so it retries. Deliberately
  stopping the whole stack (df-main inactive) still never
  fires. If an operator needs to hold the stack down after a
  failed recovery, they should stop the watcher unit first
  (or df-main), as with any other pending retry.
- **The retry restarts df-main again even when it is
  already active.** Deliberate: one retry code path
  (`restored_already`), and re-running the pinned reload is
  harmless. A daemon-only retry was considered and rejected
  as a second path for no real gain.
- **The daemon unit's own `Restart=on-failure` is
  untouched.** If the daemon crashes on its own outside a
  fort fall, systemd still handles that; this track only
  covers the crash-recovery case where the daemon never
  started at all.

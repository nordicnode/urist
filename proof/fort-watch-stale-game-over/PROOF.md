# fort-watch-stale-game-over — PROOF

Track: `track/fort-watch-stale-game-over` off main `1165861`.
VM only. No DF/daemon/scratch started, no systemd unit touched
(fort-watch unit left STOPPED, coordinator-owned), no merge/push.
No scratch stack was started, so no teardown applies.

## Live bug (2026-12-11, supervisor handover)

fort_watch started, immediately acted on OLD journal `game_over`
20753 (fort fallen, from pulled state; fort long since
resurrected/continued to year 341, citizens=1, decisions to
4933), journaled `fort_resurrected` 21135, stopped urist-daemon
1 s after start, `systemctl restart urist-df-main` timed out at
120 s, `fort_resurrection_failed` 21149, retry after 1800 s
backoff. Coordinator stopped the fort-watch unit.

## Root causes found in audit

1. **No staleness check at all.** `poll_once` acted on every
   `game_over` with id > `last_handled_event_id`, however much
   live activity the journal held after it. Handled-ness lived
   only in the per-save state file
   (`fort-resurrection-<save>.json`: `last_handled_event_id`
   advances only on watcher success/guard/escalation;
   `pending_event_id` on a counted attempt). 20753 was never
   marked handled because the fort was brought back by hand on
   another machine — no watcher success ever advanced the
   watermark, and the pulled state file carried the old
   watermark into a journal that had moved on. First-run
   baselining did not save it: the state file EXISTED.
2. **Restart timeout shorter than the stop it waits for.**
   `RESTART_TIMEOUT_S = 120`, but `systemctl restart` waits for
   the job: daemon stop via `Requires=` (TimeoutStopSec=180,
   stop-time quicksave ~130 s worst measured) + DF stop (30) +
   DF start-to-ready, Type=notify (TimeoutStartSec=600). The
   comment claiming systemctl returns once the restart is
   "issued" was wrong. Killing the subprocess does not cancel
   the systemd job; it only made the watcher journal a false
   failure and leave a pending retry that would re-restart the
   fort 30 min later. (The daemon's own 180 s TimeoutStopSec
   and its SIGKILL bound are unchanged — documented margin
   over the ~130 s measured worst case; the watcher timeout
   now exceeds the whole stop+start bound instead of racing
   it.)
3. **game_over path never restarted the daemon.** Restarting
   df-main stops the daemon (`Requires=`) and does not bring
   it back (VG-10b, proven 2026-11-29; again 2026-12-11,
   daemon stopped 1 s in). The crash path already restarted it
   explicitly; the game_over path carried a comment claiming
   "the daemon is alive there", so recovery gate 1 (daemon
   health) could only time out. Both paths now restart DF,
   then the daemon, then verify recovery.

## Fix

- `fr.live_evidence_after_game_over()` (fort_reload.py):
  earliest proof the fort lived again after a fall — a later
  planner decision, a later ticked `daemon_events` row (kind
  not the fall / watcher append / daemon lifecycle), or a
  later `game_over`. Same-tick rows inside a 120 s grace are
  shutdown noise; past the grace, or at a different tick (a
  reloaded fort rewinds), they are proof. `fort_resurrected`
  (journaled BEFORE the restart — intent, not success) and
  `daemon_started` (also fires against a title screen) are
  deliberately NOT evidence alone; a daemon back on a live
  fort leaves decisions/ticked rows, which count.
- `poll_once`: stale check before the retry backoff, per
  event. Stale → watermark advances, pending retry for that
  event clears, count untouched, nothing restarted, journaled
  `fort_game_over_stale` with the evidence. Malformed evidence
  rows fail closed: log, retry next poll, never restart blind.
  Continuity `last_live_at`/`last_live_tick` past the fall is
  also evidence (same grace rule), for a rotated journal.
- First start (no state file): same per-event rule — stale
  falls seed the handled watermark; a fall with no later live
  evidence resurrects. Blanket first-run baselining is gone.
  A CORRUPT state file still baselines past all falls (count
  unknown; acting could bypass the N=3 guard).
- `RESTART_TIMEOUT_S` 120 → 900 (180 + 30 + 600 + margin).
- game_over path restarts the daemon explicitly after DF,
  like the crash path; failure leaves the counted pending
  retry.
- `status` reports `stale_game_over` (with evidence) apart
  from actionable `unhandled_game_over`.

## Tests

New `TestStaleGameOver` (13 tests, tests/test_fort_watch.py):
stale+later decisions = no resurrection and no repeat;
stale+later ticked row; fresh fall after last live =
resurrects (DF+daemon); already-handled = no repeat; first
start only game_over = resurrects; first start stale = seeds
watermark; pending retry + later decisions = cleared, count
stays spent; fort_resurrected/daemon_started rows are not
evidence; same-tick row inside grace = shutdown noise;
continuity evidence; malformed evidence = no blind restart;
status split; restart timeout covers stop+start.

Existing tests updated for the two deliberate semantics
changes (first-start, daemon restart): first-run test now
asserts a fresh fall resurrects; baseline-setup tests seed
the watermark explicitly; VG-10b (e) now asserts the daemon
restart; restarter call counts are 2 per resurrection.

- Focused: `pytest tests/test_fort_reload.py
  tests/test_fort_watch.py -q` → **192 passed, 84 subtests**
  (baseline before change: 179 passed).
- Ruff: clean on both changed source files and both test
  files.
- Full offline suite (AGENTS.md invocation): **7880 passed,
  2 skipped, 1800 subtests passed, 8 failed** — all 8 in
  `test_install_supervisor.py::TestInstallSupervisorStep2`,
  a worktree artifact unrelated to this diff (no changes to
  install-supervisor/systemd in this track): the script's
  save-pointer preflight reads the real S2 state dir but the
  worktree has no gitignored `third_party/.../data/save`, so
  resolve refuses (exit 7). With `URIST_STATE_DIR`/
  `URIST_SAVE_DIR` pointed at empty temp dirs the file passes
  10/10, and it passes in the main checkout. Main moved
  1165861 → 600dfc9 during the track; no overlap with this
  track's files.

Live verification is owed by design: the coordinator owns the
live stack and the stopped fort-watch unit; re-enabling it
(below) is the live proof. Nothing here was verified against
the running fort.

## Coordinator steps to safely re-enable fort-watch

Code-only change; unit files unchanged, no reinstall needed.
The unit runs the main checkout's `scripts/fort_watch.py`, so
merge/deploy first, with fort-watch still stopped.

1. Confirm the fort is live (citizens > 0) and df-main +
   daemon are active. Do not start fort-watch yet.
2. Inspect before starting — status now separates stale from
   actionable falls:
   ```
   ~/workspace/df-agent-harness/.venv/bin/python \
     ~/workspace/df-agent-harness/scripts/fort_watch.py \
     --state-dir ~/.config/df-agent-harness-scratch-s2 \
     --save gen2-region7-00332-01-15 \
     --df-unit urist-df-main.service \
     --daemon-unit urist-daemon.service \
     --base-url http://127.0.0.1:8766 \
     --df-dir ~/workspace/df-agent-harness/third_party/df_47_05 \
     --save-dir ~/workspace/df-agent-harness/third_party/df_47_05/data/save \
     --reload-request ~/.config/df-agent-harness-scratch-s2/reload-request \
     status
   ```
   Expect `game_over` 20753 under `stale_game_over` (evidence:
   a later decision) and `unhandled_game_over: []`. Also note
   `state.pending_event_id` (expected 20753, the timed-out
   attempt) and `state.resurrections` (the incident spent
   one).
3. No manual seeding is needed if step 2 matches: the first
   poll marks 20753 handled, clears the pending retry, and
   journals `fort_game_over_stale`. The spent resurrection
   count stays spent unless refunded deliberately:
   `fort_watch.py --state-dir ~/.config/df-agent-harness-scratch-s2
   --save gen2-region7-00332-01-15 reset` (preserves the
   handled watermark; safe before or after the first poll).
4. Only if 20753 shows under `unhandled_game_over` (evidence
   missing, e.g. journal rotated): seed by hand while the
   unit is stopped — set `last_handled_event_id: 20753` and
   `pending_event_id: null` in
   `~/.config/df-agent-harness-scratch-s2/fort-resurrection-gen2-region7-00332-01-15.json`,
   then re-run status and confirm it is gone from both lists.
5. Start the unit (`systemctl start urist-fort-watch.service`)
   and watch the first poll: expect one
   `game_over 20753: STALE — ...` log line and a
   `fort_game_over_stale` journal row, NO daemon stop, NO
   df-main restart, citizens/tick uninterrupted. That is the
   live proof; record it in the coordinator log.

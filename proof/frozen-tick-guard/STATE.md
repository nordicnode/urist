# STATE.md — frozen-tick guard

Branch `track/frozen-tick-guard`, worktree
`/home/mikey/urist-worktrees/frozen-tick-guard`, base `59e36b2`.
Live fort S2 / daemon 8766 never touched; all verification on a
scratch fort (display :113 / RPC 5013 / daemon 8799, own state
dir — see PROOF.md).

## Problem (run-review 2026-12-06 item 5)

2026-12-05 21:13:46 → 2026-12-06 03:49:47 UTC the live loop made
222 decisions (ids 1967–2188) on frozen game tick 222241 during
the liaison textviewer stall — 6h36m, not the "~30 min" HANDOVER
states. `tick_stagnant` alerted once (event 7693, 00:56:39 UTC)
and nothing acted. The fixed textviewer gate (14fa81d) engaged
03:58:31 UTC and dismissed the stall. The gap is the 6h36m before
it engaged and the alert-only detector. This track does NOT
re-litigate the textviewer gate.

## Design decisions

### Threshold: reuse `TICK_STAGNANT_AFTER_S` (600 s), same as the alert

- Normal planner cadence is one tick per 30 s interval with the
  game advancing between ticks; a healthy tick body (paused
  collect) took up to ~158 s on scratch tick 1, and the alert's
  own 600 s bound already proved itself live (it fired correctly
  at 600 s on 2026-12-06, and never false-fired on the live fort).
- 600 s is ~4x the slowest healthy collect and 3–10x normal
  cadence, so it cannot fire on a normal slow tick or a cold
  collect. On the observed stall it would have engaged 6h26m
  earlier, after at most ~10 min of stale decisions.
- The guard engages at the exact moment and under the exact
  gates the alert fires (unpaused game, loop resumed, no save in
  flight, pause flag known) — one threshold, one code path, so
  alert and guard can never drift apart. No second threshold was
  introduced.

### Action on engage: skip decide+act, do NOT pause the loop or the game

- While engaged, `_planner_tick` skips the `planner.tick(...)`
  call (rule engine, model decider, HAL decider, safety net, and
  all action execution). Records stay `[]`, so the tick tail
  (goals, quicksave, tick-done print, post-tick sample) runs
  exactly as on a no-decision tick.
- The tick itself keeps running — focus probe, dialog advance,
  collect, tick-end unpause, tick note — so a stalled screen can
  still clear (the textviewer gate lives inside the tick; pausing
  the loop would have stopped it running and the 6h36m stall
  would have lasted until a human intervened) and the thaw is
  observed.
- The guard deliberately does NOT pause the loop and does NOT
  pause the game:
  - Pausing the game would deadlock auto-resume: a paused game
    never advances its tick, so a guard that paused the game
    could never disengage on its own. Manual resume would be the
    only way out.
  - Pausing the loop (in-memory or persisted) would stop the
    dialog gate from running (see above) and would need a second
    resume mechanism. Skipping decide+act achieves the same
    protection (zero decisions on the frozen tick) with no new
    state machine.
- The guard never kills/restarts DF and never touches the save.
- Engagement is journaled as `tick_stagnant_guard` (frozen tick,
  stagnant seconds, HAL-drop note) alongside the unchanged
  `tick_stagnant` alert. `/v1/health` carries
  `tick_guard_engaged`, `tick_guard_frozen_tick`,
  `tick_guard_engaged_seconds`.

### Resume: automatic on tick advance (the thaw)

- `_tick_watch_note_tick` disengages the guard the first time a
  tick completes on a game tick different from the frozen one —
  forward, or back after a reload/rewind (a rewind is fresh state,
  so deciding resumes). Journaled as
  `tick_stagnant_guard_resumed`. The guard re-arms for the next
  episode.
- The thaw tick itself still makes no decisions: the guard
  disengages at the tick-end note, after the decide step. Deciding
  resumes on the next tick. This is fail-closed by design — one
  skipped tick per thaw.
- The guard is in-memory only: a daemon restart clears it, and it
  re-engages within one threshold (600 s) if the game is still
  frozen. Worst case after a restart is ~10 min of stale
  decisions before it re-engages — the same bound as the alert.
- A deliberately paused game never engages the guard (the H10
  gate: the clock does not run while paused), and a paused loop
  likewise. Pausing is a deliberate hold, not a hang; the
  pre-existing behaviour of deciding on a paused game is out of
  scope for this track.

### External-decider inbox: drop on engage AND on thaw

- A HAL decision posted while frozen must not be consumed:
  staleness is tick-based and a frozen tick is stale by
  definition. The guard clears the module-level
  `EXTERNAL_DECIDER_INBOX` (the daemon's external decider always
  reads that singleton — `_model_decider` constructs
  `ExternalDecider` with the default inbox and the POST route
  writes the same one) on engage and again on thaw, journaling
  whether one was dropped. New method
  `ExternalDecisionInbox.clear()` returns whether one was dropped.
- A decision posted during the freeze sits in the one-slot inbox
  and is dropped at thaw even though its `base_loop_tick` would
  still look fresh (the loop-tick counter only advances on
  `decide()` calls, which never happen while engaged). HAL re-posts
  on its next poll, so dropping one decision costs one poll cycle;
  consuming a frozen one could queue futile actions on thawed
  state. The loop-tick staleness check (`HAL_MAX_STALE_LOOP_TICKS`)
  is unchanged and still guards the normal path.
- No change to the POST route: HAL may keep posting during a
  freeze; the guard drops at the two choke points instead.

### What the guard does not cover (honest gaps)

- A deliberately paused game: the loop keeps deciding on the
  paused tick, as before. Out of scope — pausing is a deliberate
  hold and the H10 gates exclude it by design.
- A tick wedged mid-body forever (e.g. stuck in RPC retries):
  the watch thread still engages the guard (its check does not
  depend on the tick), but the wedged tick body itself is not
  interrupted — the guard only stops *new* decisions. The
  2026-12-03 wedge (12+ min in `_derive_sites`) is the known
  instance; interrupting a wedged tick is a separate track.
- The guard's engagement is bounded by the watch thread's 30 s
  cadence plus the planner-loop backstop: worst case it engages
  ~30 s after the 600 s threshold, i.e. ~630 s after the last
  tick advance.

### Live-freeze mechanism: textviewer, NOT the artifact box (corrected 2026-12-06)

- The brief's freeze (MADE_ARTIFACT box via
  `showAutoAnnouncement`) is WRONG for this proof, proven by
  probes `probe_freeze` / `probe_freeze2` / `probe_freeze3`
  (daemon OFF) and verify attempts 2-3 (daemon ON): the box's
  pause is ordinary — `SetPauseState(False)` sticks through it,
  the clock runs behind it (~100 ticks/s), focus stays
  `dwarfmode/Default`, and the daemon's tick-end unpause clears
  it every tick. It never freezes the tick under the daemon.
  `MIGRANT_ARRIVAL` (P, no BOX) and `showPopupAnnouncement`
  behave the same: they queue into `status.popups`, no
  force-pause, tick runs on. The LP-17 force-pause popup would
  freeze the tick, but the daemon's own LP-17 path resolves it
  within ~1-3 failed tick-end unpauses (ungated by
  `dialog_advance=false`), far short of the 600 s threshold.
- The working freeze is a real textviewer viewscreen — the live
  liaison-stall shape: `df.viewscreen_textviewerst:new()` +
  `dfhack.screen.show(tv)`, no keystrokes (proven by
  `probe_textviewer`: focus `textviewer`, tick frozen 60 s with
  the pause flag CLEAR, `dialogs.dismiss_current` thaws it and
  the tick resumes). The modal freezes the tick even when the
  pause flag is clear, exactly as the daemon's own comment
  records (liaison meeting, tick 225920, 20+ min).
- Confound, stated honestly: with `dialog_advance=false` the
  dialog gate's kill-switch hold skips every tick while the
  textviewer is up, so decisions stop at the freeze via the
  gate and the guard engages at ~600 s as the backstop. The
  guard's proof is therefore its engagement (journal
  `tick_stagnant_guard` + `/v1/health` fields), its inbox drops
  on engage and on thaw, and the thaw tick's 0 decisions — the
  gate has passed by then, so that 0 is the guard's own gate
  alone — followed by decisions resuming on the next ticks.

## Files changed

- `src/dfagent_harness/daemon.py` — guard state, engage in
  `_tick_watch_check`, disengage in `_tick_watch_note_tick`,
  decide gate in `_planner_tick`, `tick_watch_status` fields.
- `src/dfagent_harness/decision_llm.py` —
  `ExternalDecisionInbox.clear()`.
- `src/dfagent_harness/server/routes_health.py` — guard fields
  on `/v1/health`.
- `docs/DAEMON.md` — H10 section updated (was "alert only").
- `tests/test_daemon.py` — `TestFrozenTickGuard` (14 tests,
  incl. end-to-end `_planner_tick` gate via the `_drive_tick`
  harness).
- `tests/test_decision_llm.py` — `TestExternalDecisionInboxClear`
  (3 tests).
- `proof/frozen-tick-guard/` — `STATE.md` (this file),
  `PROOF.md`, `SELF-REVIEW.md`, `start_scratch.py`,
  `verify.py`.

## Resume point

- Code + offline tests done; live verification on scratch is in
  PROOF.md. Next: commit, pre-push self-review, push
  `track/frozen-tick-guard` to origin. The coordinator deploys
  after merge — this track deploys nothing to the live daemon.

## Live-verification attempts (2026-12-06, UTC)

- **Attempt 1 (~20:54):** baseline OK (7 decisions, tick
  +3057). Freeze failed: the announcement fired mid-tick-body
  while the game was paused, no modal rose. Root cause: the
  scratch daemon's default `diary_writer: "llm"` burned 2x120 s
  model timeouts per tick (no provider on scratch), wedging
  each tick ~270 s. Fix: pre-seed config
  `{"dialog_advance": false, "diary_writer": "external"}`.
- **Attempt 2 (~21:05):** baseline OK (21 decisions, tick
  +16877). Freeze failed twice over: `showAutoAnnouncement`
  with pos=nil, then with a coord, returned ok=true idx=nil and
  raised no modal; DF then aborted (core dumped, known
  Resetting-textures unpause abort) at the migrant wave.
- **Attempt 3 (~21:13):** baseline OK (22 decisions, tick
  +13497). Same no-modal result with the coord fire; DF aborted
  again at the migrant wave (tick 6 end, game tick 118396).
- **Probes (daemon OFF):** `probe_freeze` — the artifact box
  queues in `status.popups`, tick froze only because nobody
  unpaused; unpause sticks, clock runs. `probe_freeze2` —
  MIGRANT_ARRIVAL only pauses briefly, no popup. `probe_freeze3`
  — `showPopupAnnouncement` queues a popup, tick runs on.
  `probe_textviewer` — the textviewer viewscreen freezes the
  tick 60 s with the pause flag clear and dismisses cleanly.
  Conclusion: the box is not a freeze under the daemon; the
  textviewer is. `verify.py` rewritten around it (attempt 4).

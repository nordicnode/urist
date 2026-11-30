# INTEGRATION.md — VG-36c: the no-unpause dialog advance

Track: `track/vg36c-no-unpause-advance`, worktree
`~/workspace/df-agent-harness-worktrees/vg36c-no-unpause-advance`,
from `origin/main` @ `8ce5ff0` (already contains VG-36d: the
AdvanceStepError instrumentation, the kill-switch, the flag/mtime
sampling). Offline only: no live game, no daemon, no SSH. No push.

This file supersedes the VG-36d INTEGRATION.md that was in the
worktree root (that track's doc is preserved in its own commit /
worktree, `track/vg36d-dialog-instrumentation`).

## Why (one paragraph)

Crash 6 (baseline, advance ON, VG-36d live) died at
`dismiss:focus_after` — DF was alive through the dismiss Lua call
and the re-pause, dead by the focus re-read. The kill-switch run
(advance OFF) did NOT crash through the same berserk + textviewer
phase; the run ended by a gameplay fall (fall 17), not a crash.
That refutes the investigation §1.2 inference (most probable:
`is_blocking`'s 2 s unpause) and implicates the advance itself.
The hypothesis is NOT that the unpause RPC fails — crash 6's
unpause call did not raise — but that the game does something
fatal (e.g. a save, a map unload) during the advance's deliberate
game-running windows while the daemon holds the connection.
Change C removes those windows: no `set_paused(False)` anywhere
in the advance path.

## What changed (file / function level)

### `src/dfagent_harness/dialogs.py` — the advance itself

- `is_blocking(client, *, prev_tick=None)` — rewritten. The
  `wait_s` parameter is gone. It reads the focus and the game tick
  ONCE (one paused collect) and compares that tick with
  `prev_tick`, the tick the previous planner tick read for the same
  focus. No `get_paused`, no `set_paused`, no `time.sleep` — the
  pause state is untouched. New helper `_valid_prev_tick`
  (malformed baseline → None, never a guessed tick).
- `dismiss_current(client)` — the unpause-and-repause is gone
  (plus the 1.0 s + 0.5 s sleeps). It still captures the textviewer
  first (VG-14), runs the dismiss Lua, re-reads the focus. The
  audit's `removed` is now tri-state: True (already gone at the
  re-read), False (dismiss refused), None (marked dismissed but
  still up — the expected case; removal verified next tick).
- `journal_detail(audit)` — renders `removed=None` on a dismissed
  screen as `pending (verified next tick)` instead of
  `removed=None`. True / False render as before.
- `advance(client, *, max_rounds=5, prev_tick=None, ...)` — the
  `wait_s` parameter is gone; `prev_tick` is threaded to every
  `is_blocking` call. Every return now carries `tick` (the
  freshest tick read in this call, None when none was read), so
  the caller can store it as the next tick's baseline. New return:
  a dismiss (or a resolved meeting) whose removal is still pending
  returns `ok` False with `dismiss_pending` True and
  `blocked_by` = the focus — the caller must let the game run and
  must not act through the dialog this tick. `game_over` is set
  only when an export_region removal is verified synchronously
  (`removed` True), never on a pending removal.
- `import time` removed (no sleeps left in the module).

### `src/dfagent_harness/daemon.py` — the tick-comparison plumbing

- `_DIALOG_TICK_MAX_AGE_S = 90.0` (module constant): a baseline
  older than 90 s cannot be from the immediately-previous planner
  tick (interval 30 s) and is discarded. Discarding fails safe
  (assume blocked).
- `Daemon.__init__`: `_dialog_tick_focus` / `_dialog_tick_value` /
  `_dialog_tick_at` (None / None / 0.0 until the first advance
  that reads a tick).
- `_dialog_prev_tick(focus)` — the stored baseline for this focus,
  or None. Usable only for the SAME focus and only while fresh;
  a malformed stored value degrades to None.
- `_store_dialog_tick(focus, tick)` — stores the tick an advance
  read; a malformed tick stores nothing, never raises.
- `_clear_dialog_tick()` — drops the baseline.
- `_unpause_at_tick_end()` — the old `_planner_tick` tail
  extracted verbatim (loop-pause re-check, `get_paused` /
  `set_paused(False)`, LP-17 popup handling). The tail now calls
  it. The dismiss-pending path needs the same unpause.
- `_planner_tick` modal branch: passes
  `prev_tick=self._dialog_prev_tick(focus)` to `dialogs.advance`
  (no `wait_s`), stores the returned tick via
  `_store_dialog_tick` (a failure leaves the old baseline), and —
  NEW — on `res.get("dismiss_pending")`: prints the pending
  reason, calls `_unpause_at_tick_end()`, and returns (tick
  skipped, game still unpaused so the removal lands). The pending
  branch sits after the `game_over` check and before the generic
  `not ok` / `dialog_blocked` path, so a pending dismiss journals
  no `dialog_blocked` row. On a playable focus (`else` of the
  modal branch) the baseline is cleared, so the next modal is a
  first sighting even with the same focus string.
- Kill-switch, flag/mtime sampling, Space-fallback logging: all
  untouched.

### `src/dfagent_harness/server/routes_events.py` — the HTTP route

- `POST /v1/control/advance` calls `dialogs.advance(client,
  max_rounds=3)` (no `wait_s`, no baseline — a first sighting is
  assumed blocked). A `dismiss_pending` result journals no
  `dialog_blocked` row (it is not a refusal).

### `docs/DIALOGS.md`

- Detection + advance sections rewritten for the no-unpause
  behaviour (tick comparison, tri-state `removed`,
  `dismiss_pending`, `tick` in the result, daemon pending path).

## Exact new step sequences

### `is_blocking` — before (VG-36d) vs now (VG-36c)

Before (7 steps, 2 tick reads, 2 s unpaused):

1. `is_blocking:focus` — `current_focus`
2. `is_blocking:pause_state` — `get_paused`
3. `is_blocking:tick_before` — `paused_read(collect(status))`
4. `is_blocking:unpause` — `set_paused(False)` if paused
5. `sleep(2.0)` — game unpaused
6. `is_blocking:repause` — `set_paused(True)`
7. `is_blocking:tick_after` — `paused_read(collect(status))`
8. `is_blocking:restore` — `set_paused(False)` if not paused on entry

Now (2 steps, 1 tick read, game never unpaused):

1. `is_blocking:focus` — `current_focus` (unchanged)
2. `is_blocking:tick_after` — `paused_read(collect(status))`,
   converted to an ABSOLUTE tick via
   `clock.absolute_tick_from_status` (a year boundary between the
   two reads is a +1 advance, never a wrap to 0)

Verdict: `blocked = tick_after <= prev_tick`. `prev_tick` None
(first sighting) → blocked True ("assumed blocked, no unpause
probe"). Tick unreadable (malformed status) → blocked False (the
pre-VG-36c behaviour for an unreadable tick: an unreadable tick
cannot prove the clock blocked). Non-modal focus → blocked False,
tick never read.

Gone: `is_blocking:pause_state`, `is_blocking:tick_before`,
`is_blocking:unpause`, `is_blocking:repause`,
`is_blocking:restore` — each named a call that no longer exists.
Kept: `is_blocking:focus`, `is_blocking:tick_after`.

### `dismiss_current` — before vs now

Before (7 steps):

1. `dismiss:focus_before` — `current_focus`
2. `dismiss:read_textviewer` — capture (best-effort)
3. `dismiss:dismiss_lua` — `dfhack.screen.dismiss` +
   `isDismissed`
4. `dismiss:pause_state` — `get_paused`
5. `dismiss:unpause` — `set_paused(False)` if paused
6. `sleep(1.0)` — game in its event loop
7. `dismiss:repause` — `set_paused(True)`
8. `sleep(0.5)` — settle
9. `dismiss:focus_after` — `current_focus` (expected
   `dwarfmode/Default`; `removed = focus_after != focus_before`)

Now (4 steps, no unpause, no sleeps):

1. `dismiss:focus_before` — `current_focus` (unchanged)
2. `dismiss:read_textviewer` — capture, best-effort (unchanged)
3. `dismiss:dismiss_lua` — `dfhack.screen.dismiss` +
   `isDismissed` (unchanged)
4. `dismiss:focus_after` — `current_focus` (unchanged). Expected
   to still show the old screen: `removed` is None (pending) in
   that case, True if the screen is already gone, False only when
   the dismiss itself was refused (`dismissed` False).

Gone: `dismiss:pause_state`, `dismiss:unpause`,
`dismiss:repause` — each named a call that no longer exists.
Kept: `dismiss:focus_before`, `dismiss:read_textviewer`,
`dismiss:dismiss_lua`, `dismiss:focus_after`.

### Step-name accounting (the "13" in the task brief)

The code at HEAD had 14 step names (7 `is_blocking:*` + 7
`dismiss:*`). The brief's "13" is the VG-36d test enumeration:
7 `is_blocking:*` + 6 `dismiss:*` (the test tuple omits the
best-effort `dismiss:read_textviewer`, which is covered
separately — the VG-36d INTEGRATION.md says the same). Change C
removes 8 names — every one of them named a pause / unpause
call that no longer exists — and keeps all 6 that still have a
call: `is_blocking:focus`, `is_blocking:tick_after`,
`dismiss:focus_before`, `dismiss:read_textviewer`,
`dismiss:dismiss_lua`, `dismiss:focus_after`. `AdvanceStepError`
and the `_guarded` wrapping are unchanged; the next failure still
names its step, e.g. `focus 'textviewer': dismiss:focus_after:
connection closed by server ...`. Nothing that still makes an
RPC call lost its step name.

## The behaviour change, and why it is safe

**Dismiss verification is one planner tick slower.** Before: a
dismiss was verified inside the same advance call (unpause,
re-read, `removed` True). Now: a dismiss returns
`dismiss_pending`, the daemon skips the tick but still unpauses
the game at the tick's end, the marked screen is removed by the
game's event loop during the free run, and the next planner tick
verifies it (focus back to `dwarfmode/Default`, or the same modal
still up → re-dismiss, once per tick, until the removal lands).

Why it is safe:

- The removal mechanism is unchanged — `dfhack.screen.dismiss`
  + the game's event loop, proven live 2026-11-26. Only the
  *driver* of the event loop changed: the daemon's normal
  tick-end unpause instead of a dedicated unpause inside the
  advance. The game runs between ticks anyway.
- The tick is still skipped while a modal is up (pending or
  refused): the planner never decides or acts through a dialog.
  The only thing that runs is the tick-end unpause, which is
  what every normal tick does.
- The pending branch cannot deadlock the fort: every pending
  tick unpauses, so the removal gets an event-loop entry every
  planner interval; a screen that stays up is re-dismissed
  (already-dismissed is a no-op mark) and retried next tick.
- A resolved liaison meeting returns pending the same way: its
  bye textviewer appears only once the game runs, so looping
  inside one advance call would re-resolve the same un-removed
  meeting every round (up to `max_rounds`) and then fail the
  tick without unpausing — the exact deadlock the pending
  return avoids.
- `game_over` still requires a verified removal, so the daemon
  never stops the loop on an export_region screen that is still
  up.
- The one-tick delay costs at most one planner interval (~30 s)
  per dismissed screen, against a run that already rewinds
  whole in-game days on a crash.

## What a caller observes differently

- `advance()` callers: a successful dismiss now usually returns
  `ok` False + `dismiss_pending` True instead of `ok` True.
  Callers must treat `dismiss_pending` as "let the game run,
  verify next tick" — NOT as a refusal (no `dialog_blocked`
  journal) and NOT as "proceed with the tick". The daemon does
  this; the HTTP route journals it as a dismiss, not a block.
- `dismiss_current()` callers: `removed` is tri-state now
  (True / False / None). `None` means pending, not failed — a
  caller that treats falsy `removed` as failure will misread
  every normal dismiss. `advance()` handles the tri-state; no
  other in-repo caller reads `removed` directly.
- `is_blocking()` callers: the signature is
  `is_blocking(client, *, prev_tick=None)` — `wait_s` is gone,
  and the call takes ~one paused collect instead of ~2 s plus
  two collects. A caller that passes no baseline gets
  "assumed blocked" for a modal focus.
- Journal: a dismiss line now reads `removed=pending (verified
  next tick)` until the next tick verifies it.

## Offline test evidence

- Full offline suite, the exact AGENTS.md invocation
  (`.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`):
  **3267 passed, 2 skipped, 13 deselected, 621 subtests passed**
  (154.77 s). Run on the exact committed state.
- `ruff check` on all five touched Python files: **clean**
  (`All checks passed!`). (`ruff format --check` is not the
  repo's bar: it also fails on the pristine HEAD file.)
- New / rewritten tests:
  - `tests/test_dialogs.py` — (a) `is_blocking` detects blocked
    via a tick comparison across two planner ticks
    (`test_is_blocking_blocked_via_tick_comparison`,
    `test_is_blocking_clock_advanced_is_not_blocked`); the
    patch helpers raise `AssertionError` on ANY `get_paused` /
    `set_paused` / `time.sleep` call, so the tests prove the
    pause state is untouched, not just that the verdict is
    right. (b) `dismiss_current` verifies removal on the next
    tick without unpausing (`test_dismiss_current_happy_path_unaffected`
    — `removed` None, focus still `textviewer`, no pause call
    or wait; `test_dismiss_current_removed_when_focus_already_changed`;
    `test_dismiss_current_refused_is_not_pending`). (c) Step
    names preserved: `test_is_blocking_names_each_failing_step`
    (focus, tick_after) and
    `test_dismiss_current_names_each_failing_step`
    (focus_before, dismiss_lua, focus_after); the best-effort
    capture test still records `dismiss:read_textviewer`.
    (d) Malformed-input tables (repo rule): `prev_tick`
    (string, bool, float, negative, list, dict, None) and the
    status clock (no year, non-int tick, bool year, year < 1,
    tick out of range, missing tick, missing/non-dict status).
    Plus: year-boundary advance, non-modal short-circuit,
    `journal_detail` pending rendering, advance pending
    returns (textviewer + export_region, the latter proving
    pending is not game over), topicmeeting resolve → pending,
    and `tick` carried on every advance return.
  - `tests/test_daemon.py` — new `TestDialogAdvanceNoUnpause`
    (6 tests): baseline threaded across ticks (stored, passed
    back, focus-mismatch → None), cleared on a playable screen,
    stale (>90 s) baseline discarded, malformed stored baseline
    / malformed result tick degrade, dismiss-pending skips the
    tick BUT still unpauses (`set_paused(False)` called once,
    `planner.tick` not called, no `dialog_blocked` row,
    `dialog_dismissed` row renders pending), and the two-tick
    pending-then-verified sequence.
  - Existing tests updated to the new behaviour (not deleted):
    the VG-36d step tests (new step sets), the topicmeeting
    resolve tests (resolve → pending), the export_region /
    textviewer advance tests (unchanged expectations where the
    dismiss verifies synchronously). `test_vg14_ghost_exclusion.py`
    needed no change (it mocks focus-after as already changed,
    so `removed` stays True there).

## Live-proof bar for the coordinator (NOT run here — offline track)

The loop survives a berserk + textviewer dismiss cycle with the
no-unpause advance and no crash:

1. Restore the pinned save, deploy this track, loop resumed.
2. Wait for a berserk announcement (textviewer) as in crashes
   4–6. Expect, in order, across planner ticks: tick N —
   `dialog_dismissed` with `removed=pending (verified next
   tick)` and the captured textviewer content; tick N+1 — focus
   back to `dwarfmode/Default`, normal tick, clock advancing.
   No `dialog_advance_failed`, no crash, no re-dismiss loop
   (at most one dismiss per textviewer).
3. The counter-proof: if DF crashes again with the same
   save-then-death signature and a VG-36d journal row naming an
   advance step, the advance's unpause windows are exonerated
   as the trigger (they no longer exist) and the hunt returns
   to the save's setter (§7 of the investigation) — record the
   row verbatim either way.
4. Also verify once: a liaison meeting resolves across two
   ticks (resolve → pending → bye textviewer dismissed next
   tick), and an export_region dismiss still flags `game_over`
   only after verified removal.

## Deviations from investigation §6.4 (with reasons)

§6.4 specifies only "`is_blocking` without step (e)" and
"`dismiss_current` without step (d)". Two extensions were
necessary consequences, not scope creep:

1. **The daemon pending branch + extracted tick-end unpause.**
   §6.4 does not say what the caller does with a dismiss whose
   removal is unverified. Returning `ok` False without
   unpausing would deadlock: the game stays paused, the marked
   screen never enters its event loop, and every tick
   re-dismisses it forever. So the daemon skips decide/act but
   still runs the tick-end unpause (`_unpause_at_tick_end`,
   extracted verbatim from the tail). The game still runs only
   where it already ran — at tick end, never inside the advance.
2. **A resolved topicmeeting returns pending too.** The bye
   textviewer appears only once the game runs its event loop,
   so without the pending return the advance would loop
   re-resolving the same un-removed meeting and then fail
   without unpausing — the same deadlock as (1).
3. **Baseline guards not in §6.4**: the baseline is usable only
   for the same focus and only while fresh (90 s), and a first
   sighting assumes blocked. Without the focus match, a new
   modal carrying an old focus string would compare against a
   stale tick and the planner could act through it for a tick;
   without the age cap, a baseline from before a skipped tick
   or restart could do the same. Both fail safe (discard →
   assume blocked).
4. **Absolute ticks, not raw `year_tick`.** The old 2 s window
   made a year-boundary wrap nearly impossible; a 30 s
   cross-tick window makes it a real (if rare) false-positive
   — a modal straddling New Year would read as blocked when
   the clock actually advanced. The status already carries
   `year`, so the comparison uses `absolute_tick_from_status`.
   No new data is collected.
5. **Step-name count**: 8 names removed, 6 kept (see accounting
   above) — every removed name belonged to a deleted pause /
   unpause call. The brief's "13" counts the VG-36d test
   enumeration (which omits best-effort `read_textviewer`); the
   code had 14. No surviving call lost its name.

## Out of scope (not done here, per the task)

- The VG-36d failure-path save-dir mtime fallback defect (bare
  "region2" when DF is dead — separate follow-up, VG-36e).
- The VG-42 Space hole (§6.5: `set_paused(send_space=False)`
  on the dialog path) — separate track. Note: the tick-end
  unpause in the pending path still goes through plain
  `set_paused`, so the Space fallback can still fire there
  exactly as the old in-dismiss unpause could; the advance
  itself no longer calls `set_paused` at all. (The VG-36d
  track recorded zero "pause flag did not stick" rows in the
  daemon logs 11:15–11:58 PST for crashes 3–5, so there is no
  evidence a Space keypress was injected in these crashes.)
- The game-over screen capture/handling follow-up from the
  kill-switch run (the held dialog's text was never captured;
  the stop-time quicksave hung ~2 min against the menu-state
  game) — queued separately, not this track.
- The pending path unpauses without a fresh threat read (the
  tick was skipped before the collect that would have read
  one) — the same as the old in-dismiss unpause did. If a
  threat-hold check is wanted before a pending unpause, that
  is a separate design decision, not a silent change here.
- No live game, daemon, or SSH contact; no push. The pre-push
  self-review gate was run on this diff (no issues beyond the
  two comment/print fixes applied before committing — the
  threat-hold wording in the extracted helper, and the pending
  print mislabelling a resolved meeting as "dismissed"); the
  gate is logged here since there is no push and no
  coordinator-log edit from this track.

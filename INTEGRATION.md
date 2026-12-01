# VG-42 — close the `set_paused` Space hole inside the dialog advance

Track: `track/vg42-space-hole`, worktree
`~/workspace/df-agent-harness-worktrees/vg42-space-hole`, from HEAD
`f2375ba`. Offline only: no live game, no daemon, no SSH to Mikey's
machine. No merge, no push — the coordinator gates the COMMIT alone
and does the live proof.

## The gap (VG-42, gap register)

`set_paused` (actions.py) falls back to one Space keypress via RFR
`PassKeyboardEvent` when `SetPauseState` does not stick on
verification. The dialog advance runs while a force-pause
announcement textviewer can be up, and `SetPauseState(False)` is
known not to stick there (70 "pause flag did not stick" daemon_error
events on 2026-11-29) — so the fallback could inject a Space keypress
into the modal, violating the no-keystroke rule. Evidence it has NOT
fired yet: zero "pause flag did not stick" rows in the daemon journal
across crashes 3–5, and crash 6's row recorded `space_fallbacks=0`.
The hole is real; the firing is unobserved.

## Deviation from the fix direction as written — form, not substance

The investigation (§1.3, §6.5) says `is_blocking` and
`dismiss_current` call `set_paused` (dialogs.py:175,179,183,315,317).
At this base (`f2375ba`, post-VG-36c) that is no longer true:
VG-36c removed the direct `set_paused` calls from both functions —
`dismiss_current` makes no pause call at all, and `is_blocking`
reaches `set_paused` only indirectly, through `paused_read`
(read_safety.py:63,71) for its one tick read. The hole is still
live, one hop deeper: `paused_read` pauses the game if running
(`set_paused(True)`) and restores the entry state afterwards
(`set_paused(False)` — the dangerous direction, an unpause that
will not stick while a force-pause textviewer is up).

The fix direction is therefore implemented in that form:

- `set_paused` gains `send_space: bool = True`; with `send_space=False`
  a flag that does not stick fails loudly instead of sending Space.
- `paused_read` gains the same keyword and threads it to both of its
  `set_paused` calls.
- `is_blocking` — the only dialog-path caller of `paused_read` —
  passes `send_space=False`.
- `dismiss_current` needs no change: it makes no `set_paused` call
  (verified by grep; its docstring already says so).
- Every other caller keeps the default `True`: the Space fallback is
  the proven post-reload recovery and must keep working there.

A second stale claim was corrected in the same commit because the
fix makes it load-bearing: both `dialogs.is_blocking`'s docstring and
`docs/DIALOGS.md` ("Detection") said "The pause state is untouched:
no `set_paused` call is made" — false at this base, since the tick
read pauses/restores through `paused_read`. Both now state the truth
(pause + restore via `paused_read`, `send_space=False`).

## What changed (file:line, worktree HEAD)

- `src/dfagent_harness/actions.py:464-465` — `set_paused(client,
  paused, *, send_space: bool = True)`. New branches at :491-512:
  when `send_space` is False and the first attempt raised, the
  original exception is re-raised unmasked (a dead connection is
  the caller's loud failure, not a verification failure); when
  the flag simply did not stick, one daemon-log line
  ("`set_paused Space fallback suppressed (send_space=False;
  wanted ..., got ...)`") is printed and `_Fail("verification",
  "pause flag did not stick: ... (Space fallback disabled on
  this path)")` is raised. The default-True path (:513-526) is
  byte-identical in behaviour: same log line, same counter
  increment, same one Space + retry. The VG-36d comment is
  updated to point at VG-42 instead of saying VG-42 owns it.
- `src/dfagent_harness/read_safety.py:42-43,71,79` —
  `paused_read(..., *, restore=True, send_space=True)`; the flag
  is passed to both `set_paused` calls (the pause and the
  restore). All other `paused_read` callers are untouched and
  keep the default.
- `src/dfagent_harness/dialogs.py:222,248-253,272` — `is_blocking`
  calls `paused_read(..., send_space=False)`; docstring corrected
  (see above) and the VG-42 rule documented.
- `docs/DIALOGS.md` ("Detection") — the same stale "no
  `set_paused` call" sentence corrected to the VG-42 truth.
- Tests (10 new, 2 existing fakes updated for the new kwarg):
  - `tests/test_actions.py` — `TestSetPausedSpaceFallback`:
    `test_no_space_when_send_space_false` (both directions:
    `_Fail` "did not stick" + "Space fallback disabled", zero
    `PassKeyboardEvent`, counter unmoved, "suppressed" log line);
    `test_send_space_defaults_true` (signature default pinned
    `is True` AND behavioural: the toggle client sticks only
    after one Space); `test_transport_error_reraised_when_send_space_false`
    (a dead connection propagates `TransportError` unmasked, no
    Space); new `_PauseDeadClient` stub.
  - `tests/test_read_safety.py` — `TestPausedReadSendSpace`:
    `send_space=False` reaches both the pause and the restore
    calls; the default is `True`; from-paused needs no pause
    call at all. The two pre-existing `_set_paused` fakes accept
    the new kwarg.
  - `tests/test_dialogs.py` — `test_is_blocking_tick_read_passes_send_space_false`
    (the `_patch_is_blocking` fake records `send_space`);
    `test_is_blocking_no_space_when_pause_wont_stick` and
    `test_is_blocking_no_space_when_restore_unpause_wont_stick`
    (REAL `paused_read` + REAL `set_paused` under `is_blocking`,
    stub client: `AdvanceStepError` step `is_blocking:tick_after`,
    zero `PassKeyboardEvent` — the stub raises `AssertionError`
    on any keypress, so a reintroduced Space fails the test
    instead of silently "fixing" the flag);
    `test_is_blocking_happy_path_sends_no_space` (positive
    control: flag sticks, blocked verdict, no keypress, entry
    pause state restored).

Malformed-input rule (AGENTS.md): no new function here parses
untrusted input. `set_paused` takes a bool from internal callers
only; `paused_read` takes a callable; `is_blocking`'s untrusted
inputs (`prev_tick`, the Lua status dict) already have their
malformed-input tables (`test_is_blocking_malformed_prev_tick_table`,
`test_is_blocking_malformed_status_table`). No new table owed.

## Advance-path audit (what was checked, not changed)

Every `set_paused` caller was audited against the advance path
(`dialogs.advance` → `is_blocking` / `dismiss_current` /
`resolve_topicmeeting` / `current_focus` / `read_textviewer`).
Only `is_blocking`'s tick read reaches `set_paused`, via
`paused_read` — now `send_space=False`. `dismiss_current`,
`resolve_topicmeeting`, `read_textviewer`, `capture_held_textviewer`
and the daemon's focus probe / VG-36c trace make no pause calls.
`announcement_popup.read_reports` uses `paused_read(restore=False)`
on the tick-end unpause-failure path, not from the advance — and
when a popup is up the game is already paused, so that call makes
no `set_paused` call at all.

NOTED, out of scope (flagged, not changed): the daemon's tick-end
unpause (`daemon.py`, `_unpause_at_tick_end`) still uses the
default `True`. It runs AFTER `advance` returns, so it is outside
the advance — but while a textviewer is still held
(`dismiss_pending`, removal pending the tick-end unpause) it could
still send Space into it. That path is the LP-17 popup path, with
its own stuck-unpause detector and Mikey-approved Enter handling;
changing its fallback would alter LP-17 detection and is a separate
decision for the coordinator, not part of VG-42.

## Offline proof

Exact AGENTS.md offline invocation, run in this worktree with the
main checkout's `.venv` (the worktree has no `.venv` of its own;
tests resolve `src/` relative to themselves):

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **3315 passed, 2 skipped, 13 deselected, 660 subtests passed**
in 153.50s.

Ruff on all touched files: **All checks passed!**

Pre-push self-review gate (AGENTS.md, as critic on the full diff):
no findings. Every function taking untrusted input already had its
malformed-input table (none new introduced); every error path ends
the tick, not the run (`AdvanceStepError` from `is_blocking`,
`ReadRefused`/`_Fail` inside it); no duplicated blocks; no stale
comments or docs (the two stale "no set_paused call" claims were
corrected in this commit); no new public endpoint.

## LIVE-PROOF BAR (for the coordinator)

From the gap register: **live proof that the advance still works
when pause does not stick (it fails the tick, not sends Space).**

How to observe it (no new instrumentation needed — VG-36d already
journals it):

1. Deploy this commit and let the loop run until a force-pause
   announcement textviewer is up (season boundary, berserk, or any
   announcement) — the state where `SetPauseState(False)` is known
   not to stick.
2. On a tick where the advance runs against that textviewer, expect:
   - the daemon log line `dfh actions: set_paused Space fallback
     suppressed (send_space=False; wanted ..., got ...)` — the
     hole stayed closed, visibly;
   - a `dialog_advance_failed` journal row naming step
     `is_blocking:tick_after` with "pause flag did not stick ...
     (Space fallback disabled on this path)" — the tick failed
     loudly;
   - `space_fallbacks=0` on that row (the VG-36d counter did not
     move — no Space was sent);
   - the textviewer still up afterwards, undismissed by any
     keypress (its content is captured by the normal path when
     the pause sticks again; a Space-dismissed dialog would show
     as a dismiss with no capture).
3. On the healthy path (flag sticks), the advance behaves exactly
   as before — dismisses proceed, no new failure mode. The
   positive control is already proven offline
   (`test_is_blocking_happy_path_sends_no_space`); live, any
   ordinary textviewer dismiss after this deploy is the same
   evidence.

What would REFUTE the fix live: a `dialog_advance_failed` row
with `space_fallbacks > 0` during an advance, or a "Space fallback
fired" daemon-log line on a tick whose advance ran — either means
a dialog-path caller still reaches the fallback with the default.

## What this track did NOT do

- No live game, daemon, or SSH contact; no live tests run; no
  daemon started.
- No merge, no push. No gap-register or coordinator-log edits
  (coordinator-owned files).
- `dfkit` untouched. No other track's worktree touched.

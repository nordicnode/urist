# VG-36d — dialog-advance instrumentation + kill-switch — INTEGRATION.md

Track: `track/vg36d-dialog-instrumentation`, from HEAD `a54a548`.
Offline only: no live game, no daemon, no SSH to Mikey's machine.
Implements §6.1 (change A) + §6.2 (change B) of
`INVESTIGATION.md` (track `vg36-dialog-advance-investigation`,
commit `f2758ca`) — exactly that, nothing more. No change C
(no-unpause advance), no §6.5 Space-hole hardening (filed
separately as VG-42 — the coordinator confirmed ZERO "pause flag
did not stick" rows in the daemon logs 11:15–11:58 PST for
crashes 3–5, so there is no evidence a Space keypress was
injected in these crashes).

Status: **code ready, NOT live-proved.** A claim without live
proof stays open. The diagnostic run (§6.3, carried forward
below) is what proves or refutes the candidates; the coordinator
owns merging, gating the COMMIT alone, and all live proof.

## What changed

### Change A — instrumentation inside the advance (logging only, always on)

`src/dfagent_harness/dialogs.py`
- New `AdvanceStepError(Exception)` with a `.step` attribute. Its
  message is the underlying error's text, so existing `str(exc)`
  readers see the same text as before.
- New `_guarded(step, fn, *args, **kwargs)`: calls `fn`, re-raises
  any failure as `AdvanceStepError(step, exc)` (an `AdvanceStepError`
  passes through unchanged — never double-wrapped).
- `is_blocking`: every inner RPC call is step-named:
  `is_blocking:focus`, `is_blocking:pause_state`,
  `is_blocking:tick_before`, `is_blocking:unpause`,
  `is_blocking:repause`, `is_blocking:tick_after`,
  `is_blocking:restore`.
- `dismiss_current`: every inner RPC call is step-named:
  `dismiss:focus_before`, `dismiss:read_textviewer`,
  `dismiss:dismiss_lua`, `dismiss:pause_state`, `dismiss:unpause`,
  `dismiss:repause`, `dismiss:focus_after`.
- The `read_textviewer` capture stays best-effort (VG-14): a dead
  connection there records the step in the capture-failure reason
  (`capture failed: dismiss:read_textviewer: <exc>`) and the
  dismiss still proceeds — its own step names the failure if DF
  is really dead.
- `advance()` docstring notes the raise. No behaviour change on
  any success path (the wrapping only annotates failures).

Note on step names vs the §6.1 list: the spec's list omits three
RPC calls that are genuinely inside the two functions — the
`get_paused` reads (`is_blocking:pause_state`,
`dismiss:pause_state`), the `dismiss_current` entry focus read
(`dismiss:focus_before`), the `is_blocking` entry-state restore
(`is_blocking:restore`), and the `dismiss_current` re-pause
(`dismiss:repause`, the second half of the spec's single
`dismiss:unpause`). All spec-listed names are present verbatim;
the extras close the gaps so that *every* inner RPC call is
named, as the spec's opening sentence requires. If the
coordinator prefers the exact spec list, these five are the
only names to drop — the daemon side needs no change.

`src/dfagent_harness/actions.py`
- New module counter `_SPACE_FALLBACK_COUNT` + `space_fallback_count()`.
- `set_paused` logs every Space-fallback firing (one daemon-log
  line: `dfh actions: set_paused Space fallback fired (wanted
  <bool>; count <n>)`) and increments the counter. Logging only;
  the recovery itself is unchanged.

`src/dfagent_harness/daemon.py` — failure path
(`_planner_tick`, the `dialogs.advance` except block)
- New module function `format_dialog_advance_failure(focus, exc,
  flag, mtime, space_fallbacks=None)` — the journal-detail
  builder. Format:
  `focus '<value>': <step>: <exc> flag=<true|false|unknown>
  world.sav mtime=<mtime|absent> [space_fallbacks=<n>]`
  The step comes from `exc.step` (absent for a plain exception —
  no step segment then). Malformed inputs degrade, never raise.
- On an advance failure the daemon now samples `autosave_request`
  once (`_vg36c_read_flag`) and the save-dir snapshot
  (`_vg36c_snapshot_save_dir`) — best effort, never raising —
  plus the Space-fallback delta for this advance
  (`space_fallback_count()` snapshotted before the call), and
  journals the built detail as `dialog_advance_failed` (and
  prints it). A `false` flag means the RPC server was still alive
  at the failure point; `unknown` means DF was already dead (or
  the sample itself failed). The tick is still skipped and
  retried next tick, as before.

### Change B — dialog-advance kill-switch (config flag, default ON)

`src/dfagent_harness/daemon.py`
- `DaemonConfig` gains `dialog_advance: bool = True`.
  `DaemonConfig.from_dict` already passes known fields through,
  so `config.json` `{"dialog_advance": false}` is enough; no CLI
  change required. Round-trips through `save_config`/`load_config`.
- In `_planner_tick`, when `focus != "dwarfmode/Default"` and the
  flag is off: skip `dialogs.advance`, journal `dialog_blocked`
  once per focus (`dialog advance disabled by config; game on
  blocking focus '<value>'; tick skipped`, same
  `_last_dialog_focus` dedup as the refusal path), and return
  (skip the tick) — the same skip path the `not res.get("ok")`
  branch already takes.
- Safety: the flag changes nothing else. A textviewer stays up
  and the clock stays blocked while it is up, so the fort stalls
  during the diagnostic run — that is the point. The loop,
  poller, watcher, and quicksave path are untouched. The
  supervisor still restarts DF on a crash.

### Tests

- `tests/test_dialogs.py`: stub client raising `TransportError`
  at each step in turn, asserting the step name (all 7
  `is_blocking:*` + 6 `dismiss:*` steps); the read_textviewer
  best-effort case (step recorded, dismiss proceeds); happy
  paths unaffected; `advance()` propagates the step error
  unchanged; `_guarded` never double-wraps.
- `tests/test_actions.py` (`TestSetPausedSpaceFallback`): the
  fallback fires exactly once (logged + counted) when
  `SetPauseState` does not stick and Space recovers it; no log
  line and no count move when the set sticks.
- `tests/test_daemon.py`:
  - `TestDialogAdvanceFailureDetail`: a step-named failure with
    a live RPC server journals `flag=false`, a real
    `world.sav mtime`, and `space_fallbacks=0`; a dead DF
    journals `flag=unknown` + `mtime=absent` with no step
    segment for a plain exception. (The pre-existing
    `TestDialogAdvanceFailureLogging` test was updated to the new
    print/detail format — same assertions, plus `flag=unknown` /
    `mtime=absent`.)
  - `TestFormatDialogAdvanceFailure`: malformed-input table for
    the new journal-detail builder (non-str focus, non-Exception
    error, non-bool flag, non-numeric mtime, non-int fallback
    count, non-str step attribute, `exc=None`).
  - `TestDialogAdvanceKillSwitch`: flag off skips the advance
    (mock would raise if called), journals `dialog_blocked` once
    per focus and again on a new focus; flag on (default) runs
    the advance and journals the normal refusal row; config
    round-trip through `save_config`/`load_config`.

## Offline verification (this track)

- Offline suite (the AGENTS.md invocation — ignore every
  `*_live.py`, deselect the six live classes by exact name):
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`
  Result: **3249 passed, 2 skipped, 13 deselected, 621 subtests
  passed in 150.86s** (full offline invocation, this worktree,
  2026-11-30).
- Ruff on the six touched files: clean.
- Pre-push self-review (repo gate, AGENTS.md): re-read the full
  diff as a critic before the coordinator pushes. Findings:
  - Every new function taking untrusted input
    (`format_dialog_advance_failure`, `_parse_autosave_request`
    unchanged) validates types and degrades, never raises —
    covered by the malformed-input table.
  - Every error path ends the right thing: the advance failure
    still skips the tick (not the run); the kill-switch skip is
    the same tick-skip path; the flag/mtime sampling can never
    raise out of the except block.
  - No duplicated blocks; no stale comments or docs (the VG-36b
    comment in the except block was updated to VG-36b/VG-36d).
  - No new public endpoint.
  - No live proof yet — the diagnostic run below is the owed
    proof; nothing here claims otherwise.

## Diagnostic run plan for the coordinator (§6.3, carried forward)

Preconditions (all must hold before starting):
- Pinned save restored (07-16, tick 220636, md5 `a00521b9`).
- Stack up, VG-36d deployed.
- External mtime watch running, with its poll interval recorded
  (the "2–6 s" offsets need the watch's resolution — see
  INVESTIGATION.md §7.8).
- Crash-5 `dfhack`/`stderr` logs preserved (the next reload
  preserves them into `logs/df-crashes/` — do NOT start the run
  before confirming they are saved).

### 1. Baseline (advance ON, ~30 min or until the next crash)

`dialog_advance` stays `true` (default). Expectation if
candidate #1 (the unexplained save) is right: the next crash
reproduces the signature (save 2–6 s before, advance fails) AND
change A now names the failing step + the flag value at death.
Read the `dialog_advance_failed` journal row:
- `flag=true` → the transient flip is CONFIRMED; the hunt
  narrows to the setter (INVESTIGATION.md §7 checks 5–7:
  the running DF's `d_init.txt` vs the H8 file, his machine's
  `dfhack.init` + DF copy audit, external-actor audit).
- `flag=false` with an unmoved save dir → the save did NOT come
  through the flag at death; candidate #1's mechanism is wrong
  and the writer is external/DFHack (§2.2 rows (b)/(c)).
- The step name replaces the §1.2 inference ("most probable
  site is the re-pause / second tick read") with a logged fact.
  Also check the daemon log for `set_paused Space fallback
  fired` lines around the crash, and the row's
  `space_fallbacks=<n>`.

### 2. Kill-switch run (advance OFF, one full berserk cycle)

Set `{"dialog_advance": false}` in the daemon `config.json`
and restart the daemon only (DF stays up). Let the game play
until a textviewer opens (a berserk is due days after every
07-16 restore) and through at least one season boundary if it
arrives. Expect `dialog_blocked` rows (`dialog advance disabled
by config; ...`) once per focus, ticks skipped, the fort stalled
with the textviewer up — that is the diagnostic state, not a
play state.

| Outcome | Reading |
|---|---|
| DF crashes again with the same save-then-death signature and zero advance traffic | Candidate #2 (the advance) is EXONERATED. The trigger is the save (or the announcement) alone; the hunt moves entirely to the save's setter (§7 checks). Re-enable the advance afterwards (the fort needs it to play). |
| DF survives indefinitely with textviewers piling up (clock blocked, ticks skipped, no crash across a berserk AND a season boundary) | Candidate #2 is IMPLICATED. The advance (or something it does — the unpause windows, §1.1 steps (e)/(d)) is necessary for the crash. Next step is change C (§6.4), not a blind re-enable. |
| DF crashes WITHOUT the preceding save (mtime watch shows no save write) | Candidate #1 is REFUTED as the proximate trigger; the advance (or the announcement) kills DF directly and the earlier saves were coincidental or an effect of the advance's unpause. Re-rank with the new data; do not re-run the same run hoping for a different result. |

### 3. Re-enable

Whatever the outcome, set `dialog_advance` back to `true`
(or leave the run's conclusion in the gap register with the
evidence) and record the run in the coordinator log + VG-36 row
before resuming normal play. The loop must not be left on the
kill-switch: a stalled fort is a diagnostic state, not a play
state.

## What this track did NOT do

- No live game, daemon, or SSH contact; no daemon started, no
  pytest live tests run, no live process touched. `dfkit`
  untouched. No push (the coordinator pushes after live proof).
- No change C (no-unpause advance) — only if the kill-switch run
  implicates the advance.
- No VG-42 Space-hole hardening (`send_space=False` on the
  dialog path) — filed separately.
- No gap-register or coordinator-log edits (coordinator-owned
  files).
- The `AGENTS.md` stale "~7 FPS on this VM" figure (noted in
  INVESTIGATION.md §4.1) is not fixed here.

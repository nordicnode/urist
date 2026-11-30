# INTEGRATION — VG-36c flag-per-tick instrumentation

Track: `track/vg36c-flag-trace` (from HEAD `af02222`)
Worktree: `~/workspace/df-agent-harness-worktrees/vg36c-flag-trace`
Scope: daemon.py logging only. No behavior change: the tick flow, the
dialog handling, the collect, and the quicksave are all untouched —
two extra cheap Lua reads per tick and two stat calls, journaling only
on change.

## Background

VG-36: DF crashes with the mechanism PROVEN by gdb (map unload → RPC
teardown → Ruby abort) but the trigger unknown. Two suspects are ruled
out: the persisted autosave_request flag (probed FALSE twice at load,
tick 220636) and SDL (no SDL frames in the crash thread). What is still
unknown: whether autosave_request ever flips true mid-run, and when the
save dir's mtimes move relative to the crash. This track adds the
instrumentation that answers both, so the next crash leaves the
evidence in the journal.

## What changed

### `src/dfagent_harness/daemon.py`

**Flag parser** — new module-level `_parse_autosave_request` (~line 105).
Parses the `print(df.global.ui.main.autosave_request)` output. Lua
prints exactly `true` or `false`; anything else (empty output, a
non-string, extra tokens, `nil`, `1`/`0`, `True`) returns None
(unknown), never a guessed value — a guessed False would hide a flip,
a guessed True would fake one. Malformed-input test table in
`tests/test_daemon.py` (17 cases).

**Per-tick trace** — new `_vg36c_trace_tick(game_tick)` (~line 3123),
called from `_planner_tick` (~line 1017) immediately after the focus
probe succeeds and BEFORE the `fort_loaded` check, any dialog handling,
and the full collect. Placement is deliberate: the 2026-11-30 crashes
hit at the start of a tick, during `dialogs.advance`, so a trace that
ran after the collect would miss the flag value at the crash. The game
tick comes from the poller's last state (`absolute_tick_from_state`,
one tick stale at most); None when the poller has none yet.

- Flag: `_vg36c_read_flag` (~line 3043) does one Lua read
  (`print(df.global.ui.main.autosave_request)`, timeout 10s, the
  focus-probe pattern) and parses it. A failure returns None.
- Save dir: `_vg36c_snapshot_save_dir` (~line 3077) stats
  `<save_root>/<region>/world.sav` and lists the dated backup dirs
  with the same `save_root.iterdir()` + `startswith(save_dir)` pattern
  `_quicksave_if_due` uses. The region is resolved fresh each call
  (`_vg36c_resolve_save_dir`, ~line 3058, same
  `cur_savegame.save_dir` probe as the quicksave, fallback
  `"region2"`): a reload can move the fort to another region mid-run,
  so a cached name would watch the wrong dir.
- Journaling is change-only. An unchanged flag and an unchanged save
  dir journal nothing, so a healthy run adds zero journal rows per
  tick. The first successful flag read journals as the initial value
  when start() never got one; the first snapshot baselines silently.

**Start-time baseline** — new `_vg36c_baseline_at_start` (~line 3097),
called from `Daemon.start()` (~line 718) right after the watcher
install, once the RPC client is connected. Journals the initial flag
value and the save-dir snapshot once. Best-effort: an unreachable DF
journals nothing and the first planner tick baselines instead; the
method never raises, so start() can never fail on it.

**State** — `__init__` (~line 667): `_vg36c_last_flag: Optional[bool]`
(None = unknown, not False) and `_vg36c_save_baseline:
Optional[tuple[Optional[float], frozenset[str]]]` (None = not yet
baselined). Construction stays journal-clean.

**Degradation** — every helper never raises, and `_vg36c_trace_tick`
itself is wrapped in a final try/except that prints and continues:
an RPC failure, an unreadable save dir, or a journal failure degrades
to silence and the tick goes on. The tick path already handles RPC
failure; the trace adds no new failure mode.

## Journal event kinds (all in `journal.db` `daemon_events`)

| kind | when | detail fields |
|---|---|---|
| `autosave_request_initial` | once, at daemon start (or first successful tick read if start missed it) | `autosave_request initial value: true/false; planner tick N` (start-time row has no planner tick); journal `tick` = game tick when known |
| `autosave_request_flipped` | flag changes value | `autosave_request flipped false -> true; planner tick N`; journal `tick` = game tick. **A flip to true is unmissable: this kind appears only on a flip.** |
| `save_dir_baseline` | once, at daemon start | `save dir baseline: world.sav mtime <float or 'absent'>; backups: <comma list or 'none'>` |
| `save_dir_changed` | world.sav mtime moves, or the backup set changes | `save dir changed: world.sav mtime <before> -> <after>; backups added: <list or 'none'>; backups removed: <list or 'none'>; planner tick N`; journal `tick` = game tick |

Post-crash forensics: the last `autosave_request_flipped` row (or its
absence, with the `autosave_request_initial` row proving the trace was
live) says whether the flag ever went true; the last
`save_dir_changed` row says when the save dir last moved. Both carry
the game tick, so they line up against the crash tick.

## Tests (`tests/test_daemon.py`, class `TestVG36cFlagTrace`, ~line 2725)

Fake client `_FlagClient` (~line 2699): scripted flag value, optional
failure on the flag read (`fail_flag`) or on every read (`fail_all`).

- `test_parse_autosave_request_malformed_table` — 17-case table.
- `test_flag_journals_once_at_start_then_only_on_change` — baseline
  journals one initial event; three same-value ticks journal nothing;
  a flip journals exactly one `autosave_request_flipped`
  (`false -> true`, planner tick 3, game tick 214191); still-true
  journals nothing; flip back journals a second (`true -> false`).
- `test_flag_read_failure_leaves_unknown_then_initial_on_retry` — a
  failed start read journals no flag event (save-dir baseline still
  lands); a failed tick read is silent; the first successful read
  journals as initial, not a flip.
- `test_save_dir_journals_only_on_change` — unchanged: silence; an
  mtime move: one event with before/after; no further move: silence;
  a new dated backup dir: one event naming it under `backups added:`;
  its removal: one event under `backups removed:`.
- `test_rpc_failure_in_either_read_does_not_fail_tick` — dead RPC and
  a missing client: no raise, no flag events.
- `test_planner_tick_runs_trace_before_collect` — a full driven
  `_planner_tick` (same stub shape as `TickTimingTests._drive_tick`)
  with flag true journals the initial value once and still runs the
  planner once: proves the wiring, not just the helpers.
- `test_planner_tick_survives_dead_rpc_in_trace` — a full driven tick
  with dead RPC: planner still runs once, `tick 3 done` still prints.

## Verification

- Offline suite (AGENTS.md invocation): **3180 passed, 2 skipped,
  13 deselected, 577 subtests passed** (includes the 7 new tests).
- Ruff (`ruff check src tests scripts`): clean.
- **NOT verified live** (offline track by design): no live game, no
  daemon, no running process was touched. Live proof is the
  coordinator's after merge: a real daemon start must show one
  `autosave_request_initial` + one `save_dir_baseline` row, and a
  real tick must add no rows while the flag and save dir are steady.
  A live flip can only be observed if the flag ever actually flips.

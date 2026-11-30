# INTEGRATION — H8 quicksave warning + VG-36b dialog-advance focus logging

Track: `track/vg36b-dialog-focus` (from HEAD `9246fdc`)
Worktree: `~/workspace/df-agent-harness-worktrees/vg36b-dialog-focus`
Scope: daemon.py logging only. No behavior change: the save itself,
the dialog-advance flow, and the tick skip/retry are all unchanged.

## What changed

### `src/dfagent_harness/daemon.py`

**VG-36b — dialog-advance failure names the focus** (`_planner_tick`,
~line 996). On 2026-11-30 DF died twice at the start of a planner tick
during the focus probe / dialog advance, and the daemon's last log both
times was `dialog advance failed: connection closed by server while
reading 8 bytes (0 received)` — with the probed focus value never
logged, so the crash could not name the screen DF was on. The except
block now prints the focus and journals it:

- print: `dfh planner: dialog advance failed (focus 'dwarfmode/Trade'): ...`
- journal: `dialog_advance_failed` event, detail `focus 'dwarfmode/Trade': ...`

The `focus` local is the probed one (assigned just above the try from
`get_focus`); control flow is unchanged — the tick is still skipped and
retried next tick.

**H8 — quicksave verification warning** (`_quicksave_if_due`, ~line 3060).
The two success signals are now tracked separately (`new_backup`,
`sav_advanced`) instead of one combined `saved` check:

- Neither signal → loud `daemon_error`: `QUICKSAVE FAILED: no new
  <region> backup appeared and world.sav did not advance — the save did
  not process; ... Check AUTOBACKUP in data/init/d_init.txt
  (AUTOBACKUP:NO means no dated backup is ever written)`. This replaces
  the old soft "may not have processed" line for this case.
- world.sav advanced but no new backup → `daemon_error`: `quicksave
  finished but no new <region> backup appeared (world.sav advanced) —
  dated backups are off; check AUTOBACKUP in data/init/d_init.txt`.
- New backup appears → silent, as before.

Background: the 2026-11-30 migration left Mikey's machine
AUTOSAVE:NONE + AUTOBACKUP:NO, so quicksave reported success while
writing no dated backup; H1 has since set AUTOBACKUP:YES there.

**H8 — d_init settings logged once at start** (new `_log_d_init_settings`,
called from `Daemon.start()` at its top, before the RPC connect).
Reads `<df_dir>/data/init/d_init.txt` and journals one
`d_init_settings` event plus one stdout line:
`AUTOSAVE=<v> AUTOBACKUP=<v> (<path>)`, with a `WARNING: AUTOBACKUP is
not YES, so quicksave writes no dated backup` suffix when AUTOBACKUP
is anything other than YES. A missing/unreadable file, or one with
neither setting, logs nothing. Note: the hook is in `start()`, not
`__init__` — `scripts/dfh.py` constructs the Daemon and immediately
starts it, so the event still lands in the first minute of every
daemon log. It was first placed in `__init__` and moved by the
coordinator at merge time: construction must stay journal-clean
(existing tests assert a freshly constructed Daemon has an empty
journal), and the merged-tree suite caught the regression (2 failures:
test_warm_areas_already_warm_is_noop, test_start_check_no_client_is_noop).
The method itself stays directly offline-testable; the hook in start()
is wiring.

## How to merge

Fast-forward / cherry-pick `track/vg36b-dialog-focus` onto main. Only
`daemon.py` and `tests/test_daemon.py` are touched; no other track owns
daemon.py in this round. No conflicts expected with other tracks unless
they also touch `_quicksave_if_due` or the `_planner_tick` dialog block.

## Offline evidence

- Exact AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py'
  -k "not TestBriefingsLive and not TestCatalogLive and not
  TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not
  TestWikiLive"`
- Result: **3163 passed, 2 skipped, 13 deselected, 560 subtests passed
  in 146.99s** (2026-11-30).
- Ruff: `ruff check src/dfagent_harness/daemon.py tests/test_daemon.py`
  — **all checks passed** (ruff 0.17.6).
- New tests (9, all in `tests/test_daemon.py`):
  - `TestQuicksaveVerification` (3): no-backup + no-sav-advance logs
    the loud `QUICKSAVE FAILED` daemon_error; sav-advanced without a
    backup logs the softer dated-backups-off warning (and not the loud
    one); a new backup is silent. A `_FastClock` fake `time` module
    makes the 90 s poll loop finish in milliseconds offline.
  - `TestDInitSettingsLogging` (4): AUTOBACKUP:NO logs one
    `d_init_settings` event with WARNING; AUTOBACKUP:YES logs one
    without WARNING; missing file logs nothing; a file with neither
    setting logs nothing.
  - `TestDialogAdvanceFailureLogging` (2): a simulated
    `dialogs.advance` ConnectionError produces the print line AND the
    `dialog_advance_failed` journal event with the probed focus value,
    planner never runs, loop not stopped; and no event fires when the
    tick skips before advance is reached (failed focus probe).

## Pre-push self-review (logged per standing rule)

Re-read the full diff as a critic, 2026-11-30. Findings: none.
Checked: `focus` is bound in the VG-36b except block (assigned in the
probe try directly above, which returns on failure); `re` was already
imported at module top; the quicksave poll-loop break semantics are
identical to before (either signal breaks); the new `elif` branch only
adds logging; `_log_d_init_settings` degrades silently on a missing
file so test daemons with fake df_dirs stay quiet; no duplicated
blocks; no stale comments/docs (the old "dialog advance failed:" and
"may not have processed" strings survive only as historical log
excerpts in `docs/integrations/INTEGRATION-LP23-diagnosis.md`, which
are records, not code). No new public endpoint, so no endpoint test
is owed. Malformed-input coverage: d_init garbage/comment-only content
is tested.

## LIVE PROOF STILL OWED (coordinator — do not claim proven)

This track is offline-only; none of the following was run live.

1. **Daemon runs a tick with the new code, no regression.** Start the
   daemon on the real fort, let at least one planner tick complete,
   confirm the normal tick lines and that a scheduled quicksave still
   lands a dated backup with no new error.
2. **`d_init_settings` appears in the real daemon log.** After a daemon
   start, `journal.db` should hold one `d_init_settings` event reading
   `AUTOSAVE=NONE AUTOBACKUP=YES` (H1's fixed config on Mikey's
   machine), and the daemon stdout should carry the matching
   `dfh daemon: d_init ...` line.
3. **A future dialog-advance failure names the focus.** The next time
   `dialogs.advance` raises mid-tick, the daemon log must show
   `dialog advance failed (focus '<value>')` and a
   `dialog_advance_failed` journal event — this cannot be proven
   offline and must not be claimed until a real failure (or a live
   fault-injection) produces it.
4. **A quicksave with no dated backup logs loud.** Only provable live
   by a real save that produces no backup (e.g. a deliberate
   AUTOBACKUP:NO window, which must NOT be left in place on Mikey's
   machine) — otherwise it stays covered by the offline tests alone.

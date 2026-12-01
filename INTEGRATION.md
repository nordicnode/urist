# INTEGRATION.md — diary_enabled kill-switch (track/diary-disable)

## What this is

A temporary, reversible kill-switch for the live-loop diary writing
(Mikey, 2026-11-30 ~18:45 PT). While `diary_enabled` is `false` in
the daemon config, the loop writes nothing to the diary: no feed
build, no model call, no gap marker, no `diary_error` rows from the
diary path. `diary.md` stays exactly as-is — nothing is deleted, and
the read paths (diary.html serving, `rebuild_diary.py`) are untouched.
Re-enable later is flipping the flag back to `true` (or removing it)
and restarting the daemon.

## The change

Follows the `dialog_advance` pattern (VG-36d) exactly.

- `src/dfagent_harness/daemon.py`, `DaemonConfig` (right after
  `dialog_advance: bool = True`): new field
  `diary_enabled: bool = True` with a comment in the
  `dialog_advance` style. Set in config.json as
  `{"diary_enabled": false}`; no CLI change required because
  `from_dict` passes known dataclass fields through
  automatically. Default `True` preserves current behaviour.
- `src/dfagent_harness/daemon.py`, `_record_snapshot`: the flag
  is added to the diary block's `if` condition
  (`if self.config.diary_enabled and days and ...`).

### Choice: condition vs early guard

The flag went into the `if` condition, not a separate early guard.
The diary block is a single `if` statement whose body is the whole
diary write (imports included — `build_diary_feed`,
`write_ai_entry`, `write_gap_marker`, `FreeInferenceClient` are all
imported *inside* the block), so the condition *is* the whole-block
guard: with the flag off, none of that code is even imported, let
alone called. A separate early guard would have added a second
branch to keep in sync with the condition for no extra safety.

The snapshot/history/events wiring (P1, just above the diary block)
is untouched, as are the diary read paths and `diary.md` itself.

## Scope note (deliberate, not an oversight)

`POST /v1/control/diary` (`src/dfagent_harness/server/routes_journal.py`)
is a separate, manual write path: the M1 driver calls it at run end
(the planner loop is paused during M1 runs, so the day-boundary
trigger never fires there). This track does **not** guard it — it is
human/driver-initiated, not loop-driven, and the brief scopes the
change to `_record_snapshot`. Consequence while the flag is off: the
autonomous loop writes nothing, but an explicit POST to
`/v1/control/diary` (e.g. from an M1 driver run) would still write an
entry. If that is unwanted, the coordinator should either guard the
route too or simply not run M1 drivers while the flag is off.
`scripts/rebuild_diary.py` (manual rebuild) is likewise untouched.

## Tests

New class `TestDiaryEnabledKillSwitch` in `tests/test_daemon.py`
(4 tests, modeled on the LP-8 `_drive` helper and the
`TestDialogAdvanceKillSwitch` round-trip test):

- `test_config_round_trip` — `from_dict({"diary_enabled": False})`
  yields `False`, default is `True`, `to_dict` carries the flag,
  `save_config`/`load_config` round-trips it, unknown fields are
  still ignored.
- `test_flag_off_skips_whole_diary_block` — steady state (one new
  day sampled, so a write is due): every diary touch
  (`build_diary_feed`, `feed_is_writable`, `merge_driver_record`,
  `write_ai_entry`, `write_gap_marker`, `feed_gap_detail`,
  `FreeInferenceClient`) is a tripwire mock that raises if called;
  asserts none is called, no `diary_error` rows, no `diary.md`
  created, and the rest of the tick still runs (the `snapshot`
  journal event is present).
- `test_flag_off_skips_catch_up_days_too` — a catch-up crossing
  several day boundaries skips every ended day, same assertions.
- `test_flag_on_writes_as_before` — flag on (explicit `True`):
  a writable day still writes (`write_ai_entry` called once,
  `FreeInferenceClient` constructed once).

## Offline proof (this track, in the worktree)

- New tests: 4 passed
  (`pytest tests/test_daemon.py -q -k TestDiaryEnabledKillSwitch`).
- Full offline suite, exact AGENTS.md invocation:
  `~/workspace/df-agent-harness/.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`
  — **3347 passed, 2 skipped, 13 deselected, 686 subtests passed
  in 154.54s** (exit 0).
- Ruff on both touched files: all checks passed (ruff 0.17.6).

## Malformed-input table

None. No function in this change parses untrusted input: the flag is
a boolean dataclass field passed through `from_dict` (which only
accepts known fields), and the guard is a boolean check on an
existing condition. No new parsing, no new endpoint, no new input
surface.

## Live-proof bar (for the coordinator — NOT done by this track)

After deploy with `diary_enabled=false` in the live config.json:

1. The loop runs across ≥2 in-game day boundaries.
2. No new `diary.md` entries appear.
3. No diary LLM calls: no new `diary_error` / diary-write journal
   rows, and no FreeInference calls attributable to the diary.

Re-enable: flip the flag back to `true` (or remove it from
config.json) and restart the daemon. No code change, no diary
rebuild needed — the next day boundary writes as before. Note: days
that ended while the flag was off get no entries and no gap markers
(the gap-marker write is inside the skipped block), so the diary
will simply have a date gap for the disabled period; that is the
intended behaviour of a pause, not data loss.

## Knock-ons (while writing is off)

- The stocks live-proof watch is moot while writing is off (its
  evidence is diary entries).
- VG-39 diary narrative quality is paused — there is nothing new
  to judge until writing resumes.
- LP-18 is moot while writing is off.

## Pre-push self-review gate (author)

- Re-read the full diff as a critic: the change is two hunks in
  `daemon.py` (one field + comment, one condition term) plus tests.
  No untrusted-input parsing added; no error-path changes (the
  skipped block's try/except is untouched and simply never entered);
  no duplicated blocks; no stale comments or docs; no new public
  endpoint. No issues found.

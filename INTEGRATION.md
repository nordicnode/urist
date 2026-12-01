# INTEGRATION.md — VG-36e: failure-path save-dir mtime falls back to the last-known save dir, never bare "region2"

## What changed

`src/dfagent_harness/daemon.py` — the VG-36c save-dir resolver only:

- `Daemon.__init__`: new state `self._vg36c_save_dir: Optional[str] = None`
  — the last-known live save dir (e.g. `"region2-00125-04-12"`), set
  whenever a live `cur_savegame.save_dir` read succeeds.
- `_vg36c_resolve_save_dir()` now returns `Optional[str]` instead of
  `str`:
  - DF alive: the live dir, as before, and it refreshes the last-known
    dir (a reload can still move the fort to another region mid-run).
  - DF dead: the last-known dir from when DF was alive.
  - DF dead and no dir was ever read: `None` — never the bare
    `"region2"`.
  - The Lua-output parse is also hardened: `(out or "").strip().split()`
    with `tokens[-1] if tokens else ""`, so a whitespace-only reply no
    longer raises `IndexError` into the fallback path (it fell through
    to the same answer before, via the except; now it is explicit).
- `_vg36c_snapshot_save_dir()`: a `None` dir returns
  `(None, frozenset())` — absent, not a stat of some other save.

No other callers: `_vg36c_resolve_save_dir` is only called by
`_vg36c_snapshot_save_dir`, which is the single source for the
failure-row mtimes (`dialog_advance_failed` in `_planner_tick`,
`fort_ended` in `_handle_fort_ended`) and the VG-36c trace/baseline.

## Why

Crash-6 journal row 8848 carried `world.sav mtime=1795807341.0744312`,
verified to be the mtime of the STALE `data/save/region2/world.sav`
(migrated from the VM, mtimes preserved by rsync), NOT the pinned
`region2-00125-04-12/world.sav` (absent/destroyed at the time). The
same stale mtime reappeared in fall-19's `fort_ended` row 10354 and
fall-20's `fort_ended` row 11123.

Cause: the failure-path resolver called `run_lua` to read the current
save dir; when DF is dead `run_lua` raises and the fallback returned
bare `"region2"`. On a migrated install that resolves to the stale
save; on a fresh install it resolves to nothing. Either way the
failure-row mtime described the wrong save (or a phantom one).

Deliberately NOT changed: the separate inline resolver in
`_quicksave_if_due` still falls back to `"region2"`. That is a save
attempt, not a failure-row mtime: against a dead game it fails fast
and journals no mtime, so it cannot leak a stale mtime into a journal
row. Changing it is out of scope for VG-36e.

## Tests

New class `TestVG36eSaveDirFallback` in `tests/test_daemon.py`
(9 tests, 13 malformed-input subtests). The fake df dir holds BOTH
saves: stale `region2/world.sav` at the exact crash-6 mtime
(1795807341.0744312) and pinned `region2-00125-04-12/world.sav` at a
different mtime, so every test distinguishes them by value, not by
path:

- DF alive → live dir: snapshot stats the pinned save, never the
  stale one; the live read refreshes `_vg36c_save_dir`.
- DF dead with a baseline → baseline dir: snapshot keeps reporting
  the pinned mtime, and the trace journals no spurious
  `save_dir_changed`.
- DF dead with a baseline, pinned save gone → absent: snapshot
  `(None, …)`, trace journals the move to absent honestly.
- DF dead with no baseline → absent/None: resolver returns `None`
  and the snapshot is `(None, frozenset())` even though the stale
  `region2/world.sav` sits on disk; the start-time baseline journals
  `mtime absent`.
- Malformed-input table (repo rule, AGENTS.md) for the resolver,
  which parses untrusted Lua output: empty, whitespace-only, `None`,
  non-region, wrong-case, extra tokens, multi-line — every shape
  degrades to the last-known dir (or `None`), never raises, never
  guesses a dir the game did not name.
- RPC failure → last-known dir; with none known → `None`, and a
  `None` client degrades the same way.
- Failure-row end to end (crash-6 row 8848 shape): baseline while DF
  is alive, DF dies, the advance fails — the `dialog_advance_failed`
  row carries the pinned mtime and `flag=unknown`, never the stale
  mtime. Same failure with no baseline → `world.sav mtime=absent`
  despite the stale save on disk.
- `fort_ended` end to end (fall-19/20 shape): DF dead at
  `fort_ended` time, pinned save on disk — the row carries
  `world.sav=present (mtime <pinned>)`, never the stale mtime.

`_FlagClient` gained a `save_dir` parameter (default `"region2"`,
existing tests unaffected) so the save-dir probe answer is
configurable per test, including raw malformed strings and `None`.

## Proof-bar status (offline)

Met offline. A failure-path sample taken while DF is dead reports the
pinned save's mtime (or absent if the pinned save is gone), never the
stale region2 mtime — covered by the `dialog_advance_failed` and
`fort_ended` end-to-end tests above, plus the resolver/snapshot unit
tests for each of the three cases (alive / dead-with-baseline /
dead-without-baseline).

Live proof is the coordinator's job after merge, not this track's:
a real crash/fall with DF dead must show the failure row carrying the
pinned save's mtime (or absent), and the stale `1795807341.0744312`
must never reappear.

## Verification

- Offline suite, exact AGENTS.md invocation
  (`.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
  TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
  not TestTasksLive and not TestWikiLive"`):
  **3305 passed, 2 skipped, 13 deselected, 660 subtests passed**
  in ~150 s. Note: the worktree has no `.venv` of its own
  (`git worktree` does not copy it), so the main checkout's
  `.venv/bin/python` was used; tests resolve `src/` relative to the
  test file, so they ran against this worktree's code.
- `ruff check`: **All checks passed!** (`ruff.toml`: CI runs `ruff check`
  with Pyflakes rules only; the project never adopted `ruff format`,
  and `ruff format --check` fails on the base commit too across both
  files — my lines follow the surrounding file style, and no
  formatting change was made, to avoid unrelated churn.)
- Pre-push self-review gate (AGENTS.md): diff re-read as a critic —
  no issues. Checked: the resolver's only caller handles `None`;
  non-string Lua output degrades via the except path, never raises;
  no duplicated blocks; no stale comments or docs (the
  `_vg36c_baseline_at_start` / `_handle_fort_ended` docstrings are
  still accurate); the `_quicksave_if_due` fallback was deliberately
  left alone (see above). One behavior note: if the pinned save is
  deleted while DF is dead, the per-tick trace now journals
  `save_dir_changed` to absent and the `world_sav_absent` signal can
  fire — that is honest (the save is genuinely gone), where before
  the stale region2 mtime masked it.
- No live work done on this track: no daemon run, no live test, no
  game started, no contact with Mikey's machine. No merge/push —
  the coordinator owns that.

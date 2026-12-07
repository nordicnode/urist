# PROOF — quicksave-probe-guard

Branch `track/quicksave-probe-guard`, rebased onto `origin/main` @
`176c45a` (HANDOVER: hal-decider-worker-timeout merged). Worktree
`~/workspace/df-agent-harness-worktrees/quicksave-probe-guard`.

## 0. Verdict up front

**The probe guard fix is in `origin/main` and verified live on a VM
scratch fort with the S2 save name.** The daemon resolves
`gen2-region7-00332-01-15` from the Lua read (baseline names it with
a real mtime), a forced quicksave on that dir verifies
(`{"saved": true}`, world.sav mtime advance AND a new dated backup
under the truncated 20-char stem), and a genuinely unverified
attempt fires the loud failure (`{"saved": false}` + a
`daemon_error` naming the gen2 dir).

One honest scope note: the code fix itself (`fc3b702`, "Quicksave
probe guard: resolve the loaded save dir by existence, not by
`region*` name") was already merged into `origin/main` before this
track ran — `git merge-base --is-ancestor fc3b702 origin/main`
passes. This track re-verified that fix on current main (re-located
line numbers, both call sites, every remaining `region` probe, loud
paths, tests, suite, ruff) and produced the live scratch proof the
brief asked for. The only new commit on this branch is these proof
docs. The coordinator-owned live S2 proof (after deploy, his machine
asleep throughout) is still owed — see §6.

## 1. The bug (from the brief, confirmed on current main)

`_quicksave_if_due` and `_vg36c_resolve_save_dir` guarded the
save-dir probe with `startswith("region")`. The S2 fort's dir
`gen2-region7-00332-01-15` fails that guard, so the resolver fell
back to the stale bare `"region2"` and all 5 S2 quicksave attempts
on 2026-12-03 failed unverified. Current main locations (brief's
Dec-3 line numbers are stale):

- `_vg36c_resolve_save_dir` — `src/dfagent_harness/daemon.py:7679`
- `_quicksave_if_due` — `src/dfagent_harness/daemon.py:8138`
- `_valid_save_dir_name` — `src/dfagent_harness/daemon.py:7661`
- `_backup_stems` — `src/dfagent_harness/daemon.py:205`
  (20-char truncation, same rule as `reload_fort` / `fort_watch`)

The fix (fc3b702, intact on main): a Lua-read name is accepted when
it names a real dir under the save root — existence, not a name
whitelist. Garbage / empty / missing-dir / traversal reads fall back
to the last-known dir, never a raise; an unknown dir is a loud
failure, never a guessed `"region2"` (VG-36e). Backup matching
(snapshot, quicksave poll, VG-44 tripwire, expected-backup name)
uses the stem rule, so S2's backups under
`gen2-region7-00332-0` match.

## 2. Grep: no remaining `region` probe in the daemon

`git grep 'startswith("region")' origin/main -- 'src/*' 'scripts/*'`:

- `src/dfagent_harness/daemon.py:7686,8161` — comments describing
  the old guard, not code.
- `scripts/generate_scenario.py:205` — scenario-generation cleanup:
  only clears a save dir that starts with `region` OR holds a world
  file. Not a daemon probe, not in the brief's scope (`"any other
  startswith("region") probe in the daemon"`); a gen2 dir is still
  caught by its `_is_world_dir` arm. Left alone.

Both daemon call sites use the shared resolver
(`_vg36c_resolve_save_dir` at 7736 in the snapshot path and 8168 in
`_quicksave_if_due`); the stop-time path shares `_quicksave_if_due`,
so it benefits as a consequence, per the brief.

## 3. Loud failure paths (code, on current main)

- Save dir unknown: `daemon_error` "QUICKSAVE FAILED: save dir
  unknown — the Lua probe failed and no save dir was ever read…"
  (daemon.py:8172).
- Poll expired, save still writing: `daemon_error` "QUICKSAVE
  INCOMPLETE: no new `<dir>` backup appeared and world.sav did not
  advance within the poll, but the save was still writing…"
  (:8560).
- Poll expired, save never started: `daemon_error` "QUICKSAVE
  FAILED: the save never started (`_quicksave_never_started_cause`)
  — no new `<dir>` backup appeared and world.sav did not advance…"
  with the AUTOBACKUP hint (:8571).
- Save landed but no dated backup: `daemon_error` "quicksave
  finished but no new `<dir>` backup appeared (world.sav advanced)
  — dated backups are off; check AUTOBACKUP in data/init/d_init.txt"
  (:8583).
- VG-44 tripwire: `daemon_error` "QUICKSAVE OVERWROTE existing dated
  backup(s)…" (:8541).
- Every attempt publishes a bus event `{"saved": bool}` (type
  `save`, source `daemon`).
- H8 bonus (in main): daemon start logs the d_init read —
  `dfh daemon: d_init AUTOSAVE=NONE AUTOBACKUP=YES (…/data/init/d_init.txt)`.

## 4. Tests + suite + ruff (rebased tree, worktree)

- `TestQuicksaveGen2SaveDir` — `tests/test_daemon.py:6853`
  (stems, truncated expected name, snapshot, silent verified save,
  soft warning, loud failure, same-date skip, tripwire, unknown-dir
  loud failure); resolver malformed-input table extended (gen2
  accept, missing-dir, traversal, separator, file-not-dir).
- Offline suite, exact AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py'
  -k "not TestBriefingsLive and not TestCatalogLive and not
  TestDiagnoseLive and not TestSitesLive and not TestTasksLive and
  not TestWikiLive"` — **7436 passed, 2 skipped, 13 deselected,
  1652 subtests passed, 1 failed** (433.69 s).
- The 1 failure is environmental, not a regression:
  `tests/test_teardown_scratch.py::TestEndToEnd::test_teardown_stops_all_three`.
  The test builds its own fixture stack on hardcoded ports (HTTP
  8798, DF RPC 5013) and its post-teardown check fails when a
  foreign process holds one. In the full run it failed on "df RPC
  port 5013 still listening" — my own scratch stack was up on 5013
  at the time. Re-run after my teardown, it failed on "http port
  8798 still listening" — `ss` shows 8798 held by pid 39008, the
  `teardown-8798-free-port` track's live scratch daemon, which is
  not mine to kill. In both runs the test's own three PIDs were all
  stopped by its teardown (daemon SIGTERM exited gracefully, DF
  SIGKILLed, Xvfb SIGTERM exited); only the port check trips on the
  foreign listener.
- Ruff: `.venv/bin/python -m ruff check src scripts tests` —
  **clean**. (`ruff format --check` would reformat daemon.py and
  test_daemon.py, but CI (`lint.yml`) runs `ruff check` only, and
  the format drift is pre-existing on main — not touched.)

## 5. Live proof on a VM scratch fort

Scratch stack (recorded in
`~/workspace/df-agent-harness/scratch/quicksave-probe-guard/stack.json`,
starter `…/scratch/quicksave-probe-guard/start_scratch.py` —
adapted from the proven insane-dwarf-labor pattern):

- Display `:113`, DF RPC `5013`, daemon HTTP `8799`, state dir
  `…/scratch/quicksave-probe-guard/state`, DF tree
  `…/scratch/quicksave-probe-guard/df` (copy of
  `scratch/m2-embark/df`, saves excluded).
- Loaded save: `gen2-region7-00332-01-15` — a copy of the real S2
  base from the main install's save root (never the live tree).
  Loaded paused, 24 citizens, in-game date 334-07-15, GUARD 1 OK.
- PIDs over the run: Xvfb 33301; DF 33321, then 40704 after the
  restart; daemon 35638 → 38802 → 42054. Mikey's machine asleep
  throughout; nothing live touched, no deploy.

### 5a. Probe resolves the gen2 dir

Daemon journal (`state/journal.db`, `daemon_events`), row 3:

```
save_dir_baseline | save dir baseline: world.sav mtime 1796365531.4216902; backups: gen2-region7-00332-01-15
```

`state/fort-identity.json`: `{"fort": "gen2-region7-00332-01-15"}`.
No `region2` anywhere in the baseline — the stale default is gone.

### 5b. Verified save #1 — stop-time quicksave

First daemon stop (2026-12-07 08:25:46 UTC): bus event evt-54
(`state/events.jsonl`):

```json
{"seq": 54, "id": "evt-54", "type": "save", "severity": "info", "source": "daemon", "data": {"saved": true}}
```

- `world.sav` mtime 1796365531 → 1796631944.
- New dated backup `gen2-region7-00332-0-00334-07-15` landed —
  the truncated 20-char stem (`gen2-region7-00332-0`), not the full
  dir name. Both success signals fired.

### 5c. Verified save #2 — forced quicksave via the endpoint

`POST /v1/control/quicksave` (async ack, `accepted: true`, `state:
running`), with a deliberately short poll config
(`quicksave_poll_seconds=5`, extension `0`, grace `1`) to stress
the verification path. Started 08:27:23 UTC, finished 08:28:35
UTC (72.2 s — the unpause verification read times out per the
documented path while the save serializes; the grace re-list caught
the landing). Bus event evt-57: `{"saved": true}`.

- `world.sav` mtime → 1796632113.
- Backup `gen2-region7-00332-0-00334-07-15` landed again (the
  first one had been removed beforehand so the VG-44 same-date
  skip would not fire).

### 5d. Loud failure on a genuinely unverified attempt

Fresh stack (DF relaunched, gen2 save restored from source,
same short-poll config). `POST /v1/control/quicksave` accepted
08:32:57 UTC; DF SIGKILLed 2 s later (cwd verified as the scratch
tree first — the save was mid-serialization when the game died).
Worker finished 13.3 s after start. Bus event evt-60:

```json
{"seq": 60, "id": "evt-60", "type": "save", "severity": "info", "source": "daemon", "data": {"saved": false}}
```

Journal rows 93–94 (`daemon_events`):

```
93 | daemon_error | shutdown re-pause failed after retry: could not connect to DFHack RPC at 127.0.0.1:5013: [Errno 111] Connection refused — the game may be left running; the supervisor pause_guard is the backstop
94 | daemon_error | QUICKSAVE INCOMPLETE: no new gen2-region7-00332-01-15 backup appeared and world.sav did not advance within the poll, but the save was still writing (data/save/current/world.sav was active) when the poll expired — the backup may land after shutdown; verify the dated backup before assuming the save is lost
```

- `world.sav` mtime unchanged (1796365531), no new backup — the
  save genuinely never landed, and the verdict names the gen2 dir.
  (INCOMPLETE, not FAILED, is the correct diagnosis here: the
  staging file showed the save was in flight when the game died.)

### 5e. One limit found (not a fix-scope gap)

The unknown-save-dir loud path cannot be reached live by killing
the game: the daemon refuses to start against a dead DF
(`dfh: daemon failed to start: could not connect to DFHack RPC at
127.0.0.1:5013: [Errno 111] Connection refused`, even with
`scratch_daemon.py start --no-rpc-check`). That path is covered by
the unit tests (unknown-dir loud failure in
`TestQuicksaveGen2SaveDir`) instead. No code change made for this —
it is daemon-start behaviour, not the probe guard.

## 6. Teardown verification

```
teardown_scratch: daemon pid 42054: SIGTERM, exited gracefully
teardown_scratch: df pid 40704: already gone
teardown_scratch: xvfb pid 33301: SIGTERM, exited
teardown_scratch: stack 'quicksave-probe-guard' is DOWN (all pids gone, ports free)
TEARDOWN_RC=0
teardown_scratch: check: stack 'quicksave-probe-guard' is DOWN
CHECK_RC=0
```

Scratch files (DF tree, save copies, state dir, `stack.json`,
`start_scratch.py`) left in place under
`~/workspace/df-agent-harness/scratch/quicksave-probe-guard/` —
teardown stops processes only, never deletes files. No scratch
process remains.

## 7. Still owed (coordinator, after deploy)

- Live S2 proof (brief §"Live proof"): after merge + deploy, the
  next quicksave attempt on the live S2 daemon must emit
  `{"saved": true}` (or a verified success in the journal) instead
  of `QUICKSAVE FAILED`, the `save_dir_baseline` rows must name
  the gen2 dir instead of "world.sav mtime absent; backups: none",
  and the tick carrying a successful save must be re-measured —
  its stall is the number H2's 1800 s step needs. If an attempt
  still fails, the loud `daemon_error` must name the reason.
- H2's 1800 s step itself and H9 pruning are out of scope for this
  track (1800 s is already the configured interval on main;
  the step decision belongs to the H2 track).

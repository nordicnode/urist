# INTEGRATION — H3: pre-flight save check + stop the blind relaunch churn

Track: `track/h3-preflight`, from HEAD `9246fdc`.
Worktree: `~/workspace/df-agent-harness-worktrees/h3-preflight`
Source: reliability-hardening design, section H3
(`~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/reliability-hardening-design.md`).

## Problem

On 2026-11-30 DF died twice and destroyed `world.sav` both times.
`run_df` relaunched DF 22 times in 10 minutes, every reload failing
`load-save: Can't find save: region2-00125-04-12`, until df-main hit
start-limit-hit. The relaunch churn burned the restart burst on a
save that did not exist.

## What changed

### `scripts/reload_fort.py` (+37 lines)

- `EXIT_MISSING_SAVE = 2` (new constant). Exit-code audit first, as
  the design requires: no other reload path uses 2 — GUARD 2 is 3,
  GUARD 1 is 4; `reload_scratch.py` uses 1 and 4; `run_df.py`'s own
  exits are 0/1. Exit 2 is reserved for exactly the missing-save case.
- `exact_save_ok(region)` (new): True when the named save folder has
  a non-empty `world.sav`. Reuses `list_saves()`'s existence test (a
  folder only appears there when `world.sav` is a file) and adds the
  non-zero size test on top, because `list_saves()` records size but
  does not filter on it. A zero-byte `world.sav` is a destroyed save,
  not a loadable one.
- `main()`: after `resolve_save()`, when `--exact` is used and the
  check fails, prints a loud line naming the save and the fact that
  no `world.sav` exists, and returns 2 — BEFORE `preserve_crash_evidence()`
  or `kill_df()`, so a missing save never kills the running fort.
  A present save reloads exactly as before; a non-exact load is
  untouched (no pre-flight).

### `scripts/supervisor/run_df.py` (+11/−2 lines)

- The reload-failure branch now returns the reload's own exit code
  instead of collapsing everything to 1:
  `return proc.returncode if proc.returncode > 0 else 1`
  (a reload killed by a signal has a negative returncode; that still
  exits 1). **This was required, not optional: `run_df` was swallowing
  the reload's exit code, so `RestartPreventExitStatus=2` on the units
  would have been dead config — the unit would have kept churning on
  exit 1.** The module docstring step 2 is updated to say so.
- No other `run_df` exit changes: no-DF-found and DF-died still exit 1,
  clean stop still exits 0.

### `systemd/urist-df-main.service` (+6 lines), `systemd/urist-df-scratch.service` (+5 lines)

- `RestartPreventExitStatus=2` in `[Service]`, with a comment citing H3
  and the 2026-11-30 churn. The scratch reload never exits 2 today;
  the directive is harmless there and keeps both DF units under the
  same rule. `systemd-analyze verify` on both units: no errors (only
  unrelated host timer warnings).

## Tests (10 new, all offline)

`tests/test_reload_fort.py` — `TestExactSavePreflight` (4):
missing folder → not ok; folder without `world.sav` → not ok;
zero-size `world.sav` → not ok; non-empty `world.sav` → ok.

`tests/test_reload_fort.py` — `TestPreflightMain` (3):
missing `--exact` save → `main()` returns 2, loud line names the save
and says "no world.sav", `kill_df` never called; present `--exact` save
→ proceeds past the pre-flight into the launch (proved by reaching
`wait_rpc`); non-exact load with no save at all → no exit 2, proceeds
as before.

`tests/test_supervisor.py` — `TestWrapperExitCodes` (2): a reload
exiting 2 → `run_df` exits 2; a reload exiting 3 (GUARD 2) → exits 3.
The pre-existing `false` → exits 1 test still passes.

`tests/test_supervisor.py` — `TestDfUnitPreflightConfig` (1): both DF
unit files contain `RestartPreventExitStatus=2`.

## Offline evidence

- Full offline suite, exact AGENTS.md invocation:
  `.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and not TestTasksLive and not TestWikiLive"`
  → **3164 passed, 2 skipped, 13 deselected, 560 subtests passed in
  149.87s.**
- `.venv/bin/python -m ruff check` → **All checks passed!**
- `systemd-analyze verify` on both edited units → no errors.

## Pre-push self-review (logged, per the standing gate)

Re-read the full diff as a critic. Findings, all addressed:
- Stale docstring on the test helper `_patches` (claimed to return
  context managers; it returns paths) — fixed.
- Verified no duplicated blocks; the pre-flight reuses `list_saves()`
  rather than duplicating its existence test.
- Verified the exit-code audit: nothing else in the reload path
  (reload_fort 3/4, reload_scratch 1/4, run_df 0/1) uses 2, so
  `RestartPreventExitStatus=2` cannot swallow a genuinely transient
  exit-2 from elsewhere.
- Verified `run_df` propagation is what makes the unit directive
  effective, and that the signal-death case still exits 1.
- Verified the check runs before any kill/launch, and that non-exact
  resolution is untouched.
- No untrusted-input parsing touched; no new endpoints.
- No issues remaining.

## How to merge

Fast-forward / merge `track/h3-preflight` into the main branch from
this worktree (coordinator owns the merge and the push). No conflicts
expected beyond whatever landed on main since `9246fdc`. After merge,
the deployed units on Mikey's machine must be refreshed: the design
notes the units are deployed by hand there — re-run
`bash scripts/install-supervisor.sh` on his machine (or copy the two
unit files to `/etc/systemd/system` + `systemctl daemon-reload`) so the
live units pick up `RestartPreventExitStatus=2`. The repo template
alone does not change the running units.

## LIVE PROOF STILL OWED (not claimed — this track is offline-only)

1. Missing-save reload exits 2 and the unit fails fast: on Mikey's
   machine, point the main unit at a nonexistent `--exact` save (or
   temporarily rename the save dir), `systemctl restart
   urist-df-main.service`, and confirm: `reload_fort` logs
   `PRE-FLIGHT FAILED — save … has no world.sav`, `run_df` exits 2,
   and the unit goes `failed` immediately WITHOUT restarting
   (`systemctl status` shows 0 restarts / no start-limit churn, and
   `journalctl` shows a single attempt). Then restore the real save
   and `systemctl reset-failed` + restart.
2. Present-save reload still works end to end: a normal
   `systemctl restart urist-df-main.service` loads region2-00125-04-12
   paused with GUARD 1/2 passing, as before.
3. Confirm the deployed units on his machine carry
   `RestartPreventExitStatus=2` (`systemctl cat urist-df-main.service
   urist-df-scratch.service`).

Do NOT push until 1–3 are live-proved. A corrupt-but-present save
still launches DF and fails the old way — that is H6's problem, not
this track's.

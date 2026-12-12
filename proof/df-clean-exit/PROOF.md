# PROOF — df-clean-exit-classification

Branch: `track/df-clean-exit` from main `932b83e`. Worktree:
`~/workspace/df-agent-harness-worktrees/df-clean-exit`.
Diagnosis: `~/workspace/df-agent-harness-worktrees/df-exit-diagnosis-PROOF.md`
(fort falls Withered → DF exits cleanly → run_df exit 1 → systemd
reloads the doomed save forever, bypassing fort_watch).

## Fix

- `scripts/supervisor/run_df.py`: `classify_df_death(stderr_tail,
  dfhack_tail)` — shell signal notice (line-anchored Killed→9,
  Aborted→6, Segmentation fault→11, Bus error→7) wins; else
  `onMapUnload` in stderr tail → `clean_exit`, signal 0; else
  `unknown`, signal None. Malformed tails (None/bytes/non-str)
  never raise.
- Watch loop snapshots log byte offsets at watch start
  (`snapshot_log_offsets`) so a previous launch's notice in the
  append-mode `logs/dfhack.log` never classifies this death;
  dfhack tail window is 12 lines (preserved 2026-12-12 logs are
  25–49 lines with the stale `Killed` at line 8 — a 60-line
  window misclassified them; found and fixed during this track).
  1 s settle after pid death so the shell notice lands first.
- Clean exit → wrapper exit 4 (`EXIT_CLEAN_DF`); signal/unknown
  → exit 1 (systemd restart as before); `replaced` unchanged.
- `systemd/urist-df-main.service` + `urist-df-scratch.service`:
  `RestartPreventExitStatus=2 4`. Resurrection of a fallen fort
  is fort_watch's guarded path.
- `record_df_crash`: coredump signal first (overrides log class);
  when coredumpctl is missing/unhelpful (absent on VM), falls
  back to log-tail classification. Record gains `exit_class`,
  `signal_source` (`coredump`/`log_tail`/None), `evidence`.
  `replaced` gets no log fallback (logs belong to the new DF).

## Live proof (scratch, VM only)

Scratch stack recorded (`scratch/df-clean-exit/stack.json`):
own DF copy `scratch/df-clean-exit/df`, Xvfb :141, RPC 5019,
no daemon. Main fort untouched (stack stayed stopped; the other
DF on :137 was another track's, left alone).

1. Clean-exit leg (real fort fall): run_df loaded region5
   (245-06-25, paused, citizens=1, DF pid 284545). Sole citizen
   killed via Lua `body.blood_count=0`, unpaused → citizens 0 →
   game-over `viewscreen_textviewerst` → Enter (export-region) →
   Esc (title; `onMapUnload` already in stderr.log) → Quit.
   run_df: `died (clean_exit: stderr.log: onMapUnload, no signal
   notice); exiting 4`, `run_df exit=4`. Record:
   `exit_class=clean_exit, signal=0, signal_source=log_tail,
   coredump_error=FileNotFoundError: 'coredumpctl'`.
2. Signal leg: region5 restored, relaunched under run_df
   (pid 289960, loaded paused), SIGKILL by PID after cwd check.
   run_df: `died (signal: dfhack.log: 'Killed'); exiting 1 for
   restart`, `run_df exit=1`, record `signal=9,
   signal_source=log_tail`.
3. Preserved-log leg: classifier over the four preserved
   2026-12-12 fort-falls log pairs
   (`logs/df-crashes/{stderr,dfhack}-20261212-04{1105,2156,3120,3728}.log`
   in the main checkout) → all `clean_exit`.

Honest limits: systemd itself was not exercised (no unit
install on the live stack — coordinator deploy step); exit 4 +
`RestartPreventExitStatus=2 4` in both unit templates is
unit-tested, and the wrapper exit codes are live-proven above.
The fall was induced (blood_count=0), not organic; the
game-over/unload/exit path after the death was the game's own.

## Tests / suite / ruff

- New tests in `tests/test_supervisor.py`: classifier table
  (clean/Killed/Aborted/segfault/bus, signal-beats-onMapUnload,
  line-anchor, malformed tails), offset exclusion of stale
  notice, preserved-log shape, record fallback (clean/Killed/
  coredump-override/replaced), exit-code helper, both units
  `RestartPreventExitStatus=2 4`. File: 41 passed.
- Offline suite (exact AGENTS.md invocation): **8126 passed,
  8 failed, 2 skipped, 13 deselected, 1843 subtests** (353 s).
  All 8 failures are `test_install_supervisor.py`
  TestInstallSupervisorStep2 — proven pre-existing
  worktree-environment failures: they fail identically on clean
  `932b83e` in this worktree (install preflight refuses exit 7:
  live-save pointer exists but the worktree save dir lacks the
  pointer save), pass in the main checkout (10 passed), and
  pass in this worktree once the pointer/fallback saves are
  symlinked in (10 passed). Not caused by this change.
- Ruff: clean on `scripts/supervisor/run_df.py`,
  `tests/test_supervisor.py`.

## Pre-push self-review

Re-read full diff as critic. Untrusted-input parsers
(classify_df_death, read_log_tail, classify_from_logs,
record classification) validate types and never raise —
malformed-input tests cover None/bytes/int/list/dict tails,
binary log bytes, junk offsets, missing files. Error paths:
record append failure → exit code from classification alone;
coredump signal overrides clean logs; unknown → exit 1
(restart, the safe default — only a proven clean exit stops
the reload). No duplicated blocks; stale comments updated
(module docstring step 4, crash-log comment, both unit
comments). No new endpoints. One finding fixed during review:
dfhack tail window 60 → 12 lines (stale-Killed trap above).
Known residual: standalone `record_df_crash` without offsets
can still misclassify if a stale notice sits inside the last
12 dfhack lines; the live watch path always passes
offset-scoped classification.

## Teardown

`teardown_scratch.py teardown --stack
scratch/df-clean-exit/stack.json` → exit 0, "stack
'df-clean-exit' is DOWN (all pids gone, ports free)": DF pids
284545/289960 already gone (clean exit / SIGKILL legs), Xvfb
283291 SIGTERM-exited, :141 socket gone, RPC 5019 free.
Coordinator merge gate: `teardown_scratch.py check --stack
~/workspace/df-agent-harness-worktrees/df-clean-exit/scratch/df-clean-exit/stack.json`.

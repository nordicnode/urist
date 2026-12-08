# PROOF — run-end-pause-verify

## The job

HANDOVER known gap: pre-flight pause-read timeout was fixed
15 → 120 s (merged `50baac6`), but run-end pause verification in
`m1_driver.main()`'s finally block still used 15 s and was
warn-only. Verified on current main (`093e9cb`) before fixing:
`main()` finally did `set_paused(True)` + `GET /v1/pause`
`timeout=15`, twice, swallowed every exception, printed one
conflated warning ("pause could not be verified; the game may
still be running") for both a verified-unpaused game and an
unreadable flag, and left the exit status at 0. The resume path
had the same 15 s read, single attempt. (A parked, unmerged
proposal `track/m1-pause-verify` `94cf753` raised the timeouts
and bounded the sequence but kept warn-only, conflated outcomes,
and fake-daemon-only proof; this track supersedes it with
distinct verdicts, an honest exit status, and live proof.)

## What changed

- `scripts/m1_driver.py`
  - `PAUSE_TIMEOUT_S = 120`: the one pause write/read timeout,
    used by pre-flight, resume, and run-end, so the sites cannot
    drift apart again. It outlasts a full collect holding
    `rpc_lock` (26–63 s measured 2026-12-06; 31.9–79.7 s on this
    track's mature scratch fort).
  - `PAUSE_VERIFY_BUDGET_S = 180`: whole-sequence budget across
    both attempts; each call gets only the time left, so a retry
    cannot extend the time a wedged daemon holds the exit.
  - `verify_exit_pause(daemon)` → verdict dict with three
    distinct outcomes, never conflated:
    `verified_paused` (fresh read `paused is True`; the only
    outcome that lets the exit quicksave run),
    `verified_unpaused` (last fresh read `paused is False` after
    the final re-pause attempt — the game IS still running),
    `unverifiable` (transport error / timeout / non-bool
    `paused` / budget exhausted — it MAY be running). A
    verified-unpaused read earns a re-pause retry (the driver
    owns pause state for the run); a pause write that raises
    does not skip the read, because the read is the evidence.
  - `main()` finally: prints the distinct outcome; a run that
    otherwise succeeded exits **1** when the pause is not
    verified (callers such as `eval_run` must not read a
    possibly-running fort as a clean finish); an already
    non-zero rc is preserved; the exit quicksave still runs only
    on `verified_paused`.
  - Resume (`--resume`) uses the same verification instead of
    its single 15 s read; refusal message names the verdict.
  - `DaemonClient.set_paused(paused, timeout=PAUSE_TIMEOUT_S)`.
  - Module docstring corrected: it no longer claims the driver
    "never exits with the game running".
- `tests/test_m1_driver_helpers.py` — `TestVerifyExitPause`
  (11 tests: first-attempt verify + timeout pin, re-pause retry,
  verified-unpaused, read-failure unverifiable, malformed-body
  table — `None`/`"true"`/`1`/`{}`/`None`/list — write-failure
  still reads, unpaused-then-unreadable, whole-sequence budget
  math on a fake clock, budget exhausted during write, invalid
  budget table) and `TestMainExitPauseContract` (4 tests:
  verified keeps rc 0 + quicksaves; unverifiable and
  verified-unpaused turn rc 0 into 1 and skip the quicksave;
  rc 2 preserved).
- `tests/test_m1_driver_resume.py` — `TestMainArgResolution`'s
  mock daemon now answers `{"paused": True}` like the real
  daemon (a bare MagicMock body is unverifiable and now
  correctly turns rc 0 into 1).
- `proof/run-end-pause-verify/{start_scratch,demo}.py` — the
  live legs below.

Guards not weakened: pre-flight still requires a fresh
`paused=True` read, drink/citizens/loop checks untouched; the
daemon loop is still never resumed; the exit quicksave gate is
unchanged (`rc == 0 and verified_paused`).

## Tests

- Focused: `tests/test_m1_driver_helpers.py
  tests/test_m1_driver_resume.py tests/test_m1_driver_target.py`
  — **125 passed, 25 subtests passed**.
- Full offline suite, exact AGENTS.md invocation (main-checkout
  venv, run in this worktree): **7718 passed, 2 skipped, 13 deselected,
  1730 subtests passed in 322.56 s**.
- Ruff: `ruff check scripts/m1_driver.py
  tests/test_m1_driver_helpers.py tests/test_m1_driver_resume.py
  proof/run-end-pause-verify/start_scratch.py
  proof/run-end-pause-verify/demo.py` — **all checks passed**.
- Pre-push self-review: `SELF-REVIEW.md` beside this file.

## Live proof (VM scratch :126 / RPC 5025 / HTTP 8801)

Stack: own DF copy at `scratch/run-end-pause-verify/df` (rsync
of the main DF tree minus saves, `remote-server.json` port
5025), Xvfb :126, daemon HTTP 8801, own state dirs (loop
paused, diary off, decider rule, DEFAULT intervals — the
starving configuration). Recorded at startup with
`teardown_scratch.py record`
(`scratch/run-end-pause-verify/stack.json`). Live S2
(100.73.234.47:8766, RPC 5000, :99) and Mikey's machine were
never touched. No model calls; no full M1 day.

First stack (daemon 10015, DF 9183, Xvfb 9164): clean base
`region2-00125-04-01`, 125-04-01, 7 citizens, drink 38, paused.
A fresh snapshot collect there took only 9.0 s — too short to
starve a 15 s read — so that stack was torn down (rc 0, stack
DOWN) and the fort swapped for a mature copy already on the VM
(`gen2-region7-00332-01-15`, copied into the scratch tree;
loaded 334-07-15, 24 citizens, drink 171, paused, tick 218906).
Second stack: daemon 12374, DF 11734, Xvfb 11715, state dir
`scratch/run-end-pause-verify/state-mature`. Health:
`ok: true, daemon: dfh/phase4, df_reachable: true`, DF 0.47.05
/ DFHack 0.47.05-r8.

Demo legs (`demo.py`, `SCRATCH_STATE=state-mature`; raw JSONL in
the scratch dir):

1. Collect timing: fresh snapshot collect **79.65 s** (first
   run) / **47.72 s** (second run) — the `rpc_lock` hold a
   pause read must survive. The 15 s timeout cannot.
2. BEFORE — old run-end read (`GET /v1/pause`, `timeout=15`)
   fired inside a confirmed in-flight fresh collect:
   **TimeoutError after 15.02 s**, collect 52.47 s (first run)
   and again **15.02 s** inside a 31.93 s collect (second run).
   That is the false "pause could not be verified" on a healthy,
   paused fort.
3. AFTER — game unpaused (fresh read `paused: false`), fresh
   collect confirmed in flight, `verify_exit_pause`:
   **verified_paused, attempt 1, took 47.16 s** inside a
   49.16 s collect; independent fresh read afterwards
   `paused: true`. The write waited out the collect instead of
   starving.
4. UNVERIFIABLE is distinct: `verify_exit_pause` against a dead
   port returned `unverifiable` (attempts 2, `paused: null`,
   connection-refused detail) — not `verified_unpaused`.
   `verified_unpaused` itself is pinned offline (a live
   not-sticking pause flag cannot be forced through the real
   daemon; the re-pause retry is proven live by leg 3's
   unpaused → paused recovery).
5. CLI end-to-end: `m1_driver.py --noop --max-ticks 1
   --daemon-url http://127.0.0.1:8801 --state-dir
   scratch/run-end-pause-verify/state-mature` — pre-flight OK
   (drink 171, citizens 24), run_end max_ticks, then
   `m1: exit — game verified PAUSED (attempt 1)`, exit
   quicksave verdict ok (dated backup
   `gen2-region7-00332-0-00334-07-15`, 45.1 s), **CLI rc 0**.

## Teardown verification

`teardown_scratch.py teardown --stack
scratch/run-end-pause-verify/stack.json` → rc 0: daemon 12374
SIGTERM exited gracefully, DF 11734 SIGKILLed, Xvfb 11715
SIGTERM exited, "stack 'run-end-pause-verify' is DOWN (all pids
gone, ports free)". `check` → rc 0, all three pids down.
Independently: ports 8801/5025 free, `/tmp/.X11-unix/X126`
gone, `ps -p 12374,11734,11715` empty. Stack file kept at
`scratch/run-end-pause-verify/stack.json` (gitignored scratch)
for the coordinator merge gate.

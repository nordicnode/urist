# PROOF.md — m1-driver-action-timeout

Branch `track/m1-driver-action-timeout`, base `origin/main` @
`d67d48c`. Worktree `/home/mikey/urist-worktrees/m1-driver-action-timeout`
(Mikey's machine). Scratch only; the live daemon / live fort S2
were never touched. All times UTC (PT = UTC−8).

## 1. The mechanism (pinned, live)

The 120 s fires on the driver's action POST path:

- `scripts/m1_driver.py`, `DaemonClient._req(..., timeout: int =
  120)`; `post()` called `_req` with the default, so
  `do_action` and `run_task` inherit 120 s. `snapshot()`
  already uses 180 s.
- The daemon side is fixed (merged `d67d48c`): a clothier build
  completes in ~180 s wall (13,767 ticks; `verify_fix.py`
  measured 178.8 s) with a 600 s wall backstop
  (`actions.DEFAULT_BUILD_WALL_BACKSTOP_S`). The driver gives
  up at 120 s while the daemon is still building.
- The live loop is in-process (no HTTP) and unaffected; only
  the driver path is affected.

## 2. The fix

`scripts/m1_driver.py` only (route (a) from the brief):

- `ACTION_POST_TIMEOUT_S = 660`: the daemon's longest
  legitimate action response is the 600 s build backstop
  (every other builder/task wait is <= 120 s), plus 60 s
  (10%) margin for the response to come back.
- `post()` takes a `timeout` parameter (default still 120);
  `do_action` and `run_task` pass 660.
- `set_paused` keeps 120 s explicitly (a control action; the
  run's exit path must not hang 660 s on a wedged daemon).
  Control POSTs (daemon pause/resume, quicksave) keep 120 s.
- A timeout that still fires ends the tick, never the run.

## 3. Live proof — BEFORE vs AFTER (same pristine 337-04-08 fort)

Setup (both runs): pristine `gen2-region7-00332-0-00337-04-08`
(337-04-08, 32 citizens, drink 828, tick 109713), scratch DF
`:102` / RPC 5002, scratch daemon 8787 (this worktree's code,
loop paused), real driver, real model
`deepseek-v4.1-flash-1017` via Free Pi, `--max-ticks 300`.

### BEFORE — `before-run-4.jsonl` (original code)

Tick 1, model proposes
`[designate_dig, build_workshop, task:farm, queue_job, queue_job]`:

| Time (UTC) | Record |
|---|---|
| 09:50:58 | `action` designate_dig ok |
| 09:52:58 | `action_error` build_workshop **"timed out"** (120.1 s) |
| 09:54:32 | `stale_tick`: clock 109713 -> 123296 (+13,583 ticks); task:farm, queue_job x2 skipped |
| 09:55:08 | `run_end` day complete, `actions_taken` 1 |
| tick-2 snapshot | `Clothiers bldg_43 (built) at (101,97,65)` |

The model proposed the build at site (100,96,65) — the brief's
site (center (101,97,65)). The driver logged a timeout at
120 s; the daemon kept building and completed it. The run log
has NO `action` record for the build, `actions_taken` counts
only the dig, and no diary decision names the build — while
the game has a built clothier. The evaluation reads `action`
records, so it scores a failed action for a succeeded build.
That is the truthfulness gap, reproduced live.

### AFTER — `before-run-2.jsonl` (fixed code)

Tick 2, model proposes
`[designate_dig, build_workshop, task:farm, task:gather]`:

| Time (UTC) | Record |
|---|---|
| 09:25:50 | `action` designate_dig ok |
| 09:28:21 | `action` build_workshop **ok=true**: "clothier workshop #43 built at [98, 93, 65] (construction_stage 3)", params `{kind: clothier, pos: [97, 92, 65]}`, 150.8 s wall |
| 09:29:05 | `stale_tick`: clock 109867 -> 121710 (+11,843 ticks); task:farm, task:gather skipped |
| 09:29:41 | `run_end` day complete, `actions_taken` 2 |
| tick-3 snapshot | `Clothiers bldg_43 (built) at (98,93,65)` |

The driver waits out the build and records the true outcome:
an `action` record with ok=true, counted in `actions_taken`,
with a diary decision. 150.8 s wall is past the old 120 s
bound — the same post would have timed out under the old code.

Site note: the model chose the site both times; BEFORE it
picked (100,96,65), AFTER [97,92,65] (the third verified free
site from the same Placement list). Same fort, same kind, same
driver path — the comparison is timeout-while-completing vs
observed completion, which is what the defect is about.

## 4. Stuck control — `control-run.jsonl` + `stub_daemon.py`

A genuinely wedged daemon cannot be produced deterministically
by the real game, so the control uses the real driver binary
against a stub daemon (`stub_daemon.py`, port 8790) that
answers every read and control POST at once but NEVER answers
an action/task POST. The mock route posts `task:brew` from the
stub snapshot's suggestion:

| Time (UTC) | Record |
|---|---|
| 09:59:52 | `model_turn` mock: `task:brew`; POST /v1/tasks/brew hangs (stub request log) |
| 10:10:52 | `action_error` task:brew **"timed out"** (660.1 s) |
| 10:10:52 | `clock_advance` 3 slices, stuck false; `run_end` max_ticks |

Exit 0, game verified PAUSED, quicksave requested. The 660 s
timeout fires, the tick ends, the run ends normally — it is
not killed. The stub's request log
(`/tmp/m1dat-stub-requests.jsonl`, not committed) shows the
hang began at 09:59:52 and the advance-clock slices after it.

## 5. Invalidated attempts (recorded, not hidden)

- `before-run.jsonl` (run 1, original code): killed by the
  track agent at tick 3 — the model proposed no build in
  ticks 1–3 (stone-fixated trajectory). No defect evidence
  either way; the file stays in the proof dir as the record
  of the attempt.
- `before-run-3.jsonl` (run 3, original code): killed
  mid-tick-2 by a runtime restart that broke the driver's
  stdout — the next `_log` print raised `BrokenPipeError`
  inside the tick loop, producing a spurious `action_error`
  for a designate_dig that had succeeded. The driver died
  before the build post (the model had proposed build_workshop
  4th in tick 2). NOT used as evidence. Lesson shipped as
  `run_driver_detached.py`: all later driver runs launch
  detached (new session, stdout to a file), so a dead SSH
  session can never kill a run again. (The run-4 BEFORE and
  control runs both used it.)

## 6. Gates

- Offline suite (exact AGENTS.md invocation): **6943 passed,
  2 skipped, 13 deselected, 1519 subtests passed** in 230.6 s
  (log `/tmp/m1dat-suite.log` on Mikey's machine).
- `ruff check` on all changed files (driver, tests, proof
  scripts): clean. (`ruff format --check` flags 2 files —
  not the repo's gate; HEAD itself is not format-clean.)
- 6 new pin tests (`TestActionPostTimeout` in
  `tests/test_m1_driver_target.py`).
- Pre-push self-review: `SELF-REVIEW.md`, no open findings.

## 7. Side findings (for the coordinator, not this track)

- Free Pi intermittently serves the requested model as
  `deepseek/deepseek-v4-flash-0731`: tick-1 model calls in
  runs 2, 3 and 4 burned the full 8192 completion tokens and
  returned no text content (`model_failure`, tick ends, run
  continues). Run 2's tick 2 then served the correct
  `deepseek-v4.1-flash-1017`. Worth flagging to whoever owns
  the Free Pi route.
- The run-2 diary step timed out (`[m1 tick 3 diary]
  {"error": "timed out"}`) — a model-side flake, unrelated to
  this fix; the run still exited 0 with the game paused.
- The `pkill -TERM -f "dfh.py daemon --port 8787"` used in
  teardown matched its own launching shell (the pattern is in
  the ssh command line) and killed the session; the daemon
  was already dead by then, verified afterwards. Future
  teardowns should kill by PID from a pid file, as the stub
  teardown does.

## Files

- `proof/m1-driver-action-timeout/PROOF.md` (this file)
- `proof/m1-driver-action-timeout/start_scratch.py`,
  `start_daemon.py`, `run_driver_detached.py`,
  `stub_daemon.py` (harness scripts)
- `proof/m1-driver-action-timeout/before-run.jsonl` (run 1,
  killed, no build), `before-run-2.jsonl` (AFTER),
  `before-run-3.jsonl` (run 3, invalidated — Broken pipe),
  `before-run-4.jsonl` (BEFORE), `control-run.jsonl`
  (stuck control), plus `*.stdout.log` files.

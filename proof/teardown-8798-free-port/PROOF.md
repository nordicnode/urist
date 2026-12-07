# PROOF — teardown-8798-free-port

## 0. Verdict up front

**The teardown e2e test no longer depends on any fixed scratch port.**
Both halves are fixed — HTTP 8798 and RPC 5013 — and the whole
`tests/test_teardown_scratch.py` file is free of hardcoded scratch
ports. Full offline suite green with a foreign stack holding **both**
8798 and 5013, and green again with the stack down.

## 1. The problem (both halves)

`tests/test_teardown_scratch.py::TestEndToEnd::test_teardown_stops_all_three`
hardcoded HTTP **8798** and RPC **5013**. `check`/`teardown` verify
both recorded ports are free after the PIDs are gone, so any foreign
scratch stack holding either port made the post-teardown check report
the stack up — a false failure, with the test's own three processes
all exited. Hit twice in Phase 2:

- labor-token-guard gate: 7427 passed + 1 failure, environmental
  (hal-decider track's daemon pid 7161 held 8798 mid-suite).
- queue-wait gate: 7436 passed + 1 failure, environmental (the
  quicksave-probe-guard track's scratch DF pid 33321 held 5013).
- hal-decider-worker-timeout: two full-suite runs with its scratch
  daemon up on 8798 both failed on exactly this one test (7434
  passed, 1 failed); the green run (7435 passed) only came with
  the stack down.

## 2. The fix

`tests/test_teardown_scratch.py` only (129 insertions, 35 deletions,
no production code touched):

- **`TestEndToEnd.setUp`** binds two ephemeral ports — `bind
  127.0.0.1:0`, read back the assigned port — one for the fake
  daemon's HTTP port, one for the fake DF's RPC port. Each bound
  socket is handed to the child via `pass_fds` (fd in
  `URIST_TEST_LISTEN_FD`, reconstructed with `socket.fromfd`) and
  the parent closes its copy immediately, so the child is the only
  listener and the port frees when the child dies. No
  bind-close-rebind race. The fake daemon's cmdline carries the
  ephemeral `--port`/`--df-port`, so `verify_pid` still matches
  cmdline against the recorded stack.
- **`test_teardown_stops_all_three`** now asserts the fake daemon
  and DF are actually listening (`port_free` false on both
  ephemeral ports) before the first check — if a child ever failed
  to hold its socket, the test fails loudly here instead of
  passing vacuously.
- **The rest of the file** (scope widened by the coordinator after
  the queue-wait gate): `_stack()` allocates ephemeral ports via a
  new `_free_port()` helper instead of hardcoding 8798/5013; the
  six FakeProc daemon tests build one stack and thread its ports
  into the fake cmdline and the `verify` call; `test_round_trip`
  now uses a single stack instance (two `_stack()` calls would
  return different ports); `test_record_refuses_live_markers`
  uses ephemeral ports; the malformed-input string `"8798"` became
  `"12345"` (a type check, not a port). Remaining 8798/5013
  mentions are prose in comments/docstrings only.

## 3. Audit of other hardcoded scratch ports

- `tests/test_m1_driver_target.py`: 8780 — URL strings in
  assertions only, never bound or probed. Not the collision class.
- `tests/test_hal_decider.py`: 8799 — argparse parsing only.
  Not the collision class.
- `scripts/teardown_scratch.py` docstring: `--http-port 8798` —
  a doc example for the `record` command, not a test. Left as-is.
- E2E display `:199`: no real X server is started (the fake Xvfb
  is a copied python binary) and :199 is outside the scratch
  display range; the check only verifies the X11 socket file is
  absent. Left as-is.

## 4. Negative controls — old code fails on both halves

Old code = `origin/main` (`2fb721c`) checkout, same invocation.

- **HTTP half:** an accepting stub listener on 8798 → old
  `test_teardown_stops_all_three` fails:
  `teardown_scratch: http port 8798 STILL LISTENING`,
  `INCOMPLETE — survivors: http port 8798`, 1 failed in 0.78s.
  (First attempt with a non-accepting stub did *not* reproduce
  it: the listen backlog filled, connects timed out, and
  `port_free` treats a connect timeout as free. The reproduction
  needs an accepting listener — which is what a real daemon is.)
- **RPC half:** the real foreign scratch DF pid 33321
  (quicksave-probe-guard track) holding 5013, 8798 free → old
  test fails: `teardown_scratch: df RPC port 5013 STILL
  LISTENING`, `INCOMPLETE — survivors: df RPC port 5013`,
  1 failed in 0.94s. This reproduces the queue-wait gate failure
  exactly, with the test's own three processes all exited.
- **New code under the same conditions:** 29 passed,
  27 subtests passed — with the 8798 stub up, and with the real
  foreign DF holding 5013.

## 5. Live proof — full offline suite, both halves at once

Scratch stack (this track, VM only): Xvfb `:112`, DF copy of
`third_party/df_47_05` with `remote-server.json` port 5012,
pristine `region2-00125-04-01` restored from `saves-clean`,
daemon on 8798. Bringup: `proof/teardown-8798-free-port/bringup.py`
(adapted from the hal-decider-worker-timeout recipe).
Mikey's machine was asleep throughout; the live S2 fort/daemon
were not touched. Other tracks' stacks observed and left alone
(Xvfb :108 + DF 28843/RPC 5011; Xvfb :113 + DF 38318; foreign DF
33321 on 5013 — not mine, never signalled).

Exact invocation (AGENTS.md offline invocation; the worktree has
no `.venv`, so the main repo's venv python with
`PYTHONPATH=$PWD/src`, per the hal-decider precedent):

```
PYTHONPATH=$PWD/src ~/workspace/df-agent-harness/.venv/bin/python \
  -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not \
  TestDiagnoseLive and not TestSitesLive and not TestTasksLive \
  and not TestWikiLive"
```

### Run A — foreign holders on BOTH ports (stack up)

Stack re-raised 08:27–08:28 PT 2026-12-07 (DF copy reused):
`BRINGUP-OK display=:112 rpc=5012 daemon=8798
save=region2-00125-04-01 date=125-04-01 citizens=None drink=None
df_pid=38917 daemon_pid=39008 xvfb_pid=38903`.
Daemon healthy: `ok: true, df_reachable: true`,
DF 0.47.05 / DFHack 0.47.05-r8. Holders confirmed at suite start:

```
127.0.0.1:5013  Dwarf_Fortress pid 33321 (foreign, quicksave-probe-guard)
127.0.0.1:8798  python pid 39008 (this track's scratch daemon)
```

**7428 passed, 2 skipped, 13 deselected, 1652 subtests passed
in 293.11s (0:04:53).** `test_teardown_stops_all_three` passes
with both ports held by foreign stacks.

(An earlier stack-up run before the scope widening — daemon
30853 on 8798, 8798 half only — was also green: 7428 passed in
378.81s. Run A supersedes it by covering both halves at once.)

### Run B — stack down

**7428 passed, 2 skipped, 13 deselected, 1652 subtests passed
in 260.71s (0:04:20).** At run start 8798 and 5013 were both
free (pid 33321 was gone — its track tore it down between runs)
and this track's stack was down (see §6).

### Ruff

`ruff check src scripts tests` — **All checks passed!**
(`ruff format --check` flags the file, but it flags
`origin/main` too and CI enforces only `ruff check`; no
reformat, to avoid noise — see SELF-REVIEW.md.)

## 6. Teardown verification

Stack 1 (08:13–08:16 bringup, torn down after the first
stack-up suite run):

```
teardown_scratch: daemon pid 30853: SIGTERM, exited gracefully
teardown_scratch: df pid 30700: SIGKILLed
teardown_scratch: xvfb pid 30674: SIGTERM, exited
teardown_scratch: stack 'teardown-8798-free-port' is DOWN
  (all pids gone, ports free)
teardown rc=0; check rc=0 (all three pids down)
```

Stack 2 (08:27–08:28 bringup, torn down after Run A):

```
teardown_scratch: daemon pid 39008: SIGTERM, exited gracefully
teardown_scratch: df pid 38917: SIGKILLed
teardown_scratch: xvfb pid 38903: SIGTERM, exited
teardown_scratch: stack 'teardown-8798-free-port' is DOWN
  (all pids gone, ports free)
teardown rc=0; check rc=0 (all three pids down); 8798/5012 free
```

Stack file: `~/workspace/df-agent-harness/scratch/teardown-8798-free-port/stack.json`.
Teardown stops processes only; the DF copy, save, and state dir
were left in place (teardown never deletes files). No scratch
processes from this track remain running.

## 7. Files

- `tests/test_teardown_scratch.py` — the fix (only file changed).
- `proof/teardown-8798-free-port/bringup.py` — scratch stack
  bring-up/tear-down (adapted from the
  hal-decider-worker-timeout recipe, :112/5012/8798).
- `proof/teardown-8798-free-port/PROOF.md` — this file.
- `proof/teardown-8798-free-port/SELF-REVIEW.md` — pre-push
  self-review gate.
- `proof/teardown-8798-free-port/{xvfb,scratch-df,daemon}.log` —
  bringup logs for both stacks.

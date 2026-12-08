# PROOF — reload-rpc-port

## Status: COMPLETE — verified live on VM scratch

Base: main @ `07c526d`. Branch `track/reload-rpc-port`. Not
merged (coordinator gates). Live S2 and Mikey's machine
untouched; dig-now never used; DF 0.47.05 / DFHack 0.47.05-r8.

## Change

`scripts/reload_fort.py::wait_rpc` hardcoded RPC 5000 (audit
#11 finding 2), so a scratch reload could not use the CLI.
Now one named stack threads through the whole reload:

- `--df-port` (default 5000) → `wait_rpc(df_port=...)`, error
  message names the port.
- `--df-dir` (default `third_party/df_47_05`) → save
  resolution / `--list` / `--exact` pre-flight, crash-evidence
  source, `kill_df`, launch cwd. Without this, `--df-port`
  alone would kill/relaunch the LIVE install and wait on the
  scratch port.
- `--display` (default `:99`) → `launch_env(display)`. Same
  reason: scratch must not land on the live display.
- Missing `./dfhack` in the named dir refuses before killing
  anything (exit 5, distinct from missing-save exit 2).
  `logs/` is created if absent (a worktree has none).
  Port/display args are validated (malformed-input tests).

Defaults are exactly the old live behaviour; supervisor/eval
reload commands pass no new flags. The DF copy's
`remote-server.json` must already carry the scratch port —
reload does not rewrite DFHack config.

## Live proof — VM scratch only

Stack: Xvfb :125 (pid 66450), DF RPC 5024, daemon HTTP 8800
(pid 67953, loop paused, diary off), recorded with
`teardown_scratch.py record` at
`~/workspace/df-agent-harness/scratch/reload-rpc-port/stack.json`.
Ports/display verified free first. Driver: `bringup.py`
(`probe-results.json`). Scratch DF copy at
`~/workspace/df-agent-harness/scratch/reload-rpc-port/df`
(install copied excluding saves, `remote-server.json` port
5024, pristine `region2-00125-04-01` from saves-clean).

The real CLI, twice:

```
reload_fort.py region2-00125-04-01 --exact \
  --df-dir ~/workspace/df-agent-harness/scratch/reload-rpc-port/df \
  --display :125 --df-port 5024
```

- Reload 1 (cold): killed `[]` in the scratch dir, launched,
  `loaded: focus=dwarfmode/Default date=125-04-01 paused=True
  citizens=7 drink=38 food=32 wood=123`, GUARD 1 OK, GUARD 2
  OK, rc 0. DF pid 66474.
- Independent RPC 5024 verify: `v0.47.05 linux64
  0.47.05-r8`, focus `dwarfmode/Default`, date `125-04-01`,
  paused True, citizens 7, drink 38, tick 101323 stable over
  5 s.
- Reload 2 (kill+relaunch): killed `[66474]` — the scratch
  DF only, by cwd — relaunched as pid 66830, same loaded
  line, GUARD 1/2 OK, rc 0. RPC verify identical (date
  125-04-01, paused, tick 101323).
- Daemon on 8800 healthy: `ok=True, df_reachable=True`,
  DF 0.47.05 / DFHack 0.47.05-r8.

Default path still targets 5000 / DF_DIR / :99: unit tests
`test_wait_rpc_default_targets_5000` and
`test_main_defaults_are_the_live_stack` (live S2 never
reloaded for this).

## Offline suite + ruff

Exact AGENTS.md offline invocation, main-checkout venv from
the worktree: **7695 passed, 2 skipped, 13 deselected, 1713
subtests passed** (340.91 s). `tests/test_reload_fort.py`
alone: 39 passed, 5 subtests. Ruff clean:
`ruff check src scripts tests proof/reload-rpc-port/bringup.py`
— all checks passed.

## Teardown

`teardown_scratch.py teardown --stack
~/workspace/df-agent-harness/scratch/reload-rpc-port/stack.json`
rc=0: daemon 67953 SIGTERM exited gracefully, DF 66830
SIGKILLed, Xvfb 66450 SIGTERM exited — "stack
'reload-rpc-port' is DOWN (all pids gone, ports free)".
`teardown_scratch.py check` rc=0, DOWN (re-verified after a
runtime restart). Independent: ports 5024/8800 free,
`/tmp/.X11-unix/X125` gone, all three pids gone. Stack file
path for the merge gate:
`~/workspace/df-agent-harness/scratch/reload-rpc-port/stack.json`.

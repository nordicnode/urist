# appoint-incidentals — proof

Base: main `b9c8674`. Branch `track/appoint-incidentals`.
Scratch stack (VM only, never live S2 / Mikey's machine):
Xvfb `:126`, DF RPC 5025, daemon HTTP 8801, DF copy at
`~/workspace/df-agent-harness/scratch/appoint-incidentals/df`,
state dir `.../scratch/appoint-incidentals/state`, stack recorded
at `.../scratch/appoint-incidentals/stack.json`.
Live run: `prove_live.py`, output `prove-live.out` (EXIT=0).

## Item 1 — remote-server.json allow_remote note: REAL, docs corrected

Origin (coordinator log, appoint track): a `remote-server.json`
without `"allow_remote"` aborts DF at startup
(`Json::throwLogicError` from `asBool()`). Against that,
`docs/PROTOCOL.md` §2.2 and `docs/SETUP.md` said `allow_remote`
"defaults to false" — wrong for a present-but-incomplete file.
No code writer had the bug: every writer in `src/`/`scripts/`
already writes both keys (`scripts/generate_scenario.py`
`_set_rpc_port`, covered by `test_set_rpc_port_writes_config`).

Live, scratch DF copy on :126 / RPC 5025:

- Phase A: `remote-server.json = {"port": 5025}` → DF aborted
  (exit 134, SIGABRT) after "Starting IO thread", RPC never
  listened, port 5025 stayed free. `PHASE-A-OK`.
- Phase B: file absent + `DFHACK_PORT=5025` → "Listening on
  port 5025", RPC up. So a missing file does use the defaults;
  only a present file missing the key aborts. DF killed by
  cwd-verified PID.
- Phase C: `{"allow_remote": false, "port": 5025}` → DF up,
  pristine `region2-00125-04-01` loaded, focus
  `dwarfmode/Default`, date 125-04-01, paused=True, daemon
  healthy on 8801 (`df_reachable: True`, DF 0.47.05 /
  DFHack 0.47.05-r8).

Fix: PROTOCOL.md §2.2 and SETUP.md now state both keys are
required if the file exists, there is no per-key default, and a
missing file falls back to the defaults.

## Item 2 — ui._screenshot xwd no-op: REAL, fixed

Old `_screenshot` ran `xwd` + `convert`, ignored return codes,
and swallowed every exception: on a machine without `xwd`
(Mikey's) it silently wrote nothing. New version tries
`xwd`+`convert`, then ImageMagick `import` (present on Mikey's
machine — the appoint track used it by hand), then `scrot -o`;
each attempt must exit 0 and leave a non-empty file (a stale
file from an earlier call is unlinked first so it cannot count
as success). Total failure logs a warning naming each route and
returns `False`; success returns `True`. Still never raises
into the appoint/stockpile sequence (diagnostics only).

Live on the real scratch display :126 with the fort loaded
(phase C, `shots/`):

- normal PATH: `ok=True`, `normal-path.png` 11459 bytes, PNG magic.
- import-only PATH (no xwd — Mikey's machine shape):
  `ok=True`, `import-only.png` 10784 bytes, PNG magic.
- empty PATH: `ok=False`, no file, warning logged:
  `screenshot .../no-tools.png failed on display :126:
  xwd/convert not on PATH; import not on PATH; scrot not on PATH`.

Offline: 6 new tests in `tests/test_ui.py::TestScreenshot`
(xwd route, missing-xwd fallback, nonzero-xwd fallback, no
tools warns+False, all tools failing warns+False, exit-0-but-
no-file is failure).

## Item 3 — stale FREEINFERENCE_DEFAULT_MODEL comment: REAL, corrected

`scripts/m1_driver.py` said Mikey's FreeInference key "does not
have" glm-5.3-flash and GET /v1/models "lists only" qwen /
deepseek / bge-m3. That was true 2026-11-28 and stale since
2026-12-03, when glm joined the key (`freeinference.py` already
carried the corrected record; the live decider passes
deepseek-v4-flash explicitly). Comment rewritten to match;
the default value `qwen3.6-35b` is unchanged — no model change
was in scope.

## Suite / ruff

- Offline suite, exact AGENTS.md invocation: **7692 passed,
  2 skipped, 13 deselected, 1708 subtests passed** (315.63 s).
- Ruff on changed Python files
  (`src/dfagent_harness/ui.py`, `scripts/m1_driver.py`,
  `tests/test_ui.py`, `proof/appoint-incidentals/prove_live.py`):
  all checks passed.

## Teardown verification

`teardown_scratch.py teardown --stack
~/workspace/df-agent-harness/scratch/appoint-incidentals/stack.json`
(`teardown.out`): daemon pid 54464 SIGTERM exited gracefully,
DF pid 54409 SIGKILLed, Xvfb pid 54325 SIGTERM exited —
"stack 'appoint-incidentals' is DOWN (all pids gone, ports
free)". Independently confirmed: nothing listening on
5025/8801, `/tmp/.X11-unix/X126` gone.

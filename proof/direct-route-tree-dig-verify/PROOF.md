# PROOF — direct-route tree-dig verify

## Status: COMPLETE — verified live, no code fix needed

Base: main @ `b9c8674`. Branch
`track/direct-route-tree-dig-verify`. Not merged (coordinator
gates). Live S2 and Mikey's machine untouched; dig-now never
used; DF 0.47.05 / DFHack 0.47.05-r8.

## Question

HANDOVER owed check: GLM Tier 1/2 (`3c11731`) put the route's
`dig` action through `_dig_gate`; the planner path was covered
by the tree fix (`3b08468`, `check_dig_site` refuses tree
trunks). Owed: prove the DIRECT route also refuses a tree dig.

## Verdict

Yes — both direct routes refuse, with the named tree reason,
zero designations, no FellTree job. No gate fix required. The
only code change is a regression test pinning both routes
(`tests/test_server.py::TestDigGateRoute::
test_both_direct_routes_refuse_tree_trunk`): gate verdict
carrying the live tree reason blocks `act()` on the `dig`
alias and the registry `designate_dig` name alike.

## Live proof — VM scratch only

Stack: Xvfb :125 (pid 54031), DF RPC 5024 (pid 54053, cwd
`~/workspace/df-agent-harness/scratch/direct-route-tree-dig-verify/df`,
pristine `region2-00125-04-01` from saves-clean, paused,
tick 101323), daemon HTTP 8800 (pid 54119, loop paused, diary
off), recorded at startup with `teardown_scratch.py record`
(`~/workspace/df-agent-harness/scratch/direct-route-tree-dig-verify/stack.json`).
Ports/display verified free first. Driver: `bringup.py` +
`probe.py` (`probe.log`, `probe-results.json`, PROBE-OK):

- Trunk: live plant with `tree_info` at (5,24,125), tile class
  confirmed `"tree"` via the harness column read
  (`tile_class_at`).
- Census before: trunk designation `No`, FellTree jobs 0,
  total jobs 5, total dig designations 0, paused, tick 101323.
- `POST /v1/actions/dig` {box [5,24,125,5,24,125], mode dig}:
  200, `ok=false`, `error_kind=precondition`, reason
  "dig site refused: tile (x5, y24, z125) is a tree trunk, not
  stone — a dig designation on it never becomes a Dig job (the
  game drops it and queues a FellTree chop job instead); chop
  it for wood with designate_chop, or dig stone underground".
- `POST /v1/actions/designate_dig`, same box/mode: identical
  refusal.
- Census after both: designation still `No`, FellTree 0,
  jobs 5, total designations 0, tick unchanged 101323 —
  zero designations created, no FellTree queued.
- Control leg: underground stone wall (8,0,19) adjacent to an
  open tile, `check_dig_box` verdict "reachable, no hazard";
  `POST /v1/actions/dig` on it: 200, `ok=true`,
  "1 tiles designated Default in rect [8, 0, 19, 8, 0, 19]",
  census designation `Default`, total designations 0 → 1.
  A legal dig still passes the gate.

## Offline suite + ruff

Exact AGENTS.md offline invocation, main-checkout venv from
the worktree: **7687 passed, 2 skipped, 13
deselected, 1708 subtests passed** (324.83s). Ruff clean on changed files
(`tests/test_server.py`, proof scripts).

## Teardown

`teardown_scratch.py teardown --stack
~/workspace/df-agent-harness/scratch/direct-route-tree-dig-verify/stack.json`
rc=0: daemon 54119 SIGTERM exited gracefully, DF 54053
SIGKILLed, Xvfb 54031 SIGTERM exited — "stack
'direct-route-tree-dig-verify' is DOWN (all pids gone, ports
free)". `teardown_scratch.py check` rc=0, DOWN. Independent:
ports 5024/8800 free, `/tmp/.X11-unix/X125` gone. Stack file
path for the merge gate:
`~/workspace/df-agent-harness/scratch/direct-route-tree-dig-verify/stack.json`.

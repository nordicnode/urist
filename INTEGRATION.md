# INTEGRATION.md — postcondition verifier (R2-2)

New module: `src/dfagent_harness/postcondition.py` (+ tests in
`tests/test_postcondition.py`). Pure functions over observe-state
dicts; no DFHack/RPC calls, no clock. It was built and tested
offline only — the live proof is the coordinator's job after merge.

## What it does

`verify(action, kwargs, state_before, state_after) -> Verdict`
with `Verdict.outcome` in `"pass" | "fail" | "unverifiable"` and a
human-readable `reason` naming the expected effect and what was
observed. Covers all 15 `actions.ACTIONS` names, all 7
`daemon.TASK_DEFS` tasks (`task:brew`, `task:cook`, `task:make_bed`,
`task:make_barrel`, `task:gather`, `task:farm`, `task:stock_drink`),
plus the planner pseudo-actions `pause` (verifiable) and `log`
(unverifiable). Unknown actions return `unverifiable`, never a
silent pass. Malformed input raises `ValueError`.

## Where the daemon should call it

**Primary point: `planner.Planner.tick` (`src/dfagent_harness/planner.py`,
after the `act()` call, ~line 847).** That is where the action,
its kwargs, and the pre-action full state are all in hand:

```python
result = act(self.client, d.action, state=state,
             placement=placement, from_pos=from_pos, **d.kwargs)
# NEW: verify the claimed effect against a freshly collected state.
from .postcondition import verify as verify_postcondition
from . import observe
from .read_safety import paused_read
state_after = paused_read(self.client,
                          lambda: observe.collect(self.client))
verdict = verify_postcondition(d.action, d.kwargs, state, state_after)
```

The fresh collect must be a **paused** read (read safety §8) and
**prompt**: the checks assume `state_after` was collected right
after the action. A state collected a tick later can false-fail a
transient effect (a queued job that already completed, drink that
thirsty dwarves already drank). The reason names the numbers, so a
false failure is recognisable — but do not verify from the next
tick's state as the default path.

**Second point: `daemon.Daemon.run_task`** (after `run_task`
returns). Same call with the task name (`"task:brew"`) and the
task's kwargs; `state_before` is the state the task read at start
(`_run_single_task` already collects one). The task's own
job-completion wait already verifies completion; this is the
independent second check.

Do NOT call it from:

* `actions.act()` — `act()` is transport-only and does not hold
  the before-state; the verifier belongs to the caller.
* The `/v1/act` HTTP route — the route does not collect a
  before-state, so it would have to collect before+after itself.
  Wire `planner.tick` / `run_task` first; the route can follow
  once those prove out.
* The poller's lite state — the lite `units` section may lack the
  `labors` list, so `labor_toggle` verification needs the full
  collect.

## What to do with the result

* `pass` — nothing (optionally record it in the journal so the
  loop detector can see verified successes).
* `fail` — the action reported `ok=True` but its effect is absent.
  Log it to the journal as a failure and treat it as a failed
  action for backoff / loop-detector purposes. Do NOT silently
  ignore it: a fail means the action's own read-back lied, and
  that is exactly the bug class R2-2 exists to catch.
* `unverifiable` — log at debug level only. Do NOT treat it as a
  failure: the state cannot show that effect. Two actions are
  unverifiable by design (see below).

## Known limits (by design, not bugs)

* `set_farm_crop` — the observe state carries no farm-plot crop
  field. Unverifiable; the action's own `plant_id` read-back is
  the evidence.
* `dig_to_completion` — tile terrain is not in the observe state.
  Unverifiable; `digging.verify_dig` (column probe) is the
  authoritative check.
* `create_stockpile` — verifies existence + rect, NOT the category
  (not carried in the state). The pass reason says so.
* `designate_dig` — the designations section carries global counts
  only (no coordinates), so the check is a global `dig_total`
  delta, named as such in the reason.

## Maintenance

The module inlines small tables copied from
`actions.WORKSHOP_CATALOG` / `actions.JOB_SPECS` (the source of
truth). If those registries grow, add the new names to
`postcondition.py` and to the `ACTION_KWARGS` dict in
`tests/test_postcondition.py::TestCoverage` — that test imports
`ACTIONS` and `TASK_DEFS` and fails until every action has a
check, so a new action cannot silently go unverified.

## Live proof still needed (coordinator, after merge)

Offline green is not the R2-2 bar. After wiring, prove it live
against the real fort: run a tick that builds a workshop and brews,
confirm the verifier returns `pass` for both; then verify a build
that did not happen (e.g. a workshop kind at a site that is
occupied) and confirm `fail`. Until that live proof lands, R2-2
stays OPEN.

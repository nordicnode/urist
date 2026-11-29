# INTEGRATION.md — wiring notes for the R2 tracks

Combined wiring notes from the parallel R2 tracks. Each section
names exactly where the daemon should call the new module. The
coordinator does the wiring at merge time (and owns the live
proof). Once a section's wiring is done and live-proved, its
note is a record of how it was integrated.

---

# INTEGRATION.md — wiring the R2-1 loop detector (track branch)

This file names exactly where the daemon should call the detector.
It is a wiring note, not code: this track adds no calls into the
daemon, planner, or server. The coordinator does the wiring at merge
time (and owns the live proof).

## What the track adds

- `src/dfagent_harness/loop_detector.py` — `LoopDetector`, pure
  logic over the executed-action stream. No imports from the
  harness, no DFHack/RPC, no I/O. One instance per daemon run.
- `tests/test_loop_detector.py` — 23 offline tests.

## Where to call it

**File:** `src/dfagent_harness/planner.py`, method
`Planner.tick`, in the executed-action path — right after an action
runs and its record is built (after the `self._record(...)` call for
the `act()` branch, and after the `_run_ui` branch records a UI
action). One call per *executed* action, in tick order:

```python
verdict = self._loop_detector.observe(
    d.action, d.kwargs, d.reason,
    ok=result.ok, tick=tick, goal_key=d.goal_key)
```

Notes on the arguments:

- `d.action` / `d.kwargs` / `d.reason` / `d.goal_key` come from the
  `Decision` already in hand; `result.ok` is the `ActionResult`
  from `act()` (or the bool from `_run_ui`); `tick` is the `tick`
  local already in scope.
- Skip the call for `status == "deferred"`, `"backoff"`, and
  `"logged"` records — the detector tracks *executed* attempts
  only. A deferred/backoff decision is the planner already
  refusing to repeat; feeding it would double-count.
- The `"pause"` branch is a one-off control action, not a loop
  candidate; skip it too (or feed it — it can never repeat, since
  `pause` is not a planner rule — but skipping is cleaner).

**Construction:** `Planner.__init__` gains
`self._loop_detector = LoopDetector()` (import at the top of
`planner.py`: `from .loop_detector import LoopDetector`). The
detector is cheap (a bounded deque of 24 attempts) and has no
config; no constructor arguments are needed. A fresh daemon run
gets a fresh detector — do not persist it across restarts (a loop
is a property of the current run's action stream, not of the fort).

## What to do with a verdict

`observe()` returns `None` normally, or a dict when the latest
attempt completes a loop:

```python
{"loop": True, "kind": "repeat" | "recurring" | "cycle",
 "action": ..., "goal_key": ..., "reason": ...,
 "count": ..., "ticks": [...],
 "severity": 1,  # 1 first time; higher when the same loop recurs
 "suggestion": ...}  # human-readable, severity-aware
```

Suggested daemon behaviour (to be decided at wiring time; the
detector does not act itself):

- **Always:** `self.journal.log_event("loop_detected", ...)` with
  the kind, action, goal_key, count, and severity, so the loop is
  visible in the journal and the diary feed. Log once per key per
  episode — `observe()` returns a verdict on *every* tick while a
  loop persists, so dedupe on `(kind, goal_key)` while the loop is
  open (the detector closes an episode when a different action is
  observed; a later recurrence raises `severity`).
- **Severity 1:** log only. The suggestion says "watch the next
  tick" — do not block anything yet; one warning is cheap and a
  single repeat can be a legitimate retry.
- **Severity ≥ 2:** the loop recurred after the last warning.
  Escalate: put the `goal_key` into the planner's backoff
  (`self._last_failure[goal_key] = now`, the same mechanism a
  failed action uses) for at least one backoff interval, and call
  `detector.note_intervention(goal_key)` so the next detection
  escalates further instead of re-warning. If the loop is a
  `cycle`, the goal to block is the one whose action just fired
  (the verdict's `goal_key`).
- **Never** let a detector verdict end a tick or a run: a loop is
  a planning failure, not a game failure. The tick continues; the
  intervention is a backoff, not a halt.

## What NOT to wire

- Do not call the detector from the M1 driver: the driver has its
  own stall handling (sharper prompt at 3 idle ticks, snapshot
  suggestion as fallback at 6) for *model* stalls. The detector is
  for the *planner's* action stream in autonomous daemon mode.
- Do not feed it model replies or HTTP bodies directly: its input
  is the planner's executed `Decision`s, which are already
  validated by `decide()` and `act()`. The malformed-input tests
  cover the boundary anyway (a missing action name or
  non-JSON-serialisable kwargs raises instead of silently passing).
- Do not persist detector state in the journal or the store: the
  journal already records every decision, so a loop is
  reconstructible after the fact from `recent_decisions()` if
  needed (the detector is a live convenience, not the record).

## Live proof the coordinator still owes (R2-1's proof bar)

"Detect repeated same-action+same-reason across ticks, escalate or
change." Offline tests prove the detection logic; the live proof is:

1. A daemon run where the planner would otherwise repeat one
   action with one reason for 3+ ticks (e.g. a still-less fort
   queueing brews that never complete), with `loop_detected` in
   the journal and the run's log showing the verdict.
2. A recurrence after the first warning, showing `severity` 2 and
   the goal going into backoff (the planner skips it on the next
   tick with status `"backoff"`).
3. A clean run showing no false positive: ordinary production
   (brewing every few ticks with gaps) produces no verdict.

The detector's thresholds (repeat 3, recurring 3-in-12, cycle
period 2–3 seen twice) are named constants in `loop_detector.py`
with a rationale per constant; if live runs show false positives
(e.g. legitimate brew/gather alternation flagging as a cycle),
tune the constants there — do not special-case actions in the
daemon.

---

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

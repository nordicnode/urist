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

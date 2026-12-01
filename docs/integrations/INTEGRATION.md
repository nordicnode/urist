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

---

# INTEGRATION.md — wiring the R2-3 suspended-job diagnosis (track branch)

Track: R2-3 (suspended-job diagnosis). Module:
`src/dfagent_harness/suspended_job.py`, tests
`tests/test_suspended_job.py`. 49 offline tests, all passing;
ruff clean. No live verification yet — the coordinator does the
live proof after merging (the live game serializes).

## Where the daemon should call it

`daemon.py`, in the planner tick (`_planner_tick`), right after
the full state is collected and before `planner.tick` runs — the
diagnosis is about jobs that are stuck *before* the planner
decides, so it belongs with the other per-tick derivations
(`_derive_sites`, `_derive_dig_site`, `_derive_gather_box`).

```python
from .suspended_job import SuspendedJobDiagnoser

# Once, in Daemon.__init__ (next to self.planner / the journal):
self._suspended_jobs = SuspendedJobDiagnoser()

# Once per tick, after `state` is collected (state is the full
# paused collect, so state["jobs"]["list"] and
# state["status"]["year_tick"] are present):
workers = None  # optional: {job_id: worker_unit_id} from a
                # probe_postings.lua call, when the daemon has one
for diagnosis in self._suspended_jobs.observe(state, workers):
    self.journal.log_event("job_stuck", diagnosis["detail"],
                           tick=state["status"]["year_tick"])
    # And surface it the way the snapshot surfaces blocked jobs
    # (assembler._jobs renders the blocked list) — see the note
    # below about the assembler's dead field check.
```

The daemon should NOT act on the diagnosis by itself (no
auto-resume, no auto-cancel): the diagnosis names the cause and
the fix in plain words, and the model decides. The one exception
worth considering at merge time: a `suspended` construction with
"Could not find path" is never going to run — the planner could
skip re-queueing work at that site. That is the coordinator's
call, not this track's.

## What the daemon must pass

* `state`: the observe state dict (the same one `planner.tick`
  gets). Required keys: `status.year_tick` (int),
  `jobs` (dict with `list`). `units`, `buildings`, `stocks`
  are optional — when absent, the checks that need them are
  skipped and the skip is recorded in the diagnosis's `checks`.
* `workers` (optional): the probe_postings mapping, `{job_id:
  worker_unit_id}`. jobs.lua does not carry the worker, so
  without this the module falls back to the citizens'
  current-job fields. Either source works; the map is more
  reliable for `worker_gone` (a dead worker leaves no
  current-job record behind).

## What comes back

`observe` returns a list of diagnosis dicts for jobs whose
diagnosis is new or changed since the last call (possibly empty).
A job diagnosed on one tick is not re-reported on the next
unless its cause changes. `stuck_now()` returns every currently
stuck job with its latest diagnosis (for the snapshot, if the
coordinator wants the list rendered there).

Diagnosis shape:

```python
{"job_id": int, "job_type": str, "reaction": str | None,
 "cause": "suspended" | "worker_gone" | "workshop_missing"
          | "no_material" | "no_worker" | "not_taken" | "unknown",
 "detail": str,            # plain words, with the evidence
 "suggestion": str,        # what to do (catalog action named
                           # where one exists)
 "pending_ticks": int,      # game ticks since first seen pending
 "checks": [str, ...]}     # every check run, with its outcome
```

## Findings for the coordinator (found while building this)

1. **The assembler's blocked-jobs section can never fire.**
   `assembler.py` renders blocked jobs by reading
   `j.get("suspended") or j.get("cancelled") or j.get("blocked")`
   on the job records — but jobs.lua emits `suspend` (no "d"),
   and never emits `cancelled`, `blocked`, `reason`, or
   `cancel_reason`. The "Blocked/cancelled:" line in the snapshot
   can never list a job from live data. This module reads the
   real `suspend` field (and honours `suspended` if some other
   path ever enriches the records). Fixing the assembler line is
   a one-line coordinator job at merge time, not this track's
   (shared file).
2. **There is no harness action to unsuspend a job.** The
   `suspended` suggestion says so and names the workaround
   (cancel and re-queue). If the coordinator wants a real fix,
   an unsuspend action (DFHack `job.flags.suspend = false` via
   a Lua helper, verified the same way `act_job.lua` verifies
   its writes) is a small follow-up.
3. **The R2-3 register entry is one line** ("a diagnosis path
   for suspended jobs"). The cause set, the precedence, and the
   2400-tick threshold are this track's choices, documented
   with rationale in the module docstring. Confirm or adjust at
   merge time; the live proof should cover at least: a
   suspended construction is diagnosed `suspended`, and a brew
   with no brewer is diagnosed `no_worker` (the fort's known
   live shapes: the carpenter queue and the brew chain).

---

# INTEGRATION.md — LP-13 fort survival (track branch)

Track branch: `track/lp13-fort-survival`, base `0cfb22a`.
Design doc: `docs/LP13_FORT_SURVIVAL.md` (UNVERIFIED marks inside).

This track touched NO shared files. Everything below is for the
coordinator to apply at merge. New files on this branch:

- `src/dfagent_harness/survival.py` (+ `tests/test_lp13_survival.py`)
- `src/dfagent_harness/stone_dig.py` (+ `tests/test_lp13_stone_dig.py`)
- `src/dfagent_harness/slab.py` (+ `tests/test_lp13_slab.py`)
- `docs/LP13_FORT_SURVIVAL.md`

## 0. What the coordinator verified first (do not redo)

- The trend data already exists: `Store.burn_rate` /
  `days_remaining` (`src/dfagent_harness/store.py:451,482`,
  7-day window `TREND_WINDOW_DAYS = 7`, `store.py:46`), sampled
  once/day by `assembler.sample_daily` (`assembler.py:1215`,
  called from `daemon._record_snapshot`, `daemon.py:1442`), and
  printed in the Stocks section (`assembler._stocks`,
  `assembler.py:281`). No new measurement is needed — only
  plumbing from the Store into `decide()` and `build_attention()`.
- A `log` decision does NOT consume one of the 2 actions/tick
  (`planner.py:1386` logs and continues without incrementing
  `executed`; cap at `planner.py:1364`, config
  `daemon.py:134`). The distress bug is "the tick has nothing
  else to do", not "the log eats a slot" — the trend rules and
  the gate must land together.
- R2-11 is UNMERGED (branch `track/r2-11-hospital`, commit
  `e243794`); `hospital.py` is not on this branch. Step 6 below
  waits for its merge.

## 1. Merge order (which piece first)

1. **Trends plumbing + trend rules + distress gate (B + A).**
   One change set: the `trends` parameter threads through
   daemon → `Planner.tick` → `decide()`, and the same tick the
   trend rules first fire, the distress gate stops the journal
   flood. Landing the gate without the rules leaves a quiet
   dying fort; landing the rules without the gate leaves the
   journal unreadable. Both ride the same parameter.
2. **Attention (E).** Rides the same `trends` dict (the
   assembler already receives the Store — see step 2b, no extra
   daemon call needed). Land after step 1 so the trend items and
   the trend decisions agree on the same numbers.
3. **Deep-stone dig (C).** Needs no other piece, but it is the
   unblocker for steps 4–5, so it goes third. The daemon's
   `_derive_dig_site` change and the planner §5 change land
   together (a plan with no stage tracking stalls; stage
   tracking with no plan is dead code).
4. **Slab JOB_SPECS / FURNITURE_ITEMS + slab route (D).**
   Needs stone (step 3) for the mason's and the slab. The
   `actions.py` additions and the planner rule land together.
5. **Ghost detection Lua (D1/D2).** Independent of steps 1–4;
   land any time, but it only matters once step 4 exists (the
   route needs a ghost name; until then it keys on the
   announcement / the coordinator's live read).
6. **Hospital hookup (F). Last, after R2-11 merges.** It takes
   `hospital.hospital_summary` as input, which does not exist on
   this branch.

## 2. Wiring points (exact)

### 2a. Trends into the planner — daemon.py + planner.py

**daemon.py `_planner_tick` (~line 798; the `planner.tick` call
is lines 1002–1010).** Before the call, compute the trends dict
from the Store and the current stocks (same pattern as
`assembler._stocks`, `assembler.py:281` — `burn_rate` /
`days_remaining` with `current=` the snapshot's stock value,
never the last sample):

```python
trends = {}
for metric in ("drink", "food", "wood", "stone"):
    rate = self.store.burn_rate(metric, tick)
    current = stocks.get(f"{metric}_units")
    days = self.store.days_remaining(metric, tick, current=current)
    trends[metric] = {"level": current, "burn_rate": rate,
                      "days_left": days}
```

Guard it like the trading compute above it (try/except, stale
`{}` on failure — never kill the tick). Pass
`trends=trends` into `self.planner.tick(...)`.

**planner.py `Planner.tick` (line 1317) and `decide` (line 437).**
Add a `trends: Optional[dict[str, Any]] = None` parameter to
both, forwarded tick → decide. Inside `decide()`, after the
`# -- 2b. Survival: food` block and before `# -- 2c. Distress`
(~line 771):

```python
from .survival import trend_survival_actions
for _td in trend_survival_actions(
        s, trends,
        {"kitchen": kitchen is not None,
         "stills": len(stills),
         "brewable": _brewable_plants(s),
         "barrels": s["barrels"],
         "gather": gather is not None,
         "workshop_sites": len(workshop_sites)}):
    # queue_job needs the building id: the module returns the
    # job name only (it does not know which Still/Kitchen is
    # idle). Fill building_id here: brew -> first idle Still
    # (_queued_at(s, b, "CustomReaction") == 0), cook -> the
    # kitchen when _count_jobs(s, "PrepareMeal") == 0, else skip
    # that decision (do not emit a job with no building).
    decisions.append(Decision(_td["priority"], _td["domain"],
                              _td["decision"], _td["reason"],
                              _td["action"], _td["kwargs"],
                              goal_key=_td["goal_key"]))
```

Note the `kwargs` the module returns for `queue_job` carry
`job` + `count` only — the coordinator MUST add `building_id`
at this point (see the comment above); emitting a brew/cook
without one would fail in `act()`. `designate_gather` kwargs
carry `{"gather": True}` as a marker — replace with
`{"box": list(gather)}` here, mirroring the existing food/drink
gather decisions. The `goal_key`s (`food:cook:trend`,
`food:gather:trend`, `drink:brew:trend`, `drink:gather:trend`)
are distinct from the level rules' keys, so backoff is
independent. `decide()` sorts by (priority, domain) at line
1080, so trend decisions interleave correctly with level rules.

**Labor rule extension — planner.py §1b (~line 587).** Extend
the critical condition with the trend so hands get enabled
before the level hits 5:

```python
_food_days = (parse_trends(trends).get("food") or {}).get("days_left")
_drink_days = (parse_trends(trends).get("drink") or {}).get("days_left")
if has_u and (s["drink"] <= DRINK_CRITICAL
              or s["food"] <= FOOD_CRITICAL
              or (_food_days is not None and _food_days <= 7)
              or (_drink_days is not None and _drink_days <= 7)):
```

`parse_trends` is imported from `.survival` at the top of the
same block (or reuse the parsed dict from step 2a — do not
parse twice in one tick).

### 2b. Distress gate — planner.py

**planner.py §2c Distress (~line 771–781).** `Planner`
(`__init__`, line 1266) gains two fields,
`self._distress_sig: Optional[tuple] = None` and
`self._distress_tick: Optional[int] = None`. `decide()` (line
437) gains matching optional parameters `distress_sig` and
`distress_tick`, passed from `tick()` (line 1356 call site).
The §2c block wraps its existing append in the gate:

```python
from .survival import should_log_distress
if should_log_distress(distressed, distress_sig,
                       distress_tick, s["tick"]):
    ... append the log decision as today ...
```

`decide()` is pure and cannot mutate the Planner, so `tick()`
updates the stored state after `decide()` returns: if any
returned decision has `goal_key == "needs:distress"`, set
`self._distress_sig = distress_signature(_distressed(s))` and
`self._distress_tick = s["tick"]` (import
`distress_signature` from `.survival`; `_distressed` is
`planner._distressed`, line 354). Follow-up (after step 1 is
proven live): delete the `log` decision entirely — the Store's
snapshot already carries distressed citizens in its Units
exception list — but do NOT delete it in this merge.

### 2c. Attention — assembler.py + attention.py + briefings.py

**assembler.py `assemble` (line 1004).** `assemble` already
receives `store=` (`daemon._record_snapshot` passes it,
`daemon.py:1476`). Inside `assemble`, where the attention items
are built (~line 1043–1049), compute the same trends dict as
step 2a (from `store` + `state["stocks"]`; factor the 10-line
loop into a helper in `assembler.py` and reuse it in step 2a's
daemon code if the coordinator prefers one copy — do NOT
duplicate the loop in three places) and pass it through:

**assembler.py `_attention` (lines 207–213).** Add a
`trends: Optional[dict] = None` parameter; forward to
`build_attention(state, detector, surface_z=surface_z,
loops=loops, trends=trends)`.

**attention.py `build_attention` (line 323).** Add
`trends: Optional[dict] = None`. After the low-stocks block
(~line 404) and before the arrivals block, append the survival
items:

```python
from .survival import survival_attention_items
for _it in survival_attention_items(
        state_summary(state), trends,
        _distressed(state_summary(state)),
        ghosts or []):
    _it["briefing"] = _briefing_for(_it.pop("briefing_kind"))
    items.append(_it)
```

Notes: (a) `state_summary` is `planner.state_summary` —
`attention.py` currently imports nothing from planner; the
coordinator either imports it (check for a cycle: planner
imports military + loop_detector + actions, not attention — no
cycle) or inlines the two fields the function needs (it only
reads `trends`, `distressed`, `ghosts`; the `summary` argument
is accepted for call-site symmetry and its levels are NOT read
— see the module docstring). Prefer passing a prebuilt summary
from `assemble` (it already builds one for the suggestion path).
(b) `_distressed` is `planner._distressed` — same import note.
(c) `ghosts` is the list from step 2e (`slab.find_ghosts` +
announcement parse); thread it from `assemble` the same way as
`loops` (daemon `_record_snapshot` computes it, `assemble`
takes a `ghosts=` parameter). (d) The items carry
`briefing_kind`, NOT `briefing` — resolve it here via the
existing `_briefing_for` (line 43). (e) `_attention_items`
(`assembler.py:159`) caps at 8 items (`MAX_ATTENTION_ITEMS`);
the survival items are appended after threats/loops, so a
threat-heavy tick can push a trend item out — acceptable: a
hostile at the door outranks a 15-day food trend, and the trend
decision (step 2a) still fires regardless of attention.

**briefings.py `BRIEFINGS` (line 25), `brief_for` (line 183).**
Add two entries, `distress` and `ghost`, in the existing shape
(`what` / `matters` / `options` / `cost` / `wiki` slugs):
`ghost` → wiki `["ghost", "slab"]`, options name the slab
route; `distress` → wiki `["health-care"]` (stress) — confirm
the slug exists in the wiki index before adding (search
`dfq.py`; do not guess a slug). Until they exist, those items'
briefing is None and they stand on their text.

### 2d. Deep-stone dig — daemon.py + planner.py + digging.py

**daemon.py `_derive_dig_site` (lines 1608–~1720).** Today it
returns None when the z174 room centre reads open ("the site is
exhausted"). Change the exhausted branch: instead of returning
None, set `site["deep"] = True` and keep returning the site
(the room is dug, the stair column is known, the surface_z is
known — everything the deep dig needs). Track `deep_stage` in
the cached `self._dig_site` dict (same cache that already holds
the derived `room`): initialise `deep_stage` to None on first
deep entry; advance it when the current stage's dig job leaves
the jobs list (read `state["jobs"]["list"]` in
`_planner_tick` — the same end-effect check `TASK_DEFS` uses;
a job that disappears was worked, a job still listed is still
running). Advance order: None → `deep_stairs` (job queued) →
job gone → `deep_upstairs` → job gone → `deep_room` → room
centre at z173 reads open → exhausted (return None again, and
clear the cache so a later stone shortage re-derives cleanly).
The z173 room box comes from `digging.derive_room_box(client,
(stairs_x, stairs_y, 174), surface_z, entrance=(x, y))`
(`digging.py:591`) — the same call as the z174 room, one level
down; cache it in the site dict like the z174 room (it costs
~50 gate checks, so once per stage transition, not per tick).
If `derive_room_box` returns None at z173, the deep site is
exhausted (return None — do not designate a blind box).

**planner.py §5 Expansion: digging (~lines 871–940).** After
the existing `if has_s and s["stone"] == 0 and dig_site is not
None ...` block, add the deep branch (same guard shape, plus
`dig_site.get("deep") is True`):

```python
from .stone_dig import deep_dig_plan
_deep = deep_dig_plan(dig_site, dig_site.get("deep_stage"),
                      deep_room=dig_site.get("deep_room"),
                      room_173_centre_class=dig_site.get(
                          "deep_room_centre_class"))
if _deep is not None:
    decisions.append(Decision(
        5, "expansion", _deep["reason"],
        f"stone {s['stone']}u — {_deep['reason']}",
        "dig_to_completion",
        {"box": _deep["box"], "mode": _deep["mode"],
         "surface_z": _deep["surface_z"],
         "entrance": _deep["entrance"]},
        goal_key="expansion:dig"))
```

The daemon supplies `deep_room_centre_class` (one column read
at the deep room centre, same as the existing room-centre
exhaustion check in `_derive_dig_site`). `deep_dig_plan`
returns None for a finished deep room, an unknown stage, or
malformed input — the planner then emits no dig decision rather
than digging blind. No change to `digging.py` itself is needed:
`derive_room_box`, `check_dig_site` (§7.2 gate), and
`verify_dig` are reused as-is.

### 2e. Slab route — actions.py + planner.py + lua/units.lua

**actions.py `JOB_SPECS` (line 156).** Add the two entries
from `slab.SLAB_JOB_SPECS` verbatim:

```python
"make_slab": {"job_type": 209, "reaction_name": None,
              "skill": "MASONRY"},
"engrave_slab": {"job_type": 210, "reaction_name": None,
                 "skill": "DETAILSTONE"},
```

Plain job types, NOT CustomReaction (same shape as `cook`,
job_type 115). `queue_job` (`actions.py:1561`) needs no change
— it already handles plain jobs. Also add the task-def entries
in `daemon.py` `TASK_DEFS` (~line 238) if the model should be
able to run them as tasks (`make_slab`: need `mason`,
wait_job `ConstructSlab`; `engrave_slab`: need `mason`,
wait_job `EngraveSlab`) — optional; the planner rule is the
primary route.

**actions.py `FURNITURE_ITEMS` (line 187).** Add
`"Slab": "SLAB"` — `build_furniture` (`actions.py:1934`)
then accepts kind `"Slab"`. This is the UNVERIFIED-D3 step:
whether it can select the ENGRAVED slab for Lòr is unknown
(see §4). If live testing shows it places a blank slab, do NOT
ship the place step — the placement needs a new action
(constructBuilding with the engraved item id) and D3 stays open.

**planner.py `decide()`, after the §4 production block
(~line 819, kitchen build).** One call, one step:

```python
from .slab import next_slab_step
_step = next_slab_step(
    s, ghost_name, s["jobs"], s["items_by_type"],
    workshop_sites, engraved_slabs=_engraved,
    place_site=_slab_site)
if _step is not None:
    decisions.append(Decision(_step["priority"], _step["domain"],
                              _step["decision"], _step["reason"],
                              _step["action"], _step["kwargs"],
                              goal_key=_step["goal_key"]))
```

`decide()` gains an optional `ghost_name: Optional[str] = None`
parameter, threaded from `Planner.tick` like `trends`. The
daemon computes it in `_planner_tick` from (a)
`slab.find_ghosts(state)` and (b)
`slab.parse_ghost_announcement` over recent report/event text
(whether reports surface the announcement is UNVERIFIED-D2 —
if they do not, the daemon passes the coordinator-confirmed
name "Lòr Mebzuthkin" from the journal's ghost record, NOT from
a hardcoded string in the planner: hardcoding a dead dwarf's
name in `decide()` is forbidden — the name must arrive as
state, and when no source names a ghost the route does not
run). `_engraved` comes from the journal: count decisions with
`goal_key == "slab:engrave"` and `ok == 1` (a completed
EngraveSlab job). `_slab_site` is a verified 1x1 furniture
site — reuse the `bed_sites` derivation
(`placement.find_sites("furniture", 1x1, ...)`) or the first
free site from `_derive_sites`; no site, no place. The mason
build uses the next free workshop site — the coordinator pins
the index at wiring time (the module uses `sites[0]` as a
placeholder; `decide()`'s existing convention is
workshop_sites[0] = still, [1] = carpenter, [2] = kitchen, so
the mason must NOT blindly take [0] when a still is still
unbuilt — take the first site not already claimed by an
earlier rule in the same tick).

**lua/units.lua `compact()` (~lines 17–24) — D1.** Add the
profession to the compact record (`profession =
dfhack.units.getProfessionName(u)`) — or, if that proves
expensive per unit, a boolean `ghost` flag set when the
profession starts with "Ghostly ". Either lets `find_ghosts`
see Lòr. Keep the reconciliation invariant (citizens +
hostiles + wildlife + visitors + livestock =
total_active_units): this is additive fields, not a new list.

### 2f. Hospital hookup — after R2-11 merges (LAST)

In `daemon._planner_tick`, after the R2-3 diagnoser runs (same
place R2-11's own INTEGRATION.md names), call
`hospital_summary(state)` once per tick; pass its result plus
`planner._wounded(summary)` into
`survival.hospital_next_step(wounded, hospital)` and append the
returned decision (if any) to `decide()`'s output. Do NOT
import `hospital` on this branch — the function takes the
summary dict, so the call site is three lines once R2-11 lands.
A surgery proposal is never auto-queued: R2-11 marks it
`requires_model_decision`, so surface it to the model instead
(attention item or suggestion, coordinator's choice at that
merge).

## 3. Files the coordinator must NOT touch for this track

The six uncommitted FreeInference/cost-track files
(`scripts/eval_run.py`, `scripts/m1_driver.py`,
`src/dfagent_harness/evaluation.py`,
`src/dfagent_harness/freeinference.py`,
`tests/test_freeinference.py`,
`tests/test_m1_driver_emission.py`) — untouched by this track,
leave them alone at merge too.

## 4. Live-proof bars (for the coordinator — also in the design doc)

| Piece | Bar (live, real game, real mechanics) |
| --- | --- |
| Distress gate (A) | Daemon >= 2 in-game days with citizens distressed: journal holds at most 2 distress `log` decisions/day (one on set change, one daily repeat) AND >= 1 production decision per tick while food trends down |
| Trend gather/cook (B) | Tick with food > 15 and days-left <= 20 emits `food:gather:trend` (or `food:cook:trend` with a kitchen), reason naming the days-left figure; the gather designation / cook job appears in the jobs list |
| Labor on trend (B ext.) | With food days-left <= 7, an idle adult gains HERBALIST/PLANT/BREWER/COOK (whichever is short) via `labor_toggle`, read back in the next collect |
| Deep dig (C) | Down-stair z174 → up-stair z173 → room z173, each verified by tile-class change (`verify_dig`); `stone_units` 0 → >= 1 |
| Kitchen + cook (C→B) | Kitchen built from the dug stone; a `cook` job queued and leaves the jobs list (worked); food rises or its burn rate falls in the next trend sample |
| Slab (D) | Mason's built → `make_slab` worked (SLAB in stock) → `engrave_slab` worked → memorial placed → game report "Lòr Mebzuthkin, Ghostly Carpenter has been put to rest." AND Lòr gone from the units lists |
| Attention (E) | Live snapshot Attention names food days-left + a distressed citizen + Lòr, with the snapshot token count within budget (no new section, <= 3 new items) |
| Ghost detection (D1/D2) | Live collect shows Lòr with profession "Ghostly Carpenter" (D1), or the rise announcement surfaces through reports (D2) |
| Slab placement (D3) | The placed memorial is the one engraved for Lòr (read back its engraving/name), not a blank slab |
| Hospital (F) | After R2-11 merges: a live wounded dwarf yields a `needs:hospital:*` decision whose triage numbers match the live wounds |

## 5. Offline gate (this track, done)

- New tests only: 51 passed, 65 subtests passed
  (`tests/test_lp13_survival.py`, `tests/test_lp13_stone_dig.py`,
  `tests/test_lp13_slab.py`).
- Ruff clean on all six new files (`ruff check`, F rules).
- Full offline suite + pristine-worktree commit gate: see the
  completion report (numbers recorded there, not here — this
  file is wiring, not a log).

---

# INTEGRATION.md — LP-14: the year boundary wipes the timeline

Track: LP-14 (year-boundary timeline wipe). Module:
`src/dfagent_harness/clock.py`, tests `tests/test_clock.py`
(30 tests, 50 subtests, all passing; ruff clean). Built and
tested offline only — the live proof is the coordinator's job
after merge (it waits for the next year boundary; see the
live-proof bar at the end).

## What happened

The year tick wraps 403199 -> 0 at every New Year.
`sample_daily` compared raw year ticks, so its reload check fired
at EVERY year boundary and `Store.clear_timeline` wiped trends,
unit_history AND deaths. Proven live 2026-11-29 ~14:30-14:40 UTC:
the fort crossed year 127 -> 128 and deaths went 158 rows -> ~50;
unit_history was wiped (later death diagnoses read "unknown — no
history recorded for this dwarf"); burn-rate trends reset. The
LP-9 backfilled death rows will be wiped again at the 129 boundary
if this is not merged.

`clock.py` is the fix's pure logic. The coordinator wires it into
the shared files below — this branch deliberately does not, so the
merge stays reviewable as one wiring commit.

## Design decision: absolute ticks (option (a))

`absolute = year * 403200 + year_tick`, from the observe status,
which carries both halves (`src/dfagent_harness/lua/status.lua`:
`year` = `df.global.cur_year`, `year_tick` =
`df.global.cur_year_tick` in 0..403199; `date` is the `"128-02-13"`
form of the same pair). The Store's trend / unit_history / deaths
ticks become absolute ticks. One clock everywhere: the reload
check, the day-advance gate, and the 7-day burn windows all become
plain integer comparisons, and burn rates keep working across a
boundary instead of going blind for the first week of each year
(`until_tick=year_tick` excludes last year's rows today).

The rejected alternative (b) — keep year_ticks in the Store and
compare (year, year_tick) pairs — needs the sampled year persisted
beside the year_tick rows, leaves two clocks in the Store, and
leaves the exact trap that caused LP-14 (a future reader comparing
raw ticks) in place. It also leaves the burn-rate blind week.
Absolute ticks are the proper fix, not the bandage.

Two traps the wiring must not fall into (both covered by
`tests/test_clock.py`):

1. **The day-advance gate has the same wrap bug.** After a
   boundary the last sampled day is 335 and the new day is 0, so
   `335 >= 0` would skip sampling FOREVER. Fixing only the reload
   check freezes sampling. The gate must run on absolute days
   (`clock.day_index`). `clock.sample_decision` orders reload
   first, then the gate.
2. **An unparseable clock must never clear.** Missing/non-int/
   out-of-range `year` or `year_tick` (or a non-dict status) makes
   the parsers return `None`; the wired `sample_daily` must then
   return `False` (no sample, no clear), exactly as it does today
   for a missing `year_tick`. Never wipe on bad input.

## Wiring point 1 (the fix): `assembler.py::sample_daily`

File `src/dfagent_harness/assembler.py`, lines 1215-1283 (base
`39d6eca`). Replace the clock handling:

```python
from .clock import absolute_tick_from_state, sample_decision

def sample_daily(state, store):
    # ... docstring: update "(year_tick // 1200)" to absolute days
    now = absolute_tick_from_state(state)
    if now is None:
        return False
    last = store.latest_sample_tick()  # absolute once wired (pt 2)
    decision = sample_decision(last, now)
    if decision == "reload":
        store.clear_timeline()
    elif decision == "skip":
        return False
    # "sample" and post-"reload" fall through; everything below
    # passes the ABSOLUTE tick, not year_tick:
    #   store.sample_trend(now, metric, float(val))   (line 1267)
    #   record_citizens(store, now, citizens)          (line 1273)
```

Delete the old reload-check comment block's year_tick framing or
re-point it at the absolute tick; keep the 2026-11-27 history
(drink-0 timeline, Table 4 row 8) — the reason for clearing on a
genuine reload is unchanged. The `_state()` fixture in
`tests/test_assembler.py` already carries `"year": 125` in the
status, so no fixture change is needed for the new tests.

## Wiring point 2: `store.py` — docstrings only, no logic change

File `src/dfagent_harness/store.py`. The tick arithmetic in
`trend_samples` (362), `burn_rate` (451), `days_remaining` (481),
`latest_sample_tick` (377), `earliest_unit_z` (416),
`earliest_unit_tick` (574) and the `ORDER BY tick` reads is
already absolute-tick-correct once the writers convert — verify
by reading, do not rewrite. Update the docstrings that promise
year_ticks:

- Module docstring, lines 23-24: "Everything is timestamped in
  game time (year_tick)" -> absolute ticks
  (`year * 403200 + year_tick`; see `clock.py`).
- `latest_sample_tick` (377): "Max tick" -> max ABSOLUTE tick.
- `sample_trend` (351), `record_unit_history` (512),
  `record_death` (618): their `tick` parameter is an absolute
  tick after wiring. `clear_timeline` (401) / `clear_trends`
  (390) are unchanged.

## Wiring point 3: `assembler.py::assemble` / `_stocks` — burn rates

`assembler.py` line 1040 (`tick = status.get("year_tick")`) feeds
`_stocks` (281), whose `burn_rate` (327) / `days_remaining`
(331) calls pass that year_tick. Pass the absolute tick instead
(same `absolute_tick_from_status(status)` call as point 1, or
thread the value from `sample_daily`'s site — do not compute it
twice in different ways). Otherwise the 7-day window's
`until_tick` excludes last year's rows for the first week of
each year and the stocks section prints no burn rate every
January.

## Wiring point 4: death writers — convert bus ticks to absolute

Bus events carry BOTH halves (`events.py::make_event`, lines
153-180: `"tick"` is the year_tick, `"year"` is the calendar
year), so both sites can convert with `clock.absolute_tick`:

- `daemon.py::_record_recent_deaths` (1437; `dtick` at 1459-1461):
  `dtick = ev.get("tick")` is a year_tick. Convert with the
  event's `ev.get("year")`; the fallback `tick or 0` at 1460-1461
  is the year_tick passed in from `_record_snapshot` (1509) —
  convert that too (the state's `year` is available in
  `_record_snapshot` at 1534).
- `death_backfill.py` (181-186): `recorded` is built from
  `store.deaths()` (absolute after wiring) and `death.tick` is a
  bus year_tick. Convert `death.tick` with the journal event's
  year before the known-set comparison AND before
  `record_death` — comparing a year_tick against absolute keys
  would re-record every backfilled death as a duplicate.

## Wiring point 5: diary + season readers — year-local bounds

The diary and the season records are year-local by design (they
take `year` separately; `diary.day_range` (101) and
`history.season_tick_range` return year_tick bounds). Their
comparisons against Store ticks must account for the Store ticks
now being absolute. Two forms are both correct — pick ONE and
apply it consistently at every site:

- **Form M (modulo, smaller diff):** reduce each Store tick with
  `clock.year_tick_of(tick)` at the comparison. Sites:
  `diary.py::build_daily_summary` trend loop (557, 564) and deaths
  loop (573-578); `diary.py` lite-feed `record_tick` uses
  (1475-1477, `date_str(record_tick, year)` at 1738,
  `rec_day = record_tick // TICKS_PER_DAY` at 1911);
  `diary.py::build_diary_feed` `first_tick` gates (1856-1875).
  `first_seen_tick` (1839, 1873) comes from `day_events`
  (year_tick, transient) — NOT a Store tick, leave it alone.
  Under form M, pre-existing year_tick rows keep matching
  (their value mod 403200 is themselves).
- **Form A (absolute bounds, closes a known flaw):** convert the
  day/season bounds to absolute once and compare absolute ticks.
  This is the better form for `daemon.py::_build_season_record`
  (1264; year-local `tick_start`/`tick_end` at 1284-1286; death
  match loop at ~1305-1316), because its own comment (lines
  ~1300-1304) records the flaw that deaths are matched by
  year_tick only and a post-rollover record could include a
  same-tick death from a prior year. Form A closes that flaw;
  form M preserves it. Under form A the comment must be removed
  as fixed. Either form is fine for the diary sites.

Do NOT feed absolute ticks into the diary write trigger itself:
`daemon.py` lines 1518 (`tick >= TICKS_PER_DAY` guard) and 1532
(`prev_start = (tick // _TPD - 1) * _TPD`) use the year_tick from
1509, and the diary functions take year-local day starts. Under
absolute ticks the 1518 guard becomes vacuous (always true) —
coordinator decision: keep reading year_tick there (preserves the
existing one-skipped-entry-per-year behaviour at the boundary)
or drop the guard and rely on `feed_is_writable`. Do not
silently let it become vacuous.

Untouched (verified, no action): `history.py` season tracking
already works on (year, year_tick) pairs; `spatial._tick`
(921) `derived_at_tick` is written but never compared to Store
ticks; `assembler.py` snapshot ticks (1143) are diff baselines
whose tick is never read for logic; `events.py:1391`,
`daemon.py:1249/3101`, `planner.py:278`, `attention.py:347`,
`suspended_job.py:627` read year_tick for transient, non-Store
purposes.

## Migration: do NOT clear at merge

Rows written before this fix carry year_ticks (< 403200) with no
recorded year, so they cannot be re-stamped exactly. They go
stale-but-harmless, by construction:

- First post-merge sample: stored max (~403k) < absolute now
  (~51.6M at year 128), so no reload is detected and no clear
  fires. The day gate also passes (old max day <= 335 << absolute
  day ~43008).
- The 7-day burn windows (`since = now - 7 * 1200`) exclude all
  old rows; `ORDER BY tick` sorts them before the new rows, so
  `unit_history` most-recent reads and `diagnose_death`'s
  `history[-1]` land on the newest absolute row.
- **Never run `clear_timeline` as a migration step.** That would
  destroy exactly the LP-9 backfilled deaths this fix exists to
  protect. Old rows age out of every window on their own; the
  LP-9 deaths keep their year_tick ticks and remain readable by
  the diary/season readers under form M (modulo is identity for
  them).

## Existing tests the coordinator must update at merge

`clock.py` is additive, so the offline suite is green on this
branch as-is. The wiring changes what the Store holds, so these
seeded-tick assertions must move to absolute ticks when the
wiring lands (all in `tests/`, base `39d6eca`):

- `test_assembler.py::test_stocks_burn_rate_from_trends` (328):
  seeds drink trends at year_ticks `i * 1200` and sets state
  `year_tick = 7 * 1200`. After point 3, `burn_rate` is called
  with an absolute tick and the window excludes the seeds.
  Seed `absolute_tick(125, i * 1200)` instead.
- `test_assembler.py::test_sample_daily_invalidates_trends_on_reload`
  (683): asserts `pts[0][0] == 85 * TICKS_PER_DAY` — becomes
  `absolute_tick(125, 85 * TICKS_PER_DAY)`.
- `test_assembler.py::test_sample_daily_gate_uses_any_metric` (706):
  seeds `sample_trend(tick, "food", 25)` with a year_tick; after
  point 1 the stored max is a year_tick while `now` is absolute,
  so the gate passes and the test's expected `False` flips.
  Seed the absolute tick.
- `test_assembler.py::test_sample_daily_reload_clears_history_and_deaths`
  (721): seeds `record_death(200 * TICKS_PER_DAY, ...)` and
  asserts the post-reload unit_history tick is `85 * 1200` —
  both become absolute ticks.
- `test_death_backfill.py` (209, 226-227): seeds
  `record_unit_history(369000, ...)` / `record_death(374306, ...)`
  with year_ticks while the backfill compares against bus ticks —
  update to absolute ticks per point 4.
- `test_daemon.py::test_boundary_record_includes_death_and_bus_events`
  (1100): seeds `record_death(60000, ...)` and expects it in a
  season record. Under form M the seed still matches; under
  form A it must become absolute. Update to match the chosen
  form.
- `test_rebuild_diary.py` (335-338): seeds trends at 100800 for
  diary summaries. Same form dependence as above.
- `test_store.py`: unaffected — pure Store relative-tick
  arithmetic, identical on absolute values. No changes.

## Live-proof bar (for the coordinator, after merge)

After merge + daemon restart, the deaths/trends tables survive
the NEXT year boundary (129): the deaths count does not collapse
and trend samples continue across it. Concretely: record
`SELECT COUNT(*) FROM deaths` and `SELECT MAX(tick) FROM trends`
before the boundary, and again after the first sample past it;
the deaths count must be unchanged-or-grown (never collapsed
toward ~50) and `MAX(tick)` must be an absolute tick past
`129 * 403200`.

**Honest note:** that proof waits for the boundary — roughly one
game-year of wall time. The code-level proof until then is
`tests/test_clock.py` (30 tests, incl. the boundary-advance /
genuine-reload / day-gate matrix) plus the pre-fix wipe documented
above (158 -> ~50 deaths across 127 -> 128), which is the exact
behaviour the "sample" decision at the boundary now prevents.
Do not claim this item live-verified until the 129 boundary is
observed.

---

# INTEGRATION.md — LP-stress: stress-first intervention (track branch)

Track branch: `track/lp-stress`, base `95b1675`.
Design doc: `docs/STRESS.md` (UNVERIFIED marks inside).

This track touched NO shared files. Everything below is for the
coordinator to apply at merge. New files on this branch:

- `src/dfagent_harness/stress.py` (+ `tests/test_stress.py`,
  45 offline tests, all passing; ruff clean)
- This section of INTEGRATION.md.

Live grounding (coordinator-verified, fort Erushtathtat
129-04-10 — do not re-probe): Logem Uzolònul (5073), stress
level 99994, category 0 ("at breaking point"), labors BREWER /
HERBALIST / MINE / PLANT. His dig was cancelled 9x with an
EMPTY reason (pick ruled out: STRESS, not the pick).

## 0. What the module gives you (full signatures)

All in `dfagent_harness.stress`, pure, no harness imports:

```python
STRESS_WORDS: dict[int, str]   # 0 "at breaking point" .. 6 "serene"
BREAKING = 0
HIGHLY_STRESSED = 1
ABLE_MIN_CATEGORY = 2          # a dwarf can work at category >= 2

classify(citizen: dict) -> tuple[level | None, category: int, words: str]
stress_band(category) -> int   # 0 breaking, 1 highly stressed, 2 able
rank_candidates(citizens: list[dict]) -> list[dict]
dig_allowed(miners: list[dict]) -> bool
dig_block_reason(miners: list[dict]) -> str | None
stress_cause(actor: dict | None, reason: str | None) -> str | None
is_stress_cause(reason) -> bool
stress_block_holds(reason: str, citizens: list[dict],
                   candidates: list[dict] | None = None) -> bool
breaking_dwarf_item(citizen: dict) -> dict | None
breaking_dwarf_items(citizens: list[dict]) -> list[dict]
```

Fail-closed / fail-loud split (also in the module docstring):
a *value* the game could plausibly produce that the module does
not recognise — missing/None category, or an int outside 0..6 —
reads as category 0 (most stressed). A breaking dwarf is never
handed labor because his stress could not be read. A *type*
error — non-dict citizen, missing/non-dict stress dict, non-int
level/category (bools rejected), non-list citizen list — raises
`TypeError` instead of silently passing. `stress_block_holds`
raises `ValueError` on a non-stress reason: dispatch on
`is_stress_cause()` first, never route an unrecognised reason
there (the existing `_cause_still_holds` fails closed with
`return True`, and this predicate must not become a silent
hold-by-accident).

`STRESS_WORDS` is a deliberate COPY of `dwarves.STRESS_WORDS`
(zero harness imports in this module). If `dwarves.py` changes
the words, change them here too.

## 1. Wiring points

### 1a. Rules 1b/1c sort replacement (planner.py:649, :696)

Replace the inline sort in both rules with `rank_candidates`:

```python
# 1b, planner.py:649 — was:
#   _candidates.sort(key=lambda c: (0 if c.get("idle") else 1, ...))
_candidates = rank_candidates(_candidates)
if not _candidates:
    continue
```

Same at 1c (planner.py:696). Two consequences to handle:

* `rank_candidates` EXCLUDES category-0 citizens, so it can
  return `[]` where the old sort never did — both rules must
  skip (not index `[0]`) on an empty result.
* The 1b/1c candidate pre-filters (dict, int id, list labors,
  not in `_NONWORKING_PROFESSIONS`) stay as they are;
  `rank_candidates` re-validates and raises on malformed input,
  which the pre-filter makes unreachable in practice.

Effect (STRESS.md §2.1): stress band first, then idle-first,
then peasant, then lowest id WITHIN a band. A breaking idle
dwarf loses to a busy content dwarf — the band decides before
idleness is looked at.

### 1b. Dig rule gate (planner.py:1048 shallow, :1121 deep)

In `decide()` (planner.py:448), before either dig block appends
`dig_to_completion`, compute the MINE holders from
`s["citizen_list"]` and gate:

```python
_mine_holders = [c for c in s["citizen_list"]
                 if isinstance(c, dict)
                 and isinstance(c.get("labors"), list)
                 and "MINE" in c["labors"]]
if not dig_allowed(_mine_holders):
    decisions.append(Decision(
        1, "needs", "dig held: no miner able to dig",
        dig_block_reason(_mine_holders),
        "log", {"message": dig_block_reason(_mine_holders)},
        goal_key="expansion:dig:held"))
    # and do NOT append the dig_to_completion decision
```

Apply to BOTH the shallow block (planner.py:1048) and the deep
block (:1121) — they are mutually exclusive, so one gate helper
at the top of `decide()` serving both is the clean shape. The
held-dig decision is a `log` action (same shape as the existing
distress log decision): it consumes no action slot and names
the reason, e.g. "no miner able to dig — Logem at breaking
point (stress category 0); waiting on stress recovery or
migrants". Gather/brew continue unaffected — the gate silences
only the dig.

### 1c. Stress-cause failure block (planner.py:1714, :1771, :1798, :1823)

Three pieces, in order:

**Capture the actor's stress at failure time.** `_block`
(planner.py:1798) is called from `_feed_loop_detector`
(:1771, only when severity >= 2 and `ok is False`), and
neither receives state or an actor — and a `dig_to_completion`
Decision carries no unit id in its kwargs (the game picks the
worker). The coordinator must thread the citizen list from
`tick()` (planner.py:1514, which has `state`) through
`_feed_loop_detector` into `_block`, and `_block` calls
`stress_cause(actor, fail_reason)`. For the dig the actor is
the worst-stressed MINE holder in the state at failure time
(lowest category, then lowest id); for a `labor_toggle` the
actor is the Decision's `kwargs["unit"]`. When `stress_cause`
returns a string, that string REPLACES "unknown cause" as the
record's reason; when it returns None, keep the existing
behaviour exactly. Do not record a stress cause for a failure
whose reason already names a cause — `stress_cause` returns
None for those by design (a known reason keeps its own cause
even from a breaking dwarf).

**Hold predicate.** In `_cause_still_holds` (planner.py:1823),
before the final fail-closed `return True`:

```python
if is_stress_cause(reason):
    return stress_block_holds(reason, s["citizen_list"],
                              candidates=_dig_candidates(s))
```

`_cause_still_holds` already has `s = _summary(state)`, so the
citizen list is at hand. `candidates` is the could-take-it set
for THAT action: for the dig, MINE holders plus adults who
could be given MINE (rule 1c's filter without the MINE
exclusion — same shape as 1b/1c, never children). Do NOT pass
`None` (all citizens) for the dig: a calm child would clear a
dig block no child can work. For other actions the candidate
set is whoever could take that action; if no such set is
definable, `None` (all citizens) is the conservative fallback
— it can only clear the block, never hold it wrongly, and an
empty set holds (fail closed). The check is state-based, NOT
a timer, matching the existing failure-memory semantics.

**Suggestion.** In `loop_warnings` (planner.py:1919), when
`is_stress_cause(rec reason)`, the suggestion must name stress
and the unblock condition, e.g. "Blocked until a miner
recovers to stress category >= 2 or a calmer dwarf arrives.
Do not retry the dig; brew and gather meanwhile." The
snapshot/journal path needs no change: `daemon.py:1616` and
`server/routes_observe.py:146` already surface
`loop_warnings()`, so a stress cause in the record appears in
GET /v1/snapshot and the journal automatically — verify live
that it does.

### 1d. Breaking-dwarf attention item (attention.py:323)

In `build_attention()`, after the loop items, extend with the
breaking-dwarf items for the state's citizens:

```python
from .stress import breaking_dwarf_items
items.extend(breaking_dwarf_items(
    [c for c in (units.get("citizens") or [])
     if isinstance(c, dict)]))
```

Note the shape difference: attention reads citizens from
`state["units"]["citizens"]`, the planner from the summary's
`citizen_list` — `breaking_dwarf_items` takes plain citizen
dicts either way, so no adapter is needed. Item shape is
already the attention shape (`priority` 1, `kind`
`"breaking_dwarf"`, `text`, `unit_id`, `pos`, `at_baseline`
False, `tick` None); the existing P0-first sort at
attention.py:554 slots it with the loop/threat items. Text
(STRESS.md §2.4): "<name> is at breaking point — no production
is proposed for them; what would unblock it is stress recovery,
a calmer dwarf, or migrants."

## 2. Live-proof bar (STRESS.md §4 — ALL UNVERIFIED)

On the live fort with Logem at category 0, after the daemon
restarts on the merged + wired code:

1. No `dig_to_completion` decision for a full planner cycle
   (>= 5 ticks), while gather decisions continue.
2. No `labor_toggle` on Logem in the same window.
3. `loop_warnings` / journal `loop_blocked` carries a stress
   cause for the dig site.
4. The snapshot carries the breaking-dwarf P1 item.
5. (Conditional) The dig resumes if his category rises to
   >= 2 or a calmer migrant arrives — may not be observable
   in this fort; do not claim it without the event.

A unit test alone is not verification (AGENTS.md). Nothing
here is proven until the coordinator runs it live.

## 3. Honest limits (STRESS.md §3 — do not expand scope at merge)

* No cure for a 1-dwarf fort at max stress. The protocol keeps
  Logem fed and watered (gather continues) and waits for
  migrants or stress recovery. It does not invent stone, slabs,
  or migrants.
* No burrow/isolation: no DFHack burrow create API in r8
  (R2-15); raw struct manipulation is UNVERIFIED and out of
  scope. NOT implemented here; do not add it at merge.
* No hospital: R2-11 unmerged, on hold per the live-proof halt.
* No forced rest: no such harness action exists.
* No ghost relief without a slab: the slab chain still needs
  stone, which needs a dig, which needs a working miner. The
  protocol breaks the WASTED-TICK half of the circle, not the
  stone half.
* The value is early: in a multi-dwarf fort, stressed dwarves
  come off frustrating work BEFORE they break, and the failing
  job goes to a calmer dwarf.

## 4. What this track verified (offline only)

* `tests/test_stress.py`: 45 tests, all passing offline
  (run from the worktree with the main repo's venv — the
  worktree has no `.venv` of its own).
* `ruff check` clean on both new files (ruff.toml: Pyflakes
  rules only, F).
* Full offline suite + commit-alone gate: see the track's final
  report to the parent (numbers recorded there, not here).
* NOT verified: anything live. The coordinator owns §2 above.


---

# INTEGRATION.md — LP-8 diary half (track/lp8-diary)

Missed-days catch-up + fresh per-dwarf feed. Base: 22cba42.
This track does NOT wire anything into the daemon — the coordinator
does the wiring (see "Merge order / wiring" below). It does NOT
touch the LP-15 diary-except clause (daemon.py:1729) or the write
path it guards.

## What changed per file

### `src/dfagent_harness/assembler.py` — missed-days catch-up
- New `sample_daily_days(state, store) -> list[int]`: the
  sampling body of the old `sample_daily`, factored into
  `_sample_state_at(state, store, tick)`, now run once per newly
  covered day instead of once per tick. Returns the ABSOLUTE
  day-start ticks newly sampled (`[]` when skipped / unparseable
  clock / same day). A tick spanning two day boundaries now
  samples both days instead of only the latest.
- Stamping rule: the current day is stamped at the real
  observation tick (`now`); each missed day is stamped at its
  LAST tick, carrying the state as first observed after the day
  ended — the same convention the old code already used for the
  latest day (it sampled at `now`, inside the new day, and the
  diary wrote the day that just ended from it). Consecutive
  missed days stamped with the same state diff to no changes,
  which is honest: nothing was observed to change. The day's
  events, deaths and decisions still come from the Journal /
  Store by tick, so a missed day with real events gets a real
  entry.
- Cap: `MAX_CATCHUP_DAYS = 7`. Past a week there is no distinct
  observation left to attribute per day — stamping this tick's
  state back across weeks would fabricate a history — so only
  the most recent 7 days are caught up and the older days stay
  unwritten (as they were before the catch-up).
- Reload / skip / fail-closed behaviour is unchanged (reload
  still clears the timeline and returns only the current day).
- `sample_daily` is now a bool wrapper over `sample_daily_days`
  (same True/False contract the daemon uses today), and
  `sample_daily_days` is exported in `__all__`.
- No-invention guard: the catch-up only surfaces feed the day
  already has. A missed day with nothing in any source gets no
  entry, because `feed_is_writable` (unchanged) refuses a feed
  with no fresh per-dwarf record, no usable lite record, no
  decisions and only trend stocks. Pinned by test:
  a day with no feed data at all, and a day whose only record
  is a 4-day-old lite sample, are both refused.

### `src/dfagent_harness/dwarves.py` — babies/children carry no mood
- New `is_minor(sample)`: True for profession "Dwarven Baby" /
  "Dwarven Child" (the planner's `_NONWORKING_PROFESSIONS` pair)
  or any profession ending in " Baby" / " Child" (other races).
  A missing/non-string profession is not a minor — unknown is
  unknown, never assumed young.
- `diff_unit_samples`: either side's mood reads as -1 when that
  side is a minor, so no mood change is ever reported out of
  (or into) a baby/child sample. An adult mood first seen after
  childhood reads as "fell into", the diff's standard
  first-sighting line.
- `dwarf_record`: a minor's record reports `mood: "none"` and
  drops any `mood_changed` change (and recomputes significance
  without it), at the record builder — not by filtering rendered
  text. This covers the diary feed and the snapshot's citizen
  section, which share this builder.

### `src/dfagent_harness/diary.py` — feed built from the living
- New `_dead_uids(store, abs_day_end) -> set[int]`: unit ids with
  a Store death row at or before the absolute day-end tick. A
  death row is recorded only on a real UNIT_DEATH event /
  journal backfill, so a row here means dead, never "maybe".
  Pre-LP-14 rows carry year_ticks (< 403200) and compare as
  ancient — right, those units are long dead. A store without a
  `deaths()` method yields no dead (old test fakes keep working).
- `build_diary_feed`: the dead set (computed once, from the
  absolute day end — the day bounds are year-local, LP-14 form
  M) is excluded from the per-dwarf `dwarves` list, from the
  `related` states of living dwarves, from the `sampled_uids`
  population floor, from the `named_missing` migrant naming, and
  is passed into `_day_has_full_samples` and
  `_lite_dwarf_feed`. A dead dwarf's name is still used to name
  their death in `summary["deaths"]` (`store_names` is
  untouched) — exclusion is from the living record only, the
  death itself still reaches the entry, named, with its cause.
- `_day_has_full_samples(store, day_start, year=0,
  dead_uids=None)`: a dead dwarf's in-day sample no longer marks
  the day fresh — their record is excluded from the feed, so it
  must not be what marks the feed fresh either.
- `_lite_dwarf_feed(..., dead_uids=None)`: the lite fallback
  skips dead dwarves too (same staleness rule as the full feed).
- `open_threads`: skips dead dwarves (their pre-death wound /
  stress / mood threads no longer persist) and skips the
  `strange_mood` thread for minors.
- Related-state moods: a minor relation's `mood_name` is forced
  to `"none"` at the build site, so a baby's mood never rides in
  as "how that person is doing".
- Signatures are backward compatible (optional params only):
  `scripts/rebuild_diary.py` and `scripts/m1_driver.py` call
  the old forms unchanged.

## Merge order / wiring (coordinator — NOT done here)

1. Merge this track onto main (fast-forward if main is still
   22cba42; otherwise resolve — the touched files are
   `assembler.py`, `dwarves.py`, `diary.py`,
   `tests/test_assembler.py`, `tests/test_diary_feed.py`, plus
   this INTEGRATION.md section only).
2. Wire the daemon diary block (`daemon.py` `_record_snapshot`,
   the `if sampled ...` block): replace
   `sampled = sample_daily(state, self.store)` with
   `days = sample_daily_days(state, self.store)` and loop over
   the ENDED days, oldest first:
   - The returned list is absolute day starts and INCLUDES the
     current (not yet ended) day. Diary days are all but the
     last element: `ended = days[:-1]`.
   - For each absolute day start `d` in `ended`: the diary's
     year-local start is `year_tick_of(d)` and the year is
     `d // TICKS_PER_YEAR` (`from .clock import year_tick_of`;
     `TICKS_PER_YEAR` from `.store` — note the current block
     computes `prev_start` from the live `year_tick` and `year`
     from status; per catch-up day, derive BOTH from `d`,
     because a catch-up can cross a year boundary and the live
     status year is the current year's, not the missed day's).
   - Guard: keep the existing `tick >= TICKS_PER_DAY` shape per
     day (a day-0 fort has no ended day to write) — with
     `ended` empty on the first-ever sample this is automatic,
     but do not write an entry for a day whose absolute start is
     0.
   - Fresh-stocks merge: the existing block merges the current
     tick's stocks as `"fresh"` via `merge_driver_record`. Do
     that ONLY for the most recent ended day (the existing
     behaviour — the sample at `now` IS that day's end state).
     For older catch-up days SKIP the merge: the backfilled
     trend rows already carry that day's stocks, and merging
     the current tick's stocks would misdate today's numbers
     onto an older day. `feed_is_writable` passes on the fresh
     per-dwarf record alone, so no merge is needed there.
   - Each day goes through the unchanged
     `feed_is_writable` gate + `write_ai_entry` + the LP-15
     except clause exactly as today: a day with no feed data is
     logged `diary write skipped: ...` and skipped, never
     written from stale. One model call per ended day, oldest
     first, so entries land in chronological order in diary.md
     (`write_entry` sorts anyway, but the recent-entries
     continuity reads better in order).
   - Keep the `sampled` bool semantics for anything else that
     reads it: `bool(days)` is the replacement.
3. No other wiring: `scripts/rebuild_diary.py` needs nothing
   (it builds feeds per day itself and benefits from the dead /
   minor fixes automatically); the retry route is unchanged.

## Live-proof bar (coordinator)

- Diary entries land for CONSECUTIVE days: after the deploy,
  watch diary.md headings over the next several planner ticks
  (game days, not real days — the fort crawls at ~2.5
  ticks/min under the daemon, so a game day is ~8 real hours;
  do not expect same-day proof). No skipped day between two
  written entries unless the journal shows that day's write was
  skipped as `feed too thin or stale` — and a skipped day must
  never later appear with invented events.
- Per-dwarf feed shows no dead dwarves and no baby moods:
  read the next few entries' feeds (daemon journal /
  `build_diary_feed` on the live Store): no record for a dwarf
  with a Store death at or before that day's end; no record
  with `mood != "none"` for a "Dwarven Baby" / "Dwarven Child"
  profession; no `strange_mood` thread naming a minor.
- Regression watch: burn-rate trends must not jump — the
  backfill stamps identical values at consecutive day ends, so
  the 7-day least-squares slopes should stay flat-to-smooth,
  not step. If a slope steps, the backfill tick (day-end vs
  `now`) is the suspect, not the diary.
- LP-15 is still OPEN and separate: if a diary write fails
  with "tuple index out of range" after this deploy, read the
  traceback the 22cba42 diagnostic logs (daemon.py:1729) and
  fix that raising site at root cause — do not touch this
  track's code in response.

## LP-15 interaction (checked, no action)

- This track does not touch daemon.py at all — the LP-15
  except clause at daemon.py:1729 and the write path it guards
  (`write_ai_entry` call) are byte-identical. The only
  interaction is volume: the catch-up writes one entry per
  ended day instead of one per tick, so a systematic LP-15
  failure would now fail once per missed day (each logged with
  its traceback by the 22cba42 diagnostic) instead of once per
  tick. That is diagnostic signal, not a new failure mode — but
  if LP-15 is still failing at deploy time, consider deploying
  the wiring with the diary block's per-day loop capped to the
  most recent ended day until the LP-15 site is found, so the
  traceback volume stays readable.

## Follow-ups (not done here)

- The 7-day cap is a judgment call: a daemon outage longer
  than a week leaves the older days unwritten by design. If
  Mikey wants those days covered, the honest route is the
  Journal/events record for them (which the daemon did not
  write while down) — not a longer backfill.
- `planner.py` keeps its own `_NONWORKING_PROFESSIONS` pair
  rather than importing `dwarves.is_minor` (avoiding a new
  import edge into the planner for a two-string constant).
  If the minor definition ever grows (e.g. other races), unify
  them then.
- The Store has no age column: minority is detected by
  profession, which is what the live collect reports. If a
  future collect ever reports a baby with an adult profession
  string, the mood strip misses it — the age field
  (`units.lua:136`, already in the citizen record) would need
  to be stored to close that.

## What this track verified (offline only)

- New tests: 6 in `tests/test_assembler.py`
  (`TestSampleDailyCatchUp`: catch-up returns each missed day
  with its own trend/unit rows, same-day empty, 10-day gap
  capped to 7, reload returns only the current day, bool
  wrapper preserved, missed-day feed is fresh + writable) and
  7 in `tests/test_diary_feed.py` (`TestFeedFreshPerDwarf`:
  dead excluded from feed/counts/threads/lite fallback while
  the death stays named with cause; death after day end still
  listed; baby + child carry no mood in record/diff/threads/
  counts while the adult control keeps theirs; dead relation
  carries no state; a day with no feed data — empty store, and
  a day with only a 4-day-old lite sample — is refused by
  `feed_is_writable`).
- Full offline suite (exact AGENTS.md invocation, worktree,
  main repo's venv): 2178 passed, 2 skipped, 13 deselected,
  232 subtests passed. Ruff clean on all touched files.
- Commit-alone gate: see the track's final report (pristine
  worktree re-run numbers recorded there).
- NOT verified: anything live. The coordinator owns the wiring
  and the live-proof bar above.
---
# INTEGRATION.md — trading depot site derivation (track/trading-depot-site)

Depot site derivation with a wagon probe. Unblocks the R2-5 live
probe: `plan_depot` needed candidate site dicts and nothing produced
them. This track delivers the probe + wrapper + offline tests only.
It does NOT wire anything into the daemon or planner, does NOT run
against any live fort, and does NOT change `depot_site_ok` /
`plan_depot` semantics.

Status: **code complete, offline-verified only.** The Lua probe has
never executed (no Lua interpreter exists on this VM; see §5). The
live-proof bar in §4 is the coordinator's job.

## 1. What changed, per file

New files only — no existing file was modified (`git status` shows
three untracked files; `trading.py`, `placement.py`, `daemon.py`,
`actions.py` are untouched).

- **`src/dfagent_harness/lua/probe_depot.lua`** (new, ~340 lines) —
  the probe. One RPC call checks many candidate 5x5 rects and
  returns per-rect: `free` (+ `problems`), `inside` (+
  `outside_tiles`), `edge_distance`, `parking_free` (+
  `parking_side`), `near_stockpile` (+ `stockpile_distance`),
  `blocks_corridor` (+ `corridor_distance`), `wagon_accessible` (+
  `wagon_path_length`, `wagon_capped`). PARAMS: `rects` (array of
  `[x,y,z]` top-left corners), `stockpile` (`[x,y,z]` or nil),
  `corridor` (`[[x1,y1,z1],[x2,y2,z2]]` or nil), `max_steps`
  (optional, default 120000 BFS expansions). Prints one JSON object
  via the usual `pcall` + `dfh_print(result)` convention; on error
  `{ok=false, probe='depot', error=...}`.
- **`src/dfagent_harness/depot_probe.py`** (new, ~330 lines) — the
  Python wrapper. `probe_depot_sites(client, rects, *,
  stockpile_pos=None, corridor=None, max_steps=None, timeout=30.0)`
  runs the probe once via `actions._run_helper`, assembles the
  candidates, ranks them, and returns `{"candidates", "sites_checked",
  "legal", "map"}`. `plan_depot_from_probe(client, state, rects, ...)`
  feeds the ranked candidates to `trading.plan_depot` and returns
  `{"plan", "candidates", "sites_checked", "legal"}`.
  `assemble_candidates(probe)` (pure) and
  `rank_depot_candidates(candidates)` (pure) are separately testable.
  `rects_from_placement_sites(sites)` extracts 5x5 rect corners from
  `placement.find_sites` output. `DepotProbeError(ValueError)` is
  raised for a failed or malformed probe; transport failures
  (`DFHackError`, non-object JSON) propagate unchanged.
- **`tests/test_depot_probe.py`** (new, 42 tests) — offline tests
  over canned probe output with a `FakeClient` (same shape as the
  `FakeClient` in `tests/test_actions.py`). Covers: assembly of all
  gates, a missing gate refusing as unknown, wagon path present vs
  absent vs BFS-capped, ranking order (legal first, then edge
  distance, then stockpile distance; illegal fewest-refusals first),
  `plan_depot_from_probe` buildable / no-legal-site, input
  validation, transport-error propagation, `rects_from_placement_sites`,
  and a 25-case malformed-input table for the probe JSON consumer
  (non-dict, missing keys, wrong types, negative coords — per the
  repo's malformed-input test rule).
- **`INTEGRATION.md`** (this section).

### Fail-closed rules (both layers)

- Lua: a tile the probe cannot classify is blocked, never passable;
  an out-of-bounds rect reports `inside = nil` (unknown), never
  assumed; a BFS that hits `max_steps` reports `wagon_accessible =
  nil` (unknown), not false; `stockpile` / `corridor` nil in PARAMS
  means those gates are nil (unknown), never assumed near/clear.
- Python: a gate key missing from a site becomes `None` (unknown →
  refused by `depot_site_ok`); a gate with the wrong type, a bad
  position, or a malformed envelope raises `DepotProbeError`
  (absence is unknown, corruption is an error); empty rects raise
  `ValueError` (probing nothing answers nothing).

## 2. Wagon-passability rules (what the flood-fill implements)

Source: DF wiki **"Wagon"** and **"Trade depot"**, read from the
local DF wiki export (`~/workspace/df-wiki-export/dfq.py`, 2026-11-29)
— the same export `docs/TRADING.md` cites. The movement rules are
the classic ones applying to 0.47 as well as v50.

- A wagon has a **3x3 footprint**. The flood-fill walks wagon
  CENTERS; a center is passable only when its whole 3x3 is
  passable (the depot-access screen shows only the center line of
  Ws; a 3-wide path shows as 1-wide). Start nodes are the passable
  centers in the 1-tile ring around the depot rect; the goal is any
  center within 1 tile of the map border (its 3x3 touches the edge).
- **Passable tile shapes** (from `df.tiletype.attrs`, same read as
  `probe_site.lua`): `FLOOR`, `PEBBLES`, `RAMP`, `RAMP_TOP`, `SHRUB`,
  `SAPLING`, `TWIG` (small plants are crossable, per the wiki).
  Everything else blocks: `WALL`, `TREE` (trunk), `BOULDER`,
  `STAIR_UP/DOWN/UPDOWN` (all stairs blocked — the down-stair-with-
  hatch-cover exception is NOT modelled, conservative), `BROOK_BED` /
  `BROOK_TOP`, `EMPTY` (open space), `FORTIFICATION`.
- **Water/magma**: `designation.flow_size > 0` blocks (same read as
  `slice.lua`).
- **Trees**: any plant with `tree_info` set blocks its footprint
  tiles (same classification as `probe_plants.lua`). Shrubs/grass do
  not block.
- **Buildings**: ANY building tile blocks, including workshops. The
  wiki allows passable buildings (workshops, restraints), so this is
  deliberately conservative: a route through a workshop is missed,
  never falsely approved. Traps, doors and statues are buildings, so
  they are covered by the same rule. Stale building occupancy (a
  deconstructed building's flag) does NOT block the wagon path
  (no physical obstacle) but DOES block the `free` check, because
  `constructBuilding` refuses such a tile (same rule as
  `probe_site.lua`).
- **Minecart tracks**: the tiletype name contains `"Track"`
  (`tostring(df.tiletype[tt])`, same enum read as
  `probe_jobs_at.lua`'s `df.job_type` read). If the name cannot be
  read the tile is blocked.
- **Z-levels**: up a ramp when the wagon stands on a `RAMP` tile
  with a 3-wide ramp line through it (either direction) and the tile
  above is `FLOOR` / `PEBBLES` / `RAMP_TOP` with a passable center;
  down a ramp when standing on the `RAMP_TOP` hole over a `RAMP`
  tile with a 3-wide line below (wiki: "a ramp that is at least 3
  tiles wide").
- **Parking**: a free 3x4 rect on any side of the 5x5 (north/south
  3-wide x 4-deep, east/west 4-wide x 3-tall), checked with the same
  five free layers as `probe_site.lua` (shape, stale occupancy,
  plants, units, overlapping buildings). First free side wins.
- **Inside**: every tile's `designation.outside` false (the same
  read `probe_site.lua`'s cover summary uses).
- **Edge distance**: `min(x, y, x_count-(x+5), y_count-(y+5))` for
  the rect; `depot_site_ok` enforces >= 10.
- **Near stockpile**: Chebyshev distance from the rect centre to
  `PARAMS.stockpile` <= **20 tiles** (`NEAR_TILES`). A judgement
  call, not a doc number — TRADING.md says "near" without a
  distance. The Python module mirrors it as
  `NEAR_STOCKPILE_TILES = 20`; keep the two in sync.
- **Blocks corridor**: any rect tile within **1 tile** of the
  corridor centreline segment (the 3-wide corridor band). Also a
  judgement call; same reasoning as above.

### Known limits (all fail closed — see §1)

- **3x2 diagonal ramp tunnels are NOT modelled.** The wiki says
  wagons can climb them with parts clipping inside walls. A depot
  whose only wagon route is such a tunnel is refused by this probe,
  never falsely approved.
- **Drained murky-pool / river floors are NOT detected.** They look
  like ordinary floor to this probe. Rare on a wagon route; the live
  caravan is the arbiter.
- **The natural-land edge-spawn rule is NOT modelled.** Wagons will
  not appear on non-natural surface tiles at a map edge (e.g. a
  "bridge to nowhere"). Edge-reached is any border tile; the live
  caravan is the arbiter.
- **DFHack exposes no wagon-path query.** `dfhack.maps.canWalkBetween`
  is dwarf pathfinding (1-wide, stairs allowed) and cannot prove a
  wagon route — that is why the flood-fill exists. If a future
  DFHack adds one, the probe should prefer it and keep the
  flood-fill as a cross-check.
- The `free` check duplicates `probe_site.lua`'s five layers
  (helpers are standalone chunks); keep the two in sync.

## 3. Wiring the coordinator must do

Do NOT wire this in this track. The coordinator's steps:

1. **Candidate rects.** In the daemon (or a planner rule consuming
   the trading cache), call `placement.find_sites(client,
   kind="depot", width=5, height=5, centre=..., surface_z=...,
   from_pos=..., ctx=ctx)` — it returns verified-free 5x5 rects
   near the fort centre, scored. Extract corners with
   `depot_probe.rects_from_placement_sites(result["sites"])`.
   `ctx` is the `placement.ScoreContext` from
   `build_score_context(state, ...)` (daemon `_derive_sites` /
   `get_placement` already build it).
2. **Stockpile position.** `ctx.stockpiles` (derived from the
   state's buildings section, which carries Stockpile rects)
   holds every stockpile. The coordinator names the trade stockpile
   (the one holding trade goods) and passes its centre as
   `stockpile_pos`. If no trade stockpile is known yet, pass `None`:
   every site is then refused (fail closed) until one is named —
   do NOT guess a stockpile.
3. **Corridor.** `ctx.entrance` is the planned fort entrance and
   `ctx.centre` the fort centre. Pass
   `corridor=[list(entrance), [centre_x, centre_y, depot_z]]`.
   If the entrance is unknown, pass `None` (refused until known).
4. **Plan.** `out = depot_probe.plan_depot_from_probe(client, state,
   rects, stockpile_pos=..., corridor=...)`. The `state` is the
   observe state (stocks + buildings sections), the same shape
   `trading.plan_depot` already takes. The natural home for this
   call is `daemon._compute_trading` (`daemon.py` ~line 2840),
   where the comment at ~line 2860 says the depot decision needs
   exactly this derivation — or the planner rule that consumes the
   trading cache. Either way, the result belongs in the trading
   cache / snapshot Trade section next to the buy list, so
   `plan_depot`'s refusals are visible to the model.
5. **Build.** When `out["plan"]["buildable"]` is true:
   `actions.build_depot(client, tuple(out["plan"]["site"]["pos"]),
   material=out["plan"]["material"]["stock"])`. `build_depot`
   re-probes the 5x5 free check and the material, places via
   `act_build.lua` (type `TradeDepot`), and waits for the
   `ConstructBuilding` job — see `actions.py` ~line 1335 and
   `TRADING.md` §8.1. Exactly one depot is ever built;
   `plan_depot` refuses when a `TradeDepot` already exists.

## 4. Live-proof bar (coordinator, on the scratch fort)

None of this is done yet. The bar, in order:

1. **Probe runs.** Run `probe_depot.lua` against the scratch fort
   (via `probe_depot_sites` with rects from `find_sites`, or a
   scratch RPC call): expect `{ok: true, probe: 'depot'}` with one
   site entry per rect and every gate populated (no `null` where
   the stockpile/corridor were supplied). An `ok: false` result
   carries the Lua error string — fix the Lua, do not work around
   it in Python.
2. **Site derived live.** `plan_depot_from_probe` returns a plan
   with `buildable == true` on the scratch fort: a legal site
   exists, no depot exists yet, and a material is available.
   Record the site pos, `wagon_path_length`, `parking_side`, and
   `edge_distance` in the coordinator log.
3. **Build.** `build_depot` places the depot at the planned pos
   and the `ConstructBuilding` job completes (depot present in the
   buildings section afterwards). This is the R2-5 unblock.
4. **Wagon path is real.** The flood-fill is an approximation (§2
   limits). Two checks: (a) cross-check the reported path against
   the in-game depot-access screen for the built depot
   ("depot accessible" shown); (b) the eventual caravan arrival
   (R2-5 probe) — a wagon reaching the depot is the final proof the
   flood-fill is right, and a bypass is proof it is wrong. If the
   caravan bypasses, re-probe and compare the reported
   `wagon_path_length` / route against the map before changing the
   flood-fill.
5. **Spot-check the blockers (cheap, worth doing).** On the scratch
   fort, confirm the probe reports `wagon_accessible == false`
   for a rect whose only approach crosses a trap, a stair, and a
   minecart track respectively (place each, re-probe, remove). The
   track case matters most: the `"Track"` tiletype-name check is
   the least certain API read in the probe.

## 5. Verification done on this track (offline only)

- Full offline suite, exact AGENTS.md invocation (ignore
  `*_live.py`, deselect the six live classes by name):
  **2207 passed, 2 skipped, 13 deselected, 232 subtests passed**
  in ~149s. `tests/test_depot_probe.py` alone: **42 passed**.
- `ruff check` on the two new Python files: **clean**.
- No live game, daemon, M1 driver, RPC, `generate_scenario`, or
  `screen_seeds` was run. The Lua file was **not executed**: no Lua
  interpreter exists on this VM (no `lua`/`luajit`/`luac`, no
  `lupa`), so the only Lua check was a bracket/keyword balance
  pass (braces/parens/brackets balanced; `end` count matches
  `function`+`if`+`for`+`while`; `then` matches `if`+`elseif`).
  Treat the first live run (§4 step 1) as the Lua syntax check.
- Pre-push self-review gate (AGENTS.md): this track does not push.
  The gate still applies to the coordinator's push of this work:
  re-read the diff as a critic before pushing. Self-review notes
  from this track: (a) the `and/or` Lua idiom was caught and fixed
  for `site.inside` (a real `false` must not collapse to `nil`);
  (b) `assemble_candidates` converts gate type errors to
  `DepotProbeError` but lets position errors raise raw `TypeError`
  / `ValueError` — both are `ValueError`-family for callers, and
  the tests pin the behaviour; (c) `probe_depot_sites` calls
  `depot_site_ok` a second time to count legal sites — wasteful
  but harmless, and it keeps the count derived from the same
  verdicts the ranking used.

## 6. Findings for the coordinator (no behaviour changed)

No bug was found in `depot_site_ok` / `plan_depot` — per the task,
nothing there was changed. Three design notes, for the coordinator
to decide (not this track):

1. **Chicken-and-egg on the trade stockpile.** `depot_site_ok`
   requires `near_stockpile == True`, so a fort with no trade
   stockpile yet can never get a buildable depot plan. That is the
   intended fail-closed posture, but it means the trade stockpile
   must be created (and named to the probe) before the depot plan
   can succeed. If the intended flow is "depot first, stockpile
   after", `plan_depot` needs a deliberate relaxation — not a
   silent one here.
2. **No wagon re-check at build time.** `build_depot` re-probes
   the 5x5 free check and the material, but it does not re-check
   wagon access. If the fort changes between plan and build (a
   trap built on the route, a door installed), the depot could be
   built inaccessible. Consider re-running the probe (or at least
   the wagon leg) inside `build_depot` before placing, or document
   that the plan must be fresh.
3. **Ranking tie-break is a judgement call.** Legal sites rank by
   edge distance ascending (shortest wagon haul), then stockpile
   distance, then position. Nothing in TRADING.md orders legal
   sites; the alternative (closest to the stockpile first) is
   equally defensible. If the first live depot ends up in an odd
   spot, this is the knob.

## 7. Follow-ups

- Live-proof bar (§4) on the scratch fort; then the R2-5 live
  probe (caravan reaching the depot).
- If the track-name check (§4 step 5) fails, fix the minecart-track
  detection in the probe — do not weaken the tile test to pass.
- `NEAR_TILES = 20` and the 1-tile corridor band are tunable
  judgement calls (§2); revisit if live sites rank oddly.
- The flood-fill's 3x2 ramp-tunnel and drained-pool gaps (§2) are
  accepted limits; only revisit if a live caravan bypasses a site
  this probe approved.
# INTEGRATION.md — per-item value read (track/trading-value-read)

## Summary

The trading sell list is unblocked at the code level: the per-item
value read now exists as a Lua probe (`probe_item_values.lua`) plus
a pure Python module (`valuation.py`) that parses it, cross-checks
it against the DF value formula, and groups it into exactly the
goods `trading.build_sell_list` consumes. Nothing here is wired
into the daemon, planner, or sell list — that is the coordinator's
step, spelled out below. Nothing in `trading.py` was changed.

## 1. Research findings

### How DF values an item (0.47.05)

From the wiki's "Item value" page (DF2014, local DF wiki export):

```
final = floor(base x material_mult x quality_mult) + quality_bonus
        + sum(decoration values)
```

- **Base value** is the form's value (mug/goblet 10, statue 25,
  block/bar 5, log/stone 3, seed/drink 1, plant/meat/fish 2,
  cloth 7, cut gem 20). SIZE-dependent forms: melee weapon
  `SIZE/50 + 1` (doubled with EDGE attacks), ammo `SIZE/200 + 1`
  per unit, armor 5 paired / 10.
- **Material multiplier** is the raw's `MATERIAL_VALUE` (wood 1,
  copper 2, iron/silver 10, steel/gold 30, adamantine 300, ...).
- **Quality** (the table on the DF2014 page): none x1 +0,
  well-crafted x11/10 +3, finely-crafted x6/5 +6, superior x4/3
  +10, exceptional x3/2 +15, masterful x2 +30, **artifact x20
  +300**. All integer math, rounded down at each step.
- **Decorations**: base 10 each (20 for gems) x decoration
  material x decoration quality (+bonus). Ammo/bolt decoration
  totals are divided by 30 before multiplying by stack size.
- **Prepared meals** use a special formula (base 1 x main
  ingredient material x meal quality + bonus, plus the average
  of each ingredient kind's base x material x mincing quality,
  all x stack size). The wiki's worked example — 11 mussel
  roasts = 88☼ — is a test in `tests/test_valuation.py`.

**Discrepancy flagged, not resolved offline:** the older 23a/40d
wiki pages give a different quality table (x2/x3/x4/x5/x12,
artifact x120). The DF2014 page gives the table above and its
edit history says it was confirmed against disassembly. The
live-vs-estimate check (`value_match` on every normalised
record) is the arbiter: if quality items mismatch live, the
table — not the live read — is wrong. Do not "fix" it by
editing the live value.

### What DFHack exposes

- **`dfhack.items.getValue(item)`** — "Calculates the Basic Value
  of an item, as seen in the View Item screen" (DFHack Lua API,
  0.47.05-r6). **The direct per-item value read exists.** It was
  never missing; it was never *emitted per item*.
- **`dfhack.items.getItemBaseValue(type, subtype, material,
  mat_index)`** — base value for a type+material.
- **`dfhack.items.checkMandates(item)`** (true = free from
  mandates), **`canTrade(item)`**,
  **`canTradeWithContents(item)`** — the mandate/tradability
  flags, straight from DFHack.
- **No `dfhack.items.getWeight`** in 0.47.05 (checked against
  the 0.47.05-r6 Lua API and `strings` on `libdfhack.so`).
  `df::item` does have `calculateWeight`/`getBaseWeight`
  vmethods and a `weight` field (symbols present in
  `libdfhack.so`), so the probe tries `it:calculateWeight()`
  then `it.weight`, pcall-guarded, and records `weight_source`.

### What the observe layer already collected (the actual block)

- `stocks.lua` emits only aggregated `by_type` counts and a
  `by_material` breakdown — **no per-item records, no value, no
  weight, no quality**. `wealth.lua` calls `getValue` but only
  as a fortress total.
- `daemon._compute_trading` therefore leaves `sell` None with
  an explicit `sell_status` ("wealth.lua emits totals only").
- `trading.build_sell_list` itself is complete and fail-closed:
  it refuses (never guesses) any good with no value, no weight,
  or no count. No bug found in it — see §5 for the two
  follow-ups that are *not* bugs in it.

So the block was never "no value read exists". It was "no probe
emits the read per item, and nothing feeds `build_sell_list`".

### What is computed vs read

- **Read live (authoritative):** `value` (`getValue`),
  `base_value` (`getItemBaseValue`), `quality`, `weight`,
  `material_value` (matinfo decode), flags, container state.
- **Computed in Python (cross-check only):** the formula
  estimate from `base_value`/`material_value`/`quality`/
  `decorations`/`stack_size`. It never overwrites the live
  value. A mismatch is a signal, not a correction.
- **Not collected / not computable offline:** meal ingredient
  lists (the item struct does not expose them in an obvious
  way — meals will estimate low; live value stands); gem-vs-
  plain decoration base (20 vs 10 — the improvement struct
  fields for it are unverified, so the estimator prices every
  decoration at base 10 and flags the mismatch); whether
  `getValue` returns the whole stack or one unit; whether
  `getItemBaseValue` returns pure base or base x material;
  which weight read (`calculateWeight` vs `weight` field)
  gives the stack weight. All five are live-proof questions
  (§4), not guesses baked into the code.

## 2. What changed per file

- **New `src/dfagent_harness/valuation.py`** (pure, no RPC):
  `compute_unit_value` / `compute_stack_value` (wiki formula),
  `compute_meal_value` (wiki meal formula), `estimate_value`
  (formula over a probe record, None when any input is
  missing), `normalise_item_record` (strict validation +
  `estimated_value` + `value_match`), `parse_item_values_probe`
  (probe JSON -> records; mirrors `trade_screen.
  parse_caravan_dump`), `material_kind` (matinfo token ->
  coarse kind the elf filter / flux refusal read),
  `category_for_type` (DF type -> sell-list category),
  `to_sell_list_goods` (per-stack records -> `build_sell_list`
  goods: value/weight are **group totals**, count is total
  units; `value`/`weight` None pass through so the sell list
  refuses them with its reason instead of dropping them).
  `BASE_VALUES`, `QUALITY_MULTIPLIERS`/`QUALITY_BONUSES`,
  `FLUX_STONE_IDS`, `CONTAINER_TYPES`, `TYPE_CATEGORIES`.
- **New `src/dfagent_harness/lua/probe_item_values.lua`**:
  walks `IN_PLAY`, reuses the `stocks.lua`/`wealth.lua`
  trader-held exclusion (copied, attributed) plus the
  `wealth.lua` abstract-artifact exclusion, emits one record
  per stack (`id, type, subtype, name, material, mat_type,
  mat_index, material_value, quality, stack_size, value,
  base_value, weight, weight_source, artifact, foreign,
  on_ground, in_container, empty, can_trade, mandated,
  container_material, decorations`). On-ground items are
  included (a mug on the workshop floor is sellable) with
  `on_ground` flagged. On-demand only, like `wealth.lua` —
  never per-tick. Follows the `probe_plants.lua` JSON
  convention (`pcall` wrapper, `result`, `dfh_print`).
  No Lua interpreter exists on this VM, so the probe has had
  no offline syntax check — the live run is its first parse
  (a syntax error fails the chunk load, not silently).
- **New `tests/test_valuation.py`** (112 tests): hand-computed
  formula values (plain, all five quality levels, artifact,
  decorated, gem-decorated, ammo ÷30, stacks, zero-base,
  wiki meal example 88☼), formula validation, estimate
  presence/absence, malformed-input tables for
  `normalise_item_record` (non-dict, missing keys incl. the
  missing-`value`-key case, wrong types, negative/ out-of-
  range values), malformed probe payloads, `material_kind` /
  `category_for_type`, grouping (sums, quality split,
  unvalued/unweighed pass-through, flags, banned tokens),
  and an end-to-end test feeding probe goods into the real
  `build_sell_list`.
- **Nothing else touched.** No changes to `trading.py`,
  `observe.py`, `daemon.py`, `trade_screen.py`, `materials.py`,
  or any doc.

## 3. Wiring the coordinator must do

1. **Deploy the probe.** Run `probe_item_values.lua` on demand
   (same path as `wealth.lua` / `run_caravan_dump` — a
   `run_lua_json` call through `observe._load_lua`, or a new
   `observe.run_item_values_dump` mirroring `run_caravan_dump`;
   do not add it to `FAST_SECTIONS` — it is a per-run /
   per-caravan read, like wealth).
2. **Parse + group.**
   `records = valuation.parse_item_values_probe(probe_json)`;
   `goods = valuation.to_sell_list_goods(records,
   banned_tokens=trade_screen.ELF_BANNED_TOKENS)`.
   The `banned_tokens` argument is what makes
   `contains_banned` real; without it every good reports
   `contains_banned: False` and the elf filter still catches
   banned *materials* (it reads `material` directly) but not
   banned *contents*.
3. **Feed the sell list.**
   `trading.build_sell_list(state, goods, race=race)` — then
   put the result in the trading cache where `sell: None`
   sits today (`daemon._compute_trading`), replacing the
   `sell_status` string. The assembler Trade section already
   reads `trading["sell"]` when present.
4. **Do not change the value/weight contract.** `value` and
   `weight` in each good are group totals; `count` is total
   units; density = total value / total weight. If the live
   proof shows `getValue` is per-unit, the fix belongs in
   `to_sell_list_goods` (multiply by `stack_size`), not in
   `build_sell_list`.

## 4. Live-proof bar

Run the probe on the live fort and check, in order:

1. **Probe parses.** `ok: true`, `total` ≈ the `items`
   `total_stacks` from `stocks.lua`, `valued` ≈ `total`
   (any `unvalued` > 0 needs a reason, not a shrug).
2. **A known item's value matches the game.** Pick a plain
   item whose value the game shows (trade screen / stocks
   screen / view-item screen, e.g. a copper goblet: base 10
   x copper 2 = 20☼) and confirm the probe's `value` equals
   it. Then a quality item (a well-crafted copper goblet
   should read 25☼ on the DF2014 table, 40☼ on the old
   table — whichever the game shows settles §1's discrepancy
   and the `value_match` flag will say which).
3. **Stack semantics.** A stack of N identical units (e.g.
   5 plump helmets): if `value` is N x the unit value, it is
   a stack total (as assumed); if it equals one unit, the
   grouping must multiply by `stack_size`.
4. **Base-value semantics.** A copper goblet's `base_value`:
   10 means pure form base (as assumed), 20 means material
   is already included (then the estimator must divide it out
   or stop using it).
5. **Weight read.** Compare `weight`/`weight_source` for a
   single mug vs a stack of 10 bolts: the sane read scales
   with the stack and is positive. If `calculateWeight`
   returns a container's contents weight or a per-unit
   weight, the grouping contract in §3.4 must be adjusted
   to match — and `build_sell_list`'s density is only
   meaningful if value and weight cover the same units.
6. **Sell list end to end.** With the cache wired, the Trade
   section shows a non-empty sell list whose top good's
   density equals its value/weight, and every refused good
   carries a real reason. A known flux stone (if the fort
   has calcite/dolomite/limestone/marble) must land in
   `never_sell` with "flux stone is kept for steel".

## 5. Follow-ups (not done here, deliberately)

- **`can_trade: False` has no refusal slot.** `to_sell_list_goods`
  passes `can_trade` through on each good, but `build_sell_list`
  / `trade_screen.sellable` do not read it — a good DFHack says
  cannot be traded would still be listed as sellable. Fix:
  refuse `can_trade is False` in `sellable()` (one line), or
  filter such goods before `build_sell_list` in the wiring.
  Until then the coordinator must filter them.
- **`last_tool` / `last_seeds` are always False.** The value
  probe cannot know them; they need a separate derivation
  (workshop/tool census, grown-crop seed census). The reserves
  in `build_sell_list` cover food/drink/wood/cloth/leather, not
  these.
- **Gem decoration base (20 vs 10).** The estimator prices all
  decorations at base 10; a gem-studded item will show
  `value_match: False`. Live work must find how to tell a gem
  improvement from the struct (improvement type? material
  flags?) and teach the probe to emit `gem: true`.
- **Meal ingredient decomposition.** If `item_foodst` carries
  ingredients, the probe should emit them so meals estimate
  correctly; until then meals estimate low by design.
- **Inorganics kind.** `material_kind` maps every `INORGANIC:`
  token to `"stone"` except flux ids (metal/gem ids are not
  distinguished). This is behaviorally benign — stone, metal
  and gem are all elf-safe and non-flux — but a future pass
  could map metal/gem ids for a prettier `material` field.
- **Container-mixed groups.** Stacks of one good held in
  different containers group together and the good takes one
  `container_material` (the first sorted token). The elf filter
  then refuses the whole group on a banned container even when
  only some units sit in it — fail-closed, but coarse. Splitting
  groups by container would fix it.
- **Wealth double-count check.** Once the sell list consumes
  per-item values, `wealth.lua`'s total should equal the sum
  of probe values over the same exclusion set; a mismatch
  would mean the two walks disagree (e.g. on-ground handling).

## 6. Pre-push self-review (gate, this track)

Re-read the full diff as a critic before committing: every
function taking untrusted input (probe JSON, records, goods)
validates types via `_require_*` and raises loudly; error
paths end in refusal/ValueError, never a guessed value; no
duplicated blocks (the trader-held walk is copied from
`stocks.lua` with attribution, as `wealth.lua` already does —
the three copies are the repo's existing pattern, not new
duplication); no stale comments or docs (the "COIN 0" and
"WEAPON 10" table rows were removed rather than left wrong);
no new public endpoint, so no endpoint test is owed. One
finding during review — a container group whose first stack
was empty and a later stack unreadable stayed `empty: True`
— was fixed fail-closed (unknown emptiness counts as not
empty) and re-tested. No issues remaining.

## 7. Gates

- Offline suite (exact AGENTS.md invocation): **2278 passed,
  2 skipped, 13 deselected, 232 subtests passed** (includes
  the 113 new valuation tests).
- Ruff: `ruff check` clean on the new files (see final report).
- Live proof: **not done, not claimed** — this track is
  offline-only by design; §4 is the coordinator's bar.

---

# INTEGRATION.md — VG-35b: game-suspended workshop construction (track branch)

- **Base:** `c8ab1ad` (= `origin/main` at track start), worktree
  `vg35b-suspended-construction`, branch
  `track/vg35b-suspended-construction`. No live game touched: offline
  only, no SSH to Mikey's machine, no DF/daemon started, no M1 driver.
- **Gap:** VG-35b (gap register row 255, OPEN). Evidence: the VG-35
  attempt-3 evaluation (2026-11-30 ~19:09 UTC, audit
  `docs/vg35-suspend-resume-audit.md` §4.2) — the game suspended
  construction job #5953 itself (first observed tick 246975, event
  7712, 'Could not find path'); rule 1e2 is designed to ignore a
  suspended construction, so the rule, the resume map and the gather
  gate all stayed silent, the planner kept designating gather (263
  unassigned GatherPlants, 978 `job_stuck` events), the diagnoser
  journaled the suspension once and never its clearance, and nothing
  in the loop ever resumes it.
- **Investigation status at track start (settled 2026-12-01
  ~04:47–04:52 UTC):** (a) SETTLED — autounsuspend did NOT clear
  #5953 (no 'autounsuspend' string in any DFHack init file, live
  repeat list EMPTY); (c) SETTLED — the game suspended the
  construction, then Logem CANCELLED it (events.jsonl seq 13323 tick
  244455 "The dwarves suspended the construction of Craftsdwarf's
  Workshop", seq 13326 tick 246975 job_cancelled "Logem cancels
  Construct Building" at [104,100,175]); #5953 was CANCELLED, not
  unsuspended, so #23's completion needs a NEW construction job from
  an unknown actor. (d) SETTLED for the loop path — no resume_job
  anywhere (ZERO resume_job decisions ever; zero journalctl matches).
  (b) OPEN — no jobs-list history source exists (world.db snapshots
  are current-state only), so a second ConstructBuilding job at
  [104,100,175] after tick 246975 cannot be checked from the record.

## The proof bar (from the audit §4.2) and how this track meets it

> A game-suspended `ConstructBuilding` job is journaled as a distinct
> blocked state within one planner tick of the flag appearing (not only
> as a one-off `job_stuck` diagnosis), and the harness either resumes
> it once a path exists (resume gated on the diagnoser's cause
> clearing — resuming without a path changes nothing) or records the
> abort visibly.

1. **Distinct journal kind.** `Daemon._diagnose_suspended_jobs`
   (`src/dfagent_harness/daemon.py:4546`) now journals a suspended
   `ConstructBuilding` diagnosis as `construction_suspended` instead
   of the generic `job_stuck` (any other stuck job still journals as
   `job_stuck`). The detail carries the job id, the workshop building
   id, the position, and the cause — the verdict for a suspended
   construction now carries `pos` and `building_id` fields
   (`src/dfagent_harness/suspended_job.py:407`
   `_building_for_construction`, center match first, footprint
   fallback, None for an orphan). The diagnoser fires the suspended
   cause at any age on first observation, and the daemon calls it
   once per planner tick before deciding, so the row lands within one
   planner tick of the flag appearing (same tick the flag is first
   read in a collect).
2. **Clearance / abort rows.** The diagnoser tracks suspended
   constructions until they end
   (`SuspendedJobDiagnoser.suspended_construction_clearances`,
   `src/dfagent_harness/suspended_job.py:779`): a flag-clear while
   the job still exists is a `resumed` clearance; a job leaving the
   jobs list is a `gone` clearance. The daemon journals them
   (`_journal_construction_clearance`,
   `src/dfagent_harness/daemon.py:4601`) as
   `construction_suspended_cleared` (flag cleared; or job gone with
   the building still standing and no cancel text — the
   `_wait_construction` convention: job gone + building remains =
   done) or `construction_suspended_aborted` (job gone + a bus
   `job_cancelled` naming the Construct Building job — the audit's
   event shape, "Logem cancels Construct Building", matched on
   "construct building", not bare "cancels", so a "cancels Construct
   Slab" cannot abort a workshop's clearance — or job gone with no
   building at its position). The cancel signal is read from the
   daemon's bus-event window (the last 200 events, passed to the
   diagnoser call in `_planner_tick`), because the cancel
   announcement and the job's disappearance may land on different
   ticks.
3. **The planner does not stay silent.** New rule 1e3
   (`src/dfagent_harness/planner.py:1208`, `survival.
   suspended_construction_actions`,
   `src/dfagent_harness/survival.py:903`): one decision per
   game-suspended construction job. While the cause persists it is a
   visible blocked decision (action `log`: a decisions-table row,
   never executed as a game action, never consuming an action slot),
   naming the job, its building, its position and the cause, once per
   suspension (the Planner holds `_suspended_construction_logged`,
   pruned each tick to jobs still suspended, so a cleared suspension
   re-logs if it suspends again; a failed jobs collect prunes
   nothing). When the reachability probe says a path exists again —
   the job id is in `suspended_reachable` — the rule emits a
   `resume_job` decision (goal key
   `needs:construction-suspended-resume:{job_id}`, kwargs job id
   only: the game suspended it, so no unit owns it for planner
   bookkeeping). The resume check outranks the already-logged
   skip: a suspension logged on tick N still resumes when the
   probe reads reachable on tick N+1 — checking `logged` first
   would strand it forever (gate fix on 85444ba, pinned by
   `test_resumes_when_logged_and_reachable` /
   `test_no_decision_when_logged_and_not_reachable`).
   Unknown state never resumes.
4. **No blind resume, ever.** The resume gate is the diagnoser's
   cause clearing in its only observable form: a path exists again.
   The live signal for that is `probe_site.lua`'s reachability
   check (`dfhack.maps.canWalkBetween` from the able dwarf to the
   site centre — the probe the placement system already uses, and
   the same check whose absence the probe notes as "construction
   suspends with 'Could not find path'"). The gate itself is
   implemented and offline-proved in the planner (decide/tick take
   `suspended_reachable`); the daemon does NOT pass it yet — the
   probe wiring is the live follow-up below. Until then the live
   loop logs the block and the resume stays a model decision via the
   diagnoser's suggestion, which already names `resume_job`.
5. **The 1e3 resume never pollutes the construction map.**
   `Planner.tick` routes suspend/resume outcomes by the exact 1e2
   goal keys only (`needs:construction-suspend:` /
   `needs:construction-resume:`) — the old
   `startswith("needs:construction-")` would have claimed the 1e3
   resume key for the map, since it shares the prefix. A
   game-suspended job was never ours, so it must not land in a map
   whose resume trigger is "no construction pending". `status()`
   gains `game_suspended_constructions`
   (`src/dfagent_harness/planner.py:3295`): the count of
   game-suspended constructions whose block is journaled, for the
   live-proof watch.

## Deliberate non-changes (decisions, not oversights)

- **The VG-35 gather gate is NOT extended to suspended
  constructions.** It reads the pending (unsuspended) list only, and
  stays that way. A suspended construction cannot be taken at any
  boundary, so gather jobs do not compete with it; gating gather
  behind a suspension only an outside actor can clear would starve
  the fort in the rule-only live loop (the daemon's planner tick is
  rule-only — there is no model in the autonomous loop to act on the
  block). The gate re-engages the tick the flag clears (pending
  non-empty again). Pinned by
  `test_gather_gate_stays_off_for_suspended_construction`.
- **Rule 1e2 is untouched.** Its silence on a suspended construction
  is by design; rule 1e3 is the voice for that case.
- **No auto-resume in the daemon yet.** Wiring the probe into
  `_planner_tick` is a live-only change (an RPC call per suspended
  construction per tick) and cannot be proved offline; it is the
  follow-up in the live-proof section below, not smuggled into this
  track.
- **An orphan suspended construction** (pos matches no Workshop
  center) is journaled by the daemon as `construction_suspended`
  but gets no planner decision — 1e3 mirrors 1e2's workshop match,
  and an orphaned job is not a workshop to build.

## Verification (offline only)

- Offline suite (the AGENTS.md invocation, `--ignore-glob`
  `tests/*_live.py` + the six live classes deselected by exact
  name): **3458 passed, 2 skipped, 13 deselected, 708 subtests
  passed** (~172 s, after the gate fix below: +2 tests). The 4
  failures in the first full run were the
  two TickTiming/VG36c test doubles stubbing
  `_diagnose_suspended_jobs` with a 1-arg lambda — updated to the
  new 2-arg signature, same stub behaviour.
- Ruff: clean (`ruff check src/ tests/`, pyflakes-only config).
- New tests (31): `tests/test_suspended_job.py`
  `TestSuspendedConstructionClearance` (9: verdict fields, resumed
  / gone clearances, no clearance while still suspended, non-CB and
  never-suspended negatives, re-suspension re-tracks, reset);
  `tests/test_daemon.py` `SuspendedJobTests` (10: distinct kind with
  building id + pos, non-CB still `job_stuck`, no re-journal,
  flag-clear → cleared, cancel text → aborted quoting the text,
  building-stands → cleared/completed, no-building → aborted,
  other-cancel-text does not abort, diagnosis failure does not
  raise); `tests/test_planner.py`
  `DecideSuspendedConstructionTests` (12: blocked log once per
  suspension with job/building/pos, already-logged silence,
  unsuspended silence, orphan silence, non-CB silence, insane
  silence, no resume without reachability, resume when reachable,
  no resume for another job's id, gather gate stays off, plus the
  gate fix: resume when logged AND reachable, silence when logged
  and not reachable) and
  `PlannerSuspendedConstructionTests` (5: tick logs once then
  silent, 1e3 resume does not enter the construction map, prune
  on flag clear, missing jobs section prunes nothing, status
  count).
- Gate fix on 85444ba (coordinator's critic read): the
  `already_logged` skip in `suspended_construction_actions`
  ran before the resume check, so a suspension logged on tick N
  could never resume on tick N+1 even once the probe read
  reachable. Reordered so the resume check comes first; a job in
  `logged` and NOT in `reachable` is still skipped (no re-log).
  Docstring + INTEGRATION.md §3 updated to state the ordering.
  Suite re-run green at 3458 passed (see above); ruff clean.
- Pre-push self-review (read the full diff as a critic, before
  commit): found and fixed (a) a duplicated sentence in the
  `_diagnose_suspended_jobs` docstring; (b) a duplicated
  Workshop-center-match block (`Daemon._workshop_at_pos` now
  delegates to survival's single implementation); (c) a broken
  comment in rule 1e3 ("a suspended boundary" — the "construction
  cannot be taken at any" line was lost in an edit); (d) an
  ungrammatical resume reason ("resume it so an able dwarf holds a
  construction labor can work it"). No other findings: every
  function taking untrusted input (bus event dicts, state sections,
  decide/tick params) validates types and reads malformed input as
  empty/None, never raises over; every error path ends the tick
  (diagnosis/clearance failures are advisory prints, never raises);
  no duplicated blocks remain; no stale comments (the 1e2 routing
  comments were updated to the exact keys); every new behaviour has
  an offline test (the daemon probe wiring is the documented
  exception — it has no offline test because it needs the game).

## Live-proof limitation — NOT provable on this track

The controlled setup for VG-35 attempt 4 is NOT achievable right
now: Logem, the sole citizen, is melancholy/insane as of 2026-12-01
~06:45–06:55 UTC and takes no jobs (LP-26 failed on the restored
10-20 save the same morning — Logem did no work at all for 68k
ticks, then went Melancholy ~06:45 UTC; fall 34 comes when he dies
of thirst; filed as VG-49). The audit §4.1 setup requires him
mid-GatherPlants or mid-PickupEquipment before placing. This track
builds the offline half + the proof design only. The live proof
waits for a working dwarf.

## What the coordinator still needs (live proof, attempt 4)

Precondition (audit §4.1, unchanged): a sane working dwarf —
Logem recovered/sane, or a migrant — verified mid-GatherPlants
(preferred) or mid-PickupEquipment from a live snapshot, never
placed while idle. Then:

1. **Daemon probe wiring (follow-up, not in this track).** In
   `Daemon._planner_tick`, for each game-suspended construction
   (from `survival.suspended_workshop_constructions` on the
   tick's state), run `probe_site` with `from_*` = the able
   dwarf's position and the rect = the workshop's footprint,
   and pass the job ids whose centre reads reachable into
   `planner.tick(suspended_reachable={...})`. One Lua call per
   suspended construction per tick; skip the probe entirely when
   no construction is suspended. Offline gate + tests for it are
   already in this track — only the daemon call is missing.
2. **Attempt-4 run (per §4.1, with the VG-35b case as the abort
   rule).** Place the workshop, verify the ConstructBuilding job
   exists with `suspend` False and Logem not on it, resume the
   loop with a per-tick CB watch (the journal cannot do this:
   the diagnoser journals the suspension once and never its
   clearance — the new kinds now do, but the watch still reads
   the flag from the snapshot every poll). Abort as *invalid*,
   not failed, if the CB job reads suspended at any poll — that
   is the VG-35b case, and the run stops counting toward VG-35.
3. **VG-35b pass evidence (all journaled, all required).** A
   `construction_suspended` event within one planner tick of the
   flag appearing (job id, building id, position, cause); a
   `needs:construction-suspended-blocked:{job_id}` decisions row
   (status `logged`) the same tick, and no second one while the
   suspension persists; then EITHER a
   `needs:construction-suspended-resume:{job_id}` decision `ok=1`
   once the probe reads reachable, with the flag reading clear on
   re-read and the construction completing — OR, if the dwarf
   cancels it, a `construction_suspended_aborted` event quoting
   the "cancels Construct Building" text, with the workshop
   needing a NEW construction job (nothing in the loop re-queues
   it — that re-queue is a separate gap, not this one). Evaluate
   by journal `id` (or wall-time `at`), never by a tick range
   alone — the journal is append-only across rewinds (audit §1).
4. **Open investigation item (b) stays open.** No jobs-list
   history source exists, so whether #23's completion came from a
   second ConstructBuilding job after tick 246975 still cannot be
   checked from the record — that needs a jobs-list history the
   harness does not keep.

## Files changed

- `src/dfagent_harness/suspended_job.py` — suspended-construction
  verdict carries `pos` + `building_id`; diagnoser tracks
  suspended constructions and drains clearances.
- `src/dfagent_harness/daemon.py` — `construction_suspended` /
  `construction_suspended_cleared` /
  `construction_suspended_aborted` journaling; cancel-text and
  building-stands disambiguation; bus-event window threaded in.
- `src/dfagent_harness/survival.py` — `suspended_workshop_
  constructions`, `suspended_construction_actions` (rule 1e3);
  `_workshop_centers` / `_workshop_at_center` factored out of
  `pending_workshop_constructions` (no behaviour change there).
- `src/dfagent_harness/planner.py` — rule 1e3 in `decide()`,
  `logged_suspended_constructions` / `suspended_reachable`
  threading, logged-set prune + update in `tick()`, 1e2-only map
  routing, `game_suspended_constructions` in `status()`.
- `tests/test_suspended_job.py`, `tests/test_daemon.py`,
  `tests/test_planner.py` — 29 new tests (see Verification); two
  pre-existing test doubles updated to the new
  `_diagnose_suspended_jobs` signature.

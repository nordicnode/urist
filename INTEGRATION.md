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

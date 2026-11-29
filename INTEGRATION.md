# INTEGRATION.md — R2-3 suspended-job diagnosis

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

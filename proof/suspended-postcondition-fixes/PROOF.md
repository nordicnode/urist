# Suspended-job + postcondition fixes (LP-5, LP-7)

Track `track/suspended-postcondition-fixes`, base main `c60c2b7`.
VM only. No DF/daemon/scratch started; nothing to tear down.
No merge, no push.

## LP-5 — suspended-job "unknown" (sole-citizen patient/breaking)

Reproduced offline on base: sole citizen Logem, current job
`Rest`, stress category 0, 1 wound → `RecoverWounded`,
`GiveWater` and `ConstructBuilding` all diagnosed `unknown`
("none of the known causes matched").

Root causes, three stacked:

1. `RecoverWounded` had no labor mapping, and `GiveWater` has
   no labor token in 0.47.05 at all (hospital.py) — both fell
   to the labor-less branch.
2. That branch (and the labor branch) required every citizen/
   holder to be **idle** and unavailable. A patient is busy
   `Rest`ing and a breaking dwarf may be busy on a self-care
   job, so the sole-citizen shape fell through to `unknown`.
3. Patient state was not read at all: no cause could name it,
   and `no_worker` would have suggested enabling a labor on
   the patient himself.

Fix (`suspended_job.py`):

- `RecoverWounded -> RECOVER_WOUNDED` in `_JOB_LABOR`
  (grounded in hospital.HEALTHCARE_ROLES; `GiveWater`
  deliberately unmapped — no invented labor).
- `_patient_reason`: current job `Rest` is the positive
  evidence (wound count only annotates; wounds alone never
  block — a minorly wounded dwarf still works).
  `_unavailable_reason` now joins insane/breaking/patient
  instead of naming only one.
- `_blocked_reason`: unavailable AND (idle OR on a self-care
  job Rest/Eat/Drink/Drink2/Sleep/CleanSelf). Busy on a work
  job does not count (VG-34 queue explanation preserved);
  unreadable current-job type does not count.
- Dwarf-side verdict fires when every labor holder is
  blocked, pre-empts `no_worker` when nobody holds the labor
  but every citizen is blocked, and covers labor-less jobs
  when every citizen is blocked. New cause `no_able_worker`
  for the patient-only shape (a sane resting patient is not
  at breaking point); any breaking/insane citizen keeps
  `breaking_point`. Neither is auto-suppressible.
- `probe_candidates` no longer probes paths from a
  breaking-point idle holder (LP-21 insane exclusion
  generalised): probing for him misattributes his stall to
  pathing.
- Behaviour change, deliberate: one blocked idle holder plus
  one able holder busy on work now reads as queue (no
  diagnosis) instead of `breaking_point` — the able holder's
  queue is the explanation. Pinned by test.

After: breaking patient → `breaking_point` naming
"breaking point (stress category 0); patient (resting,
1 wound(s))" for all three job types; sane patient →
`no_able_worker`.

## LP-7 — postcondition count-delta false-fail

Reproduced offline on base: queue brew x1, brews 101+102
before, 101 completes concurrently and 103 lands → counts
2 -> 2 (delta 0) → `fail`, feeding the planner a backoff for
a queue that had landed.

Fix (`postcondition.py`): job-appearance checks judge by
identity, not net count. `_job_delta` computes landed =
max(new matching ids, effective count delta) and cleared =
mirror; effective counts deduplicate valid ids (a duplicated
entry cannot manufacture a second job) and malformed/missing
ids fall back to the delta exactly as before. Applied to
`queue_job` (plain-name and reaction paths unified),
`pull_lever`/`link_lever`, and plant designations
(mark and unmark). Reasons keep the `n -> m (delta d)` form
and append the new/gone matching ids. The M6 shortfall
clause is computed from landed, not delta (asked x3, 2
landed, 2 completed → "1 short", not 3).

Residual, stated: count-only designation checks
(dig/smooth/engrave totals) carry no identity in the state,
so a concurrent completion there still cannot be told from
no-op; downgrading those fails to `unverifiable` would
weaken the verdict, so they are unchanged.

## Tests

20 new test methods (24 subtests in the two files):
LP-5 sole breaking/sane patient × job types, patient
without labor vs able citizen without labor, able holder
rules, self-care vs work-job busy, wounded-idle not patient,
blocked-idle + able-busy queue, malformed patient fields
(wound_count str/bool/negative, wounds non-list, job
str/non-int type/None, idle non-bool), probe-candidate
exclusion; LP-7 concurrent completion for queue (reaction +
plain), count-falls-but-landed, partial landing shortfall,
no-new-id still fails, lever, chop, unmark-with-spawn,
malformed ids (missing/bool/string, duplicate entry,
non-dict entries).

- Focused: `pytest tests/test_suspended_job.py
  tests/test_postcondition.py -q` → **374 passed, 24
  subtests** (354 before the new tests).
- Adjacent: `pytest tests/test_daemon.py tests/test_planner.py
  -q -k "suspend or postcondition or probe or stuck or
  queue_wait"` → **130 passed**.
- Ruff on the four changed files: clean.
- Full offline suite not run (track instruction: focused +
  ruff); coordinator gate to run it. Live proof owed: both
  modules are pure logic over observe state, but per the
  uniform bar a live scratch leg (sole-patient fort diagnosis
  journal row; queue during a sibling completion) is still
  owed before this is called closed.

## Scratch / teardown

No scratch stack was started for this track. Nothing to tear
down.

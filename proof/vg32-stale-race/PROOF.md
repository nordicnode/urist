# PROOF — VG-32 residual: moved-on stale suspend poisons goal with backoff

Track `track/next-open`, base main `914b7c5` (VG-21 merge).
VM only. Main fort Zokunthob (:99/5000/8766, DF pid 8192) never
touched. Scratch stack :98 / RPC 5001 / HTTP 8770, clean base
copy `vg32-clean`, daemon loop-paused, recorded at
`~/workspace/df-agent-harness/scratch/vg32-stale-race/stack.json`.

## Triage

OPEN/IN PROGRESS register rows checked against HANDOVER + code
(register lags): R3-P1-4, LP-8, LP-18, VG-35 already merged;
VG-12 fixed+deployed, live proof needs a fall during backoff;
LP-25/VG-39 diary-blocked; R2-12 pumps / R2-16 justice
remainder / R2-21 breadth are large; R2-27/28/29/30/31/32/35
zero-code design-scale. Highest-value tractable: **VG-32**.

VG-32's original live shape (decisions 1610 #5776, 1863 #5784:
"no job in the world jobs list") was already fixed by the
stale-suspend track (`already_gone` reclassification,
proof/stale-suspend). The residual shape was not: job still
listed, dwarf idle or on a different job. That still failed as
a plain precondition, so `_finish_action` recorded the 180 s
backoff and fed the loop detector a failure — register fix
direction (c), exempt the race from backoff, was never done
for this shape.

## Fix

Positive-evidence only, mirroring `already_gone`:

- `actions.act()` derives tick-start `(unit_id, job_id)` pairs
  from `state.units.citizens[].job.id` (the field the suspend
  rules derive from) and forwards as daemon-owned
  `known_unit_jobs` to `suspend_job` only; model-supplied
  values are popped in `act()`, stripped by the validator
  (`_DAEMON_KWARGS`), and hidden from the catalog.
- `_verify_unit_still_on_job`: citizen present + idle or on a
  different int job + pair in evidence ⇒ `_Fail` evidence
  `{stale_race: True, job_id, unit, current_job_id}`.
  Citizen gone / malformed units / wrong pairing / no state ⇒
  no flag, plain precondition as before.
- `act()` carries `_Fail.evidence` into `result.detail`
  (previously dropped; trade evidence rides the same channel).
- Planner `_finish_action`: `detail.stale_race is True` ⇒ row
  stays an honest failure, but no loop-detector failure feed
  and no `_record_failure` backoff. Rule re-fires next tick on
  the dwarf's current job. No suspend map entry (nothing was
  suspended).

## Live proof (scratch, real jobs)

`bringup.py` + `probe_vg32.py`. Gather box designated through
the harness (49 shrubs marked, 49 GatherPlants jobs). Citizen
5412 Mestthos captured on GatherPlants #116 (state S0); the
moved-on/cancel shape manufactured by DFHack-detaching him
from #116 (job stays listed unclaimed — the shape a game
cancel leaves; stated manufacture, not a natural cancel), he
took GatherPlants #114, game paused, #116 still listed.

- Fixed act: `suspend #116 unit 5412 state=S0` → ok=False
  precondition, `detail={'stale_race': True, 'job_id': 116,
  'unit': 5412, 'current_job_id': 114}`, flag not written.
- Baseline (main-checkout code, same paused state, `--baseline`):
  same failure, `detail={}` — the backoff-poison shape.
- Planner leg (real client, sole-citizen hungry copy of S0,
  hunger 35000 in state copy): tick1 suspend failed,
  `blocked_goals=[]`; immediate tick2 on fresh state suspend
  of current job #114 executed ok, flag read back `True`;
  cleanup resume ok. `VG32-LIVE-OK`.

First bringup attempt wedged scratch DF in an O(n²) shrub-scan
lua (2812 shrubs); stack torn down verified DOWN, scan fixed
to grid buckets, re-brought-up. No main-fort impact.

## Tests

- `TestSuspendStaleRaceVG32` (7 tests, live ids 5776/5784):
  moved-on + idle with evidence flagged; no-state, wrong
  pairing, malformed state units (7-row table), citizen gone,
  model-forged evidence all unflagged.
- Planner: stale-race failure ⇒ no blocked goal, re-fires and
  executes next tick; plain precondition control still backs
  off and does not re-execute.
- Full offline suite (exact AGENTS.md invocation): 8396
  passed, 2 skipped, 13 deselected, 1941 subtests; 8 failures
  all in test_install_supervisor.py TestInstallSupervisorStep2
  — the known worktree-environment failures (same file 10/10
  in main checkout, verified this track). Ruff clean.

## Teardown

`teardown_scratch.py teardown` rc 0, `check` rc 0: daemon
25803, DF 25775, Xvfb 25761 gone, ports 5001/8770 free,
:98 socket gone. Main :99/5000/8766 still listening.

## Verdict

VG-32 closable pending coordinator gate: job-gone shape
already-gone (prior track) + moved-on shape now backoff/loop
exempt with live before/after and re-fire suspend landing.

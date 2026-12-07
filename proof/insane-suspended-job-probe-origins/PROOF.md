# PROOF: insane-suspended-job-probe-origins

## The hole

`SuspendedJobDiagnoser.probe_candidates` (`src/dfagent_harness/suspended_job.py:1765`)
returned a stuck job as a probe candidate when it was past the age gate,
unassigned, with attributable labor and "at least one idle holder" — and
`_labor_holders` (`:565`) counts every holder with no insanity filter.
When the only idle holder is insane, the job became a probe candidate
and the daemon probed a path for a dwarf who takes no orders: a wasted
probe, and the probe result could misattribute the stall to pathing
instead of the dwarf.

## The fix

`probe_candidates` only: the idle-holder comprehension now also
requires `not _is_mood_insane(h)` (the module-local LP-21 copy that
already existed — `_INSANE_MOOD_IDS` / `_INSANE_MOOD_NAMES` /
`_is_mood_insane`, VG-49 drift test against planner's sets already in
`tests/test_suspended_job.py`). No new copy, no shared-helper refactor
(still flagged-not-done, per the brief). Docstring updated to "at
least one idle sane holder"; the daemon's `_stuck_job_reachability`
docstring and the four ``probed``-set contract wordings in the
module docstring (``not_taken`` cause section, `_probed_ids`,
`observe`) updated the same way (contract wording only, no logic
change there). The user-facing `not_taken` verdict strings were
deliberately left alone — see the audit note below.

```diff
-            idle = [h for h in _labor_holders(labor, state)
-                    if h.get("idle")]
+            # LP-21: an insane holder takes no orders, so he is
+            # never a probe origin — when he is the only idle
+            # holder, the job is not a candidate at all.
+            idle = [h for h in _labor_holders(labor, state)
+                    if h.get("idle") and not _is_mood_insane(h)]
```

## Live proof — scratch fort, real insane dwarf

Stack: Xvfb :118, DF RPC 5018, daemon HTTP 8803, DF dir
`scratch/insane-suspended-job-probe-origins/df`, state dir
`scratch/insane-suspended-job-probe-origins/state`. Neighbouring
stack left untouched: completed-ids-misbucket (:116/5016, DF 2431).
Live S2 daemon/fort and the year-run-336 stack (both on Mikey's
asleep machine) never touched. Save
`region2-00125-04-12-00129-07-03`, copied FROM the main tree's save
dir (never written to). No decisions were executed: the daemon loop
was never resumed, and the game ran with the daemon stopped (see
GUARD 4 note below).

Live on load (tick 204216, 129-07-03, paused): **1 citizen —
Logem Uzolònul, id 5073, mood 6, mood_name "Raving", stress
100000 / category 0, labors [BREWER, HERBALIST, MINE, PLANT],
idle, pos [146, 52, 175]** — the only idle holder of every labor
he holds. **59 jobs: 57 GatherPlants (HERBALIST labor, all
unassigned) + RecoverWounded + GiveWater** (both labor-less).
Drink 25, food 325, brewable stacks 0 — so no brew job was
queued; the pre-existing GatherPlants jobs are the live vehicle,
which is cleaner (no staged job at all).

The age gate needs two real collects ≥ 2400 ticks apart, so the
game was unpaused (daemon stopped first — GUARD 4 note) and ran
~35 ticks/s: tick 204216 → 208656 (delta 4440, date 129-07-06),
then re-paused. Logem stayed Raving, idle, same labors; his pos
moved to [159, 74, 174] (he wanders). All 57 GatherPlants jobs
still present and unassigned. No dialog/modal appeared during
the run; no keystrokes were sent.

| Check | BEFORE (main src, unfixed) | AFTER (worktree src, fixed) |
|---|---|---|
| `probe_candidates` at tick1 (204216) | 0 candidates | 0 candidates |
| `probe_candidates` at tick2 (208656) | **57 candidates — every origin Logem 5073 at [159, 74, 174]** (e.g. job 5757 GatherPlants at [111, 94, 175]) | **0 candidates** |

Verifier: `scratch/insane-suspended-job-probe-origins/verify_probe.py`
(`probe --src main|worktree --snap1 snap1.json --snap2 snap2.json`);
snapshots are raw `observe.collect` state saved as `snap1.json` /
`snap2.json` in the same dir.

## The `diagnose_job` audit (:1255, the "no worker" verdict)

Audited, **left alone**: the VG-49 dwarf-side check already makes
the verdict right on an insane-only holder.

- Holders non-empty (the insane holder counts), so `no_worker`
  cannot fire.
- Idle insane holder → `_unavailable_reason` returns
  "insane (Raving)" and, when every idle holder is unavailable,
  the verdict is `breaking_point` — the dwarf, not the site.
- Busy insane holder → the "every holder is busy" branch returns
  None (no diagnosis, not a wrong verdict).

Live confirmation on job 5757 (GatherPlants, HERBALIST, Logem
the only holder): `diagnose_job` returns `breaking_point`
("Logem Uzolònul (insane (Raving)) ... the job sits for a
dwarf-side reason, not a site-side one") — **identical on both
trees**. Pinned offline by `test_insane_only_brewer_is_breaking_point_not_no_worker`
and `test_insane_only_busy_holder_is_no_diagnosis`.

Note, checked and not fixed (out of scope, substance right):
in the mixed case (sane + insane idle holders) the daemon probes
only from the sane origin, while `diagnose_job`'s `not_taken`
verdict names every idle holder in its `names` list. The verdict's
substance — "no path for any dwarf who could take the job" — is
still true, because the insane holder could not take it whatever
the path. The brief's scope is `probe_candidates` + the
no-worker audit; this wording looseness stays as-is.

## Offline pins (composed live records)

- **Logem 5073 Raving** — live record above (id/name/mood/
  mood_name/stress/labors/idle); the pos in the fixture is the
  test still's pos [111, 95, 65], not Logem's live pos
  ([146, 52, 175] at load, [159, 74, 174] at tick2 — he
  wanders, so no single live pos is stable enough to pin).
- **Fikod 4070 Raving** — live record from the gen2 fort
  (`gen2-region7-00332-0-00334-05-23`: Fikod Mistêmseng, id
  4070, mood 6, mood_name "Raving", stress 54111 / category 0,
  profession Miller, idle; per the holder-counts track's live
  probe). He holds no counted labor live (MILLER + hauling
  only), so the BREWER token in the fixture is the one staged
  field — the same staging the holder-counts track used when it
  added MASON to Logem's record. The gen2 fort was NOT run live
  for this track: the 129 live proof is decisive on the same
  code path (57 → 0), and a second fort run would re-prove
  nothing new.

New tests (6, in `tests/test_suspended_job.py`):
`test_candidates_exclude_insane_only_idle_holder_logem`,
`test_candidates_exclude_insane_only_idle_holder_fikod`,
`test_candidates_exclude_insane_by_mood_name_only`,
`test_candidates_keep_only_sane_origin_when_mixed`,
`test_insane_only_brewer_is_breaking_point_not_no_worker`,
`test_insane_only_busy_holder_is_no_diagnosis`.

## Baseline check (new tests fail without the fix)

Stashed only `src/dfagent_harness/suspended_job.py` +
`src/dfagent_harness/daemon.py`, ran the 6 new tests:
**4 failed** (all four `probe_candidates` tests), **2 passed**
(the two `diagnose_job` audit tests — confirming the verdict
was already right there). Stash popped, fix restored.

## `military.py:877` — not a hole, untouched

Per the brief: the `labor_holders` block there stops drafting
the SOLE holder of a critical labor; on an insane sole holder
the block only ever applies to the insane dwarf's own
drafting, and drafting an insane dwarf is pointless anyway —
harmless in effect. Verified by reading the site; no change.

## GUARD 4 note (process finding, for the coordinator)

The scratch daemon's GUARD 4 re-pauses the game while its loop
is paused, so my first unpause attempt was undone within a
second (tick advanced 1, `paused=True` again). To advance the
clock I stopped the scratch daemon (`scratch_daemon.py stop`,
pid 49150, port 8803 free), unpaused via direct RPC, polled
the tick with a fresh client per read (`poll_tick.py`), and
re-paused before collecting snap2. The daemon was not restarted
afterwards — nothing further needed it, and the teardown check
covers the recorded stack either way (recorded daemon pid
already gone, port free). If a future track needs ticks to
advance with a daemon up, resume its loop or stop it first —
unpausing under a paused loop does not work.

## Teardown

`scripts/teardown_scratch.py teardown --stack
scratch/insane-suspended-job-probe-origins/stack.json`, then
`check` — see the final report for the verification (PIDs
gone, ports free). Stack: Xvfb 48532, DF 48547, daemon 49150
(stopped mid-run for the GUARD 4 reason above).

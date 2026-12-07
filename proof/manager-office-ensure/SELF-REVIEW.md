# SELF-REVIEW — manager-office-ensure (pre-push gate)

Read the full diff as a critic before pushing. Diff:
`src/dfagent_harness/planner.py` +70, `tests/test_planner.py` +280
(6 tests, `TestManagerOfficeChain`). No other files changed. The diff
is unchanged since the full suite ran (same 350 insertions).

## What the diff does (verified by reading, not by intent)

- **Arm** (`planner.py`, `ui:` branch, after `_spend(d)`, inside
  `if ok:`): only a `ui:appoint_noble` with `position == "manager"`
  that executed ok sets `_manager_office_pending = True`. The branch
  is the single place all manager appoints flow through (rule 3 and
  safety net alike). Correct placement — a failed appoint does not arm.
- **Inject** (`tick()`, right after `_decide_tick`): `manager is False`
  clears a stale arm; injection requires `manager is True` and no
  `ensure_manager_office` already in the tick's list. `manager is
  None` (unknown) neither clears nor injects — the arm waits for a
  definitive verdict. That is the safe choice and it is what the code
  does (strict `is True` / `is False` checks), though no comment says
  so. The injected Decision is appended at the END of the list, so it
  flows through budget/backoff/batch verification/journal like any
  decision, and a contested "other" slot defers it (proven live: B1
  deferred, B2 landed).
- **Clear** (`_finish_action`): any `ensure_manager_office` landing
  with `effective_ok` clears the arm, with no goal-key ownership
  check. Intended and commented: the office is the one manager's, so
  a model-posted ensure that landed means the office exists. Using
  `effective_ok` (postcondition-verified) rather than raw `ok` is
  right — a claimed ensure that failed verification must not clear
  the arm. On failure the arm stays set; retry follows after backoff.

## Criticisms (honest, in severity order)

1. **Restart gap (known, documented, not fixed).** The arm is
   per-run, never persisted. A daemon restart between appoint and
   office loses it, and the chain will not re-arm on the fresh
   Planner (the first-tick arm was tried and reverted — 44 tests).
   `task:cook`'s internal office ensure covers the cook path only;
   a smelt/weapon order posted after such a restart would sit
   unvalidated until a cook task runs. A narrower re-arm (e.g. from
   the persisted journal's last appoint row) is a possible follow-up.
   Not a blocker: the gap is a restart-timing window, and the live
   loop's steady state (appoint → office next tick) is what the fix
   guarantees.
2. **Retry loop on a permanently failing ensure.** If the fort can
   never make a chair (no Carpenter's workshop, no wood), the
   injected ensure fails every tick after backoff and journals a
   failure each time. Bounded by backoff (180 s live), and giving up
   would be worse — but the journal will accumulate one failure row
   per backoff period until the fort's situation changes. Acceptable.
3. **No test for manager-replaced re-arm.** The 6 tests cover
   arm → inject → clear, failed-ensure retry, no-inject without
   manager/arm, first-tick no-inject, non-manager appoint. A second
   appoint after an office ensure (manager replaced) re-arming the
   chain is not directly tested — it is one line (`set True` on any
   manager appoint) and the arm path is covered, but the re-arm case
   itself has no test. Minor gap; noted, not worth a 7th test that
   would only re-exercise the same line.
4. **Proof script exit code conflates two things.** `prove_chain.py`
   exits nonzero on the P2b assert (post-office order #193 did not
   complete in 647 s) — but that is a queue-depth fact (#193 behind
   177 older orders), not a chain failure. The result JSON is saved
   before the assert and PROOF.md carries the distinction, but a
   reader who only sees the exit code would think the proof failed.
   Acceptable for a proof script; the distinction is written down.
5. **Watch poll cadence is ~90 s real, not the intended 20 s.**
   Each poll is 4 observe collects and they are slow; the "≤ 89.7 s
   to dispatch" is an upper bound — the job may have appeared much
   sooner. Timeline resolution is coarse. Does not weaken the
   conclusion (dispatch happened, meals completed), but the number
   is an upper bound, not a measurement.
6. **The office-visit mechanism is unproven.** Kib was never
   observed near the office (`near_office=False` in all 7 polls) yet
   validation happened. The proof establishes THAT validation
   follows the office existing, not HOW (visit vs. timer). The fix
   does not depend on the mechanism, and no comment in the diff
   claims a visit — but do not let anyone cite this track as proof
   that "the manager visits his office".
7. **`_meal_in_flight` suppression is NOT addressed.** Out of scope
   by design (design point 2 was decided empirically) and arguably
   correct while 176 orders are pending — but the queue drains at
   ~1 meal per ~90 s, so the cook rule stays suppressed for a long
   time after deploy. Flagged for the coordinator in PROOF.md; not
   a reason to hold this branch.
8. **Cosmetic:** the test stub `_ok_office` returns reason "manager
   already has an office" even in the test where the office is being
   created. Only `ok=True` matters to the code under test; the reason
   string is a stub artifact. Harmless.

## What the tests do and do not prove

- The 6 tests prove the CHAINING (arm → inject → clear, failure
  retry, no double-spend, no first-tick injection, non-manager
  no-arm) with stubbed decider/act — no game needed, which is the
  right split: the closed-loop navigation is proven on scratch
  (PROOF.md), not here.
- The failed-ensure test retries with `backoff_s=0.0`, not a live
  backoff — the live retry-after-backoff loop itself is exercised by
  the v2 run's B1 budget deferral → B2 landing (a deferral, not a
  failure, but the same flag and the same next-tick injection).
- Fixtures are grounded in live-observed values (Kib 13524, the
  S2 manager seat, chair #45 / office [112, 99, 65] from the scratch
  run). The stub citizens (5073/5074) are arbitrary test IDs, not
  game values — fine, they are not fixtures encoding game state.

## Verdict: SHIP

The diff is minimal (+70, all in one concern), the chain is proven
live through dispatch and 5 completed meals, the suite is green
except one pre-existing environmental failure (port 8798 held by
another track's daemon), and ruff is clean. The criticisms above are
known gaps/warts, all written down in PROOF.md or here — none of
them is a reason to hold the branch. Push `track/manager-office-ensure`
to origin. Rebase onto main is the coordinator's call once the appoint
branch merges.

# PROOF — manager-office-ensure

Branch `track/manager-office-ensure`, base `origin/track/appoint-manager-followup`
@ `29f79f9` (the appoint fix; main has since advanced to `c6f605e` — rebase
onto main once the appoint branch merges, coordinator's call).
Worktree `/home/mikey/urist-worktrees/manager-office-ensure`.
Scratch triple: display `:98`, RPC `5001`, HTTP `8770` (daemon never started —
the triple was reserved, no daemon ran). Xvfb `:98` pid `3691036`.
Scratch DF dir `/home/mikey/urist/scratch/manager-office-ensure/df`, state
dir `.../state`. Live stack (`:99`/5000/8766) never touched.
Save: fresh copy of `gen2-region7-00332-0-00338-01-19` (the fort at decision
3040's era), 61 citizens, 338-01-19, re-copied fresh every proof run.

## The fix (what changed)

`src/dfagent_harness/planner.py` +70 lines, `tests/test_planner.py` +280
(6 tests, class `TestManagerOfficeChain`). No catalog change, no budget
change, no new action.

`Planner._manager_office_pending` (bool, per daemon run, never persisted):
a successful manager appoint (in the `ui:` branch of the execute loop —
the single place all manager appoints flow through) arms it; the next
`tick()` with `manager is True` injects an `ensure_manager_office`
Decision (domain `nobles`, priority 2, goal_key `nobles:manager-office`,
decider `rule`, fallback `safety_net`); a landed ensure clears it in
`_finish_action` (any goal key — the office is the one manager's). On
failure the flag stays set and the loop retries next tick after backoff.
A first-tick arm from the manager verdict alone was tried and reverted
(it injected an unasked action into every fresh Planner's first tick —
44 offline tick tests broke). A manager appointed before a restart is
covered by `task:cook`'s internal office ensure.

## Proof run v2 (2026-12-06 23:39 – 2026-12-07 00:01 UTC)

`proof/manager-office-ensure/prove_chain.py` (v2 — continuous-unpause
dispatch watch), log `prove_chain.log`, machine-readable
`prove_chain_result.json`. The v2 run supersedes v1 (see "v1 correction"
below). A VM runtime restart at ~23:51 UTC killed the local ssh client
mid-run; the remote script survived, finished, and its result JSON was
saved before its final assert (see P2b).

### Baseline (fresh copy, 23:41 UTC)

- Manager seat `[]`. Rooms: 1 chair total, 0 unassigned, 1 office
  (chair #42, owner 13521, "Meager Office"). Workshops: Carpenters,
  Clothiers, Craftsdwarfs, Kitchen, Loom, Still. `raw_food_stacks` 37.
- Jobs: 28 total, **0 PrepareMeal jobs**. Manager orders: **176, ALL
  untouched** (`amount_left == amount_total` for every one) — this fort
  had **never cooked a single manager-order meal** before the chain ran.

### P1 — reproduce decision 3040 (23:41 UTC)

`ensure_manager_office` with no manager → **ok=False**,
"cannot ensure the manager's office: no manager appointed — manager
orders are never worked without one". The live failure, replayed
exactly (took 0.0 s).

### P0 — pre-created order (23:41 UTC)

`manager_order_create` PrepareMeal x10 with no manager → **ok=1**,
order **#192**, 10/10. The live #193/#194 shape: created, unvalidated.

### P2 — the chain through Planner.tick (23:42–23:48 UTC)

Empty model decider, so the safety net decides (the live HAL-tick path):

- Tick A1: safety-net appoint, journal row **1, ok=1**,
  "Kib Rakustzim appointed manager" (unit 13524).
- Tick B1: injected office ensure **deferred** — journal row 4,
  "non-survival budget cap reached (1 per tick)" (the predicted slot
  contention: appoint and office both spend the 1/tick "other" budget).
- Tick B2: injected `nobles:manager-office` **ok=1**, journal row **8**:
  "made and placed chair #45 and assigned it as manager #13524's
  office (Meager Office)". No unassigned chair existed, so the full
  make-chair path ran. Rooms re-read: chair #45 is Kib's Meager
  Office, pos **[112, 99, 65]**.

**The chain (appoint → office) is proven.**

### P0 dispatch watch (23:49 UTC, continuous unpause)

Polls ~90 s apart in real time (each poll is 4 observe collects).
First PrepareMeal job **15583 appeared ≤ 89.7 s** after the office
landed: worker **Aban 12520**, pos **[104, 97, 65]** (the kitchen),
`job_item_count` 1, full struct dump (`probe_job_dump.lua`) flags
**`by_manager: true`, `working: true`**. The first manager-order job
this fort ever had. Kib was never observed near the office
(`near_office=False` in all 7 polls) — validation happens once the
office exists; the loop does not need to watch the manager visit it.

### Completion — order #16 worked (23:51–00:01 UTC)

The manager works orders **strictly oldest-first, one job at a time**:

| watch poll | #16 left | #192 left | #193 left | cook on job 15583 |
|---|---|---|---|---|
| P0 t+20 s | 7 | 10 | — | Aban 12520, at kitchen |
| P2b t+20 s | 6 | 10 | 2 | Aban, fetching |
| P2b t+111 s | 5 | 10 | 2 | Aban, at [139, 38, 64] (z=64 stockpile) |
| P2b t+202 s | 5 | 10 | 2 | Aban, at kitchen |
| P2b t+296 s | 4 | 10 | 2 | Aban, at kitchen |
| P2b t+389 s | 3 | 10 | 2 | **Catten 8709** (Aban went to Sleep, job 15734) |
| P2b t+482 s | 2 | 10 | 2 | Catten, fetching |
| P2b t+575 s | 2 | 10 | 2 | Catten, at kitchen |

Order **#16 worked 7 → 2 (5 meals cooked)**, `raw_food_stacks`
**37 → 34**, the job object (15583) persisting across meals and
across workers (Aban → Catten when Aban slept). **A manager order was
validated and worked** — the brief's "ideally a PrepareMeal completion",
satisfied by the oldest pre-existing order.

### P2b — post-office order #193 (the honest non-result)

Order **#193** (PrepareMeal x2, created after the office, 23:49:58)
finished the 647.2 s watch at **2/2 — not completed, no job ever
dispatched for it**. Cause: the queue. #193 sits behind 177 older
orders (~800 meals) worked one at a time at ~1 meal per ~90 s of
watch time; it never reached the front in 600 s. This is **not a chain
failure** — the chain's job is validation, and validation demonstrably
happens (job 15583, 5 meals). The proof script asserts on P2b and
exits nonzero after saving the result JSON — the honest signal, not a
hidden failure. The P2b assert is a queue-depth fact, not a code bug.

## v1 correction (what the first run got wrong)

The first proof run (22:54–23:11 UTC) asserted "pre-created order never
dispatched" after 603.7 s — its predicate was `amount_left < 10` for
#192, but `amount_left` drops only when a meal **completes**, and #192
is near-last in the queue. A job (15825, Aban, PrepareMeal) had in fact
dispatched during that run; the follow-up diagnosis (diag2/diag3) read
Aban's slow fetch (moving 18 tiles in 120 s, then stationary 60 s at
[105, 61, 65]) as "frozen". The v2 dispatch watch (job-exists
predicate, continuous unpause) supersedes that conclusion: dispatch
happens in ≤ 90 s and meals complete steadily. The v1 "frozen cook" is
not reproduced in v2 and is not claimed as a fort defect — it is
consistent with a slow fetch from a distant stockpile.

## Live implication (for the coordinator)

After the appoint fix and this chain deploy, live orders #192–194 WILL
validate — but they are behind the same queue: ~176 older orders,
~800 meals, one at a time. Do **not** expect #192 to move in the first
ticks after the office lands; expect the oldest orders to start working
first (as #16 did here) and the queue to drain at roughly a meal per
~90 s of game time while the kitchen works. The planner's
`_meal_in_flight` suppression (a pending PrepareMeal order counts as
"a meal in flight", suppressing the cook rule) stays in force while
the backlog drains — arguably correct while 176 orders are pending,
but the queue depth is the thing to watch, not the flag.

## Suite + ruff

Exact AGENTS.md invocation (2026-12-06 ~15:0x PT, `.venv/bin/python -m
pytest tests/ -q --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive
and not TestCatalogLive and not TestDiagnoseLive and not TestSitesLive
and not TestTasksLive and not TestWikiLive"`):
**7267 passed, 2 skipped, 13 deselected, 1617 subtests passed in
247.39s.** 1 failed — `tests/test_teardown_scratch.py::TestEndToEnd::
test_teardown_stops_all_three` — **pre-existing environmental failure**,
confirmed failing identically with this track's changes stashed: its
throwaway daemon uses port 8798, held by the edem-suspend-never-resume
track's daemon (pid 3692057, started 2026-12-06 14:40 PT), so the final
"port free" check fails. Unrelated (this diff touches only planner.py
+ test_planner.py). `ruff check src scripts tests`: **All checks
passed!** (ruff 0.17.6). `ruff format --check` would reformat
pre-existing code across the repo (14052 diff lines, all pre-existing
style) — not the enforced gate, same as the appoint track.

## Teardown (verified 2026-12-07 00:0x UTC)

Stack recorded at `proof/manager-office-ensure/stack.json` (df pid
3753442, xvfb pid 3691036, daemon null). `teardown_scratch.py
teardown` exit 0: DF SIGKILLed, Xvfb SIGTERM/exited, "stack
'manager-office-ensure' is DOWN (all pids gone, ports free)".
`teardown_scratch.py check` exit 0. Independent verification: both
PIDs gone, ports 5001/8770 free, no X98 socket. Live untouched:
:99/5000/8766 still listening (5000 + 8766 confirmed after teardown).

## Artifacts (in `proof/manager-office-ensure/`)

- `prove_chain.py` (v2 — dispatch watch; supersedes the v1 blind wait),
  `prove_chain.log`, `prove_chain_result.json`
- `probe_baseline.py`, `probe_baseline_result.json` (fresh-copy baseline:
  0 PrepareMeal jobs, 176 orders all untouched)
- `diag_order.py`, `diag2.py`, `diag3.py` (v1 dispatch diagnosis)
- `stack.json` (teardown record; PIDs now stale, not committed content)
- `STATE.md`, `PROOF.md`, `SELF-REVIEW.md`

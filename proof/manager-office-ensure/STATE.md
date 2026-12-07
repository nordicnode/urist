# STATE — manager-office-ensure

Track agent: manager-office-ensure. Branch `track/manager-office-ensure`,
base `origin/track/appoint-manager-followup` @ `29f79f9` (the appoint fix,
not yet merged to main; main has since advanced to `c6f605e` — rebase
onto main once the appoint branch merges, coordinator's call).
Worktree `/home/mikey/urist-worktrees/manager-office-ensure`.
Scratch triple: display `:98`, RPC `5001`, HTTP `8770` (daemon) /
`8799` reserved; scratch DF dir
`/home/mikey/urist/scratch/manager-office-ensure/df`, state dir
`/home/mikey/urist/scratch/manager-office-ensure/state`.
Live stack (`:99`/5000/8766) never touched.

## Diagnosis (brief Q1 — with evidence)

**Decision 3040's failure was a TRUE precondition failure, not a bug
in `ensure_manager_office`.** At tick 50714 (2026-12-07 05:22 UTC) no
manager was appointed on S2: the appoints in decisions 2999/3046 had
silently appointed Kib hammerer instead (wrong nobles-screen row —
the appoint track's root cause), so the manager seat read back `[]`.
The action correctly refused ("no manager appointed").

**The ordering gap is the real bug: nothing in the loop sequences
appoint → office → order.**

- The catalog exposes `ui:appoint_noble` (rule-only), `ensure_manager_office`,
  and `manager_order_create` independently. HAL (the decider) posted the
  office ensure (3040) and created orders #193/#194 (decisions 3035/3039)
  BEFORE any manager existed.
- The `task:cook` / `task:smelt_ore` / `task:make_weapon` paths guard
  (manager fail-fast + office ensure inside, daemon.py ~11966-12040),
  but a direct `manager_order_create` post bypasses them — the order is
  created and verified present, but can never be worked.
- Second-order failure: `_meal_in_flight` (planner.py) counts a pending
  PrepareMeal order as "a meal already in flight", so orders #192–194
  sitting at 10/10 unvalidated SUPPRESS the planner's own cook rule.
  The fort thinks meals are coming while the kitchen sits idle and
  27+ dwarves starve.
- After the appoint fix deploys, the safety net appoints on model ticks
  — but nobody ensures the office afterwards. The model must remember
  to post `ensure_manager_office` on a later tick; nothing guarantees
  it, and nothing guarantees it before the next order.
- The office itself is invisible to the planner: rooms.lua is not an
  observe section (postcondition.py `_check_ensure_manager_office`
  says so explicitly). So no snapshot rule can say "office missing" —
  the ordering must live in the Planner's own memory, not in a rule.

## Design decisions

1. **Chain lives in the Planner (execution loop + tick injection),
   not in a rule and not in the model.** `Planner._manager_office_pending`
   (bool, per daemon run, never persisted — same class as
   `_threat_sealed_doors`):
   - SET when a manager appoint executes ok, in the `ui:` branch of
     the execute loop — the single place ALL manager appoints flow
     through (rule 3 and safety-net alike; HAL cannot post
     `ui:appoint_noble`). Set ONLY there: a first-tick arm from the
     manager verdict alone was tried and reverted — it injected an
     unasked action into every fresh Planner's first tick (44 offline
     tick tests broke on the extra row). A manager appointed before a
     restart is covered by task:cook's internal office ensure.
   - INJECTED in `tick()` right after `_decide_tick`, when pending and
     `manager is True`: an `ensure_manager_office` Decision (domain
     "nobles", priority 2, goal_key `nobles:manager-office`, decider
     "rule" / fallback "safety_net"). It flows through the normal
     machinery (budget, backoff, batch verification, journal). Skipped
     when an `ensure_manager_office` decision is already in the tick's
     list (no double-spend with a model-posted one).
   - CLEARED in `_finish_action` when an office-ensure decision lands
     effectively ok (any goal key — the office is the one manager's,
     so any landed ensure means it exists). On failure the flag stays
     set → retry next tick after backoff. A new appoint re-arms it
     (manager replaced).
2. **No guard added to `manager_order_create`.** Whether a pre-created
   order validates once manager+office exist is decided empirically on
   scratch (proof experiment P0: create the order with no manager,
   then appoint + office, watch it dispatch). If it dispatches, the
   chain alone fixes the live case — including orders #192–194, which
   will validate once the office lands — and refusing creation would
   be over-strict. If it does NOT dispatch, a fail-fast guard (or
   stale-order cleanup) becomes part of the fix.
   **VERDICT (prove_chain v2, 2026-12-06/07): pre-created orders DO
   dispatch.** The first PrepareMeal job (15583, Aban, `by_manager:
   true`) appeared ≤ 89.7 s after the office landed, and the oldest
   pre-existing order (#16) worked 7 → 2 (5 meals). No guard is
   needed; the chain alone fixes the live case. Caveat, proved at
   the same time: orders are worked strictly oldest-first, one job
   at a time, ~1 meal per ~90 s — #192 (10/10) and the post-office
   #193 (2/2) did not move in 647 s of watching, because ~800 meals
   of older orders stand ahead of them. See PROOF.md.
3. **No catalog change.** HAL keeps posting `ensure_manager_office` /
   `manager_order_create` as before; the chain is the loop's own
   guarantee underneath it. `ui:appoint_noble` stays rule-only (no
   widening — needs coordinator sign-off, not this track).
4. **Budgets respected.** Appoint (nobles P2) and office (nobles P2)
   both spend the "other" budget (1/tick), so they can never land on
   the same tick — the office lands on the tick after the appoint at
   the earliest. The injection is at the end of the tick's list, so a
   contested other-slot defers it (journaled deferred, retried next
   tick while pending stays set). No cap change, no parallelization.

## What the scratch proof must show

- P0 (pre-created order): PrepareMeal order created with NO manager →
  sits unvalidated → appoint + office → does it dispatch? (decides
  design point 2).
- P1 (reproduce 3040): `ensure_manager_office` with no manager →
  ok=0 "no manager appointed".
- P2 (chain, rule ticks through Planner.tick): tick N safety-net/rule
  appoint ok=1 (Kib 13524, S2 copy 00338-01-19) → tick N+1 injected
  `nobles:manager-office` ok=1 (which path: assigned chair vs made
  chair, with the chair id + rooms re-read) → a PrepareMeal order
  created after the office → amount_left runs to 0 and FOOD stacks
  rise (meals land). Journal rows cited by id.
- No P3: a first-tick arm from the manager verdict alone (restart
  robustness) was tried and reverted — it injected an unasked action
  into every fresh Planner's first tick (44 offline tick tests broke).
  A manager appointed before a restart is covered by task:cook's
  internal office ensure; the chain arms only on appoints this run
  observes.

## Results (prove_chain v2, 2026-12-06 23:39 – 2026-12-07 00:01 UTC)

Full numbers in PROOF.md; the short version:

- Baseline (fresh S2 copy): manager seat `[]`, 1 chair, 0 unassigned,
  1 office (chair #42, owner 13521), raw 37, 28 jobs, **0 PrepareMeal
  jobs**, **176 manager orders ALL untouched** — the fort had never
  cooked a manager-order meal.
- P1 reproduced (ok=False, "no manager appointed"). P0 #192 created
  10/10 with no manager.
- P2: appoint Kib ok=1 (journal row 1); tick B1 deferred (budget
  cap); tick B2 office ok=1 (journal row 8, chair #45, Meager Office
  at [112, 99, 65]). Chain proven.
- Dispatch: first PrepareMeal job 15583 ≤ 89.7 s after the office
  (Aban, kitchen, `by_manager: true`). Kib never observed near the
  office — validation follows the office existing, mechanism
  unproven (visit vs. timer) and irrelevant to the fix.
- Completion: order #16 worked 7 → 2 (5 meals), raw 37 → 34, cook
  swapped Aban → Catten mid-order. The brief's "ideally a
  PrepareMeal completion" is satisfied by #16.
- P2b: post-office order #193 (x2) finished 647 s at 2/2 — queued
  behind 177 older orders, never reached the front. Not a chain
  failure. The script asserts on P2b and exits nonzero after saving
  the result JSON (honest signal, queue-depth fact).
- v1 correction: the first run's "never dispatched" verdict was a
  predicate error (`amount_left` drops only on meal completion, and
  #192 is near-last in the queue); a job (15825) had in fact
  dispatched. The v2 dispatch watch supersedes it.
- Suite: 7267 passed, 2 skipped, 13 deselected, 1617 subtests in
  247.39 s; 1 pre-existing env failure (teardown test, port 8798
  held by another track's daemon). Ruff clean.
- Teardown verified: stack DOWN, PIDs 3753442/3691036 gone, ports
  5001/8770 free, no X98 socket, live :99/5000/8766 untouched.
- Runtime restart mid-run (~23:51 UTC) killed the local ssh client;
  the remote proof script survived and finished. A stray diag3 run
  after the proof (60 s unpause, my mistake — I ran a watch script
  for a paused check) advanced the fort slightly; no effect on the
  proof (result JSON already saved).

## Resume point (coordinator)

- Deploy order matters: the appoint fix must land first (this branch
  is based on it). After both deploy, watch live: safety-net appoint
  ok=1 → next tick `nobles:manager-office` ok=1 → the OLDEST manager
  orders start working first (as #16 did on scratch). **Do not
  expect #192–194 to move in the first ticks** — they sit behind
  ~176 older orders (~800 meals) worked one at a time at ~1 meal
  per ~90 s of game time; the queue drains slowly. The thing to
  watch is that meals start completing at all, not that #192 moves.
- `_meal_in_flight` suppression stays in force while the backlog
  drains (a pending PrepareMeal order suppresses the planner's cook
  rule). Arguably correct while 176 orders are pending; flag it if
  the queue ever stalls with the cook rule suppressed.
- Known residual gap (SELF-REVIEW.md): the arm is per-run; a daemon
  restart between appoint and office loses it. A narrower re-arm
  (e.g. from the persisted journal's last appoint row) is a possible
  follow-up, not this track.
- If P0 had shown pre-created orders NEVER dispatch, the fix would
  have been incomplete without the `manager_order_create` guard —
  it did not; no guard is needed. Do not deploy the chain alone as
  a "fix" for the food crisis without the queue-depth expectation
  above: the crisis clears as the queue drains, not on the office
  tick.
- Scratch stack: torn down 2026-12-07 ~00:0x UTC (record at
  `proof/manager-office-ensure/stack.json`; teardown exit 0, check
  exit 0, ports free, live untouched). Nothing left running.

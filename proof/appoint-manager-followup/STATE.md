# STATE — appoint-manager-followup

Track agent: appoint-manager-followup. Branch
`track/appoint-manager-followup`, base `origin/main` @ `7054d3c`
(rebased from `47f33b5` on 2026-12-06; the rebase only brought in
the scratch-teardown and year-run-save-strategy tracks — no
conflicts with this track's files). Work is complete and pushed;
this file is the handover record for the coordinator.

## Design decisions (for coordinator sign-off / awareness)

1. **Root cause: the hardcoded nobles-screen order.** Manager is
   row 4 pre-mayor, row 5 once the fort has a mayor. The fix reads
   the rows off the live screen every time (`probe_noble_screen.lua`)
   and navigates closed-loop by cursor. No order is hardcoded
   anywhere now; `NOBLES_SCREEN_ORDER` is deleted.
2. **Cadence: rule + safety net, not the catalog.** The manager
   appoint now also runs in `_safety_net_decisions` on model
   ticks, so a missing manager no longer waits for a rule tick
   (HAL decides ~70% of ticks — that starvation is why 2999 was
   not re-attempted for 30+ minutes). Named `ui:` failures record
   the 180 s backoff. The catalog route (letting HAL post
   `ui:appoint_noble`) was evaluated and NOT implemented: the
   gate is `decision_llm._validate` rejecting it as "unknown
   action"; the execute loop already routes `ui:` actions for any
   decider, so the remaining work if approved is small
   (allow-list + catalog entry + `ACTION_DEFAULTS` row + prompt
   knowledge) — but widening the model's action surface needs the
   coordinator's sign-off. Do not assume it.
3. **Kib holding hammerer live is harmless.** Multi-office is
   proven (Urvad held 3 offices on region5; Bëmbul holds 3 on the
   S2 copy after F3). After the fix deploys, the next appoint makes
   Kib manager + hammerer; no live cleanup is needed. The S2 copy
   used for proof predates 2999 (backup 12:24 PT, 2999 was 12:36
   PT), so Kib there is a Carpenter with no offices — the live
   Kib (hammerer) case is covered by the F3 multi-office proof
   (mayor + 2 offices → manager).
4. **Open sub-question from the journal (moot).** The 12:37:42 PT
   rule tick (98 s after 2999) proposed no appoint and no sheriff
   log — `manager` was likely True/None on that tick (transient
   nobles-probe failure right after restart). The journal cannot
   distinguish; the rule did re-fire later (3046) and reproduced
   the same systematic failure, so the question does not affect
   the fix.

## Resume point (coordinator)

- Deploy the branch and watch live: the next rule or HAL tick
  with no manager should propose `nobles:manager` (via the net
  on HAL ticks) and appoint Kib Rakustzim (13524) manager ok=1.
  Expected: `MANAGE_PRODUCTION: [13524]`, Kib keeps hammerer.
- The manager office is a separate open item: `ensure_manager_office`
  failed at decision 3040 with orders #192/#193/#194 unvalidated.
  A manager without an office cannot validate orders, so the food
  crisis will not clear on the appointment alone — that follow-up
  still needs its own track.
- The 12:37:42 PT tick-2 question above is closed as moot; do not
  reopen it.
- Scratch stack: recorded at `proof/appoint-manager-followup/
  stack.json`; teardown verification is in PROOF.md. No scratch
  daemon was ever started (daemon: null in the record; HTTP 8799
  was reserved but unused).

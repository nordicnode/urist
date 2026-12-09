# Self-review — trade-screen-route (pre-push gate)

Diff re-read as critic:

- planner.py: broker decision mirrors manager candidate
  discipline (dict/profession/insane guards); decide rule
  gates broker is False (identity, not truthiness — a
  malformed non-bool broker value is silence, fail closed),
  has_b, TradeDepot dict check. Safety net same gates +
  backoff, exception-contained like manager step.
  _decision_sort_key: effective_priority raises on malformed
  priority — same as before (priorities are rule constants /
  validated model ints); ages dict from _deferred_ages is
  always int-valued. Both sort sites updated, no third sort
  of decisions by (effective, domain) remains (grep).
- daemon.py: _broker_present mirrors _manager_present;
  probe failure -> None -> no appoint (never re-appoint over
  a sitting broker on an unknown). One nobles probe per tick
  still (cached).
- ui.py: env inheritance matches _keys/_screenshot; DISPLAY
  still forced to the caller's display. No new subprocess
  surface.
- Tests: offline, grounded in live shapes (TRADE [] /
  position 12 holder, TradeDepot building dict, deferred
  journal shape). No live test added; live proof in PROOF.md.
- No catalog/HANDOVER/README change: ui:appoint_noble stays
  rule-only like manager; README user-facing surface
  unchanged (broker appoint is planner behaviour, snapshot
  already named broker state).
- Malformed input: broker tri-state identity check;
  citizen_list entries guarded; buildings entries guarded.

Findings: none blocking. Known limits recorded in PROOF.md
(caravan leg, depot-plan radius, agreement presentation).

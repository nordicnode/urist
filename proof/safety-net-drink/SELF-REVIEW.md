# safety-net-drink — pre-push self-review

Re-read the full diff as critic before push.

- Extraction fidelity: scripted line check vs origin/main —
  every original line of the 1b/1c/1e/1e4/2/2b blocks is
  present in the shared functions modulo the named
  transforms (`decisions.append`→`out.append`, `has_u`→
  summary read, claimed-list site discipline, 1b reason
  wording). decide() parity pinned by the existing suite
  (first full run: only the 7 escalation-expectation tests
  failed, all net-first behavior changes, updated with
  rationale; ladder coverage retained where a model
  proposal suppresses the net).
- Untrusted input: no new endpoint/parser. Model decisions
  read through `_model_suppresses_survival` with
  `isinstance(kwargs, dict)` guards; trends re-parsed via
  `parse_trends`; boundary maps validated inside survival
  helpers; malformed-state test pins fail-closed. Each net
  block isolated in try/except — one bad block cannot kill
  the chain or the tick.
- Error paths / double-fire: blocked keys skip; family
  suppression for model brew/cook/gather/labor/suspend/
  Still; idle/stone same-labor suppression; ladder skips
  net-covered candidates; held logs filtered from net;
  gathers gated (VG-35 + backlog). Budget unchanged (2
  survival slots, aging) — measured contention in PROOF.
- Duplication: one shared block per rule for decide()+net;
  `_gather_gate_open` replicates decide()'s tail-strip
  checks for the net (decide() keeps its whole-list strip,
  which also covers trend/animal/expansion gathers).
- Stale docs: PLANNER.md safety-net section + HANDOVER
  entry in same change; 1b reason no longer claims
  "(critical)" at warn.
- Tests: 15 new, live-fixture grounded; no new endpoint.

Suite: exact AGENTS offline invocation — 9003 passed, 2
skipped, 13 deselected, 1959 subtests passed (369.13s).
Ruff: `ruff check src/ tests/ scripts/` — all checks passed.

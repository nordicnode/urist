# rr3-5-remainder — pre-push self-review

Re-read the full diff as critic before push.

- Extraction fidelity: scripted verbatim move of decide()
  2b2/2d/2c/2e; transformations enumerated in PROOF.md.
  One silent-replace miss found and fixed during testing
  (death-escalation credit preservation — escalated net
  row lost safety_net credit; now pinned by
  test_death_escalates_net_level_row_in_place).
- Untrusted input: deaths/refuted/hospital step+site/
  distress sig+tick/trends all validated or fail-closed
  in the helpers / net wrapper; malformed table pinned
  (test_malformed_family_inputs_fail_closed). Hospital
  step contract unchanged (create_zone/labor_toggle/log
  only, unknown actions dropped).
- Error paths: each family isolated in try/except in
  the net (a family failure degrades to no rows for
  that family, model decisions stand); decide() path
  unchanged in behavior (suite parity, incl. pinned
  trend+death dedup shape verified on origin/main).
- Double-fire: family suppression (brew/cook/still
  variants, model-only barrels, hospital zone/labor),
  blocked keys, gather gate, merge dedup backstop,
  ladder net-key skip. Death escalation touches only
  net rows, never model rows; claimed list re-synced
  after in-place escalation.
- Held logs: filtered on net except rate-limited
  distress; decide() journals all (parity tests).
- No new endpoints; no stale comments (net survival
  block + ladder comments updated to name the remaining
  escalation-only families).
- Suite: 9385 passed, 2 skipped, 13 deselected
  (exact AGENTS offline invocation). Ruff clean.
- Live: empty-model scratch proof per family in
  PROOF.md; teardown+check rc=0, ports free.

Verdict: no issues blocking push.

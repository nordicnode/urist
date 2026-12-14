# Pre-push self-review — thr-b-live-obs

Full diff re-read as critic. Proof/docs only, no production
code, no new endpoints, no untrusted-input parsers.
- bringup/live_proof adapted from thr-b-aged-promotion:
  display/RPC/HTTP re-pointed (:175/5075/8875), no live
  markers (:99/5000/8766 absent except "never touched"),
  stack recorded before proof, teardown verified both runs.
- Finding during proof: identical fresh P1 rows dedup in
  merge — fixed with distinct live shape (make_cage,
  journal id 1188), disclosed in PROOF.md, re-run clean.
- Ages/shapes grounded in live journal (3215/26544,
  ids 965/971); staging (seeded _deferred_first_seen)
  disclosed, not hidden.
- Register flips checked against proof bars: RR3-6/9
  admission limit (hostiles <=25) kept explicit, not
  papered over; THR-B restart-age limit kept.
- Suite: exact AGENTS offline invocation (main checkout
  .venv binary, cwd=worktree; tests self-insert src):
  9120 passed, 2 skipped, 13 deselected, 1963 subtests
  (6:43), rc=0. Ruff clean on proof/thr-b-live-obs/.
No other findings.

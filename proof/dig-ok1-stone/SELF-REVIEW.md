# SELF-REVIEW — dig-ok1-stone (pre-push gate, 2026-12-08)

Branch `track/dig-ok1-stone`, rebased onto `origin/main`
`eb8a50f`. Reviewer = author, re-reading the full diff as a
critic. This supersedes the 2026-12-07 partial-session review
(proof-only then; code changes now).

## Diff contents

- `src/dfagent_harness/digging.py` — `verify_dig` stair
  `shapes` keys `"x,y,z"` strings instead of `(x, y, z)`
  tuples (HTTP json.dumps crash, proven live before/after).
- `src/dfagent_harness/stone_dig.py` — `deep_column_tile`
  resume tiers: unfinished passage column (below solid, then
  below open + solid neighbours) beats a fresh floor;
  completed column never re-picked (deep_xy restart churn,
  proven live before/after).
- `tests/test_digging.py` — +1 regression test (shapes string
  keys + json round-trip).
- `tests/test_lp13_stone_dig.py` — +3 resume-tier tests,
  fixtures grounded in the live 2026-12-08 room map.
- `tests/test_actions.py` — 2 flip-grace fixtures updated to
  string keys (the live shape now).
- `proof/dig-ok1-stone/` — PROOF.md rewritten complete,
  `stone_accounting.py` + `resolve_meeting.py` new,
  `start_scratch.py` display :120 → :122.

## Gate checks

- Untrusted input: `deep_column_tile`'s `class_at` results are
  type-checked (`_solid` requires str; `is_open` requires str;
  equality against literals) and exceptions fail closed to
  None → tier skipped, never a blind pick. Existing malformed
  table still passes. `verify_dig` change is output-shape
  only; no new parsing.
- Error paths: no new endpoints, no error-path changes. The
  HTTP route now returns the real dig result instead of
  RPC_ERROR on every stair-mode terminal path.
- Consumers: `shapes` has exactly one consumer
  (`actions._dig_flip_pending`, `.values()` only) — verified
  by grep; journal detail now serializes instead of degrading
  to NULL. `deep_column_tile` has one caller
  (`daemon._derive_dig_site`); stage derivation in
  `_deep_advance` already handles passage columns
  (deep_upstairs / deep_room), so resumed columns stage
  correctly with no daemon change.
- Cost: cold deep derivation reads below/neighbour classes for
  passage candidates (~tens of column reads, once per
  derivation, result cached in `_dig_site`). Acceptable;
  derivation already reads every candidate.
- No duplicated blocks; comments/docstrings updated at both
  change sites with the live evidence. README untouched
  (user-facing, no behaviour a user configures changed).
- Offline suite: exact AGENTS.md invocation, 7669 passed,
  2 skipped, 13 deselected, 1708 subtests, after rebase.
  Ruff clean (`src/ tests/ proof/dig-ok1-stone/`).
- Live proof: all four legs in PROOF.md (up-stair accounting,
  deep room stone 0→3, HTTP crash before/after, deep_xy
  restart before/after with exact predicted column (93,95)).
- Teardown: recorded stack torn down rc=0, PIDs gone, ports
  free (PROOF.md). No bare pkill; other tracks' DFs untouched
  (cwd-verified). One self-inflicted scratch DF loss
  (dismissed dwarfmode) recorded in PROOF.md; probe fixed.
- Root SELF-REVIEW.md untouched.

## Findings

- None blocking. Known residual: tier-2 resume (both stairs
  dug, room unstarted) is unit-tested but was not the column
  picked in the live re-proof (tier-1 (93,95) won, as
  designed); tier-2 live shape exists on the fort ((93,93)
  after this session's HTTP digs) but a second restart cycle
  to observe it was not run — stated here, not claimed.
- `dfh.py stop` slow-hang (>60 s) reproduced twice; not this
  track's scope, noted in PROOF.md.

Pre-push review done, no blocking issues.

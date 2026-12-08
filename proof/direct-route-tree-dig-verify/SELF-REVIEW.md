# SELF-REVIEW — direct-route-tree-dig-verify

Pre-push self-review gate (AGENTS.md), re-reading the full diff
as a critic:

- Diff is one test + proof dir; no production code changed —
  the live proof showed the gate already refuses, so a code
  "fix" would have been churn. The test pins the owed
  behaviour on both direct routes (`dig` alias and registry
  `designate_dig`) so a future route refactor cannot silently
  drop the tree refusal on one of them.
- `_dispatch` helper gained a `gate_reason` parameter with the
  old reason as default; existing callers unchanged in
  behaviour (verified: full TestDigGateRoute class green,
  11 passed, before the full suite).
- The tree reason string in the test is copied from the live
  response / `check_dig_site`, not invented; assertions check
  the load-bearing substrings ("tree trunk", "FellTree"),
  `ok=false`, `error_kind=precondition`, and that `act()` was
  never called (zero designations at the route level; the
  live census proves it in-game).
- No untrusted-input surface added; no new endpoint; no
  duplicated blocks; no stale docs (behaviour already
  documented by the tree fix).
- Proof scripts: bringup adapted from
  snapshot-section-starvation with only display/ports/track
  changed (:125/5024/8800); probe reads live plants/column,
  censuses designations + FellTree jobs via Lua before/after,
  and exercises the real HTTP routes — no dig-now, no
  keystrokes, no live S2 / Mikey's machine contact.
- Control leg is a real legal dig through the same route
  (designation created), so the refusal is tree-specific,
  not a gate that refuses everything.

Findings: none blocking.

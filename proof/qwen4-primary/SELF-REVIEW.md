# SELF-REVIEW.md — qwen4-primary

Pre-push self-review gate (author re-reading the full diff as
critic). No push by this track; coordinator merges/deploys.

- Chain semantics: `_primary_provider` returns
  `PRIMARY_PROVIDER` (qwen4) unless suspended, then
  `FALLBACK_PROVIDER` (deepseek). In `decide()`, a
  rate-limited starting leg that IS the fallback means qwen4
  was already suspended, so both legs have 429'd → quota
  suspension. A rate-limited qwen4 suspends qwen4 and tries
  deepseek once in the same attempt, budget permitting
  (`MIN_SWITCH_REMAINING_S` unchanged); deepseek 429 there →
  quota suspension. `_suspend_quota` sets both suspensions to
  the same 00:05 UTC target, so the re-probe starts on qwen4.
  All four paths pinned by tests (same-attempt switch,
  both-429 same attempt, fallback-429 next tick, 00:05
  re-probe).
- No behaviour change beyond the swap: budget, breaker,
  parse-retry, timing legs (`primary`/`fallback` = starting
  vs switched leg, as before), error classification, and
  journal labels are untouched; labels still come from the
  serving provider, so a fallback tick journals
  `llm:deepseek-v4-flash`, never qwen4.
- Renames complete: old symbols deleted with no aliases
  (only importer was a test, updated); grep clean across
  src/tests/scripts/docs/README. Historical references
  (2026-12-03 GLM episode, journal fixture rows, README S1
  decisions table) deliberately keep their dated labels.
- Honesty check: the fallback-pace caveat (~$2.32/day vs
  shared $2/day quota → likely quota-suspension on a
  fallback-serving day) is stated in the provider comment,
  `_suspend_primary`, the chain-order test, PROOF.md, and
  HANDOVER-draft.md. No Free Pi reintroduced anywhere.
- Diary: unchanged model, comment now names the shared-quota
  draw. No other FreeInference consumer changed.
- Untrusted input / error paths: no new parsing, endpoints,
  or error classes; nothing to add malformed-input tests for.
- Findings during review: two double-swap artifacts in tests
  (re-probe decider pin, stale comment) caught and fixed
  before the focused run; one comment rewrap. No open issues.
- Live proof owed (coordinator, at deploy): decider tick
  journaled `llm:qwen4-35b-a3b`. Offline suite 7829 passed;
  ruff clean. No scratch stack started, nothing to tear down.

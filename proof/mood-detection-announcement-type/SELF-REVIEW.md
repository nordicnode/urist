# SELF-REVIEW — mood-detection-announcement-type (pre-push gate)

Re-read the full diff as a critic (2026-12-07, before push).
Branch `track/mood-detection-announcement-type`, base
`origin/main` 545e803. Two files changed: `src/dfagent_harness/moods.py`
(+81/−11), `tests/test_moods.py` (+101/−0).

## Checks

- **Untrusted input:** `reports` entries are validated entry by
  entry — non-dict skipped, non-str `text` skipped, type accepted
  only as a stripped str in the set (same coercion rule as
  `day_events._coerce_announcement_type`). A non-list `reports`
  raises `ValueError`, consistent with `citizens` / `artifacts` /
  `notes_text`. Malformed-input tests cover all of it; the
  malformed table never raises. No new parsing of model replies,
  HTTP bodies, or Lua JSON.
- **Error paths:** typed hit → `failed_insane` (typed reason);
  phrase hit → `failed_insane` (heuristic reason); no hit →
  falls through to `unknown` with the missing list, which now
  says "reports" only when both `notes_text` and `reports` are
  absent. No test asserts the old "report text" wording (suite
  green confirms).
- **Duplication:** the `reports` block mirrors the adjacent
  `notes_text` block's shape (name gate + phrase loop) with the
  typed check added; no duplicated logic beyond that deliberate
  mirror. `atype.strip()` is evaluated twice (condition +
  reason) — trivial, kept for readability.
- **Stale comments/docs:** `INSANITY_PHRASES` comment updated
  to fallback-only with the catatonic caveat; the function
  docstring documents `reports` and the type-first rule; the new
  constant's comment cites the live corpus and the deliberate
  exclusions (179/181/283/103). No other doc claims the
  detector is substring-only (checked: `docs/integrations/
  INTEGRATION-R2-17.md` lists only statuses).
- **New public surface:** one new keyword-only parameter
  (`reports`) on an existing function; no new endpoint, no
  daemon/planner/Lua change, no behaviour change for existing
  callers (`notes_text` path untouched, verified by the
  pre-existing tests passing unchanged).
- **Fixture grounding:** the type names and the melancholy /
  raving → 180, berserk → 94 mapping are live-observed values
  from the 1003-announcement scan, not assumed; the catatonic
  gap is stated, not papered over.
- **Scope:** minimal and on-brief. The day-events feed kinds
  were deliberately NOT changed (insanity announcements are
  still feed-dropped; mapping 180/94 → "mood" is a follow-up
  for the coordinator, noted here, not smuggled in).

## Findings

None. Pre-push review done, no issues.

## Verification behind this review

- Offline moods + day-events tests: 181 passed, 7 subtests passed.
- Full offline suite (AGENTS.md invocation): 7445 passed,
  2 skipped, 13 deselected, 1677 subtests passed.
- `ruff check` on both changed files: clean.
- Live proof on scratch fort (see PROOF.md): typed,
  stripped-type fallback, and tantrum exclusion all observed
  against the real Logem fort.

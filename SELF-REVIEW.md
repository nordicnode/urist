# SELF-REVIEW — suggestion-rejection-audit (pre-push gate)

Re-read the full diff as a critic (2026-12-08).

Checks:
- Untrusted input: `event_kind`/`limit` validated in route
  (blank kind 400) and again in `Journal.recent_events`
  (ValueError); kind is a bound SQL parameter, never
  interpolated. MCP `kind` for source=events is quoted into
  the route and re-validated server-side. Replaced-entry
  action names come from `validate_decision_body`-normalised
  entries (action is a non-empty string there); detail capped
  at 300 chars like every other journal event.
- Error paths: events read failure is a 400, never a 500, for
  bad input; journaling the replaced decision is best-effort
  (try/except, same pattern as routes_actions memory events)
  so it cannot break the submit; `on_drop` journaling goes
  through `_reject`/`_log_event`, which already swallows
  journal failures. Parse behaviour unchanged (junk skipped,
  valid actions kept) — pinned by existing
  `test_malformed_action_skipped` plus new on_drop tests.
- Finding (fixed): first cut clamped `recent_events` limit
  to 1000 in the Journal; `diary.py` reads
  `recent_events(limit=10000)` for the diary feed — the clamp
  would have silently shrunk that window. Clamp removed from
  the Journal (route clamps its own limit to 1000), pinned by
  `test_wide_internal_limit_not_clamped`.
- Finding (accepted): `?event_kind=` with a truly empty value
  is dropped by `parse_qs` (absent = decisions shape); a
  blank (`%20`) value reaches the route and 400s. Changing
  global `parse_qs` blank handling would shift other routes'
  defaults — not worth it for this.
- Finding (accepted): `kind` (domain) + `event_kind` together
  → events shape wins, domain ignored. Documented in
  PROTOCOL as separate shapes.
- No duplicated blocks: submit() delegates to
  submit_replacing(); MCP events branch reuses the journal
  route. No new endpoint, so the offline route tests in
  `tests/test_suggestion_rejection_audit.py` cover the new
  shape; MCP dispatch test covers source=events.
- Docs: PROTOCOL journal row (already claimed events) and
  MCP journal row updated; no stale comments found in
  touched code. PROOF.md audit map records the paths
  deliberately not fixed (synchronous HTTP reasons,
  live-loop suggestion/reasoning non-persistence,
  safety-net dedup) so the verdict is not overstated.

Verdict: no remaining issues.

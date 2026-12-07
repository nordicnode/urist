# SELF-REVIEW — store building history (gap R3-P1-1)

Pre-push self-review gate, read as a critic, 2026-12-07. Diff:
8 files, +523/−13 (4 src, 4 tests). No new endpoints.

## Checked

- **Untrusted input validation.** Every new function taking
  untrusted input validates types: `record_buildings` rejects a
  non-int/bool tick, a non-list input, non-dict entries, non-int
  or bool ids, and non-int/bool centre components (a bad centre
  records with `[]`, never crashes); `buildings_in_range` rejects
  non-int bounds; `workshop_map_from_store` skips non-dict rows,
  non-Workshop types, bad ids/centres, and a store without the
  method (AttributeError) or a non-list return; `_workshop_display`
  guards `kind.lower()` with isinstance. Lua JSON is consumed only
  through the existing validated buildings list shape.
- **Error paths end the right thing.** Ingest failures fail open:
  a missing buildings section records nothing (a failed collect
  never marks live buildings demolished); a bad store/map degrades
  the diary phrases to the vague-but-true forms, never kills the
  feed. No tick/run confusion: ingest runs in the daily sampler,
  which already owns the tick; `clear_timeline` wipes the history
  on a clock-going-backwards reload, matching trends/unit_history/
  deaths.
- **No duplicated blocks.** The centre validation in
  `record_buildings` and in `workshop_map_from_store` is
  near-identical by necessity (write side vs read side, different
  shapes: raw Lua list vs stored JSON list); a shared helper would
  couple store.py to day_events.py. Acceptable.
- **No stale comments or docs.** Store module docstring gains the
  new table; schema comment, `clear_timeline` docstring, and the
  diary's workshop-map comment all updated to the new wiring.
  No per-merge/changelog text, no VG/LP numbers in user-facing
  docs (README untouched — no user-facing change).
- **Every new public function has an OFFLINE test that hits it.**
  `record_buildings` / `buildings_in_range` (7 tests),
  `workshop_map_from_store` (5 tests), the diary union (2 feed
  tests), `_workshop_display` subtype forms (2 tests). 15 new
  tests, all passing.
- **No scope creep.** Planner live workshop reads untouched;
  fortress history's journal-counted buildings untouched;
  `earliest_unit_z` pin untouched; no diary/snapshot-shape changes;
  no other R3-P1 items folded in.

## Findings

- None blocking. One noted limitation, recorded in PROOF.md:
  the live scratch-fort proof leg was never run (wind-down) —
  the branch is pushed as a partial result and must not merge
  until the live leg (build a carpenter's workshop via the
  harness; store history row; feed workshops entry) is proven.
- Minor: `workshop_map_from_store` swallows AttributeError/
  TypeError/ValueError from the store call but not DB errors
  (e.g. sqlite3.Error) — consistent with the surrounding feed
  code, which already calls store methods unwrapped. Left as is.

Pre-push review done, no blocking issues. Live proof still owed.

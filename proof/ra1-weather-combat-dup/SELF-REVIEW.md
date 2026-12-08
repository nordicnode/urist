# Self-review — ra1-weather-combat-dup

Read the full diff as critic before push:

- Untrusted/malformed input: `_combat_entries` drops non-dict
  entries; `_is_weather_entry` type-checks announcement_type
  and text before use; dedup keys repr() unhashable field
  values instead of crashing the renderer (caught in review,
  pinned by test). No new endpoint, no new collect.
- Duplication: the weather rule mirrors
  `assembler._is_weather` (type-first WEATHER_*/SEASON_*,
  same prefix fallback) rather than importing assembler into
  the low-level observe layer (assembler imports store/
  attention; observe must stay importable alone). The comment
  names the twin so they are changed together.
- Behaviour change scope: only the Combat reports block of
  render_text. Announcements render unchanged; genuine combat
  (reports-only, non-weather) renders once, including when
  the vector repeats it. Header "last N" now counts shown
  combat entries; "total" remains the game vector size.
- Docs: OBSERVE.md reports row no longer claims the reports
  vector is combat-only / unverified; text-rendering section
  states the dedup. README untouched (internal rendering
  correctness, no user-facing surface change beyond the fix).
- Tests: both new tests grounded in the live scratch records
  (exact ids/times/types/texts); combat shape follows the
  live-observed entry fields. No fixture files changed; the
  recorded fixture has 0 announcements/reports, so its
  expected text is unchanged.
- Proof scripts under proof/ra1-weather-combat-dup/ only;
  scratch stack recorded and torn down rc 0 (PROOF.md).

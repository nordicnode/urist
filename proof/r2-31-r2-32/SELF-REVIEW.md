# Pre-push self-review — r2-31-r2-32

Read the full diff as critic before push.

- Untrusted input: story_beat_sentence / journal_beat_sentence
  type-check every field (non-dict data, non-string fields,
  bool ticks in daemon stamps); malformed table in
  tests/test_story_beats.py covers None/str/list/int payloads
  per kind. No raise paths; generic sentence fallback.
- Error paths: no new endpoints; diary prompt rendering is
  isinstance-guarded; daemon stamp changes keep None on
  malformed tick, same as before.
- Duplication: tick conversion repeated 3x in daemon.py
  (liaison/flood_cleared/flood_detected) — accepted, matches
  the arrivals inline pattern; a helper would touch more
  surface than the fix.
- Double-tell found live and fixed: typed mood beat +
  world-announcement echo both rendered Noted lines;
  _observation_duplicated_by_beat drops the echo only for
  mood-announcement phrasings with the same leading name
  (distress about the same dwarf kept; tested).
- Stale docs: DIARY.md design section, USE_CASES.md,
  EVALUATION.md scorecard, HANDOVER entry in same change.
  RENDERABLE_EVENT_KINDS comment still says mood/flood go
  there when they land — they landed via story_beats
  instead; comment left, set still empty by design (render
  path is observations, not event lines).
- Fixtures grounded: beat payload fields read only what
  events.py emitters carry; live bus row (evt-16) matches
  the strange_mood shape the tests use.
- Suite: exact AGENTS offline invocation, 9290 passed /
  2 skipped / 13 deselected (pre-dedup), re-run on final
  code recorded in PROOF.md. Ruff clean on touched files.
- Scratch stack recorded and torn down rc=0 (PROOF.md).
  Live stack and benchmark scratch untouched.

Findings: none blocking. One accepted duplication (above).

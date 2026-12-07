# PROOF — day-events-insanity-kind (gap R3-P2-10 follow-up)

## Verdict: DONE

The day-events feed no longer drops insanity announcements:
`report_kind` now returns `"mood"` for announcement types
`CITIZEN_LOST_TO_STRESS` (180) and `BERSERK_CITIZEN` (94).

## The change

`src/dfagent_harness/day_events.py`, `_ANNOUNCEMENT_KIND_BY_TYPE`
("Moods" section):

- `"CITIZEN_LOST_TO_STRESS": "mood"`
- `"BERSERK_CITIZEN": "mood"`

That is the only production change: two map entries plus a comment
carrying the live evidence and the deliberate exclusions. No other
code path is touched — `report_kind`'s type-first lookup, substring
fallback, and coercion are unchanged, so behaviour for every other
type is identical by construction.

## Evidence behind the mapping (not re-derived)

Live corpus from the mood-detection-announcement-type track
(`proof/mood-detection-announcement-type/PROOF.md`, branch
`track/mood-detection-announcement-type`, commit 7334779): a
1003-announcement scan of fort region2-00125-04-12-00129-07-03
(Logem fort, 2026-12-07, scratch stack Xvfb :115 / RPC 5015).

- Melancholy + "stark raving mad" → `CITIZEN_LOST_TO_STRESS`
  (180, 7/7 hits).
- Berserk → `BERSERK_CITIZEN` (94, 2/2 hits).
- Full `df.announcement_type` dump 0–338 on the same probe: the only
  insanity-adjacent values are 94, 179, 180, 181, 283.
- Deliberately EXCLUDED, still unmapped: `STRESSED_CITIZEN` (179),
  `CITIZEN_TANTRUM` (181), `POSSESSED_TANTRUM` (283), generic
  `CANCEL_JOB` (103). Catatonic has zero occurrences in the corpus —
  no type observed, none guessed.

No new live scratch proof was required by the brief and none was
run: the change touches nothing live beyond the map (verified by
reading the code path — `report_kind` looks the name up in the map
and nothing else reads these two entries), and the mapping itself
is grounded in the mood track's live corpus above, not in a new
probe. The test texts below are verbatim corpus announcements
(Lòr Mebzuthkin / Bomrek Bêngengkadol / Äs Oslanlumash).

## Tests

`tests/test_day_events.py`, class `TestReportKind` — three new
tests (45 assertions across the file's new tests, 3 new test
methods + 3 subtests):

- `test_insanity_types_map_to_mood`: `report_kind` returns
  `"mood"` for both types, with verbatim corpus texts. None of the
  three texts carries a mood substring, so the type is what puts
  them in the feed — the test would fail on the old map.
- `test_insanity_adjacent_types_stay_unmapped`: negative controls —
  `STRESSED_CITIZEN`, `CITIZEN_TANTRUM`, `POSSESSED_TANTRUM` still
  return `None` (subtests).
- `test_numeric_insanity_type_falls_back_to_substring`:
  `_coerce_announcement_type` accepts name strings only, so raw
  numeric types 180/94 are not a type and fall back to the text
  (which carries no mood substring → `None`), never a raise. The
  Lua side resolves names, so numerics are the malformed-row path,
  not the live one.

## Verification

- `tests/test_day_events.py`: 59 passed, 10 subtests passed.
- Full offline suite (exact AGENTS.md invocation):
  `.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
  TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
  not TestTasksLive and not TestWikiLive"` —
  **7448 passed, 2 skipped, 13 deselected, 1680 subtests passed**
  in 300.87 s.
- `ruff check` (the CI lint gate, Pyflakes F rules per ruff.toml):
  all checks passed on both touched files. (`ruff format --check`
  flags both files, but that is pre-existing: the same two files
  fail the check with this change stashed — the project never
  adopted ruff's style rules and CI runs `ruff check` only.)
- Pre-push self-review: `proof/day-events-insanity-kind/SELF-REVIEW.md`
  (not the root SELF-REVIEW.md).

## Gap register

R3-P2-10 stays CLOSED; its row now records this follow-up as done
(branch `track/day-events-insanity-kind`, this PROOF.md).

## Scratch stack

None started. No scratch DF, daemon, or Xvfb was run for this
track — the change is map-only and its evidence is the mood
track's live corpus, so there is nothing to tear down. Live S2
and the year-run-336 stack were never touched; Mikey's machine
is asleep and was not woken.

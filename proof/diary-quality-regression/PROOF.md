# Proof — diary-quality-regression (R3-P1-4, second pass)

Branch `track/diary-quality-regression`. Note on the branch:
the name already existed from the merged 2026-12-04 track
(remote tip `169fa2a`, pre-rebase; merged to main as
`55d8af4`). The worktree fast-forwarded through merges of
`origin/track/diary-quality-regression` and `origin/main`
(`52233c8`), so the push is a fast-forward, never a force-push,
and the tree diff against `origin/main` is only this track.

## Audit: property map (bar -> source -> coverage)

| Property | Source | Coverage before this track |
|---|---|---|
| Feed carries previous entries + open threads | docs/DIARY.md "How an entry is written"; prompt continuity rules | Covered: `test_recent_entries_carried_for_continuity`, `TestLivePathsCarryThreadsAndEntries`, `TestOpenThreadsSince` (tests/test_diary_feed.py) |
| Per-dwarf personal life in feed (relations/mood/needs) | docs/DIARY.md event bar (a); prompt "use their personal life" | Covered at feed level: `test_single_sample_still_carries_personal_life`, `TestDwarfRecordSocial`. Entry-level use is judgement, not mechanically exact — not forced |
| No stock-report entry | docs/DIARY.md event bar (a)/(b): "Never lead with a stock, a count, or the ledger"; prompt same | Partial: ledger echo, list shape, featured-named, quiet-day cap, stock-interval dating (`TestRecheck8Regression`). **Gap: a stock-level or bare-count lead, and a stock-level close, passed** |
| Arcs carried / no refrain repeat | Prompt: "NEVER repeat a sentence, a joke, or a refrain from a previous entry"; "Say each fact once" | **Gap: verbatim sentence repeat from `recent_entries` (and within the entry) passed — the validator never read `recent_entries`** |
| Close shape | docs/DIARY.md Voice: never close with summary/vow; prompt: never end on drink-zero | **Gap: summary, vow, and drink-zero closes passed** |
| GAP days named honestly | docs/DIARY.md "Gap markers" | Covered: `TestGapMarker` (tests/test_diary_lp8.py), `TestGapAndRealEntries` (tests/test_hal_diary.py) |
| Rejected text logged | diary.py `_rejected_entry_error` | Covered: TestAIWriter rejected-text tests (tests/test_diary_feed.py, "failing sentence" detail) |
| Wound attribution | docs/DIARY.md "First sightings"; HANDOVER wound-count row | Covered: `TestPerDwarfWoundCounts`, `TestNewWoundsToday`, `TestNewlyWoundedDwarvesToday` |
| Relationship direction, stock-interval dating, quiet shape | Re-check 8 blind spots | Covered 2026-12-04: `TestRecheck8Regression` |

## Change

`_check_entry_shape` in `src/dfagent_harness/diary.py`, called
from `_validate_ai_entry` (so the provider writer, the HAL
external writer via `store_validated_entry`, and the rebuild
all share it). Narrow, exact forms only:

- Lead: stock-level sentence ("Drink stands at thirty-five")
  or static bare count ("Seven citizens were in the fort",
  "seven of the ten had no work") with no named dwarf.
  A stock *change* and a numbered *event* ("four dwarves were
  wounded today") pass; a count naming its dwarves passes
  (125-06-22 fixed).
- Verbatim repeat: a sentence of 6+ words repeated within the
  entry or copied from `recent_entries` (case/punctuation
  insensitive; the recent body's ledger fragment never counts).
- Close: summary ("That is the whole of the day"), vow
  ("Tomorrow I will..."), drink-zero, or stock level. A
  stock-change close passes (125-04-02 fixed, re-check 9 PASS,
  closes "Drink went from thirty-five to thirty-three").
- Partial hand-built feeds (no events, no recent entries)
  skip, the `_day_is_quiet` convention; every real
  `build_diary_feed` feed carries both. Malformed feed values
  never crash (test table).

One existing fixture changed: `test_two_days_each_store_ledger_once`
wrote the identical entry on two days; day two now differs,
because repeating day one verbatim is the banned behaviour.

## Proof (offline, and why)

No scratch stack: the code path is feed -> validator, purely
offline; no game state is read. Ports :129/5028/8804 were
checked free and not used. Teardown: no scratch stack was
started, so no teardown rc (nothing to tear down).

`proof.py` builds the feed with the real `build_diary_feed`
from the repo's 125-04-01 Olon fixture, with a prior entry on
disk so `recent_entries` is builder-carried. Before this
track, every degraded case below passed validation (verified
by running the same cases on the base code: all PASS). After:
`proof-output.txt` — good entry PASS, all seven degraded
entries REJECT with the bar named, rc 0.

## Suite / lint

- Diary tests: 444 passed, 165 subtests (test_diary,
  test_diary_feed, test_hal_diary, test_diary_lp8,
  test_rebuild_diary).
- Full offline suite (exact AGENTS.md invocation): 7759 passed, 2 skipped, 13 deselected, 1758 subtests, rc 0. See
  SELF-REVIEW.md for the final count.
- Ruff: clean on changed files.

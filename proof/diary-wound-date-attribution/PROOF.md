# Proof — diary wound-date attribution

Branch `track/diary-wound-date-attribution`, base 9c0a376.
Worktree `/home/mikey/urist-worktrees/diary-wound-date-attribution`.

## Diagnosis (pinned before any fix)

Rebuilt from read-only copies of the live S2 state
(`/tmp/dwd-recon/world.db`, `journal.db`, `events.jsonl`) with
the real `build_diary_feed` + `diary_prompt`:

- **337-03-08**: Edëm Ulzesttulon `was wounded (1 new wound)`,
  `wounds_new_today=1` (wound id 78 first in the 03-08 sample).
  The 03-08 entry is itself a GAP (drink 774 vs 773), so no
  continuity record of the wounding exists.
- **337-03-09**: `wounds_new_today=0`, no `wound_new` change
  anywhere. Wounded 7 of 26, wound_total 22. The only wound
  thread first recorded the previous day is Edëm's
  (`1 wound (first recorded 337-03-08)`; Kib's is 03-07, the
  rest 337-01-01). The prompt the model saw:
  `Wounded: 7 of 26 (22 wounds in total)` — no day number at
  all. Live failure (journal id=7102):
  `diary AI entry claims 1 wounded but the feed says 7 of 26
  are`.
- **337-03-20**: `wounds_new_today=4` (Athel, Bëmbul, Dodók,
  Etur Koloddom, 1 each). The 03-20 entry mentions Athel +
  Bëmbul only — no continuity record of Etur/Dodók.
- **337-03-21**: `wounds_new_today=0`, no `wound_new` change.
  Wounded 10 of 26, wound_total 30. Exactly two threads first
  recorded the previous day: Etur Koloddom + Dodók Edëmathel
  (`1 wound (first recorded 337-03-20)`). Live failure
  (journal id=7147):
  `diary AI entry claims 2 wounded but the feed says 10 of 26
  are`.
- **337-03-10** (the counterexample that decides the fix):
  Edëm 2 + Obok 9 + Tekkud 1 new wounds = `wounds_new_today`
  12 across **3** dwarves. A dwarf-form day claim cannot be
  checked against the wound total.

Ruled out: feed day boundary (diffs are day-exact),
diff/display lag (wound ids and text surface the same day),
validator misattribution (the rejections are correct as
all-time checks), continuity (neither day's number comes from
the recent entries). The model counted the previous day's
first-recorded threads because the feed offered no day-scoped
dwarf number — and on a zero day, no day-scoped number at
all. Pattern, not anecdote: 10 `claims 1 wounded` + 3 `claims
2 wounded` diary_error rows in the live journal.

## The fix

- G0 — the bare-count regex's citizen-noun group
  `(?:dwarves?|...)` did not match the singular "dwarf", so
  "one dwarf was wounded" went entirely unchecked. Fixed to
  `dwarfs?|dwarves` (match group + `has_dwarf` span check).
- Helper `_newly_wounded_dwarf_count(feed)`: distinct dwarves
  with a `wound_new` change; None when the feed carries no
  day-scoped wound truth (not `feed_fresh`). Same source as
  `wounds_new_today`, different aggregation — no new feed key.
- Prompt: the Wounded line always renders the day fact on
  fresh days — `; no new wounds today` when 0,
  `; N new wounds today across D dwarves` when > 0.
- Validator: a day-marked dwarf-form claim is checked against
  the day's dwarf count, with the all-time count as the other
  true reading (M1 precedent); totality wins; a wrong day claim
  rejects naming both numbers. "Two new wounded dwarves" now
  matches instead of staying unverified. Bare claims keep the
  exact all-time check.
- Validator, none-branch and bare-zero, wounded only: a
  day-marked "no dwarf was wounded today" / "no wounds today"
  is checked against the day truth (passes on a 0-day, rejects
  naming the day number otherwise); unmarked claims keep the
  all-time check.

Open question from the brief (bare-count validator requiring
a date or names): **no** — the evidence says the bare check is
not the problem; true all-time phrasings must keep passing
bare, and the fix is day truth for day-marked claims.

## Method

One script, same feed, same stub text, same `write_ai_entry`
call; only the code under test changes:
`proof/diary-wound-date-attribution/run_repro.py`.
BEFORE: throwaway worktree `/tmp/dwd-base-worktree` at
9c0a376. AFTER: this worktree. The script asserts the rebuilt
feeds' ground truth (03-09: 7/26/22/0/0; 03-21: 10/26/30/0/0;
03-20: 10/26/30/4/4; 03-10: 8/26/32/12/3) so a stale copy
fails loudly.

## Results

| case | BEFORE (base) | AFTER (fixed) |
|---|---|---|
| 03-09 "Edëm … was the one wounded dwarf today." | REJECTED — `claims 1 wounded but the feed says 7 of 26 are` (the exact live error, journal id=7102) | REJECTED — `claims 1 dwarf newly wounded today but the feed says 0 newly wounded today (7 wounded in total)` |
| 03-09 "One dwarf was wounded today." (G0) | WROTE (entirely unchecked) | REJECTED, naming 0 newly wounded today |
| 03-09 "No dwarf was wounded today." | REJECTED — `claims no dwarf is wounded but 7 of 26 are` | WROTE (`after-none-0309-diary.md`) |
| 03-21 "Two dwarves were wounded today." | REJECTED — `claims 2 wounded but the feed says 10 of 26 are` (the exact live error, journal id=7147) | REJECTED — `claims 2 dwarves newly wounded today but the feed says 0 newly wounded today (10 wounded in total)` |
| 03-21 "No dwarf was wounded today." | REJECTED | WROTE (`after-none-0321-diary.md`) |
| 03-20 "Four dwarves were wounded today." | REJECTED — `claims 4 wounded but the feed says 10 of 26 are` | WROTE (`after-day-0320-diary.md`) |
| 03-10 "Three dwarves were wounded today." | REJECTED — `claims 3 wounded but the feed says 8 of 26 are` | WROTE (`after-day-0310-diary.md`) |
| 03-10 "Twelve dwarves were wounded today." | REJECTED against the all-time 8 | REJECTED — `claims 12 dwarves newly wounded today but the feed says 3 newly wounded today (8 wounded in total)` — the wound total is not accepted as the dwarf count |

Prompt change, same feeds: 03-09 `Wounded: 7 of 26 (22
wounds in total)` → `Wounded: 7 of 26 (22 wounds in total;
no new wounds today)`; 03-20 `… (30 wounds in total; 4 new
wounds today)` → `… (30 wounds in total; 4 new wounds today
across 4 dwarves)`; 03-10 `… (32 wounds in total; 12 new
wounds today)` → `… (32 wounds in total; 12 new wounds today
across 3 dwarves)`.

Full records: `before/results.json`, `after/results.json`.

## Real-model leg

`run_real.py`: the rebuilt 03-09 feed + DeepSeek v4 flash via
FreeInference, fixed code. **WROTE on the first attempt**
(`after-real-diary.md`). The model did not repeat the "1
wounded" failure: it dated Kib's wound to its first recording
("a wound first recorded two days ago" — Kib's thread is
03-07, correct) and wrote no new-wounding claim. It also
wrote "one of three stressed dwarves" (3 ✓) and "Twenty-two
of the twenty-six are going without something" (22 ✓).

## Suite + ruff

- Worktree (this branch, base 9c0a376): full offline suite
  **6927 passed, 2 skipped, 13 deselected, 1519 subtests
  passed** in 220.84s; ruff clean on diary.py and
  test_diary_feed.py. The 2 skips are
  `test_preset_block_matches_stock_small_region` (+ one sibling
  in test_screen_seeds.py) — they skip where the gitignored
  stock DF extraction `third_party/df_47_05` is absent; a fresh
  worktree has none. Pre-existing, unrelated to this change.
- VM mirror (0c27ae8 + these same edits): 6933 passed, 0
  skipped — reconciles exactly: 6927 + 2 (the stock tests pass
  there) + 4 (tests added on newer main). The branch's own
  number is the worktree one above.
- `tests/test_diary_feed.py` alone: 241 passed, 70 subtests
  passed (VM mirror).

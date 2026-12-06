# Pre-push self-review — diary-wound-date-attribution

Re-read the full diff as critic (diary.py + test_diary_feed.py,
worktree at 9c0a376 + this change). Verdict: **ship it**.
One judgment call is flagged for the coordinator below; it is
deliberate and documented, not an oversight.

## What the diff does

1. `_newly_wounded_dwarf_count(feed)` — distinct dwarves with
   a `wound_new` change; None when the feed carries no
   day-scoped wound truth (not `feed_fresh`).
2. Prompt: the Wounded line always renders the day fact on
   fresh days (`; no new wounds today` at 0, `; N new wounds
   today across D dwarves` above 0).
3. Validator, bare-count: dwarf-form day claims checked
   against the day dwarf count, all-time count as the other
   true reading; totality wins; wrong under both readings
   rejects naming both. "Two new wounded dwarves" now matches
   (keyword_pat extended); bare claims keep the exact
   all-time check.
4. Validator, none-branch and bare-zero (wounded only):
   day-marked zero/none claims checked against the day truth;
   unmarked keep the all-time check.
5. Singular-dwarf regex hole: `dwarves?` → `dwarfs?|dwarves`
   in the bare-count noun group and the `has_dwarf` span
   check. "One dwarf was wounded" was entirely unchecked.

## Untrusted input

- Model text enters through the existing regex machinery;
  the new patterns are the same kind (literal alternations,
  bounded spans). No new parsing of free text, no eval, no
  shell, no file paths from the model.
- The none/bare-zero branches now search `body` with
  `re.IGNORECASE` instead of the lowercased copy, so the
  `m0.start()/end()` offsets used for sentence slicing are
  exact. (The old code never used offsets, so this is a
  strict improvement, not a behavior change in matching.)
- `m0.group(1)` in the bare-zero branch is the matched
  keyword word: every keyword alternation is non-capturing
  internally, verified by reading `_GROUP_KEYWORDS`. The
  group is only read inside `key == "wounded"`.
- `span` / `cut` / `m` in the new dwarf-day block are
  assigned unconditionally earlier in the same `key ==
  "wounded"` block; `g["count"]` is int-guarded by the
  bare-count loop's own gate. `value` is an int from
  `_find_numbers`.

## Error paths (checked, not assumed)

- Day-marked claim + no day truth (lite day, helper None) →
  skipped, never guessed. Verified by
  `test_new_wounded_dwarves_unverified_without_day_truth` and
  the lite-day tests in `TestNewlyWoundedDwarvesToday`.
- Day-marked claim + day truth → passes when the value equals
  the day count OR the all-time count; rejects naming both
  otherwise. Totality (`in all` / `in total`) wins over the
  day reading.
- Day-marked none/zero + day truth 0 → passes; > 0 → rejects
  naming the day number; None → skipped.
- Unmarked claims in all three branches fall through to the
  exact old all-time check. The 03-19 "thirteen wounded"
  all-time phrasing still passes (test in the new class).

## No weakening

- Every number is still checked against a real feed number:
  the day dwarf count comes from the feed's own `wound_new`
  changes, the same source `wounds_new_today` is summed
  from. A wrong number still rejects naming the true one
  (both readings, in the error text).
- New forms are checked, not assumed: "two new wounded
  dwarves" previously sailed through unmatched; it is now
  checked. The singular fix is a tightening (a previously
  unchecked form is now checked).

## Duplication — considered, not extracted

The day-dwarf rule (0 → pass, > 0 → raise naming the day
count, None → skip) appears in three places: the bare-count
dwarf block, the none-branch, the bare-zero dwarf form. The
call sites have different contexts (span/cut vs. sentence vs.
after-match) and different fall-through semantics, so a
shared helper would trade three readable 3-line rules for
one indirection with a flag. Same judgment as the M1 track's
inline day logic. Flagged here so a future reader can
reconsider if a fourth site appears.

## Stale comments / docs / names

- The M1 comment on the keyword_pat adjective is updated
  (it said "two new wounded dwarves" stays unmatched — it no
  longer does).
- `test_new_wounded_dwarves_still_unmatched` →
  `test_new_wounded_dwarves_unverified_without_day_truth`;
  `test_feed_zero_new_wounds_renders_no_day_part` →
  `test_feed_zero_new_wounds_renders_no_new_wounds`.
  Grepped the repo: no remaining reference to either old
  name.
- The prompt comment and the bare-count loop's header
  comment are still accurate. No HANDOVER.md change (the
  coordinator owns it). STATE.md and PROOF.md updated.

## Malformed-input coverage

- The helper guards non-dict dwarf records and non-dict
  changes; the prompt guards `isinstance(new_today, int)`
  and `isinstance(dwarves_new, int)`. The new test class
  covers the malformed angles that matter for this change:
  no `feed_fresh` (helper None), lite feed (day claims
  unverified), and the 03-10 split where the wound total (12)
  must not be accepted as the dwarf count (3).

## Judgment call for the coordinator

The brief said: do NOT build a "newly wounded today" feed
count — `wounds_new_today` already exists, use it. I did not
add a feed key, a diff, or a sample: the helper reads the
`wound_new` changes already present in the feed's dwarf
records (the same source `wounds_new_today` is summed from)
and aggregates them differently. That distinction is the
whole point: `wounds_new_today` counts wound IDS, and the
03-10 feed proves it cannot serve as the dwarf count (12
wounds across 3 dwarves — using it would reject the true
"three dwarves" and accept the false "twelve dwarves",
i.e. it would weaken the validator, which the same brief
forbids). The only way to satisfy both constraints is a
distinct-dwarf derivation from existing data. If the
coordinator reads the brief's line as covering any
newly-wounded-dwarf derivation, this is the place to push
back — but the alternative is leaving the dwarf-form day
claim unchecked, which is the bug this track exists to fix.

## Verification

- `tests/test_diary_feed.py`: 241 passed, 70 subtests passed
  (VM mirror).
- Full offline suite, exact AGENTS.md invocation, in the
  worktree: **6927 passed, 2 skipped, 13 deselected, 1519
  subtests passed**. The 2 skips are the stock-DF-copy tests
  in test_screen_seeds.py (gitignored `third_party/df_47_05`
  absent in a fresh worktree) — pre-existing, unrelated.
  VM mirror (0c27ae8 + these edits): 6933 passed — reconciles
  exactly (6927 + 2 stock tests + 4 tests added on newer
  main).
- Ruff clean on `src/dfagent_harness/diary.py` and
  `tests/test_diary_feed.py` (worktree).
- Scratch before/after proof in
  `proof/diary-wound-date-attribution/`: the failing case
  reproduces on base code first (the exact live errors from
  journal id=7102 and id=7147), the true zero-day sentences
  write after the fix, and a real DeepSeek v4 flash leg wrote
  the 03-09 entry on the first attempt without repeating the
  "1 wounded" failure.

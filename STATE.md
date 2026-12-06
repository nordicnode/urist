# STATE — diary wound-date attribution

Branch: `track/diary-wound-date-attribution`
Worktree: `/home/mikey/urist-worktrees/diary-wound-date-attribution`
Base: origin/main `9c0a376` (m1-end-diary-wound-mismatch merged)

## Diagnosis — PINNED (step 1 done)

**Side pinned: the prompt and the validator have no day-scoped
DWARF truth.** Not a feed off-by-one, not a diff/display lag,
not a validator misattribution. The feed's day boundary is
exact, and the model counts the previous day's first-recorded
wound threads as "wounded today" because the feed offers no
day-scoped dwarf number — and on a zero-new-wound day, no
day-scoped number at all.

### The live facts (rebuilt, not assumed)

Rebuilt from read-only copies of the live S2 state
(`/tmp/dwd-recon/world.db`, `journal.db`, `events.jsonl`) with
the real `build_diary_feed` + `diary_prompt`:

- **337-03-08**: Edëm Ulzesttulon `was wounded (1 new wound)`,
  `wounds_new_today=1`. His wound id 78 first appears in the
  03-08 sample (tick 135955199). The 03-08 entry itself is a
  GAP (drink 774 vs 773), so no continuity record of the
  wounding exists.
- **337-03-09**: `wounds_new_today=0`, NO `wound_new` change
  anywhere. Wounded 7 of 26, wound_total 22. The only wound
  thread first recorded the previous day is Edëm's
  (`1 wound (first recorded 337-03-08)`; Kib's is 03-07, the
  rest 337-01-01). Prompt the model saw: `Wounded: 7 of 26
  (22 wounds in total)` — no day number at all. Live failure
  (journal id=7102, GAP marker): `diary AI entry claims 1
  wounded but the feed says 7 of 26 are`.
- **337-03-20**: `wounds_new_today=4` — Athel Telingtobul,
  Bëmbul Ustuthvúsh, Dodók Edëmathel, Etur Koloddom, 1 new
  wound each. The 03-20 entry mentions Athel + Bëmbul only;
  no continuity record of Etur/Dodók being wounded.
- **337-03-21**: `wounds_new_today=0`, NO `wound_new` change.
  Wounded 10 of 26, wound_total 30. Exactly two threads first
  recorded the previous day: Etur Koloddom + Dodók Edëmathel
  (`1 wound (first recorded 337-03-20)`). Live failure
  (journal id=7147, GAP marker): `diary AI entry claims 2
  wounded but the feed says 10 of 26 are`.
- **337-03-10** (the counterexample that decides the fix):
  Edëm took 2 new wounds, Obok 9, Tekkud 1 — `wounds_new_today`
  would be 12 across **3** dwarves. A dwarf-form day claim
  cannot be checked against the wound total.

### Ruled out

- **Feed day boundary off by one:** the diffs are day-exact.
  03-08 shows Edëm's wound_new, 03-09 shows none, 03-20
  shows four, 03-21 shows none. `_feed_samples` prev/curr
  selection and the tick-to-date mapping are right; one full
  sample per dwarf per in-game day in year 337.
- **Diff vs display lag:** wound ids and their "was wounded"
  text surface in the same day's feed (03-08's feed carries
  Edëm's wound_new the same day the thread dates it).
- **Validator misattribution:** the rejections are correct
  under the validator's contract — a dwarf-form claim is
  checked against the all-time wounded count, and "1 wounded"
  ≠ 7. The validator's gap is the missing day-scoped dwarf
  truth, not a wrong check.
- **Continuity:** neither day's number comes from the recent
  entries — 03-08 is a GAP and the 03-20 entry never mentions
  Etur/Dodók. The only source for the numbers in the 03-09 /
  03-21 feeds is the first-recorded dates on the wound
  threads / per-dwarf lines.

### Pattern, not anecdote

The live journal holds 10 `claims 1 wounded` and 3 `claims 2
wounded` diary_error rows (plus the two named cases above).
The rejected entry text itself is unrecoverable for 03-09 /
03-21: the live daemon ran pre-retention code then
(tracebacks show `diary.py:4919 raise last_exc`, not
`_rejected_entry_error`). The newest row (id=8222) carries
retention-format text, so the retention change has since been
deployed — future occurrences will retain the sentence.

### Same root cause as the M1 track's out-of-scope item — fix here

This is the dwarf-form day claim the M1 end-diary track
explicitly left out ("same shape one level up"). Its root
cause is the same: the day's true story has no passing
phrasing. The wound-NOUN day truth (`wounds_new_today`)
exists; the DWARF day truth does not, and on a zero day the
prompt renders no day number at all. Fixing it here, per the
brief.

### Open question (brief step 2): bare-count validator and dates/names

**Answer: no.** The evidence says the bare-count check is
not the problem — both failures are dwarf-form claims the
validator correctly reads as all-time claims, and true
all-time phrasings ("thirteen wounded", 03-19 entry) must
keep passing bare. Requiring a date or names on every bare
count would reject true all-time statements and would not
have prevented either failure. The fix is the opposite
direction: give DAY-marked claims day ground truth, and
leave bare claims on the all-time check, unchanged.

### Hard-limit note: no new feed key

The distinct newly-wounded-dwarf count is NOT
`wounds_new_today` (wound ids, not dwarves — 03-10: 12
wounds / 3 dwarves — so checking a dwarf claim against the
wound total would weaken the validator: it would accept
"twelve dwarves were wounded today" on 03-10 and reject the
true "three dwarves"). It is derived in the prompt and the
validator from the `wound_new` changes already in the feed's
dwarf records — the same source `wounds_new_today` is summed
from, a different aggregation, no new feed key, no new
diffing. One shared helper, so prompt and validator cannot
drift.

## Fix (to be built)

- G0 — **singular "dwarf" hole in the bare-count regex**
  (found while building the reproduction): `(?:dwarves?|...)`
  does not match the singular "dwarf" ("dwarve" is not a
  word), so "one dwarf was wounded" went entirely unchecked
  — the most natural phrasing for a count of one, i.e. the
  03-09 case itself. Fixed to `dwarfs?|dwarves` in the match
  group and in the `has_dwarf` span check. A tightening (a
  previously-unchecked form is now checked), not a weakening.
- Helper `_newly_wounded_dwarf_count(feed)`: distinct dwarves
  with a `wound_new` change; None when the feed carries no
  day-scoped wound truth (not `feed_fresh` — a lite day's 0
  would be a guess, mirroring `wounds_new_today`).
- Prompt: the Wounded line always renders the day fact on
  fresh days — `; no new wounds today` when 0 (0 wounds
  implies 0 dwarves), `; N new wounds today across D dwarves`
  when > 0. Lite days unchanged (no day number, never guessed).
- Validator, dwarf-form branch: a day-marked claim
  ("today"/"this day" after the keyword, or "new"/"fresh"/
  "newly" before the dwarf state — so "two new wounded
  dwarves" now matches instead of staying unverified) is
  checked against the day's dwarf count, with the all-time
  count as the other true reading (M1 precedent); totality
  wins. A wrong day claim rejects naming both numbers. No day
  truth on a lite day means unverified, never guessed. Bare
  claims keep the exact all-time check.
- Validator, none-branch and bare-zero, wounded only: a
  day-marked "no dwarf was wounded today" / "no wounds today"
  is checked against the day truth (passes on a 0-day,
  rejects naming the day number otherwise); unmarked claims
  keep the all-time check. Without this, the 0-day's true
  story still has no passing phrasing.

## Status

- [x] Step 1 diagnosis pinned (rebuilt feeds 03-08/09/20/21)
- [x] Fix built (diary.py + tests; worktree suite green, see below)
- [x] Scratch before/after proof (failing case reproduces on base code first)
- [x] Offline suite (exact AGENTS.md invocation) green in the worktree
- [x] Ruff clean, pre-push self-review logged (SELF-REVIEW.md)
- [ ] Coordinator merges (I do not merge)

Worktree suite: 6927 passed, 2 skipped (stock DF copy absent
in the fresh worktree — pre-existing, unrelated), 13
deselected, 1519 subtests passed. Ruff clean on diary.py and
test_diary_feed.py.

## Follow-ups (for the coordinator — NOT built here)

- None yet. The retention deploy (live daemon now carries
  rejected-entry text, journal id=8222) postdates the M1
  track's "live runs pre-retention code" note — worth a line
  in HANDOVER.md when the coordinator next touches it.

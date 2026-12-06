# Proof — M1 end-diary wound-count mismatch

Branch `track/m1-end-diary-wound-mismatch`, base 111f5d4.
Worktree `/home/mikey/urist-worktrees/m1-end-diary-wound-mismatch`.

## The fort state (rebuilt M1 feed, 337-04-08)

- Scratch fort `gen2-region7-00332-0-00337-04-08`, 32 citizens.
- Wounded 12 of 32, `wound_total` 31 (per-dwarf 8+5+5+3+3+1×7:
  Aban Godensat 8, Zuntîr 5, Obok 5, Tekkud 3, Bëmbul 3, seven
  dwarves with 1).
- 8 dwarves took exactly 1 new wound each today (wound-id diff
  between run-start and run-end samples).
- Prompt the model saw: `Wounded: 12 of 32 (31 wounds in total)`,
  per-dwarf lines, `was wounded (1 new wound)` × 8.

## Method

One script, same feed, same stub text, same `write_ai_entry`
call; only the code under test changes. The feed is rebuilt
from read-only copies of the M1 scratch `world.db` /
`journal.db` / `events.jsonl` in `/tmp/m1w-recon`. BEFORE:
throwaway worktree `/tmp/m1w-base-worktree` at origin/main
a4b13a6 (HANDOVER-only vs 111f5d4, diary.py identical).
AFTER: the fixed worktree.

Stub entries:

- LIST: "Aban Godensat carries eight wounds, Zuntîr Avuzsebsúr
  five, Obok Sholididen five, Tekkud Udilùst three, Bëmbul
  Ustuthvúsh three, and the rest one each. Aban Godensat sat by
  the still through the long evening, watching the fort hold
  together in silence, and said nothing at all."
- DAY: "Eight wounds were suffered today." + the same Aban
  filler sentence.

## Results

- BEFORE list: REJECTED — `diary AI entry claims 8 wounds but
  the feed says 31` (the exact live M1 error).
- BEFORE day: REJECTED — the same exact error.
- AFTER list: WROTE `diary.md` (see `after-list-diary.md`).
- AFTER day: WROTE `diary.md` (see `after-day-diary.md`).
- AFTER real (DeepSeek v4 flash via FreeInference): WROTE
  `diary.md` (see `after-real-diary.md`). The model wrote,
  unprompted: "Eight new wounds came in today, spread across
  Degël Idenlushôn, Kib Rakustzim, Lorbam Lolokkalur, Lòr
  Tunmuzish, Nil Athelbardum, Tekkud Udilùst, Urvad Avuzamal,
  and Zuntîr Avuzsebsúr. Zuntîr now carries five wounds and is
  highly stressed, yet she was planting seeds this morning —
  the only one of us putting anything into the ground. Aban
  Godensat finished cleaning and then slept; she has eight
  wounds, all from before today." Every number in the entry
  passed validation, including "Twenty-four of us sat idle".

## Conclusion

The mismatch was the validator/prompt defining "wounds"
differently from the two true readings the model can write
(one dwarf's count; the day's new total). Both readings now
have ground truth in the feed and the prompt, and are checked,
not assumed. The M1 end diary that failed 3 times with the
exact error above would now write.

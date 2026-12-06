# STATE — M1 end-diary wound-count mismatch

Branch: `track/m1-end-diary-wound-mismatch`
Worktree: `/home/mikey/urist-worktrees/m1-end-diary-wound-mismatch`
Base: origin/main `111f5d4` (diary-rejected-text-logging merged)

## Diagnosis — PINNED (step 1 done)

**Side pinned: the validator and the prompt define "wounds"
differently.** Not a feed over-count, not a model arithmetic
failure. The feed hands the model three wound numbers and the
validator enforces only one of them (the all-time fort total) for
any bare wound number that is not isolated to a single named
dwarf — so the day's true wound story has no passing phrasing.

### The live facts (rebuilt, not assumed)

The M1 day run (2026-12-06, scratch fort `gen2-region7-00332-0-00337-04-08`,
32 citizens, run `logs/m1-20261206-021921.jsonl`) ended with the
driver logging:

```
POST /v1/control/diary -> HTTP 503: diary AI entry claims 8 wounds
but the feed says 31
```

I rebuilt that exact feed from the run's own scratch state
(`/tmp/m1-day-state/world.db` + `journal.db`, read-only copies in
`/tmp/m1w-recon/`, real `build_diary_feed`, day_start 109200 =
337-04-08). The feed code at HEAD is identical to the M1 run's
tree for diary purposes (`62d07be` touched no diary.py feed code;
`77306b3` is retention-only), so the rebuild reproduces the live
feed:

- Wounded: **12 of 32**, wound_total **31** — the sum of the
  per-dwarf counts (8+5+5+3+3+1×7 = 31), internally consistent.
- Per-dwarf: Aban Godensat **8**, Zuntîr 5, Obok 5, Tekkud 3,
  Bëmbul 3, seven dwarves with 1.
- **8 dwarves took exactly 1 new wound each today**
  (`wound_new` diffs — new wound *ids* between the run-start and
  run-end samples, `dwarves.diff_unit_samples`): the day's
  new-wound total is **8**.
- Prompt the model saw: `Wounded: 12 of 32 (31 wounds in total)`,
  per-dwarf lines (`Aban Godensat: wounded — 8 wounds`), featured
  lines (`was wounded (1 new wound)` × 8), wound threads (6 first
  recorded 337-04-08).

The model's **8** is therefore a true feed fact twice over —
Aban's own count, and the day's new-wound total — but neither
reading is what the validator checks a bare "8 wounds" against.

### The two sentence shapes (both reproduce the exact live error)

The entry text itself is unrecoverable: the M1 tree predates the
retention change, and the `/v1/control/diary` route journals no
`diary_error` row (the M1 scratch journal has none). So the
sentence shape is pinned by reproduction against the rebuilt
feed, with `diary._check_group_claims`:

1. **Per-dwarf list, worst first** — `Aban Godensat carries eight
   wounds, Zuntîr Avuzsebsúr five, Obok Sholididen five, Tekkud
   Udilùst three, Bëmbul Ustuthvúsh three, and the rest one
   each.` → `claims 8 wounds but the feed says 31` (exact live
   string). Mechanism: `_wound_dwarf_in_sentence` returns None
   for a multi-dwarf sentence, so the number falls back to the
   fort total — even though 8 is Aban's true count. Precedent:
   the scratch id=140 entry contains exactly this shape
   (descending list, Aban first).
2. **Day summary** — `Eight wounds were suffered today.` /
   `Eight wounds mark the day.` / `The fort took eight wounds
   today.` → the same exact error. Mechanism: the feed carries
   no day-scoped wound total, so a true "8 new wounds today"
   claim is checked against the all-time 31.

And the day's story has **no passing phrasing at all** today:
`eight wounds` → checked vs 31 (reject); `eight wounded
dwarves` → checked vs 12 (reject, probed); a per-dwarf list →
checked vs 31 on the first number (reject). The retry loop
cannot converge either: it tells the model "the feed says 31",
which fixes neither a list (its numbers *are* the facts) nor a
day claim (31 contradicts the day fact) — the M1 write failed
all 3 attempts, as did the id=140 write (same error ×3).

### Ruled out

- **Feed over-count:** wound_total 31 is the exact sum of the
  12 per-dwarf counts from the run-end citizens the driver
  itself recorded; wounded 12 / total 32 are consistent.
- **Model under-count / bad sum:** 8 is not a failed sum of 31;
  it equals two true feed facts (Aban 8, new-today 8).
- **d13ee23f "newly wounded today" premise:** that track closed
  the premise because newly-wounded-today was 0 on its two
  dates. Here it is 8 by the wound-id diff signal, and the
  claim matches it — this is the validator lacking the
  day-scoped ground truth, not a missing feed count for a
  zero-count day.

### Side findings (not this track's fix)

- **Retention picker can misattribute.** The id=140 retained
  "failing sentence" (the Aban-nine wound list) **passes** the
  validator against its reconstructed feed (8 of 32, total 26)
  — no number in it fires. The true failing sentence ("claims
  1 wounded") is elsewhere in that entry. The retained sentence
  is real entry text, just not the failing one. Follow-up for
  the retention change: the picker ties on shared numbers/words
  and keeps the first best. Evidence: probe2 (b) in
  `/tmp/m1w-recon/probe2.py`.
- **Live S2 daemon runs pre-retention code** (journal
  tracebacks show diary.py:4919 `raise last_exc`, not
  `_rejected_entry_error`): the retention change is merged but
  undeployed, so the 199 live wound-class `diary_error` rows
  carry no rejected text yet. No action here — deploy is the
  coordinator's call.
- **M1 end diary leaves no journal trace at all**: no
  `diary_error` row in the scratch journal, no diary.md in the
  scratch state dir. Only the driver's run-log line records
  the 503. (The route returns the error without journaling it.)

## Fix (both halves of the pinned mechanism; neither weakens the validator)

G1 — **per-dwarf numbers in multi-dwarf sentences.** In the
wound-noun branch, when `_wound_dwarf_in_sentence` returns None
because the sentence names 2+ dwarves, resolve the number
against the dwarf named adjacent to it: the nearest preceding
feed-dwarf name whose text up to the number is only whitespace,
an optional `'s`, an optional carrying verb / `with`, and an
optional possessive/article (and contains no other dwarf name).
Totality words still force the fort total. Still strict: a wrong
per-dwarf number rejects with the per-dwarf message naming the
dwarf and the true count. Preserves
`test_ambiguous_sentence_falls_back_to_fort_total` ("Logem
showed Aba his two wounds" — "his" binds elsewhere, so no
adjacency, fort total stands).

G2 — **day-scoped new-wound total.** `dwarves.diff_unit_samples`
`wound_new` gains a `count` (new wound ids); `build_diary_feed`
sums it into `feed["wounds_new_today"]` on the full-sample path
only (absent on lite days — no ground truth, no guess); the
Counts line renders it (`Wounded: 12 of 32 (31 wounds in total;
8 new wounds today)`); the validator checks a wound-noun number
carrying a newness marker (`new`/`fresh` before the noun, or
`today`/`this day` in the same clause after it) against the day
total **or** the all-time total (a day-marked number equal to
either passes; equal to neither rejects naming both). A
day-marked number with no day total in the feed is skipped, the
existing missing-ground-truth convention. Bare `N wounds` with
no marker keeps the exact current all-time check.

Explicitly out of scope: the dwarf-form day claim ("eight
dwarves were wounded today", checked vs the all-time 12) is the
same shape one level up and the d13ee23f class's territory —
recorded as a follow-up, not built here.

## Verification (done, 2026-12-06)

- Offline suite, exact AGENTS.md invocation, on the worktree:
  6909 passed, 2 skipped, 13 deselected, 1510 subtests passed
  (218.12s). Run twice — once before and once after a
  `_sentence_start` refactor (SELF-REVIEW.md); both green.
- Ruff clean: `ruff check src/dfagent_harness/diary.py
  src/dfagent_harness/dwarves.py tests/test_diary_feed.py` —
  "All checks passed!".
- New tests: 13 methods in tests/test_diary_feed.py
  (TestWoundListSentences 4, TestNewWoundsToday 9), 10 subtests.
  Diary test files alone: 329 passed.
- Scratch live proof: proof/m1-end-diary-wound-mismatch/PROOF.md.
  BEFORE (base code, throwaway worktree at origin/main a4b13a6,
  HANDOVER-only vs 111f5d4): both stub legs reject with the exact
  live error `diary AI entry claims 8 wounds but the feed says
  31`. AFTER (fixed code): both stub legs write diary.md. Real
  DeepSeek leg (FreeInference deepseek-v4-flash) also writes
  diary.md — the model used both fixed phrasings unprompted
  ("Eight new wounds came in today", "she has eight wounds").
- Pre-push self-review: SELF-REVIEW.md (this worktree).

## Recon artefacts (Mikey's machine, /tmp — ephemeral)

- `/tmp/m1w-recon/m1feed.py`, `probe2.py`, `probe3.py` — feed
  rebuild + validator probes; copies of the M1 scratch
  `world.db`/`journal.db`/`events.jsonl` in the same dir.
- `/tmp/m1w-journal.db` — copy of the live S2 journal;
  `/tmp/m1w-m1day-journal.db` — copy of the M1 scratch journal.

- `/tmp/m1w-proof-before-list`, `/tmp/m1w-proof-before-day`,
  `/tmp/m1w-proof-after-list`, `/tmp/m1w-proof-after-day`,
  `/tmp/m1w-proof-after-real` — proof state dirs (diary.md
  outputs copied into proof/m1-end-diary-wound-mismatch/ in the
  worktree); `/tmp/m1w-base-worktree` — throwaway base worktree
  for the BEFORE leg (left in place; remove it when the branch
  is merged).
- `/tmp/m1w-journal2.db` — fresh live-journal copy (max id
  8226): exactly one diary_error row carries retained text
  (id=8222, a food/ledger error, not wounds) — retention is
  deployed, but almost no diary errors have landed since; the
  newest wound rows are still the pre-deploy ones.
- VM mirror ~/workspace/df-agent-harness was cleaned 2026-12-06
  (coordinator: it blocked another track's merge gate) — the
  three edited files were verified byte-identical to the
  worktree diff, then `git checkout --`ed; mirror clean at
  a4b13a6, nothing committed there.

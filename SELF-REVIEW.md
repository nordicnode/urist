# SELF-REVIEW — diary-rejected-text-logging (pre-push gate)

Re-read the full diff as a critic (2 files, +243/-1). Branch
`track/diary-rejected-text-logging` @ origin/main `b80f357`.

## What the diff does

- `src/dfagent_harness/diary.py`: three additions, all in the
  diary writer. `_rejected_excerpt` picks the failing sentence
  or a capped excerpt; `_rejected_entry_error` builds the
  enriched error; `write_ai_entry` collects one (error, kind,
  excerpt) per rejected attempt and raises the enriched error
  instead of `last_exc`. The validator (`_validate_ai_entry`
  and every `_check_*`), the retry prompt, and the retry count
  are untouched.
- `tests/test_diary_feed.py`: 6 new tests in `TestAIWriter`.

## Critic checks

- **Untrusted input:** the retained text IS model output
  (untrusted), and it flows into a raised exception that the
  daemon logs to journal.db and the M1 route returns in a 503
  body. That is the point of the change, and it is bounded:
  every retained sentence/excerpt is capped at 500 chars
  (`_cap_rejected_text`, cut named), at most one line per
  distinct rejection (max_attempts lines), identical repeats
  collapse with a count. No unbounded text reaches the
  journal. The helpers are defensive about the shape of
  model output: non-string/empty text returns the "(empty —
  no text returned)" excerpt, `_split_sentences` and
  `_find_numbers` already tolerate non-strings, and the
  matcher only reads the error string and the text — it never
  evaluates, formats, or executes either. No SQL, no shell,
  no HTML is built from the text; the diary_error detail is
  a plain-text journal column and the 503 body is a plain
  error string.
- **Error paths:** the first line of the raised error is
  byte-identical to the old `str(last_exc)` (test asserts
  it), so `failure_reason` (first line only) and every
  existing message check keep working — the gap marker for a
  failed day is unchanged. A model failure (`client.chat`
  raising) has no text and re-raises unchanged (test
  asserts `RuntimeError("model unavailable")` verbatim).
  `max_attempts=0` (no attempts, `last_exc` None) used to
  raise `TypeError` from `raise last_exc`; it now raises a
  plain `ValueError("diary AI entry produced no output")` —
  a deliberate small hardening of a dead path, not a
  behavior change for any real caller (default 3).
- **The matcher can misattribute a sentence.** The strong
  rule needs a quoted fragment OR a shared number AND a
  shared topical word; a bare number alone is not enough
  (the quiet-day error names "two or three" lines). The
  residual risk is a sentence that shares a number and a
  topical word with the error without being the failing one
  (e.g. a stock sentence when the error is about a different
  stock number). Consequence is low: the line is still a
  sentence from the rejected entry, labeled "failing
  sentence", and the validator error on the same line says
  what actually failed. The fallback (excerpt) covers the
  classes with no single failing sentence (too short, list,
  quiet-day shape, no-featured-dwarf). Live evidence: all
  four AFTER rejections named the right sentence (wound
  list, ledger-echo drink line, idle counts).
- **Duplication:** none new. The number parsing reuses
  `_find_numbers` (digits and word numbers alike — that is
  how the wound case matches "four" against "4"); the
  sentence split reuses `_split_sentences`. The stopword set
  is new and local to the matcher.
- **Stale comments/docs:** the `write_ai_entry` docstring
  gains the retention paragraph; the helpers carry the
  d13ee23f provenance and the boundedness contract. No other
  doc names the old `raise last_exc` behavior (grepped:
  `last_exc` appears only in `write_ai_entry` and
  `_rejected_entry_error`). README/HANDOVER updates are the
  coordinator's, not this track's.
- **Scope:** no validator change, no retry change, no new
  feed count (the brief's explicit prohibition is honored —
  no "newly wounded today" count anywhere in the diff), no
  daemon or route change (both callers pick the text up
  through `str(exc)` with no edits), no catalog change.
- **Tests:** the 6 new tests pin the contract at the
  boundary that matters (the raised error's text), not the
  helpers in isolation — except the two `_rejected_excerpt`
  unit tests, which pin the wound-count sentence and the
  500-char cap directly. The `failure_reason` assertion pins
  the gap-marker behavior. Existing tests that assert on
  `write_ai_entry` raising `ValueError` still pass unchanged
  (the suite is green).
- **Live proof:** the BEFORE/AFTER diary_error rows are from
  a real scratch daemon on a real scratch fort running this
  worktree's code (BEFORE on base code, AFTER after a daemon
  restart on the new code — the AFTER traceback names
  `_rejected_entry_error`), not from a unit test alone. Full
  transcript in
  `proof/diary-rejected-text-logging/scratch-journal-diary-errors.txt`.

## Findings

One nit found and fixed during development: the first draft of
`_rejected_excerpt` computed the token overlap in two
branches (duplicated `re.findall`); simplified to compute
overlap once before the strong check. No behavior change —
the simplification is in the shipped diff and the suite
passes on it. No other issues found.

Pre-push review done.

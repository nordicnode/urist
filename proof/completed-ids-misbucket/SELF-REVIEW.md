# Self-review — pre-push gate (completed-ids-misbucket)

Re-read the full diff as a critic before pushing (AGENTS.md
pre-push self-review gate). Diff: `src/dfagent_harness/events.py`
(+89/−24 across the file), `tests/test_events.py` (+112),
`docs/EVENTS.md` (+4/−2). Proof scripts (`proof/.../bringup.py`,
`prove.py`) are untracked track tooling, not part of the pushed
change except as the repro record.

## What I checked

- **Untrusted input validation.** Every function taking untrusted
  input that the change touches:
  - `note_completed`: unchanged validation (non-int / bool ids
    ignored, never a raise); the only change is the stored value
    shape. The `isinstance(jid, int) and not isinstance(jid, bool)`
    guard is preserved.
  - `note_watcher_completions`: unchanged event-shape validation
    (non-dict events, wrong `type`, non-dict `data`, non-int ids
    all skipped); the four `_completed_ids` writes now store
    `(type-or-None, poll)`. The no-usable-type branch stores
    `(None, poll)` — a deliberate wildcard, matching the untyped
    form, not a guessed key. No new raise paths.
  - `_diff_jobs`: the vanished job's type comes from
    `_job_type_key`, which never raises (malformed records key
    `"?"`). The new code uses `.get(uid)` (no KeyError) and
    unpacks a 2-tuple that only this module writes, all writes
    now storing 2-tuples. `_completed_ids` is in-memory only
    (constructed fresh as `{}`), so no persisted old-shape state
    can reach the unpack. `record_outcome` stays inside the
    existing try/except.
  - The malformed-input table in the tests covers the touched
    parser surface: vanishing jobs with missing, blank,
    whitespace, null, and non-string types, against both a typed
    corroboration (→ vanished) and the untyped wildcard (→
    completed). All 10 subtests pass.
- **Error paths end the right thing.** No new error paths. The
  mismatch path in `_diff_jobs` deletes the stale entry and falls
  through to the existing cancels check, then vanished — the same
  outcome ladder an uncorroborated vanishing already took. No
  tick/run confusion (this is detector code, not the planner
  loop); no HTTP status involved.
- **No duplicated blocks.** The four `note_watcher_completions`
  writes each carry their own one-line comment (they are distinct
  branches with distinct reasons, not a copied block). The
  `_diff_jobs` match/mismatch is a single branch, not a
  duplication of the completed-counting code (the `record_outcome`
  call appears once, inside the match arm).
- **No stale comments or docs.** The `_completed_ids` declaration
  comment was rewritten for the new shape (including the
  same-type residual, stated honestly). The `note_completed`
  docstring still describes the untyped form accurately (the
  wildcard is the untyped form's behaviour). `docs/EVENTS.md`
  now states the type match. The `_COMPLETED_MAX_AGE` comment
  (20 polls of slack) is unchanged and still accurate. No other
  file describes the bare-id keying (grep for `_completed_ids`
  outside `events.py` finds nothing; the EVENTS.md mention was
  the only one).
- **New public surface.** No new public endpoint. The three new
  tests are offline unit tests in the existing accounting class;
  no live test was needed (the live proof is `prove.py`, run
  pre- and post-fix).

## Findings (fixed during the review)

- One of my lines was the only changed line `ruff format`
  would move (`_age_completed_ids` comprehension); joined it to
  one line (87 chars). Re-verified: `ruff check` clean, no
  format-diff hunks touch changed lines.
- Two test-cleanliness fixes: the second-cycle reuse in the
  mis-bucket test now uses a fresh job list literal (no shared
  list aliasing across `detect` calls), and the `_state` helper
  in the malformed table is hoisted out of the subTest loop
  (was redefined per case). Re-ran the accounting class after
  both: 33 passed, 10 subtests passed.

## Residuals / things I did not do

- Same-type id reuse within 20 polls is still indistinguishable
  (documented in the code comment and PROOF.md). No signal
  separates a completion from a same-type reuse under the same
  id; fixing that would need a different corroboration source
  (e.g. the watcher's tick), which the brief does not ask for.
- `unit_death:{uid}` id-only dedup key left untouched (out of
  scope per the brief).
- `ruff format` still reports both touched files (pre-existing
  style only); CI runs `ruff check` per `ruff.toml`, so no
  reformat was done.
- Main's `AGENTS.md` moved under this branch (teardown_scratch
  now also stops a verified port listener when a recorded PID is
  gone); this branch is based on `6a2a761` and does not include
  it. Not merged in — the coordinator owns the rebase/merge.
- The full offline suite (7448 passed) was run before the two
  test-cleanliness edits above; the affected class was re-run
  after them and passes. The edits touch only the new tests'
  internals and cannot affect other tests.

## Verdict

Pre-push review done, no open issues. The fix is minimal (one
map re-keyed, one match in `_diff_jobs`), the pinned untyped
behaviour is preserved by test, the malformed-input surface is
covered, and the live before/after numbers agree with the unit
tests (pre-fix 41 == 41, post-fix 31 == 31, both windows
reconciling).

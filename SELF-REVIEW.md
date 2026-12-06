# SELF-REVIEW — hal-diary-writer (pre-push gate, 2026-12-06)

Re-read the full diff as a critic, not as the author, before
pushing `track/hal-diary-writer`. Base `origin/main` @ `2bedeaa`.

## What was reviewed

- `src/dfagent_harness/daemon.py` — `diary_writer` config +
  `__post_init__` validation + `_record_snapshot` gate.
- `src/dfagent_harness/diary.py` — `parse_diary_date`,
  `is_gap_body`, `_diary_entries`, `has_real_entry`,
  `has_gap_marker`, `last_real_entry_date`,
  `pending_diary_days`, `validate_hal_entry_body`,
  `validate_hal_gap_body`, `store_validated_entry`.
- `src/dfagent_harness/server/routes_diary.py` (new, 400
  lines) — pending/feed/entry/gap.
- `src/dfagent_harness/server/handler.py`,
  `server/__init__.py` — registration + route docstring.
- `scripts/hal_diary.py` (new, 232 lines) — worker CLI.
- `tests/test_hal_diary.py` (new, 835 lines, 36 tests).
- `docs/HAL_DIARY_WORKER.md` (new) — runner brief.
- `STATE.md`, `proof/hal-diary-writer/PROOF.md` and the proof
  scripts.

## Untrusted input — every function taking it validates types

- All four routes take HTTP bodies/query: `validate_hal_entry_body`
  / `validate_hal_gap_body` reject non-dict bodies, unparseable
  or non-DF-calendar dates, empty bodies/reasons (gap reason
  capped at 200 chars). `parse_diary_date` rejects month 13,
  day 29, non-ints. `_check_date` re-guards every date-taking
  route (ended, inside sampled range, no real entry yet) — a
  route cannot be driven to overwrite a real entry or write a
  future day.
- `pending_diary_days` rejects non-int/bool `now_tick` and a
  non-int `earliest_unit_tick` (fail-closed to `[]`).
- `store_validated_entry` validates with `_validate_ai_entry`
  BEFORE `write_ai_body` — no entry can land unvalidated.
- The CLI shape-checks before POSTing and never prints the
  token; the token is read from env or the state-dir file
  only. The daemon error detail echoed by the CLI contains no
  token (verified by inspection: `_error` details are codes
  and messages only).
- No provider import anywhere in the new path: `routes_diary.py`
  imports only `diary` helpers + context + helpers; `hal_diary.py`
  imports only `validate_hal_entry_body`/`validate_hal_gap_body`.
  Pinned by the AST-level `TestZeroProviderTraffic` test.

## Error paths — the right thing ends

- 400 malformed body/date; 409 not-ended / before-record /
  already-written / writer-not-external; 422 thin feed or
  rejected entry (GAP marker written first, in a try/except
  so a marker failure never masks the 422); 503 no daemon /
  no samples / feed build failure. Verified live: 422
  `DIARY_ENTRY_REJECTED` (x2), 422 `DIARY_FEED_THIN`, 200 gap,
  200 entries (x3) — each with the expected journal event.
- `_log` swallows journal exceptions by design (logging never
  fails a route) — deliberate and documented in the code.
- `diary_pending` is intentionally ungated (read-only; the
  coordinator may read it while the daemon owns the diary) —
  documented in the route docstring and the module docstring.
- `diary_feed` with no date and no pending day returns 200
  with `date: null` instead of erroring, so a worker visit
  ends cleanly.

## Duplicated blocks

- One noted: the date-validation block is written out twice,
  in `validate_hal_entry_body` and `validate_hal_gap_body`
  (same `_date_key` + range check, different error wording).
  Left as-is deliberately: the error messages are pinned by
  the malformed-input test table, and a shared helper would
  churn tested code for a 6-line dedup. Recorded, not hidden.
- No other duplication found: feed building is shared
  (`_build_feed`), date guards are shared (`_check_date`),
  validation+store is one call (`store_validated_entry`).

## Stale comments / docs — one found and fixed

- `STATE.md` "Shape" listed `validate_entry_text` as a
  `diary.py` addition. No such function exists; the real one
  is `store_validated_entry`. Fixed in this review pass.
- Everything else checked current: the `daemon.py` config
  comment matches the gate code; the `routes_diary.py` module
  docstring matches the implemented codes (409/422/503);
  `HAL_DIARY_WORKER.md` matches the CLI flags and exit codes;
  `PROOF.md` states the honest gaps (04-10 skipped, 04-13/04-14
  thin but unposted, featured dwarves 0 live).

## Every new public endpoint has an OFFLINE test

`TestHalDiaryRoutes` hits all four routes against a local
test server (fake daemon with config/store/journal/state_dir):
pending, feed (explicit date + no-pending 200 + byte-identical
prompt), entry (lands validated with ledger, journals
`diary_entry`, day leaves pending; broken entry 422 + GAP;
corrected entry replaces GAP; thin-feed 422 + GAP; real entry
never overwritten 409), gap (writes marker, real entry
replaces it, 409 on written day), unended/pre-record/garbage
dates, llm-mode 409s with nothing written, malformed bodies
400. Live tests are additional, not the proof.

## Live verification (scratch only)

Proof in `proof/hal-diary-writer/PROOF.md`: 3 real entries
(04-08, 04-09, 04-11), 2 deliberate 422 rejections with GAPs,
1 explicit gap replaced by a real entry, 1 live thin-feed 422
(04-12). Zero provider traffic (HOME scrubbed, 0 markers in
the daemon log, only `no_hal_decision` model failures).
`diary.html` regenerated with all four dates. One proof-tool
bug found live and fixed: `diary_check.py`'s heading regex
used `.*` under `re.S` and reported one merged entry;
fixed to `[^\n]*` and re-verified (4 entries).

## Findings

1. STATE.md stale function name — fixed.
2. `diary_check.py` regex bug — fixed live, re-verified.
3. Minor date-validation duplication in the two validators —
   noted, deliberately left (pinned messages).
4. STATE.md overwrites the bridge track's STATE.md in this
   diff — expected: STATE.md is the track's root state file
   and the bridge track did the same on its branch. The
   coordinator owns the merge.

No issues blocking the push. Suite green (7142 passed, 2
skipped, 13 deselected, 1562 subtests), ruff clean on all
changed files.

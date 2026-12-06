# Pre-push self-review — designate-dig-bad-tile-flake

Branch: `track/designate-dig-bad-tile-flake`, base `a27598c`.
Reviewer: track agent (HAL). Date: 2026-12-06.

## Scope check

In scope, per the brief: `designate_dig` and its immediate
callers/validators only. The change touches:

- `src/dfagent_harness/actions.py` — `_name_dig_act_error`
  (names refused tiles by shape), new
  `_designate_with_race_retry`, and the step-3 call site in
  `dig_to_completion`.
- `src/dfagent_harness/digging.py` — new `ALLOWED_DIG_SHAPES`
  table only (a data table, no behaviour change to any existing
  function; `verify_dig` untouched).
- `tests/test_actions.py` — 15 tests for the above (11 v1 +
  4 new v2, one reworked).

Out of scope, not done: no dig-site derivation changes, no
tick-budget or planner dig-rule changes, no new dig mechanism,
no UI keystrokes, no `check_dig_box` change, no `verify_dig`
change (its 2026-12-05 false-positive guard is deliberately
preserved — see below), no live daemon / live fort contact.

## What the fix does, in one paragraph

`act_dig.lua` is the first shape gate on the dig path
(`check_dig_box` never gates on shape), so a tile mined
between verification and designation — or already dug when
the call starts (a re-run on a stale box) — is refused as a
bad tile. On a shape refusal, `dig_to_completion` re-reads
the box and designates only the tiles whose CURRENT shape is
allowed for the mode (`ALLOWED_DIG_SHAPES`, the Python mirror
of `act_dig.lua`'s table, pinned against the Lua by a drift
test), dropping the rest. If every tile is already in its
post-dig shape it returns ok "already dug". Dropped tiles
already in post-dig shape are removed from the before-state
the completion watch verifies, so the watch does not fail the
box on a carve this call never made; dropped tiles in any
other shape stay, and the narrowed tiles keep their
before-shapes, so the 2026-12-05 false-positive guard still
stands for them (a cancelled narrowed job leaves its tiles
WALL and the terrain check fails the box). One retry only,
never a loop; every unprovable state re-raises the original
refusal (fail closed).

## Per-hunk review

- `_name_dig_act_error`: groups `bad_tiles` by shape and names
  each group (FLOOR: x,y ...). Unallocated wording and the
  `unallocated_count`-as-true-total rule are preserved
  verbatim; malformed entries still fall back to the raw error.
  No caller depends on the old exact string except the tests,
  which were updated.
- `_designate_with_race_retry`: fail-closed gates in order —
  unknown mode, unreadable tile (before or now), nothing to
  narrow, all-undesignatable-but-not-post-dig, retry failure.
  Row-run grouping reuses the v1 code (unchanged logic, renamed
  `still` -> `keep`). `before_shapes[...]` / `current[...]` in
  `dropped_detail` are safe: the loop above proved neither is
  None for any tile. `DIG_MODES[mode]` in the reason is only
  reached after the allowed-table check, so an unknown mode
  cannot KeyError there.
- Call site: non-precondition `_Fail` re-raises immediately
  (unchanged behaviour). The already-dug return keeps the v1
  shape (`already_dug: True`, `dig_total: None`). The
  before-pop is scoped to dropped tiles whose current shape is
  in `EXPECTED_DIG_SHAPE[mode]` and only runs on the retry
  path; the dedupe branch never reaches it. `before_shapes` is
  used downstream only as `before=` for `verify_dig` calls.
- `ALLOWED_DIG_SHAPES`: values copied from `act_dig.lua`'s
  `allowed` table (Default {WALL}, Channel {FLOOR}, Ramp
  {WALL,FLOOR}, UpStair {WALL}, DownStair {FLOOR,STAIR_UP},
  UpDownStair {WALL,FLOOR}), keyed by CLI mode via DIG_MODES.
  The drift test parses the Lua file and compares all six
  entries both ways (no missing, no extra).
- Tests: mock-level cases cover R1 (mined during the call),
  R2-at-entry (pre-dug, nothing changed), all-dug (race and
  at-entry), genuinely-bad (RAMP, undesignatable and not
  post-dig), mode-specificity (FLOOR is valid for down-stair,
  so no narrow and no "already dug"), unreadable, failed
  retry, and the drift test. The end-to-end cases pin the
  narrowed designate landing and the already-dug ok at the
  `dig_to_completion` level. The mock's `tile_shapes` is
  patched exactly as the LP-13 dedupe test does.

## Behaviour changes a reviewer should notice

1. `dig_to_completion` on a box that is already fully dug for
   the mode now returns ok "already dug" instead of raising a
   precondition refusal. This is deliberate: the terrain goal
   is met. It is mode-specific — a FLOOR box for mode
   down-stair is NOT already dug (FLOOR is not STAIR_DOWN /
   STAIR_UPDOWN) and still refuses.
2. The retry narrows by current shape, not by changed-since-
   verification. The v1 criterion (changed) is gone: it failed
   the R2 case live (job 13416) because pre-dug tiles never
   "changed" during the call.
3. The completion watch's before-state is mutated on the retry
   path only (popped pre-dug tiles). The guard for the narrowed
   tiles is intact; the false-positive scenario (cancelled job
   masquerading as complete) cannot fire through the popped
   tiles because the narrowed tiles' terrain check still fails
   when they are undug.

## Evidence

- Offline: `ruff check` clean on all three files; full suite
  with the exact AGENTS.md invocation: 7042 passed, 2 skipped,
  13 deselected, 1521 subtests passed (2026-12-06, 232.43s).
  Targeted race/dedupe tests: 16 passed.
- Live (scratch fort, RPC 5003, pristine 337-04-08 save):
  see PROOF.md for the before/after rates. Phase E v3 (boxes
  x=110-115, retry path and dedupe path alternating) is the
  after-fix validation; phase A post-fix 100/100, 0 fails.

## v3 addendum (2026-12-06 ~08:30 PT)

Phase E v2 failed the same way as v1 (job 14310, box x=109):
the retry + pop never ran. Root cause, found from the rig
records: phase E designates the box BEFORE calling
dig_to_completion, so the call dedupes onto the rig's own live
job and step 3 (designate + retry + pop) is never reached —
the completion watch then fails on the pre-dug tile with the
before-state unpopped. That is a second, real gap in the fix,
not just a rig artefact: any caller hitting dig_to_completion
with a live job on a partly-dug box (e.g. a re-proposal while
the first job is still running) hits the same verify timeout.
v3 adds the same pop to the dedupe branch, factored into the
shared `_drop_already_dug_before` helper (evidence source:
before-shapes on the dedupe path, re-read current shapes on
the retry path), pinned by a pure-helper test and a
dedupe-level mock test that captures the `before` verify_dig
receives. The rig's phase E v3 alternates the two paths
(retry: clear designations after the partial dig; dedupe:
leave them) so each is exercised live. The v2 run also
showed the poll loop freezing on a re-paused game (cases
x=110/111, tick stuck at 222150 for 60 polls — most likely an
announcement popup, which the rig has no resolver for); the
v3 rig retries the unpause a bounded number of times on a
frozen tick and aborts with that named reason instead of
burning blind polls.

## Phase F addendum (2026-12-06 ~09:00 PT)

The E6/E7 runs proved the dedupe and already-dug paths live
but never fired the narrow retry through `dig_to_completion`
— any live job on the box makes dtc dedupe, and the jobs only
vanish once the box is fully dug (clear+unpause cannot produce
"jobs empty + box partial"). The rig's phase F drives the
helper directly against the real game instead (no game
surgery: no jobs removed, suspended, or faked): a real
`act_dig` refusal feeds the real helper, and the narrowed
designate is verified by `probe_dig` plus the miners digging
the narrowed tiles to completion. The dtc→helper wiring is
covered by the mock end-to-end tests; the helper→real-game
behaviour is covered by phase F (2/2 live). The realistic
production trigger for the designate path remains a G3 cancel
followed by a re-proposal, which is not arrangeable
deterministically — recorded in PROOF.md, not hidden.

## Residual risks / open notes

- The one-retry bound means a tile mined DURING the retry
  itself still fails with the original refusal (fail closed,
  planner retries next tick). Acceptable: the window is ~1s
  and the failure is loud, not silent.
- `ALLOWED_DIG_SHAPES` must be updated if `act_dig.lua`'s
  table ever changes; the drift test is the tripwire.
- The "already dug" ok is a judgement call (see behaviour
  change 1). The alternative — ok=False with a recognised
  reason — would make every stale re-proposal look like a
  failure to the planner; the terrain goal is genuinely met,
  so ok is the honest verdict.

## Did not do

- No merge, no deploy, no live daemon (8766) or live fort S2
  contact. No credential touched. No files outside the track
  scope modified.

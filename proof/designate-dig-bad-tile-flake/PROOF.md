# PROOF — designate-dig-bad-tile-flake

Track: reproduce + diagnose + fix the intermittent `designate_dig`
bad-tile flake (workshop-construction-labors-map, 2026-12-06: 3
occurrences, act_dig validation reporting a bad tile on boxes
verified WALL; direct calls always succeed, retry succeeds; no
exact error text was captured then).
Base: origin/main `a27598c`. Branch:
`track/designate-dig-bad-tile-flake`.
Worktree: `/home/mikey/urist-worktrees/designate-dig-bad-tile-flake`.

Rig: own scratch DF tree
`/home/mikey/urist/scratch/designate-dig-bad-tile-flake/df`, Xvfb
:103, RPC 5003, pristine save `gen2-region7-00332-0-00337-04-08`
(337-04-08, 32 citizens). No daemon: `rig.py` talks direct RPC
and controls pause itself. Live daemon (8766) and live fort S2
untouched. Rig: `proof/designate-dig-bad-tile-flake/rig.py`;
per-attempt records in `rig.jsonl`, summaries in
`rig-summary.json` (note: the summary file holds only the last
run — phase F; `rig.jsonl` is the complete append-only record
of every phase, and this PROOF.md tabulates the rates from it
plus the console logs). Fort state at end of the track: tick ~222k+,
date 337-07-18, 48 citizens, frontier dug through x=123, z=63.

## Diagnosis

`check_dig_box` does NOT gate on tile shape for mode "dig"
(`digging.py`: hazards / reachability only — a dug FLOOR tile
reads as open space, passes, and even counts as the open
neighbour). The first shape gate on the dig path is
`act_dig.lua`'s per-tile validation, which refuses the whole
box with `bad_tiles` when any tile is not a valid shape for
the mode. So a tile mined between the caller's verification
and the designation is refused exactly as the flake reports.
Two shapes of the race:

- **R1** — tile mined DURING the call (between step 2a's
  shape capture and `act_dig`), a ~1–3 s window; requires an
  overlapping live designation.
- **R2** — re-call on a box already partly dug (re-running a
  dig script on the same box, or the planner re-proposing a
  stale site). The more likely workshop mechanism: the
  workshop sequence's boxes do not overlap each other, which
  points to re-runs rather than overlap.

A second, related gap found during validation: when
`dig_to_completion` dedupes onto a live job covering the box,
step 3 (designate + retry) never runs — so the completion
watch verifies against a before-state that still contains the
pre-dug tiles, and `verify_dig`'s before-guard fails the whole
box on them even after the dig completes.

## Before rates (no fix)

- Direct `designate_dig` on verified-WALL boxes: **0 fails in
  210 set calls + 200 clears** (phase A paused x100 + phase C
  unpaused x100). Natural-rate reproduction never happened for
  bare designate.
- `dig_to_completion` on fresh boxes: **0 fails in 20**
  (phase B 5 ok + phase B2 frontier walk 15/15 ok).
- Mechanism proof (phase D), deterministic: box (105,93,63)–
  (105,96,63) verified all WALL, designated ok; miners dug
  all 4 tiles within 5 s unpaused; redesignate raised
  precondition `"not all tiles are a valid shape for Default"`;
  `dig_to_completion` on the same fully-dug box failed the
  same way (jobs at box: []). **Redesignate 1/1 fail, dtc 1/1
  fail.**
- Phase E v1 (fix v1: narrow to tiles unchanged since
  verification): **0/3 ok** — boxes x=106,107,108; each
  spawned a job (13416, 13477, 13929) and dug the narrowed
  tiles, but the completion watch timed out on the pre-dug
  tiles: `box ... dig: designation gone but terrain unchanged —
  (x106, y93, z63) already FLOOR before the dig — no carve
  observed`. Fix v1 was incomplete: pre-dug tiles never
  "changed" during the call, so it kept re-designating them.
- Phase E v2 (fix v2: narrow by current shape + pop pre-dug
  tiles from the before-state on the retry path): **0/1 ok**
  (box x=109, job 14310, same verify timeout; cases x=110/111
  aborted — tick frozen at 222150, see below). The retry never
  ran: phase E designates the box before calling
  `dig_to_completion`, so the call dedupes onto the rig's own
  live job and step 3 is never reached.

## The fix (v3, in the worktree)

- `digging.ALLOWED_DIG_SHAPES` — new table, the Python mirror
  of `act_dig.lua`'s `allowed` table (Default {WALL}, Channel
  {FLOOR}, Ramp {WALL,FLOOR}, UpStair {WALL}, DownStair
  {FLOOR,STAIR_UP}, UpDownStair {WALL,FLOOR}), pinned against
  the Lua by a drift test in `test_actions.py`.
- `actions._designate_with_race_retry` — on a shape refusal,
  re-reads the box and designates only the tiles whose CURRENT
  shape is allowed for the mode, grouped into row runs; drops
  the rest. Returns None (already dug) when every tile is
  already in the mode's post-dig shape. Re-raises the original
  refusal when nothing can be narrowed, a tile is unreadable,
  every tile is undesignatable but not post-dig, or the retry
  fails. One retry only, never a loop.
- `actions._drop_already_dug_before` — drops tiles already in
  post-dig shape from the before-state the completion watch
  verifies, applied on BOTH paths: the dedupe branch (evidence:
  the before-shapes from step 2a) and the retry path
  (evidence: the re-read current shapes). Only already-dug
  tiles are dropped; the narrowed tiles keep their
  before-shapes, so `verify_dig`'s 2026-12-05 false-positive
  guard still stands for them (a cancelled narrowed job leaves
  its tiles WALL and the terrain check fails the box).
- `dig_to_completion` returns ok "already dug"
  (`detail.already_dug`) when the whole box is already in
  post-dig shape. Mode-specific: a FLOOR box for mode
  down-stair is NOT already dug (FLOOR is not STAIR_DOWN /
  STAIR_UPDOWN) and still refuses.
- `_name_dig_act_error` now names refused tiles grouped by
  shape (e.g. `"not all tiles are a valid shape for Default —
  FLOOR: 122,96"`); the unallocated wording and the
  `unallocated_count`-as-true-total rule are unchanged.

`verify_dig` itself is untouched. No dig-site derivation,
tick-budget, or planner dig-rule changes. No new dig
mechanism. No UI keystrokes in the product. DF 0.47.05
deliberate.

## After rates (fix v3, same rig)

- Phase E6 (boxes x=110–115, retry/dedupe alternating):
  **6/6 `dig_to_completion` ok, 6/6 re-call ok "already dug"**.
  Note: the three nominal retry cases deduped onto the
  "cleared" jobs — a paused game never processes the
  cancellation, so the narrow retry still had not run live.
- Phase E7 (boxes x=116–121, retry branch now lets the game
  run until the jobs clear): **6/6 ok, 6/6 re-call ok
  "already dug"**. Retry cases 116/118 became fully dug during
  the unpause poll (already-dug); case 120 deduped onto the
  last remaining job (14817). Lesson recorded: jobs only
  vanish once their tiles are dug, so clear+unpause cannot
  produce (jobs empty + box partial) — the designate path
  with a partial box is nearly unreachable through `dtc` in
  the rig and in production (the realistic trigger is a G3
  cancel followed by a re-proposal).
- Phase F (boxes x=122,123 — the helper driven directly
  against the real game, no game surgery): **2/2 narrow
  retries live**.
  - x=122: shapes WALL,WALL,WALL,FLOOR; refusal `precondition:
    not all tiles are a valid shape for Default — FLOOR:
    122,96`; retry designated 3 tiles, dropped 1;
    probe_dig 3; jobs spawned and all 4 tiles now FLOOR.
  - x=123: shapes FLOOR,FLOOR,WALL,WALL; refusal names FLOOR:
    123,93, 123,94; retry designated 2 tiles, dropped 2;
    probe_dig 2; jobs spawned and all 4 tiles now FLOOR.
- Phase A post-fix re-run: **100/100 designate→clear, 0
  fails** (regression: the fix changes nothing on the
  clean path).

## Gates

- `py_compile` clean on all three edited files.
- `ruff check` clean on `actions.py`, `digging.py`,
  `test_actions.py`.
- Targeted race/dedupe tests: **16 passed**
  (helper narrow R1 + R2-at-entry, all-dug race + at-entry,
  down-stair mode-specificity, genuinely-bad RAMP,
  unreadable, failed retry, Lua drift test, pure pop helper,
  dedupe-level mock capturing verify's `before`, end-to-end
  narrow + already-dug + genuinely-bad at the
  `dig_to_completion` level).
- Full offline suite with the exact AGENTS.md invocation
  (`.venv/bin/python -m pytest tests/ -q
  --ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and
  not TestCatalogLive and not TestDiagnoseLive and not
  TestSitesLive and not TestTasksLive and not TestWikiLive"`):
  **7042 passed, 2 skipped, 13 deselected, 1521 subtests
  passed** (2026-12-06, 232.43 s).

## Incidents during validation (rig environment, not the fix)

- **Frozen tick / announcement textviewer (E2–E3):** tick
  stuck at 222150 for every poll; the current viewscreen was
  `viewscreen_textviewerst`. Resolved with the harness's own
  `announcement_popup.resolve_popup` (capture-then-dismiss):
  "Edëm Lolumasmel, Woodcutter is throwing a tantrum!"
  (CITIZEN_TANTRUM, tick 222108), 1 Enter, verified cleared,
  tick advanced to 222162.
- **Liaison topicmeeting (E4–E6):** the screen moved on to
  `viewscreen_topicmeetingst` (outpost liaison meeting).
  `resolve_popup` cannot clear it (3 Enters, focus stayed
  'topicmeeting'). Resolved with the harness's own
  `dialogs.advance()` — the dipscript jump
  (`resolve_topicmeeting`, proven live 2026-11-27, no
  keypress); the meeting resolved, the bye textviewer appeared
  next tick, the clock ran. Two rig bugs found and fixed along
  the way: the E4 handler shadowed phase E's `out` dict with
  the resolve result (`KeyError: 'cases'`), and the E5 handler
  passed the rig's `cur_year_tick` as `advance()`'s
  `prev_tick`, which compares against the ABSOLUTE tick — every
  comparison read "advancing" and `advance()` no-op'd; fixed
  by passing `prev_tick=None`.
- The rig's frozen-tick handler now runs `dialogs.advance()`
  (the harness's general dialog route), records the audit in
  the case, and unpauses after it. No dialog text is silently
  discarded.

## Open notes

- The one-retry bound means a tile mined DURING the retry
  itself still fails with the original refusal (fail closed;
  the planner retries next tick). The window is ~1 s and the
  failure is loud, not silent.
- `ALLOWED_DIG_SHAPES` must be updated if `act_dig.lua`'s
  table ever changes; the drift test is the tripwire.
- The "already dug" ok is a judgement call: the terrain goal
  is genuinely met, so ok is the honest verdict; the
  alternative (ok=False with a recognised reason) would make
  every stale re-proposal look like a failure to the planner.

# SELF-REVIEW — store building history (gap R3-P1-1)

Pre-push self-review gate, read as a critic. First pass
2026-12-07 (implementation, live proof then owed); second pass
2026-12-08 after rebase onto origin/main @ 6485fc7 and the live
proof, covering the full diff vs origin/main plus the bus-pos
fix found live. (Push history is a fast-forward merge of
origin/main into the old branch tip, tree-identical to the
rebased proof tip — never force-push.) No new endpoints.

## Checked (2026-12-07 pass, still valid after rebase)

- **Untrusted input validation.** Every new function taking
  untrusted input validates types: `record_buildings` rejects a
  non-int/bool tick, a non-list input, non-dict entries, non-int
  or bool ids, and non-int/bool centre components (a bad centre
  records with `[]`, never crashes); `buildings_in_range` rejects
  non-int bounds; `workshop_map_from_store` skips non-dict rows,
  non-Workshop types, bad ids/centres, and a store without the
  method (AttributeError) or a non-list return; `_workshop_display`
  guards `kind.lower()` with isinstance. Lua JSON is consumed only
  through the existing validated buildings list shape.
- **Error paths end the right thing.** Ingest failures fail open:
  a missing buildings section records nothing (a failed collect
  never marks live buildings demolished); a bad store/map degrades
  the diary phrases to the vague-but-true forms, never kills the
  feed. No tick/run confusion: ingest runs in the daily sampler,
  which already owns the tick; `clear_timeline` wipes the history
  on a clock-going-backwards reload, matching trends/unit_history/
  deaths.
- **No duplicated blocks.** The centre validation in
  `record_buildings` and in `workshop_map_from_store` is
  near-identical by necessity (write side vs read side, different
  shapes: raw Lua list vs stored JSON list); a shared helper would
  couple store.py to day_events.py. Acceptable.
- **No stale comments or docs.** Store module docstring gains the
  new table; schema comment, `clear_timeline` docstring, and the
  diary's workshop-map comment all updated to the new wiring.
  No per-merge/changelog text, no VG/LP numbers in user-facing
  docs (README untouched — no user-facing change).
- **Every new public function has an OFFLINE test that hits it.**
  `record_buildings` / `buildings_in_range` (7 tests),
  `workshop_map_from_store` (5 tests), the diary union (2 feed
  tests), `_workshop_display` subtype forms (1 test). 15 tests.
- **No scope creep.** Planner live workshop reads untouched;
  fortress history's journal-counted buildings untouched;
  `earliest_unit_z` pin untouched; no diary/snapshot-shape changes;
  no other R3-P1 items folded in.

## Checked (2026-12-08 pass)

- **Rebase.** Clean onto 6485fc7, no conflicts; the diff vs
  origin/main is the same 4 src + 4 test files as reviewed,
  plus the bus-pos change below. Full offline suite on the
  rebased tree: 7661 passed, 2 skipped, 13 deselected, exit 0.
  Ruff clean on touched files and the proof driver.
- **Bus-pos fix (found live).** `read_day_events` bus path:
  `data.pos` is validated (list/tuple of 3 non-bool ints) before
  use; malformed pos becomes None and the entry simply carries
  no pos — fail open, same as the watch-log path. The merge no
  longer hardcodes `pos: None`; dedup vs raw clusters unchanged
  (raw still wins, its pos carried). Grouping already dropped a
  group pos spanning two places; now exercised on the bus path
  too. 3 new tests, fixture values live-observed (ConstructBuilding
  at [96, 109, 175], tick 102399, worker 5410, job 87).
  Scope check: this is the same consumer chain the gap is about
  (completion pos -> workshop map -> diary phrase); without it
  the live proof's end-to-end leg fails on the bus path. Not a
  drive-by.
- **Live proof honesty.** The proof sequence samples on the
  build day by construction (loop paused during build, first
  sample after completion). The LP-8 catch-up stamping
  convention (missed days stamped with later-observed state) can
  back-date first_seen across a multi-day daemon gap; recorded
  in PROOF.md as a known pre-existing convention, not claimed
  away. The run-log map was proven against an empty run-logs
  dir — the correct isolation for "the live-loop build is not
  in the M1 logs", stated as such.
- **Proof artifacts.** `live_proof.py` + `live-proof.jsonl`
  under proof/; the driver reads the daemon token from the
  state dir and never prints it (checked the JSONL: no token).
  Scratch stack recorded at startup and torn down; verification
  in PROOF.md. Other tracks' processes untouched.

## Findings

- None blocking. The 2026-12-07 limitation (live leg never run)
  is closed: build, store row with build-day first-seen, feed
  workshops entry, completion naming, and demolished-building
  persistence all proven live on VM scratch (PROOF.md).
- Minor, unchanged from first pass: `workshop_map_from_store`
  swallows AttributeError/TypeError/ValueError from the store
  call but not DB errors (e.g. sqlite3.Error) — consistent with
  the surrounding feed code, which already calls store methods
  unwrapped. Left as is.
- Noted, not fixed here: LP-8 catch-up back-stamping of
  first_seen across a daemon gap (above). Pre-existing sampler
  convention shared with trends/unit history; changing it is a
  separate track's call.

Pre-push review done, no blocking issues. Live proof complete.

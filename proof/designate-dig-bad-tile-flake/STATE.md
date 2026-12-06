# STATE.md — designate-dig-bad-tile-flake

Track: reproduce + diagnose + fix the intermittent `designate_dig`
bad-tile flake (workshop-construction-labors-map, 2026-12-06: 3
occurrences, act_dig validation reporting a bad tile on boxes
verified WALL; direct calls always succeed, retry succeeds; no
exact error text was captured then).
Base: origin/main a27598c. Branch: track/designate-dig-bad-tile-flake.
Worktree: /home/mikey/urist-worktrees/designate-dig-bad-tile-flake.

Rig: own scratch DF tree
/home/mikey/urist/scratch/designate-dig-bad-tile-flake/df, Xvfb :103,
RPC 5003, pristine save gen2-region7-00332-0-00337-04-08 (337-04-08).
No daemon: rig.py talks direct RPC and controls pause itself, so no
daemon loop can unpause the game mid-call. Live daemon (8766) and
live fort S2 untouched.

## Progress

- 2026-12-06 ~07:05 PT: brief read; workshop PROOF.md / STATE.md /
  dig_stone.py / dig_more.py / dig_big.py read. The workshop record
  has no exact error text — the rig captures per-call tick, pause
  state, per-tile shapes before, exact result/exception, and an
  immediate re-probe on failure.
- ~07:10 PT: worktree created at a27598c. Code read: designate_dig
  (actions.py:1516) = _check_box (bounds only) -> probe_dig before
  -> act_dig.lua (per-tile shape validation, refuses with bad_tiles)
  -> _flag_process_dig -> probe_dig after (verifies all tiles
  designated). dig_to_completion designates via designate_dig after
  check_dig_box + probe_jobs_at + tile_shapes.
- ~07:15 PT: rig written (rig.py: phase A paused designate->clear
  x100 with double-designate every 10th; phase B dig_to_completion
  x10 fresh boxes, the original path; phase C unpaused designate
  x100, testing the "game is left paused throughout" assumption).
  DF tree copy started (7.6G from third_party/df_47_05).

## Open questions

- None yet; reproduction run pending rig start.

## Results so far

- Phase A (paused designate->clear x100, +10 double-designates):
  0 fails. Phase C (unpaused designate x100): 0 fails. Direct
  `designate_dig` on verified-WALL boxes does not flake in 210
  set calls + 200 clears (tick now read correctly as
  cur_year_tick — the first A run read frame_counter=0, rerun
  clean; tick 109713 at the second run's start).
- Phase B first attempt (10/10 "fails") was a rig bug, not the
  flake: my scan picked boxes deep in solid rock and
  check_dig_box refused them all as unreachable ("no open tile
  beside it at the same level") before designate_dig was ever
  reached. Phase B fixed to the workshop track's exact 15 boxes
  in order; running.
- Code finding (grounds the diagnosis): check_dig_box does NOT
  gate on tile shape for mode "dig" (digging.py: hazards /
  reachability only; a dug FLOOR tile reads as open space and
  passes, and even counts as the open neighbour). The first
  shape gate is act_dig.lua's validation. So a tile mined
  between the caller's verification and act_dig's check is
  refused exactly as the flake reports. Phase D (mechanism
  proof: partially-dug box -> designate_dig) tests this live.
- Workshop daemon log check: the 8787 daemon's loop was PAUSED
  during the digs ("tick skipped (loop paused or not ready)"),
  no decider actions — but its pause_guard re-paused the game
  ("game was running while loop paused; re-paused"), so the
  game was unpaused in stretches while the dig scripts ran
  (their own _wait_for_paused bursts unpause it). No concurrent
  dig actions from the daemon.
- Phase B (workshop boxes, 15): 5 ok, 10 refused unreachable —
  the workshop list assumed (95,93-96) already open (it had dug
  ~68 tiles by then), which the pristine fort does not have.
  Phase B2 frontier walk (15 boxes, columns x=93,95-104 y=93-96
  + row y=97-100 x=99-102, skipping partially-dug x=94): 15/15
  ok, 0 fails.
- Phase D — REPRODUCED deterministically: box (105,93,63)-
  (105,96,63) verified all WALL, designated ok; miners dug all
  4 tiles within 5s unpaused; redesignate raised precondition
  "not all tiles are a valid shape for Default"; dig_to_completion
  on the same fully-dug box failed the same way (jobs at box: []).
  Proves check_dig_box passes a fully-dug box and act_dig is the
  first shape gate.
- Diagnosis: a race between verification and designation, in two
  shapes — R1 (tile mined DURING the call, ~1-3s window) and R2
  (re-call on a box already partly dug; the more likely workshop
  mechanism — workshop boxes do not overlap each other, which
  points to re-runs). Natural-rate reproduction never happened
  for bare designate (0/210 direct, 0/20 dtc before D).
- Fix v1 (shipped, then superseded): `_designate_with_race_retry`
  narrowed to tiles unchanged since verification + named bad
  tiles by shape in `_name_dig_act_error`. Phase E v1 (boxes
  x=106,107,108, partial dig then dtc) showed v1 incomplete:
  all 3 cases spawned a job (13416, 13477, 13929) and dug the
  narrowed tiles, but the completion watch timed out on the
  pre-dug tiles — verify_dig's before-guard fails any tile
  already in post-dig shape at verification, and v1 kept
  re-designating pre-dug tiles (they never "changed").
- Fix v2 (current, in worktree): the retry narrows by CURRENT
  shape against `digging.ALLOWED_DIG_SHAPES` (new table, Python
  mirror of act_dig.lua's `allowed`, pinned by a drift test in
  test_actions.py) — a tile is kept only while its current shape
  is allowed for the mode, dropped otherwise, whether it raced
  out or was dug before the call. All-undesignatable + all in
  post-dig shape -> ok "already dug" (mode-specific: FLOOR is
  not post-dig for down-stair). Dropped tiles already in
  post-dig shape are popped from the before-state the watch
  verifies, so the watch no longer fails the box on a carve
  this call never made; narrowed tiles keep their before-shapes,
  so the 2026-12-05 false-positive guard still stands for them.
  One retry only. Tests: 16 targeted race/drift/dedupe cases
  (11 in v1, 14 in v2, 16 in v3).
- Gates (2026-12-06, v2): py_compile clean; `ruff check` clean
  on actions.py / digging.py / test_actions.py; targeted race
  tests 14 passed; full offline suite with the exact AGENTS.md
  invocation: 7040 passed, 2 skipped, 13 deselected, 1521
  subtests passed (225.87s). Phase A post-fix re-run (A2):
  100/100, 0 fails.
- Phase E v2 FAILED the same way as v1 (job 14310, box x=109,
  verify timeout on the pre-dug (109,96) tile; x=109 is now
  all FLOOR — the job dug everything, only verify failed).
  Diagnosis from the rig records: phase E designates the box
  BEFORE calling dig_to_completion, so the call dedupes onto
  the rig's own live job and step 3 (designate + retry + pop)
  never runs — the retry was never exercised by phase E at
  all. The dedupe path is a second real gap: any call with a
  live job on a partly-dug box hits the same verify timeout.
  Cases x=110/111 aborted: tick frozen at 222150 for all 60
  polls (game re-paused mid-loop, most likely an announcement
  popup — the rig has no popup resolver).
- Fix v3 (current, in worktree): the same pop factored into
  `_drop_already_dug_before` and applied on BOTH paths —
  dedupe branch (evidence: the before-shapes from step 2a)
  and retry path (evidence: re-read current shapes). Tests:
  +2 (pure helper, dedupe-level mock capturing verify's
  `before`) = 16 targeted tests passing. Gates v3: ruff clean;
  full suite 7042 passed, 2 skipped, 13 deselected, 1521
  subtests passed (232.43s).
- Phase E v3 RUNNING (boxes x=110-115, retry/dedupe paths
  alternating; poll loop retries the unpause on a frozen tick,
  bounded). Before rate: E v1 0/3 ok, E v2 0/1 ok (2 aborted)
  — all verify timeouts on pre-dug tiles, retry never reached.
- Phase E v3 (first run) ABORTED 6/6: tick frozen at 222150
  for every case, 18 re-unpauses all "succeeded" yet the tick
  never moved. Probe: current viewscreen was
  `viewscreen_textviewerst` — a force-pause announcement
  textviewer. Resolved with the harness's own
  announcement_popup.resolve_popup (capture-then-dismiss):
  "Edëm Lolumasmel, Woodcutter is throwing a tantrum!"
  (CITIZEN_TANTRUM, tick 222108), 1 Enter, verified cleared,
  tick advanced 222150 -> 222162. The game had been stuck
  since the tantrum popped at the end of E2 case 109.
- Phase E v4 CRASHED (rig bug, not product): KeyError 'cases'
  — my frozen-tick handler reused the name `out` for the
  resolve_popup result, shadowing phase E's `out` dict. Also
  the screen had moved on: `viewscreen_topicmeetingst` (the
  outpost liaison meeting) was up, and resolve_popup could not
  clear it (3 Enters, focus stayed 'topicmeeting'). The
  liaison meeting is a KNOWN dialog: dialogs.resolve_topicmeeting
  (dipscript jump to farewell, proven live 2026-11-27, no
  keypress). Rig fixed: frozen-tick handler now calls
  dialogs.advance() (the harness's general dialog route —
  textviewer capture-dismiss + topicmeeting jump), records the
  audit in the case, unpauses after it (advance never unpauses,
  VG-36c), up to 5 interventions per case; `out` shadowing
  fixed. Boxes x=110-115 re-cleared.
- Phase E v5 RUNNING (same 6 boxes, advance() route).
- Phase E v5 ABORTED 6/6 again — but the cause was a RIG bug,
  not the game: advance() kept returning "clock advancing; no
  blocking modal" while the tick stayed frozen. Probe: focus
  is STILL 'topicmeeting', and the tick readers agree (lua
  222162, collect absolute 136100562 — both frozen). The bug:
  the rig passed its cur_year_tick (222162) as advance()'s
  prev_tick, but is_blocking compares against the ABSOLUTE
  tick (136100562) — so tick_after <= baseline was always
  False and advance() no-op'd. Fix: pass prev_tick=None (no
  baseline; a modal focus is assumed blocked — exactly what
  the frozen-tick evidence already established). E6 running
  with the fix; boxes re-cleared.
- Phase E v6 (fix v3, advance() route): **6/6 dtc ok, 6/6
  re-call ok "already dug"** (boxes x=110-115; liaison
  meeting resolved on try 1, clock ran from try 2). BUT the
  three nominal retry cases deduped onto the "cleared" jobs —
  a paused game never processes the cancellation — so the
  narrow retry still never ran live.
- Phase E v7 (retry branch now unpauses until the jobs
  clear): **6/6 ok, 6/6 re-call ok already-dug** (x=116-121).
  Retry cases 116/118 became fully dug during the unpause
  poll (already-dug); 120 deduped onto the last remaining job
  (14817). Lesson: jobs only vanish once their tiles are dug,
  so clear+unpause cannot produce (jobs empty + box partial);
  the designate path with a partial box is nearly unreachable
  through dtc (realistic trigger: a G3 cancel + re-proposal).
- Phase F (helper driven directly, no game surgery): **2/2
  narrow retries live** (x=122: refusal names FLOOR 122,96,
  retry designated 3, probe 3, all FLOOR after; x=123:
  refusal names FLOOR 123,93/123,94, retry designated 2,
  probe 2, all FLOOR after). Live-proven on all paths: dedupe
  10/10 dtc ok (E6 6 + E7 4), already-dug dtc 2/2 (E7 116/118)
  plus 12/12 re-calls ok already-dug, narrow retry 2/2 (F).
- PROOF.md written. SELF-REVIEW.md written (incl. v3
  addendum). Ready to commit + push.

## Remaining

1. Commit + push branch track/designate-dig-bad-tile-flake.
2. Hand back the full report to the parent agent.

# STATE — snapshot-affordance-layer (wind-down stop, 2026-12-05 ~10:00 PT)

Branch: `track/snapshot-affordance-layer`, base origin/main `a293568`.
Work stopped mid-proof by Mikey's wind-down order (2026-12-05 ~09:56 PT).
The implementation is complete and tested; the live A/B proof is NOT.
This file is the resume point for the next coordinator.

## What is DONE
- Affordance layer implemented: `src/dfagent_harness/affordances.py`
  (new, ~700 lines, 16 families: brew, cook, craft, carpenter, weave,
  garments, slab, smelt, forge, charcoal, build, dig, gather, farm,
  manager-order, depot). Per family AVAILABLE or BLOCKED with the
  specific blocker + concrete unblock step. Unknown is never zero: a
  family whose deciding stock key is missing is omitted, never BLOCKED.
- Wired into the snapshot: `assembler.py` (section after Attention,
  priority 90, cuts to a one-line compact form; diffs to
  "affordances: unchanged" when unchanged), `daemon.py`
  (`_record_snapshot` passes `farm_plan` + `manager_present`),
  `server/routes_observe.py` (HTTP route passes `farm_plan` only —
  deliberately no nobles probe while unpaused).
- Tests: `tests/test_affordances.py` (new, 80 tests, all passing) +
  `tests/test_assembler.py` token pin updated 1100 -> 1465 (+365, the
  fixture state's degenerate buildings list blocks every workshop
  family with full unblock text; documented in the test comment).
- Ruff clean on the whole tree. Catalogs re-measured UNCHANGED:
  driver compact 43212/43300, live 37257/37500 (no catalog prose added).
- Smoke-tested (script `/tmp/sa_smoke.py`, not in repo): healthy fort ->
  all 16 families available; shortage fort (stone 0, barrels 0, plants 0,
  food 0, fuel 0, bars 0, thread 0, cloth 0, only Still+Kitchen) ->
  15 blocked + build ready with correct per-kind split.
- Three real bugs found and fixed during development (see SELF-REVIEW.md):
  `_workshop_unblock` site-tuple bug, `_ore_complete` list-form BOULDER
  bug, `daemon.py` `manager_present=_manager_present()` call bug.
- SELF-REVIEW.md written (untracked, pre-push self-review).

## What is NOT DONE — the A/B scratch proof
- Arm A (baseline, base code, no affordance section) ran only ticks 1-6
  (+ tick 7 snapshot) of the planned 16 ticks (--days 2), then was
  stopped by the wind-down. Partial result exists (see below).
- Arm B (treatment, this branch's code) NEVER RAN. No before/after
  futile-rate comparison exists. The layer's live behavior through the
  daemon + driver is UNOBSERVED (only unit/integration tests + smoke
  script cover it).
- Full offline suite: GREEN on the final re-run (2026-12-05):
  6742 passed, 2 skipped, 13 deselected, 1498 subtests passed.
  Ruff: all checks passed. Catalogs: driver 43212, live 37257.

## Arm A partial result (baseline — the number Arm B must beat)
- 28 executed proposals, 22 in covered families, 14 ok=0:
  FUTILE RATE 63.6% in covered families (overall 19/28 ok=0).
- dig 6/6 failed (3x `designate_dig() missing 1 required positional
  argument: 'box'` transport failure; 3x "dig site refused: this would
  open a new entrance to the surface").
- farm 12 proposals, 8 failed (plump helmets on sunlit plots x5,
  prickle berries in wrong biome x2, +1 more).
- brew 1/1 ok, carpenter 3/3 ok. Uncovered: labor_toggle 3/4 ok=0,
  task:gather 2/2 ok=0.
- The model retried the same failed dig/farm proposals tick after tick.
- Evidence: `proof/arm-a-run-partial.jsonl` (run log),
  `proof/arm-a-analysis.txt` (analyzer output), `proof/analyze.py`
  (analyzer; run as `python3 proof/analyze.py <run.jsonl> <label>`).

## Exact resume point (to finish the proof)
Prerequisites still in place on Mikey's machine (nothing was deleted):
- Scratch DF install: `/home/mikey/urist/scratch/snapshot-affordance-layer/df`
  (reflink copy of third_party/df_47_05; saves cleared except the fort below).
- Pristine fort save: `/home/mikey/urist/scratch/snapshot-affordance-layer/pristine-save/gen2-region7-00332-0-00337-04-08`
  (S2 Mörulethad, date 337-04-08, drink 828, citizens 32, stone 0).
  The save currently in the scratch DF's `data/save/` is the same folder
  (loaded once; AUTOSAVE=NONE, no quicksave happened, so it should still
  be pristine — but restore from pristine-save anyway before each arm).
- Arm state dirs (configs already written, diary off, loop paused,
  decider llm, live-matching intervals, poller slowed — see below):
  `~/.config/df-agent-harness-scratch-affordance-base` (Arm A, used) and
  `~/.config/df-agent-harness-scratch-affordance-layer` (Arm B, fresh).
- Helper scripts on Mikey's machine: `/tmp/sa_load.py` (RPC load-save +
  pause verify), `/tmp/sa_probe.py` (collect + print state),
  `/tmp/sa_rpc_timing.py` (RPC latency check).

Steps:
1. Restore the pristine save into the scratch DF's `data/save/` (rm the
   old folder first).
2. Start Xvfb `:102`, start the scratch DF with `DFHACK_PORT=5002
   DISPLAY=:102 TERM=xterm LD_LIBRARY_PATH=<deblibs>` (`./dfhack`,
   detached; deblibs path via `deblibs.deblibs_ld_library_path`).
   Verify RPC 5002 listening; DF PID is the `Dwarf_Fortress` one.
3. Load the save: `/home/mikey/urist/.venv/bin/python /tmp/sa_load.py`
   (uses `load-save` via RPC port 5002; waits for load; verifies pause).
   NOTE: `scripts/reload_fort.py` is LIVE-ONLY (hardcoded port 5000 +
   kills the main DF) — never run it for scratch.
4. Start the Arm B daemon FROM THE WORKTREE:
   (the worktree has no .venv — use the MAIN venv binary with the
   worktree's dfh.py):
   `/home/mikey/urist/.venv/bin/python /home/mikey/urist-worktrees/snapshot-affordance-layer/scripts/dfh.py start --port 8771 --df-port 5002 --display :102 --state-dir ~/.config/df-agent-harness-scratch-affordance-layer`
5. Verify the Arm B snapshot HAS the Affordances section before driving:
   `curl -H "Authorization: Bearer $(cat <state-dir>/token)"
   http://127.0.0.1:8771/v1/snapshot` and grep for "Affordances".
   (Arm A baseline snapshot verified: NO Affordances section.)
6. Run the driver (from the MAIN checkout — the driver is version-agnostic
   for this proof; the snapshot content is what differs):
   `/home/mikey/urist/.venv/bin/python scripts/m1_driver.py --days 2
   --daemon-url http://127.0.0.1:8771
   --token-path ~/.config/df-agent-harness-scratch-affordance-layer/token
   --state-dir ~/.config/df-agent-harness-scratch-affordance-layer
   --out /tmp/sa_armB_run.jsonl`
   Expect ~15-25 min for 16 ticks (snapshot ~60s + model call per tick).
7. Analyze both arms with `proof/analyze.py` and compare futile rates.
   Also count unblock proposals (model proposing the unblock step instead
   of the blocked action) by reading `model_reason` in the run logs.
8. Teardown (see below) and report.

## Scratch stack state at wind-down (all torn down, verified)
- Arm A driver: SIGINT'd, exited cleanly, game verified PAUSED.
- Arm A daemon (pid 1678844, :8771): stopped via `dfh.py stop`.
- Scratch DF (pid 1663718, cwd-confirmed
  `/home/mikey/urist/scratch/snapshot-affordance-layer/df`): SIGKILLed.
- Xvfb :102 (pid 1663655): killed; `/tmp/.X11-unix/X102` +
  `/tmp/.X102-lock` removed. Ports 8771 + 5002 free.
- Live untouched throughout: DF pid 25808 (RPC 5000), daemon :8766,
  Xvfb :99 all still running at teardown.
- Free for reuse on resume: display :102, RPC 5002, HTTP 8771
  (verified free at wind-down; re-verify before reuse — other tracks
  are active on :90-:105 / 5000-5004 / 8766-8781).

## Gotchas found during setup (for the resume)
- Driver preflight `GET /v1/pause` (15s timeout) refused TWICE with
  "pause flag unreadable: timed out". Root cause: the daemon's EventPoller
  fires every 10s while paused and its slow sections hold the shared RPC
  lock for seconds on this fort, starving the 15s read. Fix applied IN
  THE ARM CONFIGS ONLY (not repo code): `fast_interval` 30, 
  `paused_interval` 60, `slow_interval` 300. After that, preflight
  passed first try (drink 828, citizens 32). Keep those values for Arm B.
- Driver actions are NOT written to the daemon journal (0 decisions in
  the Arm A journal) — the metric source is the DRIVER RUN LOG
  (`kind: "action"` records), not journal.db. `proof/analyze.py` reads
  the run log.
- The driver's first snapshot takes ~60-75s (full collect + cold-cache
  areas scan). Do not mistake it for a hang.
- The driver quicksaves on clean exit (rc 0) — always restore the
  pristine save before the next arm.

## Findings for the queue (observed, not part of this track)
- `designate_dig` transport failure: the driver/model proposed digs
  without the required `box` param (3x in Arm A ticks 1-6) — the
  model keeps retrying the same broken call. Driver-side proposal bug.
- `labor_toggle` 3/4 ok=0 in Arm A — stale citizen names (matches the
  live journal's "no such citizen" failures). The affordance layer
  deliberately does NOT cover labor_toggle (undecidable); still worth
  a queue item.
- `task:gather` 2/2 ok=0 in Arm A.
- Dig affordance limitation: the family verdict covers the DERIVED site;
  the model can still invent its own bad coordinate (e.g. a site that
  would open a new entrance) and fail. Worth a queue note, not a
  blocker for this track.

## Files changed (all in worktree, to be committed at wind-down)
- M src/dfagent_harness/assembler.py
- M src/dfagent_harness/daemon.py
- M src/dfagent_harness/server/routes_observe.py
- M tests/test_assembler.py
- ?? src/dfagent_harness/affordances.py
- ?? tests/test_affordances.py
- ?? proof/arm-a-run-partial.jsonl, proof/arm-a-analysis.txt,
  proof/analyze.py
- STATE.md (this file, committed)
- SELF-REVIEW.md (untracked, pre-push self-review — do NOT commit)

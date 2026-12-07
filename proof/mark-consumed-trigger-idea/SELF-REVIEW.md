# SELF-REVIEW — mark-consumed-trigger-idea

Pre-push self-review gate (AGENTS.md standing rule), read as a
critic. No `src/` or `docs/` change landed on this branch — the
deliverable is proof-only (probe scripts + data + PROOF.md) — so
there is no production code to gate; this review covers the probe
scripts as written and every number PROOF.md asserts.

## Scope reviewed

- `proof/mark-consumed-trigger-idea/probe_dead_watch.py` (498-iteration
  watch, two-tier polling)
- `proof/mark-consumed-trigger-idea/probe_reload.py` (quicksave +
  restart + load-save)
- `proof/mark-consumed-trigger-idea/probe_overlap.py` (re-mark /
  chop / unmark-remark)
- `proof/mark-consumed-trigger-idea/start_scratch.py` (scratch DF
  launcher, adapted from the sibling track's)
- `proof/mark-consumed-trigger-idea/PROOF.md` (every asserted
  number checked against `watch.json`, `watch.log`,
  `reload.json`, `overlap.json` below)
- No changes to `src/`, `tests/`, `docs/`, `scripts/`, or the
  README. No live deploys, no daemon changes, no dialog or
  keystroke paths touched.

## Findings

1. **probe_dead_watch.py — `absorb_jobs` setdefault idiom is
   convoluted but correct.** `if jid not in
   jobs_seen.setdefault(pos, set())` adds-then-checks in the
   right order; the `else` branch's `add` is a no-op. Verified by
   reading, and by the run: 1551 live unmarks classified
   job-consumed, 0 candidates — the classification behaved as
   designed. No change.
2. **probe_dead_watch.py — FAST-poll subset guard is correct.**
   `absorb_plants(..., positions=dead_set)` on fast polls and
   `positions=changed_pos` on full polls; the draft bug (live
   shrubs read as vanished on fast polls) was caught before the
   real run and is fixed — the run's live-vanish count (113, all
   with jobs) matches the gathered count, with no spurious
   live-vanish flood. No change.
3. **probe_dead_watch.py — `FAST_CHUNK_TMPL` double braces were
   a live bug, caught and fixed before the run.** The template is
   a plain string (no `.format`), so `{{}}` would have been a Lua
   syntax error; both occurrences were corrected to `{}` and the
   chunk was profiled live (2.3 s with the PARAMS upload, then
   replaced by the two-tier design). No change.
4. **Pause path is the harness-standard one, and the decision is
   documented.** Bursts use `unpause_with_guard` (VG-46 guard,
   modal fails loudly, no keypress); re-pauses use
   `set_paused(True, send_space=False)`. The first draft's
   `send_space=False` unpause hit the known post-load flake and
   aborted — the switch and its reasoning are recorded in
   PROOF.md ("Pause control"). No direct keystroke is sent by
   any probe script; the only Space in the stack is the
   harness's own guard-gated recovery and the start script's
   `rf.send_space` intro-skip (pre-game setup, quarantined per
   AGENTS.md). No change.
5. **probe_reload.py — restart path is the harness's own.**
   Kill by PID via `reload_fort.kill_df` (cwd-confirmed), relaunch
   on the same display/RPC, `load-save` from the title screen.
   The docstring warns the DF pid changes and stack.json must be
   re-recorded — done manually after the run (DF 27883). The
   `dfhack-reload.log` handle is never closed (one-shot script,
   exits right after) — cosmetic, not worth a fix.
6. **probe_overlap.py — P3b's chop marked trees.** The rect is
   the whole field, which contains trees, so `act_plants`
   kind=tree found and marked them. The shrub-mark invariance
   under test held (284 → 284), and the tree marks are confined
   to the scratch save, which is torn down with the stack. PROOF
   records the side effect. No change.
7. **PROOF.md numbers verified against the data files:**
   - Watch: 498 iterations, 312.3 s wall, year_tick 192254 →
     203018, boundary at 201600 — matches `watch.json`.
   - Events: 123 total (117 vanish, 4 dead-flag flips, 1
     sterile snapshot, 1 boundary) — matches the Counter.
   - 0 `unmark_candidate`, 0 `job_at_dead_tile` — matches
     (no such events in `watch.json`).
   - Dead vanishes at 193126 / 194906 / 194939 / 197199; flips
     at 193627 / 196091 / 196733 / 197220 — match.
   - Boundary window: 26 events ±1000 ticks, all live vanishes
     with jobs — verified by re-querying `watch.json`.
   - Exposure: 190 × 312.3 = 59,337; 1551 × 312.3 = 484,377 —
     arithmetic verified.
   - Reload: marks 5/5, job ids 5/5 (6334–6338), job count 1316
     before/after — matches `reload.json`.
   - Overlap: changed 1453, already 281, 281 → 284, chop
     ok=True, unmark/remark 1/1 with present=True throughout —
     matches `overlap.json`. The P3a turnover arithmetic
     (1734 found vs 1719 remaining; ±1 stale shrub) is stated
     with its uncertainty, not as exact.
8. **No overclaim in the verdict.** The best-remaining
   hypothesis (rare sweep consumption) is labeled a hypothesis,
   not a finding; the two sub-resolution residuals are named;
   the "1-in-300k" phrasing was corrected during review (the
   prior 258k and this 59k are different shrub mixes and are not
   summed into a rate). The sterile-live side observation is
   flagged for the sibling track, not concluded.
9. **No untrusted-input parsing added.** The probe scripts parse
   only their own Lua helpers' JSON (compact strings split on
   `;` / `,`) and the harness's `_run_helper` results. No model
   replies, HTTP bodies, or Lua JSON from outside the probe are
   consumed. No new endpoints, no duplicated blocks, no stale
   comments (the fixed draft bugs are recorded as history in the
   scripts' docstrings, not as live claims).
10. **No test fixtures encode game values.** No fixtures were
    added or changed. The probe scripts' constants (z=65,
    192x192, boundary 201600) are read from the live save at
    run time (census) or are calendar facts of the save's date,
    not assumed game enums.

## Gate result

**Pass.** No findings requiring a change. The branch is
proof-only: nothing in `src/` changed, so there is no behaviour
to pin with tests and no live verification owed for a fix that
does not exist. The offline suite and ruff were still run (see
PROOF.md) as a regression check on the untouched tree.

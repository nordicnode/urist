# fort-watch-stale-game-over — SELF-REVIEW (pre-push gate)

Re-read the full diff as critic. Findings and dispositions:

## Deliberate semantics changes (flagged, not slipped in)

- **First start now resurrects a fresh fall** instead of
  blanket-baselining. This reverses the LP-19 install rule.
  Justification: baselining only ever protected against
  resurrecting a fort already back up — the stale check now
  covers that precisely, per event, and blanket baselining is
  what let a state/journal mismatch stay invisible until the
  watcher restarted a live fort. Residual risk: installing
  the watcher against a journal whose latest fall is old,
  unhandled, and followed by NO live evidence (fort still
  down, or resurrected and left paused with no decisions)
  resurrects it once, counted. That is the watcher's job;
  the coordinator steps in PROOF.md check `status` first.
  Corrupt state still baselines (unknown count).
- **`daemon_started` alone is not stale evidence**, despite
  being listed as a candidate signal in the task. It fires
  when the daemon restarts against a title screen; treating
  it as proof would let a coordinator daemon restart cancel
  a genuine resurrection. A daemon back on a live fort
  produces decisions/ticked rows, which count. Same for
  `fort_resurrected` (intent journaled pre-restart — the
  incident itself) and other watcher/lifecycle rows. Covered
  by `test_intent_and_lifecycle_rows_are_not_evidence`.

## Critic checks

- Untrusted input: evidence query validates event id/at/tick
  and every candidate row's id/at/tick/kind (finite `at`
  included); malformed → ValueError → poll logs and retries,
  never restarts blind (`test_malformed_evidence_never_restarts_blind`).
  Continuity evidence guards non-finite `last_live_at` and a
  missing `last_live_tick` (grace arm only). SQL is fully
  parameterised; the only interpolated pieces are the
  placeholder count and a fixed tick-arm fragment.
- Error paths: stale marking saves state even if the journal
  append fails (state file is the truth, journal is
  observability — same rule as elsewhere). Daemon-restart
  failure in the game_over path journals
  `fort_resurrection_failed` and keeps the counted pending
  retry, mirroring DF-restart failure. Status is read-only
  and now clears both lists on a journal error.
- Ordering: stale check runs before the retry backoff (a
  pending retry against a recovered fort dies immediately)
  and before `handle_event`; crash poll still runs after, so
  a stale game_over cannot mask a genuine DF-death crash in
  the same poll. Stale marking does not clear guard/
  escalation latches — a manually recovered fort does not
  silently refund the guard; `reset` remains deliberate.
- Timeout arithmetic: 900 ≥ daemon stop 180 + DF stop 30 +
  DF start-to-ready 600, asserted in a test. A hung restart
  now blocks one poll up to ~15 min + 10 min recovery; the
  flock is held throughout, so no double-restart; systemd's
  own bounds still fire first in the hang case.
- No duplicated blocks: daemon-restart failure handling
  mirrors the crash path's shape but with game_over journal
  wording, same as the pre-existing DF-restart pair.
- Stale comments/docs: fort_watch module docstring,
  fort_reload module docstring, the two "daemon is alive
  there" comments, and the RESTART_TIMEOUT_S comment all
  rewritten; grep found no other baseline/daemon-alive claims
  in docs/ or systemd/.
- Fixtures match reality: journal rows use the real
  `daemon_events`/`decisions` columns the queries read
  (`id/at/tick/kind`; decisions compared by wall `at` because
  its ids are a separate sequence — the incident's
  "decisions to 4933" vs event 20753). Ticked
  `watcher_continuity` rows mirror existing test fixtures.

## Residual risks (accepted, named)

- Evidence is journal-global, not per-save: decisions from a
  different fort sharing the journal (eval anchor) after a
  fall would mark it stale. Mitigated by the standing rules
  (stop watcher during evals; reload-request skip), same
  exposure as the pre-existing game_over path.
- Wall-clock `at` comparisons assume one machine's clock;
  a journal pulled across machines with skewed clocks could
  misorder decisions vs the fall. The incident journal was
  same-lineage; tick-difference arm covers most skew.
- A fort resurrected by hand and left paused with zero
  decisions/ticked rows past the grace still looks fresh and
  gets restarted once. PROOF.md step 4 is the manual seed.

## Verification

- Focused: 192 passed, 84 subtests (179 baseline + 13 new).
- Ruff clean on changed source + test files.
- Full offline suite (AGENTS.md invocation): 7880 passed,
  2 skipped, 1800 subtests; 8 failures all in
  test_install_supervisor Step2 — worktree artifact (real S2
  pointer vs missing gitignored save dir → preflight exit 7),
  proven by 10/10 pass with empty URIST_STATE_DIR/
  URIST_SAVE_DIR and a pass in the main checkout. Not this
  diff: install-supervisor/systemd untouched.
- Live: not run — coordinator owns the stack and the stopped
  unit; PROOF.md re-enable steps are the live proof.
- No scratch stack started; nothing to tear down.

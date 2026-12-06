# SELF-REVIEW — dig-site-loop-paused

Pre-push self-review gate (AGENTS.md, Mikey 2026-11-27). Re-read the
full diff as a critic, not as the author. Diff: +87 lines in
`src/dfagent_harness/server/routes_observe.py::snapshot` (one new
block, fresh-collect path, after the gather block, before
`assembler.assemble(...)`) plus new
`tests/test_snapshot_dig_site_cold_cache.py` (9 tests). No other
files changed.

## Gate checklist

- **Untrusted input:** the new block takes none. It reads daemon
  attributes (`_loop_paused`, `_warm_areas`, `_derive_dig_site`),
  the just-collected state dict's `status.focus`, and the spatial
  cache's area list. No HTTP body, query, model reply, or Lua JSON
  is parsed. The derivation's output is consumed by the same guards
  that already existed: `assembler._dig` still requires a dict site
  and degrades a malformed one to its reason string, never a raise.
  A `None` site renders the fail-closed line. No new parser, no
  new validation surface.
- **Error paths end the right thing:** warm failure, refresh
  failure, and derivation failure are all caught by the one bare
  `except Exception: pass` and the cache stays cold — the snapshot
  still returns 200 with the fail-closed Dig line, exactly the
  pre-fix behaviour. The comment on the except ("cold cache
  stands") says so. No error is swallowed into a wrong success:
  a failed warm/refresh/derivation never yields a guessed site,
  and the route never 503s for a dig-probe failure (the collect
  itself already 503s on its own failures above). One deliberate
  consequence: a refresh failure skips the derivation behind the
  same except (deriving without areas would return None anyway) —
  pinned by `test_refresh_failure_keeps_cold_cache`.
- **No duplicated blocks:** one guarded block. The 61f55a2 tick-path
  warm-up is a separate call site with a different owner and
  cadence (once per planner tick vs once per fetch while paused) —
  not a copy to dedupe, and merging them would couple the route to
  the tick loop. The `_warm_areas` call reuses the daemon's own
  method rather than re-implementing the warm; the refresh reuses
  `ctx.get_areas`, the same method the `/v1/areas` route uses.
- **No stale comments or docs:** the block comment states the why
  for all three layers (tick warm-up, areas warm, poisoned-cache
  refresh), the ordering reason (warm sits after the gather block),
  the recorded side effect (Areas section populates), and the
  guard semantics. STATE.md written fresh for this track; no doc
  claims a behaviour the code does not have.
- **New public endpoint:** none. The route already existed; the 9
  offline tests hit it through `_CaptureHandler`, including two
  real-`assemble` rendering tests (Dig section present when paused,
  fail-closed line when running). The live BEFORE/AFTER is the
  verification; the unit tests are not presented as verification
  on their own.
- **Malformed-input rule:** no new parser of untrusted input (see
  above). The test file's `_failing_derive` / `_failing_warm` /
  refresh-`_boom` cover the failure paths offline. The
  `_focus == "dwarfmode/Default"` literal is a read of observed
  game state (the value `verify_pristine.py` waits for and the
  fixture carries), not a parse: an unexpected focus value skips
  the refresh and the snapshot stays fail-closed — the safe
  direction.
- **Fixtures grounded:** the site fixture is live-observed
  (61f55a2 cold-cache proof-before, tick 393642: down-stair
  (7,87,50), 7x7 room one level below). This track's own live site
  is a deep site (down-stair at (92,93)) whose full dict is not
  observable from the snapshot text, so the fixture keeps the
  shallow shape and the test docstring quotes the live deep line
  verbatim instead of inventing a deep dict. No assumed live values.

## Critic's findings (and what was done)

1. **The first version of the fix failed live, and the offline
   tests could not see it.** V1 (derive-only, no areas warm)
   passed 6/6 offline and still rendered the fail-closed line on
   the rig: the derivation early-returns None on a cold areas
   cache, and the tests stub the derivation so the missing input
   never showed. The rig caught it, not the suite. I did not
   weaken the fix or the tests to get past it: I diagnosed the
   cold areas (Areas (0) in the snapshot), added the warm, and
   then diagnosed the poisoned empty cache (`/v1/areas` 0 areas
   in 1.4 s vs 29 in 19 s on refresh) and added the conditional
   refresh. Tests grew 6 → 9 (warm/refresh counts, no-refresh
   without a fort, refresh failure). The lesson is recorded in
   STATE.md: a stubbed derivation cannot prove its own inputs.
2. **Ordering dependency, flagged.** The warm sits AFTER the
   gather block so the gather derivation keeps the exact inputs
   its proof ran under. If someone later reorders the blocks, the
   gather derivation would get warm areas and could pick a
   different box. The comment states the reason; the gather
   track's AFTER box/count are re-verified live in this track
   (identical in BEFORE and AFTER: [181,159,65,191,169,65], 501).
3. **Scope question for the coordinator, not hidden.** The Areas
   section populating (Areas (0) → (29)) is a visible side effect
   beyond the Dig line. It is the derivation's prerequisite input
   warmed through the daemon's own method, and the same data the
   live decider sees after tick 1 — but it does change what the
   driver-mode snapshot shows outside the Dig section. The
   alternative (making the derivation work without areas) would
   have changed the tick path, which the brief forbids. If the
   coordinator wants the Areas side effect suppressed, that is a
   different change; this track ships the warm.
4. **The poison also affects the tick path — deliberately not
   fixed here.** The tick's on-demand warms check `if not areas:`
   on the same truthy empty dict, so a daemon started before its
   fort loads has the same blind spot in the tick path. The brief
   forbids changing the tick path; the follow-up is flagged in
   STATE.md for its own track.
5. **First-fetch cost.** The AFTER fetch took 125 s vs 99 s BEFORE
   (~+26 s: the ~19 s refresh scan plus the derivation's column
   reads on a cold area cache). Acceptable: fetches in driver mode
   are already 50–125 s, the scan runs once per restart and then
   the cache rides, and no timeout was lengthened to hide it.
6. **`ruff format --check` is not the gate.** It fails repo-wide on
   pre-existing style (ruff.toml: F rules only, CI runs
   `ruff check src scripts tests`). I ran `ruff check` only, on
   `src/` + `tests/` repo-wide: clean. I did not reformat anything.
7. **Scope held otherwise.** No change to which site the
   derivation picks; the tick path untouched (verified: `git diff`
   touches one function in one file); the gather derivation
   untouched (live gather line byte-identical BEFORE/AFTER);
   `task:dig` behaviour untouched; no timeout lengthened; no guard
   weakened.
8. **Live S2 untouched.** Every port/display/path is the scratch
   stack (:105/5005/8777, `~/urist/scratch/dig-site-loop-paused`,
   `~/.config/df-agent-harness-scratch-dslp`). DF killed by cwd
   match only; daemons by exact PID after a cmdline check; Xvfb by
   display match. The gather rig (:104/5004/8776), the
   m1-driver rig (:102/5002/8787), and live 8766 were left alone.
   One genuine footgun, recorded: the first AFTER attempt's
   `load-save` failed because DF was still in-game
   (`Can't find title or load game screen`) — the arm was redone
   as a full rig_down/rig_up instead of forcing the load.
9. **Secrets:** none embedded, none touched. No LLM legs at all in
   this track (no model calls); the live FreeInference key was
   never used.
10. **Suite:** exact AGENTS.md offline invocation, worktree venv:
    **6956 passed, 2 skipped, 13 deselected, 1519 subtests passed
    in 236.27 s** (base `dc0aec9` + this track's 9 new tests; the
    gather track's 6937 was measured on its older base).
    `ruff check src/ tests/` clean.
11. **Known limitation recorded, not hidden.** The freshness
    stage-advance needed two unpause attempts: the first 10 min
    was only ~1471 ticks at the game's ~2.5 ticks/s on this box
    with all 3 miners asleep/eating (job queued, stair undug);
    the 30-min wait completed the dig (floor → passage) and the
    re-fetch advanced down-stair → up-stair. Both attempts are in
    `proof/dig-site-loop-paused/README.md`.
12. **`.venv` is a symlink, not to be committed.** `git status`
    shows `?? .venv` (symlink to `/home/mikey/urist/.venv`, the
    worktree convention). Commit stages only the three intended
    paths (src file, test file, proof dir, STATE.md,
    SELF-REVIEW.md) by name.

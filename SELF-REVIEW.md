# SELF-REVIEW.md — farm-fix-biome (pre-push gate)

Branch: `track/farm-fix-biome`, base `ca2b625`.
Reviewer: the authoring agent, re-reading the full diff as a critic.
Date: 2026-12-06.

## Diff under review

- `src/dfagent_harness/farm_plan.py` — fallow entries carry
  `"biome_biomes"` (the pick-None fallow: the same sorted tuple
  the `why` sentence is built from; mixed/unknown-light fallows:
  `()`); docstring updated.
- `src/dfagent_harness/daemon.py` — `_run_farm_task`: the fallow
  `fix` names the biome only when the plan entry's `biome_biomes`
  is a non-empty tuple/list of non-empty strings; otherwise the
  generic fix, same literal as before.
- `tests/test_farm_plan.py` — the 4 biome tests also assert the
  entry key (tuple on the biome fallow, `()` on the three
  negatives).
- `tests/test_tasks.py` — 3 new `TestFarmTaskOffline` tests: biome
  fallow fix names the biome; no-seeds and workshop-gate fallows
  keep the generic fix byte-identical (`assertEqual` on the full
  string).
- `STATE.md` — rewritten to this track's state (per-track
  convention: root STATE.md belongs to the worktree's track).
- `proof/farm-fix-biome/` (new): `README.md`,
  `farm_before.json`, `farm_after.json`, `control_before.json`,
  `control_after.json`.

## Checks

- **No string parsing:** the daemon never parses the `why`. The
  biome names in the `fix` come from `entry["biome_biomes"]`,
  the exact tuple `compute_season_plan` built the `why` sentence
  from. If the tuple and the sentence ever disagreed, the `fix`
  would follow the tuple — the gate's own verdict, not a
  re-derivation.
- **No change to which crops the plan picks:** the ranking loop,
  all gates, seed deduction, and the greedy assignment are
  untouched. The only farm_plan change is the extra key on
  fallow entries (and the docstring). The suite's full ranking
  tests pass unchanged, and the live plan survey on the scratch
  fort (plots 3/8/14/15/32) matched the BEFORE arm's plan
  exactly.
- **Why untouched:** the `why` strings are byte-identical
  before/after on both live arms (verified programmatically).
  The generic `fix` literal is the same string as before, in
  the same code path when the key is absent or empty.
- **Fail-closed on malformed entries:** the daemon validates
  `biome_biomes` (non-empty tuple/list of non-empty strings)
  before using it. A mocked plan, the daemon's own
  season-unreadable fallback entries (no key), or a junk value
  all fall through to the generic fix — never a crash, never a
  biome claim the plan did not make. A `biome_biomes` on a
  *picked* entry is impossible by construction (a pick implies a
  seeded crop passed the biome gate, so the tuple is `()`), and
  even if one appeared, the daemon only reads it on the
  `plant is None` path.
- **Other consumers:** `planner._farm_plan_entry`,
  `affordances._farm`, and the `_derive_farm_plan` cache read
  only `plant`/`why` — verified by reading each. No strict
  dict-equality assertion on plan entries exists in the suite
  (the `_derive_farm_plan` tests mock `_season_plan` wholesale).
  The tuple JSON-serialises as a list if a plan ever crosses
  JSON; nothing in the snapshot path renders `biome_biomes`.
- **Fix wording is actionable, not decorative:** both actions it
  names are real on this fort — another plot in a matching biome
  (#8/#14/#32 plantable) and gathering seeds for a crop that
  grows in this biome. It does not claim a seed exists, a
  workshop exists, or next season will help.
- **Fixtures grounded:** the new offline tests reuse the
  existing live-shaped crop facts (2026-12-04 scratch probe)
  and narrow biome flags per-crop exactly like the existing
  `test_light_plot_biome_gate` — no assumed live values.
- **No new public endpoint, no catalog change, no v1
  redefinition, nothing pushed into the snapshot, no invented
  score, no timeout lengthened, no guard weakened.**
- **Live S2 untouched:** every port/display/path is the scratch
  stack (:103/5003/8775, `~/urist/scratch/farm-fix-biome`,
  `~/.config/df-agent-harness-scratch-farm-fix-biome-*`). DF was
  killed by cwd match only; the daemons by exact PID after a
  cmdline check; Xvfb by display match. Live S2 DF (PID 2132383)
  verified alive at cleanup. One self-inflicted footgun,
  recorded: `pkill -f "Xvfb :103"` matched the ssh command line
  itself and killed that session (exit 255) — the Xvfb still died
  as intended, and no other process was hit.
- **Secrets:** none embedded, none touched. No LLM legs at all in
  this track (no model calls); the live FreeInference key was
  never used.
- **Ruff:** `ruff check` on the four touched files clean, and
  repo-wide `ruff check src/ tests/` clean (ruff 0.17.6).
  `ruff format` is not a gate in this repo.
- **Suite:** exact AGENTS.md offline invocation, worktree venv:
  **6934 passed, 2 skipped, 13 deselected, 1519 subtests passed
  in 230.59 s** (base was 6906 passed / 1506 subtests in the
  farm-plan track's run — the delta is this track's 3 new daemon
  tests plus main having moved on since).
- **Known limitation recorded, not hidden:** the BEFORE daemon
  was started with the planner loop running, and the loop
  unpaused the game between the arms (fort drifted ~3027 ticks).
  Caught before the AFTER arms: loop paused, pristine save
  reloaded, starting numbers re-verified identical. The drift and
  the recovery are in `proof/farm-fix-biome/README.md`.
- **Untracked scratch files stay out of the repo:** `launch.py`
  and the daemon logs live in `~/urist/scratch/farm-fix-biome/`
  (not committed); the proof dir holds only the README and the
  four task JSONs.

## Verdict

Ship. The change is reason text only, the mechanism is the
structured tuple (not a parse), the control arm proves the
generic fix is byte-identical where the biome is not the reason,
and the live before/after ran on the same pristine fort from
identical starting numbers.

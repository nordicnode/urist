# SELF-REVIEW — live-shrub-sterility-residual (pre-push, as critic)

Diff re-read in full before commit: `docs/ACTIONS.md` (one
paragraph, +19/−7) plus new files under
`proof/live-shrub-sterility-residual/` (4 scripts, PROOF.md,
this file, 4 JSON data files, 6 run logs). No harness code
changed; no new endpoints; no fixtures added.

## Checks

- **Numbers re-verified against the raw data files, not from
  memory.** Sweep: census 1,868 total / 1,584 live / 284 dead
  (`census_z65.json`, `sweep.json`); seen job tiles 1,584;
  residuals 0; final total 1,869 / live 1,585 / dead 284;
  vanished_live 2, both `jobbed: true`. Retrial: job ids
  6521/6522 (targets), 6523/6526/6527/6530 (controls);
  latencies 312/309 ticks vs 303–322 controls
  (`retrial.json`). One arithmetic error caught and fixed in
  PROOF.md during this read: the historical-residual tally
  was "8 of 12" — the correct count is 8 of 14 fertile on
  re-measure (6 earlier + 2 here), 2 gone plants, 4 of the
  earlier 10 with no recorded re-measure.
- **Untrusted input.** None: the scripts take no model
  replies, HTTP bodies, or Lua JSON from outside the track.
  All Lua is fixed strings in the track scripts; all coords
  come from the brief or from the live census just taken.
  No new parsing of untrusted input, so no new
  malformed-input test table is owed. The one `eval`-shaped
  read (`seen_job_tiles` strings) uses `ast.literal_eval`,
  on the track's own file.
- **Error paths.** Every RPC call goes through the 4-attempt
  retry wrapper (transient handshake timeouts are the known
  failure mode here); a persistent failure still raises and
  the scripts exit non-zero with the game left paused where
  the code reaches the final `set_paused` (the one path that
  can leave it unpaused is a kill mid-burst — happened once
  to retrial2; I verified and re-paused by hand, and it is
  logged in PROOF.md).
- **Duplication.** The `_retry` / `_run_inline` / `_helper`
  trio is duplicated across `sweep.py` and `retrial.py`.
  Accepted: each proof script is self-contained the way
  other tracks' scripts are; factoring it into a shared
  module would be churn with no reader.
- **Stale comments/docs.** `sweep.py` and `retrial.py`
  docstrings match the code (tick budget 600, wall cap
  240 s, plateau 3 quiet rounds + 2,000 ticks). The
  ACTIONS.md paragraph keeps the original "Residual (open,
  2026-12-05)" text and appends the re-measurement rather
  than rewriting history. No README change: nothing here is
  user-facing behaviour.
- **Fixture grounding.** No fixtures added. The only
  game values baked in are the brief's four coordinates
  and the live census — both grounded in live-observed
  game state.
- **What the proof does NOT cover, stated in PROOF.md.**
  The bitfield values (plant flags beyond `is_shrub`,
  `damage_flags`, occupancy/designation bits) do not
  stringify through the dump, so the feature comparison
  covers readable scalars only. The sweep's tick advance
  was partly daemon-driven (loop was running); the
  per-shrub latencies that carry the verdict are the clean
  daemon-down retrial3 figures. The 336-09-04 save is not
  on the VM, so the re-measurement is on 334-07-15 — the
  drift is itself recorded as evidence, not hidden.
- **Scope.** The brief said fix only on a harness defect or
  a clearly better rule; none was found, so no code
  changed. The ACTIONS.md paragraph is the only product
  change and it records the negative result. The
  duplicate-job corroboration is reported for the queue,
  not fixed here.

## Findings

- One F841 (unused `pre_ids` in `sweep.py:104`) found by
  ruff; removed. Re-ran ruff on the touched paths: clean.
  Repo-wide ruff reports 41 errors, all pre-existing on
  `origin/main` (verified in the main checkout).
- One arithmetic error in PROOF.md (see above); fixed.

## Gate

- Offline suite (exact AGENTS.md invocation): 7,494 passed,
  2 skipped, 13 deselected, 1,684 subtests, 325.26 s.
- Ruff check on touched files: clean.
- Scratch stack torn down, teardown check exit 0
  (see PROOF.md).

Pre-push review done, no open issues.

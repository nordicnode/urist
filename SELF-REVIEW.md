# SELF-REVIEW — labor-toggle-stale-names (pre-push gate)

Branch `track/labor-toggle-stale-names`, from origin/main `69657e1`.
No code change: the diff is STATE.md, SELF-REVIEW.md, and
`proof/labor-toggle-stale-names/` (repro script + output, A/B
records, A/B evidence note). Review read as a critic, not the author.

## Checked

1. **Every factual claim in STATE.md traces to cited evidence.**
   - "3/4 ok=0, all `unknown labor`" — verified against the five
     run logs re-read locally; the per-log table matches
     `proof/labor-toggle-stale-names/ab-labor-toggle-records.json`
     (7 calls, 2 ok, 5 ok=0, all five `unknown labor`, zero name
     failures). The "3/4" identification as sa_armA_run is exact
     (4 calls, 3 fail).
   - "Zero occurrences of FARMING/FARMER in the snapshot JSONs" —
     counted on the fetched files (0 in both).
   - "PLANT in the live enum fixture, FARMING/FARMER absent" —
     checked `tests/fixtures/runtime-enums-0.47.05-r8.json`
     (`unit_labors`, 83 entries: PLANT present, FARMING/FARMER
     absent; `profession_types` contains FARMER).
   - "docs/LABOR.md:85 states PLANT (farming)" — read in the file.
   - "Catalog entry lists examples without PLANT, carries the
     HERBALIST note" — read in `catalog.py:415-426`.
   - Repro results quoted in STATE.md match
     `proof/labor-toggle-stale-names/repro-output.txt` verbatim
     (reasons, ok flags, the PLANT on/off verifications, the
     `no citizen matching 'Nobody Here'` contrast).
   - Scratch load state (337-04-08, paused, 32 citizens, drink
     828) matches the probe output; the A/B STATE.md pre-run
     verification is the same tuple.
2. **No claim beyond the evidence.** The verdict is scoped to the
   A/B logs + the scratch replay: it says the A/B failures were
   labor tokens, not that stale names can never fail. The insane-
   dwarf `no such citizen` mode is named as a real but different
   latent exposure, explicitly not the A/B cause (no such string
   in the records).
3. **No untrusted-input surface.** No code, no new endpoint, no
   parser, no Lua change. Nothing to validate.
4. **No weakening anywhere.** No validation loosened, no test
   altered, no docs claim softened to force a result. The stop
   decision follows the brief's own stop condition, and the
   follow-ups are queued as separate work, not smuggled in.
5. **Identifiers.** PIDs (scratch DF 2187603, Xvfb :103 2187555,
   live DF 2132383, live daemon 2175799), ports (:103 / 5003),
   save name, commit `69657e1`, and citizen names/ids are copied
   from tool output, not recalled. The scratch DF kill is recorded
   in STATE.md as done by PID after cwd check; the live PIDs are
   stated as never touched.
6. **No stale comments/docs.** No code comments touched. STATE.md
   does not present the stopped track as a fix; the title and the
   verdict line say investigation + stop.

## Findings

None. No issues found; nothing to fix before push.

## Note on gates

No code change means the uniform bar's suite + ruff gates do not
apply to this push (they gate code changes). The tree is
origin/main plus docs/proof. No suite run was spent to prove a
no-op.

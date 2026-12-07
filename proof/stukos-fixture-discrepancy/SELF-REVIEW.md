# Pre-push self-review — track/stukos-fixture-discrepancy

Reviewer role: critic, not author. Diff read in full (5 files,
+11/−9, `git diff` on the worktree).

## What the change is
Pure data correction, no logic: every `74184` that stood for live-S2
Stukos Unollorbam's thirst becomes the live-observed `73909`
(`tests/test_store.py` comment + fixture + assertion,
`tests/test_planner.py` fixture, `tests/test_llm_death_cause.py`
fixture, `src/dfagent_harness/planner.py` docstring,
`src/dfagent_harness/store.py` comment). `74184` survives only
where it is now correctly attributed to the scratch fort's Stukos
(`store.py` comment, `test_store.py` correction note). The stored
S2 row (73909) was right; the comment was wrong. Verdict untouched.

## Gate checks
- **Untrusted input:** no new functions, no parsing, no endpoints.
  Only integer literals in comments/fixtures changed. Nothing to
  validate; malformed-input rule not triggered.
- **Error paths:** none touched; no tick-vs-run, 400-vs-502 surface.
- **Duplicated blocks:** none added.
- **Stale comments/docs:** checked every remaining `74184` in the
  repo (excluding `.git`/`.venv`): `HANDOVER.md:1338` (coordinator's
  historical queue record describing the discrepancy as queued —
  deliberately not edited), `store.py:192` and `test_store.py:387`
  (both now explicitly scratch-attributed). No remaining
  live-S2 claim of 74184. `test_scoring.py` and
  `test_death_rediag.py` already used 73909; unchanged.
- **Verdict integrity:** the test's verdict assertions
  ("died of thirst while insane", "melancholy", "would not drink",
  "not a supply failure", "slab", not "no drink available") are
  untouched. Only the asserted number changed, matching the new
  fixture. Both 74184 and 73909 are ≥ the 20,000 thirst threshold
  and the mood (5, Melancholy) is unchanged, so `diagnose_death`
  takes the identical branch — the verdict does not rest on the
  number. No rework of the verdict was needed, so no stop was
  triggered under the brief.
- **Fixture grounding:** 73909 is the live-observed value — unit
  14184, last sample tick 135533373, death tick 135534464, read
  from a copy of the S2 world.db 2026-12-05 (death_rediag docstring)
  and confirmed by the live re-diagnosis apply, which rewrote the
  live row to "died of thirst while insane (melancholy; thirst
  73909, …)" from the stored sample itself (coordinator log).
  74184 is the scratch fort's Stukos (died melancholy on scratch
  336-02-22, thirst 74184, hunger 114388 vs live hunger 114113;
  coordinator log + audit-death-diagnosis-insanity brief, both
  explicit: "thirst 74184 on scratch vs 73909 live").
- **Scope:** no live fort, daemon, or store touched; no scratch
  stack started (none needed — record-checking job). No deletions,
  no sends, no spending.

## Findings
None. No issues found; push may proceed once the suite + ruff
results are recorded in PROOF.md.

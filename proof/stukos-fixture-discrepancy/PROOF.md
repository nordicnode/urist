# PROOF — stukos-fixture-discrepancy

## Verdict
The **comment was wrong; the stored S2 row was right**. Live-S2
Stukos Unollorbam's last-sample thirst is **73909**. **74184** is
the **scratch** fort's Stukos. The test's verdict ("died of thirst
while insane", not a supply failure) does **not** rest on the
number — both values are ≥ the 20,000 thirst threshold and the
mood (5, Melancholy) is unchanged — so the verdict stands and no
stop was triggered under the brief.

## Source of each number
- **73909 (live S2, correct):** unit 14184 Stukos Unollorbam,
  last sample tick 135533373, death tick 135534464, hunger
  114113, mood 5 Melancholy. Read from a copy of the S2 world.db
  on 2026-12-05 (`tests/test_death_rediag.py` docstring + `S2_FOUR`
  row, unchanged by this track). Confirmed by the live
  re-diagnosis apply (coordinator log): the live row was rewritten
  by direct read to "died of thirst while insane (melancholy;
  thirst 73909, drinks at 20,000 — would not drink; not a supply
  failure; lay a slab)" — the 73909 in that string was generated
  by `diagnose_death` from the stored live sample itself.
- **74184 (scratch, misattributed to live S2):** Stukos
  Unollorbam died melancholy on scratch (Udibendok,
  region5-00243-12-18) on 336-02-22 with thirst 74184, hunger
  114388, drink 29 in stock. Sources, both explicit:
  coordinator log ("died melancholy on scratch 336-02-22 (thirst
  74184, hunger 114388; live death thirst 73909)") and the
  audit-death-diagnosis-insanity brief ("thirst 74184 on scratch
  vs 73909 live"). The 928978f commit message ("Proven live on
  scratch … the Stukos record (thirst 74184, melancholy, drink
  29)") carried the scratch number into `test_store.py` with a
  "(live S2)" label; the label was the error. Note the hunger
  cross-check: scratch 114388 vs live 114113 — different samples,
  different forts.
- **Drink 29 in stock:** true of both at the relevant time (live
  drink was 29 before falling to 18 — coordinator log), so it
  stands uncorrected wherever it appears.

## What was changed (5 files, +11/−9, no logic)
- `tests/test_store.py` — comment corrected to live 73909 with a
  note that 74184 was the scratch fort's Stukos; fixture
  `thirst` 74184 → 73909; `assertIn("74184")` → `assertIn("73909")`.
- `src/dfagent_harness/store.py` — comment now cites live 73909
  and attributes 74184 + the verified walkable path to scratch.
- `src/dfagent_harness/planner.py` — docstring example 74184 →
  73909 (live).
- `tests/test_planner.py` — `_insane_thirst` fixture 74184 →
  73909 (one canonical live-grounded value).
- `tests/test_llm_death_cause.py` — synthetic insane-thirst case
  74184 → 73909 for the same reason.
- Deliberately untouched: `tests/test_death_rediag.py` and
  `tests/test_scoring.py` (already 73909), `tests/test_assembler.py`
  70301 (a different live snapshot value — Stukos dying, not
  dead — not part of this discrepancy), `HANDOVER.md:1338`
  (coordinator's historical queue record of the discrepancy).

## Verification
- Single test:
  `test_thirst_while_insane_names_insanity_not_supply` — 1 passed.
- Full offline suite (exact AGENTS.md invocation from the
  worktree): **7468 passed, 2 skipped, 13 deselected, 1680
  subtests passed** in 325.27s.
- Ruff: `ruff check src/ tests/ scripts/` — **All checks passed!**
- Pre-push self-review: `proof/stukos-fixture-discrepancy/SELF-REVIEW.md`
  — no issues found.

## Live-DB re-read note
The VM's `~/.config/df-agent-harness-scratch-s2/world.db` is a
stale copy (3,445 deaths vs 3,978 live; unit 14184's history ends
at tick 134887500, before the death), so it could not arbitrate
directly. The 73909 is instead grounded in the Dec-05 copy read
plus the Dec-05/06 live-apply direct read cited above, and in
three independent records agreeing (death_rediag fixture,
coordinator log, audit brief). No live daemon, fort, or store was
touched; no scratch stack was started (none needed — this is a
record-checking job), so there is nothing to tear down.

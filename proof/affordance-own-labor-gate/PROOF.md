# PROOF — affordance-own-labor-gate

Branch `track/affordance-own-labor-gate`, base origin/main `dc0aec9`.
Worktree `/home/mikey/urist-worktrees/affordance-own-labor-gate`.

## Claim

The snapshot's Affordances build line now names the workshop
own-construction-labor gate up front — the workshop kind, the
labor, and the `labor_toggle` unblock step — so the model learns
it before proposing the build and hitting the fail-fast. The
gate itself, the labor map, the build path, and the catalog are
untouched.

## Live proof (same pristine 337-04-08 scratch fort)

Own scratch setup, never the live daemon (8766) or live fort S2:
scratch DF tree `/home/mikey/urist/scratch/affordance-own-labor-gate/df`
(pristine save restored from
`snapshot-affordance-layer/pristine-save`), Xvfb `:104`, DFHack RPC
5004, daemon port 8789, state dir
`/home/mikey/urist/scratch/affordance-own-labor-gate/state` with
`loop_paused: true`. The m1-driver-action-timeout track was live
on `:102` / RPC 5002 / daemon 8787 in the shared tree at the time
and was left alone. Game paused throughout; CLOTHESMAKER restored
at the end. Script: `proof/affordance-own-labor-gate/verify.py`
(log `verify.jsonl`, summary `verify-summary.json`).

Census (full collect, direct RPC — `/v1/state` is the poller's
lite state and carries no labors, so it cannot census; the
affordance layer reads the full collect): 32 citizens, stone 0,
wood 199. Sole CLOTHESMAKER holder: Bëmbul Ustuthvúsh, id 13525,
mood -1 (sane) — the same dwarf as the motivating proof. No
citizen holds any forge labor on the pristine fort.

### BEFORE — holder present (baseline snapshot)

```
build: ready: still, kitchen, carpenter, craftsdwarf, loom, clothier;
  mason blocked (need 1 stone (boulder), have 0 — dig stone first
  (designate_dig — needs a dwarf with the MINER labor and a pick));
  smelter, forge blocked (need 1 stone, have 0 — dig for stone first
  (the deep-stone dig — stone comes from below the surface));
  no verified free site on hand — use a verified site from Placement
```

No own-labor signal: clothier is ready (Bembul holds
CLOTHESMAKER). Forge rides the stone group — it is
material-blocked (stone 0), so the labor gate is not also named
for it, by design: the gate is checked only for material-ready
kinds.

### AFTER — gate case live (CLOTHESMAKER toggled OFF on Bembul)

```
build: ready: still, kitchen, carpenter, craftsdwarf, loom;
  mason blocked (need 1 stone (boulder), have 0 — dig stone first
  (designate_dig — needs a dwarf with the MINER labor and a pick));
  smelter, forge blocked (need 1 stone, have 0 — dig for stone first
  (the deep-stone dig — stone comes from below the surface));
  clothier blocked (no citizen holds CLOTHESMAKER — enable
  CLOTHESMAKER on a citizen first (labor_toggle));
  no verified free site on hand — use a verified site from Placement
```

The clothier leaves the ready list and the line names the kind,
the labor, and the unblock step.

### The gate itself is unchanged

`build_workshop kind=clothier` at (100, 96, 65), same proposal
as before the change: ok=False, error_kind=precondition,
reason "no citizen holds CLOTHESMAKER — a clothier workshop's
construction job can only be claimed by a dwarf with one of those
labors; enable CLOTHESMAKER on a dwarf first (labor_toggle) and
retry", 19.3 s wall, nothing placed (workshop set unchanged).

### Control — holder present again (CLOTHESMAKER toggled back ON)

The build line returns to the baseline exactly: clothier ready,
no CLOTHESMAKER mention. No false BLOCKED line with a holder
present.

### Before/after in-process on the SAME saved gate-case state

`state-gate.json` (full collect) fed to both modules:

- base (`dc0aec9`, `affordances_base_dc0aec9.py`): `build: ready:
  still, kitchen, carpenter, craftsdwarf, loom, clothier; ...` —
  no labor signal; the model would propose the clothier and hit
  the fail-fast.
- this branch: character-identical to the live daemon's gate line
  (see below).

Correction note (honest record): the first verify run's strict
comparison (`live_matches_in_process`) was False. The ONLY
difference was the verified-site note: the daemon's snapshot was
assembled with its placement cache cold (no workshop sites on
hand — the live line's own note says so), while the in-process
run was fed sites from `/v1/sites`, which scores live on demand
— so `_free_site` found one and the note was absent. The labor
clauses were identical. The corrected comparison feeds
sites=None (the daemon's effective input): the new module's line
equals the live line exactly, and the base module's line carries
no labor signal. Re-run as
`proof/affordance-own-labor-gate/verify_before_after.py` → OK;
`before-after.json` holds the corrected comparison and
`verify-summary.json` was amended with the note. `verify.py`
itself was fixed the same way, so a re-run passes outright.

## Catalog pins (unchanged — the text lands in the snapshot, not the catalog)

- Full catalog: 43570 chars (< 43600), omitted [].
- Live catalog: 37615 chars (< 37700), omitted [].
- Identical to the d67d48c measurements. No pin moved.

## Token-accountant pin (re-measured, deliberate addition)

`tests/test_assembler.py::TestAccountant::test_fit_applies_cut_order`:
uncut total 1490 → 1569 (+79). The +79 is the two labor-gate
clauses on that fixture state (its citizens hold no labors at
all, so both mapped kinds are labor-blocked). Same class as the
1465/1490 re-measurements documented in the test — a deliberate
snapshot addition, not catalog drift.

## Offline suite / lint

- Full offline suite (exact AGENTS.md invocation): 6958 passed,
  0 failed, 2 skipped, 13 deselected, 1519 subtests passed
  in 232.36 s.
- `ruff check`: clean. (`ruff format` is not enforced — CI runs
  `ruff check` only — and the base file is not format-clean
  either; this change follows the file's existing style.)

## What was NOT changed

- The fail-fast gate (`actions._fail_fast_no_construction_labor`),
  the map (`WORKSHOP_CONSTRUCTION_LABORS`), the build path, the
  catalog, any timeout, any guard. Affordance text only.
- Live daemon / live fort S2: never touched. No spending, nothing
  sent/posted as Mikey, no deletions, no reboot.

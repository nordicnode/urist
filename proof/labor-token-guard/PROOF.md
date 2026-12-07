# PROOF — labor-token guard in labor_toggle

Branch: `track/labor-token-guard` (base `origin/main` d5bbd3f).
Worktree: `~/workspace/df-agent-harness-worktrees/labor-token-guard`.
Scratch: `~/workspace/df-agent-harness/scratch/labor-token-guard/`
(`start_scratch.py`, `verify_labor_guard.py`, `verify.jsonl`,
`verify-summary.json`, `stack.json`).

## 1. Scope check — no duplicate was built

* `catalog.py` (`labor_toggle` params) documents the labor names
  in prose only ("The farming labor is PLANT, not FARMING or
  FARMER") — it performs no validation; the catalog is a static
  spec dict.
* `actions.py::labor_toggle` (before this change) passed `labor`
  straight to `act_labor.lua` after a units read; the only
  labor-name check was Lua's `if df.unit_labor[PARAMS.labor] ==
  nil then error('unknown labor: ' .. ...)` (`lua/act_labor.lua:11`),
  which surfaces as `(lua command):426: unknown labor: FARMING/FARMER`.
* No other layer validated the token (checked `actions.py`,
  `catalog.py`, `routes_actions.py`, `typed_ids.py` — the typed-ids
  map covers only `unit` for `labor_toggle`).
* Conclusion: the guard was missing; this track adds it at the
  `labor_toggle` Python action boundary, as briefed.

## 2. The fix

`src/dfagent_harness/actions.py`:

* `UNIT_LABORS` — frozenset of all 83 `df.unit_labor` names,
  **generated from** `tests/fixtures/runtime-enums-0.47.05-r8.json`
  (`unit_labors`, probed live on DF 0.47.05 + DFHack 0.47.05-r8,
  verified 2026-12-04), never hand-written. **Correction to the
  brief: the fixture carries 83 names, not 84** — the fixture is
  the authority, and `test_unit_labors_matches_runtime_fixture`
  pins the set to it, so drift fails loudly.
* `_LABOR_ALIASES` — the known confusions, grounded in the catalog
  and live failures: FARMING→PLANT, FARMER→PLANT,
  PLANT_GATHERER→HERBALIST, MINER→MINE. The alias wins over
  difflib on purpose: difflib alone suggests PAPERMAKING for
  FARMING and SHEARER for FARMER (verified by probing difflib
  against the set before writing the code).
* `_labor_suggestions` — case-insensitive exact match
  (`plant`→PLANT) or alias first, else up to 3 difflib neighbours
  (cutoff 0.6), all members of `UNIT_LABORS`.
* `_validate_labor_token` — raises `_Fail("precondition", ...)`
  naming the token and the closest legal values. Non-string tokens
  are a precondition too, never a TypeError out of `act()`.
  A >80-char token is truncated in the reason.
* `labor_toggle` calls it first, before the units read and before
  any Lua call. The Lua check in `act_labor.lua` is untouched
  (still the backstop).
* `docs/ACTIONS.md` — the `labor_toggle` precondition bullet
  updated: the failure now comes from the Python guard, not "from
  the helper".

Reason shapes (exact, from the live run):

* `unknown labor 'FARMING': not a df.unit_labor name — did you mean PLANT?`
* `unknown labor 'FARMER': not a df.unit_labor name — did you mean PLANT?`
* `unknown labor 'plant': not a df.unit_labor name — did you mean PLANT?`
* No suggestion: `unknown labor 'XYZ': not a df.unit_labor name — Valid labors include MINE, CARPENTER, BREWER, PLANT, HERBALIST.`

## 3. Offline verification

Exact AGENTS.md invocation, from the worktree, main repo `.venv`:

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive \
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **7413 passed, 2 skipped, 13 deselected, 1646 subtests
passed** (first run, pre-review-nits).

Re-run on the exact pushed code (after the two self-review nits,
which are string-construction-only in `_validate_labor_token`):
**7412 passed, 2 skipped, 13 deselected, 1646 subtests passed,
1 failed** — `test_teardown_scratch.py::TestEndToEnd::
test_teardown_stops_all_three`. The failure is an environment
collision, not a regression: the test hardcodes HTTP port 8798,
and the parallel hal-decider-worker-timeout track's scratch
daemon (pid 47726, a different worktree, started 07:39 UTC while
this re-run was in flight) holds 8798. The test's own three
processes all tore down correctly; only the port-free check
failed on the foreign listener. My diff touches none of
`teardown_scratch.py` or its test, and the same test was green
in the first full run, before that track's daemon started.

`ruff check src/dfagent_harness/actions.py tests/test_actions.py
docs/ACTIONS.md` — clean. (`ruff format` would reflow pre-existing
code in these files, e.g. `WORKSHOP_CATALOG` and military.py's
`COMBAT_SKILLS`; CI runs `ruff check` only — no format churn.)

New tests (`tests/test_actions.py::TestLabor`):

* `test_unit_labors_matches_runtime_fixture` — set equality with
  the fixture, length 83, PLANT/HERBALIST in, FARMING/FARMER out.
* `test_malformed_labor_token_table` — 15 subtests: non-string
  (None, 42, `["MINE"]`), empty string, lowercase `plant`,
  FARMING, FARMER, PLANT_GATHERER, MINER, plus a valid-token
  control (MINE lands). Every failure case asserts ok=0,
  error_kind=precondition, the reason names the token and a legal
  value, and `_helper_or_fail` was **not called** (no Lua call).

## 4. Live verification (VM scratch stack, real game)

Stack (recorded in `scratch/labor-token-guard/stack.json`):
display **:108**, RPC **5011**, HTTP **8796** — :107/5010 were
already owned by the parallel queue-wait-live-proof track, so
:108/5011/8796 were picked instead (verified free first).
DF pid 44901, Xvfb pid 44888, daemon pid 45046.
DF tree: own copy of `scratch/m2-embark/df` (diff-verified
identical to its source), clean base `region2-00125-04-01`
restored from `saves-clean/region2-00125-04-01-clean`.
Loaded paused (GUARD 1 OK): date 125-04-01, 7 citizens,
drink 38, food 32, wood 123. Daemon loop paused, diary off.
The live S2 daemon/fort and the year-run-336 stack (both on
Mikey's asleep desktop) were never touched.

Run: `verify_labor_guard.py` via the scratch daemon HTTP API
(`POST /v1/actions/labor_toggle` — the model's path), dwarf
**äs Oslanlumash, id 5407**, tick 101323. Full responses in
`scratch/labor-token-guard/verify.jsonl`.

| Step | Result |
|---|---|
| FARMING on | ok=0, precondition, `unknown labor 'FARMING': not a df.unit_labor name — did you mean PLANT?`, took_ms 16 |
| FARMER on | ok=0, precondition, `unknown labor 'FARMER': not a df.unit_labor name — did you mean PLANT?`, took_ms 84 |
| plant on | ok=0, precondition, `unknown labor 'plant': not a df.unit_labor name — did you mean PLANT?`, took_ms 5 |
| Labors after the 3 failures | identical to baseline (19 labors, incl. MINE) — fort untouched |
| BREWER on (valid control) | ok=1, `labor BREWER enabled on äs Oslanlumash`, verified on a fresh observe collect |
| BREWER off (restore) | ok=1, labors back to the exact baseline list |
| Journal (`state/journal.db`) | 0 decision rows before and after — the loop stayed paused; nothing was decided or executed on the bad tokens (direct HTTP actions are not planner decisions, so the durable record of the failures is the HTTP responses in `verify.jsonl`) |
| Game state at end | still paused (`actions.get_paused` → True) |

**No-Lua-call proof.** Three independent legs, not the absence
of a crash: (1) the reason text is the Python guard's — an
unguarded call returns Lua's `(lua command):426: unknown labor:
FARMING`, a different string, and no such text appears anywhere
in the responses; (2) the failures took 5–84 ms against ~8–9 s
for the real toggles (no units re-read, no Lua round-trip);
(3) the offline table asserts `_helper_or_fail` is never called
for these tokens. The valid control proves the same path still
reaches Lua and lands.

## 5. Insane-dwarf latent — noted, NOT folded in

Checked as briefed. It shares the `labor_toggle` action but is a
different check, not the same lines:

* `lua/units.lua:118` — the observe pre-check lists citizens with
  sanity-ignoring `dfhack.units.isCitizen(u, true)`, so an insane
  dwarf IS in the snapshot's citizen list (and Python's
  `_find_citizen` finds them).
* `lua/act_labor.lua:16` — the toggle uses sane-only
  `dfhack.units.isCitizen(u)`, so the same dwarf matches zero
  targets and the helper returns `no such citizen` (precondition).

Left unfixed here by design; it needs its own track (decide
whether the snapshot, the helper, or the Python layer should
own the sanity rule).

## 6. Teardown verification

`teardown_scratch.py teardown --stack scratch/labor-token-guard/stack.json`
exit 0: daemon 45046 SIGTERM/graceful, DF 44901 SIGKILLed, Xvfb
44888 SIGTERM. Follow-up `check` exit 0 — all PIDs gone,
ports 5011/8796 free, :108 socket gone. The neighbouring
queue-wait-live-proof (:107/5010) and hal-decider-worker-timeout
stacks were left running untouched (verified by cwd).

## 7. Open items / notes for the coordinator

* Branch is 6 commits behind `origin/main` at push time
  (ghost-slab merges landed while this track ran); none of the 6
  touch `actions.py` or `test_actions.py`, so a clean merge is
  expected. No rebase done — merge is the coordinator's call.
* The offline suite re-run on the exact pushed code is 7412
  passed + 1 environmental failure (see §3): the teardown
  end-to-end test's hardcoded port 8798 is held by the parallel
  hal-decider-worker-timeout track's daemon. Not a regression;
  the first full run was fully green.
* Deploy waits for wake, per the brief (diary/daemon deploy is
  the coordinator's; this change is Python-only, no Lua change).

# PROOF — labor-token-guard-labor-toggle (re-verification)

Branch: `track/labor-token-guard-labor-toggle` (base `origin/main`
202954d).
Worktree: `~/workspace/df-agent-harness-worktrees/labor-token-guard-labor-toggle`.
Scratch: `~/workspace/df-agent-harness/scratch/labor-token-guard-labor-toggle/`
(`start_scratch.py`, `verify_labor_guard.py`, `verify.jsonl`,
`verify-summary.json`, `stack.json`).

## 0. Finding: the guard was already built — this track re-verifies it

The brief's job is already on `origin/main` at this track's base.
Commit `003f258` ("labor-token-guard: fail fast on unknown labor
tokens in labor_toggle", 2026-12-07 07:41 UTC) implemented exactly
what the brief asks, with its own proof at
`proof/labor-token-guard/PROOF.md` + `SELF-REVIEW.md`. Re-checked
at base before writing any code:

* `src/dfagent_harness/actions.py:3966` — `_validate_labor_token`
  raises `_Fail("precondition", ...)` naming the token and the
  closest legal values; `labor_toggle` calls it first (line 4008),
  before the units read and before any Lua call.
* `UNIT_LABORS` (line 3840) — frozenset of 83 `df.unit_labor`
  names, generated from `tests/fixtures/runtime-enums-0.47.05-r8.json`
  (`unit_labors`, probed live on DF 0.47.05 + DFHack 0.47.05-r8,
  verified 2026-12-04), pinned to the fixture by
  `test_unit_labors_matches_runtime_fixture`. The brief's
  "do not hardcode a list that can drift" is met by
  fixture-grounding + the pinning test, not by a runtime enum
  fetch: the game version is pinned, so the enum cannot drift,
  and any drift between set and fixture fails loudly. The
  brief said 84; the fixture carries 83 — the fixture is the
  authority (same correction the 003f258 track recorded).
* `_LABOR_ALIASES` — FARMING/FARMER→PLANT, PLANT_GATHERER→
  HERBALIST, MINER→MINE, grounded in the catalog and live
  failures; the alias wins over difflib on purpose (difflib
  alone suggests PAPERMAKING for FARMING, SHEARER for FARMER).
* `act_labor.lua` still carries its own `unknown labor` check
  as the backstop (untouched).
* No other layer validates the token (re-checked `catalog.py`,
  `routes_actions.py`, `typed_ids.py` — same conclusion as the
  003f258 proof); all entry paths go through `labor_toggle`
  (`routes_actions.py:327` via the `labor` alias and the
  `labor_toggle` registry-name fallback; `daemon.py:1798`).

Building the guard a second time would duplicate merged work, so
this track made **no code change** and instead re-proved the
guard live on a fresh scratch stack, with legs the first proof
did not have (direct-Lua before-leg, MINER/XYZ tokens,
wrong-dwarf distinguishability, non-string token, by-id MINE
roundtrip), plus a fresh full offline suite run.

## 1. Guard analysis (where a guessed token fails, before vs after)

Before (reproduced live this track, §2): the token reaches
`act_labor.lua`, whose `df.unit_labor[PARAMS.labor] == nil`
check errors inside `pcall`; the helper returns
`{ok=false, error="(lua command):426: unknown labor: FARMING"}`.
That string does not name a legal labor, does not say the token
was the problem vs the dwarf, and is indistinguishable in shape
from any other Lua-side failure.

After (the guard): Python raises `_Fail("precondition")` before
any read or Lua call. Exact reason shapes from the live run:

* `unknown labor 'FARMING': not a df.unit_labor name — did you mean PLANT?`
* `unknown labor 'FARMER': not a df.unit_labor name — did you mean PLANT?`
* `unknown labor 'plant': not a df.unit_labor name — did you mean PLANT?`
* `unknown labor 'MINER': not a df.unit_labor name — did you mean MINE?`
* `unknown labor 'XYZ': not a df.unit_labor name — Valid labors include MINE, CARPENTER, BREWER, PLANT, HERBALIST.`
* Non-string: `labor must be a string naming a df.unit_labor, got int: 42 — Valid labors include ...`

Distinguishability (live): a valid labor on a nonexistent dwarf
fails as `no citizen matching 'No Such Dwarf'` (precondition,
took 5918 ms — a real units read), a different string from the
unknown-labor refusal. The insane-dwarf refusal (`{name} is
{mood} - insane dwarves cannot take labors`, `dd1141f`) is a
third distinct string. The three failure classes — bad token,
bad dwarf, insane dwarf — are mutually distinguishable by
reason text alone.

Fail-fast timing: guard refusals took 36–95 ms; the real
toggles took 7723–8315 ms and the wrong-dwarf read 5918 ms.
No Lua call happens for a bad token (reason text is the
Python guard's; no `(lua command)` text appears; the offline
table asserts `_helper_or_fail` is never called for these
tokens — see `tests/test_actions.py::TestLabor::
test_malformed_labor_token_table`, 15 subtests, green in §3).

## 2. Live verification (VM scratch stack, real game)

Stack (recorded in
`scratch/labor-token-guard-labor-toggle/stack.json`): display
**:114**, RPC **5012**, HTTP **8797** — :108/5011/8796 were
owned by the parallel insane-dwarf-other-selectors track and
:113 by another stack, so :114/5012/8797 were picked (verified
free first). DF pid 27935, Xvfb pid 25849, daemon pid 29607.
DF tree: own copy of `scratch/m2-embark/df` (3.0G, copied for
this track), clean base `region2-00125-04-01` restored from
`saves-clean/region2-00125-04-01-clean`. Loaded paused
(GUARD 1 OK): date 125-04-01, 7 citizens, drink 38, food 32,
wood 123. Daemon loop paused, diary off. The live S2
daemon/fort and the year-run-336 stack (both on Mikey's asleep
desktop) were never touched.

Run: `verify_labor_guard.py` via the scratch daemon HTTP API
(`POST /v1/actions/labor_toggle` — the model's path), dwarf
**äs Oslanlumash, id 5407**, tick 101323; plus direct
in-process calls for the before-leg and the non-string token.
Full responses in
`scratch/labor-token-guard-labor-toggle/verify.jsonl`.

| Step | Result |
|---|---|
| Before: direct `_run_helper(act_labor.lua, FARMING)` (guard bypassed) | ok=0, `(lua command):426: unknown labor: FARMING` — the old layer/error, reproduced live |
| FARMING on | ok=0, precondition, `unknown labor 'FARMING' ... did you mean PLANT?`, 80 ms |
| FARMER on | ok=0, precondition, `... did you mean PLANT?`, 36 ms |
| plant on | ok=0, precondition, `... did you mean PLANT?`, 63 ms |
| MINER on | ok=0, precondition, `... did you mean MINE?`, 84 ms |
| XYZ on | ok=0, precondition, `... Valid labors include MINE, CARPENTER, BREWER, PLANT, HERBALIST.`, 95 ms |
| MINE on 'No Such Dwarf' | ok=0, precondition, `no citizen matching 'No Such Dwarf'`, 5918 ms |
| Labors after the failures | identical to baseline (19 labors, incl. MINE) — fort untouched |
| BREWER on (valid control) | ok=1, `labor BREWER enabled on äs Oslanlumash`, verified on a fresh snapshot (19→20 labors) |
| BREWER off (restore) | ok=1, labors back to the exact baseline list |
| MINE by id on Rakust Cattenaval, id 5408 | ok=1 on, ok=1 off, labors restored — the by-id path lands too |
| Non-string labor 42 (direct call) | `_Fail` precondition, `labor must be a string naming a df.unit_labor, got int: 42 ...` |
| Journal (`state/journal.db`) | 0 decision rows before and after — the loop stayed paused; nothing was decided or executed on the bad tokens |
| Game state at end | still paused (`actions.get_paused` → True) |

`VERIFY ALL PASS` — 13/13 checks
(`before_direct_lua`, `guard_FARMING`, `guard_FARMER`,
`guard_plant`, `guard_MINER`, `guard_XYZ`,
`wrong_dwarf_distinct`, `failures_untouched`,
`control_BREWER_on`, `control_BREWER_off_restored`,
`control_MINE_by_id_roundtrip`, `guard_non_string`, `journal`).

### Scratch-start gotcha (fixed in this track's scratch script only)

The first start attempt failed: DF died on
`libSDL-1.2.so.0: cannot open shared object file` and RPC never
came up. Root cause: `reload_fort.HARNESS` resolves to the
worktree root, which has no `scratch/deblibs` — the deblibs
live only in the main repo's `scratch/deblibs` — so
`launch_env()` returned no `LD_LIBRARY_PATH`. Fix (in
`scratch/labor-token-guard-labor-toggle/start_scratch.py`
only, not repo code): set `LD_LIBRARY_PATH` from
`deblibs.deblibs_ld_library_path(MAIN)` after `launch_env()`.
Second attempt came up clean. Worth a note for the
coordinator: any track whose worktree start script uses
`reload_fort.launch_env()` hits this; the prior
labor-token-guard track's script has the same latent bug
(it worked then, presumably because its launch inherited a
usable library path another way — not investigated further).

## 3. Offline verification

Exact AGENTS.md invocation, from the worktree, main repo `.venv`:

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive \
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **7514 passed, 2 skipped, 13 deselected, 1694 subtests
passed** in 416 s. (Count is higher than the 003f258 proof's
7413 — later merges added tests; no failures.)

`ruff check src/dfagent_harness/actions.py tests/test_actions.py`
— clean. No code was changed in this track, so there was
nothing new for ruff or the suite to catch; the runs exist to
confirm the base under verification is green.

## 4. Teardown verification

`teardown_scratch.py teardown --stack
scratch/labor-token-guard-labor-toggle/stack.json` exit 0:
daemon 29607 SIGTERM/graceful, DF 27935 SIGKILLed, Xvfb 25849
SIGTERM. Follow-up `check` exit 0 — all PIDs gone, ports
5012/8797 free, :114 socket gone. Neighbouring stacks left
running untouched (verified by ps: :108 DF 22918 + daemon
23693, :113 Xvfb 16577, DF 27883 all still up; `ss` shows
5012/8797 free).

## 5. Open items / notes for the coordinator

* **This brief is done — twice over.** The guard it asks for
  merged as 003f258 before this track's base; this track adds
  only an independent live re-verification (with new legs) and
  these two proof files. No merge conflict risk: the branch
  contains no code change. Recommend closing the queued brief
  as already-implemented + re-verified, not merging a duplicate
  guard.
* No rebase done; branch is at base 202954d plus the two proof
  files. Push is the coordinator's call — nothing here needs a
  deploy (no code changed; the guard itself is Python-only and
  its deploy waits for wake like any other change, per the
  003f258 proof).
* The deblibs/`launch_env()` worktree gotcha (§2) is worth
  flagging to other tracks: a worktree start script that relies
  on `reload_fort.launch_env()` for `LD_LIBRARY_PATH` silently
  gets none.

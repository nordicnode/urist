# PROOF — appoint-manager-followup

Track: `track/appoint-manager-followup`, base `origin/main` @ `7054d3c`
(rebased from `47f33b5`). Scratch only — the live daemon and live
fort (S2 Mörulethad, :99 / RPC 5000) were never touched.

## Root cause (found, reproduced, fixed)

The hardcoded nobles-screen order was wrong once the fort has a
mayor. `NOBLES_SCREEN_ORDER` (old `actions.py`) listed 8 rows with
manager at index 4 — verified 2026-11-26 on the pre-mayor fort.
On S2 (61 citizens, population ≥ 50, expedition leader became
mayor) the screen has 9 rows and manager is row 5:

| row | pre-mayor fort (region5) | S2 (61 citizens) |
|-----|--------------------------|------------------|
| 0 | EXPEDITION_LEADER (8) | MAYOR (9) |
| 1 | MILITIA_COMMANDER (4) | CAPTAIN_OF_THE_GUARD (7) |
| 2 | SHERIFF (6) | DUNGEON_MASTER (21) |
| 3 | HAMMERER (20) | MILITIA_COMMANDER (4) |
| 4 | **MANAGER (10)** | HAMMERER (20) |
| 5 | CHIEF_MEDICAL_DWARF (11) | **MANAGER (10)** |
| 6 | BROKER (12) | CHIEF_MEDICAL_DWARF (11) |
| 7 | BOOKKEEPER (13) | BROKER (12) |
| 8 | — | BOOKKEEPER (13) |

(position_id in brackets; rows read off the live screen with
`probe_noble_screen.lua`, 2026-12-06, on both forts.)

`appoint_noble` sent 4 Downs, landed on the hammerer row, and
appointed the candidate there — while the manager read-back stayed
`[]`. That is live decisions 2999 and 3046 (both Kib Rakustzim,
both read-back `[]`, both silently made Kib the hammerer).

## The fix

1. **Live screen-order probe** — new `src/dfagent_harness/lua/
   probe_noble_screen.lua` (via `dfhack.gui.getCurViewscreen()`;
   `df.global.ui.main` has no `viewscreen` field in r8) returns
   the rows in display order plus the active list's cursor.
   Refuses unless on `layer_noblelist/List`.
2. **`ui.appoint_noble`** — finds the target row by position code
   (sheriff → SHERIFF / CAPTAIN_OF_THE_GUARD, expedition_leader →
   EXPEDITION_LEADER / MAYOR, the rest 1:1), navigates closed-loop
   (one Down/Up per cursor read, stall detection, verify before
   Return), refuses when the code is absent. `NOBLES_SCREEN_ORDER`
   removed from `actions.py` (`__all__` too) — no hardcoded order
   remains anywhere.
3. **Cadence** — the manager-appoint step (rule 3, factored into
   `_manager_appoint_decision`) now also runs in
   `_safety_net_decisions` on model ticks (skipped while
   `nobles:manager` is in backoff), and named `ui:` failures
   record the 180 s backoff like any `act()` failure (the
   exception-shaped `"ui action ... failed:"` result never backs
   off — unknown outcome).
4. **Tests** — fixtures are the live rows above; `_parse_noble_screen`
   has a malformed-input table; the `_net` mock in
   `test_safety_net_cook_is_not_the_models_pending` was updated
   for the new `_safety_net_decisions` signature (see SELF-REVIEW).

## Live verification on scratch (:98 / RPC 5001)

Before (old code, `prove_s2copy.py`, S2 copy
`gen2-region7-00332-0-00338-01-19`, 2026-12-06): S1 Kib as
manager ok=False read-back `[]` (26.3 s, Kib became hammerer);
S2 alternate Catten as manager ok=False read-back `[]` (29.0 s,
Catten became hammerer); S3 Kib as broker ok=False read-back `[]`
(27.6 s). Systematic failure reproduced.

After (fixed code, `prove_fix2.py`, same S2 copy re-copied fresh,
49,640,455 bytes):

| exp | fort | appoint | result |
|-----|------|---------|--------|
| F1 | region5, 6 citizens, 243-12-18 | Mafol 8172 manager (replace, row 4) | ok=True, 12.7 s, seat [8172] |
| F2 | s2copy-0119, 61 citizens, 338-01-19 | Kib 13524 manager (vacant, row 5) | ok=True, 28.2 s, seat [13524] |
| F3 | same S2 copy, no reload | Bëmbul 13525 manager (replace, mayor + 2 offices) | ok=True, 30.4 s, seat [13525], offices [MILITARY_GOALS, MEET_WORKERS, MANAGE_PRODUCTION] |

F2 is the 2999 replay: the exact candidate, fort, and seat that
failed live now appoints ok=1. F3 covers the replace branch and
multi-office on the big fort. The probe rows logged by the driver
match the tables above on both forts.

## Offline suite + lint

Offline suite (exact AGENTS.md invocation, post-rebase final
code): **7262 passed, 2 skipped, 13 deselected, 1617 subtests
passed in 249.48s** (2026-12-06). `tests/test_ui.py` +
`tests/test_planner.py` alone: 468 passed, 124 subtests passed.

`ruff check src scripts tests`: **All checks passed!**
(CI `lint.yml` runs `ruff check` only; `ruff format --check`
would reformat pre-existing code across the repo and is not
the enforced style.)

## Scratch stack + teardown

Stack record: `proof/appoint-manager-followup/stack.json`
(display :98, RPC 5001, HTTP 8799 unused — no scratch daemon was
ever started, so `daemon: null`; DF pid 3657233, Xvfb pid 2174116).
Xvfb :98 pid 2174116 predates this track (orphaned from the
window-proof track); it served this track's display and is torn
down with it.

Teardown verified 2026-12-06 ~14:20 PT. `teardown_scratch.py
teardown` refused at first: the recorded Xvfb pid 2174116 is
supervised — its cgroup is `urist-xvfb-scratch.service`
(user unit, active since 2026-12-05 20:46 PT, Restart=
on-failure), so killing the pid would have it restarted by
systemd. Stopped properly instead: scratch DF 3657233 killed
by PID after a cwd check (`/home/mikey/urist/scratch/
m2-embark/df`), then `systemctl --user stop
urist-xvfb-scratch.service` (exit 0). `teardown_scratch.py
check --stack proof/appoint-manager-followup/stack.json`
then exited 0: both PIDs down, stack DOWN. Ports 5001/8799
free, no X98 socket; live units (xvfb-main, df-main, daemon)
still active. No other track uses :98 (only pid 3657233 had
DISPLAY=:98). Nothing else was killed.

Live stack untouched throughout: live DF, :99, RPC 5000, HTTP 8766,
and the live save dir (read-only) were never written to. The S2
copy was re-copied from the dated backup each run; the live save
dir was only ever read.

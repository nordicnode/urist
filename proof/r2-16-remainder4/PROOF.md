# r2-16-remainder4 — justice_active flip, interrogation, guild mode

Base: main `28d1a7f`. Branch `track/r2-16-remainder4`, worktree
`~/workspace/urist-worktrees/r2-16-remainder4`. VM only.
Scratch stack Xvfb :201 / DFHack RPC 5101 / daemon HTTP 8901,
DF dir `scratch/r2-16-remainder4/df`, state
`scratch/r2-16-remainder4/state`, save fresh clean base
`r216r4-clean` (125-04-01, tick 101323, 7 citizens), daemon
loop-paused. Recorded in `scratch/r2-16-remainder4/stack.json`
each bringup; final stack daemon 22702 / DF 21467 / Xvfb 21414.
Main fort never touched (it was down after a mid-track VM
restart; left to supervisor/coordinator).

Scripts beside this file: `bringup.py`, `probe_flip.py`,
`probe_screen.py`, `probe_guild.py`, `probe_tantrum.py`,
`probe_tantrum_pin.py`, `probe_berserk.py`, `probe_fell.py`,
`probe_tantrum2.py`, `probe_tantrum3.py`,
`probe_flip_isolate.py`, `probe_interrogate.py`,
`probe_built_actions.py`.

## Verdicts

### justice_active flip — SOLVED, built generally

Isolated on fresh forts, reproduced twice (second time after
the VM restart killed every stack):

- Baseline, no officer: `justice_active=false`.
- z status screen, no officer: still false (Right x4, Enter
  opened Animals — tab cursor persists between openings).
- Sheriff appointed via the real nobles screen
  (`actions.appoint_noble`, Rakust 5408): still false,
  including after ~5000 unpaused ticks (probe_flip).
- z status screen opened with sheriff seated: **true in the
  same paused tick** (101323), before any tab navigation.
  Escape x2 back to map, stays true.

Root cause of the long-standing remainder: the status screen
recomputes crimes_active from officer presence on open; a
human opens z sooner or later, the harness never did, so
every harness appointment left justice inactive and mandate
violations produced no crime (earlier proofs set the flag by
lua as recorded manufacture).

Built: `ui.activate_justice` (closed-loop status-screen open
off `lua/probe_justice_screen.lua`, already-active no-op,
no-officer named refusal), `actions.activate_justice` +
catalog, planner rule 7 (`ui:activate_justice` when an
officer is seated and justice inactive; daemon wiring).
Live with the built action on a fresh fort: refusal with no
officer naming the missing seat; appoint sheriff; activate
ok, `justice_active=true`, back on map.

### Guild mode — SOLVED (mandate 2 = Guild, crime 2 = Job Order)

Mayor appointed by lua row-fill + histfig link (recorded
manufacture, r2-16-rest route), `mandate_timeout=1`; the game
generated a Make mandate (mode 1, SHIELD x3, limit 13280) at
tick 132100. Mode forced to 2 + expiry forced (recorded
manufacture of the mode field only): expiry created crime
id 0 **mode 2**, criminal Ral 5413, discovered+sentenced at
creation, punishment entry officer sheriff Rakust 5408
downgraded to beating (no jail). Justice screen label read
live: **"Violation of Job Order. Injured Party: Lòr
Mebzuthkin, mayor."**, Cages&Chains 0 of 1.

`MANDATE_MODE_BY_INT` gains 2=Guild, `CRIME_MODE_NAMES` gains
2="Violation of Job Order". Natural guild-mandate generation
is still unobserved — the mapping is proven by the expiry
path + screen label, not by a naturally generated guild
mandate. Said so in code comments and docs.

### Interrogation — live flow proven, built generally

Open case staged by tantrum pinning (teleport cluster +
Olon stress 500000, recorded manufacture): crime 0 mode 5
Disorderly Conduct, criminal Olon 5409, discovered,
needs_trial, 5 witnesses. Justice screen (z, Right
closed-loop to page value 7, Enter): cases=1, jails 0/1.
`i` opens the choice list (cur_column 3; accused first, then
citizens, then animals; 18 choices). Enter on Olon: with a
captain of the guard seated (Zulban 5411, lua appointment),
the captain posted **InterrogateSubject**, met Olon, job
cleared. Counterintelligence screen (`c`): "There is no
counterintelligence information yet. If a crime involves a
conspiracy, an interrogation may reveal the plot." Cases
stay open — interrogation does not convict.

Built: `ui.interrogate` (closed-loop tab/case/choice
navigation off the screen probe; no open case or target not
in list refuses before Enter), `actions.interrogate` +
catalog. Live with the built action: interrogate Äs 5407
(non-first choice) ok, captain job InterrogateSubject seen
next poll, back on map.

Sheriff-only interrogation UNVERIFIED: in the first attempt
the sheriff was already dead (Olon killed him during tantrum
pinning — "Rakust Cattenaval, Stoneworker has been found
dead"), so only the captain route is proven; the retry
staging produced no tantrum crime in ~50k ticks. Catalog
text requires a captain, matching the proven route.

### Export mode — still open, honest

No live export-violation crime was produced (needs depot +
broker + export mandate + banned goods traded + caravan
departure; not attempted this track). Crime mode 1 stays
UNMAPPED/raw in code — not inferred from the wiki order,
even though 0/2/5 now fit it.

## Manufacture, recorded plainly (scratch only)

Mayor/captain lua appointments + histfig links; mandate mode
+ expiry forcing; citizen teleport clustering + stress
pinning for tantrums; berserk/fell mood writes (both
negative: no crime — berserk dwarf was killed by citizens,
fell produced nothing in ~10k ticks). Sheriff appointment,
status/justice screen navigation, mandate generation,
expiry crime, sentencing, tantrum, interrogation job are
real game mechanics through the harness API/screen routes.

## Tests

- Focused: test_justice + DecideJusticeTests 164 passed;
  TestParseJusticeScreen + TestCrimeModeName 6 passed
  (malformed-input table for the new Lua consumer, live
  shapes: page_cursor 4 / visible_pages [0,1,2,3,7], case
  mode 5, choices [5409,5407,5408]).
- Full offline suite (exact AGENTS.md invocation):
  **9452 passed, 2 skipped, 13 deselected, 1999 subtests**
  (first run 119 failed: the two new catalog actions pushed
  unlock_door/unassign_restraint past the catalog cap and
  lacked ACTION_DEFAULTS/ID_PARAMS rows; prose tightened,
  cap re-derived 51,800 -> 52,700 inside the 18,000-token
  budget, rows added, postcondition + outcome-classify
  coverage added; then green).
- Ruff: clean on changed Python + proof scripts.

## Teardown

Final stack (daemon 22702 / DF 21467 / Xvfb 21414):
`teardown_scratch.py teardown --stack
scratch/r2-16-remainder4/stack.json` rc 0 ("stack
'r2-16-remainder4' is DOWN (all pids gone, ports free)"),
`check` rc 0. Earlier stacks torn down the same way (one
died with the mid-track VM restart; scratch rebuilt fresh
and the flip isolation reproduced).

Verdict: justice_active flip, guild mode, and interrogation
CLOSED with built actions + planner rule; export-violation
mode, natural guild mandate, sheriff-only interrogation,
and the literal Zokunthob crime remain. R2-16 row stays
OPEN for that remainder.

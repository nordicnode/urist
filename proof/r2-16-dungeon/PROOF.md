# r2-16-dungeon — dungeon positive: flags.justice + metal cage

Base: main `413600b`. Branch `track/r2-16-dungeon`, worktree
`~/workspace/df-agent-harness-worktrees/r2-16-dungeon`. VM only.

Scratch stack: Xvfb :174 / DFHack RPC 5074 / daemon HTTP 8864,
DF dir `scratch/r2-16-dungeon/df` (main checkout), state dir
`scratch/r2-16-dungeon/state`, save = fresh copy of
`saves-clean/region2-00125-04-01-clean` as `r216dun-clean`
(125-04-01, tick 101323, 7 citizens). Recorded in
`scratch/r2-16-dungeon/stack.json` (daemon 64474 / DF 64444 /
Xvfb 64425). Main fort never touched (5000/8766 still
listening at teardown).

## Root cause

`designate_jail` set only `is_room`. A 47.05 jail cell also
needs `flags.justice` (building flag, the q-menu justice
toggle) — structure introspection found it; there is no
reserved-count field in `ui` or `viewscreen_justicest`
(`jails_present`/`jails_needed` are screen-computed), and
restraint parents/children were 0/0 in the jailed state, so
the reserved-count and parent/occupancy candidates are
closed as non-mechanisms. Second root cause: a wooden cage
is ineligible even with both bits; cages must be metal.
Rope chains are eligible.

Manufacture, recorded plainly (scratch only): noble
appointments by row-fill + histfig position links (mayor
5410, captain 5411, sheriff 5413), `justice_active=true` by
lua, mayor `mandate_timeout=1`, mandate mode forced Make +
`timeout_counter` forced to expiry, sheriff labors stripped
(idle officer), phase A/B/C/E bit/material writes by lua
(flag set, is_room cleared/restored, cage ash→iron), phase
API none. Everything else — mandate generation, violation
crime, sentencing, escort jobs, serving — is real game
mechanics through the harness API.

## Live phases (fresh fort, idle sheriff)

- A flag+room: Cage #8 (ash) + Chain #9 (pig-tail rope)
  designated; criminal 5412 sentenced tick 114218,
  `chain=9`, `prison_counter` 6707→5797 serving, held in
  the 3x3 around the chain. JAILED.
- B flag-only (is_room cleared, chain occupied, wooden cage
  free): criminal 5408 downgraded, beating 10, chain -1.
  Confounded by cage material; not claimed as is_room
  necessity alone. (Probe watch initially masked this with
  phase A's prisoner; fixed, raw samples show downgrade.)
- C cage flag+room (chain occupied): criminal 1700 at the
  jail tile downgraded, beating 2, chain -1. Wooden cage
  ineligible.
- E iron cage flag+room (material manufacture): criminal
  5409 `chain=8` at sentencing, officer `CageLargeCreature`
  escort across the map, serving 10080→9359 at the cage.
  JAILED.
- API fixed route: fresh Chain #10 built (97,104,175),
  before `is_room/justice/is_metal` all False,
  `actions.designate_jail` ok, after True/True/False,
  `jail_inventory` designated 3 / undesignated [] /
  ineligible [] / free 1 / missing 0; criminal 1714
  `chain=10`, officer `ChainAnimal` escort, serving
  6720→6222 held at the chain. JAILED.

## What landed

- `designate_jail.lua` sets `flags.justice=true` with
  `is_room`; `actions.designate_jail` verifies both bits on
  buildings re-read.
- `buildings.lua` emits `justice` + `is_metal` for
  Chain/Cage.
- `justice.assess_jail`/`jail_inventory`: designated =
  both bits (either absent = unknown, old collect);
  eligible = Chain any material, Cage metal only;
  designated/free/missing count eligible cells only;
  `ineligible` list; malformed bits raise. Planner
  undesignated route therefore never re-designates a
  wooden cage.
- Postcondition requires both bits; catalog/planner/
  attention/briefings/justice texts state the proven
  mechanism (rope chain works, cage must be metal).

## Remainder for R2-16

Dungeon positive is CLOSED by this proof. Row stays OPEN:
`justice_active` flip mechanism, interrogation live flow,
guild/export mandate modes, metal-cage production route
(make_cage is wooden; forge MakeCage unproven — chain is
the proven jail path), literal next Zokunthob crime.

## Tests

- Focused: test_justice + test_postcondition 370 passed.
  Fixtures grounded in live shapes (rope chain
  True/True/False, iron cage True/True/True, ash cage
  ineligible, room-without-justice undesignated).
- Full offline suite (exact AGENTS.md invocation): 9116
  passed, 2 skipped, 13 deselected.
- Ruff: clean on changed Python + proof scripts.

## Teardown

`teardown_scratch.py teardown --stack
scratch/r2-16-dungeon/stack.json` rc 0 ("stack
'r2-16-dungeon' is DOWN (all pids gone, ports free)");
`check` rc 0. Daemon 64474, DF 64444, Xvfb 64425 gone;
ports 5074/8864 free; main 5000/8766 untouched.

# r2-16-remainder — jail designation route + dungeon-positive negatives

Base: main `006c835`. Branch `track/r2-16-remainder`, worktree
`~/workspace/df-agent-harness-worktrees/r2-16-remainder`. VM only.
Restart track: previous agent's uncommitted work reused after
audit; its central claim (designation prevents downgrade) was
NOT supported by its own logs and is corrected below.

Scratch stack: Xvfb :171 / DFHack RPC 5071 / daemon HTTP 8861,
DF dir `scratch/r2-16-remainder/df` (main checkout), state dir
`scratch/r2-16-remainder/state`, save = fresh copy of
`saves-clean/region2-00125-04-01-clean` as `r216rem-clean`
(125-04-01, tick 101323, 7 citizens). Recorded in
`scratch/r2-16-remainder/stack.json` (daemon 7265 / DF 5493 /
Xvfb 5450 after the runtime restart killed the first stack
98609/98522/98508). Main fort never touched. A second scratch
(R2-21, :170/5070) ran concurrently; collect latency was high,
so sentencing was polled by direct lua (`probe_fast.py`).

Manufacture, recorded plainly (scratch only): noble appointments
by row-fill + histfig position links (mayor Lòr 5410 pos 9,
captain Zulban 5411 pos 7, sheriff Ral 5413 pos 6, entity 601);
`justice_active=true` by lua; mayor `mandate_timeout=1`;
mandate `timeout_counter` forced to expiry (and in
`probe_fast.py` runs, mandate `mode` forced to 1 Make);
fortress-guard squad constructed by lua in the squad variant;
officer labors stripped in that variant; civzones constructed
by lua in zone variants; one punishment's officer forced
-1 -> captain in the officer variant. Everything else —
mandate generation, violation crime, sentencing, beating
delivery (BeatCriminal job), cage/chain construction — is real
game mechanics through the harness API.

## What landed (proven)

- `actions.designate_jail(building_id)`: writes `is_room=true`
  + 3x3 room rect/extents (Interior=3) on a built Chain/Cage
  via `lua/designate_jail.lua`, verified by buildings re-read
  (`is_room` True). Live: Cage #8 and Chain #9 designated
  (api/api2/api3 runs and final re-proof after undesignating:
  both ok, `was_room=false`, `room_desc=null` — the game's
  room description is EMPTY for restraints, live shape pinned
  in tests). Non-restraint refused before write (building #7
  Workshop, `_Fail`). Malformed ids refused offline.
- `buildings.lua` emits `is_room`/`room_desc` for Chain/Cage;
  `justice.jail_inventory`/`assess_jail` count designated
  cells (`inside_dungeon` = designated count, None on an old
  collect without `is_room`, 0 with no restraints);
  undesignated restraints do not count as free or toward the
  ~pop/10 request; malformed `is_room` raises. Live final:
  designated 2, undesignated [], inside_dungeon 2, requested
  2, missing 0.
- Planner rule 5 designates an undesignated restraint
  directly (`designate_jail` decision) when justice is active
  and the jail is short; otherwise log decision. Catalog,
  briefings, attention, postcondition (`_check_designate_jail`),
  typed ids, outcome-classify audit updated. Catalog cap
  51,200 -> 51,400 (designate_jail added).

## Dungeon positive — STILL FAILING (exact negatives)

Every staged prison sentence downgraded to a beating
(`chain: -1` never assigned; `prison_counter` = months x 3360
at sentencing, then beating flips, BeatCriminal delivered by
the sheriff). Variants tried on this fort, all downgraded:

1. Chain+Cage `is_room` only, room rect 0 (api run).
2. `is_room` + 3x3 rect, extents=1 Stockpile (api2).
3. `is_room` + 3x3 rect, extents=3 Interior (api3: criminal
   5412, officer sheriff 5413 fishing, no punishment job,
   downgrade ~4,755 ticks after sentencing).
4. ActivityZone civzone over restraints, zone_flags active +
   bits 12-31 (allbits3: prison_counter 10080, then beating).
5. Guard squad constructed (captain leader, sheriff member)
   + both officers' labors stripped + designated restraints
   (squad run: criminal 1778 downgraded).
6. Civzone type 12 CaptiveRoom over designated restraints.
7. Civzone type 29 DungeonCell over designated restraints
   (criminal 5407 beaten, BeatCriminal by sheriff).
8. Restraint owner = captain 5411 (room_desc still empty;
   criminal 5412 beaten).
9. Plain undesignated Chain+Cage, no zone (criminal 5638
   prison 13440 -> beating 10, BeatCriminal).
10. Officer forced to captain (sheriff criminal, officer was
    -1): captain never took a punishment job; sentence
    evaporated (prison_counter 13440 -> 0, no beating).

Officer selection observed: sheriff is the punishment officer;
when the sheriff is the criminal, officer is -1 (captain is
not substituted). `unk_10` counts down 1 per 10 ticks from
10080 while unassigned (time-to-assign shaped), but downgrade
happens well before it expires when the sheriff is officer.

So designation is presumed necessary (47.05 has no dungeon
zone_flag; raw-96 civzone already negative in r2-16-rest) but
NOT proven sufficient. The missing piece is unidentified —
candidates for the next track: a justice-screen reserved
chains/cages count stored in unknown ui fields, room
parent/children or map-occupancy state the UI designation
sets that lua writes do not, or a fresh-fort staging where
the sheriff is idle at sentencing (this fort aged to tick
~281k with migrants/visitors; several criminals were at the
map edge). Do not claim dungeon positive without
`punishment.chain >= 0` observed live.

## Remainder for R2-16 (unchanged in substance)

1. Dungeon positive: identify the missing piece above; prove
   a criminal actually jailed (chain assigned, prison_counter
   serving, criminal held at restraint).
2. `justice_active` flip mechanism in real play.
3. Interrogation live flow + Intelligence read-back.
4. Guild mandate mode; export-violation crime mode.
5. Literal next crime on Zokunthob (coordinator/live fort).

## Tests

- Focused: test_justice + test_postcondition 367 passed.
  Fixtures grounded in live shapes (designated Chain
  `is_room=True`, `room_desc` absent; malformed `is_room`
  raises; undesignated chain downgrade in
  punishment_readiness).
- Full offline suite (exact AGENTS.md invocation): 9055
  passed, 2 skipped, 13 deselected, 1 failed —
  test_dfh zombie-pid test, flaky under parallel load,
  passes isolated (1 passed); unrelated to this change.
  First run caught catalog over cap (unlock_door omitted);
  prose trimmed, full 51,332 / live 50,509, omitted [].
- Ruff: clean on changed Python + proof scripts.

## Teardown

`teardown_scratch.py teardown --stack
scratch/r2-16-remainder/stack.json` rc 0 ("stack
'r2-16-remainder' is DOWN (all pids gone, ports free)");
`check` rc 0. Daemon 7265, DF 5493, Xvfb 5450 gone; ports
5071/8861 free. First stack (98609/98522/98508) died with the
runtime restart before this restart track began.

# PROOF — sealable-shelter

Branch: `track/sealable-shelter`, base main `c6fcdf0`. Worktree:
`~/workspace/df-agent-harness-worktrees/sealable-shelter`.
Do NOT merge/push/deploy — coordinator gates. Main fort
Zokunthob (:99/5000/8766) untouched, left PAUSED
loop_paused=true (read-only process/port check only).

## Gap

Siege-defense (merged) confines civilians on a siege trigger,
but Zokunthob is a surface camp: no door to seal, no
underground. The §5 dig only fires at stone 0, so a fort with
stone on hand never digs. Resume was gated on a sealable
shelter existing.

## Fix

Planner route (`_sealable_shelter_decision`, P2 threat, one
step/tick, regardless of stone): down-stair → up-stair →
doorway tile → 3x3 room behind it → make_door at carpenter →
build Door in doorway → Shelter burrow over the room.
Geometry: doorway is the room's only entrance (flanking tiles
stay solid); a door in an open 7x7 seals nothing. Direction
(E/W/N/S) probed by daemon (`_derive_shelter_geometry`) with
the dig gate itself, cached: east of the clean-base stair a
4x5 room breaches open sky on the slope (live refusal at
(97,93,174)), hence 3x3 + direction probe. §5/stairwell digs
stand down while the route digs. Unknown inputs abstain (no
dig site / unreadable buildings / no able miner / no pick /
no carpenter / no wood / no clean direction / fewer
than 2 sane citizens).

Siege lock (`_shelter_lock_decisions`): on the siege trigger,
lock unlocked doors once every citizen is inside the room
behind the door, or at once at near/critical tier. Fires even
with the alert already up (citizens need ticks to path in);
goal keys `threat:seal:bldg_<id>` so stand-down unlock covers
them. Re-locks on later ticks if the bit clears.

## Tests

- 12 new tests (DecideSealableShelterTests: stairs regardless
  of stone + §5 stand-down, stage sequence, no-miner abstain,
  no-clean-direction abstain, make→place door, burrow→done,
  malformed table, far-siege lock inside / wait for
  stragglers / near lock at once). Shelter+Sealable+Threat:
  35 passed. Ruff clean.
- Full offline suite (AGENTS.md invocation): 8516 passed,
  2 skipped, 8 failed — all 8 test_install_supervisor (known
  worktree failure: no live DF saves for pointer resolve;
  passes in main checkout per siege-defense PROOF).
- Pre-push self-review done: malformed dig_site/buildings/
  burrows degrade to abstain (also guarded pre-existing §5
  `dig_site["stairs"]` KeyError on malformed site); lock
  inside-check counts unreadable citizen pos as outside.

## Live proof (scratch :98 / RPC 5001 recorded, no daemon)

Clean base region2-00125-04-01 paused, 7 citizens, carpenter
standing. Real collect → daemon dig-site derivation → decide()
→ actions.act per step: down-stair (95,95,175), up-stair,
doorway (96,95,174), room [97,94,174,99,96,174] dir=east,
make_door queued (job 100), Door #8 built at doorway, Shelter
burrow 9 tiles underground. Alert on injected hostiles
(disclosed): citizens gathered 7/7 inside in ~1500 ticks.
3 real goblin invaders spawned (EVIL civ 75, active_invader,
disclosed staging) at (80,94-96,175): decide() emitted
lock_door, locked with 7/7 inside. 6×~1500-tick siege runs
(invader path goals pointed at room centre): hostiles never
entered doorway/room, citizens 7/7 inside alive throughout;
door forbidden bit cleared twice (citizen touching door) and
decide() re-locked each time; final forbidden=true.
LIVE PROOF PASS (scratch/sealable-shelter/live-proof.log;
bringup.py + live_proof.py in this dir).

Honest limits: spawned invaders never moved despite path
goals (no orders/AI), so "hostiles cannot path in" rests on
single-entrance geometry + the game's forbidden-door bit,
not on observed invader pathing. canWalkBetween ignores the
forbidden bit (probed: true through locked door) — not used
as evidence. Citizens clear the bit by touching the door;
daemon re-lock each tick is the mitigation, and a drink/food
stockpile inside the room (not built by this route) is the
follow-up that stops thirst exits. A pre-existing surface
Shelter burrow would block the underground burrow step
(route reads burrow-exists as done) — verify none exists on
the restored save at resume.

Teardown verified: DF pid 10048 SIGKILLed, Xvfb pid 10034
SIGTERM exited, stack DOWN, check exit 0, ports 5001/8770
free, :98 socket gone. No daemon was started.

## Resume readiness

Ready pending coordinator merge+deploy: on resume the route
digs the shelter from the first ticks (P2, survival P1 still
first), before any siege season. Verify at resume: no
pre-existing Shelter burrow, carpenter/wood/miner/pick
present (route abstains naming nothing if absent — other
rules close those gaps). Not a guarantee against
building-destroyers (door can be torn down) or a siege
arriving before the ~1-day build completes.

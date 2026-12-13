# safety-net-threat — proof

Branch `track/safety-net-threat` off `origin/main` (`40a1bd3`;
rebased onto `3a376cf` before push, targeted tests re-run
green: 254 passed).
VM only; live fort untouched (all game work on scratch
RPC 5046 / HTTP 8836 / display :144, copy of live save
`gen2-region6-01050-0-01051-05-08`).

## Audit: threat/seal/shelter on model ticks (before)

decide()-only, all of it: hold_paused (pause), watch log,
seal_and_wait door locks / propose log, muster log, stand-down
log, unseal unlocks, Shelter burrow create + civilian alert,
shelter door lock + wall-seal, stand-down lower-alert +
wall removal, and the sealable-shelter route (dig/door/burrow/
retarget/reserve stockpiles). The safety net carried none.

Other paths do not cover it:

- Daemon siege window (`_siege_unsealed`): only shortens the
  advance window to ~150 ticks / 5 s and breaks it on critical
  events. More frequent model ticks, not deterministic steps.
  Threat-hold only journals.
- Survival escalation: candidates are food/drink/labor goal
  keys only (`survival.ESCALATION_CANDIDATE_*`); no `threat:`
  key can ever inject. It also inserted at the front of the
  tick, spending a survival slot ahead of any threat step.
- Budget: siege steps are P1 threat (survival, domain rank 0),
  but the shelter route is P2 threat and sat in the
  non-survival budget, where an aged craft-relief step
  (P4 needs, effective P1) took the single other slot first.

Measured on the scratch collect (18 citizens, tick 142935,
28 hostiles injected into the state): main code net threat
steps `[]`, decide() `[create_burrow, set_civilian_alert]`;
fixed code net `[create_burrow, set_civilian_alert,
dig_to_completion (route)]`.

## Fix

- Threat block extracted verbatim into shared
  `_threat_decisions(state, summary, readiness,
  threat_sealed_doors, dig_site, net)` (verified: original
  block lines present byte-identical modulo
  `decisions.` → `out.` and `has_u` → summary read).
  decide() runs it whole at §1 (route keeps its 1e position);
  the net runs it first in net order with `net=True`:
  actionable steps only. Log rows (watch/propose/stand-down
  note) and the pause hold stay rule-tick work — a log every
  model tick is spam, the daemon journals threat_hold itself
  and unpauses at tick end, and a pause row would spend a
  survival slot ahead of the alert/lock.
- Net carries: seal locks, burrow create, alert raise,
  shelter lock + wall-seal, stand-down (lower alert, remove
  wall, unlock sealed doors), shelter-route step.
  `_decide_tick` threads dig_site/readiness/sealed-doors into
  the net; sealed-door pruning now runs before both paths.
- No double-fire: blocked goal keys skip; a model copy
  suppresses the net copy (`_model_suppresses_threat`: same
  burrow, same alert direction — a model lowering the alert
  mid-siege does NOT suppress the raise — same door, same
  wall tile, same stockpile category, same dig box); merge
  dedup backstops; siege-burrow create and route-burrow
  create collapse to the P1 copy; seal_and_wait + shelter
  lock on the same door collapse to one.
- Budget discipline: threat P2 joins the survival budget
  (`_is_survival_decision`), so the route cannot defer
  behind aged craft relief; escalation injects behind
  threat P1/P2 steps instead of at the front.
- Found live (below): route work steps under a raised alert
  are never claimed (job outside the burrow). Route
  dig/build/queue/stockpile steps now hold while the alert
  is up, in net and decide() alike
  (`_route_held_by_alert`); burrow create/retarget still
  fire (retargeting the alerted burrow underground is itself
  a sealing step).

## Live scratch proof (model mode, empty model actions)

Scratch copy of the live save (1051-05-08, year tick 142935,
18 citizens, drink 293, no burrows, no door — shelter route
incomplete). Daemon `decider="external"`; driver posted
`actions=[]` every tick, so no threat action can be the
model's. Disclosed staging: 5 real GOBLIN invaders spawned
(`modtools/create-unit`, EVIL civ 74, `active_invader`) at
(20–37, 2, 54), ~95 tiles out; later killed
(`blood_count=0`) for stand-down; 5 more spawned for the
second siege leg.

Leg 1 (siege, surface camp): tick 142935 net rows —
route dig_room deferred (survival budget spent by the two
siege steps), `threat:shelter_burrow` create_burrow ok
(Shelter id 0, 625 tiles), `threat:shelter_alert`
set_civilian_alert ok (civ_alert_idx 0 → 2), craft relief
after threat. Citizens gathered inside: 18/18 inside the
burrow by tick 145875, hostiles still ~95 tiles out.
Route dig_room then failed ok=0 "not claimed by any miner"
— the alert-held flaw above; fixed and re-proved by the
route completing after stand-down.

Leg 2 (stand-down + route): goblins killed, daemon
restarted on fixed code, empty model actions.
`threat:shelter_stand_down` ok tick 147706 (alert 2 → 0).
Route then carried unaided on model ticks:
`threat:shelter_route:make_door` queue_job ok (148326),
`build_door` build_furniture ok (150201, door #15 at
95,96,54), `retarget` retarget_burrow ok (151386, burrow
bbox 93,85,55–117,109,55 → 94,97,54–96,99,54 underground
room), reserve `stockpile` create_stockpile ok (152167,
food pile #16 in the room).

Leg 3 (siege, seal built): 5 goblins spawned again.
`threat:shelter_alert` ok tick 152167 (alert 0 → 2 on the
underground burrow); citizens inside 0 → 5 → 14 → 18/18
by tick 153083. `threat:seal_wall:bldg_15` build_wall
placed building #17 at (95,97,54) but not constructed
within 120 s (ok=0, honest limit below);
`threat:seal:bldg_15` lock_door ok — door forbidden=true,
18/18 citizens inside, alert up, hostiles still outside
at tick 156287. A service restart then killed the scratch
stack before the wall retry (backoff re-emission) could
land; the wall-seal construction itself is already
live-proved by shelter-sealing, and the net emission +
placement + lock are proved here.

Journal: every threat row above is decider `rule`,
fallback_reason `safety_net`. No model action was ever
posted (all `actions=[]`).

## Tests

`tests/test_safety_net_threat.py`: 16 tests, fixtures from
the live observe dump (7 citizens, no burrows, alerts
Inactive/Active-Training) with live-shape mutations (hostile
{id,race,pos}, Door forbidden, Shelter bbox room
[98,95,41,100,97,41] / doorway 97,96,41). Covers far-siege
burrow+alert first-in-net at survival priority, alert-up
lock+wall, stand-down lower+unlock, seal_and_wait lock,
pause/log staying out, route dig survival budget,
alert-held route work, burrow-create dedup, blocked key,
model suppression x2 (incl. lower-does-not-suppress-raise),
malformed burrows/state fail-closed, merge threat beating
aged craft relief, decide() shape unchanged.
`test_throughput_step_b` survival-set pin updated for
threat P2; one `_safety_net_decisions` mock signature in
test_planner updated for the new kwargs.
Targeted: safety-net-threat 16 passed; planner
Threat/Shelter/Seal/SafetyNet/Escalation/Survival 74 passed.
Ruff clean. Full offline suite (exact AGENTS invocation,
main checkout venv — worktree has none): 8906 passed,
2 skipped, 13 deselected, 1959 subtests passed (441.22s).

## Teardown

Scratch stack recorded (`stack.json`): daemon 45825
(restarted; first daemon 44364 stopped cleanly), DF 44078,
Xvfb 44064, display :144, HTTP 8836, RPC 5046. A service
restart killed all VM game processes (scratch and live
alike) during leg 3's wall wait; teardown verification
below confirms the recorded stack is down and ports free.
Live fort save untouched (scratch copy only).

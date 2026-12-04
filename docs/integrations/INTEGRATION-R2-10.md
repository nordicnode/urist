# INTEGRATION — R2-10 military / invasion response

Track branch: `track/r2-10-military`. New files only:
`src/dfagent_harness/military.py`, `tests/test_military.py`.
Nothing else touched. The coordinator does the wiring below at
merge time, one step at a time, live-proving after each.

## What this track built

Pure logic over the observe state, no DFHack/RPC calls, no clock:

* `assess_threat(state, *, siege_reported=False, readiness=None)`
  — threat assessment: who is coming (kind from the race id plus
  the count plus the siege flag), how many, how far (Chebyshev
  + 10 z-penalty, mirroring `planner._nearest_hostile_distance`),
  the tier (none/far/near/critical, same 15/5 thresholds as the
  planner), citizens inside the near tier, and a readiness block.
  Readiness is unknown until the observation lands (see below);
  unknown is never read as zero.
* `select_response(assessment, *, current_alert=None)` — the
  response proposal: none / watch / hold_paused / seal_and_wait /
  muster_at_choke / stand_down, with the §7 stages as per-step
  statuses, named refusals, and `commits_to_fight` True only for
  muster (the model must approve those; never auto-executed).
  A kill is proposed only when the winnable rule holds (squads
  known, equipped soldiers >= hostile count, no megabeast /
  werebeast / vampire / flier / building destroyer).
* Squad management (proposals and checks, not writes):
  `rank_recruits` (§3.2: only-specialist block, Bug 1451 labor
  clearing, combat-skill ranking, married-female ranged note),
  `size_squad` (§3.4 sizing by fort size), `check_uniform`
  (§5.5 have/need, fail-fast naming both numbers),
  `set_alert` (four alerts), `station_order` (station/patrol/
  defend-burrow order data).
* `military_snapshot_lines(state, *, readiness=None)` — the
  §15.1 snapshot section (readiness line, threat line, exception
  line only when something is wrong; capped at 3 squads).
* `honest_threat_briefing(assessment)` — the phase-1
  briefing-drift fix text: names only hold paused / watch / log.

## Wiring point 1 — planner threat decisions (do first)

`src/dfagent_harness/planner.py`, the threat section (~lines
315-337, the `dist <= THREAT_CRITICAL_TILES` / `THREAT_NEAR_TILES`
branches). After `_summary` builds the snapshot, call
`military.assess_threat(state)` once per tick and
`military.select_response(assessment)`; map the proposal onto
decisions the way the loop detector and postcondition verifier
were wired:

* `hold_paused` → the existing Decision(1, "threat", "hold the
  fort…", "pause", {"paused": True}, goal_key="threat:hold").
* `watch` → the existing Decision(2, "threat", "watch hostile…",
  "log", {"message": "hostile near, watching"},
  goal_key="threat:watch").
* `seal_and_wait` / `muster_at_choke` → a Decision whose action is
  a journal/log entry carrying the proposal (reason, steps,
  refusals, alert) for the model to decide on. There is no
  harness action that seals or musters yet, so the planner must
  NOT invent one: the decision is "propose, model decides".
* `stand_down` → log the alert lift; `none` → no decision.

Until the readiness observation lands, `readiness=None`, so the
only responses the planner can ever emit are hold_paused, watch,
and none. That is the honest behaviour, and it is exactly what
the planner does today — the wiring changes nothing observable
until phase 2 lands, which is the point.

## Wiring point 2 — briefing drift (do with point 1)

`src/dfagent_harness/briefings.py`, the "hostile" and "invasion"
entries (~lines 75-100). Replace their "options" with the text
from `military.honest_threat_briefing(assessment)` — or, simpler
and safer, replace the two entries' options with the static
honest text: hostile → "Watch the hostile and keep work away
from it. There is no military to muster yet."; invasion →
"Hold the game paused and keep dwarves inside. There is no
military to muster and no entrance seal yet, so do not send
anyone out." The "what"/"matters"/"cost" fields stay as written.
This is MILITARY.md phase 1; verification is the offline test
(`TestSnapshotAndBriefing.test_honest_briefing_promises_nothing`)
plus a live attention-output check that no briefing promises an
action that does not exist.

## Wiring point 3 — snapshot section (do with point 1)

`src/dfagent_harness/assembler.py`, alongside the Buildings /
Units sections. Add a Military section built by
`military.military_snapshot_lines(state)` (readiness None until
phase 2). Follow the Buildings section's diff pattern: when
nothing in the section changed since the last tick, print the
short form ("military: unchanged"). The section is capped by
construction (3 squads, 1 threat clause, 1 exception line) and
must not grow with population, hostile count, or stockpile size.

## Wiring point 4 — GET /v1/military (phase 2, live work)

`src/dfagent_harness/server/` — a new route returning the full
detail from the fresh collect: per squad (id, name, members,
uniform, schedule, alert, orders), per member (equipment,
wounds, training skill, state), barracks furniture, burrows,
threats, invasion history. The read probes themselves are live
work for the coordinator (MILITARY.md §12 phase 2): squads from
`df.global.world.squads.all` and `df.global.ui.squads.list`,
burrows from `df.global.ui.burrows`, alerts from
`df.global.ui.alerts`, equipment per squad member. Verify live
on a fort with a hand-made squad and burrow; the read must match
what the UI shows. Once the route exists, pass its output as
`readiness` into `assess_threat` — that is when muster/seal
responses become possible.

## Explicitly NOT wired by this track (live investigations)

* `set_alert` / `station_order` writes — phase 5/8/9. No
  precedent exists for inserting an order into `squad.orders`
  or creating an alert entry (MILITARY.md §13). Do not wire
  them as actions until the live investigation proves the write
  path on the scratch fort.
* Squad creation and uniform assignment — phases 5/6. No
  `df.squad:new()` API exists; direct struct construction is
  inferred and unproven. The coordinator's live investigation
  decides whether `rank_recruits` / `check_uniform` output can
  become a real squad.
* Burrow creation — phase 4 (§6.3 five-step investigation).
  Until it lands, the shelter-burrow step in the response is
  "if one exists", never a promise.
* `task:military_response` — phase 9, the composed §7 sequence.
  It depends on phases 2-8 landing first.
* Trap creation and lever linking — phase 11 and §9. The
  `sealable` readiness field stays unknown until the
  drawbridge/lever read exists.

## Live proof still owed (coordinator, after merge)

1. A hostile on the live fort: the assessment names it, the
   tier matches the planner's, and the response is hold_paused
   (no squads exist yet) — the same behaviour as today, now
   with the numbers named.
2. The briefing drift: live attention output for a hostile
   carries no promised action that does not exist.
3. The snapshot section: live snapshot shows the Military
   lines in the §15.1 shape on a quiet fort (two lines) and
   with a hostile in range.
4. The full invasion response (a live ambush run end to end)
   is phase 9 and is NOT owed by this track.

## Assumptions this track made (documented choices)

* The winnable rule (equipped soldiers >= hostile count, no
  megabeast/werebeast/vampire/flier/building-destroyer) is the
  track's choice, not a doc rule: the doc only says "never
  issue a kill order it has not assessed as winnable". It is
  deliberately crude and conservative.
* Threat kinds are best-effort labels from the race id plus the
  count plus the siege flag. A race the module does not
  recognise is "unknown", never guessed. A lone troll is
  "unknown" with the building_destroyer flag, not a kind.
* "Civilians outside" is not computed (the entrance position
  is not in the observe state); the assessment reports citizens
  inside the near tier of a hostile instead.
* The married-female ranged note needs the caller to pass the
  spouse set from the relations data; without it the note is
  skipped, never assumed. "Carries babies" is not in the
  observe citizen dict and is not checked.
* Skill ratings use `rating_num` when present, else the
  `df.skill_rating` word map (Dabbling 0 .. Legendary 15,
  Legendary+N).

## Addendum — the seal, wired by track/military-invasion-response (2026-12-04)

Wiring point 1's "no harness action seals" is no longer true:
`lock_door` landed with the typed-ids-macros track
(`act_door_lock.lua`, `actions.lock_door`, catalog, postcondition,
typed ids), and this track built the stand-down half
(`unlock_door`: `act_door_unlock.lua`, `actions.unlock_door`,
catalog, postcondition, typed ids, decision_llm rows) plus the
planner wiring:

* `military.readiness_from_state(state)` derives the seal half
  of readiness from the buildings collect (a Door with
  `forbidden` False is a door the seal can lock); squads, forge,
  traps, and stocks still need the phase-2 observation and stay
  unknown. `military.doors_in_state` / `unlocked_doors` /
  `locked_doors` are the door reads (malformed entries skipped,
  unreadable section reads as no plannable doors, never a raise).
* The daemon derives that readiness once per tick (best-effort,
  None on failure) and threads it `tick()` ->
  `_decide_tick()` -> `decide()`; the snapshot's Military section
  derives the same value, so the two agree on whether a seal is
  possible. The snapshot no longer prints "No armor, no weapons
  stockpiled" when every stock field is unknown (that was
  unknown-as-zero; the seal-only readiness would have printed it
  on every tick).
* `decide()`'s threat block: `seal_and_wait` emits one P1
  `lock_door` Decision per unlocked door (goal_key
  `threat:seal:bldg_<id>`, per-door backoff); with no plannable
  door it falls back to the logged proposal. When the map is
  clear of hostiles, `decide()` emits one P3 `unlock_door` per
  door the seal itself locked that still reads locked (goal_key
  `threat:unseal:bldg_<id>`). The Planner tracks the sealed set
  from lock/unlock outcomes in `_finish_action` (goal-key
  prefix is the ownership check — a lock the model issued is
  never claimed), prunes it against the tick-start state, and
  forgets it on restart (a restart never silently unseals).
* Briefings fixed to the new truth (invasion, new_arrival,
  cavern_creature options + `honest_threat_briefing`): the seal
  is named as real, "muster the military" is still never
  promised.
* `CATALOG_MAX_CHARS` re-measured 32000 -> 34000: the compact
  catalog is 32,658 chars at 26 actions (live catalog 29,806).

Live proof (scratch fort, 2026-12-04): clean base
region2-00125-04-01, door bldg_8 built by the harness
(make_door at Carpenters #7, then build_furniture Door at the
verified site (95,105,175)). Fixture-driven threat through the
real decide path (one fabricated goblin 2 tiles from a citizen,
game untouched): the threat tick journalled
`threat:seal:bldg_8` lock_door executed ok, and a fresh collect
read door #8 forbidden=True; the clear tick journalled
`threat:unseal:bldg_8` unlock_door executed ok, and a fresh
collect read forbidden=False. Proof script:
`scratch/military-invasion/proof_seal.py`, journal
`scratch/military-invasion/proof/journal.db`.

Still open after this track (follow-ups, not built here):
muster_at_choke (needs squads — phases 5/6), alerts and
burrows (phases 4/8), GET /v1/military (phase 2), the composed
`task:military_response` and after-action record (phase 9),
trap integration (phase 11), hatch sealing (lock_door refuses
non-Doors), and a real hostile on the map (the proof above is
fixture-driven; the scratch daemon keeps watching).

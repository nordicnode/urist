# rr3-5-remainder3 — proof

Branch `track/rr3-5-remainder3` off `origin/main`
(`90ad2d5`). VM only; live fort untouched (all game work
on scratch display :198 / DF RPC 5098 / HTTP 8898, own
DF copy under `scratch/rr3-5-remainder3/df` in the main
checkout, save `brew-warn-base` copied pristine from
rr4-7's scratch — the remainder2 copy had been played to
1 Berserk citizen and was discarded). Stack file:
`~/workspace/df-agent-harness/scratch/rr3-5-remainder3/stack.json`.

## Scope

Animal routes 2b3, fertilizer 2b3b, fishing 2b4, kitchen
exclusions 2b1, strange mood 2f, justice 2g — the next
RR3-5 remainder slice. These lived in decide() only: on
model ticks they waited for the escalation ladder (one
candidate after ignored ticks) or the model.

RR3-5 remainder after this track (honest, still OPEN):
production/clothing/beds/industries, expansion digging
+ farm scaling, trade depot.

## Fix

- Extracted decide() blocks 2b3/2b3b/2b4/2b1/2f/2g
  verbatim into shared `_animal_route_decisions`,
  `_fertilizer_route_decisions`,
  `_fishing_route_decisions`,
  `_kitchen_exclusion_decisions`, `_mood_decisions`,
  `_justice_decisions`. Scripted extraction;
  transformations limited to `decisions.append` ->
  `out.append`, claimed-list reads -> the claimed param,
  section gates / eat-drink levels recomputed from the
  summary. decide() calls them whole at the same
  positions — full-output parity vs origin/main verified
  by script over 7 staged states (healthy, kitchen
  K1/K2, animal+fishing, fertilizer, mood, justice):
  identical rows including reasons.
- Net runs animal/fertilizer/fishing/kitchen in
  decide() order after the level chains, before trend;
  mood/justice after trend/death/distress/hospital, at
  decide() priorities. `animals`/`fishing` threaded
  from `_decide_tick` (what decide() already got).
- Held logs (animal/fishing `:held`) stay rule-tick
  only (well precedent). Mood material and justice
  downgrade/mandate/no-sheriff/jail-gap logs journal on
  model ticks (distress precedent — filtering them
  would leave justice log-only families out entirely).
  K4 gather respects `_gather_gate_open`. Blocked keys
  skip; model copies suppress via
  `_model_suppresses_survival` plus same-route-step
  suppression (queue job, manager order, kitchen
  exclusion plant+type, assign unit, fertilize plot,
  furniture/workshop kind, zone type); each family
  isolated in its own try/except; malformed
  animals/fishing/mood/justice inputs degrade to
  silence inside the modules/helpers.

## Live scratch proof (model mode, empty model actions)

Scratch copy of brew-warn-base (Zokunthob, 17 citizens,
tick 373492; drink 17, eat_now 3 at census, 13 animals,
no Masons/Fishery, justice inactive). Daemon
`decider="external"`, advance 600; driver posted
`actions=[]` every poll. Every row below is
`rule`/`safety_net`; zero model actions. DF v0.47.05 /
DFHack 0.47.05-r8 probe OK.

Disclosed staging (scratch only, Lua): potash bar stack
x3 and 1 raw fish (FISH_RAW, perch creature material)
created via `createItem`; `ui.justice_active=true` set
and a Chain building placed via `constructBuilding`
(stage 0 — it never finished construction, so the
justice leg executed as the jail-gap log, not
designate_jail; the designate row itself journaled
deferred id 2 tick 373495 while the chain read
undesignated, then the log form once it read unbuilt);
fey mood forced via DFHack `strangemood -force -type
fey -skill mason` (Kol Nilkûbuk #10165); 3 granite
boulders created after the first two ticks (stone 0 had
the prerequisite chain substitute a dig for the mood
build, ids 1/17 failed — disclosed); 10u plump helmet
stack created (brewable stock was 0, kitchen rule had
nothing to protect; the executed kitchen row is the
K-seed seed-reserve ban, not K1/K2).

Run (journal ids, all safety_net, ok=1):
- animal 2b3: id 6, tick 373495, `food:training-zone`
  create_zone executed; id 25, tick 374513,
  `labor:ANIMALTRAIN:10122` labor_toggle executed;
  id 53, tick 379883, `food:train-war:10130`
  assign_training executed.
- fertilizer 2b3b: id 37, tick 376201,
  `food:fertilize:17` set_fertilize executed (plot #17,
  3 staged potash bars).
- fishing 2b4: id 47, tick 376832, `food:fishery`
  build_workshop executed (1 staged raw fish, no
  fishery).
- justice 2g: id 38, tick 376832, `justice:jail` log
  logged ("jail short 2 designated cell(s)… Metal-cage
  route held: no forge built").
- mood 2f: id 48, tick 379883, `mood:workshop`
  build_workshop executed (Masons for Kol Nilkûbuk).
- kitchen 2b1: id 52, tick 379883,
  `kitchen:seed-reserve:MUSHROOM_HELMET_PLUMP`
  set_kitchen_exclusion executed (seeds 11 <= reserve
  14, 10u staged plant).

Honest limits: justice designate_jail and kitchen
K1/K2/K3/K4 branches pinned offline, not executed live
(chain construction never completed; brewable stock
was 0 until staged, and the seed-reserve row is what
that state produced); planner ticks ran minutes apart
under CPU contention (other tracks' scratch DFs), so
deferred rows aged across ticks before executing —
that aging is the budget working as designed, and each
family still executed inside the run.

## Tests

`tests/test_safety_net_remainder3.py`: 20 tests, live
observe dump fixture with live-grounded animal/fishing
payloads. Covers animal routes + held-log filter +
blocked/model suppression + malformed silence,
fertilizer + model suppression, fishery + malformed
silence, kitchen K1/K3 + model suppression + healthy
silence, mood build/material log/blocked, justice
designate/log/mandate/no-sheriff/quiet/malformed,
decide/net row parity. Existing animal/fishing/
kitchen/mood/justice/remainder/remainder2/drink suites
438 passed. Full offline suite (exact AGENTS
invocation): **9463 passed, 2 skipped, 13 deselected, 1989 subtests** (543s under contention). Ruff clean.

## Teardown

Scratch stack recorded (`stack.json` in
`scratch/rr3-5-remainder3/`): daemon 104602, DF 103630,
Xvfb 103611, display :198, HTTP 8898, RPC 5098.
`teardown_scratch.py teardown` + `check` rc=0: stack
DOWN, all PIDs gone, ports 5098/8898 free (daemon
SIGTERM graceful, DF SIGKILLed, Xvfb SIGTERM). Live
stack untouched.

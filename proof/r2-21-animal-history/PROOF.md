# R2-21 per-animal history + work-animal/restraint assignment — proof

Branch `track/r2-21-animal-history`, 2026-12-14. Scratch
stacks :190 / DF RPC 5090 / daemon 8890, save `r2212-zok`
(Zokunthob). Probe: `probe.py` (legs setup/proof/hist/hist2);
raw logs + JSON in `scratch/r2-21-animal-history/` (main
checkout). A VM restart mid-track killed the first stack
(verified DOWN, rc=0); hist2 re-ran on a fresh reload +
fresh state dir. Exploration staging (manual Lua writes to
find the mechanisms) is disclosed below; every shipped
claim was then re-proved through harness actions/routes
after a fresh reload.

## Root-cause find: owner slot direction

An animal's OWN `relationship_ids.Pet` slot holds the
owner unit id (-1 = none). Live: adopted cat 10206
Pet=10205; owner dwarf 10205's Pet slot = -1; cat histfig
carries `histfig_hf_link_pet_ownerst` target_hf=74651,
strength 100. The harness reverse-scanned
(`other.relationship_ids.Pet == animal.id`) in
probe_animals/probe_unit/act_animal, so every owner read
nil: pets were slaughter/cage candidates and pet refusals
never fired (remainder2 caged pet cat 10206). Fixed in all
three Lua helpers; probe before fix: cat 10206 owner=None,
after: owner=10205, all others null.

Follow-up not in scope: `json.lua` dfh_relations still
reads the citizen Pet slot (always -1), so no pet relation
renders in unit detail. Diary pet-death owner naming not
wired.

## Mechanisms (exploration, then harness proof)

- Restraint: built Chain has no `assigned_units` (reading
  it errors); fields `assigned`/`chained` unit pointers,
  `chain_flags`, `is_room`, `construction_stage` (1 =
  built). Setting `assigned` -> HAUL_ANIMALS dwarf leads
  the animal in -> game sets `chained`,
  `flags1.chained=true`, BUILDING_CHAIN ref (type 34).
  Pasture must be cleared first: a pastured dog chained
  once was led back to pasture and released.
- Unassign clears ONLY `assigned`. Clearing both pointers
  orphans the animal (flags1.chained stuck, no release
  job — hit live in the proof leg, released only after
  the chained pointer was restored by hand). With
  assigned nil + chained set, a dwarf releases it.
  Re-proved clean after the fix (release + rechain, no
  manual writes).
- Work animal: animal Pet slot = owner id + pasture
  cleared -> `following` = owner, dog tracks owner
  (exploration). Pet slot alone creates no histfig link,
  so the action adds `histfig_hf_link_pet_ownerst`
  (strength 100, adopted-cat shape) when both histfigs
  exist. War dog `following` = trainer even unassigned,
  so the Pet slot is the proof, not following.
  Irreversible, no unassign op (matches game); planner
  never proposes it.

## Live legs (harness actions, fresh reload)

Setup: staged dogs 10294 (war) / 10295 (hunting) via
create-unit, pastured zone #6, ANIMALTRAIN on citizen
10122, trained TRAINED_WAR/TRAINED_HUNTER; Chain #22
built [100,96,55], Chain #23 [99,96,55] designated jail;
Cage #24 built [100,98,55].

Refusals live: slaughter/cage/restraint on pet cat 10206
("owned by unit 10205"); restraint on jail #23;
work-animal on untrained dog 10130 (STANDARD) and on
non-citizen owner 10206; restraint occupied (#22 holds
10294); work reassign/cage/slaughter on work dog 10295.

Planner guard rule emitted exactly one decision: post dog
10294 on restraint #22 (goal `food:guard:10294`, P3);
executed, chained within ~12 s. Unassign -> released
(after the pointer fix, clean re-prove) -> reassign ->
rechained. Work dog 10295 assigned to citizen 10122:
read-back owner=10122, pasture null, loose at [96,72,55].
Summary: restrained/chained [10294], work_animals
[10295], pets [10206], trained_unassigned [].

History leg 1: daemon resumed, first daily sample tick
424236499; second sample next day; work/guard dogs 2
samples each (events first_seen only — assignments
predated sampling, stated honestly). GET /v1/animals
restraints [#22 assigned/chained 10294 jail false, #23
jail true], summary work_animals [10295];
GET /v1/catalog/assign_work_animal 200.

History leg 2 (fresh reload/state): war dog 10297
sampled tick 424240356 (pasture 6, restraint null), then
assign_restraint #25, second sample tick 424311201:
events first_seen + pasture 6 -> none + restraint
none -> 25. Chain #25 (boxed in by #22/#23/#24) never
drew a haul job in ~60k ticks, so chained=false in
sample 2 — recorded, not hidden; the chained mechanism
is proved on #22 above. Guard-post placement should
prefer reachable tiles; planner currently takes the
first empty restraint.

## Catalog budget

3 new actions. Measured 2026-12-14: full catalog 51,734
chars, live 50,916, nothing omitted. Cap raised
51,000 -> 51,800 with RR4-7 re-derivation in
decision_llm: 51,800 chars = 17,267 accountant tokens <
18,000 budget (60% of 30,000 snapshot target). Live pin
<51,000 unchanged.

## Tests

- tests/test_animals.py + test_animal_planner.py: 60
  passed (incl. malformed restraint rows refused,
  owned/chained excluded from slaughter candidates,
  history_events diff, Store roundtrip/timeline, history
  route on a real Store, guard-post planner rule,
  never-work-animal).
- test_decision_llm catalog: 17 passed.
- Full offline suite (exact AGENTS invocation, after
  rebase onto 4b59fb9): 9321 passed, 2 skipped, 13
  deselected. First run caught 4 audit registrations
  (catalog example/about, outcome non-route allowlist,
  postcondition kwargs table, typed-ids owner_id rule) —
  fixed root-cause, re-run green. Ruff clean.

## Teardown

First stack killed by VM restart, `teardown_scratch.py
check` rc=0 DOWN. Second stack (daemon 6015, DF 2266,
Xvfb 2241) torn down via recorded stack.json: daemon
SIGTERM graceful, DF SIGKILLed, Xvfb SIGTERM, "stack
DOWN (all pids gone, ports free)", check rc=0, ports
5090/8890 free, :190 socket gone.

## Remainder (R2-21 stays OPEN)

Milk-completion (yield-stack + UNVERIFIED audit landed
in track/r2-21-yield-unverified). Follow-ups: json.lua
pet relation direction, diary pet-death owner naming,
guard-post restraint reachability preference.

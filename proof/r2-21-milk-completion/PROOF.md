# R2-21 milk-completion + guard reachability + pet direction

Branch `track/r2-21-milk-completion` off main `fecef08`.
Probe: `proof/r2-21-milk-completion/probe.py` (legs
relations / cheese / guard). Scratch stack record:
`~/workspace/df-agent-harness/scratch/r2-21-milk-completion/stack.json`
— display `:191`, DF RPC 5091, HTTP 8891 (no daemon).
Save `r2212-zok` (Zokunthob 1052-05-09, 24 citizens,
food 394, yaks 10133/10134 milk-ready, cat 10206 owned by
10205, work dog 10295 owned by 10122, war dogs 10294
chained #22 / 10297 assigned #25 unchained, no farmer's
workshop, 3 empty buckets). Exploration on the same stack
(disclosed) established the mechanisms; shipped claims
re-proved through harness actions/planner after fresh
reloads. A runtime restart killed the first final stack
mid-guard-leg (cheese leg already complete in that run);
the guard leg re-ran on a rebuilt stack, rc=0.

## Milk-completion (cheese; no butter in 0.47.05)

Direct MakeCheese job DISPROVED: bare jobs 3650/3688/3726
vanished within seconds, milk untouched in its barrel —
the exploration conversion was the manager order
dispatching. Shipped route is the manager order (the
MakePotashFromLye precedent): planner orders MakeCheese
whenever milk is known in stock, at any food level
(P3; P1 critical), MAKE_CHEESE labor enabled beside it,
pending order/job gates, shop build at critical. No
queue_job spec (it would be a trap). No butter job_type
exists in the 0.47.05 runtime fixture — cheese is the
milk conversion.

Live (fresh reload, probe cheese leg): farmer's workshop
#26 built via harness; milk decisions (eat_crit staged by
argument — food 394 live, disclosed; herd/shop/jobs real)
`[labor:MILK:10122, food:milk, ...]` executed, milk
0 -> 2, buckets 3 -> 1. Cheese decisions at NORMAL food
level exactly `[labor:MAKE_CHEESE:10122, food:cheese]`,
executed: manager order #1 MakeCheese x1; milk 2 -> 0,
cheese_units 0 -> 2, buckets back to 3. stocks.lua
carries the new cheese_units headline. One order
converts the whole container (both buckets' milk, hauled
to one barrel).

## Pet relation direction (json.lua, general)

relationship_ids slots hold UNIT ids, not histfig ids
(spouses 10122<->10124 in each other's Spouse slot). The
old reader treated the value as a histfig id: spouse slot
10124 rendered "Avuz" (histfig 10124), work dog 10295
rendered a bogus pet "Estrur Bosasnazog" (histfig 10122),
and owners rendered no pet at all. Fixed dfh_relations:
slots resolve as units; an animal's Pet slot renders
pet_owner; a citizen's pets reverse-scan from animals'
Pet slots; unnamed pets render their race; slot/link
duplicates dedupe; a vanished slot unit drops rather
than naming a stranger. probe_unit now returns relations
for animals too (cat relations were null). dwarves.py:
pet is multi-valued, removed from single-valued family
(a strength-carrying pet/pet_owner is genuine).

Live (probe relations leg): 10205 Sigun Osoderush ->
pet Stukos Uzolluslem 10206; 10206 -> pet_owner Sigun
10205; 10122 Kubuk Ildomdumat -> spouse Uvash Berkat
10124 + pet DOG 10295; 10295 -> pet_owner Kubuk 10122,
no bogus pet entry. Assertions passed.

## Guard-post reachable restraint

Chain #25 [99,97,55] never drew a haul job (~60k ticks
in animal-history; again this track, 17 idle HAUL_ANIMALS
holders), yet canWalkBetween reads true on every
neighbour. Swap test: same dog 10297 chained on #22 in
~20 s — the tile, not the dog. #25's only non-building
floor neighbour is [99,98] (wagon/chain/cage/boulder
elsewhere); #22 has four. probe_animals now reads
reachable = at least two neighbours that are
floor-shaped, carry no building, and walk to a citizen
(nil = unknown, old collect/no anchor). Planner and
animals summary skip known-unreachable posts and prefer
known-reachable.

Live (probe guard leg, rebuilt stack): restraints
#22 reachable true, #23 jail true, #25 reachable false.
Both dogs unassigned/released; planner guard decision
posted dog 10294 on restraint #22 (never #25); executed,
chained read back (restraint 22, pos [101,96,55]).

## Tests

- `tests/test_r221_milk_completion.py`: 21 tests,
  live-grounded fixtures (farmers #26, yaks, cat/dog
  owners, restraints #22/#25, lite citizens): cheese
  planner gates (holder/pending order/suspended/no-milk/
  malformed/no-herd/critical build), no direct job spec,
  outcome/suspended/survival registration, guard
  reachability (unreachable-only silence, preference,
  unknown eligible, malformed refused, summary
  exclusion), pet relations kept/ghost spouse dropped.
- Full offline suite (exact AGENTS invocation): 9342
  passed, 2 skipped, 13 deselected (first run 9341 + 1
  failure: json.lua prelude gained a world.units walk,
  breaking the no-world-walk probe pin — fixed root-cause
  by moving the pet reverse-scan to the callers, relations
  re-proved live, suite re-run green). Ruff `src tests/test_r221_milk_completion.py
  proof/r2-21-milk-completion/probe.py`: clean.

## Remainder (honest)

R2-21: milk-completion was the last named remainder —
closable on coordinator gate if suite/proof pass.
Diary pet-death owner naming still not wired (the
pet_owner relation now exists to wire it from).
Reachable threshold (>=2 stand tiles) is grounded in
the #22/#25 pair, not a proven game constant; a post
with exactly one stand tile that would work is skipped
(safe side: guidance still names trained animals).

## Teardown

Scratch :191/5091 torn down via teardown_scratch.py
teardown rc=0, check rc=0, ports 5091/8891 free, display
:191 socket gone — three stacks in sequence (DF
43298/Xvfb 34907 killed by the runtime restart, verified
down; guard stack DF 2086/Xvfb 2003 torn down rc=0;
relations re-proof stack DF 6057/Xvfb 5994 torn down
rc=0).

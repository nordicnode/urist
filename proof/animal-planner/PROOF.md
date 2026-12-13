# Animal planner wiring — live proof (2026-12-12)

Branch `track/animal-planner` off main `85a4783`. Scratch
`:118` / RPC 5018 / HTTP 8803, copy of the live Zokunthob save
`gen2-region6-01050-0-01051-11-19` as `animal-zok-20261212`
(1051-11-19, tick 358629, citizens 26, edible 0, drink 57,
seeds 223). Live fort read-only, never touched. Stack recorded
in `scratch/animal-planner/stack.json` (daemon 26496, DF 25968,
Xvfb 25200); daemon was stopped mid-proof for clean collects
and the DF/Xvfb teardown below covers the rest.

## What landed

- `animal_planner.py` (planner rule 2b3): pasture starving
  grazers (assign with wiki capacity room, else create a
  pen_pasture zone on the daemon's verified grass site, else
  assign into an undersized existing pasture, else held log),
  milk-ready animals at food warn/critical (queue milk_creature
  at a built farmer's workshop; build the shop P2 when critical
  and none exists), slaughter surplus non-pets at food critical
  only (mark top candidate, build butcher's shop P2, queue
  slaughter_animal beside a built shop). Breeding core kept by
  `animals.slaughter_candidates` (2 non-pregnant females + 1
  adult male per race, pregnant females and pets never).
- `probe_grass_site.lua` + daemon derivation: all-grass,
  shrub/unit/building-free rect, reachable centre; size
  fallbacks 8x8 r25 → 6x6 r35 → 5x5/4x4/3x3 r45.
- Underground farm staple: biome-dead surface plot (farm_plan
  `biome_biomes`) or food/drink critical makes the underground
  plot P2 (was P5 expansion), seeds≥1, no still requirement;
  daemon site search covers dug building levels below surface
  with `subtype="subterranean"` and soil-first ranking; no
  site = held log naming the dug-room/mud requirement.
- Snapshot Animals section (assembler, previous-tick herd),
  MILK/BUTCHER labor wants, survival-escalation candidates and
  model families for the new goal keys (held logs excluded).

## Live legs (probe.py, three rounds on the real state)

Herd read back: 14 tame (yak 7 — 2 pregnant milk-ready
females, 1 adult male, 4 juveniles; sheep 1 male; goose 1;
chicken 1; dogs 2; cats 2), 0 pastures, 8 grazers unpastured,
3 milk-ready (10133/10134/10237), slaughter candidates []
(correct: no surplus adult — the slaughter route rightly
stayed silent on Zokunthob; it is pinned offline).

1. `GET /v1/animals` 200 with the summary + guidance above.
2. Round 1 `decide()` on real collect (sequential sections;
   parallel collect starves under 4-DF CPU contention —
   units/stocks timed out, each alone answers): P2
   `food:farmers` build_workshop, P2
   `expansion:farm-underground` build_farm_plot at the derived
   dug-level site (92,92,54; soil 9/9, dark), P2
   `food:pasture:held` (no grass site at 8x8/6x6/5x5).
   Executed: farmer's workshop #10 built (stage 3), underground
   farm plot #11 built 3x3 at z54.
3. Round 2: grass probe 4x4 r45 found (62,109,54); P1
   `food:milk` queue_job milk_creature x2 at #10 (first attempt
   ok=False, read-back stocks timeout under contention —
   honest refusal, re-queued next round), P2
   `food:pasture-zone` create_zone → pen_pasture zone #12
   created 4x4.
4. Round 3: P1 `food:milk` queued (jobs 3170, 3171), P2
   `food:pasture:10133` assign_pasture into the undersized
   zone #12 (16 tiles vs 44 needed — partial grazing beats
   starving loose; over-capacity guidance fired in the
   snapshot section). Herd after: pasture_count 1, grazers
   unpastured 8→7.
5. Snapshot Animals section rendered from the real herd
   (count/by-race head, pasture/milk/shear guidance,
   over-capacity line after assignment).

Not live-proved here: milk job completion/milk item (queued,
90 s unpause under contention was not enough for a worker +
bucket round trip; r2-21 proved the job itself), slaughter
execution (no surplus candidate on this fort; r2-21 proved
mark+slaughter), crop planting on plot #11 (daemon farm_plan
derivation covers it; probe passed only the plot-#5
biome-dead entry), daemon-loop tick leg (loop paused;
decide()/assemble()/route legs are the same code paths).

## Tests

- `tests/test_animal_planner.py` 19 tests (candidates, pasture
  choice/partial assign, milk/butcher builds, mark/queue,
  warn-vs-critical, held logs, underground P2/held/peacetime
  P5, snapshot section, escalation keys/families, malformed
  payloads).
- Focused: animal+planner+assembler+survival+farm_plan 1047
  passed; daemon+farming 486 passed.
- Full offline suite (exact AGENTS.md invocation): 8604
  passed, 2 skipped, 8 failed — all 8 the known worktree-only
  `test_install_supervisor` artifact (pass in main checkout).
- Ruff: clean on src/ + new test + probe.

## Teardown

`teardown_scratch.py teardown --stack stack.json` rc 0:
daemon 26496 already gone (stopped mid-proof), DF 25968
SIGKILLed after cwd check, Xvfb 25200 SIGTERM exited, stack
DOWN. `check` rc 0, ports 5018/8803 free, no :118 socket.
Live fort untouched: DF 8197 still listening on 5000, daemon
on 8766.

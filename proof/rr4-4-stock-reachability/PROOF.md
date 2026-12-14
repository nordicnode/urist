# rr4-4-stock-reachability — RR4-4 proof

Track: general stock reachability. Thread-reachability
(810e5f6, RR3-1) wired reachable stock for textiles only;
wood/stone/gems/corpses/garments stayed headline-counted —
phantom-stock decisions (HANDOVER limit + gap register
RR3-1 remainder). Branch `track/rr4-4-stock-reachability`
off origin/main `5a19fa9`. VM only; live fort untouched.
Scratch stack :184 / DF RPC 5084 / recorded HTTP 8814 (no
daemon; proof drives collect/probe/decide-inputs/act
directly), own DF copy under
`scratch/rr4-4-stock-reachability/df` in the main checkout,
save `brew-warn-base`. Stack file:
`~/workspace/df-agent-harness/scratch/rr4-4-stock-reachability/stack.json`.
Log: `~/workspace/df-agent-harness/scratch/rr4-4-stock-reachability/live-proof.log`.

## Audit (every headline consumer of the five kinds)

| Consumer | Before | Verdict |
|---|---|---|
| probe | THREAD+CLOTH only; contained items pos -30000 read stranded | **generalised per-type**: wood, stone (=BOULDER+ROUGH+BLOCKS), blocks/boulder/rough-gem subsets, loose corpses, loose garments by slot; spot resolved through container/holder |
| planner summary wood/stone/blocks/corpse | headline (felling/digging suppressed by cavern stock; coffins ordered for stranded corpses) | reachable; total+unreachable ride alongside, supply reasons name stranded |
| planner seal-wall material gate | headline | reachable |
| materials preconditions / affordances | headline via stock_count | reachable (stock_count routes every REACH_KEYS key) |
| suspended-job diagnosis | headline wood/stone rows | reachable rows |
| clothing garments on hand | headline minus worn (cavern shirt = on hand) | reachable loose per slot; stranded named in Clothing line |
| burial need/snapshot/attention | loose corpse headline | reachable corpses; stranded named, slab route pointed to |
| industries chains/ledgers | wood/blocks headline; gems by_material; ore by_material | wood/blocks reachable; gems = reachable rough; ore capped at reachable boulders; wood ledger reachable |
| moods WOOD/BOULDER/ROUGH/BLOCKS | headline / stone aggregate upper bound | own reachable subset; pre-probe fallback stone aggregate noted |
| trading depot/survival/routes | headline | reachable via _stock_count |
| traps stone, diagnose wood, prerequisite stone | headline / stock_count | reachable |
| daemon chop-box derivation | headline wood | reachable (agrees with planner) |
| daemon probe cache | key thread+cloth only; zero-shortcut textiles | key every probed headline + garment totals; all-zero shortcut per kind; failure marks every kind unknown |
| snapshot/observe gloss | bare wood/stone; gems/corpses/garments invisible | `(N reachable, M unreachable)` + stranded line for gems/corpses/garments |
| assembler trends days-left | headline current | reachable current (sampling stays headline history) |
| postcondition deltas, diary/season/journal history, trend sampling | headline | kept: delta/history semantics correct |
| by_material rows | usable, no reach split | kept as rows; aggregate consumers capped at reachable totals (per-material reach not probed — named limit) |
| other stock (drink/food/bars/leather/...) | headline | unchanged, out of RR4-4 scope — same phantom shape in principle, no cavern census for them; named limit |

## Fix

- `probe_thread_reach.lua` (name kept): one IN_PLAY pass,
  stocks usable population per kind, per-kind/per-slot
  z-level sampling (4 spread samples, any-reachable level),
  container/holder spot resolution. Totals agree with
  headlines by construction; garments are loose totals
  (headline includes worn, named as such).
- `thread_reach.py`: REACH_KEYS for thread/cloth/wood/
  stone/blocks/boulder/rough_gem/corpse, generalised
  apply/measure (malformed kind degrades alone),
  synthesised boulder/rough_gem headlines from probe
  totals, garments per-slot tables, mark_unknown,
  unreachable_stock.
- Consumers above read reachable stock when known;
  unknown reach keeps headline behaviour everywhere
  (transient — probe runs every planner tick).

## Live scratch proof

Save brew-warn-base tick 373492 (thread 1164 cavern webs,
wood 40 headline / 38 reachable / 2 stranded at z57, stone
0, loose garments 7 all reachable). Staging disclosed Lua:
createItem 5 pecan wood / 5 limestone boulders / 3 white
jade rough / 4 limestone blocks / 3 llama-hair pants on a
cavern thread tile (22,4,37); kill one citizen
(blood_count=0), teleport its corpse cavern<->fort.
Everything else harness code.

- **A baseline**: probe totals == headlines (wood 40,
  stone 0, corpse 0); planner wood 38 (+2 stranded);
  gloss "wood 40 (38 reachable, 2 unreachable)".
- **B cavern staged**: headlines wood 45 / stone 12 /
  blocks 4 / boulder 5 / gem 3, reachable wood 38, stone/
  blocks/boulder/gem 0. Planner wood 38 (+7), stone 0
  (+12), blocks 0. Materials make_slab shortage have=0.
  Clothing on_hand unchanged, 3 lower garments stranded.
  Industries gems input 0. Mood have ROUGH 0 / BOULDER 0 /
  WOOD capped 38. Gloss names stranded gems+garments.
- **C reachable consumed**: queue_job make_barrel at
  carpenter #3, unpause → barrels 12→13 (tick 375622).
  During the unpause the fort also consumed a second
  reachable log (jobs already queued in the save): wood
  headline 45→43, reachable 38→36, stranded 7 unchanged —
  all consumption from the reachable side. (First check
  asserted exactly -1 and failed on the -2; rechecked as
  C2 with the honest shape, not hidden.)
- **D corpse**: killed Sigun Osoderush (10205); corpse
  10925 at fort → burial need 1. Teleported to cavern →
  corpse headline 1 / reachable 0, burial need 0, snapshot
  "1 corpse(s) stranded out of reach (cannot be hauled to
  a coffin — memorial slab route)". Teleported back →
  need 1 again. Dead citizen's garments joined loose
  reachable stock (on_hand rose), stranded pants still 3.

All checks PASS (legs A/B/C2/D; C exact-delta check failed
as disclosed and was re-proved in honest form).

## Tests

- New `tests/test_stock_reachability.py` (15 tests):
  per-kind reachable/unreachable semantics, malformed
  table, apply synthesis/degradation, mark_unknown,
  materials/planner/burial/industries/moods/trading/
  observe/clothing consumers, Lua population pins.
- Offline suite, exact AGENTS.md invocation: 9213
  passed, 2 skipped, 13 deselected, 1973 subtests
  (rebased on b47d036; pre-rebase run 9208 passed).
- Ruff: `ruff check src/ tests/ scripts/` clean.
- Pre-push self-review: full diff re-read as critic.
  Findings fixed in-tree: mood BOULDER/ROUGH pre-probe
  fallback to stone aggregate (first run read unknown);
  observe stone gloss suffix placement. No new endpoints;
  malformed-input tables in the new test file.

## Teardown

`teardown_scratch.py teardown` on stack.json (DF 58662
SIGKILL cwd/display verified, Xvfb 58642 SIGTERM): "stack
'rr4-4-stock-reachability' is DOWN (all pids gone, ports
free)", `check` rc=0. No daemon was started. Scratch DF
tree remains under `scratch/rr4-4-stock-reachability/` in
the main checkout for the coordinator; remove after merge.

## Known gaps

- Per-material reachability not probed: by_material rows
  (specific ore/wood species) are capped at reachable
  aggregate totals, an upper bound — a specific cavern
  ore can still read available while other boulders are
  reachable. Same shape as the RR3-1 adamantine cap.
- Drink/food/bars/leather/other headlines remain
  reachability-unchecked (no cavern census; probe is
  per-type general if a census appears).
- Per-level sampling overcount/undercount semantics
  unchanged and deliberate (Lua header).

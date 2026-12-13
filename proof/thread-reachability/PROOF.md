# thread-reachability — RR3-1 proof

Track: usable thread/cloth = reachable (pathable from the
fort) or probe-derived; snapshot names unreachable
separately. Branch `track/thread-reachability` off
origin/main `b259ada`. VM only; live fort untouched.
Scratch stack :167 / DF RPC 5063 / recorded HTTP 8853 (no
daemon; proof drives collect/probe/decide/act directly),
own DF copy under `scratch/thread-reachability/df` in the
main checkout, save `brew-warn-base`. Stack file:
`~/workspace/df-agent-harness/scratch/thread-reachability/stack.json`.
Log: `~/workspace/df-agent-harness/scratch/thread-reachability/live-proof.log`.

## Audit (every thread/cloth consumer)

| Consumer | Before | Verdict |
|---|---|---|
| planner weave + loom build + WEAVER want | probe-gated (clothing-weave-reachability) | kept; reach now known pre-loom |
| probe itself | raw `items.all` THREAD, loom-only anchor | **forbidden/trader thread read reachable; no loom = unknown** → usable population, THREAD+CLOTH, fort anchor |
| clothing summary/snapshot | thread reachable named; cloth headline; makeable headline | cloth reachable + unreachable named for both; makeable reachable-based |
| observe Stocks gloss | bare headlines | `(N reachable, M unreachable)` |
| attention empty_cloth_stock | headline zeros only | reachable zeros; stranded named |
| materials precondition (weave/garments) | headline — queue_job approved cavern thread, job cancelled live | `stock_count` reads reachable |
| affordances weave/garments | headline via materials; doc said undecidable | reachable via materials |
| hospital thread/cloth have | headline | reachable |
| mood THREAD/CLOTH demand | headline / raw by_material row | reachable, material row capped |
| trading cloth survival floor | headline | reachable |
| suspended-job diagnosis | headline — weave stuck on cavern thread read queue_wait | textile rows reachable |
| industries adamantine thread | by_material (usable) | capped at reachable |
| planner clothier build / garment text / CLOTHESMAKER want | headline cloth | reachable cloth |
| postcondition weave/garment deltas | headline delta | kept: product proof, delta semantics correct |
| valuation wealth | inventory value | kept: wealth is inventory, not usable stock |
| briefings/diary/scoring | static text / no textile count | kept |

Other cavern stock (wood/stone/gems/corpses/garments):
headlines are usable-population (stocks-forbidden-audit)
but not reachability-checked. No live census shows cavern
contamination for them (thread webs are the demonstrated
case; wood/stone build paths already probe accessible
material via probe_material). The probe mechanism is
per-type general; wiring beyond textiles is left as the
named remainder, not silently dropped.

## Fix

- `probe_thread_reach.lua`: THREAD+CLOTH, stocks population
  (IN_PLAY, usable, not trader/wagon-held), per-type
  levels, cloth_* fields alongside the thread originals.
  Probe total now equals the headline by construction.
- `thread_reach.py`: `anchor_position` (loom → clothier →
  building → citizen), `apply_to_stocks` (one injection for
  daemon tick + snapshot/clothing routes),
  `reachable_stock` (reachable when known, clamped to
  headline, headline fallback when unknown, None when
  unreadable).
- Daemon probes every tick from the anchor (no loom
  needed); cache key adds cloth_units; zero-shortcut only
  when both textiles are zero.
- Consumers above read reachable stock; unknown reach
  keeps headline behaviour everywhere (transient — probe
  runs every planner tick).

## Live scratch proof

Save brew-warn-base (stocks-audit state: thread 1164 all
cavern webs z2–42, cloth 5, loom+clothier standing; an
interrupted first run let webs grow to 1182 by tick
378333 — numbers below are the final run's). Staging
disclosed Lua: createItem 15 pig-tail thread at the loom,
forbid staged thread, createItem 3 cloth on a cavern
thread tile. Everything else harness code.

- **A baseline**: headline thread 1182 cloth 5; probe
  total 1182 reachable 0, cloth 5/5. weaveable 0,
  bottleneck "1182 thread stranded below the fort
  (z=2-42), 0 reachable from the loom". Snapshot: "thread
  1182, 0 reachable, 1182 unreachable". Gloss: "thread
  1182 (0 reachable, 1182 unreachable)". Materials weave
  shortage have=0. No textile decisions. Hospital thread
  have=0 (shortfall). Mood THREAD have=0 satisfied=False.
  Trading cloth need have=5 want=85.
- **B +15 reachable**: headline 1197, reachable 15,
  unreachable 1182, weaveable 5, materials clear,
  decide() proposes "weave cloth at the loom".
- **C live weave**: act queue_job weave_cloth ok, unpause
  → cloth 5→6; reachable thread 15→14 (headline 1199,
  unreachable 1185 as webs grew). Weave consumed reachable
  thread only.
- **D staged forbidden**: headline 1185, reachable 0 —
  forbidden reachable thread is not usable stock;
  materials shortage have=0, no textile decisions.
- **E +3 cavern cloth**: cloth headline 9, reachable 6,
  unreachable 3; snapshot "cloth 9 (6 reachable, 3
  unreachable)"; makeable unchanged at 1.

## Tests

- New `tests/test_thread_reachability.py` (19 tests):
  reachable_stock semantics + malformed table, anchor
  order, clothing unreachable/makeable/bottleneck,
  materials/hospital/mood/trading/attention/observe/
  suspended consumers, Lua population pins. Fixtures are
  the live 1164u shape.
- Offline suite, exact AGENTS.md invocation: 9030 passed,
  2 skipped, 13 deselected, 1963 subtests. First run 9018
  passed + 12 suspended-job failures (my
  stock_count routing read brewable headlines as unknown);
  fixed by routing only textile rows through stock_count,
  rerun green.
- Ruff: `ruff check src/ tests/ scripts/` — all checks
  passed.
- Pre-push self-review: full diff re-read as critic.
  Findings fixed in-tree: suspended-job stock_count scope
  (above); bottleneck all-stranded branch ordering checked
  against existing pins. No new endpoints; malformed-input
  table in the new test file.

## Teardown

`teardown_scratch.py teardown` on stack.json (DF 9940
SIGKILL cwd/display verified, Xvfb 9926 SIGTERM): "stack
'thread-reachability' is DOWN (all pids gone, ports
free)", `check` rc=0. No daemon was started. Scratch DF
tree remains under `scratch/thread-reachability/` in the
main checkout for the coordinator; remove after merge.

## Known gaps

- Reachability wiring is textile-only; other cavern stock
  remains headline-counted (audit table above).
- Per-level sampling overcount/undercount semantics are
  unchanged and deliberate (Lua header): mixed pockets
  count reachable, tree-tile samples read pessimistic.
- A VM restart mid-proof killed the first scratch stack;
  rebuilt and re-proved from the restored save.

# STATE.md — dig-site-loop-paused

Track: `track/dig-site-loop-paused`
Worktree: `/home/mikey/urist-worktrees/dig-site-loop-paused`
Base: origin/main `dc0aec9` (farm-fix-biome `ca19236` + gather-family-cold-cache `dc0aec9`)
Status: **done, awaiting coordinator gate** — branch pushed, proof complete.
Note: origin/main has since moved to `376f445` (affordance-own-labor-gate
merged after this track started). This branch stays on `dc0aec9` as
briefed; the coordinator decides on rebase at merge. No code conflicts
are expected (this track touches one function in `routes_observe.py`
plus one new test file).

## Symptom

The gather track's SELF-REVIEW named it: its AFTER snapshot also
showed `BLOCKED dig: no derived dig site` — the dig-site tick-1 fix
(`61f55a2`) has the same loop-paused limitation the gather family
had. The gather family is derived in the snapshot route when the
loop is paused; the dig site was not, so in driver mode (m1_driver,
loop paused) the snapshot reported dig BLOCKED for lack of a derived
site even when a site exists.

## Diagnosis (three layers, each found live)

1. **The tick-path warm-up never runs while paused.** `_dig_site`
   is warmed only inside `_planner_tick` (`61f55a2`: derive once
   before `_record_snapshot` while the cache is cold). With the loop
   paused, `_planner_tick` returns at once, so `_derive_dig_site`
   never runs and the snapshot renders the fail-closed line.
   `_derive_dig_site` itself is route-safe: it reads only tile
   classes (`digging.column_classes_at` probes, plus
   `derive_room_box` / `_deep_advance`, which are also read-only)
   and sets `self._dig_site`; it designates nothing and journals
   nothing.
2. **The derivation needs the areas cache, which is cold too.**
   `_derive_dig_site` early-returns `None` while
   `daemon.server.spatial_cache` holds no areas, and that cache is
   itself warmed only in the tick path (`_warm_areas` at daemon
   start runs before any fort is loaded, so it finds nothing; the
   tick-time warm never runs while paused). First live AFTER run
   proved it: Areas (0), derivation a no-op — even with the route
   derivation in place. (Contrast the gather derivation, which
   degrades gracefully without areas via a min-citizen-z fallback.)
   Fix: warm the areas first through the daemon's own best-effort
   `_warm_areas` (no-op when warm; the ~10–15 s scan runs once per
   restart). The warm sits AFTER the gather block on purpose, so
   the gather derivation keeps the exact inputs its proof ran under.
3. **The start-time warm can POISON the cache.** Run before any
   fort is loaded, `get_areas` caches the empty derivation
   (0 areas, surface_z −1) as a truthy dict, and `_warm_areas`
   treats any truthy dict as warm, so it no-ops forever while the
   derivation still finds no Surface. Live: `GET /v1/areas`
   returned the cached 0 areas in 1.4 s;
   `GET /v1/areas?refresh=true` re-scanned in 19 s and found
   29 areas, surface_z 65, fort_centre [106, 97, 65]. Fix: when
   the cached area list is empty AND a fort is loaded (status
   focus `dwarfmode/Default`), refresh once through
   `ctx.get_areas(refresh=True)`. No fort loaded means no refresh
   (a title-screen fetch must not pay a futile scan per fetch).
   The tick path is untouched — the poison also affects the tick's
   on-demand warms (`if not areas:` on the truthy empty dict),
   but that is the tick path's existing behaviour and out of this
   track's scope; flagging it here for a follow-up, not fixing it.

## Fix

`src/dfagent_harness/server/routes_observe.py::snapshot`, fresh-collect
path, immediately after the gather block, before
`assembler.assemble(...)` (+87 lines: comment + one guarded block):

- Loop-paused only (`ctx.daemon._loop_paused`), under `ctx.rpc_lock`
  + `paused_read`, exactly the gather precedent.
- Per fetch: `_warm_areas()` → conditional `get_areas(refresh=True)`
  (empty cached list + fort loaded) → `_derive_dig_site(state)`,
  result assigned to `ctx.daemon._dig_site`.
- Any failure (warm, refresh, derivation) leaves the cache cold:
  the fail-closed line, never a guessed site. No timeout lengthened,
  no guard weakened, no change to which site the derivation picks,
  no change to the tick path, no change to the gather derivation,
  no change to `task:dig` behaviour.
- Recorded side effect: the snapshot's Areas section populates too
  (Areas (0) → Areas (29)) — the same data the live decider sees
  after tick 1.

## Live proof (same scratch fort, true restarts, tick 109713)

Rig: display :105, DFHack RPC 5005, daemon HTTP 8777, state dir
`~/.config/df-agent-harness-scratch-dslp`, DF copy
`/home/mikey/urist/scratch/dig-site-loop-paused/df`, pristine save
`gen2-region7-00332-0-00337-04-08` (337-04-08, 32 citizens,
drink 828, food 59, wood 199, paused, loop paused). Full
`proof/dig-site-loop-paused/README.md` has the run log.

- **BEFORE** (`proof/dig-site-loop-paused/snap_before.json`,
  origin/main `dc0aec9` code, true restart):
  `Dig: no derived dig site — the harness has not derived one (or the
  site is exhausted). Do not propose a dig.` Areas (0). Loop paused,
  0 decisions. Gather line present and identical to AFTER
  (`[181, 159, 65, 191, 169, 65]`, 501 unmarked brewable).
- **AFTER, warm-only fix** (`snap_after2.json`): still fail-closed,
  Areas (0) — the poisoned-cache layer. This is the evidence for
  layer 3, kept, not hidden.
- **AFTER, final fix** (`snap_after.json`, true restart, final code,
  fetch 125 s vs BEFORE 99 s — the ~19 s refresh scan, no timeout
  lengthened):
  `Dig (deep): down-stair at (92,93) into the stone below the dug
  room — the shallow room is dug out, so the fort digs deeper for
  stone. To dig, propose designate_dig with no box or mode — the
  harness digs this site.` Areas (29). Same tick 109713, same
  gather line. The pristine fort's shallow room is already dug out,
  so the derivation goes deep — a deep site, not the shallow
  (7,87,50) fixture in the offline tests (see below).
- **Freshness** (proven): `designate_dig` with no box designated
  the derived stair (CarveDownwardStaircase job id 13284 at
  (92,93,64)). The still-paused re-fetch
  (`snap_fresh_designated.json`, tick 111184) re-derived the same
  site — `Dig (deep): down-stair at (92,93)...` unchanged,
  designation alone correctly does not move the stage. Game
  unpaused: the stair class went `floor` → `passage` (dug), and
  the re-fetch (`snap_fresh.json`, tick 111844) advanced the
  stage: `Dig (deep): up-stair at (92,93) one level below the
  deep room — ...`. The per-fetch re-derivation reads live tile
  classes. (First attempt: 10 min unpaused was only ~1471 ticks
  at the game's ~2.5 ticks/s on this box, with all 3 miners
  asleep/eating — inconclusive, job still queued; the 30-min
  wait completed the dig. Both attempts are in
  `proof/dig-site-loop-paused/README.md`.)
- **Live S2 untouched.** Every port/display/path is the scratch
  stack (:105/5005/8777, `~/urist/scratch/dig-site-loop-paused`,
  `~/.config/df-agent-harness-scratch-dslp`). DF was killed by cwd
  match only; the daemons by exact PID after a cmdline check; Xvfb
  by display match. No other track's rig was touched (:104/5004/8776
  gather rig, :102/5002/8787 m1-driver rig, live 8766 all left alone).
  One footgun, recorded: `pkill`-style matching was avoided after
  the farm track's note; all kills in `rig_down.py` match on
  cwd/cmdline exactly.

## Tests

- New `tests/test_snapshot_dig_site_cold_cache.py` — 9 tests pinning
  the fix AT THE ROUTE (stubbed ServerContext + stubbed daemon with
  `_warm_areas` / `_derive_dig_site` spies + recording fake for
  `ServerContext.get_areas`; wiring tests spy on
  `assembler.assemble`'s `dig_site` kwarg; rendering tests run
  assemble for real): paused-cold derives (warm 1, refresh 1,
  derive 1); running never warms/refreshes/derives; warm cache
  re-derives with no refresh; derivation failure / warm failure /
  refresh failure all keep the cold cache with 200; no refresh
  without a fort loaded; rendered Dig section names the stair when
  paused, fail-closed line when running.
- Site fixture is live-observed: the 61f55a2 cold-cache
  proof-before tick 393642 down-stair at (7,87,50) with a 7x7 room
  one level below. This track's own live site is a deep site
  (down-stair at (92,93)); its full dict is not observable from
  the snapshot text, so the fixture keeps the shallow shape and
  the module docstring records the live deep line verbatim.
- Full offline suite (exact AGENTS.md invocation):
  **6956 passed, 2 skipped, 13 deselected, 1519 subtests passed
  in 236.27 s** (base `dc0aec9` + this track's 9 new tests; the
  gather track's 6937 was measured on its older base).
  Ruff: `ruff check src/ tests/` clean.
- No LLM legs in this track (no model calls); the live
  FreeInference key was never touched. No spending, nothing
  sent/posted as Mikey, nothing deleted.

## Files changed

- `src/dfagent_harness/server/routes_observe.py` — +87 lines, one
  guarded block in `snapshot` (fresh-collect path, after the gather
  block, before `assembler.assemble`).
- `tests/test_snapshot_dig_site_cold_cache.py` — new, 9 tests.
- `proof/dig-site-loop-paused/` — rig scripts (`rig_up.py`,
  `rig_down.py`, `load_pristine.py`, `verify_pristine.py`,
  `snap_check.py`, `state_check.py`, `designate_check.py`,
  `wait_dig.py`), `README.md`, `snap_before.json`,
  `snap_after.json`, `snap_after2.json`, `snap_fresh*.json`
  (as produced by the freshness wait).
- `STATE.md`, `SELF-REVIEW.md` — this track's state/review
  (per-track convention: root STATE.md belongs to the worktree's
  track).

## Open items for the coordinator

- Rebase onto current origin/main (`376f445`) at merge time, or
  merge as-is — the only src change is the one route block.
- Follow-up (not this track): the poisoned empty-areas cache also
  affects the tick path's on-demand warms (`if not areas:` on a
  truthy empty dict) on any daemon started before its fort loads.
  Worth a track of its own; this track deliberately did not touch
  the tick path.
- `snap_check.py`'s "Dig line in text" regex (`^\s*Dig\s*:`) does
  not match the deep rendering (`Dig (deep):`) — cosmetic, the
  section text is the evidence; left as-is.

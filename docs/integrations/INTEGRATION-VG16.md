# INTEGRATION-VG16 — on-demand snapshot ghosts (VG-16)

Branch: `vg16-snapshot-ghosts`, from origin/main `74db696` ("VG-15 fix-up").
Offline-only track: no daemon, no live game, no RPC, no scenario gens,
no live tests. No push — the coordinator gates the COMMIT alone,
live-proves after merge, and pushes.

## The bug (proven live by the coordinator, 2026-11-30 02:48 UTC)

Main fort, 129-04-22 tick 126941, loop paused: GET /v1/snapshot's
attention section contradicted its own Units section. Units listed 11
ghosts by name, but the P0 item read "Only 1 living citizen left:
Logem Uzolònul. 0 ghost(s) haunt the fort." and NO per-ghost attention
items appeared (3 attention items total: breaking-point P1, the P0 item,
distress P2).

Root cause, verified in code: `routes_observe.snapshot()` passed only
`ctx.daemon._ghosts_cache`, which starts as `[]` at daemon init
(`daemon.py:537`) and is only warmed inside the daemon's tick-snapshot
path (`_record_snapshot`, ~`daemon.py:1785-1810`, via
`slab.find_ghosts(state)`) when a planner tick runs. With the loop
paused and no tick yet run since the daemon restart, the cache was cold
(`[]`), so `survival_attention_items` got an empty ghosts list and the
P0 count read 0. The tick path itself is NOT affected (it warms the
cache from live `find_ghosts` before assembling), so the defect is
specific to the on-demand route before tick 1 — but the model reads via
this route (per the LP-13 comment), so it matters.

## The change

`src/dfagent_harness/server/routes_observe.py` only (plus tests):

- New module-level helper `_route_ghosts(state, daemon)`: live first,
  cache fallback, never a union.
  - Live: `slab.find_ghosts(state)` on the just-collected state — it
    reads the structural `units.ghosts` list, no extra RPC. Guarded:
    a `find_ghosts` raise degrades to `[]` (it never raises by
    design; the guard matches repo style).
  - Fallback: the daemon's `_ghosts_cache` when live observation sees
    nothing (preserves the journal-seeded fallback chain for states
    without a structural ghosts list). A non-list cache reads as
    absent; a daemon with no cache attribute reads as absent; a
    `None` daemon is fine.
  - Never a union: a ghost laid to rest stays in the journal forever,
    so unioning the seeded names would keep targeting the dead after
    they are at rest (same rule as the daemon's tick path).
- `snapshot()`: `ghosts = _route_ghosts(state, ctx.daemon)` replaces
  the cache-only read. The LP-13 comment is rewritten to describe the
  new live-first behaviour (the old comment's 2026-11-29 finding is
  superseded by the 2026-11-30 one). The P0 item's ordering is
  UNCHANGED (it still fires second, after the breaking-point P1 —
  explicitly out of scope).
- `attention()` (`/v1/attention`, ~line 33): same fix, and it was
  trivial — it used to pass no ghosts at all, so its P0 item always
  read "0 ghost(s)". Now `ghosts=_route_ghosts(state, ctx.daemon)`
  from the poller's last state. Its 503 paths (`NO_POLLER`,
  `NO_POLLER_STATE`) are unchanged.
- Deliberately NOT done: the snapshot route does NOT write the live
  ghosts back into `_ghosts_cache`. A read route stays read-only; the
  tick path warms the cache itself on its first tick
  (`_planner_tick`: `_record_snapshot` at `daemon.py:1106` runs before
  the planner's slab-name read of the cache at `daemon.py:1171`, so
  the tick path is self-consistent). No daemon.py change at all.

## Tests

`tests/test_vg16_snapshot_ghosts.py` — 14 tests, all at the ROUTE
level offline (no live game): a stubbed `ServerContext` + stubbed
daemon (cold `_ghosts_cache`) + monkeypatched `observe.collect` /
`read_safety.paused_read` returning the VG-15 04-22 fixture state
(1 living Logem + 11 ghosts + 12 dead — ground truth NOT re-derived;
same live ids as VG-15). The snapshot route is hit for real, its JSON
captured through a fake handler; a recording spy on
`assembler.build_attention` captures the ghosts kwarg the route
actually passed and the full item list it built.

- Cold cache + 11 live ghosts → route passes the live 11, P0 reads
  "11 ghost(s)", all 11 per-ghost items in the built list, no dead
  dwarf named anywhere; rendered Attention text agrees (see the cap
  note below); Units still lists all 11.
- Live wins over a stale cache (a "Stale Ghost" entry never rides
  along — never a union), in both the helper and the route.
- Live empty + cache non-empty → the cache names are used, unchanged
  (fallback preserved), in both routes.
- Both empty → P0 reads "0 ghost(s)", no ghost items, 200, no raise.
- Malformed-input tables (standing rule): non-dict / non-list state
  and ghosts values, non-list cache, missing cache attribute,
  non-dict entries in the structural list — all degrade to no ghosts,
  never a raise, in both the helper and both routes.
- `/v1/attention` with no daemon → live ghosts still derive from the
  poller's last state; no poller state → still 503 `NO_POLLER_STATE`.
- P0 ordering pinned: in `/v1/attention`'s item list the P0 is
  `items[1]`, after the breaking-point P1.

Fail-without-the-fix check (fix temporarily reverted to HEAD):
10 failed, 4 passed. The 4 passing assert pre-existing behaviour
(cache fallback, both-empty, 503) — correct. The fix restores 14/14.

No VG-14/VG-15 expectation changed: the full suite is green with no
test edits outside the new file.

### The 8-item render cap — read this before live-proofing

The rendered Attention *text* in a snapshot is capped at 8 items
(`assembler.MAX_ATTENTION_ITEMS`, pre-existing, out of scope). With
the fix, the built list is [breaking P1, P0, 11 ghosts, distress P2]
(14 items) and the text renders the first 8: breaking, P0, and the
first 6 ghosts (Olon Medtobalod … Dastot). The 11th ghost (Sazir
Zozstukos Ralûthtûrdug) is in the built list but NOT in the snapshot
text — the new tests pin exactly that. `/v1/attention` returns the
full item list as JSON (no cap), so all 11 per-ghost items ARE visible
there. The live-proof bar below is written accordingly; the literal
"11 per-ghost items present in the snapshot" is not achievable
through the snapshot text without changing the cap, which this track
did not do.

## Gate (worktree, main repo's .venv, exact AGENTS.md offline invocation)

```
.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py' \
  -k "not TestBriefingsLive and not TestCatalogLive and not TestDiagnoseLive \
  and not TestSitesLive and not TestTasksLive and not TestWikiLive"
```

Result: **2733 passed, 2 skipped, 13 deselected, 339 subtests passed**
in 140.74 s. (VG-15's run was 2719 passed — +14, exactly the new tests.)

`ruff check src tests`: **All checks passed!**

## Pre-push self-review (read the full diff as a critic)

- Untrusted input: `_route_ghosts` takes the just-collected state
  (Lua JSON) and the daemon's cache. `find_ghosts` validates types
  itself (non-dict state → `[]`); the call is wrapped in
  try/except → `[]`; the cache is accepted only if
  `isinstance(cache, list)` and non-empty; a missing cache attribute
  reads as absent. No path raises.
- Error paths: `_route_ghosts` never raises; both routes' 503 paths
  (`GAME_NOT_RUNNING`, `READ_REFUSED`, `NO_POLLER`,
  `NO_POLLER_STATE`, `SNAPSHOT_FAILED`) are untouched. A ghost
  failure degrades to "no ghost items", never a dead section — same
  as the tick path.
- No duplicated blocks: the derivation lives once in `_route_ghosts`,
  shared by both routes. The daemon tick path's richer fallback chain
  (recent report text → journal names) is deliberately NOT
  deduplicated into it — it needs daemon-only state (`_recent_events`,
  `_ghost_names`) the routes do not have; the routes' fallback is the
  cache the tick path warms.
- No stale comments or docs: the LP-13 comment in `snapshot()` is
  rewritten for live-first; the `attention()` comment records that it
  used to pass no ghosts. `docs/OBSERVE.md` describes the collect's
  ghosts list, which is unchanged — nothing there to update.
- Every new path has an OFFLINE test: the helper (5 tests) and both
  endpoints hit for real (9 tests). No new public endpoint was added.
- P0 ordering untouched; VG-14/VG-15 tests green with no edits.

Findings: none. One correction to the assigned live-proof bar (the
8-item cap, above) — recorded here, not fixed by changing the cap.

## Live-proof bar for the coordinator (after merge)

Setup: restart the daemon with the loop paused, pull
`GET /v1/snapshot` BEFORE any tick.

- `/v1/snapshot`: P0 reads "Only 1 living citizen left: Logem
  Uzolònul. 11 ghost(s) haunt the fort."; the Attention text carries
  GHOST items for the first 6 ghosts (Olon Medtobalod, Lòr, Zulban,
  Mestthos, Bomrek, Dastot); Units lists "Ghosts (11)" with all 11
  names. (The remaining 5 ghost items are cut by the pre-existing
  8-item render cap — see above — not by this fix.)
- `/v1/attention`: the JSON item list carries all 11 per-ghost items
  (one per ghost, all 11 names) and the P0 reads "11 ghost(s)".
- Then resume: tick 1 warms the cache, and a later snapshot still
  reads 11 (live-first agrees with the warmed cache).
- Negative check (already covered offline, cheap to eyeball live):
  no dead-not-risen name (Rakust, Ral, …) appears in any ghost item.

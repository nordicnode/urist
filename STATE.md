# STATE.md — poisoned-empty-areas-cache

Track: `track/poisoned-empty-areas-cache`
Worktree: `/home/mikey/urist-worktrees/poisoned-empty-areas-cache`
Base: origin/main `bab0413` (dig-site-loop-paused just merged)
Status: **done, awaiting coordinator gate** — branch pushed, proof complete.

## Symptom

The start-time areas warm can POISON the cache: run before any
fort is loaded, `get_areas` caches the empty derivation (0 areas,
`surface_z: -1`) as a truthy dict, and `_warm_areas` treats any
truthy dict as warm forever. The dig-site track proved it live
(`GET /v1/areas` returned the cached 0 areas in 1.4 s;
`?refresh=true` re-scanned in 19 s and found 29 areas,
`surface_z: 65`) and worked around it in the snapshot route only
(empty cached list + fort loaded → refresh once). The same hole
was still open in the TICK path: the on-demand warms there test a
truthy empty dict and no-op the same way, on any daemon started
before its fort loads.

## Diagnosis

### The truthiness checks that let an empty dict pass as warm

| Site | Check | Hole |
|---|---|---|
| `daemon._warm_areas` (`daemon.py:6638`, was) | `if cache and cache.get("areas"): return True` | Empty-areas dict is truthy → warm, never calls `get_areas`. Then `warm()` returns the cached poison and `if not areas:` (6651) passes (dict truthy) → journals `0 areas cached at start`, returns True. |
| `server/context.py::get_areas` (107, 141, was) | `if spatial_cache["areas"] is not None and not refresh: return cached` | None-check only — the poisoned dict is returned forever without an explicit refresh. |
| `daemon._derive_sites` (6695, was) | `areas = cache.get("areas"); if not areas:` | Poisoned dict truthy → warm skipped → `placement_anchor` falls back to buildings/citizens, so sites still return, but with no areas for the ScoreContext dig site or the areas fallback. |
| `daemon.get_placement` (6953, was) | same pattern | Poisoned dict truthy → warm skipped (same fallback behaviour as `_derive_sites`). |
| `daemon._derive_dig_site` (6252, was) | same pattern | Poisoned dict proceeds → `_ground_levels` finds levels from buildings, but `_fort_centre(areas)` is None with no Surface → returns None. |

Checked and NOT holes (read-only, degrade gracefully, left alone):
`_record_snapshot` (5603, extracts the areas LIST),
`_spatial_areas` (9797) / `_spatial_lived_blocks` (9813, extract
the list), the gather box (7118) and the dig-task action (11654,
both pass areas to `_ground_levels` and fall back to the citizen
minimum — the gather block is explicitly out of scope).

### What the poison actually breaks (live-verified, see Proof)

`placement_anchor` prioritises BUILDINGS (centroid + ground
building z), then citizens, then areas as a last fallback — so
`_derive_sites` / `get_placement` still return sites from a
poisoned cache (proved live: `/v1/sites` returned scored
workshop sites at z=65 on base code with 0 areas cached). The
sites list does NOT discriminate before/after; the fix still
makes those paths warm, so they get real areas for the
ScoreContext dig site and the areas fallback, but live the sites
look the same. What the poison breaks:

1. `/v1/areas` (and `/v1/area/*`, overview, survey inputs):
   serves 0 areas, `surface_z: -1`, as truth.
2. `_derive_dig_site`: no Surface → no fort centre → None.
   The dig site is missing in TICKS (the tick's `_dig_site`
   stays None) and in any route that doesn't refresh first.
   The dig-site route fix heals it only on loop-paused
   snapshot fetches.
3. `_spatial_areas` / `_spatial_lived_blocks`: empty → flood
   detection degrades to building rects + citizens.
4. The survey / overview are built on empty areas.

### Can the live boot order hit it?

The supervised cold boot CANNOT: `urist-df-main` is
Type=notify and reports ready only once the fort is loaded and
paused, and `urist-daemon` has `After=` it. The live journal
proves it never has: every `areas_warmed` row in the live
daemon's journal (`~/.config/df-agent-harness-scratch-s2/
journal.db`, Dec 3–6, ~150 daemon starts) reads 29 or 30 areas
— ZERO `0 areas cached at start` rows.

But the hole CAN fire live through two other daemon-start paths,
so this is not a fix for a hole that cannot fire:

1. **Manual starts.** The unit comment itself records one:
   2026-11-29, DF up 23:32:58, daemon only at 23:33:26 via a
   manual `systemctl start urist-daemon.service` — a start in
   the DF load window poisons. Any `dfh.py start` before the
   fort loads does the same.
2. **The VG-10b crash path** (`scripts/fort_watch.py:1711-1725`):
   after `systemctl restart urist-df-main` it restarts the
   daemon unit explicitly, with NO `--wait` and no wait for
   df-main to report ready (verified: no `--wait` anywhere in
   `fort_watch.py` / `run_df.py`; the restarter is a plain
   `systemctl restart`). The daemon starts while DF is still
   booting/loading, and `Daemon.start()` runs `_warm_areas()`
   unconditionally before the planner thread. The crash path
   then waits for daemon health — which passes with a poisoned
   cache, so nothing heals it.
3. **Scratch / manual stacks**, where it fires routinely: the
   dig-site proof's journal shows three `0 areas cached at
   start` starts vs one `29 areas` start (the one start that
   happened while DF was already in-game).

### The poison's signature, and the legit-empty case

`_surface_z` can only return -1 when the scan is empty
(`zc - 1` with `z_count == 0` — no fort loaded), and
`derive_areas` on a loaded fort always yields ≥1 area (the
surface region alone). The fix does NOT rely on that
inference, though: every fresh derivation is now stamped
`fort_loaded` from the status focus collected during the
derivation (`status.lua` reports the live GUI focus), via
`ui.fort_loaded`. The cache rule is then explicit (see Fix).

## Fix

Shared place, not another route-local workaround.

### `spatial.areas_cache_usable(cached)` (new, `spatial.py`)

A cached areas derivation counts as warm iff its areas list is
non-empty, OR it is stamped `fort_loaded: True`. An empty list
with no stamp (a pre-change cache) or a False stamp reads as
poisoned (cold). A non-empty list is warm whatever the stamp
says — an empty scan has no regions, so a list can only be
non-empty when a fort was loaded.

### `ServerContext.get_areas` (`server/context.py`)

- Cache-hit test (both the pre-lock check and the in-lock
  re-check) is now `areas_cache_usable`, not `is not None`.
- Poisoned cache + no refresh: re-derive ONLY when a fort is
  loaded NOW, via the daemon's `_fort_loaded_now` (focus probe
  + VG-50 world fallback, the established stop-time check).
  No daemon, a failed probe, or an unknown probe reads as "no
  fort": the cached empty derivation is returned as-is, never
  scanned. A title-screen fetch must not pay a futile ~19 s
  scan per fetch (the dig-site route's rule, here at the shared
  place).
- Fresh derivations stamp `areas["fort_loaded"]` from the
  collected status focus. A DFHack-menu focus stamps False —
  the focus can lie about a loaded world (VG-50) — which costs
  at most one re-derive later, never a permanently trusted
  empty.
- A legitimately empty derivation with a fort loaded
  (`fort_loaded: True`, empty list) is cached as a real answer
  and never re-scanned: the re-derive fires at most once per
  poisoning (when the fort appears), never per fetch/tick.

### `Daemon._warm_areas` (`daemon.py`)

- The early return now tests `areas_cache_usable`, not dict
  truthiness — a poisoned cache falls through to `get_areas`,
  which re-derives once a fort is loaded.
- When NO fort is loaded at all, it does not warm: a start-time
  warm against a title screen is what WRITES the poison in the
  first place (the ~19 s scan buys an empty derivation). A
  failed or unknown fort probe does not block the warm — the
  warm's own failure path journals and returns False. The cache
  stays cold (None) instead of poisoned; the first fort-loaded
  access heals it.

### Tick-path on-demand warms (`daemon.py`)

`_derive_sites`, `get_placement`, and `_derive_dig_site` now
test `areas_cache_usable(areas)` instead of `if not areas:` —
an empty list triggers the warm (or the early None), never a
no-op on the poisoned dict. The post-warm `if not areas:`
checks (on the warm's RETURN value) are unchanged: a returned
dict is never falsy unless empty, and a failed warm is already
journaled there.

### Deliberately NOT changed

- The areas derivation itself, the dig-site route block, the
  gather block, any timeout, any guard. The route's
  conditional refresh is now redundant (its check finds a
  non-empty list after the shared warm heals) but harmless —
  left exactly as proven.
- No cold-path gate in `get_areas` itself: a direct
  `/v1/areas` call on a cold cache with no fort loaded still
  derives once and caches the stamped poison (same cost as
  today, one scan), and the next fort-loaded access heals it.
  Preventing the write there would mean fabricating a
  derivation dict without scanning, or changing the route's
  contract — out of scope. The `_warm_areas` gate removes the
  most common write path (every daemon start); the heal covers
  the rest.

## Proof

Live verification on a scratch fort (display :107, RPC 5007,
daemon HTTP 8779, own state dirs, pristine save
`gen2-region7-00332-0-00337-04-08`, 337-04-08, 32 citizens).
Never the live daemon (8766) or live fort S2. Full detail in
`proof/poisoned-empty-areas-cache/README.md`.

Rig: `proof/poisoned-empty-areas-cache/` — `rig_up.py`,
`rig_down.py`, `load_pristine.py`, `verify_pristine.py`,
`areas_check.py`, `snap_check.py`, `fresh_check.py`,
`sites_check.py`, `journal_check.py`, `tick_check.py`,
`control.py`, plus the JSON evidence. BEFORE ran from a plain source copy of base
code (`/home/mikey/urist/scratch/poisoned-empty-areas-cache/
base-code`, `git archive HEAD`, verified fix-free); AFTER and
control ran from this worktree.

Route-caching note (matters for reading the snapshot
evidence): the default `/v1/snapshot` fetch serves the tick's
recorded snapshot (`fresh=false`, `snapshot_age_s`, `ms: 0`)
— it does NOT assemble fresh, so the dig-site route's
conditional refresh does not run on it. `?fresh=1`
(`fresh_check.py`) forces the fresh-collect assembly path,
where the refresh block runs. The tick evidence below is the
recorded snapshot; the route evidence is the `?fresh=1`
fetch.

### BEFORE — base code `bab0413`, daemon started BEFORE the fort loads

- `GET /v1/areas`: **0 areas, `surface_z: -1`, 0.0 s**
  (scan 0.0015 s — the poisoned cache served as-is, no scan).
- `GET /v1/sites?kind=workshop&w=3&h=3`: **5 scored
  workshop sites at z=65, 34.0 s**, centre [106, 97, 65] —
  the buildings fallback (see Diagnosis); sites do NOT
  discriminate, recorded honestly.
- Loop resumed 120 s, snapshot fetched WHILE RUNNING (the
  loop-paused refresh does not run then, so the Dig section
  reads the tick's own `_dig_site`): **tick 109713,
  337-04-08, fresh=false, snapshot 10.3 s old, Areas (0),
  Dig fail-closed** — the poison persists across ticks.
  Tick 1 took 123526 ms, 7 decisions, 4 ok.
- `GET /v1/areas` again after the ticks: still **0 areas,
  0.0 s** — nothing in the tick path heals it.
- Journal: exactly one `0 areas cached at start` row
  (2026-12-06 10:34:40 UTC, the start-time warm), zero
  daemon_error rows, 7 decisions.
- Paused snapshot fetch after that (`snap_before2.json`):
  still **Areas (0), Dig fail-closed** (fresh=false, snapshot
  36.4 s old) — the default fetch serves the tick's recorded
  snapshot, so no refresh runs.
- `?fresh=1` snapshot fetch (`snap_before_fresh.json`):
  **fresh=true, 51.0 s, Areas (29), Dig (deep): down-stair
  at (92,93)** — the dig-site route refresh is the ONLY
  healer on base, and it runs only on fresh assembly.

### AFTER — fixed code, same poisoning shape

- `GET /v1/areas`: **29 areas, `surface_z: 65`,
  `fort_loaded: true`, fort_centre [106, 97, 65], 13.0 s**
  (scan 2.2772 s) — heals on first fetch, one scan.
- `GET /v1/sites`: **5 sites, 37.8 s**, same centre
  [106, 97, 65] as BEFORE — the sites list is unchanged, as
  diagnosed.
- Loop resumed 240 s, snapshot fetched WHILE RUNNING:
  **tick 112856, 337-04-11, fresh=false, snapshot 0.8 s old,
  Areas (29), Dig (deep): down-stair at (92,93)** — the
  tick derived its own dig site from healed areas. Tick 1
  took 124053 ms, 12 decisions, 4 ok; tick 2 recorded the
  served snapshot (the game advanced 109713 → 112856 across
  the window).
- Journal: ZERO `areas_warmed` rows (no `0 areas` warm was
  ever written), zero daemon_error rows, 12 decisions.
- Second `GET /v1/areas`: **29 areas, 0.0 s** —
  the legitimately-cached answer, no per-fetch re-scan
  (same derivation, scan 2.2772 s).

### Control — fixed code, daemon started WITH the fort already loaded

- `GET /v1/areas`: **29 areas, `surface_z: 65`,
  `fort_loaded: true`, 0.0 s** — no extra scan (warmed at
  start, exactly as before; scan 2.2840 s at the warm).
- `GET /v1/sites`: **5 sites, 29.3 s**, same centre.
- Snapshot (`?fresh=1`, no tick ever ran — loop paused from
  the start, so the route falls through to fresh assembly):
  **fresh=true, 56.7 s, tick 109713, Areas (29), Dig
  (deep): down-stair at (92,93)**, placement present.
- Journal: exactly one `29 areas cached at start` row
  (2026-12-06 10:54:32 UTC, the start-time warm), zero
  `0 areas` rows, zero daemon_error rows, 0 decisions. No
  regression.

## Suite / ruff

Exact AGENTS.md offline invocation
(`.venv/bin/python -m pytest tests/ -q
--ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
not TestTasksLive and not TestWikiLive"`):

**6983 passed, 2 skipped, 13 deselected, 1519 subtests passed
in 221.85 s.** `ruff check src/ tests/` clean (ruff 0.17.6).

New tests: `tests/test_poisoned_empty_areas_cache.py` (16
tests: `areas_cache_usable` truth table; `get_areas` poisoned
+ loaded → re-derives exactly once, poisoned + not loaded /
no daemon / probe failure / probe unknown → returns cached
with zero scans, legit-empty never rescans, non-empty needs
no probe, fresh derives stamp `fort_loaded` from focus,
refresh bypasses; `_warm_areas` poisoned + loaded re-warms,
poisoned + not loaded skips without a scan, legit-empty is a
no-op; `_derive_sites` / `get_placement` warm on a poisoned
cache; `_derive_dig_site` returns None early on poisoned).
Updated: `test_warm_areas_already_warm_is_noop` in
`tests/test_lp21_fix.py` — it encoded the buggy contract
(empty list = warm); it now uses the legit-empty shape
(empty list + `fort_loaded: True`), and the poisoned shape is
covered by the new file.

## Files changed

- `src/dfagent_harness/spatial.py` — `areas_cache_usable`.
- `src/dfagent_harness/server/context.py` — `get_areas`
  usable test + poison gate + `fort_loaded` stamp;
  `ServerContext._fort_loaded_now` (daemon probe reuse).
- `src/dfagent_harness/daemon.py` — `_warm_areas` usable test
  + no-fort skip; `_derive_sites`, `get_placement`,
  `_derive_dig_site` usable tests.
- `tests/test_poisoned_empty_areas_cache.py` — new, 16 tests.
- `tests/test_lp21_fix.py` — noop test updated to the new
  contract.
- `proof/poisoned-empty-areas-cache/` — rig + JSON evidence.

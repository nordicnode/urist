# Proof — poisoned-empty-areas-cache

Live verification that the start-time areas warm poisons the
cache on base code and heals on fixed code, on one scratch
fort. Full diagnosis and fix description: `../STATE.md`
(worktree root). Self-review: `../SELF-REVIEW.md`.

## Rig

- Display `:107`, DFHack RPC `5007`, daemon HTTP `8779`.
  Own state dirs per arm. Never the live daemon (8766) or
  live fort S2.
- DF copy: `/home/mikey/urist/scratch/poisoned-empty-areas-cache/df`
  (copied from the snapshot-affordance-layer scratch DF).
- Pristine save `gen2-region7-00332-0-00337-04-08`:
  337-04-08, tick 109713, 32 citizens, drink 828, food 59,
  wood 199. Reset from the pristine copy before every arm
  (`rig_up.py` does this; `load_pristine.py` /
  `verify_pristine.py` guard it).
- BEFORE ran from a plain source copy of base code
  (`/home/mikey/urist/scratch/poisoned-empty-areas-cache/base-code`,
  `git archive HEAD` of `bab0413`, verified fix-free: 0
  references to `areas_cache_usable`). AFTER and control ran
  from this worktree (`track/poisoned-empty-areas-cache`).
- Poisoning shape: the daemon starts BEFORE the fort loads
  (`rig_up.py` default, `load_first=False`). Control:
  `--load-first`, fort loaded before the daemon starts.

## Scripts

| Script | What it does |
|---|---|
| `rig_up.py <code-dir> <state-dir> [--load-first]` | DF copy (first run only) + save reset, Xvfb :107, DF launch, RPC probe, daemon start, pristine verify, pre-seed `loop_paused=true`, POST pause. |
| `rig_down.py <state-dir>` | Stops the daemon, kills DF by cwd, kills Xvfb :107. |
| `load_pristine.py`, `verify_pristine.py` | Save reset / load-state guard (copied from the dig-site proof). |
| `areas_check.py <port> <state-dir> <out.json>` | `GET /v1/areas`; prints areas, `surface_z`, `fort_loaded`, `fort_centre`, fetch seconds. |
| `sites_check.py <port> <state-dir> <out.json>` | `GET /v1/sites?kind=workshop&w=3&h=3`. |
| `snap_check.py <port> <state-dir> <out.json>` | `GET /v1/snapshot` (default: serves the tick's recorded snapshot). Prints tick/date/fresh, the Areas line, the Dig section, placement. |
| `fresh_check.py <port> <state-dir> <out.json>` | `GET /v1/snapshot?fresh=1` (forces fresh-collect assembly, where the route's refresh block runs). |
| `journal_check.py <state-dir>` | `areas_warmed` rows, daemon_error rows, decisions count from the journal. |
| `tick_check.py`, `control.py` | Tick helpers; pause/resume POSTs. |

## Route-caching note — read this before the snapshot numbers

The default `/v1/snapshot` fetch serves the tick's recorded
snapshot (`fresh=false`, `snapshot_age_s`, cost `ms: 0`) — it
does NOT assemble fresh, so the dig-site route's conditional
refresh does not run on it. `?fresh=1` forces the
fresh-collect assembly path, where the refresh block runs.
So: `snap_*.json` (default fetch) is **tick evidence**; 
`snap_*_fresh.json` and `snap_control.json` (`?fresh=1`)
are **route evidence**. The BEFORE arm's paused default
fetch showing Areas (0) is therefore the expected result,
not a failure of the refresh — the refresh never ran.

## Results

### BEFORE — base `bab0413`, daemon before fort

| Evidence | Result |
|---|---|
| `areas_before.json` | **0 areas, `surface_z: -1`, `fort_loaded` absent, 0.0 s** (scan 0.0015 s — cached poison, no scan) |
| `sites_before.json` | 5 workshop sites, z=65, centre [106, 97, 65], 34.0 s |
| `snap_before.json` (running, 120 s resume) | tick 109713, 337-04-08, fresh=false, snapshot 10.3 s old, **Areas (0), Dig: no derived dig site** |
| `areas_before2.json` (after ticks) | **0 areas, 0.0 s** — nothing in the tick path heals it |
| `snap_before2.json` (paused, default fetch) | tick 109713, fresh=false, snapshot 36.4 s old, **Areas (0), Dig fail-closed** |
| `snap_before_fresh.json` (`?fresh=1`) | fresh=true, 51.0 s, **Areas (29), Dig (deep): down-stair at (92,93)** |
| Journal | exactly one `0 areas cached at start` (2026-12-06 10:34:40 UTC), 0 daemon_error, 7 decisions (tick 1: 123526 ms, 4 ok) |

### AFTER — fixed code, same poisoning shape

| Evidence | Result |
|---|---|
| `areas_after.json` | **29 areas, `surface_z: 65`, `fort_loaded: true`, centre [106, 97, 65], 13.0 s** (scan 2.2772 s — heals on first fetch, one scan) |
| `sites_after.json` | 5 sites, same centre, 37.8 s |
| `snap_after.json` (running, 240 s resume) | tick 112856, 337-04-11, fresh=false, snapshot 0.8 s old, **Areas (29), Dig (deep): down-stair at (92,93)** |
| `areas_after2.json` | **29 areas, 0.0 s** — cached, no re-scan (same derivation) |
| Journal | **zero `areas_warmed` rows**, 0 daemon_error, 12 decisions (tick 1: 124053 ms, 4 ok; tick 2 recorded the served snapshot) |

### Control — fixed code, fort already loaded

| Evidence | Result |
|---|---|
| `areas_control.json` | **29 areas, `surface_z: 65`, `fort_loaded: true`, 0.0 s** (scan 2.2840 s at the start-time warm) |
| `sites_control.json` | 5 sites, same centre, 29.3 s |
| `snap_control.json` (`?fresh=1`; no tick ever ran) | fresh=true, 56.7 s, tick 109713, **Areas (29), Dig (deep): down-stair at (92,93)** |
| Journal | exactly one `29 areas cached at start` (2026-12-06 10:54:32 UTC), 0 daemon_error, 0 decisions |

## Honesty notes

- **Sites do not discriminate.** All three arms return the
  same 5 workshop sites at the same centre, because
  `placement_anchor` falls back to buildings/citizens before
  areas. The before/after proof rests on `/v1/areas` and
  the tick's Dig section, not on sites. The fix still makes
  the sites paths warm, so they get real areas for the
  ScoreContext dig site and the areas fallback.
- **Resume windows differ.** BEFORE resumed 120 s (one tick,
  123 s); AFTER resumed 240 s (two ticks) so tick 2 could
  record a snapshot after tick 1's actions advanced the game
  (109713 → 112856, 337-04-08 → 337-04-11). The comparison
  that matters — tick snapshot Areas (0) + no dig vs
  Areas (29) + dig — holds on either window.
- **The AFTER heal happened at the first `/v1/areas` fetch,**
  before the loop resumed. Had the loop resumed first, tick
  1 would have paid the ~13 s warm inside `_derive_sites`.
- **Teardown.** Control rig torn down at the end: no scratch
  daemon, DF, or Xvfb :107 remains; ports 5007/8779 free.
  Two orphaned `/bin/sh ./dfhack` wrappers from this track's
  arms were killed; one pre-existing wrapper (PID 2459576,
  started 01:47, PPID 704, predates this track) was left
  alone.

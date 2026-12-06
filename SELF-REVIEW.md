# SELF-REVIEW — poisoned-empty-areas-cache

Track: `track/poisoned-empty-areas-cache`
Base: origin/main `bab0413`
Reviewer: track agent (self-review, 2026-12-06)

## What changed and why

The start-time areas warm could poison the cache: a daemon
started before its fort loads derived 0 areas (`surface_z: -1`)
and cached that empty dict, and every truthiness check in the
code read an empty dict as warm, so the poison was served
forever and the tick never derived a dig site. The fix moves
the warm/cold decision to one shared predicate,
`spatial.areas_cache_usable`, and stamps every fresh
derivation with `fort_loaded` from the status focus collected
during the derivation, so "empty because no fort" and "empty
with a fort" are distinguishable. `get_areas` re-derives a
poisoned cache exactly once when a fort is loaded now and
never scans when no fort is loaded; `_warm_areas` skips the
warm entirely when no fort is loaded (the write path for the
poison); the three tick-path on-demand warms test usability
instead of truthiness.

Deliberately not changed: the areas derivation, the dig-site
route block, the gather block, any timeout, any guard. The
route's conditional refresh is now redundant but harmless and
was left exactly as proven.

## Verification done

- **Diagnosis grounded live, not just by reading.** Each
  claimed hole was traced to its line (see STATE.md) and the
  live boot-order verdict was checked against the live
  daemon's journal (~150 starts, Dec 3–6, zero `0 areas`
  rows) and against `fort_watch.py` / `run_df.py` (no
  `--wait` on the VG-10b crash path).
- **Offline suite, exact AGENTS.md invocation**: 6983
  passed, 2 skipped, 13 deselected, 1519 subtests passed in
  221.85 s. `ruff check src/ tests/` clean (ruff 0.17.6).
  Run once on the final code; no source file has changed
  since (only proof evidence and docs were added after).
- **New tests** (`tests/test_poisoned_empty_areas_cache.py`,
  16 tests) cover the `areas_cache_usable` truth table and
  every branch of the poison gate: re-derive exactly once
  when loaded, return cached with zero scans when not loaded
  / no daemon / probe failed / probe unknown, legit-empty
  never rescans, non-empty needs no probe, fresh derives
  stamp `fort_loaded`, refresh bypasses; `_warm_areas`
  re-warms when loaded and skips without a scan when not;
  the three tick-path warms fire on a poisoned cache;
  `_derive_dig_site` returns None early on poisoned.
  One pre-existing test encoded the buggy contract and was
  updated (`test_warm_areas_already_warm_is_noop` now uses
  the legit-empty shape); the poisoned shape is covered by
  the new file.
- **Live verification, three arms on one scratch fort**
  (pristine save `gen2-region7-00332-0-00337-04-08`,
  337-04-08, 32 citizens; display :107, RPC 5007, daemon
  HTTP 8779; never the live daemon or S2). Full numbers in
  STATE.md and `proof/poisoned-empty-areas-cache/README.md`:
  BEFORE (base `bab0413`, daemon before fort): 0 areas,
  `surface_z: -1`, tick snapshot Areas (0) + Dig fail-closed
  across a 120 s run, journal `0 areas cached at start`,
  healed only by a `?fresh=1` fetch (51.0 s → 29 areas,
  Dig present). AFTER (fixed code, same poisoning shape):
  first `/v1/areas` heals to 29 areas, `surface_z: 65`,
  `fort_loaded: true` in 13.0 s; tick snapshot after a 240 s
  run shows Areas (29) + Dig (deep) at (92,93); journal has
  zero `areas_warmed` rows; second fetch 0.0 s. Control
  (fixed code, fort already loaded): 29 areas in 0.0 s,
  journal exactly one `29 areas cached at start`, no
  regression.

## Honest limits and things I did not prove

- **The sites list does not discriminate.** `/v1/sites`
  returns the same 5 workshop sites (centre [106, 97, 65])
  in all three arms, because `placement_anchor` falls back
  to buildings/citizens before areas. The fix still makes
  those paths warm, but the before/after proof rests on
  `/v1/areas` and the tick's Dig section, not on sites.
- **One tick on BEFORE, two on AFTER.** The BEFORE arm ran
  a single 123 s tick (7 decisions); the AFTER arm ran two
  ticks in 240 s (tick 1: 12 decisions, 124 s). The poison
  persistence claim rests on the tick-1 recorded snapshot,
  the still-0 `areas_before2`, and the journal — not on many
  ticks. I do not claim the fix changes decision counts:
  7 vs 12 is one tick each on different game states.
- **The heal in the AFTER arm happened at the first
  `/v1/areas` fetch, before the loop resumed** — tick 1 did
  not pay the warm. Had the loop resumed with no prior fetch,
  tick 1's `_derive_sites` would have paid the ~13 s warm
  inside the tick. Tick 1 took 124053 ms on fixed code vs
  123526 ms on base, so the fix adds no tick latency beyond
  that one-time warm.
- **The `fort_loaded` stamp trusts the status focus.**
  `status.lua` reports the live GUI focus; a DFHack-menu
  focus stamps False, which costs at most one later
  re-derive, never a permanently trusted empty. A focus that
  lies the other way (loaded world, non-dwarfmode focus that
  still maps True) is the VG-50 case the probe already
  handles; the stamp is one more signal, not the only one.
- **No cold-path gate in `get_areas`.** A direct `/v1/areas`
  on a cold cache with no fort still derives once and caches
  the stamped poison (same cost as today); the next
  fort-loaded access heals it. Deliberate, documented in
  STATE.md — preventing the write there would mean
  fabricating a derivation or changing the route contract.
- **A leftover dfhack wrapper predates this track.**
  PID 2459576 (`/bin/sh ./dfhack`, started 01:47, PPID 704)
  was already running before this track's first rig and was
  left alone. My own two wrappers were killed at teardown;
  ports 5007/8779 are free and no scratch daemon, DF, or
  Xvfb :107 remains.

## Risks to the merge

- The `areas_cache_usable` predicate is now load-bearing in
  five places. A future derivation that legitimately returns
  an empty list with no stamp would read as poisoned and
  re-derive once per access — bounded (one re-derive per
  poisoning, then the stamp sticks), but worth knowing.
- `ServerContext._fort_loaded_now` reuses the daemon's probe
  (`_fort_loaded_now` focus probe + VG-50 world fallback).
  If that probe ever starts failing open, the poison gate
  degrades to re-deriving on title-screen fetches — the same
  ~13 s cost as today, not a correctness failure.
- No behaviour change for the already-loaded case: the
  control arm shows identical areas/sites/snapshot content
  to the dig-site proof's refresh, and the journal shows the
  same single `29 areas cached at start` row.

## Conclusion

The diagnosis is live-verified, the fix is minimal and
shared (not another route-local workaround), the suite and
ruff are clean, and the three live arms show the exact
before/after the brief asked for. Ready for the coordinator
gate.

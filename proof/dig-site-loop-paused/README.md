# Proof — dig-site-loop-paused

Live verification on a scratch fort (own display/RPC/daemon ports,
own state dir). Never the live daemon (8766) or live fort S2.

## Rig

- Display `:105`, DFHack RPC `5005`, daemon HTTP `8777`
- State dir `~/.config/df-agent-harness-scratch-dslp`
- DF copy `/home/mikey/urist/scratch/dig-site-loop-paused/df`
  (copied from the snapshot-affordance-layer DF tree)
- Pristine save `gen2-region7-00332-0-00337-04-08` (337-04-08),
  from `/home/mikey/urist/scratch/snapshot-affordance-layer/pristine-save/`
- Scripts: `rig_up.py` (bring up), `rig_down.py` (stop; kills by
  cwd/cmdline match only), `load_pristine.py`, `verify_pristine.py`,
  `snap_check.py` (fetch + print Dig section), `state_check.py`
  (journal counts + loop_paused), `designate_check.py` and
  `wait_dig.py` (freshness).

Every arm used a true daemon restart (and a true DF restart where
the save was already loaded — `load-save` refuses from dwarfmode:
`load-save: Can't find title or load game screen`; the first AFTER
attempt tripped on exactly that and was redone as a full
rig_down/rig_up). Pristine verified each time before the arm:
`focus=dwarfmode/Default date=337-04-08 paused=True citizens=32
drink=828 food=59 wood=199`, loop paused.

## BEFORE — origin/main dc0aec9, true restart

`snap_before.json` — tick 109713, date 337-04-08, fresh=True:

```
Dig: no derived dig site — the harness has not derived one (or the site is exhausted). Do not propose a dig.
```

Areas (0). Loop paused, 0 decisions. Gather line present and
identical to AFTER:
`Gather: gather plants at [181, 159, 65, 191, 169, 65]
(designate_gather) — 501 unmarked brewable shrubs there.`

## AFTER, warm-only fix — the poisoned cache (kept as evidence)

`snap_after2.json` — tick 109713, same fort, daemon restarted with
the first version of the fix (route derivation, no refresh):

```
Dig: no derived dig site — the harness has not derived one (or the site is exhausted). Do not propose a dig.
```

Areas (0). The derivation was a no-op: the areas cache was cold
*and* poisoned (see below). This failure is what forced the
diagnosis of layers 2–3; it is kept, not hidden.

Journal at the time (state dir `journal.db`):
- `areas_warmed` rows, all "at start": `0 areas cached at start`
  (three starts), plus one `29 areas cached at start` from the one
  daemon start that happened while DF was already in-game with the
  fort loaded — the only start whose warm could see a fort.
- `gather_box_diag` rows at 01:28:29, 01:32:38, 01:37:08, 01:38:45
  — the route's gather derivation ran on every fetch (the neighbour
  block works); no `areas_warmed` row ever came from the route.
- Zero `daemon_error` rows: the warm did not fail, it no-opped.

Decisive probe (read-only, existing endpoints):
- `GET /v1/areas` → 0 areas, `surface_z: -1`, in 1.4 s (cached
  empty derivation — no scan ran).
- `GET /v1/areas?refresh=true` → 29 areas, `surface_z: 65`,
  `fort_centre: [106, 97, 65]`, `scan_seconds: 2.24`,
  `derived_at_tick: 109713`, in 19.0 s.

So the start-time warm caches the empty derivation as a truthy
dict, `_warm_areas` treats any truthy dict as warm, and the dig
derivation finds no Surface. The fix was extended with the
conditional refresh (empty cached list + fort loaded).

## AFTER, final fix — true restart, cold start

`snap_after.json` — tick 109713, date 337-04-08, fresh=True, fetch
125 s (BEFORE was 99 s — the ~19 s refresh scan; no timeout
lengthened):

```
Dig (deep): down-stair at (92,93) into the stone below the dug room — the shallow room is dug out, so the fort digs deeper for stone. To dig, propose designate_dig with no box or mode — the harness digs this site.
```

Areas (29). Same gather line as BEFORE. The pristine fort's
shallow room is already dug out, so the derivation goes deep.

(Note: `snap_check.py` prints "Dig line in text: False" for the
deep rendering — its regex (`^\s*Dig\s*:`) does not match
`Dig (deep):`. Cosmetic; the section text above is the evidence.)

## Freshness — designate, dig, re-fetch

`designate_check.py` (10 min) + `wait_dig.py` (30 min):

1. `POST /v1/actions/designate_dig` with no box → ok; the route
   mapped the daemon's `_dig_site`. Job created:
   `CarveDownwardStaircase` id 13284 at (92,93,64), not suspended.
2. Still-paused re-fetch (`snap_fresh_designated.json`, tick
   111184, date 337-04-09): `Dig (deep): down-stair at (92,93)...`
   — unchanged. Designation alone correctly does not move the
   stage (a designated-but-undug stair still reads "floor").
3. First unpause (10 min): stair stayed `floor`. The game runs
   only ~2.5 ticks/s on this box, so 10 min was ~1471 ticks, and
   all 3 dwarves with mining labor were asleep/eating — job still
   queued, inconclusive, not a refutation.
4. Second unpause (`wait_dig.py`): stair class `floor` →
   `passage` (dug). Re-fetch (`snap_fresh.json`, tick 111844,
   date 337-04-10):
   `Dig (deep): up-stair at (92,93) one level below the deep room
   — the shallow room is dug out, so the fort digs deeper for
   stone. To dig, propose designate_dig with no box or mode — the
   harness digs this site.`
   The stage advanced down-stair → up-stair: the per-fetch
   re-derivation reads live tile classes.

No dig-now, no keystrokes anywhere: the designation went through
the gated route, the digging was done by the game itself. The game
was re-paused at the end of each wait (`paused=True` verified).

## Suite / ruff

Exact AGENTS.md offline invocation
(`.venv/bin/python -m pytest tests/ -q
--ignore-glob='tests/*_live.py' -k "not TestBriefingsLive and not
TestCatalogLive and not TestDiagnoseLive and not TestSitesLive and
not TestTasksLive and not TestWikiLive"`):

**6956 passed, 2 skipped, 13 deselected, 1519 subtests passed
in 236.27 s.** `ruff check src/ tests/` clean. New tests:
`tests/test_snapshot_dig_site_cold_cache.py` (9 tests).

## Files in this dir

- `rig_up.py`, `rig_down.py`, `load_pristine.py`,
  `verify_pristine.py`, `snap_check.py`, `state_check.py`,
  `designate_check.py`, `wait_dig.py` — rig + checks.
- `snap_before.json` — BEFORE (base code), fail-closed Dig.
- `snap_after2.json` — AFTER, warm-only fix, still fail-closed
  (poisoned cache — the evidence for layer 3).
- `snap_after.json` — AFTER, final fix, Dig (deep) section.
- `snap_fresh_designated.json` — still-paused re-fetch after
  designate (stage unchanged, as designed).
- `snap_fresh.json` — re-fetch after the stair was dug (stage
  advanced to up-stair).

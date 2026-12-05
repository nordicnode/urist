# GLM Tier 1/2 scratch proof — summary

Branch verified: `track/glm-tier1-tier2-rebased` @ `36587d2`
(10 commits, 18 files, +1495/−78). Proof branch:
`track/glm-tier1-tier2-scratch-proof`. Base for A/B:
`e520670` (merge-base), throwaway worktree `glm-proof-base`
(removed at teardown).

Fort: `region5-00243-12-18` (Udibendok), pristine restore before
each dig run; scratch DF RPC 5020, Xvfb :93, daemon HTTP 8776,
decider `rule`. Live daemon / S2 never touched.

Offline suite: **6648 passed, 2 skipped, 13 deselected, 1481
subtests passed in 215.68s**. Ruff 0.17.6: **all checks passed**.

## Item 1 — Dig gate against real tiles: PROVED

| Test | GLM | Base (e520670) |
|---|---|---|
| T0 malformed box | 400 BAD_REQUEST | 400 BAD_REQUEST |
| T1 down-stair via `dig` alias, box (2,76,50) | designated, then carved floor→passage, `verify_dig` complete | identical: carved, complete |
| T1b horizontal dig, box (3,95,50) stone | designated, then vanished, tile still stone | identical: vanished, tile still stone |
| T2 surface box (0,0,50) | **gate refusal**: "dig site refused: … entrance already at (x7, y87)", 0 designations | **no gate**: fell through to Lua "not all tiles are a valid shape for Default", 0 designations |
| T3 cavern box (16,168,35), smuggled `allow_cavern=true` | **gate refusal with the cavern reason**, 0 designations (smuggled values stripped) | transport failure: `designate_dig() got an unexpected keyword argument 'allow_cavern'`, 0 designations |
| T4a/T4b `clear` | designates then clears; surface clear never gates | identical |
| T5 smuggled `surface_z`/`allow_cavern`/`allow_new_entrance`/`enforce_gates` on valid box (5,101,50) | ok:true, designation landed (stripped) | transport failure: `designate_dig() got an unexpected keyword argument 'surface_z'`, nothing designated |

Why base has no gate on this path: on base the `dig` alias and
`designate_dig` call `designate_dig(box, mode)` directly with no
gate at all — the gate lived only in `dig_to_completion`. GLM puts
`_dig_gate` on the route with daemon-owned `surface_z` (50) and
`entrance` (7,87), and strips model-supplied gate values. The gate
function itself (`check_dig_box`) is unchanged: in-process
closed/open verdicts on the cavern box are identical on GLM and
base (closed: 3 cavern hazards, refused; open with
`allow_cavern=true`: 0 hazards, refused only on access — the
ceiling tile is solid stone, no dwarf can stand on it to dig down).

Cavern geometry on this fort: the only cavern is z24–34, x16–24 /
y152–184, unrevealed, under solid stone ceilings. A down-stair on
the ceiling tile can never satisfy the dig-proof's original
"closed refuses + `allow_cavern=true` passes" candidate test,
because the open verdict always fails on the independent access
rule. T3 was proved instead by (a) the in-process flip (cavern
hazards present closed, absent open) and (b) the HTTP smuggled-
values test above. A horizontal dig never trips §7.3 (it checks
only the tile itself, which is solid stone).

## Item 2 — `stop()` join: PROVED

- 5 graceful stops, all rc=0: dig-proof GLM 12.1s, dig-proof base
  12.1s, T3 GLM/base rc=0, stop/diary Phase A 4.1s, diary day-2
  final stop 42.1s.
- Phase A (stop with a tick in flight: resume, sleep 2s, stop):
  journal shows "graceful stop started" → "stop-time quicksave
  starting (3.0s after stop entry)" — the join delay — then the
  quicksave step; daemon pid gone; game paused after.
- Quicksave lands: dig-proof stops created new dated saves
  (`...-00244-01-12`, `...-00244-01-16`, `...-00244-01-17`).
  Phase A's quicksave was SKIPPED by design ("dated backup
  …-00244-01-17 already exists; quicksave skipped") — the dedup,
  not a failure.

## Item 3 — Diary write bounded off the tick: PROVED (with caveat)

- Unit (`glm-diary-unit.py`, `proof-diary-unit/proof.json`):
  production timeout asserted 120.0s; slow writer raises
  `TimeoutError` at the (5s) instance bound; fast writer ok;
  8 concurrent `_store_entry` calls (distinct + same-date) —
  no missing entries, bodies intact, same-date headings = 1
  (lock serializes); a late write replaces its day's gap marker
  without clobbering the next day.
- Live (`glm-stop-diary.py` Phase C + `glm-diary-day2.py`):
  a real diary write ran twice (FreeInference deepseek-v4-flash).
  Day 244-01-17: boundary crossed (tick 20553), diary.md changed
  (+460 chars). Day 244-01-18: boundary→diary.md change 100.0s
  (< 120s bound). Both landed as GAP markers, not narrative
  entries: the diary's own validator rejected the AI text
  ("claims 2 wounds but the feed says 8" / "…says 7"), journaled
  `diary_error`, and the except path wrote the marker. The tick
  did not stall (final stops 45.1s / 42.1s, rc=0, within the 60s
  planner join).
- **Caveat:** no successful narrative entry was observed live
  (2/2 failed the same wound-count validation). See Findings.

## Item 4 — Cheap checks: PARTIALLY PROVED

- GET `/v1/snapshot` read-only: **proved**. Two runs, world.db
  snapshot rows (dig/gather/stocks/status ticks) identical
  before/after, JSON unchanged. BUT the endpoint failed
  client-side on 2 of 4 GET attempts (one per run; no server-side
  error logged). Read-only is proved; responsiveness flakes —
  see Findings.
- `/v1/status` freshness: **proved**. Fresh state: all sections
  17.8s, stocks "fresh". Series: fast sections refresh every
  ~10–20s (ages 4.8–30.1s); stocks/mandates age monotonically
  while the loop is paused (27.8 → 37.8 → 47.8 → 57.8 → 67.8s)
  and flip fresh→stale at 67.8s (>60s). Per-section ages move
  independently, as designed. "Missing (never collected)" was not
  observed — the daemon collects at startup, so every section
  already had an age at the first read.
- Cancel attribution: **NOT PROVEN live**. No job was cancelled
  in any scratch run (0 journal `job_cancelled` rows, 0 bus
  cancel lines), so the per-job attribution (`_cancelled_job_names`
  / `_diff_jobs`: nameless cancels → vanished, not cancelled) ran
  only in the offline tests (commit `327ab1d`).

## Findings for the queue (pre-existing, not GLM-caused)

1. **Horizontal dig designation on the surface stone outcrop
   (3,95,50) vanishes** within ~10–15s of unpausing: no Dig job,
   no gamelog cancel, tile stays stone. Reproduced 5 times
   (GLM runs 1/2/3, no-daemon vanish test, base run) — identical
   on base, so game-side, not GLM. Down-stairs execute fine on
   the same fort. Cause still open.
2. **Diary wound-count validation fails systematically on this
   fort.** The validator (`_check_group_claims`) counts total
   wound records in the feed (7–8; only 3 dwarves are wounded),
   the AI's text claims 2 (likely new wounds / dwarves named).
   Every live entry (2/2 days) was rejected → gap markers only.
   The diary never produces a narrative entry here. Needs a look
   at what the two sides count; GLM's except path handles the
   failure correctly.
3. **GET `/v1/snapshot` intermittently fails client-side** (2/4
   attempts; 30s client timeout, no server error). Leading
   hypothesis: the handler waits behind a long collect/tick
   (planner ticks take 46–91s). Needs a look; not a GLM
   regression (endpoint predates GLM except `diff_only`).
4. **Tick-path unpause fails post-reload** (known `set_paused`
   flake, not GLM): "pause flag did not stick: wanted False, got
   True (Space fallback disabled on this path)". Planner ticks
   take 46–91s each, so the loop advances the game ~7 ticks in
   250s. Direct unpause with the Space fallback runs at ~100tps
   (used for the T1 window and the diary day drives).
5. **Scratch DF aborted once** (core dumped, pid 1444803) during
   a reload after the :96 Xvfb died; reloaded cleanly on :93.
   One-off; the :96 display was not owned by this track.
6. **`verify_dig` vacuous-pass hazard:** on an already-dug tile
   (e.g. the derived site (7,87,50), already passage) it reports
   complete without any digging. Proof scripts now record
   `tile_before` and require a designation to have landed first.
7. **Stale daemon pid file:** a daemon that fails to start (dead
   DF) leaves a zombie + `daemon.pid`, and `dfh start` then
   refuses ("daemon already running"). The dig-proof now stops
   the daemon on its timeout path; the zombie itself is harmless.

## Evidence files (all under `scratch/glm-proof/`)

- `glm-dig-proof.py`, `proof-dig-glm/proof.json` (GLM run 3),
  `proof-dig-base/proof.json` (base run)
- `glm-t3-test.py`, `proof-t3/proof-t3-glm.json`,
  `proof-t3/proof-t3-base.json`
- `glm-diary-unit.py`, `proof-diary-unit/proof.json`
- `glm-stop-diary.py`, `proof-stop-diary/proof.json`,
  `proof-stop-diary/proof.log`
- `glm-diary-day2.py`, `proof-stop-diary/proof-diary-day2.json`
- `glm-freshness-stale.py`,
  `proof-stop-diary/proof-freshness-stale.json`
- `glm-t1-watch.py`, `proof-t1-watch/proof.json`,
  `glm-vanish-test.py`, `glm-cavern-diag.py`, `glm-cavern-probe.py`,
  `glm-load.py`

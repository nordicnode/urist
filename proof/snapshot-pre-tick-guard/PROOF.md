# PROOF — snapshot-pre-tick-guard

Branch `track/snapshot-pre-tick-guard`, base `origin/main` @
`0b5f2ee`. Closes the pre-tick window found by the
snapshot-endpoint-live-proof track
(`proof/snapshot-endpoint-live-proof/PROOF.md` §4–5).

The live S2 daemon/fort and the year-run-336 stack were never
touched (Mikey's machine asleep throughout; all live work on a VM
scratch stack).

## 0. Verdict up front

**The pre-tick window is closed.** Re-running the proof track's
run A timing on a VM scratch fort: all 4 fetches at +35/+50 s
after daemon start now 503 `COLLECT_IN_PROGRESS` with the
`warming` detail in 0.0016–0.0196 s (before: 200 `fresh=true`
after a 4.5–9.0 s collect), and cache-warm lands at +82.2 s /
+84.5 s against a +81.0 s no-fetch baseline in the same run
(before: +7.4 / +11.4 / +35.8 s over that run's +70.7 s
baseline). The in-flight window still 503s (run B: 4/4, max
0.0500 s) and warm-cache latency is still ~1 ms (50/50 fetches
across both runs under 0.008 s, median ~0.001 s).

Note on the runs: the first live runs (09:22–09:34 UTC) were
against a pre-final detail shape (`{"warming": true,
"first_tick_in_flight": false}`). The pre-push self-review
caught that key as a lie in the in-flight window and dropped
it from both 503 branches, so both runs were re-done against
the final code (09:47–~10:00 UTC) after the scratch stack was
rebuilt (see §2); the tables below are the re-run. The first
run's numbers agreed with the re-run throughout (503s at
+35/+50 s, warm +79–89 s) and are superseded.

**Error-surface change (stated explicitly, per the brief):**
`GET /v1/snapshot` now 503s `COLLECT_IN_PROGRESS` with
`detail: {"warming": true}` for
any fetch while the loop is running and no tick has recorded a
snapshot yet — including the ~50 s pre-tick window, where it
used to return 200 `fresh=true` after a cold collect. The code
is unchanged (`COLLECT_IN_PROGRESS`); only the window it covers
grew, and the detail gains the `warming` key. Caller check,
verified against code (not asserted):
- `scripts/hal_decider.py`: already retries 503
  `COLLECT_IN_PROGRESS` (`RETRYABLE_SNAPSHOT_CODES`) and probes
  the lock-free prompt route first — no change needed.
- `scripts/m1_driver.py`: pre-flight guard *requires*
  `loop_paused is True` and refuses to run otherwise, so the
  gate (loop running only) never fires in driver mode — no
  change needed.
- `scripts/eval_run.py` `_anchor_loaded`: did NOT handle it —
  it fetched right after `_wait_daemon_healthy`, i.e. inside the
  warming window, and any 503 failed the anchor check and
  aborted the suite. Fixed in this track: a retryable 503 now
  waits (10 s polls, 150 s bound) instead of failing; other
  failures still fail fast. Offline tests in
  `tests/test_eval_run.py` (5 new).
- MCP `observe` (`src/dfagent_harness/mcp/tools.py`): a 503
  surfaces as an isError result quoting the daemon —
  `daemon error COLLECT_IN_PROGRESS (HTTP 503): the snapshot
  cache is still warming; retry after the first tick lands` —
  no crash, no hang, retryable by the calling agent. No change
  needed.

## 1. The fix

`src/dfagent_harness/server/routes_observe.py` (`snapshot`): the
fresh path now 503s when the loop is running and no tick has
recorded a snapshot yet — evaluated at fetch time from the cache
state itself (`_last_http_snapshot is None` and not
`_loop_paused`):

- Before: the gate was the `97aea38` flag
  (`_first_tick_in_flight`), set only once the first tick
  started (~+51–66 s after daemon start). The ~50 s window
  between daemon start and the flag was unguarded.
- After: the route-time condition covers the whole window — the
  flag is gone from `daemon.py` (init + set/clear in
  `_planner_loop` removed; the route no longer reads it). The
  condition strictly subsumes the flag: flag-True implied
  cache-None + loop-running, and a failed first tick now keeps
  the gate up until a later tick warms the cache (before, a
  failed tick dropped the flag and the next tick could be
  barged).
- A paused loop never ticks, so its fetches still proceed (the
  m1_driver decision path) via the try-acquire below. A daemon
  without the attributes (older code, test stubs) reads
  cache-None + paused, i.e. the old behaviour — the fetch
  proceeds. `?fresh=1` with a warm cache still collects
  (try-acquire guarded); `?fresh=1` with a cold cache and the
  loop running 503s like a plain fetch.
- The detail `{"warming": true}` distinguishes this branch
  from the lock-busy 503 below it (which carries an empty
  detail). It deliberately carries no `first_tick_in_flight` key:
  the route no longer knows whether the tick is in flight (the
  flag is gone), and a `false` there would lie during the
  in-flight window. The lock-busy branch lost the key for the
  same reason — a `?fresh=1` fetch landing in the second half
  of tick 1 (cache already warm, lock held) would make its old
  `false` a lie too.

`scripts/hal_decider.py`: comment only — the retryable-code
description now names the warming window.

`scripts/eval_run.py`: `_anchor_loaded` waits out a retryable
snapshot 503 (new `_retryable_snapshot_503`, same
`{"error": {"code": ...}}` shape hal_decider reads; malformed
bodies degrade to "not retryable", never a raise), 10 s polls
bounded by 150 s from entry. The warming wait is its own loop:
it does not consume the empty-text retry (one 30 s retry,
unchanged).

Tests updated for the new gate: the 4 cold-cache tests in
`tests/test_snapshot_dig_site_cold_cache.py` and
`tests/test_snapshot_gather_cold_cache.py` pinned a 200 for a
loop-running fetch with no tick recorded — that setup now 503s
at the gate, so the no-derive pin rides an explicit `?fresh=1`
past a warm snapshot cache instead (derivation caches still
cold, loop still running). Their intent is unchanged: the tick
owns the one derivation per tick.

## 2. Stack

Scratch only, production shape (loop ticking, production
intervals, diary off) — the proof track's shape, new stack:

- DF copy `~/workspace/df-agent-harness/scratch/snapshot-pre-tick-guard/df`,
  save `region2-00125-04-01` restored pristine from
  `saves-clean/region2-00125-04-01-clean`; loaded paused, date
  125-04-01, game tick 101323.
- Display `:118`, RPC 5018, HTTP 8802, state dir
  `.../scratch/snapshot-pre-tick-guard/state`.
- Daemon: this worktree's `scripts/dfh.py`, `loop_paused: false`,
  `planner_interval` 30 s (default), `diary_enabled: false`.
- Auth: Bearer token from `<state-dir>/token`.
- Stack recorded at bringup (`stack.json`: Xvfb 22181, DF 22205,
  daemon 22316) and RE-RECORDED after every daemon restart by
  the probe (run-A daemons 22797, 24012, 24979; run-B daemons
  25861, …) — the proof track's stale-pid lesson, fixed in the
  probe rather than worked around by hand.

Stack death, recorded honestly: between the first live runs and
the re-run, the whole first stack (Xvfb 71027, DF 71043, daemon
76444) was found dead at ~09:50 UTC with no shutdown line in any
log (the DF log ends mid-startup at "Resetting textures"; the
daemon's last line is its phase-5 tick-1-done at 09:34:45). In
the same window another track restarted its own stack (09:36–
09:41 UTC) and the coordinator log records a teardown-kill-by-
port merge ~01:50 PT, but no evidence names the killer — the
offline `test_teardown_scratch.py` suite was ruled out (it
spawns and kills only its own fake children on ephemeral
ports). Open observation, not a finding against any track: the
stack was rebuilt with `bringup.py` from the pristine save
(game tick back to 101323) and both runs re-done against the
final code.

Restart = SIGTERM the scratch daemon (90 s grace, then SIGKILL if
still alive), wait for the port to free (SO_REUSEADDR check),
relaunch with identical argv, state dir kept
(token/journal/store survive). The game stays loaded throughout;
only the daemon restarts, simulating a deploy.

## 3. Run A — the pre-tick window (probe.py, phases 0–2)

Phase 0 is the uncontended baseline — no snapshot fetch before
warm, prompt route polled every 2 s until 200 (cache-warm
moment). Phases 1–2 fire one snapshot fetch at +35 s and one at
+50 s after daemon start, then poll the prompt route to warm.
After warm, 10 sequential snapshot fetches for the warm-cache
latency.

| restart | fetch 1 | fetch 2 | warm at | warm lat min / med / max (s) | snapshot_tick |
|---|---|---|---|---|---|
| 0 (baseline) | — | — | +81.0 s | 0.0009 / 0.0011 / 0.0017 | 101964 |
| 1 | +36.1 s, **503 warming, 0.0155 s** | +50.1 s, **503 warming, 0.0016 s** | +82.2 s | 0.0011 / 0.0033 / 0.0074 | 102606 |
| 2 | +36.4 s, **503 warming, 0.0196 s** | +50.4 s, **503 warming, 0.0016 s** | +84.5 s | 0.0008 / 0.0010 / 0.0023 | 104539 |

Before/after (proof track's run A, same shape): before, 5 of 6
fetches at +35/+50 s returned 200 `fresh=true` after 4.5–9.0 s
collects and warm slipped +7.4 / +11.4 / +35.8 s over that run's
+70.7 s baseline. After, 4/4 fetches 503 in ≤0.0196 s and warm
lands +1.2 s / +3.5 s over this run's +81.0 s baseline — inside
the normal startup drift the proof track documents (health 200
at +24.9/+22.0/+30.4 s; tick-1 durations 54.5 s / 63.3 s /
60.1 s per the `tick 1 done` lines). The baseline itself moved
between runs (+70.7 s then vs +81.0 s now) with fort age and
startup drift; the comparison that matters is within-run,
fetches vs no-fetch baseline, and there the fetches now cost
~nothing.

Full 503 body (all four identical in shape):
`{"error": {"code": "COLLECT_IN_PROGRESS", "message": "the
snapshot cache is still warming; retry after the first tick
lands", "detail": {"warming": true}}}`.

## 4. Run B — the in-flight window, re-verified (probe2.py, phases 4–5)

Same trigger as the proof track: poll `/v1/health` every 1 s;
the moment it reports `busy=true` at offset >= +56 s while the
prompt route still 503s, fire one snapshot fetch, then a second
8 s later. Then 10 warm fetches.

| restart | fetch 1 | fetch 2 | warm | warm lat min / med / max (s) |
|---|---|---|---|---|
| 4 | +63.2 s, 503 warming, 0.0139 s | +71.2 s, 503 warming, 0.0010 s | +90.1 s | 0.0009 / 0.0012 / 0.0043 |
| 5 | +59.6 s, 503 warming, 0.0500 s | +67.7 s, 503 warming, 0.0008 s | +81.7 s | 0.0008 / 0.0009 / 0.0019 |

4/4 in-flight fetches 503 with the warming detail (the detail
carries no `first_tick_in_flight` key — the flag is gone, so the
route cannot say whether the tick is in flight; the gate is the
cache state, which is what makes the pre-tick and in-flight
windows the same branch). The slowest fail-fast observed in
either run is the phase-5 fetch 1 at 0.0500 s — still two orders
of magnitude below a cold collect. Warm times (+90.1/+81.7 s) sit
in the same band as run A's baseline (+81.0 s). Warm-cache
latency across both runs: 50/50 fetches 200 in ≤0.0074 s,
median ~0.001 s.

The prompt route failed fast throughout, as before (503
NO_SNAPSHOT in ~0.001–0.002 s at every cold-window poll).

## 5. Offline tests

New `tests/test_snapshot_pre_tick_guard.py` (4 tests) + updated
`tests/test_snapshot_first_tick_deadlock.py` (7 tests, all
passing): the gate's decision table is pinned offline — loop
running + cache empty + lock free → 503 warming, 0 collects
(the pre-tick regression; fails on the old code, which took
the free lock and collected); loop paused + cache empty → 200,
1 collect (m1_driver path); `?fresh=1` + loop running + cache
empty → 503; `?fresh=1` + warm cache + loop running → 200
fresh; warm cache + loop running → 200 cached; a daemon without
`_loop_paused` → fetch proceeds (getattr default); loop paused
+ lock held → lock-busy 503 with NO `warming` key (the two 503
branches stay distinguishable); dense fetchers + a waiting
planner thread (wedge shape) → every fetch 503s, planner
acquires at once.

`tests/test_eval_run.py`: 5 new tests for the anchor-check
warming retry — 503-then-success (sleeps [10, 10]),
non-retryable 503 fails fast, warming 503 past the 150 s
deadline fails fast, malformed 503 body fails fast (never
raises, never waits), and warming retries do not consume the
empty-text retry (sleeps [10, 30]).

Live-proven, not offline-proven: the timing itself — that a
fetch at +35/+50 s after a real daemon start hits the gate, and
that the first tick still lands on schedule with the gate up.
The gate's decision table is offline-pinned (above), but only a
real daemon + planner + game can show the window exists at
those offsets and that the tick is not delayed. That is what
§3–4 are.

Full offline suite (AGENTS.md invocation):
`.venv/bin/python -m pytest tests/ -q --ignore-glob='tests/*_live.py'
-k "not TestBriefingsLive and not TestCatalogLive and not
TestDiagnoseLive and not TestSitesLive and not TestTasksLive and
not TestWikiLive"` → **7462 passed, 2 skipped, 13 deselected,
1677 subtests passed** (2026-12-07 ~10:05 PT, ~6 min, on the
exact final code — re-run after the two detail-only changes;
the first full run caught 4 failures in the dig-site/gather
cold-cache tests, fixed by riding the no-derive pin on
`?fresh=1` past a warm snapshot cache, intent unchanged, see
§1). Ruff: `python -m ruff check src scripts tests` clean
(CI's `lint.yml` bar; `ruff format --check` is not enforced —
untouched files fail it too).

## 6. Teardown verification

- `teardown_scratch.py teardown --stack stack.json`: rc=0.
  Daemon 27548 SIGTERM, exited gracefully; DF 22205 SIGKILLed;
  Xvfb 22181 SIGTERM, exited. "stack
  'snapshot-pre-tick-guard' is DOWN (all pids gone, ports
  free)".
- `teardown_scratch.py check --stack stack.json`: rc=0, stack
  DOWN — daemon 27548, DF 22205, Xvfb 22181 all down by PID
  identity.
- Independent check after teardown: `ps -p
  27548,22205,22181` empty; ports 8802/5018 free; `:118`
  socket gone (only `:116`, the other track's stack, remains);
  no `snapshot-pre-tick-guard` processes remain.
- The stack file's recorded daemon pid was current at teardown
  (27548, phase 5's daemon) because the probe re-recorded it
  after every restart — no stale-pid survivor, no manual
  SIGTERM needed.
- The live S2 daemon/fort and the year-run-336 stack were never
  touched at any point in this track.

## 7. Files

- `proof/snapshot-pre-tick-guard/PROOF.md` (this file)
- `proof/snapshot-pre-tick-guard/SELF-REVIEW.md`
- `proof/snapshot-pre-tick-guard/bringup.py` — scratch stack
  bringup (adapted from the proof track: display :118, RPC
  5018, HTTP 8802)
- `proof/snapshot-pre-tick-guard/probe.py` — run A driver
  (phases 0–2, fixed-offset cold fetches, stack re-record after
  every restart)
- `proof/snapshot-pre-tick-guard/probe2.py` — run B driver
  (phases 4–5, busy-triggered cold fetches)
- `proof/snapshot-pre-tick-guard/results.jsonl`,
  `summary.json` — run A raw + summary
- `proof/snapshot-pre-tick-guard/results-run-b.jsonl`,
  `summary-run-b.json` — run B raw + summary
- `proof/snapshot-pre-tick-guard/daemon-restart-{0,1,2,4,5}.log`,
  `daemon.log`, `xvfb.log`, `scratch-df.log` — daemon/DF logs

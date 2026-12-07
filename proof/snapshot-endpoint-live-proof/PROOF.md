# PROOF — snapshot-endpoint-live-proof

Branch `track/snapshot-endpoint-live-proof`, base `origin/main` @
`f9222bd`. Proof-only track: no `src/` changes, no daemon changes.
Scripts: `bringup.py`, `probe.py` (run A), `probe2.py` (run B) in
this directory, plus per-restart daemon logs, `results.jsonl`,
`summary.json`, `results-run-b.jsonl`, `summary-run-b.json`.

The live S2 daemon/fort and the year-run-336 stack were never
touched (Mikey's machine asleep throughout; all live work on a VM
scratch stack).

## 0. Verdict up front

**Warm-cache: proven across 6 daemon restarts.** 60/60
authenticated `GET /v1/snapshot` fetches after cache-warm answered
200 in 0.0009–0.0565 s (median ~0.001 s) — the first deploy's
0.0018 s bar holds on every restart.

**Cold-window fail-fast: proven only in part — and the gap is a real
finding, not a footnote.** Once the planner's first tick is in
flight, the fetch 503s exactly as designed: 4/4 fetches in run B
returned 503 COLLECT_IN_PROGRESS with `first_tick_in_flight: true`
in 0.001–0.021 s, and the first tick still landed. But there is a
**~50 s pre-tick window after every daemon start in which the
protection does not engage**: a fetch arriving there takes the free
lock and runs its own fresh collect (200 `fresh=true`, 4.5–9.0 s on
this small fort), delaying cache-warm by +7 to +36 s — and one
fetch outlasted a 10 s client timeout. On a mature fort, where a
fresh collect is 30–40 s+, the same fetch would hold the lock for
the whole cold collect while the planner starves: the same shape as
the Dec 6 deadlock the `97aea38` fix was meant to close, except the
fix only covers the post-flag window. Recorded with reproduction
below; **not fixed in this track** (brief constraint). The
hal-decider worker is unaffected in practice — it polls the
lock-free prompt route first and only fetches after 200 — so there
is no live-loop impact today; the exposure is any caller that
fetches `/v1/snapshot` directly during a restart.

## 1. Stack

Scratch only, production shape (loop ticking, production
intervals, diary off):

- DF copy `~/workspace/df-agent-harness/scratch/snapshot-endpoint-live-proof/df`,
  save `region2-00125-04-01` restored pristine from
  `saves-clean/region2-00125-04-01-clean`; loaded paused, date
  125-04-01, game tick 101323.
- Display `:114`, RPC 5014, HTTP 8799, state dir
  `.../scratch/snapshot-endpoint-live-proof/state`.
- Daemon: this worktree's `scripts/dfh.py`, `loop_paused: false`,
  `planner_interval` 30 s (default), `diary_enabled: false`.
- Auth: Bearer token from `<state-dir>/token` — the same token the
  decider worker reads.
- Stack recorded at bringup (`stack.json`: Xvfb 45775, DF 45803,
  daemon 45935); teardown verified at the end (see §6).

Restart = SIGTERM the scratch daemon (90 s grace, then SIGKILL if
still alive), wait for the port to free, relaunch with identical
argv, state dir kept (token/journal/store survive). The game stays
loaded throughout; only the daemon restarts, simulating a deploy.

## 2. Method

Run A (`probe.py`, phases 0–3): phase 0 is the uncontended
baseline — no snapshot fetch before warm, prompt route polled every
2 s until 200 (cache-warm moment). Phases 1–3 fire one snapshot
fetch at +35 s and one at +50 s after daemon start (the first tick
starts at ~+30 s by the `planner_interval` wait — or so I assumed;
see §4 for why that assumption was wrong), then poll the prompt
route to warm. After warm, 10 sequential snapshot fetches for the
warm-cache latency.

Run B (`probe2.py`, phases 4–5): targets the in-flight window the
`97aea38` flag covers. Polls `/v1/health` every 1 s; the moment it
reports `busy=true` at offset >= +56 s (the tick holds `rpc_lock`
for its whole body) while the prompt route still 503s, fires one
snapshot fetch, then a second 8 s later. Then 10 warm fetches.

Cache-warm = first 200 on `GET /v1/decider/prompt` (lock-free pure
cache read; 503 NO_SNAPSHOT while empty). The tick's snapshot is
recorded mid-tick, so warm lands ~20 s before the tick-1-done log
line; "first tick lands" below means the cache warmed on the
tick's snapshot, with the tick-1-done line as corroboration.

Probe bugs found and fixed mid-run (attempt 1, superseded — its
phase-0 numbers, warm 77.2 s / lat 0.0008/0.0009/0.0011 s, are NOT
used as evidence): (a) `port_free()` bound without `SO_REUSEADDR`,
so TIME_WAIT sockets from the dead daemon blocked relaunch
("port 8799 never freed"); (b) the 30 s SIGTERM grace SIGKILLed a
daemon mid-tick-1 (tick 1 ran 52 s). Fixed: `SO_REUSEADDR` on the
port check, 90 s grace. Also: the `daemon` subcommand does not
write `daemon.pid`, so the probe finds the daemon pid by cmdline
match.

## 3. Warm-cache latency (the pass)

10 sequential authenticated fetches per restart, after warm. All
200, `fresh=false`, `loop_tick=1`.

| restart | warm at | lat min / med / max (s) | snapshot_tick |
|---|---|---|---|
| 0 (baseline) | +70.7 s | 0.0009 / 0.0010 / 0.0013 | 102602 |
| 1 | +78.1 s | 0.0010 / 0.0011 / 0.0013 | 103980 |
| 2 | +82.1 s | 0.0014 / 0.0027 / 0.0051 | 106853 |
| 3 | +106.5 s | 0.0011 / 0.0046 / 0.0565 | 107530 |
| 4 | +80.8 s | 0.0009 / 0.0013 / 0.0038 | 111054 |
| 5 | +90.9 s | 0.0009 / 0.0010 / 0.0012 | 112755 |

60/60 fetches under 0.06 s; the slowest single fetch (0.0565 s,
restart 3) landed in the wake of the barging collect in §4.
Median across all restarts ~0.001 s. The endpoint answers fast
after every restart; nothing here needed tuning to pass.

## 4. Cold-window behaviour (the finding)

### 4.1 The pre-tick window: fetches barge, no 503

Daemon-start timeline per restart (from the daemon logs):
process start → ~21–36 s startup (`running`, `_warm_areas`,
server up) → planner thread starts → 30 s wait → `_pause_guard()`
→ `_first_tick_in_flight = True` → tick body (collect, snapshot
recorded mid-tick = warm) → tick done. The flag is therefore set
only ~+51–66 s after daemon start — not ~+30 s as run A assumed.

Run A fetches at +35 s / +50 s landed in that pre-flag window.
Five of six took the free lock and ran their own fresh collect:

| restart | fetch 1 | fetch 2 |
|---|---|---|
| 1 | +43.4 s, 200 `fresh=true`, 6.83 s (started ~+36.6 s) | +56.0 s, 200 `fresh=true`, 4.55 s (started ~+51.4 s) |
| 2 | +44.9 s, 200 `fresh=true`, 9.03 s (started ~+35.9 s) | +56.0 s, 200 `fresh=true`, 5.10 s (started ~+50.9 s) |
| 3 | +36.1 s, **503 COLLECT_IN_PROGRESS, 0.0139 s**, detail `first_tick_in_flight: false` ("a snapshot collect is already in flight") | **client TimeoutError at +60.1 s (10.01 s)** — started +50.1 s, took the lock, server-side collect kept running after the client gave up |

Tick-1 timing (daemon log `tick 1 done` minus its duration) shows
the barge directly: baseline tick 1 ran ~+50.6 s (43.6 s long);
restart 1 ~+56 s (59.0 s); restart 2 ~+56 s (48.2 s); restart 3
~+60.3 s (62.7 s). The fetch's collect holds `rpc_lock`, the
tick's `pause_rpc_lock` waits behind it, and cache-warm slips:
**+70.7 s baseline → +78.1 s (+7.4), +82.1 s (+11.4),
+106.5 s (+35.8)** across restarts 1–3. The delay grows as the
fort grows (fetch collects: 6.8 → 9.0 s) — on a mature fort a
fresh collect is 30–40 s+, so the same fetch would cost the first
tick that much.

Restart 3 fetch 2 is the sharpest instance: it neither failed
fast nor returned — a 10 s client timeout, and its server-side
collect still held the lock when the tick started, pushing warm
to +106.5 s. (The old 30 s decider timeout would have died on
the same shape of fetch on a mature fort.)

The one 503 in run A (restart 3 fetch 1) came from the *lock-busy*
branch, not the flag: some startup collect held the lock at +35 s
(holder not identified in the logs — not the first tick, flag
`false`). It failed fast in 14 ms, correctly.

### 4.2 The in-flight window: 503 works exactly as designed

Run B, both restarts, both fetches — 4/4:

| restart | fetch 1 | fetch 2 | warm |
|---|---|---|---|
| 4 | +57.9 s, 503, `first_tick_in_flight: true`, 0.0211 s | +69.9 s, 503, flag `true`, 0.0034 s | +80.8 s |
| 5 | +66.7 s, 503, flag `true`, 0.0174 s | +79.7 s, 503, flag `true`, 0.0010 s | +90.9 s |

Message: "the planner's first tick is warming the snapshot cache;
retry after the first tick lands". A 503 holds no lock, so it
cannot delay the tick: restarts 4–5 warm at +80.8/+90.9 s, and
the excess over the +70.7 s baseline tracks the slower daemon
startups that run (health 200 at +27.2/+36.1 s vs +20.7 s
baseline), not the fetches — tick 1 ran ~+57 s (51.3 s long) and
~+66 s (38.2 s) respectively, i.e. the fetches arrived after the
flag was set and the tick was already in flight.

### 4.3 The prompt route: fail-fast throughout

`GET /v1/decider/prompt` answered 503 NO_SNAPSHOT in ~0.001–0.002 s
at every cold-window poll in all six restarts (e.g. restart 0:
0.0011/0.0018/0.0016 s at +20.7/+22.7/+24.7 s). It never takes
`rpc_lock`, never triggers a collect, never barges. The
hal-decider worker's probe-first design is safe on this stack.

## 5. What is owed next (not fixed here)

**Defect (recorded, reproduction above): the snapshot route's
fail-fast does not cover the ~50 s window between daemon start
and the first tick's flag.** A fetch in that window runs its own
cold collect and delays the first tick by about the collect
duration — the Dec 6 deadlock shape, narrowed to the pre-tick
window. Suggested fix direction for the coordinator's fix track:
set a warming flag at daemon/planner-thread start that the
snapshot route 503s on until the first tick's flag takes over
(or: 503 whenever `_last_http_snapshot is None` and the loop is
running and no tick has ever landed). Repro: restart the scratch
daemon per §1, `GET /v1/snapshot` (authenticated) at +35 s and
+50 s after start — expect 200 `fresh=true` after a multi-second
collect instead of 503, and cache-warm measurably later than the
no-fetch baseline. The fix track should re-run this proof's run A
timing and show 503s at +35/+50 s with warm ≈ baseline.

Also noted, not a defect: daemon startup slowed across the run
(health 200: +20.7 → +22.6 → +23.9 → +26.1 → +27.2 → +36.1 s;
tick-1 durations 43.6 → 59.0 → 48.2 → 62.7 → 51.3 → 38.2 s)
while the fort played on (snapshot tick 102602 → 112755). Warm
times drift with it; endpoint latencies do not.

## 6. Teardown verification

- `teardown_scratch.py teardown --stack stack.json` killed DF
  45803 and Xvfb 45775 but returned rc=1: "http port 8799 STILL
  LISTENING". Cause: the stack file records the bringup daemon pid
  (45935), and the probe had restarted the daemon 6 times since —
  the live daemon was pid 54876, which teardown does not know.
  I SIGTERMed 54876 by hand after verifying its cmdline was this
  stack's daemon (`dfh.py daemon --port 8799 ... --state-dir
  .../snapshot-endpoint-live-proof/state`); it exited in 2 s.
- `teardown_scratch.py check --stack stack.json`: **rc=0, stack
  DOWN** (daemon 45935, DF 45803, Xvfb 45775 all down). Ports
  8799/5014 free, `:114` socket gone, no `snapshot-endpoint`
  processes remain.
- Lesson for the coordinator: a track that restarts its daemon
  should re-record the stack (or teardown should kill by the
  recorded port's listener as well as by pid) — the check *did*
  catch the survivor via the port, which is how it was found.

## 7. Files

- `proof/snapshot-endpoint-live-proof/PROOF.md` (this file)
- `proof/snapshot-endpoint-live-proof/SELF-REVIEW.md`
- `proof/snapshot-endpoint-live-proof/bringup.py` — scratch stack
  bringup/teardown (adapted from the hal-decider-worker-timeout
  track: display :114, RPC 5014, HTTP 8799)
- `proof/snapshot-endpoint-live-proof/probe.py` — run A driver
  (phases 0–3, fixed-offset cold fetches)
- `proof/snapshot-endpoint-live-proof/probe2.py` — run B driver
  (phases 4–5, busy-triggered cold fetches)
- `proof/snapshot-endpoint-live-proof/results.jsonl`,
  `summary.json` — run A raw + summary
- `proof/snapshot-endpoint-live-proof/results-run-b.jsonl`,
  `summary-run-b.json` — run B raw + summary
- `proof/snapshot-endpoint-live-proof/daemon-restart-{0..5}.log`,
  `daemon-relaunch-manual.log`, `daemon.log`, `xvfb.log`,
  `scratch-df.log`, `offline-tests.log` — daemon/DF logs

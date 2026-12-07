# PROOF — hal-decider-worker-timeout

Branch `track/hal-decider-worker-timeout`, base `origin/main` @ `2bfdb3f`
(rebased; tip `cbecc55`). Worker-side only: `scripts/hal_decider.py`
+ `tests/test_hal_decider.py`. No daemon code, no new endpoints, no
provider traffic. The live S2 daemon/fort were never touched (Mikey's
desktop asleep throughout; all live work on a VM scratch stack).

## 0. Verdict up front

**The visit no longer dies in the post-restart cold window — and it
does so without becoming the racer that wedges the daemon.** The
worker's fetch polls the lock-free `/v1/decider/prompt` (503
NO_SNAPSHOT while the snapshot cache is empty, never takes rpc_lock,
never triggers a collect) and only then fetches the snapshot, with
the per-attempt timeout raised 30 s → 120 s and the whole fetch
phase bounded to 240 s. Live on scratch: the old worker failed in
0.8 s (503 COLLECT_IN_PROGRESS, rc=1, nothing posted); the new
worker waited 86.5 s through the cold window and succeeded (rc=0,
snapshot tick 102634, loop_tick 1) — while the cache warmed at
+90.2 s, identical to the +91.5 s no-fetch baseline, so the polling
added no delay to the first tick.

## 1. The hole (from the brief + the coordinator log)

2026-12-06 ~11:04 and ~11:08 PT, both decider-cron visits timed out
on GET /v1/snapshot (30 s timeout) and posted nothing; the loop went
rule-only until the cache warmed. Diagnosis (~11:18 PT): after a
daemon restart the first post-restart tick is a cold collect taking
minutes — resume 19:03:28 UTC → first decisions 19:14:27 UTC
(~11 min); the snapshot cache itself warmed ~19:10:30 (~7 min).
A second incident the same day (~11:34 PT) matters for the design:
two restarts deadlocked with snapshot fetches racing the first cold
collect, and a restart with the decider cron disabled recovered
cleanly — the fetch was the racer. The deadlock track has since
merged the daemon-side fix (`97aea38`: the snapshot route's fresh
path 503s COLLECT_IN_PROGRESS instead of queueing on rpc_lock, and
the planner's first tick sets `_first_tick_in_flight`), so a
cold-window fetch now fails fast with a 503 instead of hanging —
which means merely raising the timeout would NOT have fixed the
visit: the old code dies on the first 503. The worker must retry
on the retryable 503s, and must not itself trigger a cold collect.

## 2. The fix

`scripts/hal_decider.py` only.

- **Prompt probe first.** `_fetch_context` polls `GET
  /v1/decider/prompt` before ever touching the snapshot. The
  prompt route is a pure cache read (`routes_decider.py`: reads
  `_last_http_snapshot`, no rpc_lock, no collect, no RPC) that
  503s NO_SNAPSHOT while the cache is empty — so polling it can
  never barge ahead of the planner's first cold collect the way
  a snapshot fetch can (a snapshot fetch in the ~30 s window
  before the first tick starts takes the free lock and runs its
  own cold collect, minutes on a mature fort, while the planner
  starves behind it; the deadlock track's fixproof1 shows
  fetchers doing exactly that, ~3.5–11.1 s each on scratch).
  The probe's 200 response IS the prompt the visit needs — no
  wasted work. Once it answers 200 the cache is warm and the
  snapshot fetch takes the cached path (~2 ms live).
- **Raised snapshot timeout: 30 s → 120 s** (`SNAPSHOT_TIMEOUT_S`).
  Grounded, not guessed: a fresh collect takes 30–40 s on a
  mature fort (scratch 2026-12-05, `routes_observe.py` comment)
  — the old 30 s timed out on 18 of 20 attempts there — so 120 s
  is 3x headroom. It deliberately does NOT cover a cold collect
  (minutes live): the prompt probe waits the cold window out
  instead of sitting in a collect.
- **Bounded fetch budget: 240 s** (`FETCH_BUDGET_S`). Grounded in
  the measured live cold window (daemon resume → warm cache):
  ~4 min (deploy 2026-12-06 ~10:45 PT: resume 18:42:14 UTC, first
  decisions ~18:46) to ~7 min (crash recovery ~11:18 PT: resume
  19:03:28 UTC, cache warm ~19:10:30). 240 s covers a visit
  landing in the last 4 min of the window; a longer window costs
  at most one missed visit (the next 5-min visit retries).
  Per-attempt timeouts are capped by the remaining budget
  (snapshot floor 5 s), so the phase cannot overshoot the budget
  by more than one attempt's timeout. 240 s fetch + the 30 s
  post + seconds for prompt/journal stays inside the 300 s cron
  cadence, so the CLI's own blocking never pushes a visit past
  the next tick. Cron overlap checked first: the `urist-hal-decider`
  cron is a 5-min interval job with `timeout_secs: 900` (verified
  via `cron.view`); recurring jobs keep the newest queued
  occurrence, and the 900 s timeout bounds any single visit — a
  240 s fetch budget fits inside both.
- **Retry vs fail-fast.** Retryable inside the budget: 503
  NO_SNAPSHOT (prompt), 503 COLLECT_IN_PROGRESS (snapshot), and
  timeouts on either call (a timeout means the server is busy
  collecting, not down). Fail fast at once: connection refused
  (daemon down — no retry, the visit dies in <1 s), 401,
  CATALOG_INCOMPLETE, and any other HTTP error. Budget
  exhaustion exits 1 with a message naming the cold cache and
  the next visit; the loop keeps playing rule-only meanwhile.
- **Post unchanged.** The decision POST and the journal guard
  keep the 30 s timeout; the longer wait applies to the snapshot
  fetch only. The journal guard's fail-open behaviour is
  preserved (`FetchError` replaces `SystemExit` from `_request`;
  every fail-fast path raises `SystemExit(str(exc))` with the
  exact legacy message, so the CLI's observable output and exit
  codes are unchanged on all non-retry paths).
- **New error type.** `_request` raises `FetchError(kind, message,
  code, status)` instead of `SystemExit`; `kind` is `http` /
  `timeout` / `connection_refused` / `unreachable`, `code` is the
  daemon error code parsed from the `{"error": {"code": ...}}`
  body (None when the body is not that shape — an unidentifiable
  503 fails fast rather than retrying blind).

## 3. Live proof (VM scratch stack, :112 / RPC 5012 / HTTP 8798)

Stack: `proof/hal-decider-worker-timeout/bringup.py` — Xvfb :112,
DF copy of `third_party/df_47_05` with `remote-server.json` port
5012, pristine `region2-00125-04-01` restored from `saves-clean`,
daemon on 8798 with `loop_paused: false` (the loop must tick so
the first tick warms the cache), diary off, production intervals.
Recorded with `teardown_scratch.py record` at startup
(`scratch/hal-decider-worker-timeout/stack.json`).

Rig: `proof/hal-decider-worker-timeout/live_proof.py` — restarts
the scratch daemon (cold cache), starts the worker fetch inside
the cold window, and samples `/v1/decider/prompt` (cache warmth)
+ `/v1/journal` (first decision) every 5 s. Timelines in
`live-proof-<mode>.jsonl`, summaries in
`live-proof-<mode>.summary.json`.

### 3a. Old worker (control, origin/main code) — fails in 0.8 s

Daemon restarted 07:34:55, HTTP listening +4.0 s, old fetch at
+35.0 s (the first-tick flag window):

| fetch | rc | elapsed | stderr |
|---|---|---|---|
| old `fetch` | 1 | 0.8 s | `GET http://127.0.0.1:8798/v1/snapshot -> HTTP 503: {"error": {"code": "COLLECT_IN_PROGRESS", "message": "a snapshot collect is already in flight; retry shortly", "detail": {"first_tick_in_flight": false}}}` |

Nothing posted; the visit was lost. (The 503 came from the
try-acquire path — a collect already in flight — not the flag
path; the retry logic handles both with the same code.)

### 3b. New worker — waits 86.5 s, succeeds

Daemon restarted 07:36:20, HTTP listening +1.5 s, new fetch at
+5.0 s:

| fetch | rc | elapsed | snapshot_tick | loop_tick |
|---|---|---|---|---|
| new `fetch` | 0 | 86.5 s | 102634 | 1 |

Timeline (`live-proof-new.jsonl`): prompt probes PROBE_FAILED
until +20 s (the HTTP server listens at +1.5 s but does not
answer requests until ~+30 s — the daemon is still starting;
those attempts time out and are retried, per design), then 503
NO_SNAPSHOT from +35.1 s to +85.2 s, then 200 at +90.2 s; the
first new journal decision (id 8, baseline id 7) lands in the
same +90.2 s sample. stderr empty.

### 3c. No-barge: polling adds no delay to the first tick

Probe-only baseline (same rig, daemon restarted, NO worker
fetch — only the lock-free prober): cache warm at **+91.5 s**
(`live-proof-probe-only.jsonl`). With the new worker polling:
**+90.2 s**. Identical within the 5 s sampling resolution —
the worker's polling did not delay the first tick or the cache
warm, unlike the pre-fix dense fetchers (first decision +120 s
under contention vs +50 s uncontended). The first tick itself
is slow on this fort (57.8 s for daemon 46308's tick 1, 97.4 s
for the first daemon's tick 1) — that is the uncontended tick
cost, not a fetch effect.

### 3d. Connection refused fails fast (live)

`fetch --daemon-url http://127.0.0.1:9` (nothing listening):
rc=1 in 0.9 s wall (0.49 s for the process in a second run),
stderr `hal_decider: GET http://127.0.0.1:9/v1/decider/prompt
failed: <urlopen error [Errno 111] Connection refused> (daemon
down — failing fast, no retry)`, stdout empty. The 240 s budget
is not waited out.

### 3e. What live proof does NOT cover (honest gaps)

- **The 120 s per-attempt timeout is proven by stub, not live:**
  a warm fresh collect on this scratch fort is ~4 s, far under
  30 s, so no live collect can distinguish 30 s from 120 s.
  The behavioural proof is the offline 31 s slow-collect CLI
  test (§4), which fails on the old code. The 120 s value
  itself is grounded in the measured 30–40 s warm collect
  (scratch 2026-12-05), not in a live run of this track.
- **Scale:** the scratch cold window is ~90 s; live S2's is
  ~4–7 min. The mechanism is identical (prompt 503 → wait →
  200), the scale differs. A 7-min live window still costs at
  most one missed visit (a visit landing in its first ~3 min
  exhausts the 240 s budget and exits; the next 5-min visit
  succeeds).
- **The pre-first-tick barge window is avoided, not closed
  server-side:** the worker never sends a snapshot fetch while
  the cache is unproven-warm, so it cannot trigger a cold
  collect itself. If the daemon restarts in the milliseconds
  between the prompt 200 and the snapshot fetch, that fetch
  takes the fresh path and could barge — the 120 s timeout
  bounds the worker's wait and the retry loop re-probes the
  prompt before retrying. Residual, ~ms-wide, named.

## 4. Offline tests

9 new tests in `tests/test_hal_decider.py::TestFetchRetry`
(scripted stub daemon — a threaded `http.server` serving
per-path `(status, payload, delay)` scripts with bearer auth;
fake clock for the wait loop):

1. warm fetch succeeds first try (1 prompt + 1 snapshot call);
2. cold prompt (3x NO_SNAPSHOT) waits then succeeds — 4 prompt
   calls, 1 snapshot call, sleeps exactly `[10, 10, 10]`;
3. snapshot 503 COLLECT_IN_PROGRESS x2 retries then succeeds;
4. prompt timeout retries (0.6 s stall vs 0.2 s attempt timeout);
5. connection refused fails fast — wall time < 10 s, message
   names daemon-down;
6. persistently cold exhausts the budget — "still cold", "next
   visit", attempts bounded, fake clock reaches the budget;
7. non-retryable 503 CATALOG_INCOMPLETE fails fast, 1 attempt,
   no sleeps;
8. timeouts pinned by the kwarg urlopen receives: prompt 30,
   snapshot 120, journal 30, post 30;
9. **slow-collect CLI test (31 s):** the stub's snapshot answers
   after a 31 s collect and the real CLI `fetch` succeeds
   (elapsed 31–60 s). The old code would exit 1 at ~30 s.

Mutation check: test 9 **fails on the old code** (verified by
`git stash push -- scripts/hal_decider.py`, 1 failed in 31.34 s,
then `git stash pop` — fix restored, diff intact).

Full offline suite (exact AGENTS.md invocation) + ruff, stack
down: **7435 passed, 2 skipped, 13 deselected, 1637 subtests
passed in 360.60s; `ruff check src scripts tests` — All checks
passed!** The single teardown failure from the two stack-up runs
is gone with the stack down, confirming the §5 collision diagnosis.

## 5. Suite-collision note (for the gate record)

`tests/test_teardown_scratch.py::TestEndToEnd::test_teardown_stops_all_three`
uses http_port **8798** for its fake daemon stack. Two full-suite
runs with this track's scratch daemon up on 8798 both failed on
exactly that one test (7434 passed, 1 failed, 2 skipped, 13
deselected, 1637 subtests; ruff clean) — the test's post-teardown
`check` sees 8798 still bound by the scratch daemon and reports
the stack up. The same collision was reported by the
labor-token-guard track's suite re-run while this daemon was up.
It is an environment collision, not a code regression: the fix is
to run the suite with the scratch stack down (this track's stack
was torn down for the final suite run; see §6). The daemon
listener is gone now, so the collision should not recur.

## 6. Teardown verification

- The runtime restart at ~23:42 PT 2026-12-06 killed all VM
  processes including the first scratch stack (daemon 47726,
  DF 45115, Xvfb 45101 — all confirmed gone by PID/port check).
  The stack was rebuilt from the recorded state
  (`bringup.py`, 07:46:23–07:47:42): DF 6648, daemon 7161 on
  8798, Xvfb 6603 on :112, `BRINGUP-OK`, daemon healthy
  (`df_reachable: true`, DF 0.47.05 / DFHack 0.47.05-r8),
  stack re-recorded.
- After the live proof, the rebuilt stack was torn down with
  the sanctioned helper:
  `teardown_scratch.py teardown --stack
  ~/workspace/df-agent-harness/scratch/hal-decider-worker-timeout/stack.json`
  → rc=0: daemon 7161 SIGTERM (exited gracefully), DF 6648
  SIGKILLed, Xvfb 6603 SIGTERM (exited); `teardown_scratch.py
  check` → rc=0 (all three PIDs down, port 8798 free, :112
  socket gone). The stack is DOWN at handoff — the merge-gate
  condition. The 3 GB DF copy and state dir remain on disk
  under `scratch/hal-decider-worker-timeout/` (teardown never
  deletes files); `bringup.py` re-raises the stack in ~2 min
  if the coordinator wants it up again.
- Final suite (stack down): **7435 passed, 2 skipped, 13
  deselected, 1637 subtests passed in 360.60s; ruff clean**
  (§4) — the teardown e2e test passes with 8798 free.

## 7. Files

- `scripts/hal_decider.py` — the fix (+227/−18 in the commit).
- `tests/test_hal_decider.py` — 9 new `TestFetchRetry` tests.
- `proof/hal-decider-worker-timeout/PROOF.md` (this file).
- `proof/hal-decider-worker-timeout/bringup.py` — scratch stack
  bring-up/tear-down (adapted from the year-run-save-strategy
  recipe, VM paths, :112/5012/8798).
- `proof/hal-decider-worker-timeout/live_proof.py` — restart +
  fetch + prober rig (modes `--old` / `--new` / `--probe-only`).
- `proof/hal-decider-worker-timeout/live-proof-{old,new,probe-only}.jsonl`
  + `.summary.json` — the three live runs.
- `proof/hal-decider-worker-timeout/daemon.log`,
  `daemon-restart.log`, `xvfb.log`, `scratch-df.log` — stack logs.
- `SELF-REVIEW.md` — pre-push self-review gate (in the worktree
  root, as the track convention has it).
- Scratch state (not committed): `~/workspace/df-agent-harness/
  scratch/hal-decider-worker-timeout/` (df copy, state dir,
  stack.json).

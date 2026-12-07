# SELF-REVIEW — snapshot-pre-tick-guard

Pre-push self-review gate (standing rule): re-read the full diff
as a critic, not as the author. 2026-12-07 ~10:05 PT, branch
`track/snapshot-pre-tick-guard`, base `origin/main` @ `0b5f2ee`.

## 1. `src/dfagent_harness/server/routes_observe.py` — the gate

- The condition is the fix: `cache is None and loop running`
  evaluated at fetch time. It subsumes the old flag (flag-True
  implied cache-None + loop-running) and covers the pre-tick
  window the flag missed. Verified against the daemon: the
  planner thread waits one interval before the first tick, so
  the flag could only ever land ~+51–66 s; the route-time check
  has no such gap.
- `getattr(..., "_loop_paused", True)`: the default matters.
  A real daemon always sets the attribute in `__init__`, so the
  default only fires for stubs/older code — and it preserves
  their old behaviour (fetch proceeds). Checked: the
  `TestSnapshotLoopWarnings` stubs in `test_server.py` have no
  `_loop_paused` and expect 200s; they pass.
- `getattr(..., "_last_http_snapshot", None) is None`: a stub
  with a non-dict non-None value would skip the gate, but the
  cached path already requires a dict, and the real daemon only
  ever assigns a dict or None (assigned once, in
  `_record_snapshot`, never cleared). Acceptable.
- Error path ends right: 503 `COLLECT_IN_PROGRESS`, retryable,
  no lock taken, no collect started. `?fresh=1` + cold cache +
  loop running also 503s (same gate, after the cached-path
  skip) — intended, pinned by test.
- **Finding (fixed during review):** the warming detail first
  shipped `{"warming": true, "first_tick_in_flight": false}`.
  That `false` is a lie in the in-flight window (the tick IS in
  flight there). The route no longer knows whether the tick is
  in flight — the flag is gone — so the key was dropped:
  `{"warming": true}` only. Same reasoning removed the key
  from the lock-busy branch (a `?fresh=1` fetch in the second
  half of tick 1, cache warm, lock held, would make its old
  `false` a lie too); its detail is now `{}`. The two branches
  stay distinguishable (warming vs empty). Live proof was
  re-run against the final code after this change.
- No new input is parsed here; the gate reads daemon-owned
  state only. No malformed-input table applies.

## 2. `src/dfagent_harness/daemon.py` — flag removal

- `_first_tick_in_flight` removed at all three sites (init,
  set, clear). No other reader existed (grep: only the route
  read it). The `_planner_loop` try/except structure is intact
  — the inner try/finally is gone with the flag, the `with`
  block sits directly in the outer try, syntax verified and
  ticks proven live (tick 1 landed in all 5 re-run phases).
- A failed first tick now keeps the gate up until a later tick
  warms the cache. Before, a failed tick dropped the flag and
  the next tick could be barged. This is strictly better, and
  it matches the prompt route, which 503s until the cache
  warms anyway.
- Comment in `_planner_loop` points at the route + this
  proof. No stale comment left: the old flag comment block is
  gone with the attribute.

## 3. `scripts/eval_run.py` — anchor-check warming retry

- **Finding (the one real knock-on):** `_anchor_loaded`
  fetches right after `_wait_daemon_healthy` — inside the
  warming window — and any 503 used to fail the anchor check
  and abort the suite. Before this fix that fetch usually
  returned a slow 200 (fresh collect); after it, it would
  always 503. Verified against the unit file: the daemon stops
  with the DF unit on restart and comes back via the target or
  the watcher, so the check does run against a fresh daemon.
  Fixed here, not left for the coordinator: a retryable 503
  waits (10 s polls, 150 s bound from entry).
- `_retryable_snapshot_503`: type-checked at every step
  (`HTTPError` → 503 → JSON dict → `error` dict → code).
  Malformed body degrades to "not retryable", never a raise
  (pinned by test). `exc.read()` on an `HTTPError` with
  `fp=None` raises `AttributeError` inside the try — caught,
  returns False. Correct.
- The `while True` + `attempts` restructure preserves the
  empty-text semantics exactly (first empty → sleep 30 →
  retry; second empty → False) — pinned by the
  "does not consume" test. Warming retries do not touch the
  counter.
- Bound check: health at +21–36 s, warm at ~+80 s (worst
  observed +106 s pre-fix under barge; uncontended ~+90 s),
  so from entry the wait is at most ~85 s; 150 s covers it
  with margin, and a daemon that never warms fails fast after
  it instead of waiting forever (pinned by test).
- No other `_anchor_loaded` behaviour changed: non-retryable
  errors, empty-after-retry, and the anchor assertions are
  untouched.

## 4. `scripts/hal_decider.py` — comment only

- The retryable-code comment now names the warming window.
  No code change: `RETRYABLE_SNAPSHOT_CODES` already contains
  `COLLECT_IN_PROGRESS` and the worker probes the prompt route
  first. Verified, not asserted.

## 5. Callers checked (error-surface change)

- hal_decider: handles 503 (above). m1_driver: pre-flight
  guard requires `loop_paused is True`, so the gate never
  fires in driver mode. MCP `observe`: 503 surfaces as an
  isError result quoting the daemon code + message
  (`_daemon_error_text`), no crash, retryable. fort_watch:
  comments only, no fetch. eval_run: fixed (see §3). All
  direct `/v1/snapshot` fetchers in `scripts/` + `src/`
  enumerated by grep; nothing else fetches it.

## 6. Tests

- New `tests/test_snapshot_pre_tick_guard.py` (4 tests): the
  gate's decision table — `?fresh=1` cannot barge, bare daemon
  proceeds (getattr default), warm + `?fresh=1` collects,
  lock-busy 503 has an empty detail. All pass.
- Updated `tests/test_snapshot_first_tick_deadlock.py` (7
  tests): flag references removed, docstrings reworded to the
  route-time gate, `test_empty_cache_lock_free_collects`
  became the paused-loop test (the old setup now 503s by
  design). All pass.
- Updated dig-site/gather cold-cache tests (4 tests): the
  loop-running no-derive pin rides `?fresh=1` past a warm
  snapshot cache — the only fetch shape that reaches the fresh
  path while the loop runs. Intent unchanged (tick owns the
  derivation). All pass.
- New `tests/test_eval_run.py` (5 tests): warming retry,
  non-retryable fails fast, deadline fails fast, malformed body
  fails fast, warming does not consume the empty-text retry.
  All pass.
- **Finding (fixed during review):** the deadlock test 2
  docstring still described the lock-busy mechanism, but the
  warming gate fires first in that setup. Docstring corrected
  to name the gate and point at the pre-tick file for the
  lock-busy pin.
- Accepted duplication: the dig/gather/pre-tick/deadlock test
  files each carry their own `_CaptureHandler`/`_StubDaemon`/
  route-patch harness. That is the established pattern in
  these files (each is self-contained); unifying them would
  churn four files for no behaviour gain.
- No new public endpoint, so the "offline test hits it" rule
  is satisfied by the route-level tests above.

## 7. Proof scripts + docs

- `proof/snapshot-pre-tick-guard/{bringup,probe,probe2}.py`:
  adapted from the proof track (new display/ports, phases
  0–2 + 4–5, stack re-record after every restart — the probe
  now calls `teardown_scratch.py record` with the new daemon
  pid, closing the stale-pid class the proof track hit by
  hand). The re-record reads `stack["pids"]["df"]` /
  `["xvfb"]` — matches the recorded schema (verified).
- Old proof docs (`proof/planner-first-tick-deadlock/`,
  `proof/hal-decider-worker-timeout/`) still describe the flag
  — frozen historical records, correctly not edited.
- `docs/` has no mention of the flag or the 503 (grep) — no
  doc update owed.

## 8. Verification summary

- Full offline suite (AGENTS.md invocation): 7462 passed, 2
  skipped, 13 deselected, 1677 subtests — on the exact final
  code (re-run after the two detail-only changes).
- Ruff: `python -m ruff check src scripts tests` clean.
  (`ruff format --check` is not enforced; untouched files
  fail it too.)
- Live: run A + run B re-run against the final code (PROOF.md
  §3–4): 4/4 pre-tick 503s, 4/4 in-flight 503s, warm ≈
  baseline, warm latency ~1 ms.
- Teardown: `teardown_scratch.py teardown` rc=0 + `check`
  rc=0 — daemon 27548, DF 22205, Xvfb 22181 all down by PID
  identity, ports 8802/5018 free, `:118` socket gone
  (PROOF.md §6).

## Verdict

**PASS** — no open findings. The two review findings (the
detail lie, the stale docstring) and the one knock-on
(eval_run) were all fixed in the diff, with tests, before
this review was written.

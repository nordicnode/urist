# LP-18 diary fully async — PROOF

Track `track/diary-async` off main `70eb121`. VM only; no DF,
daemon, or scratch stack was started, nothing merged or pushed.
`diary_enabled=false` live config untouched (cutover pending —
this track does not flip it).

## Audit (before)

- `_record_snapshot` built each ended day's feed on the planner
  tick and called `_write_diary_entry(feed)`, which ran
  `diary.write_ai_entry` (model call + store) in a short-lived
  thread the tick **joined for up to `_DIARY_WRITE_TIMEOUT_S`
  = 120 s per day** (GLM `3c11731` mitigation). A catch-up tick
  ending N days could block N×120 s. On timeout the writer was
  orphaned: its late entry could still land, the day already
  carried a failure marker, and nothing deduped a re-enqueue.
- `stop()` joined planner/tick-watch threads, so a tick wedged
  in the diary join also delayed daemon stop.
- No persistence: a stop/crash mid-write lost the day except
  for the timeout/error marker path.
- Already sound and kept: `diary._STORE_LOCK` serializes every
  diary.md read-modify-write; store replaces by date and sorts
  chronologically; `Journal` is thread-safe (RLock,
  `check_same_thread=False`); feed build is local Store/Journal
  reads (stays on the tick — the worker needs no Store, so it
  cannot race `store.close()` at stop).

## Change

`src/dfagent_harness/daemon.py` (+ stale comment in `diary.py`):

- Tick only enqueues: `_enqueue_diary_entry(feed)` persists a
  dated feed to `diary-pending/<date>.json` (atomic tmp+rename)
  then appends to a FIFO queue. No model call, no join.
- One worker thread (`dfh-diary-write`) owns every diary model
  call, oldest enqueued first (catch-up enqueues oldest-first;
  recovered pending sorts by date ahead of new days). Ordering
  preserved; writer calls never race each other.
- Dedupe: queued+in-flight date set drops a duplicate enqueue
  (journaled `diary_error`), plus store replace-by-date — an
  entry can never duplicate.
- Failures: worker journals `diary_error` + traceback and
  writes the same dated failure marker as the synchronous
  path; the queue continues with the next day. A marker write
  that itself fails keeps the pending file for next-start
  retry. Pending file deleted only after entry or marker
  lands — nothing silently lost.
- Stop: `stop()` signals the worker and **does not join it**
  (signalled before the planner join, so a tick racing stop
  persists its day instead of starting writer work).
  Outstanding count journaled `diary_pending`; queued/in-flight
  days recover next start. Worker journaling is close-safe.
- Recovery: `start()` recovers pending days after the rewind
  check; if the fort clock was unreadable at start, recovery
  defers to the first tick's rewind check. Skipped entirely
  (files untouched, journaled) while `diary_enabled=false` or
  `diary_writer="external"` — never races the external writer.
- Rewind (LP-24): the rewind check records the proven fort
  date; a queued/recovered day after it is voided (journaled,
  pending file deleted), never resurrected.
- Visibility: slow-write warning journaled once per job after
  300 s (`_DIARY_SLOW_WARN_S`, tick/stop unaffected, queue
  depth named); backlog warning at ≥8 queued days. Queue is
  unbounded by design (no dropped days); feeds are small and
  days accrue at game-day rate.
- Removed `_DIARY_WRITE_TIMEOUT_S` and the tick-thread join.
  `_write_diary_entry` is now worker-only.
- Out of scope, unchanged: `POST /v1/control/diary` (M1 driver,
  loop paused) and rebuild/retry scripts still write
  synchronously in their own request/process; they serialize
  with the worker on `diary._STORE_LOCK` and replace by date.

## Tests (offline; no live proof — diary disabled live)

New `DiaryAsyncTests` (11 tests) + replaced GLM Tier 2 timeout
test with enqueue-never-waits; existing diary wiring/kill-
switch/gap-marker tests now drain the worker inside their mock
contexts (same assertions).

- Slow/wedged writer: enqueue <2 s, `stop()` <5 s with writer
  wedged, day persisted while in flight, lands exactly once
  after release, `diary_pending` + `daemon_stopped` journaled.
- FIFO order across 3 days; duplicate enqueue dropped +
  journaled; pending dir empty after drain.
- Failing writer: journaled, dated GAP marker written, next
  day still writes, pending cleared. Marker failure keeps
  pending file + journals.
- Recovery: two persisted days recover oldest-first on a fresh
  daemon; skipped untouched when disabled/external; future
  (void) day dropped, corrupt pending quarantined `.json.bad`
  + journaled; deferred recovery waits for rewind proof;
  persisted feed JSON round-trips exactly.
- Rewind voids a queued future day before write; slow writer
  journals the still-running warning.

Results (main repo `.venv` python, worktree has no `.venv`):

- `pytest tests/test_daemon.py -k "Diary or diary"`: 26 passed.
- `pytest tests/test_daemon.py tests/test_rewind_lp24.py`:
  473 passed, 92 subtests.
- `pytest tests/test_diary_feed.py tests/test_server.py -k
  "diary or Diary"`: 247 passed, 70 subtests.
- `ruff check src/ tests/test_daemon.py`: clean.
- Full offline suite not run (focused + ruff per task).

## Scratch / teardown

No scratch stack was started for this track. Nothing to tear
down. Live verification is owed at diary cutover (re-enable):
one real day boundary with the writer enabled, entry lands
async, tick timing unaffected — cannot run while
`diary_enabled=false` live and DF/daemon start is out of scope.

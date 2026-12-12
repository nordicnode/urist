# LP-18 diary fully async — SELF-REVIEW

Pre-push style review of the full diff as critic.

## Checked

- Untrusted input: pending files are daemon-written, but
  recovery still validates shape (dict feed, payload date ==
  filename date == summary date) before enqueue; anything else
  is quarantined `.json.bad` + journaled, never fed to the
  writer. Feed dicts from the tick are internal. No new HTTP
  endpoint, no new external input surface.
- Error paths: writer failure → journal + marker + queue
  continues; marker failure → pending kept for recovery;
  persist failure (non-JSON feed / IO) → journaled, job queues
  in memory; corrupt pending → quarantine; worker-level
  escape → journaled, worker lives, job cleared. Enqueue never
  raises into the tick for writer reasons; feed-build failures
  keep the old per-day marker path.
- Blocking audit: tick path = feed build (pre-existing local
  reads) + one small file persist + queue append. `stop()`
  signals, never joins the diary worker. `_diary_drain` is
  test-only. Slow-warn timer is daemon + cancelled per job.
- Races: pending-key set added under the condition before
  persist, so concurrent duplicate enqueues dedupe; worker
  starts only under the condition and exits only when
  stopping, so no lost-wakeup/restart race; stop signalling
  precedes planner join; worker journal calls are close-safe
  after `journal.close()`; worker touches no Store (feed
  prebuilt) so `store.close()` cannot race it. Diary.md
  writes serialize on `diary._STORE_LOCK` vs the HTTP route /
  scripts.
- Rewind: recovery after start rewind check, deferred when
  the clock is unreadable, worker re-checks the void bound
  per job. One residual: a job already inside the model call
  when a rewind is proved can still land its entry after the
  void — the next rewind check (every tick) voids entries
  after the fort date, so it self-heals; same class as the
  old orphaned-writer race, strictly narrower.
- Duplication/loss: persist-before-queue, delete only after
  entry/marker, dedupe set + replace-by-date. Crash between
  entry landing and pending delete → recovery rewrites the
  same date (one extra model call, entry replaced, never
  duplicated). Crash between marker and delete → same.
- Config: `diary_enabled` / `diary_writer` semantics
  unchanged; recovery respects both; live config not flipped.
- Stale comments/docs: GLM Tier 2 bounded-join comments
  replaced in daemon.py and diary.py; no doc claimed the 120 s
  bound (checked docs/DIARY.md, docs/DAEMON.md).

## Known limits (accepted, journaled where they bite)

- A permanently hung writer stalls the diary queue (entries
  queue in order, slow/backlog warnings journal); ticks and
  stop are unaffected. No thread kill exists mid-HTTP.
- Unbounded queue: deliberate (no dropped days); backlog
  warning at 8.
- Undated feeds (never a real `build_diary_feed` output) queue
  in memory only, no dedupe/persistence.
- HTTP diary route + rebuild/retry scripts remain synchronous
  in their own request/process (documented in PROOF.md).
- No live proof: diary is disabled live and this track must
  not start DF/daemon or flip config. Live bar owed at
  cutover, named in PROOF.md.

## Verdict

No blocking findings. Focused tests + ruff green (counts in
PROOF.md). Ready for coordinator merge decision; do not merge
until live cutover proof is scheduled or explicitly waived.

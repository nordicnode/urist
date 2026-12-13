# Event-replay contamination proof (2026-12-12/13)

Branch `track/event-replay-contamination` off main `6f08847`.
Scratch stack: display `:127`, DFHack RPC 5026, HTTP 8810,
state dir `scratch/event-replay-contamination/state`, DF tree
`scratch/event-replay-contamination/df` (hardlink copy, save +
config copied real), clean base `region2-00125-04-01`
(125-04-01, 7 citizens, drink 38). Live fort untouched.

## Root cause (live evidence first)

The S2 journal (`events.jsonl`, 91,094 rows read 2026-12-12)
shows the whole watch log replayed four times in one day —
identical records republished with fresh seqs in same-second
bursts at 10:35, 12:17, 19:47, 21:37 UTC. Unit 10280's death
(year 243, tick 13854 — another fort) landed at seq
10217/50305/105491/160053 and was read as a current Zokunthob
(year 1050) death; the food-chain diagnosis could not
establish it because it never happened there. 12,876
`unit_death` rows for 3,153 unit ids — every id duplicated.

Mechanism, end to end:

1. The watch log lives in the DF dir, shared across forts and
   timelines; rows carry tick/year but no fort identity.
2. When the drain offset is lost or stops matching the file
   (DF tree replaced, log truncated/rotated — `drain_watch_log`
   resets to 0 when size < offset — offset file gone), the
   drain deliberately replays from byte 0 for M7 accounting
   corroboration (`drain_start_offset`).
3. The poller publishes every drained event to the bus as a
   fresh seq with `at=now`. Ring dedup (1000) cannot stop a
   tens-of-thousands burst: each key is evicted before its
   duplicate arrives. The journal was never consulted.
4. LP-25 rewind voiding only removes rows dated AFTER the
   fort clock; replayed history is past-dated, so it stands.
   Death-attention/planner filters (year/fort/recency) guard
   the Store path, but the snapshot Events section rendered
   `_recent_events` with no date filter and no date shown —
   phantom P1 deaths the decider cites as current (embark
   decision 649, "three deaths").

## Fix (general mechanism)

- **Durable watcher identity** (`events.watcher_event_identity`):
  (type, dedup_key, year, tick) for dated eventful events,
  remembered for the whole journal (rebuilt from all journal
  rows at bus load, not just the ring tail; rebuilt from the
  surviving journal after an LP-25 void so a rewound timeline
  can re-reach its events). Identical replayed records drop
  at publish however old; a genuinely new occurrence (same
  unit, new tick) publishes. The drain still returns records,
  so M7 accounting corroboration is unchanged. Poll-diff
  events carry no durable identity (they re-fire legitimately
  across restarts). `unit_death` dedup keys now carry the
  occurrence (`unit_death:{uid}:{year}:{tick}`, like
  `job_completed`); identity canonicalizes the old
  `unit_death:{uid}` journal format so the first post-deploy
  replay does not republish historical deaths once.
- **Snapshot Events recency window** (assembler
  `EVENTS_RECENT_TICKS`, 14 days = planner/attention death
  window): dated rows future-dated or older than the window
  against the loaded fort's clock never render, however
  recently (re)published — covers journal-loss replay and a
  previous fort's rows left in the recent window. Undated
  rows still render; ordering is by absolute tick.

Existing journal duplicates are not rewritten (voiding stays
future-scoped); the window hides them and no new duplicates
enter.

## Live scratch proof

Scripts: `start_scratch.py`, `verify.py` (legs A/B),
`leg_c.py` (leg C); results in `results-ab.json`,
`results-c.json`.

- **Leg A** — appended the phantom record (unit 10280,
  year 124 tick 13854: past-dated vs the year-125 fort, the
  live shape) plus a 1200-record job burst (bigger than the
  ring) to the watch log. Daemon drained and journaled them
  once (phantom rows 1, job rows 1200 distinct 1200);
  snapshot Events did not show 10280.
- **Leg B** — daemon stopped, `drain-offset.json` deleted
  (the live trigger), daemon restarted: full-log replay.
  Phantom rows still 1, job rows still 1200/1200 distinct —
  nothing republished; snapshot Events clean
  (`[P3] daemon_started` only). Run twice across two
  offset-lost restarts.
- **Leg C** — genuine death: citizen 5413 (Ral Dalzatolin)
  `blood_count=0` via DFHack Lua (scratch-only staging,
  exterminate's mechanism), unpaused; the real watcher
  `UNIT_DEATH` drained and journaled exactly once
  (seq 1239, year 125 tick 103996, name resolved) and
  rendered `[P1] unit_death: unit_id=5413, name=Ral
  Dalzatolin...` in the snapshot; phantom still absent,
  phantom rows still 1. (First attempt with blood_count=1
  did not kill in 1143 ticks — regen; disclosed, rerun at 0.
  An earlier leg A/B run staged the phantom at year 243,
  future vs the year-125 fort, which LP-25 void/republish
  cycles muddied; rerun past-dated at year 124 as above.)

## Suite / teardown

Offline suite (exact AGENTS.md invocation): **8701 passed,
2 skipped, 13 deselected, 1948 subtests** (669 s). New
`tests/test_event_replay_contamination.py` (12 tests, live
shapes incl. old-format death key); one assembler fixture's
bus events re-dated to the state clock (they were 60 days
old; the bus window is recent by construction). Ruff clean
on changed files.

Teardown: first stack (daemon 55347/63569, DF 53878, Xvfb
53863) torn down verified — teardown rc=0, check rc=0,
ports 5026/8810 free, :127 socket free. Second stack
(daemon 66800, DF 66076, Xvfb 66063, recorded in
`scratch/event-replay-contamination/stack.json`) was killed
by a VM/service restart before leg C could rerun on it;
teardown + check both rc=0 (all pids gone, ports free).
Leg C's recorded pass is from the first stack.

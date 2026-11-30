# INTEGRATION-LP24: rewind handling (diary + season tracker)

## What changed

After a rewind the diary and the season tracker kept the old run's
future: diary.md held entries 129-04-23 to 129-07-02 describing run
A while the fort was back at 129-04-22, and history held a complete
Autumn 129 record (journal 3691). The diary-side voiding existed
since LP-8 (`diary.void_entries_after`) but nothing called it, and
there was no season-side voiding at all. This track wires both.

- `src/dfagent_harness/diary.py`: new `last_entry_date(state_dir)`
  — the diary's latest entry date as canonical `YYYY-MM-DD`, or
  `None` when diary.md is missing, unreadable, or holds no entry
  with a real DF calendar date (year >= 1, month 1..12, day
  1..28). Non-zero-padded headings count, normalised. Fail-safe
  by design: anything unreadable returns `None` and the caller
  voids nothing.
- `src/dfagent_harness/history.py`: new
  `void_season_records_after(state_dir, year, season)` — deletes
  both files (.json and .md) for every record past the fort's
  season, and for a COMPLETE record of the fort's current season.
  Returns the voided (year, season) keys, chronologically.
  Raises `ValueError` on a bad (year, season) or a corrupt history
  file, and then deletes nothing (a corrupt file is an error,
  never a silent skip — deleting from a half-validated listing
  could drop the wrong seasons).
- `src/dfagent_harness/daemon.py`: new
  `Daemon._check_rewind_from_status(status)` (the check) and
  `Daemon._check_rewind_at_start()` (the start-time half), plus
  two call sites: `start()` before `_seed_season_tracker()`, and
  `_planner_tick()` right after the full collect, before any
  snapshot, diary, or season write.
- `tests/test_rewind_lp24.py`: 20 tests (see below).
- `docs/DIARY.md` ("Rewinds") and `docs/HISTORY.md` (new
  "Rewinds" section) updated to describe the wiring.

### The season rule, precisely

A record is void when its (year, season) is strictly after the
fort's current (year, season) — **or when it IS the current season
and is complete**. A complete record for the current season is
always stale: a complete record is written only when the fort
LEAVES a season (the boundary write, the ended-partials sweep), so
a fort still in that season cannot have completed it in this
timeline — and keeping it would block the real complete write
forever, since `write_season_record` refuses to overwrite a
complete record. A PARTIAL record for the current season is kept:
it describes the season in progress and is overwritten by the
next run-end partial or the season-end complete write, so it
self-heals. Earlier seasons are kept whole.

### Correction to the gap row: 129-04-22 is Summer, not Spring

The LP-24 gap row (and docs/DIARY.md as written on the LP-8
track) said the fort sat at "04-22 Spring". Verified against the
code (`diary.date_of_tick`, `history.season_of_year_tick`) and
the live diary headings ("22nd of Hematite"): 129-04-22 is month
4, Hematite, i.e. **Summer**. So the rewind to 129-04-22 voids
the **Summer 129 complete record as well as Autumn 129**, and
keeps Spring 129 (months the rewound fort already lived through).
The live state confirmed read-only: diary entries 129-04-23 to
129-07-02 (last: "2nd of Limestone"), history 129-spring /
129-summer / 129-autumn all complete. The proof bar's "no Autumn
129 (complete) record" still holds; it is now joined by "no
Summer 129 (complete) record either".

## Why this wiring point

Decision: **daemon-start detection, in two halves** — a
start-time check from a status-only collect, and the same check
on every planner tick from the full collect — instead of wiring
the three reload call sites (`scripts/reload_fort.py`,
`scripts/supervisor/run_df.py`, `scripts/recover.sh`).

Reasons:

1. **Uniform coverage.** Every rewind path ends with the daemon
   running against the rewound fort: the supervisor's
   `urist-daemon.service` has `Requires=urist-df-main.service`,
   so a DF reload (manual `reload_fort.py` under the supervisor,
   a `reload-request` consumed by `run_df.py`, or a
   `recover.sh` stack restore) stops the daemon and restarts it
   against the reloaded fort. Wiring the daemon covers all three
   paths with one check — and also rewinds the harness did not
   initiate (a human loading an older save by hand, an eval
   reload, a resurrection to the pinned save), which no reload
   call site could ever see.
2. **The daemon is the only component that always knows the
   fort's current date.** The reload scripts know which save
   was requested, not which in-game date the fort actually
   loaded at. The check needs the loaded date, and the daemon
   already reads it every tick from the observe status.
3. **Idempotence makes both halves safe together.** A forward
   run (fort date >= diary's last entry, no season record past
   the fort's season) voids nothing, and a second call after a
   void finds nothing left. Running the check on every tick
   (one diary read + one history listing per 30 s tick) also
   catches a reload the daemon survived without a restart, and
   resolves a start-time deferral (DF still loading at daemon
   start) on the first tick with a valid clock.
4. **Ordering is safe in both halves.** The start half runs
   before `_seed_season_tracker()`, so the tracker never seeds
   from stale records; the tick half runs before any snapshot,
   diary, or season write in that tick, so no write can land on
   the void future. The start half is the one that covers a
   paused planner loop (the tick returns early while the loop is
   paused); in the normal supervisor case the daemon starts
   after DF reports ready (fort loaded and paused), so the
   status read succeeds there.

Why NOT the individual call sites: each would need its own fort
date (an extra RPC read at a point where the game may still be
loading), the logic would be triplicated, and all three would
still miss harness-external rewinds. They were assessed and
deliberately not wired. `reload_fort.py` / `run_df.py` /
`recover.sh` are unchanged by this track.

### Fail-safe properties (all pinned by tests)

- **Never fires on a forward run.** The diary side fires only
  when the diary's last entry date is strictly after the fort
  date; the season side fires only on records past the fort's
  season (or a complete current-season record, which cannot
  exist on a forward run). Same-day is a no-op.
- **Bad/missing dates void nothing.** `clock.parse_clock`
  rejects a non-dict status, a missing half, a bool, a non-int,
  `year < 1`, or `year_tick` outside 0..403199; the check then
  returns `None` (deferred) and the next tick re-checks. The
  start half logs `rewind_deferred` instead of failing start.
- **The two sides are independent.** A corrupt history file
  blocks only the season side (logged as `rewind_error`); the
  diary side still voids, and vice versa. No failure in the
  check ever raises to the caller: the tick and start paths
  must never die on a rewind check.
- **Tracker consistency.** When season records were voided the
  tracker is reset and re-seeded from the surviving records, so
  it never holds a season the fort has not reached (a stale
  seed would make the first observe close — and rewrite — the
  wrong season). `stop()`'s run-end partial write uses the
  tracker's `current_key()`, so after the re-seed it writes the
  partial for the correct (rewound) season.
- **Journal trail.** Voiding logs one `rewind_void` event
  naming the fort date/season and everything voided; failures
  log `rewind_error`; start-time deferrals log
  `rewind_deferred`. The diary preamble note (from
  `void_entries_after`) names the rewind:
  "entries after 129-04-22 were voided — fort rewound to the
  129-04-22 save."

## Live-proof procedure (for the coordinator, after merge)

Preconditions: the live diary still holds entries 129-04-23 to
129-07-02 and history still holds complete Summer/Autumn 129
records. Do NOT void anything by hand — the daemon must do it.

1. Deploy the merged code and restart the daemon
   (`systemctl restart urist-daemon.service`, or restart the
   whole stack target — either restarts the daemon). Do not
   touch the fort, the save, or the state dir by hand.
2. Check the journal for the void (no game interaction needed):
   the newest `rewind_void` event in journal.db must name
   `129-04-22 (Summer 129)` with diary entries
   `129-04-23, 129-07-02` and season records
   `Summer 129, Autumn 129`. If instead there is a
   `rewind_deferred` event AND the planner loop is paused, the
   start-time status read failed: resume the loop
   (`POST /v1/control/daemon/resume` or the equivalent) and
   wait one planner interval (30 s) for the tick half, then
   re-check the journal.
3. Verify the diary: `grep "^## " ~/.config/df-agent-harness/diary.md`
   shows no date past 129-04-22 (last entry 129-04-22), and the
   preamble contains
   "entries after 129-04-22 were voided — fort rewound to the
   129-04-22 save". `diary.html` must show the same latest
   entry (it is regenerated by the voiding).
4. Verify the history: `ls ~/.config/df-agent-harness/history/`
   shows `129-spring.json/.md` only for year 129
   (`129-summer` and `129-autumn` files gone), and
   `GET /v1/history` serves no Autumn 129 record (and no Summer
   129 complete record — only Spring 129 complete).
5. Let the loop run until the fort re-reaches 04-23 and that day
   ends (fort reaches 04-24). Then `grep -c "^## 129-04-23"
   ~/.config/df-agent-harness/diary.md` must be exactly 1, and
   the entry must be fresh prose for the new timeline, not the
   run-A text ("Run A day" must not reappear).
6. Longer horizon (optional, same run): when the fort crosses
   into Autumn 129, a fresh complete Summer 129 record is
   written (the voided one does not block it — the overwrite
   guard only blocks complete-over-complete).

This closes the LP-24 gap row's proof bar, plus the corrected
Summer-129 limb above. It also satisfies INTEGRATION-LP8.md's
live-proof item 4 ("On the next rewind, diary.md holds no entry
past the rewind date and the preamble notes the voiding").

## Offline verification (this track)

- New tests: `tests/test_rewind_lp24.py`, 26 tests —
  `TestLastEntryDate` (6: missing/empty, latest-not-last,
  non-padded normalisation, invalid-only, invalid-beside-valid),
  `TestVoidSeasonRecordsAfter` (7: later + current-complete
  voided / earlier kept, current partial kept, later years,
  idempotence, missing dir, bad-input table, corrupt-file
  fail-safe), `TestCheckRewindFromStatus` (9: live-shape rewind
  incl. tracker reset + journal event, forward no-op, same-day
  no-op, idempotence, season-only rewind, diary-only rewind,
  malformed-status table of 13 inputs, corrupt-history
  independence, tracker re-seed from surviving partial),
  `TestCheckRewindAtStart` (4: fake-client void, RPC-failure
  deferral, bad-clock deferral, no-client no-op).
- Full offline suite (the AGENTS.md invocation):
  **2900 passed, 2 skipped, 13 deselected, 394 subtests passed**
  (139 s, exit 0). `ruff check` on `src/`, `tests/`, `scripts/`:
  **all checks passed**. The one failure seen in a mid-edit
  baseline run (`test_tick_failure_logs_traceback`) was an
  artifact of editing daemon.py while the suite was running — the
  traceback formatter read the edited file with the old line
  numbers — not a code failure; it passes in the clean run above.

## What I did NOT do

- Did **not** wire `reload_fort.py`, `run_df.py`, or
  `recover.sh` (assessed above; deliberately not wired).
- Did **not** void the live diary or history by hand, restart
  anything, or run live tests. The live stale state is exactly
  as found, for the coordinator's live proof.
- Did **not** touch the Store (`world.db`) or the bus journal
  (`events.jsonl`): run-A samples and events for the voided span
  remain on disk. The diary feed is day-bounded (LP-8), so a
  re-reached day's feed is built from that day's samples, but
  whether run-A samples for the same absolute day are replaced
  or coexist in the Store was not verified offline — if the
  live proof shows run-A facts leaking into a re-reached day's
  entry, that is a separate gap, not this track's voiding.
- Did **not** verify the start-time status-only collect against
  a live DF: offline it is covered by a fake client returning
  the status.lua shape (`{"ok": true, "section": "status",
  "status": {...}}`); live, a failed read only defers to the
  first tick (journal `rewind_deferred`), it never fails start.
- Did **not** change the diary rebuild (`scripts/rebuild_diary.py`):
  a rebuild after a rewind still reads the journal/Store, so
  its behaviour on the voided span is out of scope here.
- Did **not** re-verify the pre-existing stale UNVERIFIED marks
  in docs/HISTORY.md ("boundary trigger is not wired yet" etc.):
  they predate this track and describe other work.

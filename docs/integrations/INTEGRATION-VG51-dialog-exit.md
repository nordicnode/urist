---

# INTEGRATION.md — VG-51: DF exits after a combat-report textviewer advance

> **Superseded decision (2026-12-06):** this record's gate left a
> report textviewer held on a first sighting. The baseline ages out
> between multi-minute ticks, so every sighting was a first sighting
> and the live S2 fort froze at tick 222241 behind a liaison
> textviewer for ~30 minutes. A first sighting now engages the
> existing advance/dismiss path; only a valid baseline the poller
> tick moved past is ignored. Live scratch before/after:
> `proof/textviewer-recovery/PROOF.md`. The rest is kept as the
> historical design record.

Gap register row (filed 2026-12-01, OPEN). Track branch:
`track/vg51-dialog-exit`. Built and tested offline only — the
coordinator owns live proof.

## Mechanism determined: the advance is the canary, not the cause (as far as offline evidence can go)

**The DF-exit trigger is NOT pinned offline, and this track does not
claim the exit is fixed.** What the offline evidence pins down is
what the failure *is*, what it is *not*, and what the daemon must do
about it anyway: capture the text before engaging, and stop engaging
report popups the game advances with up.

### What the failure is

`is_blocking:tick_after` — "connection closed by server while
reading 8 bytes (0 received)" — is `dfhack_rpc/client.py`
`_recv_exact` getting EOF on the 8-byte reply header: the request
was sent, the server closed the connection without sending any reply
bytes. The server closes a client connection unilaterally when DF
exits (teardown closes listener + sockets). The focus probe
(`probe_focus.lua` via RunCommand) succeeded milliseconds before
the tick read died in both VG-51 instances — the exit began in
that window. The step name `is_blocking:tick_after` is an artifact
of call order, not of the call's nature.

### Correction to the task's premise

The task said the FIRST failure did NOT kill DF (row 17269 / old
daemon pid 4391 ~08:06) and so the failure is "not deterministically
lethal". The journal shows otherwise: `dialog_advance_failed` has
happened **9 times total**, all on focus `textviewer`, and **all 9
were followed within ~15–20 s by `history_written` + `daemon_error`
quicksave "could not connect to DFHack RPC... [Errno 111]
Connection refused" + `daemon_stopped graceful`** — i.e. DF had
exited in every case. The 9 rows: 8556 (2026-11-30 19:18:37), 8781
(19:35:28), 8806 (19:56:58), 8848 (21:06:44), 9244 (21:51:17),
12976 (2026-12-01 03:07:40), 13549 (03:27:12), 17269 (08:14:22),
17471 (08:20:46). Row 17269 is at 08:14:22, and DF was dead by
08:14:42. There is no ~08:06 first failure in the journal; the
"failure is not deterministically lethal" claim is not supported by
the journal record.

`journalctl` agrees on timing: `urist-df-main.service: Main process
exited, code=exited, status=1/FAILURE` at **08:14:25** (3 s after the
08:14:22 failure) and **08:20:49** (3 s after the 08:20:46 failure).
"Exit code 1" is `run_df`'s exit code, NOT DF's own exit code —
`run_df` exits 1 whenever DF dies for ANY reason ("DF pid X died;
exiting for restart"), so DF's own exit status is never captured.

### What it is not

- **Not the game-over screen (ruled out for VG-51).** The last 7
  loads in `gamelog.txt` (lines 6320–6406, including both VG-51
  cycles) contain ZERO berserk / insane / melancholy / raving /
  died / starved / thirst / withered / crumbled lines. The bus
  journal carries the battering reports at ticks 386192/386615/
  387070 immediately before each failure (seq 14901/14910/14912).
  The textviewer was a combat-report announcement popup, not the
  Withered screen. (Falls 26/28, whose cycles did have berserks,
  remain plausibly Withered — a different screen, same exit shape,
  which is itself informative: the exit does not depend on the
  screen being Withered.)
- **Not a stocks collapse.** The Store's stocks collect read 0
  across the board while a textviewer was up (world.db snapshot
  'stocks' at tick 387080: drink 0, food 0, wood 0). `stocks.lua`
  iterates `df.global.world.items.other.IN_PLAY`; an all-zero
  output means IN_PLAY was empty, which happens only during map
  load/unload teardown. The 387080 snapshot was built on a collect
  that ran during DF's exit teardown — the exit was already
  underway before the 08:20:46 advance failure. The row has since
  self-corrected (tick 389311: drink 16, food 323, wood 85).
- **Not a crash.** Both stderr logs in `logs/df-crashes/` show ZERO
  abort / rb_bug / segfault / core markers; onMapUnload ran. No OOM
  in dmesg. No external killer in the journal window;
  `fort_watch` never kills DF; `run_df` only SIGKILLs DF on unit
  stop (which happened AFTER DF died in both instances).
- **Not the VG-42 Space hole.** `space_fallbacks=0` on both failure
  rows; no "Space fallback" print in journalctl 08:19–08:21.
- **Not the VG-45 trigger.** VG-45's candidate trigger (the VG-43
  capture-then-dismiss text read) is killed as the sole trigger by
  falls 26/28 and VG-51: the capture never ran there — the advance
  died at `is_blocking`, before any dismiss or capture. The
  "16/16 vs 0/1" VG-43 contrast is spurious: git log shows VG-14's
  capture-before-dismiss in `dismiss_current` (commit `5273168`)
  predates VG-36c (`0706c19`) and VG-43 (`e108261`); fall 18 ran
  Change C code that already captured before dismissing. VG-43
  changed nothing behaviorally on the dismiss path. The common
  factor across all 18 is: DF dies while a force-pause textviewer
  is up and the advance is engaging it.

### The two candidates for the in-DF exit trigger

- **(a) The probe triggers the exit: ruled out as far as offline
  code analysis can go.** All `is_blocking` inner calls are reads
  (`GetPauseState`, `GetVersionInfo`, `status.lua` pure reads of
  `df.global` fields) plus one pause-flag write (`SetPauseState`).
  None can invoke DF's exit path. The same call classes succeed
  thousands of times on dwarfmode, and the focus probe succeeded
  immediately before. Caveat: an unknown DFHack-side interaction
  (e.g. RFR `SetPauseState` racing the game's viewscreen teardown)
  cannot be excluded without a live test. Sharpest suspect inside
  this candidate: `SetPauseState` — the only call type
  `is_blocking` does that the poller doesn't, run with the modal up.
- **(b) DF exits on its own when a force-pause textviewer is up:
  supported as the timing/canary reading, in-DF trigger NOT
  pinned.** Evidence: the 387080 teardown collect before the
  failure; the poller's tick went None at 08:20:25 (bus event
  14913, pause False, 21 s before the failure — already degraded);
  DF pid gone ~3 s after each failure; 9/9 advance failures
  followed by DF exit within ~20 s, never a recovery. But no
  DF-side trigger is visible in any log.
- **(d) Any other exit trigger: searched, none found.** No
  `.quit()` / `quit` / `die` calls reachable from the dialog path
  (only `dfhack_rpc/client.py:196` `__exit__` and
  `scripts/dfh-events.py:171`); the daemon never sends RPC QUIT;
  `dfhack-config/init/dfhack.init` has no quit/die.
- **Pause-flag semantics established:** force-pause ≠ pause flag.
  On a force-pause textviewer the flag can be False (the poller
  saw False at 08:20:25 while the popup was up). Evidence that
  `SetPauseState(False)` DOES stick with a report popup up: the
  flag went False by 08:20:25 after the 387070 tick's
  restore/unpause ran with the popup up. (VG-42's "does not stick"
  finding was for the Withered/game-over screen, not report
  popups.)

### The "stuck in a rewind loop" framing was the state at filing time

The fort has since advanced to 129-12-17, tick 389311, focus
`dwarfmode/Default`, 1 citizen wounded — the loop did not persist.

### The fix, in one line

The daemon no longer engages a report popup at all: it captures the
text (LP-17, before any dismiss), classifies the screen, and leaves
a report popup held while the poller's clock proves the game is
advancing with it up. The advance only engages it if the clock
stalls. The exit itself is not claimed fixed — but the evidence gap
(text lost) and the instrumentation gap (step too coarse) are closed,
and the suspect engagement is avoided.

## What changed

`src/dfagent_harness/dialogs.py`
- `is_game_over_textviewer(capture)` (new, pure): True only when
  the capture positively identifies the fall page —
  `page_filename == "data/announcement/end3"` OR the stripped
  title is `"Withered"`. A combat-report popup (no
  `page_filename`, report text) is not game-over. A failed or
  malformed capture (non-dict, `ok` False, missing page/title) is
  NOT game-over: an unidentified screen is never ignored — the
  caller falls back to the existing engage path.
- `is_blocking`: the `is_blocking:tick_after` failure is now
  refined with the `paused_read` phase that died
  (`is_blocking:tick_after:entry|pause|read|restore`), via the new
  `_paused_read_phase` helper (walks the `__cause__` chain; a
  non-string stamp is ignored). A phaseless failure keeps the plain
  step — the existing contract, and the existing test
  `test_is_blocking_names_each_failing_step` still passes unchanged.

`src/dfagent_harness/read_safety.py`
- `paused_read` stamps every failure with the phase that died
  (`_paused_read_phase`: "entry" = first `get_paused`, "pause" =
  `set_paused(True)`, "read" = `read_fn`, "restore" = the
  finally-block get/set), via the new `_tag_phase` helper
  (best-effort: a tagging failure never masks the real error). The
  happy path stamps nothing. Semantics are otherwise unchanged:
  the same calls, in the same order, with the same restore
  behaviour (a restore failure still propagates as the underlying
  verification failure).

`src/dfagent_harness/daemon.py`
- `_planner_tick`, dialog branch (VG-51 gate, daemon-side only —
  `dialogs.advance` itself is unchanged, so its contract and the
  M1/HTTP callers are untouched): before the advance engages a
  textviewer, capture it with `dialogs.capture_held_textviewer`
  (read-only, best-effort, never raises). If the capture is OK and
  not game-over, and the poller's `_game_tick` is a valid int, and
  either there is no baseline (first sighting) or `_game_tick` is
  past the baseline (clock advancing), the advance is NOT called:
  a synthetic result (`ok` True, `ignored_textviewer` True,
  carrying the capture and the tick) is stored as the baseline, the
  capture is journalled once per focus as `dialog_text_captured`
  (via `dialogs.textviewer_capture_detail`), and the tick falls
  through to the full collect instead of returning. The stall
  fallback is automatic next tick: a force-pause modal that truly
  blocks the clock routes to dismiss (baseline == poller tick, so
  the gate is false). A failed capture, a game-over capture, or a
  stale `_game_tick` (None) all degrade to the old engage path —
  never to a stall. The 1-tick stall risk on first sighting is
  bounded (the tick is skipped only if the clock truly blocked).
  New daemon state `_last_ignored_textviewer_focus` (init None,
  cleared when the advance runs or the screen becomes playable).
  The topicmeeting's FIRST textviewer stalls the clock (the
  meeting blocks it), so it is ignored one tick and engaged on the
  next via the stall check (a 30–60 s delay, acceptable). The
  topicmeeting's BYE textviewer is different: the meeting is
  already resolved (cur_step -1) and the clock may advance with
  the farewell screen up, so the gate may ignore it indefinitely
  — benign (the meeting is over; the screen is a farewell
  announcement like a report popup), but it is a live watch item
  (§4 item 7): the coordinator should confirm the fort plays on
  and the screen either closes itself when the liaison departs or
  sits harmlessly, rather than assuming it is dismissed.
- `format_dialog_advance_failure` gains optional `game_tick`
  (rendered as `last_known_tick=<absolute int>`, non-int omitted)
  and `last_report` (rendered as `last_bus_report='<text>'`,
  truncated at 200 chars; non-string/empty omitted). The failure
  handler passes `_game_tick` and the newest bus report from the
  new `_last_bus_report_text` helper (scans `_recent_events`
  newest-first for a type "report" event with a non-empty string
  `data.text`; never raises). This makes the bus fallback usable
  when the game-side capture also fails.
- `docs/DIALOGS.md`: the ignore path, the game-over classification,
  and the phase naming are documented; one stale sentence in the
  same bullet (the game-over wiring called "still pending") is
  corrected — it landed in VG-43.

### Deliberately NOT changed

- The dismiss path (works; the exit follows the dismiss, it isn't
  caused by a bad dismiss), the pause logic (VG-42 / VG-36c
  constraints hold — no Space on the dialog path, no unpause in the
  advance), the poller (its teardown-zeros are an artifact, not a
  bug; the Store snapshot self-corrects and trends already handle
  stale zeros).
- `dialogs.advance` itself: no signature change, no behaviour
  change. The M1 driver path (`POST /v1/control/advance` →
  `dialogs.advance` directly) does NOT get the ignore path — out of
  scope for this track; a report popup advanced that way is still
  dismissed, not ignored.
- Skipping the first-sighting tick read inside `advance()` was
  rejected: it changes the blocking contract, loses the baseline,
  and the evidence shows the connection was already dying —
  skipping the read would only change which call observed the death.

## Tests (offline)

22 new tests, 2 existing tests updated (step assertions only):

- `tests/test_dialogs.py` (5 new): `is_game_over_textviewer` table
  (end3 filename, Withered title with whitespace, report popup,
  help textviewer, failed capture, non-dict / non-string shapes,
  case sensitivity); phase naming with the real `paused_read` +
  real `set_paused` — entry (first `get_paused` dies), pause
  (`SetPauseState` dies raw), read (the tick read dies), restore
  (the restore's comparison read dies). The two existing VG-42
  tests now expect the phased steps
  (`is_blocking:tick_after:pause` / `:restore`); the phaseless
  fake test (`test_is_blocking_names_each_failing_step`) is
  unchanged and still passes.
- `tests/test_read_safety.py` (7 new): phase tagging for entry /
  pause (both the `_Fail` → `ReadRefused` conversion, where the
  phase rides the `__cause__`, and the raw TransportError) / read /
  restore (both the comparison get and the restore set); the
  `_paused_read_phase` lookup (walks causes, rejects a non-string
  stamp, None on a plain error).
- `tests/test_daemon.py` (10 new): `TestVG51ReportTextviewer` (9)
  — report popup ignored on first sighting (advance not called,
  one `dialog_text_captured` row with the report text, baseline
  stored, tick reaches the collect, planner never runs); ignored
  again when the clock advanced (capture still journalled once);
  engaged when the clock stalled; game-over capture engages;
  capture failure engages; `_game_tick` None engages; the failure
  row carries `last_known_tick` + the newest bus report (an older
  report is not used); the `_last_bus_report_text` malformed table;
  the ignored marker cleared on a playable screen — plus the
  `format_dialog_advance_failure` VG-51 test (tick + report
  segments, 200-char truncation, malformed new params omitted).

Full offline suite (AGENTS.md invocation): **3472 passed, 2 skipped,
708 subtests passed** (second run; the first run had 3471 passed + 1
failure, `test_server.py::TestSpatialStampede::
test_concurrent_cold_areas_derive_once` — a concurrency-timing flake
in a file this track did not touch; it passes in isolation and as a
full file, 58 passed, and did not recur on the re-run). Ruff:
`ruff check src tests scripts` clean (0.17.6).

## Live proof still owed (coordinator)

1. **Next report popup:** with the fix deployed, expect a
   `dialog_text_captured` row carrying the report text (not a
   dismiss), NO `dialog_advance_failed` row, and snapshot ticks
   advancing past the popup (the 387080-style stocks-0 snapshot
   must not recur as a trend — a single teardown row during an
   exit is an artifact, not a collapse). The popup must be left
   held while the clock advances.
2. **Next game-over screen:** the existing dismiss path — a
   `dialog_dismissed` row with the end3 capture, then the
   `game_over` / `fort_ended` handling. The ignore path must NOT
   fire on a Withered screen (no `dialog_text_captured` row from
   the gate for it; the dismiss's own capture journals instead).
3. **The A-vs-B discriminator (kill-switch run):** run with
   `dialog_advance=false` through the next report popup. If DF
   survives the popup with the advance off, the advance's calls
   are implicated (candidate A — sharpest suspect `SetPauseState`
   with the modal up); if DF exits anyway with no advance, the
   advance is exonerated (candidate B — DF exits on its own with a
   force-pause textviewer up). Opposite outcomes, one run.
4. **Phase name on the next `is_blocking` failure:** expect
   `is_blocking:tick_after:entry` (connection dead before the
   advance touched anything → candidate B) or
   `is_blocking:tick_after:pause|read|restore` (a write/read died
   → candidate A stays live). The phase is the discriminator when
   the kill-switch run is not available.
5. **Bus-report fallback on the failure row:** on the next
   `dialog_advance_failed` row, expect `last_known_tick=<absolute
   int>` and `last_bus_report='<report text>'` — the text
   surviving even when the game-side capture never ran.
6. **The exit itself:** the DF-exit trigger is NOT pinned and the
   exit may still happen. A DF exit after a report popup with the
   fix deployed does NOT fail this track — it is the expected
   residual risk — but the journal must show the popup was
   ignored (item 1) rather than engaged, so the exit can be
   attributed to the game, not the probe.
7. **Topicmeeting bye textviewer (watch item):** on the first
   liaison meeting after deploy, confirm the bye textviewer does
   not strand the fort: the meeting must resolve (cur_step -1,
   liaison leaves), the fort must keep ticking, and the farewell
   screen must either close itself when the liaison departs or sit
   harmlessly while the planner acts through it. If the planner
   cannot act with it up, the ignore path needs a meeting-screen
   exception (distinguishable only by capture content — the focus
   string is the same `textviewer` — so this needs live evidence
   of what the bye capture carries).

## Considered risk: acting through a held popup

An ignored tick proceeds to the full collect AND to decide/act
(`planner.tick`) with the popup up — before this track, no tick
ever acted through a dialog. The exposure is bounded: the
harness's actions are RPC/Lua only (no keystrokes, no menu
driving — the "never act through a dialog" rule exists because
acting through a dialog drives the wrong menu, which RPC actions
cannot do), the game runs with a report popup up (the pause flag
sticks False — established in the investigation), and the
poller already collects with popups up. The stall fallback
(clock stalls → dismiss) is the backstop: a popup that truly
blocks the clock is engaged, not ignored. If live evidence shows
an action misbehaving with a popup up, the fallback is to ignore
the popup but still skip the tick (the fort then plays itself
with no orders until a human dismisses it) — strictly worse,
so it is not the default.

## Out of scope / noted, not fixed

- The DF-exit trigger is not pinned offline; candidates A/B above
  with their discriminating live tests. No change to the dialog
  path can be justified as "the fix for the exit" on the offline
  evidence.
- The PROTOCOL.md vs `client.py` contradiction is flagged, not
  resolved: PROTOCOL.md says the server closes the connection after
  a FAIL; `client.py`'s comment (2026-11-27 external review Table 4
  row 3) says a RemoteError leaves the connection intact. No
  FAIL/RemoteError was observed before either VG-51 failure, so
  FAIL-then-close is NOT supported as the mechanism here — but the
  contradiction is an open verification item for a future track.
- The M1/HTTP advance path (`POST /v1/control/advance`) still
  engages report popups directly (no ignore gate). Noted for a
  future track if the daemon-side gate proves out live.
- The `dfhack` launcher runs DF as a child then `exit $ret`, and
  `run_df` exits 1 whenever DF dies — DF's own exit status is
  never captured. If a future track wants DF's own code, that is
  the place to capture it.

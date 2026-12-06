# INTEGRATION.md — VG-51 follow-up: gate-decision instrumentation, force-pause clock semantics, capture failure modes

> **Superseded decision (2026-12-06):** the "ignore a first
> sighting / one-tick grace" behaviour recorded below was wrong in
> practice. The dialog-tick baseline ages out in seconds while a
> planner tick takes minutes, so every sighting read baseline=none;
> a held textviewer froze the live S2 fort at tick 222241 for ~30
> minutes (journal rows 7536/7547/7552). A first sighting now
> ENGAGES the existing advance/dismiss path; only a valid baseline
> the poller tick moved past is ignored. Live scratch before/after:
> `proof/textviewer-recovery/PROOF.md`. The historical analysis below
> is kept as the record that motivated the gate and its diagnostics.

Gap register row (filed 2026-12-01, OPEN). Track branch:
`track/vg51-followup`. Built and tested offline only — the
coordinator owns live proof. No behaviour change to the
engage/ignore decision is made here: the offline evidence
supports the instrumentation clearly and the behaviour change
only weakly (see §2–§3). The one behavioural narrowing — an
ok-but-content-free capture no longer counts as an identified
report — follows the VG-51 rule that an unidentified screen is
never ignored.

## 1. What changed

`src/dfagent_harness/read_safety.py`
- `paused_read` stamps every failure after the entry read with
  the entry pause state (`_tag_entry_paused`, best-effort like
  `_tag_phase`): whether the game was paused when the read
  started. An entry-phase failure carries no stamp — the flag
  read itself died, so the entry state is unknown. The stamp
  rides the exception and its `__cause__` chain, next to the
  phase stamp.

`src/dfagent_harness/dialogs.py`
- `_paused_read_stamp(exc, name, ok)` (new, private): the shared
  `__cause__`-chain walker behind the stamp readers. A bad stamp
  on one level does not stop the walk. `_paused_read_phase` is
  re-expressed through it (behaviour unchanged).
- `paused_read_entry_paused(exc)` (new, public): the entry pause
  state stamped on an exception — True (paused at entry), False
  (running at entry), None (unstamped, or stamped with a
  non-bool). Never raises.
- `is_report_textviewer(capture)` (new, pure): True only when
  the capture is ok, is NOT the game-over screen, and carries
  some content — a non-empty title, page_filename, or text. An
  ok-but-content-free capture identifies nothing (see §4).
- `textviewer_gate_decision(capture, capture_error, game_tick,
  baseline)` (new, pure): the VG-51 gate's decision for one
  textviewer sighting — `("ignore", reason)` or `("engage",
  reason)`, with the reason naming the decision inputs. Every
  engage branch names why: a raised capture (with the exception,
  truncated at 200 chars), a failed capture (with its reason),
  a game-over screen (with title/page), a content-free capture
  (unidentified), a stale poller tick, or a stalled clock
  (baseline vs poller tick). A non-dict capture, a non-int game
  tick, and a non-int baseline all degrade to engage — an
  unidentified screen is never ignored.

`src/dfagent_harness/daemon.py`
- `_planner_tick`, VG-51 gate: the decision now comes from
  `dialogs.textviewer_gate_decision` (the ignore requires
  `is_report_textviewer`, not just "ok and not game-over"), and
  the decision is journalled as `dialog_gate_decision` BEFORE
  the advance can die on it. A capture that RAISES is recorded
  as the capture error (previously swallowed to None, silently).
  A newly journalled decision is also printed
  (`dfh planner: report textviewer gate: <decision> — <reason>`).
  The baseline is read once and shared by the gate and the
  advance call. Nothing else in the branch changes: the advance,
  the synthetic ignore result, the baseline store, and the
  fall-through to the full collect are untouched.
- `_journal_gate_decision(focus, decision, reason)` (new):
  journals `dialog_gate_decision` once per distinct decision —
  the dedup key is focus + decision + reason, so a repeated tick
  on the same popup with identical inputs stays silent (one row
  per decision point, not per tick); a changed input journals
  again. The key clears on a playable screen, so a new popup
  episode journals fresh. Returns True when a row was written.
  Never raises (a failed journal write leaves the dedup unset,
  so the next tick retries instead of silently dropping it).
  New daemon state `_last_gate_decision_key` (init None).
- `format_dialog_advance_failure` gains optional `entry_paused`
  (rendered as `entry_paused=true|false`, non-bool omitted). The
  failure handler passes
  `dialogs.paused_read_entry_paused(exc)`.

`docs/DIALOGS.md`: the VG-51 paragraph gains the gate-decision
row, the `is_report_textviewer` narrowing, the `entry_paused`
segment, and the correction to the "advancing" premise (§2).

### Deliberately NOT changed

- The engage/ignore decision itself: no grace period, no
  never-engage, no backstop change (see §3 for why).
- The A-vs-B kill-switch discriminator design, and no
  kill-switch test was run (the coordinator's live test, on a
  later cycle).
- `dialogs.advance` and `dismiss_current`: no signature or
  behaviour change. The game-over dismiss path is untouched.
- The poller: its paused-only collect is the finding (§2), not
  a bug to fix in this track.

## 2. Force-pause clock semantics — resolved as far as offline evidence goes

### The finding in one line

The stall-engage backstop fires on the 2nd–3rd planner tick by
construction, under either clock model — because the gate's clock
source (the poller's last state) cannot observe the game clock
advancing while the game runs. The VG-51 premise ("leave a report
popup held while the poller's clock proves the game is advancing")
is unachievable with the poller as the clock source. The gate is a
one-tick grace plus a diagnostic, not a proof of advancement.

### Why the poller tick cannot prove advancement

- The poller collects only while the game is already paused
  (`events.py`, `_poll_once_locked`: `if not get_paused(...):
  ... return published` — no collect while running), and
  `last_state` is written only on a paused collect
  (`events.py:1486`, the sole writer). The planner's full collect
  never feeds `poller.last_state` (no other writer exists).
- The gate's `_game_tick` is `absolute_tick_from_state(
  poller.last_state)` (daemon.py `_planner_tick`). While the game
  runs, `_game_tick` is frozen at the last paused collect.
- Trace it under each model (planner tick 30 s, poller 6 s
  running / 10 s paused):
  - **M1 — one-shot pause (flag sticks False, game advances
    with the popup up):** tick 1 ignores (baseline None) and
    stores baseline = poller tick T0. The game runs, so the
    poller never collects; tick 2 sees poller tick T0 ==
    baseline → engages. The backstop fires on tick 2 even
    though the game clock advanced.
  - **M2 — re-asserting pause (popup re-pauses, game frozen):**
    tick 1 ignores, baseline T0. The poller collects the frozen
    game tick T_freeze; tick 2 ignores once more if T_freeze >
    T0 (and stores baseline T_freeze), tick 3 sees poller tick
    == baseline → engages. The backstop fires on tick 2–3.
- Either way the ignore path buys at most 1–2 planner ticks
  (~30–60 s) of non-engagement, not an indefinite hold while the
  clock advances. No code change in this track alters that: any
  clock read that could prove advancement while the game runs
  would violate read safety (§8 — no world-state read while
  running), and the poller is the only clock the gate has.

### M1 vs M2 — which clock model holds for a report textviewer?

**M2 (the popup re-asserts pause; the clock freezes by
construction) is the better-supported model, but it is NOT
proven for the textviewer shape.** The evidence:

For M2:
- **LP-17 live probe, 2026-11-29 (direct, sustained):** an
  in-dwarfmode announcement popup (the Metfevries-conquest
  world-event popup, focus `dwarfmode/Default`) re-paused the
  game within milliseconds of an unpause write:
  `set_paused(False)` verified False, then the next read was
  True; the game advanced only ~2 ticks per ~50 s cycle; after
  dismissal the unpause stuck (False at +3 s and +8 s). The
  popup re-asserts pause while displayed; the flag is the
  enforcement, the popup is the cause. (Coordinator log,
  2026-11-29 ~19:40 UTC.)
- The report textviewer is the same announcement system with
  the same force-pause — the pause is a property of the
  announcement, not of the viewscreen shape. The re-pause agent
  is most plausibly the announcement/popup logic, which exists
  for both shapes.
- The topicmeeting's FIRST textviewer stalls the clock (VG-51
  doc): a textviewer CAN stall the clock. (A meeting screen,
  not a report — but it shows the mechanism exists.)
- No live instance has ever shown the game tick advancing under
  a report textviewer. The ignore path has never been
  live-proved; every instance ended in a DF exit.

For M1 (one-shot pause; the game advances with the popup up):
- A single transient False read: the poller saw pause False at
  08:20:25 while a report popup was up (VG-51 instances 10/11).
  Under M2 that read is the race window between the restore's
  `SetPauseState(False)` and the game's next re-assertion —
  `set_paused`'s own verify read passes the same way (the LP-17
  probe saw verify pass, then True within milliseconds). A
  single False read does not prove sticking; the LP-17 standard
  for "sticks" is False at +3 s/+8 s, never observed for a
  report textviewer.
- The general DF fact that the sim advances behind non-modal
  screens — but a force-pause announcement popup is not a
  normal screen; the LP-17 probe proves the popup re-pauses.

### Corrections to the record

- **VG-42's "does not stick" finding was misattributed — twice.**
  The 70 "pause flag did not stick" events of 2026-11-29 were the
  LP-17 in-dwarfmode announcement popup (focus
  `dwarfmode/Default`, drawn inside dwarfmode, NOT a viewscreen),
  not a textviewer. VG-42's doc says "while a force-pause
  announcement textviewer is up"; VG-51's doc narrows it to "the
  Withered/game-over screen". Both are wrong about which screen:
  the 70 events were the Metfevries-conquest popup. The re-pause
  finding is proven for the announcement popup generally; for
  the textviewer shape specifically it remains the
  best-supported hypothesis, not a proof.
- **Instance 12 re-read (2026-12-01 09:35:01 UTC, row 19030).**
  The frozen poller tick (12012 at the 09:34:19 snapshot AND at
  the 09:35:01 failure) does NOT prove the game tick stalled for
  42 s: the poller had not collected since the reload — the game
  ran between the resume and the popup, and the poller skips
  collects while running. The 42 s is poller staleness, not game
  staleness. What the instance does show: the gate did not
  ignore (no `dialog_text_captured` row), and the failure phase
  was `restore`. With this track's instrumentation the next
  instance will say which: capture-failed vs stalled vs
  game-over vs stale-tick (the `dialog_gate_decision` row), and
  whether the restore death was a read (entry paused) or a
  SetPauseState write (entry running) (the `entry_paused`
  segment). The exit trigger (A vs B) is still NOT pinned.

## 3. Recommendation — no behaviour change; the open question is a live probe

Evaluated against the offline evidence:

- **(i) Never engage a report popup (leave held indefinitely).**
  Cost: the fort sits paused at every report popup until a human
  dismisses it — the daemon keeps collecting/deciding/acting
  through a held popup indefinitely (including the action
  executor's unpause attempts, whose Space fallback is the VG-42
  hole), and report popups are frequent in combat. Autonomy
  effectively ends at the first combat report. Benefit: IF M1+A
  (the game advances with the popup up AND the probe kills DF),
  DF survives. That is a conjunction of two unproven claims;
  under M2 (better supported) the game is frozen anyway, and
  under B (DF exits on its own) DF exits regardless. Certain,
  large autonomy cost for a contingent benefit. NOT implemented.
- **(ii) Engage only after N stalled planner ticks / (iii) only
  after a wall-clock grace period.** These do not change the
  survival outcome in any world: if A, engagement still kills
  after the grace; if B, DF exits during the grace. Their value
  is purely diagnostic (a DF exit during the grace, with zero
  engagement, would be a clean B signal) — and the coordinator
  already owns the cleaner discriminator (the kill-switch run,
  `dialog_advance=false`). Also, "N stalled ticks" inherits the
  broken stall test (§2): it degenerates to "engage N ticks
  after the popup", a plain delay. NOT implemented.
- **(iv) Keep the backstop as-is. RECOMMENDED (for now).** The
  backstop fires on tick 2–3 by construction (§2); the exit risk
  remains, but the next instance is now fully diagnosable
  (engage reason + entry pause state), which is what unblocks
  the A-vs-B call. No behaviour change is clearly supported by
  the offline evidence, so none is made.

**Open question (live probe, coordinator):** with a report
textviewer up, `SetPauseState(False)`, then read the flag at
+3 s/+8 s (the LP-17 standard) and read the tick before/after
(the `is_blocking` paused-read tick, or the poller's next paused
collect). If the flag snaps back True and the tick does not move
→ M2 confirmed for textviewers → then (i) becomes justified IF
the kill-switch run also shows A (DF survives with the advance
off). If the flag sticks False and the tick advances → M1
confirmed → the gate is right in principle and needs a clock
source that can actually observe advancement (the poller cannot;
a candidate is the bus/watcher tick — announcements carry the
game tick at fire time — but it is event-driven, not continuous,
and is future work, not this track).

## 4. Capture failure modes (item 3) — mocked viewscreens

`capture_held_textviewer` CAN return ok False while the focus
probe succeeds: the probe (`get_focus`, a light GUI read) and
the capture (a Lua JSON run) are separate RPC calls, and the
connection can die — or the screen can change — between them.
Modes found (all tested in `tests/test_dialogs.py`, mocked
clients returning canned Lua results):

1. **RPC failure** (TransportError / timeout on `run_lua_json`):
   ok False, `reason` = `capture failed: <exc>`. The daemon
   used to swallow even a RAISED capture to None, silently;
   the gate-decision row now carries the exception.
2. **Non-dict Lua return**: ok False, `reason` = `textviewer read
   returned non-dict`.
3. **Screen changed after the probe**: the Lua read returns ok
   False with `reason` = `current screen is not a textviewer:
   <actual type>` (e.g. `viewscreen_dwarfmodest` — the popup
   closed between probe and capture). The reason carries through
   to the gate row.
4. **No current viewscreen**: ok False, `reason` = `no current
   viewscreen`.
5. **Lua pcall failure**: ok False with an `error` field (the
   gate row falls back to it when no `reason` is present).
6. **Degenerate ok-True capture** (every Lua field read failed
   silently — `dfh_try` returns nil): ok True but title/page/
   text all absent/empty. It identifies nothing: a Withered
   screen whose title/page reads failed would look exactly like
   this. The gate now requires a positively identified report
   (`is_report_textviewer`) and ENGAGES on this shape instead of
   ignoring it. This is the one behavioural narrowing in this
   track, and it follows the VG-51 rule that an unidentified
   screen is never ignored.
7. **Malformed Lua fields** (non-str title/page/text, bool
   line_count): sanitized by `read_textviewer` (None/""/0),
   never a raise; the gate's classifiers handle the sanitized
   shapes.

Known limitation (not fixed): the capture is a point-in-time
read, and the focus string does not distinguish a report
textviewer from a Withered one — a screen change in the
millisecond window between the probe and the capture can
misclassify in either direction. The dangerous direction (a
live Withered screen captured as a report, then ignored) would
need the fort to fall in that exact window; the gate-decision
row records what was captured, so a later audit can see it.

## 5. Tests (offline)

31 new tests, 0 existing tests changed (all pre-existing VG-51
tests pass unchanged):

- `tests/test_dialogs.py` (11 new): `test_is_report_textviewer_table`
  (15 cases: report/help with text, title-only, page-only, both
  game-over shapes, failed capture, degenerate content-free
  capture, non-dict / non-str shapes, empty dict);
  `test_textviewer_gate_decision_table` (23 cases covering every
  engage branch — capture raised, capture failed with reason /
  error-only / bare, game-over with title/page, unidentified,
  stale tick incl. bool/str, stalled incl. moved-back tick,
  malformed baseline degrading to ignore — plus the 200-char
  truncation check); 9 capture failure-mode tests with mocked
  viewscreens (RPC failure, non-dict return, screen changed after
  the probe, no viewscreen, Lua pcall error, non-textviewer focus
  never touching the game, degenerate ok-True capture, malformed
  Lua fields sanitized, report positive control with the real Lua
  helper asserted sent).
- `tests/test_read_safety.py` (8 new, `TestPausedReadEntryPausedStamp`):
  no stamp on an entry-phase failure; entry running on pause
  (_Fail → ReadRefused, phase rides `__cause__`) / pause raw /
  read / restore-get / restore-set failures; entry paused on a
  read failure with the game already paused (no set_paused call
  runs); the lookup walks causes and rejects non-bool stamps
  (int, str). Fresh TransportError instances per test — the stamp
  sits ON the exception, so a shared instance would carry a stale
  stamp into the next test.
- `tests/test_daemon.py` (12 new): 11 in
  `TestVG51ReportTextviewer` — the gate-decision row on ignore
  (baseline + poller tick), on stalled engage (both ticks), on a
  raised capture (the exception text), on a failed capture dict
  (the reason), on game-over (title + page), on a stale tick, on
  a degenerate capture (engages, named unidentified); the row
  deduped across identical ticks; re-journalled when the decision
  changes (ignore → stall); re-journalled after a playable screen
  clears the dedup; the failure row carrying `entry_paused=false`
  on a restore-phase death with a stamped cause — plus
  `test_vg51_followup_entry_paused` in
  `TestFormatDialogAdvanceFailure` (true/false rendered, non-bool
  omitted).

Full offline suite (AGENTS.md invocation, this worktree):
**3580 passed, 2 skipped, 13 deselected, 739 subtests passed**
(3582 collected = 3551 at HEAD 2458b67 + 31 new; the 2 skips are
the pre-existing ones). Ruff: `ruff check src tests scripts`
clean (0.17.6).

## 6. Live proof still owed (coordinator)

1. **Next report popup (updated 2026-12-06):** expect a
   `dialog_gate_decision` row BEFORE any failure, naming the
   decision and its inputs. A first sighting now engages:
   `gate: engage — first sighting (no valid baseline): no
   observed advance; baseline=None poller_tick=<n>`, followed by
   the dismiss/`dialog_dismissed` path. Only a sighting with a
   valid baseline the poller tick moved past may ignore
   (`gate: ignore — ... baseline=<n> poller_tick=<n>`). NO
   silent engage: if the advance runs, its gate row must already
   be in the journal. Live scratch evidence:
   `proof/textviewer-recovery/PROOF.md`.
2. **Next `dialog_advance_failed` row:** expect the
   `entry_paused=` segment — `true` (restore death was the
   comparison read; the connection was already dead) or `false`
   (restore death was the SetPauseState write; candidate A stays
   live). Together with the phase (`:entry` → B-leaning,
   `:pause|:read|:restore` + entry state) this is the sharpest
   offline discriminator short of the kill-switch run.
3. **A failed capture, live:** expect a `dialog_gate_decision`
   row naming it (`capture failed: <reason>` or `capture raised:
   <exc>`) — the instance-12 gap, closed.
4. **The M1-vs-M2 probe (§3):** with a report textviewer up,
   unpause and read the flag at +3 s/+8 s, plus the tick
   before/after. This is the open question; it decides whether
   (i) ever becomes justified.
5. **The A-vs-B discriminator (kill-switch run, unchanged):**
   run with `dialog_advance=false` through the next report
   popup. If DF survives the popup with the advance off, the
   advance's calls are implicated (candidate A); if DF exits
   anyway with no advance, the advance is exonerated (candidate
   B). This track changes nothing about that design or run.
6. **The exit itself:** the DF-exit trigger is NOT pinned and
   the exit may still happen. A DF exit after a report popup
   with this fix deployed does NOT fail this track — but the
   journal must now show the popup's gate decision (item 1)
   and the failure's entry state (item 2), so the exit can be
   attributed instead of guessed at.

## Out of scope / noted, not fixed

- The DF-exit trigger is not pinned offline; candidates A/B as
  in the VG-51 doc, with the discriminating live tests above.
  No change to the dialog path is justified as "the fix for the
  exit" on the offline evidence.
- The poller-as-clock limitation (§2) has no fix inside read
  safety: a tick read while running is forbidden, and the bus/
  watcher tick is event-driven, not continuous. Noted as future
  work if M1 is ever confirmed.
- The M1/HTTP advance path (`POST /v1/control/advance`) still
  engages report popups directly (no ignore gate, no gate row).
  Noted for a future track if the daemon-side gate proves out
  live.

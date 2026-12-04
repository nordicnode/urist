# INTEGRATION.md — LP-17: in-dwarfmode announcement popup, capture-then-dismiss

Track: `track/lp17-announcement-popup` (base `2b3fdf8`). Worktree:
`~/workspace/df-agent-harness-worktrees/lp17-announcement-popup`.
Status: **implemented + offline tests green; NOT proven live.**
LP-17 stays OPEN in the gap register until the live-proof bar
below runs. Do NOT manufacture a popup to prove it — there is no
popup up right now, and a world-event announcement cannot be
summoned on demand.

## 1. The incident (proven live 2026-11-29)

A world-event announcement popup froze the fort for ~1.5 h. The
popup text was:

> The hamlet of Metfevries, a half day's travel to the northeast,
> has been conquered and now looks to your thriving economy for
> its future prosperity. Press Enter to close window.

While it is up the game is force-paused and SetPauseState(False)
cannot stick — 70 `daemon_error` "pause flag did not stick:
wanted False, got True" events resulted. The daemon could not see
it: the focus reads `dwarfmode/Default` with the popup up (it is
drawn inside dwarfmode, not a viewscreen), so the focus check
passes and `dialogs.advance` has nothing to dismiss. The
coordinator cleared it live with one Enter keypress via RFR
PassKeyboardEvent (sym 13, same shape as the daemon's existing
`_send_space_key`); after dismissal the unpause stuck (False at
+3s/+8s) and the game resumed at ~3000 ticks/min.

## 2. Standing rule — capture-then-dismiss (Mikey, 2026-11-29, non-negotiable)

The daemon must NOT just auto-dismiss these popups. The popup
text is information the LLM needs. Capture-then-dismiss, in that
order:

1. When a popup is detected, READ ITS FULL TEXT FIRST.
2. FEED THAT TEXT into the agent's observation stream as a
   world-event announcement — the same path as other events the
   LLM sees each tick (journal + event bus), so it lands in the
   journal/event feed and can reach the diary. The Metfevries
   text is trade/diplomacy context the agent must not miss.
3. ONLY THEN press Enter to dismiss.

A dismissal that drops the text is a bug, not a fix. The rule is
recorded in `src/dfagent_harness/announcement_popup.py` (module
docstring and a comment at the dismissal site) and enforced
structurally: `resolve_popup` calls the daemon's `record`
callback before any key event is sent, and if recording raises,
no Enter is sent at all. **No event data is ever silently
discarded.**

## 3. Research findings — detection routes evaluated

| Route | Verdict |
|---|---|
| (a) Stuck-unpause counter | **CHOSEN as the trigger.** N consecutive ticks where the daemon wanted unpaused but the pause flag read True — exactly the observed symptom (70 failures). One integer, checked every tick, no game reads. A deliberate pause never produces one: the daemon pauses deliberately between ticks, but a popup is only suspected when unpause was REQUESTED and REFUSED. Threshold 3: the known reload flake (ACTIONS.md) was first seen failing SetPauseState(False) twice in a row after a world reload — but a later live observation was THREE in a row (live fort, 2026-12-01, coordinator log), so the flake is NOT bounded at two and three consecutive tick-level failures CAN be the flake. The counter also counts only refusals on the daemon's tick-end unpause path (note_unpause_failure in that path's except); a Space-fallback firing inside an action's set_paused (send_space=True) never reaches the counter — the live 3-in-a-row were firings on that path, which is why the loop recovered on its own without tripping the popup suspicion. The counter cannot tell a flake from a force-pause by count alone; the threshold is a tripwire, not a proof. |
| (b) Announcement text via DFHack | **CHOSEN as the capture.** `df.global.world.status.announcements` via the existing `reports.lua` (`observe.collect(..., sections=("reports",))`) — the same source the event poller's DiffDetector already diffs. The popup displays an announcement, so the newest announcement at detection time is the popup's text, read EXACTLY. No new Lua needed. |
| (c) Screenshot of Xvfb :99 + OCR | **REJECTED.** There is no tesseract (or similar) on the VM (`which tesseract` → nothing), and an OCR guess would hand the LLM garbled text as fact. The capture record still carries `source` (`"dfhack-announcements"`) so a future OCR fallback, if one is ever proven, must mark itself as such. |

Open question (flagged plainly, not papered over): **it is
UNPROVEN that the popup's text is the newest entry in
`world.status.announcements` while the popup is up.** It should
be — the popup displays an announcement — but no live popup has
been observed with the reports section read at the same time.
The live-proof bar (§7) checks exactly this. If a live popup's
text is NOT in the announcements vector, the capture route is
wrong and this track's design must be revisited (the fallback
would need a new probe — screenshot + OCR tooling does not exist
on the VM today).

## 4. Research findings — dismissal route evaluated

- **DFHack Lua dismissal: does not exist for this popup.** The
  popup is not a viewscreen, so `dfhack.screen.dismiss` has no
  screen to dismiss, and no DFHack API exposes the in-dwarfmode
  announcement window (the announcement list is data, not the
  window). This was evaluated, not assumed: the 2026-11-27
  standing rule (prefer a proper programmatic dismissal route
  where one exists) was followed, and there is none here.
- **Enter via RFR PassKeyboardEvent (sym 13): CHOSEN, PROVEN
  live.** Enter is the popup's own close key ("Press Enter to
  close window"), and the coordinator cleared the live popup with
  exactly one Enter on 2026-11-29. This is a narrow,
  Mikey-directed exception to the no-keystrokes rule — Enter only,
  only for an in-dwarfmode announcement popup, only after the
  text has been recorded, capped at 3 attempts. Same down/up
  shape as `actions._send_space_key` (types 2/3, states 1/0).

## 5. What was built (this track, offline only)

- `src/dfagent_harness/announcement_popup.py` — the detector
  module. Pure logic + thin DFHack/RFR wrappers, following the
  `dialogs.py` / `dfhack_rpc` patterns:
  - `StuckUnpauseCounter` — `note_failure() -> bool` (True at
    threshold 3), `note_success()` resets, `tripped` property.
    Bad thresholds raise `ValueError`.
  - `extract_newest_announcement(reports)` — pure parser over
    the `reports.lua` output shape. Newest = last entry of the
    chronological tail. Returns `{"ok", "record"}` where the
    record stores the text VERBATIM plus `year`, `time`,
    `announcement_count`, `source="dfhack-announcements"`, and
    `key` in the poller's `"year|time|text"` format (so the bus
    dedup key `report:<key>` aligns with the poller's own report
    events). Malformed input never raises — `ok=False` with the
    reason naming what was wrong. Empty/whitespace-only text is
    not a capture.
  - `read_reports(client)` — paused read of the `reports`
    section (`paused_read(..., restore=False)`: the game is
    force-paused by the popup, and restore must not attempt an
    unpause that would fail while the popup is up).
  - `verify_cleared(client)` — focus still
    `dwarfmode/Default`, then the pause flag sticks False when
    unpaused (raw RFR calls — deliberately NOT
    `actions.set_paused`, whose Space fallback would toggle pause
    state while the outcome is unknown). Re-pauses afterwards.
  - `AnnouncementPopupDetector` — counter + `last_captured_key`
    across ticks. A retry after a failed dismissal re-sends
    Enter but does NOT re-record the same announcement (the diary
    feed must not get a duplicate).
  - `resolve_popup(client, record, *, detector, max_attempts=3,
    collect_fn=None)` — the orchestrator. Capture → record →
    Enter (up to 3) → verify. If `record` raises, no Enter is
    sent. Returns an audit dict (`ok`, `record`, `attempts`,
    `already_recorded`, `verification`, `reason`). A failed
    dismissal returns `ok=False` with a reason naming the stuck
    popup — loud, capped, never a silent retry loop.
- `src/dfagent_harness/day_events.py` — one-line fix the
  observation feed needs: `"conquered"` added to
  `_KEEP_SUBSTRINGS`. Without it the diary feed DROPS the
  Metfevries text as unrecognised noise (verified: the new test
  fails without the substring). This is the diary half of
  "the text must reach the diary".
- Tests: `tests/test_announcement_popup.py` (31 tests) and one
  new test in `tests/test_day_events.py`. Ordering is enforced by
  `test_resolve_records_before_dismissal` (shared call log:
  `["record", "enter"]`) and
  `test_resolve_record_failure_sends_no_enter` (record raising →
  zero keys sent). Both were mutation-checked: reversing the
  order in the module fails both tests; removing `"conquered"`
  fails the diary-feed test.

## 6. Daemon wiring — EXACT snippet (coordinator's; this track changes no daemon code)

Three edits in `src/dfagent_harness/daemon.py`:

### 6a. State — in `Daemon.__init__`, next to `_last_liaison_focus`

```python
        # LP-17: in-dwarfmode announcement popup detector — the
        # stuck-unpause counter plus the last captured announcement
        # key (one daemon run; see announcement_popup.py).
        from .announcement_popup import AnnouncementPopupDetector
        self._popup_detector = AnnouncementPopupDetector()
```

### 6b. Tick end — replace the unpause block at the end of `_planner_tick`

Current code (end of `_planner_tick`, after "Leave the game
running between ticks"):

```python
        if self._loop_paused:
            return
        with self.lock:
            if get_paused(self.client):
                set_paused(self.client, False)
```

Replacement:

```python
        if self._loop_paused:
            return
        with self.lock:
            if get_paused(self.client):
                try:
                    set_paused(self.client, False)
                except Exception:
                    # LP-17: a refused unpause may be an
                    # in-dwarfmode announcement popup (force-pause;
                    # focus stays dwarfmode/Default, so
                    # dialogs.advance never sees it). Count it; at
                    # threshold, capture then dismiss. Unless the
                    # resolve clears the popup the exception still
                    # propagates to the loop's daemon_error log.
                    if self._popup_detector.note_unpause_failure():
                        if self._resolve_announcement_popup():
                            return
                    raise
                self._popup_detector.note_unpause_success()
```

Notes: the counter is fed ONLY here — one failure per tick whose
`set_paused(False)` raised, one success per tick whose unpause
stuck. A deliberate pause never touches it. After a successful
resolve the tick returns with the game paused (the verifier
re-pauses); the next tick unpauses normally — at most one 30 s
paused interval is lost, and no spurious Enter follows, because
the resolve only runs when the counter trips again (3
consecutive failures). The resolve runs under `self.lock`, like
the rest of the tick's RPC.

### 6c. New method — `_resolve_announcement_popup` on the daemon

```python
    def _resolve_announcement_popup(self) -> bool:
        """LP-17: capture-then-dismiss a suspected announcement popup.

        Runs only when the focus is dwarfmode/Default (the popup
        lives inside dwarfmode; any other focus belongs to
        dialogs.advance). Returns True when the popup was captured
        and dismissed and the unpause now sticks.
        """
        from . import dialogs
        from .announcement_popup import resolve_popup
        from .events import make_event
        if self.client is None:
            return False
        try:
            focus = dialogs.current_focus(self.client)
        except Exception:
            return False
        if focus != "dwarfmode/Default":
            return False
        tick = None
        year = None
        last = self.poller.last_state if self.poller is not None else None
        status = (last or {}).get("status") or {}
        tick = status.get("year_tick")
        year = status.get("year")

        def record(rec):
            # CAPTURE-THEN-DISMISS: this runs BEFORE any Enter is
            # sent (enforced inside resolve_popup). Journal first
            # (durable, verbatim), then the bus (the observation
            # stream the LLM and the diary read).
            detail = (
                f"world announcement (tick {tick}, year "
                f"{rec.get('year')}, time {rec.get('time')}, "
                f"source {rec.get('source')}): {rec['text']}")
            self.journal.log_event(
                "world_announcement", detail,
                tick=tick if isinstance(tick, int) else None)
            if self.bus is not None:
                self.bus.publish(make_event(
                    "report", "notice",
                    {"text": rec["text"], "pos": None,
                     "announcement": True,
                     "source": "announcement-popup"},
                    tick=tick if isinstance(tick, int) else None,
                    year=year if isinstance(year, int) else None,
                    dedup_key=f"report:{rec['key']}"))

        audit = resolve_popup(self.client, record,
                              detector=self._popup_detector)
        if audit.get("ok"):
            self.journal.log_event(
                "dialog_dismissed",
                f"announcement popup -> dwarfmode/Default "
                f"(attempts={audit.get('attempts')}); "
                f"text: {audit['record']['text'][:200]}")
            return True
        self.journal.log_event(
            "dialog_blocked",
            f"announcement popup stuck: {audit.get('reason')}")
        return False
```

### How the text reaches the model (observation-feed half)

Three paths, all from the one capture — the text is recorded
once and fanned out, never re-read:

1. **Journal** (`journal.db`, kind `world_announcement`) —
   durable, verbatim text + tick + in-game year/time + source.
   The coordinator can check it directly.
2. **Event bus** (`events.jsonl`, kind `report`,
   `announcement=True`, `dedup_key=report:<key>`) — the same
   shape the poller's DiffDetector emits for any new
   announcement, so the diary feed (`day_events.read_day_events`)
   picks it up as a fort report. The dedup key aligns with the
   poller's, so if the poller also fires for the same
   announcement the bus keeps one copy. (This also closes the
   poller-baseline hole: an announcement already in the tail when
   the poller baselined never fires a poller report event — the
   LP-17 capture records it anyway.)
3. **Snapshot** — the next tick's full collect renders the
   announcement in the snapshot's Announcements section
   (`observe.py` / assembler), as it does for every announcement.
   No new snapshot section: the announcement is game state, and
   the existing section carries it.

Token cost: 0 in the steady state (no popup, no section). One
`report` event + one journal row when a popup fires, and the
announcement's one line in the snapshot's existing Announcements
section — the same cost as any other announcement.

## 7. Live-proof bar (UNVERIFIED — the coordinator's call)

Do NOT manufacture a popup. Wait for a real world-event
announcement popup on the live fort (focus
`dwarfmode/Default`, unpause refused), then check, in order:

1. The daemon's stuck counter trips after 3 refused unpauses
   (not 70 — the incident's count must never recur).
2. **The journal carries a `world_announcement` event with the
   popup's FULL text, timestamped BEFORE the dismissal** (check
   the journal row's `at` against the `dialog_dismissed` row).
   The text must match the popup text on screen verbatim.
3. The bus `events.jsonl` carries the matching `report` event,
   and the next diary feed for that day lists the announcement
   in `reports` (not `dropped_reports`).
4. The popup is gone, focus `dwarfmode/Default`, and the pause
   flag sticks False when unpaused (game resumes).
5. The newest announcement in `world.status.announcements` at
   detection time IS the popup text — this confirms the §3 open
   question. If it is not, LP-17's capture route is wrong: do
   not dismiss on a stale capture; report back and revisit.

Until that runs, LP-17 stays OPEN and this document stays
marked UNVERIFIED.

## 8. What this deliberately does NOT do

- No daemon change in this track (the wiring above is the
  coordinator's to land).
- No new snapshot section, no new Lua probe, no OCR.
- No Enter outside `resolve_popup`, and none before the text is
  recorded. The Space fallback in `actions.set_paused` is
  untouched and is not used by the verifier.
- No re-recording: a retried dismissal never journals the same
  announcement twice.
- A failed dismissal is `dialog_blocked` + a raised tick error,
  never a silent retry: the game stays force-paused and the
  coordinator sees it, exactly like any other blocking modal.

## 9. Box popups are a different shape (2026-12-04, artifact-dialog-gate track)

A BOX announcement (`MADE_ARTIFACT` and kin) is NOT this
popup: it lives in `df.global.world.status.popups`, the focus
stays `dwarfmode/Default`, and `SetPauseState(False)` STICKS
while it is up — so the stuck-unpause counter never trips and
this module's `resolve_popup` never runs for it. Live S2
2026-12-04: an artifact box sat up ~2 h while decisions kept
landing. The box has its own path in the same module
(`read_popups.lua`, `resolve_box_popup`, `BoxPopupDetector`,
`Daemon._check_box_popup`, once per planner tick) with the same
capture-then-dismiss rule (full text from the popups vector,
journal + bus first, Enter only after). Non-BOX announcements
do not land in the vector (probe6: `MOOD_BUILDING_CLAIMED` via
`showAutoAnnouncement` → popups empty, no box visible, unpause
sticks), so the two paths do not overlap: this one only runs
when the tick-end unpause is refused. See `docs/DIALOGS.md`
(the announcement BOX section) for the full account, including
the open question of what refused the unpause at the live
2026-12-04 08:45 mood claim.

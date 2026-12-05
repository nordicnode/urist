"""In-dwarfmode announcement popup: capture-then-dismiss (LP-17).

The problem (proven live 2026-11-29): a world-event announcement
popup froze the fort for ~1.5 h. The popup text was::

    The hamlet of Metfevries, a half day's travel to the northeast,
    has been conquered and now looks to your thriving economy for
    its future prosperity. Press Enter to close window.

While it is up the game is force-paused and SetPauseState(False)
cannot stick — 70 ``daemon_error`` "pause flag did not stick:
wanted False, got True" events resulted. The daemon could not see
it: the focus reads ``dwarfmode/Default`` with the popup up (it is
drawn inside dwarfmode, not a viewscreen), so the focus check
passes and ``dialogs.advance`` has nothing to dismiss. The
coordinator cleared it live with one Enter keypress via RFR
PassKeyboardEvent (sym 13); after dismissal the unpause stuck
(False at +3s/+8s) and the game resumed at ~3000 ticks/min.

STANDING RULE (Mikey's correction, 2026-11-29, non-negotiable):
the daemon must NOT just auto-dismiss these popups. The popup
text is information the LLM needs. Capture-then-dismiss, in that
order: read the full text FIRST, feed it into the agent's
observation stream (journal + event bus, the same path other
world events take), and ONLY THEN press Enter. **No event data is
ever silently discarded.** A dismissal that drops the text is a
bug, not a fix. This module enforces the order structurally:
:func:`resolve_popup` calls the caller-supplied ``record``
callback with the captured text before any key event is sent, and
if recording raises, no Enter is sent at all.

Detection (two signals, cheapest first):

1. Stuck-unpause counter (:class:`StuckUnpauseCounter`). The
   daemon counts consecutive ticks where it wanted the game
   unpaused but the pause flag read True. That is exactly the
   symptom observed (70 failures). A deliberate pause never
   produces one — the daemon pauses deliberately between ticks,
   but a popup is only suspected when unpause was REQUESTED and
   REFUSED. Threshold is 3: the known reload flake (ACTIONS.md)
   fails SetPauseState(False) at most twice in a row after a world
   reload, and the tick-end unpause surfaces refusals that stay
   blocked as counted failures (VG-46 retries once with Space
   when no live popup can be up — empty log or provably stale
   newest announcement — so a flake that the retry clears never
   reaches this counter) — so three consecutive tick-level
   failures is not the flake, it is a force-pause. Cheap: one
   integer, checked every tick, no game reads.
2. Announcement text via DFHack (``reports.lua``,
   ``df.global.world.status.announcements`` — the same source the
   event poller's DiffDetector already diffs). The popup displays
   an announcement, so the newest announcement at detection time
   is the popup's text, read EXACTLY — no OCR. OCR was evaluated
   and rejected: there is no tesseract (or similar) on the VM, and
   an OCR guess would hand the LLM garbled text as fact. The
   capture therefore returns ``source="dfhack-announcements"``;
   the record shape still carries ``source`` so a future OCR
   fallback, if one is ever proven, must mark itself as such.

Dismissal route: Enter via RFR PassKeyboardEvent (sym 13), the
same shape as ``actions._send_space_key``. A DFHack Lua dismissal
route was evaluated and does not exist for this popup: the popup
is not a viewscreen, so ``dfhack.screen.dismiss`` has no screen
to dismiss, and no DFHack API exposes the in-dwarfmode
announcement window (the announcement list is data, not the
window). Enter is the game's own close key for that window, and
it is PROVEN live (2026-11-29, coordinator). This is a narrow,
Mikey-directed exception to the no-keystrokes rule — Enter only,
only for an in-dwarfmode announcement popup, only after the text
has been recorded, capped at 3 attempts. After dismissal the
module verifies: focus still ``dwarfmode/Default``, and the pause
flag now sticks False when unpaused (raw RFR calls, no Space
fallback — a Space here would toggle pause state while the
outcome is still unknown).

Failure is loud, never a silent retry loop: after
``MAX_DISMISS_ATTEMPTS`` failed attempts ``resolve_popup``
returns ``ok=False`` with the reason naming the stuck popup, so
the daemon can journal ``dialog_blocked`` and escalate the same
way it does for any other blocking modal. The daemon wiring
(including the journal + bus recording callback) is specified in
``docs/integrations/INTEGRATION-lp17-announcement-popup.md`` — this module never
touches the daemon, the journal, or the bus itself.

The BOX popup (a third shape, 2026-12-04): an announcement whose
``announcements.txt`` entry carries BOX (``MADE_ARTIFACT`` and
kin) is shown in a box over dwarfmode — "Press Enter to close
window" — and pauses the game, but it is NOT a force-pause: the
pause is an ordinary pause flag, so ``SetPauseState(False)``
STICKS while the box is up and the clock runs on behind it. The
focus stays ``dwarfmode/Default``. Both existing detectors are
blind to it: the dialog gate only engages non-dwarfmode foci,
and the LP-17 stuck-unpause counter only counts REFUSED
unpauses — a box never refuses one. Live S2 2026-12-04: Kib
Rakustzim's artifact box sat up ~2 h while decisions kept
landing; only a human watching the screen could see it, and the
daemon logged nothing about it at all. Proven on scratch the
same day (``showAutoAnnouncement(MADE_ARTIFACT)`` — the game's
own announcement path): focus ``dwarfmode/Default``, pause flag
set but unpause sticks, clock advancing ~100 ticks/s with the
box up, and the box visible in a screenshot while the daemon
saw nothing. The signal is ``df.global.world.status.popups`` —
one entry per queued box, in display order, with the FULL text
in one entry (the reports list splits the same announcement
into line fragments, so the popups vector — not reports — is
the box capture source). One Enter advances the queue by one
box; the vector drains to empty, which is the "box gone"
signal (``verify_box_cleared``). :func:`resolve_box_popup`
mirrors :func:`resolve_popup`'s capture-then-dismiss ordering
(record first, Enter only after; a failed record sends no
Enter) and caps Enters per call at ``MAX_DISMISS_ATTEMPTS``,
with a per-text budget in :class:`BoxPopupDetector` so a box
that Enter cannot clear never loops silently. The daemon checks the
queue once per planner tick on a playable screen (see
``daemon._check_box_popup``); a stuck box journals
``dialog_blocked`` (deduped) and the tick CONTINUES — the box
never blocks the clock or the daemon's actions, so it must
never skip decisions. The VG-46 Space guard is untouched: the
box path sends Enter only, never Space.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from dfhack_rpc import DFHackClient
from dfhack_rpc.proto import CoreProtocol_pb2 as core
from dfhack_rpc.proto import RemoteFortressReader_pb2 as rfr

from .store import TICKS_PER_YEAR

# Consecutive tick-level unpause failures before a popup is
# suspected. 3, not 1: the known reload flake fails at most twice
# in a row (and set_paused already absorbs it with its Space
# retry), so 3 is past the flake and far short of the 70 failures
# the live incident accumulated before anyone noticed.
STUCK_UNPAUSE_THRESHOLD = 3

# Enter attempts per resolve. A failed dismissal is a loud, named
# failure after this many — never an unbounded retry loop.
MAX_DISMISS_ATTEMPTS = 3

# SDL 1.2 keysym for Return/Enter (PROTOCOL.md §2.6). The popup's
# own close key: "Press Enter to close window".
ENTER_SYM = 13

# Capture source recorded on every captured announcement. Exact
# DFHack text, never an OCR guess (no OCR tool exists on the VM).
SOURCE_DFHACK_ANNOUNCEMENTS = "dfhack-announcements"

MAP_FOCUS = "dwarfmode/Default"


# -- stuck-unpause counter ------------------------------------------------

class StuckUnpauseCounter:
    """Consecutive ticks where unpause was requested and refused.

    The daemon feeds this from the end of its tick: one
    :meth:`note_failure` per tick whose ``set_paused(False)`` raised
    "pause flag did not stick", one :meth:`note_success` per tick
    whose unpause stuck. A deliberate pause never touches it —
    only a REQUESTED unpause that was REFUSED counts — so ordinary
    paused states cannot false-positive. ``tripped`` is True once
    the count reaches :data:`STUCK_UNPAUSE_THRESHOLD`.
    """

    def __init__(self, threshold: int = STUCK_UNPAUSE_THRESHOLD) -> None:
        if not isinstance(threshold, int) or isinstance(threshold, bool) \
                or threshold < 1:
            raise ValueError(
                f"threshold must be a positive int, got {threshold!r}")
        self.threshold = threshold
        self.count = 0

    def note_failure(self) -> bool:
        """One more tick wanted unpaused but stayed paused.

        Returns True when the threshold is reached (a popup is now
        suspected and the caller should run the capture).
        """
        self.count += 1
        return self.count >= self.threshold

    def note_success(self) -> None:
        """The unpause stuck: the game is running again, reset."""
        self.count = 0

    @property
    def tripped(self) -> bool:
        return self.count >= self.threshold


# -- capture: newest announcement -----------------------------------------

def announcement_key(year: Any, time_: Any, text: str) -> str:
    """Dedup key for one announcement, in the poller's format.

    Matches ``events._report_key`` ("year|time|text") so the bus
    dedup key (``report:<key>``) aligns with the poller's own
    report events for the same announcement.
    """
    return f"{year}|{time_}|{text}"


def extract_newest_announcement(
        reports: Any) -> dict[str, Any]:
    """Pick the popup's text out of a ``reports`` section dict.

    ``reports`` is the ``reports.lua`` output shape (the same dict
    ``observe.collect(..., sections=("reports",))`` returns under
    ``"reports"``): ``{"announcements": [{text, year, time,
    announcement_type, ...}], "announcement_count": N}``. The list
    is chronological (a tail of the announcement vector), so the
    NEWEST announcement — the one whose popup is up — is the last
    entry.

    Returns ``{"ok": True, "record": {...}}`` or ``{"ok": False,
    "reason": ...}``. The record stores the text VERBATIM (plus
    source, year/time, the game's ``announcement_type`` name when
    the entry carries one, and count) so the diary can use it
    later.
    Malformed input (the Lua JSON is untrusted) never raises: it
    returns ``ok=False`` with the reason naming what was wrong.
    An empty or whitespace-only text is not a capture — there is
    nothing to record, and dismissing on it would discard the
    popup's content unseen.
    """
    if not isinstance(reports, dict):
        return {"ok": False, "reason":
                f"reports section is not an object: {type(reports).__name__}"}
    anns = reports.get("announcements")
    if not isinstance(anns, list):
        return {"ok": False, "reason":
                "reports section has no announcements list"}
    entries: list[dict[str, Any]] = []
    for entry in anns:
        if not isinstance(entry, dict):
            continue
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        entries.append(entry)
    if not entries:
        return {"ok": False, "reason":
                "no announcement with text in the reports section"}
    newest = entries[-1]
    text = newest["text"]
    year = newest.get("year")
    time_ = newest.get("time")
    count = reports.get("announcement_count")
    atype = newest.get("announcement_type")
    return {"ok": True, "record": {
        "text": text,
        "year": year if isinstance(year, int) and not isinstance(year, bool)
        else None,
        "time": time_ if isinstance(time_, int) and not isinstance(time_, bool)
        else None,
        "announcement_type": atype if isinstance(atype, str)
        and atype.strip() else None,
        "announcement_count": count if isinstance(count, int)
        and not isinstance(count, bool) else None,
        "source": SOURCE_DFHACK_ANNOUNCEMENTS,
        "key": announcement_key(year, time_, text),
    }}


def reports_have_no_announcement(reports: Any) -> bool:
    """True only when the reports section provably holds no announcement.

    VG-46 (post-reload pause flake): after a world reload
    ``SetPauseState(False)`` sometimes fails to stick while the
    reports section is COMPLETELY EMPTY (0 announcements) — there
    is no popup to clear, so the LP-17 capture path can never
    resolve it. The tick-end unpause may then retry with a Space
    keypress, but ONLY when this returns True: no announcement
    exists, so no announcement popup (the only force-pause
    textviewer) can be up and the Space cannot land in a modal
    (VG-42).

    The bar is deliberately strict, and fails safe (False) on
    anything uncertain: ``reports`` must be a dict WITH an
    ``announcements`` list, and no entry in that list may carry
    non-empty text. A missing/malformed list is a failed or
    partial read, not an empty one — a modal could be up but
    unreadable, so no Space. Any text-bearing entry (even a stale
    one) makes this return False: the VG-46 follow-up consults
    :func:`newest_announcement_is_stale` separately for the stale
    case, so this predicate keeps its strict "provably empty"
    meaning.
    This mirrors :func:`extract_newest_announcement`'s notion of
    "nothing to capture" but distinguishes "list present and
    text-free" from "list missing", which the capture reason
    strings do not.
    """
    if not isinstance(reports, dict):
        return False
    anns = reports.get("announcements")
    if not isinstance(anns, list):
        return False
    for entry in anns:
        if not isinstance(entry, dict):
            continue
        text = entry.get("text")
        if isinstance(text, str) and text.strip():
            return False
    return True


# VG-46 follow-up: minimum age (game ticks) of the newest
# announcement for the tick-end Space retry to treat the reports
# log as stale rather than a live popup. A live popup freezes the
# clock at its firing tick, so its age is at most a frame or two
# of display latency (the game advances one tick per frame); 10
# ticks is several times that bound, while the live stale cases
# are 251 and 16678 ticks old (see
# :func:`newest_announcement_is_stale`).
STALE_ANNOUNCEMENT_MIN_AGE_TICKS = 10


def newest_announcement_age(reports: Any, now_year: Any,
                            now_year_tick: Any) -> Optional[int]:
    """Age in game ticks of the newest text-bearing announcement.

    VG-46 planner path (2026-12-04): the tick-end Space guard
    needs the NUMBER, not just stale-or-not — the guard's decision
    (fired / blocked + which input blocked it) must be visible in
    the daemon log and the journal, and a bare boolean cannot say
    "blocked, newest 6 ticks old". Returns None when the age
    cannot be established: no text-bearing announcement, a
    missing/non-integer year or time on it or on the clock, or an
    announcement from the future (negative age). The empty-log
    case is NOT an age — it has no newest announcement — and
    stays with :func:`reports_have_no_announcement`.
    """
    if not isinstance(now_year, int) or isinstance(now_year, bool):
        return None
    if not isinstance(now_year_tick, int) \
            or isinstance(now_year_tick, bool):
        return None
    capture = extract_newest_announcement(reports)
    if not capture.get("ok"):
        return None
    rec = capture.get("record")
    if not isinstance(rec, dict):
        return None
    ann_year = rec.get("year")
    ann_time = rec.get("time")
    try:
        from .clock import absolute_tick
        age = absolute_tick(now_year, now_year_tick) - absolute_tick(
            ann_year, ann_time)
    except (TypeError, ValueError):
        return None
    if age < 0:
        return None
    return age


def newest_announcement_is_stale(reports: Any, now_year: Any,
                                 now_year_tick: Any, *,
                                 min_age_ticks: int =
                                 STALE_ANNOUNCEMENT_MIN_AGE_TICKS
                                 ) -> bool:
    """True only when the newest announcement provably predates any
    live popup — the reports log is stale, not a modal.

    VG-46 follow-up (2026-12-03): the first VG-46 guard blocked
    the tick-end Space retry on ANY text-bearing reports entry,
    but the reports list is a LOG, not a list of open popups. The
    live post-reload failures (journal ``daemon_events`` rows
    847/851) had 20 stale entries — a yak birth, skill gains, a
    brew cancel — and the retry never fired. The age of the
    NEWEST announcement against the CURRENT game clock tells a
    stale log from a live popup:

    * An announcement's ``year``/``time`` is ``cur_year`` /
      ``cur_year_tick`` at firing, the same clock as the status
      ``year_tick`` (5,410 bus events checked: none with a
      ``time`` after its observation tick).
    * A live announcement popup force-pauses the game, freezing
      that clock at the firing tick — so a live popup's
      announcement is ~0 ticks old.
    * If the newest announcement is older than now by more than
      ``min_age_ticks``, the clock advanced past its firing, so no
      popup can be up for it — and none can be up for any OLDER
      entry either: a popup for an older announcement would have
      frozen the clock at ITS firing, so nothing newer could
      exist. (The list is chronological; the newest entry is the
      last text-bearing one, per :func:`extract_newest_announcement`.)

    Live grounding: the gray-langur interruption (rows 855/856)
    fired at year 333, time 38539 and was first observed at tick
    38790 — age 251, the game having run on past it, so no popup
    was up for it then either (LP-17's Enter there was a no-op
    into the map view; the flake cleared on the third attempt).
    The same shape recurred hours earlier (rows 230/234/238/239:
    a "has become a Farmer" announcement, age 16678). A fresh
    announcement (age 0) still blocks — that is the true
    live-popup shape, and the Space must never go near it.

    Fails safe (False) on anything uncertain: no text-bearing
    announcement, a missing/non-integer year or time on it or on
    the clock, an announcement from the future (negative age), or
    an invalid ``min_age_ticks``. The empty-log case is NOT stale
    by this predicate — it has no newest announcement — and stays
    with :func:`reports_have_no_announcement`.

    Defined in terms of :func:`newest_announcement_age`: one
    definition of the age, shared with the VG-46 guard's
    decision logging (which needs the number, not just the
    verdict).
    """
    if not isinstance(min_age_ticks, int) \
            or isinstance(min_age_ticks, bool) or min_age_ticks < 0:
        return False
    age = newest_announcement_age(reports, now_year, now_year_tick)
    return age is not None and age > min_age_ticks


def space_recovery_guard(client: DFHackClient, *,
                         read_clock: Optional[Callable[
                             [DFHackClient], Optional[tuple[int, int]]]
                         ] = None) -> dict[str, Any]:
    """May a Space keypress recover a stuck unpause right now?

    ONE guard, two callers (2026-12-05): the daemon's tick-end Space
    retry (VG-46) and an action wait's burst unpause. The Space
    fallback is the proven post-reload recovery (ACTIONS.md flake),
    but an in-dwarfmode announcement POPUP force-pauses the game
    while the focus stays ``dwarfmode/Default`` (VG-46/LP-17), so a
    playable focus alone is NOT proof that no modal is up. Space is
    allowed only when:

    * the focus is exactly ``dwarfmode/Default`` — the fortress map.
      This is deliberately stricter than "some playable screen": a
      popup keeps exactly this focus (which is why the reports check
      below exists), while any other screen (a textviewer, the unit
      list, a DFHack menu, an unreadable probe) refuses, AND
    * the reports section provably holds no announcement, or its
      newest entry is provably STALE against a fresh clock
      (:func:`newest_announcement_is_stale` — a live popup freezes
      the clock at its firing tick, so a stale newest entry proves
      no popup is up for it or anything older).

    Every other input blocks: a fresh newest announcement, an
    unreadable/malformed reports read, an unreadable clock, an
    unreadable newest entry. An unreadable input is never proof.

    Returns ``{allowed, blocked, focus, reports_empty,
    newest_age, now}``; ``blocked`` names the input that refused and
    is None when allowed. Never raises.

    ``read_clock`` is the caller's fresh ``(year, year_tick)`` read
    (the daemon passes its own so its patch points stay intact);
    the default is :func:`read_game_date`.
    """
    outcome: dict[str, Any] = {
        "allowed": False, "blocked": None, "focus": None,
        "reports_empty": None, "newest_age": None, "now": None}
    if client is None:
        outcome["blocked"] = "no-client"
        return outcome
    from . import dialogs

    try:
        focus = dialogs.current_focus(client)
    except Exception:  # noqa: BLE001 - a failed guard read is
        # "do not send Space", never a crash.
        outcome["blocked"] = "focus-read-failed"
        return outcome
    outcome["focus"] = focus
    if focus != "dwarfmode/Default":
        outcome["blocked"] = "focus"
        return outcome
    try:
        reports = read_reports(client)
    except Exception:  # noqa: BLE001 - see above.
        outcome["blocked"] = "reports-read-failed"
        return outcome
    clock = read_clock or read_game_date
    if reports_have_no_announcement(reports):
        # Empty log: no popup can be up. The clock is read
        # best-effort for the decision record only — the decision
        # does not depend on it.
        outcome["reports_empty"] = True
        outcome["now"] = clock(client)
    else:
        # Non-empty log: only a provably stale newest announcement
        # clears the retry. A fresh newest announcement, an
        # unreadable newest, or an unreadable clock blocks it — a
        # popup may be up for the fresh entry.
        outcome["reports_empty"] = False
        now = clock(client)
        outcome["now"] = now
        if now is None:
            outcome["blocked"] = "clock-unreadable"
            return outcome
        age = newest_announcement_age(reports, now[0], now[1])
        outcome["newest_age"] = age
        if age is None:
            outcome["blocked"] = "newest-unreadable"
            return outcome
        if not newest_announcement_is_stale(reports, now[0], now[1]):
            outcome["blocked"] = "fresh-announcement"
            return outcome
    outcome["allowed"] = True
    return outcome


def read_game_date(client: DFHackClient) -> Optional[tuple[int, int]]:
    """Fresh ``(year, year_tick)`` via one Lua read, or None.

    Moved here (2026-12-05) from ``daemon.py`` so the Space guard and
    the save-name guards share one reader; ``daemon._read_game_date``
    is now an alias. Never raises: an unreachable DF or an
    unparseable read is "unknown" and the caller fails safe.
    """
    if client is None:
        return None
    try:
        out = client.run_lua(
            "print(df.global.cur_year, df.global.cur_year_tick)")
    except Exception:  # noqa: BLE001 - unknown, fail safe
        return None
    return parse_game_date(out)


def parse_game_date(text: Any) -> Optional[tuple[int, int]]:
    """Parse the ``print(df.global.cur_year, df.global.cur_year_tick)``
    output (VG-44 quicksave collision guard).

    The parser for untrusted input (a Lua print): Lua prints the
    two numbers whitespace-separated (``"129\\t223327"``).
    Anything else — a non-string, the wrong token count, a
    non-integer token, a year < 1, a year_tick outside
    0..403199 — returns None (unknown), never a guessed date: a
    guessed date could skip a save that should run, or run a
    save that should skip.
    """
    if not isinstance(text, str):
        return None
    parts = text.strip().split()
    if len(parts) != 2:
        return None
    try:
        year = int(parts[0])
        year_tick = int(parts[1])
    except ValueError:
        return None
    if year < 1 or year_tick < 0 or year_tick >= TICKS_PER_YEAR:
        return None
    return year, year_tick


def read_reports(client: DFHackClient) -> dict[str, Any]:
    """Read the ``reports`` section while the game is paused.

    The game is force-paused by the popup at this point, so a
    paused read is safe (read safety, design §8) and — with
    ``restore=False`` — the read does not attempt an unpause that
    would fail while the popup is up. Returns the raw section dict
    (``{"announcements": [...], "announcement_count": N}``) or
    ``{}`` when the section errored (the caller treats that as
    "no capture", never as an empty announcement list).
    """
    from .observe import collect
    from .read_safety import paused_read

    state = paused_read(client,
                        lambda: collect(client, sections=("reports",)),
                        restore=False)
    reports = state.get("reports")
    return reports if isinstance(reports, dict) else {}


# -- dismiss: Enter + verify -----------------------------------------------

def _send_enter_key(client: DFHackClient) -> None:
    """Send one Enter keypress (down + up) via RFR PassKeyboardEvent.

    Enter (SDL sym 13) is the popup's own close key — "Press Enter
    to close window" — proven live 2026-11-29 by the coordinator.
    Same down/up shape as ``actions._send_space_key`` (types 2/3,
    states 1/0). This is the ONLY keypress in this module, and it
    is sent only after the popup text has been recorded (see
    :func:`resolve_popup`).
    """
    for ev_type, state in ((2, 1), (3, 0)):
        client.call("PassKeyboardEvent",
                    rfr.KeyboardEvent(type=ev_type, sym=ENTER_SYM,
                                      state=state, unicode=13, scancode=0,
                                      mod=0),
                    core.EmptyMessage)
        time.sleep(0.05)


def _try_unpause(client: DFHackClient) -> bool:
    """Set the pause flag False and verify by re-reading, raw RFR.

    Deliberately NOT ``actions.set_paused``: that helper's Space
    fallback would toggle pause state while the popup outcome is
    still unknown. Here a refusal is information (the popup is
    still up), not something to paper over with a toggle.
    """
    client.call("SetPauseState", rfr.SingleBool(Value=False),
                core.EmptyMessage)
    state, _text = client.call("GetPauseState", core.EmptyMessage(),
                               rfr.SingleBool)
    return not bool(state.Value)


def _repause(client: DFHackClient) -> None:
    """Best-effort re-pause after a verification unpause."""
    try:
        client.call("SetPauseState", rfr.SingleBool(Value=True),
                    core.EmptyMessage)
    except Exception:  # noqa: BLE001 - verification already done;
        # a failed re-pause is reported by the caller's focus check
        # on the next tick, never hidden here.
        pass


def verify_cleared(client: DFHackClient) -> dict[str, Any]:
    """Verify the popup is gone and the unpause now sticks.

    Checks, in order: the focus is still the map view
    (``dwarfmode/Default`` — the popup lives inside dwarfmode, so
    a changed focus means something else is up), then the pause
    flag sticks False when unpaused. The game is re-paused
    afterwards so the daemon's pause discipline holds. Returns
    ``{"cleared": bool, "focus": ..., "unpause_sticks": bool,
    "reason": ...}``.
    """
    from .dialogs import current_focus

    focus = current_focus(client)
    if focus != MAP_FOCUS:
        return {"cleared": False, "focus": focus,
                "unpause_sticks": False,
                "reason": f"focus is {focus!r}, not {MAP_FOCUS!r} "
                          f"after the dismiss attempt"}
    try:
        sticks = _try_unpause(client)
    except Exception as exc:  # noqa: BLE001 - a transport failure
        # is "not verified", not "cleared".
        return {"cleared": False, "focus": focus,
                "unpause_sticks": False,
                "reason": f"unpause check failed: {exc}"}
    if sticks:
        _repause(client)
        return {"cleared": True, "focus": focus, "unpause_sticks": True,
                "reason": "focus dwarfmode/Default; unpause sticks False"}
    return {"cleared": False, "focus": focus, "unpause_sticks": False,
            "reason": "pause flag still did not stick False after Enter"}


# -- detector + orchestrator ------------------------------------------------

class AnnouncementPopupDetector:
    """State for one daemon run: the stuck counter + what was captured.

    ``last_captured_key`` stops the same announcement being
    recorded twice: if a dismissal fails and the popup is still up
    on the next tick, the resolve retries the Enter but skips the
    record callback — the text is already in the journal and the
    bus from the first capture, and re-recording it would double
    it in the diary feed.
    """

    def __init__(self,
                 threshold: int = STUCK_UNPAUSE_THRESHOLD) -> None:
        self.counter = StuckUnpauseCounter(threshold)
        self.last_captured_key: str | None = None

    def note_unpause_failure(self) -> bool:
        """One tick wanted unpaused but stayed paused.

        Returns True when the threshold is reached and the caller
        should run the capture.
        """
        return self.counter.note_failure()

    def note_unpause_success(self) -> None:
        self.counter.note_success()


def resolve_popup(
        client: DFHackClient,
        record: Callable[[dict[str, Any]], None],
        *, detector: AnnouncementPopupDetector | None = None,
        max_attempts: int = MAX_DISMISS_ATTEMPTS,
        collect_fn: Callable[[DFHackClient], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Capture-then-dismiss one suspected announcement popup.

    ``record`` is the daemon's recording callback: it journals the
    captured text as a ``world_announcement`` event AND publishes
    it to the event bus as a ``report`` event (the same path other
    announcements take to the LLM and the diary). It is called
    with the capture record BEFORE any key event is sent — that
    ordering is the whole point of this module, and it is enforced
    here, not left to the caller: if ``record`` raises, no Enter
    is sent and the resolve fails loudly, because dismissing an
    unrecorded popup would silently discard the event text.

    ``detector`` (optional) carries the stuck counter and the last
    captured key across ticks; a fresh one is used when omitted.
    ``collect_fn`` is a seam for tests (defaults to
    :func:`read_reports`).

    Returns an audit dict: ``ok``, ``record`` (the captured text
    record, or None), ``attempts`` (Enter presses sent),
    ``already_recorded`` (True when this announcement was captured
    on an earlier tick and only the dismissal was retried),
    ``verification``, and ``reason``. ``ok`` is False when there
    was nothing to capture, when recording failed, or when the
    popup did not clear within ``max_attempts`` — in every failure
    case the reason NAMES the stuck popup so the daemon can journal
    it as ``dialog_blocked`` and escalate, never silently retry.
    """
    det = detector if detector is not None else AnnouncementPopupDetector()
    read = collect_fn if collect_fn is not None else read_reports
    try:
        reports = read(client)
    except Exception as exc:  # noqa: BLE001 - a failed read is
        # "no capture", not a crash: the popup stays up and the
        # next tick retries the capture.
        return {"ok": False, "record": None, "attempts": 0,
                "already_recorded": False, "verification": None,
                "reason": f"could not read announcements: {exc}"}
    capture = extract_newest_announcement(reports)
    if not capture.get("ok"):
        return {"ok": False, "record": None, "attempts": 0,
                "already_recorded": False, "verification": None,
                "reason": capture.get("reason", "no announcement captured")}
    rec = capture["record"]
    assert isinstance(rec, dict)
    already = det.last_captured_key == rec.get("key")
    if not already:
        # CAPTURE-THEN-DISMISS (standing rule, Mikey 2026-11-29):
        # the text is recorded FIRST. If recording fails, the
        # popup is NOT dismissed — dismissing it would silently
        # discard the event text, and no event data is ever
        # silently discarded.
        try:
            record(rec)
        except Exception as exc:  # noqa: BLE001 - the record
            # callback owns the journal/bus; its failure is
            # reported, never swallowed.
            return {"ok": False, "record": rec, "attempts": 0,
                    "already_recorded": False, "verification": None,
                    "reason": f"could not record announcement text: {exc}"}
        det.last_captured_key = rec.get("key")
    attempts = 0
    verification: dict[str, Any] | None = None
    while attempts < max_attempts:
        attempts += 1
        _send_enter_key(client)
        verification = verify_cleared(client)
        if verification.get("cleared"):
            det.counter.note_success()
            return {"ok": True, "record": rec, "attempts": attempts,
                    "already_recorded": already,
                    "verification": verification,
                    "reason": (f"announcement popup captured and "
                               f"dismissed after {attempts} Enter "
                               f"press(es); unpause sticks")}
    return {"ok": False, "record": rec, "attempts": attempts,
            "already_recorded": already,
            "verification": verification,
            "reason": (f"announcement popup did not clear after "
                       f"{max_attempts} Enter press(es); last check: "
                       f"{(verification or {}).get('reason')}; "
                       f"escalating as a stuck popup — the game is "
                       f"still force-paused")}


# -- box popup (BOX announcements): read + resolve -------------------------
#
# The third modal shape (2026-12-04, artifact BOX): the box lives
# under dwarfmode/Default and does not refuse unpause, so neither
# the dialog gate nor the LP-17 counter can see it. The signal is
# the popups vector itself — see the module docstring.

# Capture source recorded on every captured box popup. Exact
# DFHack text from the popups vector (the FULL text in one entry),
# never a reports fragment and never an OCR guess.
SOURCE_DFHACK_POPUPS = "dfhack-popups"

# Failed Enters on one box text before the detector refuses it.
# An Enter that leaves the same text on top did nothing; an Enter
# that shows the next queued box is progress (the old head is
# gone). Past this many failures on one text the box is stuck
# beyond Enter — a human decides, never a silent retry loop.
MAX_BOX_FAILED_ATTEMPTS = 3


def read_popups(client: DFHackClient) -> dict[str, Any]:
    """Read the announcement BOX queue (``status.popups``).

    Runs ``lua/read_popups.lua`` and validates the result: only a
    dict survives (anything else reads as ok False + reason, never
    a raise — the Lua JSON is untrusted). Returns the raw result
    dict (``{"ok": True, "popups": [...], "count": N}`` or
    ``{"ok": False, "reason": ...}``); :func:`extract_box_popups`
    validates the entries. The read is GUI state only (like the
    focus probe), so it is safe while the game is running — the
    daemon calls it from the planner tick before the full collect
    pauses the game. It sends no keys and changes no state. An
    RPC failure raises (the caller treats it as "no capture",
    never as an empty queue).
    """
    from pathlib import Path

    lua_dir = Path(__file__).resolve().parent / "lua"
    prelude = (lua_dir / "json.lua").read_text()
    helper = (lua_dir / "read_popups.lua").read_text()
    raw = client.run_lua_json(prelude + "\n" + helper, timeout=15.0)
    if not isinstance(raw, dict):
        return {"ok": False,
                "reason": "popups read returned non-dict"}
    return raw


def extract_box_popups(raw: Any) -> dict[str, Any]:
    """Validate a :func:`read_popups` result into a clean popup list.

    Returns ``{"ok": True, "popups": [{text, color, bright}]}`` in
    display order, or ``{"ok": False, "reason": ...}``. An empty
    list is a VALID result — no box is up — not a failure. Entries
    without a non-empty string ``text`` are skipped (there is
    nothing to record or dismiss on them); a bad ``color`` /
    ``bright`` degrades to None, never a raise. Malformed input
    (the Lua JSON is untrusted) never raises.
    """
    if not isinstance(raw, dict):
        return {"ok": False, "reason":
                f"popups read is not an object: {type(raw).__name__}"}
    if "ok" in raw and not raw.get("ok"):
        reason = raw.get("reason")
        if not isinstance(reason, str) or not reason:
            reason = "popups read failed"
        return {"ok": False, "reason": reason}
    pops = raw.get("popups")
    if not isinstance(pops, list):
        return {"ok": False, "reason":
                "popups read has no popups list"}
    out: list[dict[str, Any]] = []
    for entry in pops:
        if not isinstance(entry, dict):
            continue
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        color = entry.get("color")
        bright = entry.get("bright")
        out.append({
            "text": text,
            "color": color if isinstance(color, int)
            and not isinstance(color, bool) else None,
            "bright": bright if isinstance(bright, bool) else None,
        })
    return {"ok": True, "popups": out}


def _box_record(text: str) -> dict[str, Any]:
    """The capture record for one box popup's text.

    The popup carries no year/time/id (the struct is just
    text/color/bright), so the dedup key IS the text — the daemon's
    record callback publishes it under ``boxpopup:<text>``.
    """
    return {"text": text, "source": SOURCE_DFHACK_POPUPS, "key": text}


class BoxPopupDetector:
    """State for one daemon run: box capture dedup + Enter budget.

    ``last_captured_key`` stops the same box text being recorded
    twice: if a dismissal fails and the box is still up on the
    next tick, the resolve retries the Enter but skips the record
    callback — the text is already in the journal and the bus from
    the first capture, and re-recording it would double it in the
    diary feed. ``failed_attempts`` counts Enters that did NOT
    advance the queue, per head text; past
    ``max_failed_attempts`` on one text the detector refuses it
    (:meth:`blocked`) — the box is stuck beyond Enter and a human
    decides, never a silent retry loop.
    """

    def __init__(self, max_failed_attempts: int =
                 MAX_BOX_FAILED_ATTEMPTS) -> None:
        if not isinstance(max_failed_attempts, int) \
                or isinstance(max_failed_attempts, bool) \
                or max_failed_attempts < 1:
            raise ValueError(
                "max_failed_attempts must be a positive int, got "
                f"{max_failed_attempts!r}")
        self.max_failed_attempts = max_failed_attempts
        self.last_captured_key: str | None = None
        self.failed_attempts: dict[str, int] = {}

    def blocked(self, key: Any) -> bool:
        """True when this box text has spent its Enter budget."""
        return isinstance(key, str) and self.failed_attempts.get(
            key, 0) >= self.max_failed_attempts

    def note_failed_attempt(self, key: str) -> None:
        """One Enter left this text on top of the queue."""
        self.failed_attempts[key] = \
            self.failed_attempts.get(key, 0) + 1

    def note_progress(self, key: str) -> None:
        """This text left the top of the queue — it is gone."""
        self.failed_attempts.pop(key, None)

    def note_cleared(self) -> None:
        """The queue drained: every tracked text is gone."""
        self.failed_attempts.clear()


def verify_box_cleared(client: DFHackClient, *,
                       read_fn: Callable[[DFHackClient],
                                         dict[str, Any]] | None = None
                       ) -> dict[str, Any]:
    """Verify the box is gone: popups empty, focus + unpause ok.

    Checks, in order: the popups vector is empty (the box-gone
    signal — an Enter that only advanced the queue leaves a
    non-empty vector), then the focus is still the map view and
    the pause flag sticks False (the shared :func:`verify_cleared`
    check, which re-pauses afterwards). Returns ``{"cleared":
    bool, "popups": int|None, "focus": ..., "unpause_sticks":
    bool, "reason": ...}``. Never raises: a failed re-read is
    "not verified", not "cleared".
    """
    read = read_fn if read_fn is not None else read_popups
    try:
        raw = read(client)
    except Exception as exc:  # noqa: BLE001 - a failed re-read
        # is "not verified", not "cleared".
        return {"cleared": False, "popups": None, "focus": None,
                "unpause_sticks": False,
                "reason": f"popups re-read failed: {exc}"}
    parsed = extract_box_popups(raw)
    if not parsed.get("ok"):
        return {"cleared": False, "popups": None, "focus": None,
                "unpause_sticks": False,
                "reason": parsed.get("reason",
                                     "popups re-read failed")}
    pops = parsed["popups"]
    if pops:
        return {"cleared": False, "popups": len(pops), "focus": None,
                "unpause_sticks": False,
                "reason": f"{len(pops)} box popup(s) still up"}
    base = verify_cleared(client)
    return {"cleared": bool(base.get("cleared")), "popups": 0,
            "focus": base.get("focus"),
            "unpause_sticks": base.get("unpause_sticks"),
            "reason": base.get("reason", "")}


def resolve_box_popup(
        client: DFHackClient,
        record: Callable[[dict[str, Any]], None],
        *, detector: BoxPopupDetector | None = None,
        max_attempts: int = MAX_DISMISS_ATTEMPTS,
        read_fn: Callable[[DFHackClient], dict[str, Any]] | None = None,
        capture_only: bool = False,
) -> dict[str, Any]:
    """Capture-then-dismiss the queued announcement BOX popup(s).

    ``record`` is the daemon's recording callback: it journals the
    captured text as a ``world_announcement`` event AND publishes
    it to the event bus as a ``report`` event (the same path other
    announcements take to the LLM and the diary). It is called
    with each popup's capture record BEFORE the Enter that
    dismisses that popup — that ordering is the whole point of
    this module, and it is enforced here, not left to the caller:
    if ``record`` raises, no Enter is sent and the resolve fails
    loudly, because dismissing an unrecorded box would silently
    discard the event text. The queue drains one Enter per box;
    a head that appears after an Enter (the queue advanced) is
    recorded before ITS Enter the same way.

    ``detector`` (optional) carries the capture dedup and the
    per-text Enter budget across ticks; a fresh one is used when
    omitted. ``read_fn`` is a seam for tests (defaults to
    :func:`read_popups`). ``capture_only`` is the kill-switch
    path (``dialog_advance=false``): the text is captured and the
    box is deliberately left up — no Enter is sent.

    Returns an audit dict: ``ok``, ``record`` (the FIRST head's
    capture record, or None), ``recorded`` (True when ``record``
    was called on this invocation), ``attempts`` (Enter presses
    sent), ``already_recorded`` (True when the first head's text
    was captured on an earlier tick and only the dismissal was
    retried), ``remaining`` (popups still up, 0 when cleared, None
    when the re-read failed), ``empty`` (True only when no box was
    up at entry — "nothing to do", not a failure),
    ``captured_only`` (True only on the kill-switch path),
    ``verification``, and ``reason``. ``ok`` is False when there
    was nothing to capture, when recording failed, or when the
    box did not clear within ``max_attempts`` — in every failure
    case the reason NAMES the stuck box so the daemon can journal
    it as ``dialog_blocked`` and escalate, never silently retry.
    """
    det = detector if detector is not None else BoxPopupDetector()
    read = read_fn if read_fn is not None else read_popups
    try:
        raw = read(client)
    except Exception as exc:  # noqa: BLE001 - a failed read is
        # "no capture", not a crash: the box stays up and the
        # next tick retries the capture.
        return {"ok": False, "record": None, "recorded": False,
                "attempts": 0, "already_recorded": False,
                "remaining": None, "empty": False, "verification": None,
                "reason": f"could not read box popups: {exc}"}
    parsed = extract_box_popups(raw)
    if not parsed.get("ok"):
        return {"ok": False, "record": None, "recorded": False,
                "attempts": 0, "already_recorded": False,
                "remaining": None, "empty": False, "verification": None,
                "reason": parsed.get("reason",
                                     "no box popup captured")}
    popups = parsed["popups"]
    if not popups:
        return {"ok": False, "record": None, "recorded": False,
                "attempts": 0, "already_recorded": False,
                "remaining": 0, "empty": True, "verification": None,
                "reason": "no box popup up"}
    first_rec = _box_record(popups[0]["text"])
    already = det.last_captured_key == first_rec["key"]
    recorded = False
    if not already:
        # CAPTURE-THEN-DISMISS (standing rule, Mikey 2026-11-29):
        # the text is recorded FIRST. If recording fails, the box
        # is NOT dismissed — dismissing it would silently discard
        # the event text, and no event data is ever silently
        # discarded.
        try:
            record(first_rec)
        except Exception as exc:  # noqa: BLE001 - the record
            # callback owns the journal/bus; its failure is
            # reported, never swallowed.
            return {"ok": False, "record": first_rec,
                    "recorded": False, "attempts": 0,
                    "already_recorded": False,
                    "remaining": len(popups), "empty": False,
                    "verification": None,
                    "reason": f"could not record box popup text: {exc}"}
        det.last_captured_key = first_rec["key"]
        recorded = True
    if capture_only:
        # Kill-switch path (dialog_advance=false): the text is
        # captured, the box is deliberately held for inspection.
        # No Enter is sent on this path, ever.
        return {"ok": True, "record": first_rec, "recorded": recorded,
                "attempts": 0, "already_recorded": already,
                "remaining": len(popups), "empty": False,
                "verification": None, "captured_only": True,
                "reason": "box popup text captured; dismissal held "
                          "(dialog advance disabled)"}
    if det.blocked(first_rec["key"]):
        return {"ok": False, "record": first_rec,
                "recorded": recorded, "attempts": 0,
                "already_recorded": already,
                "remaining": len(popups), "empty": False,
                "verification": None,
                "reason": (f"box popup attempt budget spent for "
                           f"{first_rec['key'][:80]!r}; escalating — "
                           f"the box did not clear on Enter")}
    attempts = 0
    verification: dict[str, Any] | None = None
    remaining = len(popups)
    while attempts < max_attempts:
        head = popups[0]
        key = head["text"]
        if det.blocked(key):
            return {"ok": False, "record": first_rec,
                    "recorded": recorded, "attempts": attempts,
                    "already_recorded": already,
                    "remaining": len(popups), "empty": False,
                    "verification": verification,
                    "reason": (f"box popup attempt budget spent for "
                               f"{key[:80]!r}; escalating — the box "
                               f"did not clear on Enter")}
        if det.last_captured_key != key:
            # The queue advanced on the last Enter: a new head is
            # on top, and its text is recorded BEFORE the Enter
            # that dismisses it, same as the first head.
            rec = _box_record(key)
            try:
                record(rec)
            except Exception as exc:  # noqa: BLE001 - see above.
                return {"ok": False, "record": first_rec,
                        "recorded": recorded, "attempts": attempts,
                        "already_recorded": already,
                        "remaining": len(popups), "empty": False,
                        "verification": verification,
                        "reason": f"could not record box popup text: "
                                  f"{exc}"}
            det.last_captured_key = key
            recorded = True
        attempts += 1
        _send_enter_key(client)
        try:
            raw = read(client)
        except Exception as exc:  # noqa: BLE001 - a failed
            # re-read is "not verified", not "cleared".
            return {"ok": False, "record": first_rec,
                    "recorded": recorded, "attempts": attempts,
                    "already_recorded": already,
                    "remaining": None, "empty": False,
                    "verification": None,
                    "reason": f"could not re-read box popups: {exc}"}
        parsed = extract_box_popups(raw)
        if not parsed.get("ok"):
            return {"ok": False, "record": first_rec,
                    "recorded": recorded, "attempts": attempts,
                    "already_recorded": already,
                    "remaining": None, "empty": False,
                    "verification": None,
                    "reason": parsed.get("reason",
                                         "no box popup captured")}
        popups = parsed["popups"]
        remaining = len(popups)
        if not popups:
            # The queue drained: the shared focus + unpause check
            # confirms the game is back to normal (re-paused
            # afterwards, per the daemon's pause discipline).
            verification = verify_cleared(client)
            if verification.get("cleared"):
                det.note_cleared()
                return {"ok": True, "record": first_rec,
                        "recorded": recorded, "attempts": attempts,
                        "already_recorded": already,
                        "remaining": 0, "empty": False,
                        "verification": verification,
                        "reason": (f"box popup captured and dismissed "
                                   f"after {attempts} Enter press(es); "
                                   f"popups empty; unpause sticks")}
            return {"ok": False, "record": first_rec,
                    "recorded": recorded, "attempts": attempts,
                    "already_recorded": already,
                    "remaining": 0, "empty": False,
                    "verification": verification,
                    "reason": (f"box popups empty but verification "
                               f"failed: {verification.get('reason')}")}
        if popups[0]["text"] == key:
            det.note_failed_attempt(key)
        else:
            det.note_progress(key)
    return {"ok": False, "record": first_rec, "recorded": recorded,
            "attempts": attempts, "already_recorded": already,
            "remaining": remaining, "empty": False,
            "verification": verification,
            "reason": (f"box popup did not clear after "
                       f"{max_attempts} Enter press(es); "
                       f"{remaining} popup(s) still up; escalating "
                       f"as a stuck popup — Enter is not clearing it")}

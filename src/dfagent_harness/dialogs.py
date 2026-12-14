"""Dialog handling: detect a blocking modal, dismiss it programmatically.

Mikey's directive (2026-11-26): "There MUST be a way to properly
handle dialogs. This is a roadblock, not a hard blocker. Figure it
out." He rejected both the keystroke exception and flagging dialogs
as a limitation. So: no keystrokes (xdotool, gui.simulateInput, RFR
PassKeyboardEvent) for game actions — the pause-state Space fallback
is the only keypress precedent and it is for pause state only — and
no punting.

The programmatic route (proven live 2026-11-26):
``dfhack.screen.dismiss(screen)`` marks a viewscreen to be removed
when the game enters its event loop (DFHack Lua API, 0.47.05-r6),
and ``dfhack.screen.isDismissed(screen)`` verifies the mark.
Proven on a native ``viewscreen_textviewerst``: shown, focus changed
to ``textviewer``, dismissed (``isDismissed`` true), and the stack
came back clean (``viewscreen_dwarfmodest`` on top, focus
``dwarfmode/Default``) after the game ticked. The removal happens
when the game enters its event loop, so a dismiss is verified on the
NEXT planner tick, after the tick-end unpause has let the game run —
VG-36c: the advance never unpauses the game itself (see below).

Detection: ``dfhack.gui.getCurFocus()`` gives the current focus
string; a modal is blocking when the focus is not the dwarfmode
screen AND the game clock (``year_tick``) is not advancing across
planner ticks. The daemon's focus probe already reads GUI state
only (safe while running); the clock check compares the tick the
advance read on the previous planner tick with the tick it reads
now — no unpause, no wait. VG-36c: the 2 s unpause probe the old
``is_blocking`` used is gone. Crash 6 (2026-11-30, VG-36d live)
died at ``dismiss:focus_after`` and the kill-switch run (advance
OFF) did not crash through the same berserk + textviewer phase,
so the advance's deliberate game-running windows — the unpause in
``is_blocking`` and the unpause in ``dismiss_current`` — are
implicated; both are removed here. The game runs only at the
planner tick's end (the daemon's normal tick-end unpause), never
inside the advance.

Safety: not every modal may be dismissed. A modal whose only option
is game-committing must be NAMED and returned as a failure, never
chosen for the player. The allowlist below is built from live
evidence; anything outside it is refused.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

from dfhack_rpc import DFHackClient

from .trade_screen import (describe_trade_screen, is_trade_screen,
                           route_for)
from .trading import describe_liaison_meeting


class AdvanceStepError(Exception):
    """An RPC failure inside dialogs.advance, naming the step that died.

    VG-36d: the dialog advance is a sequence of inner RPC calls
    (focus probes, tick reads, pause sets, the dismiss Lua), and
    when DF dies mid-advance the bare TransportError names none of
    them — the daemon could only journal that the advance failed,
    not where. Every inner call is wrapped (see _guarded) so the
    raised error carries ``step`` (e.g. "is_blocking:tick_after");
    the daemon journals ``focus '<value>': <step>: <exc>``. The
    message itself is the underlying error's, so existing
    str(exc) readers see the same text as before.
    """

    def __init__(self, step: str, exc: BaseException):
        super().__init__(str(exc))
        self.step = step


def _guarded(step: str, fn, *args, **kwargs):
    """Call ``fn``; on failure re-raise as an AdvanceStepError
    naming ``step`` (VG-36d). An AdvanceStepError passes through
    unchanged (never double-wrapped)."""
    try:
        return fn(*args, **kwargs)
    except AdvanceStepError:
        raise
    except Exception as exc:  # noqa: BLE001 - step-named re-raise
        raise AdvanceStepError(step, exc) from exc


def _paused_read_stamp(exc: BaseException, name: str,
                       ok: Callable[[Any], bool]) -> Any:
    """The paused_read stamp ``name`` on an exception (VG-51).

    Walks the ``__cause__`` chain (the stamp sits on the
    underlying error, one or two levels down from the
    AdvanceStepError that surfaces it) and returns the first
    stamp that passes ``ok``, or None when none does. A bad
    stamp on one level does not stop the walk — the stamp is
    advisory, never trusted blindly.
    """
    seen = exc
    for _ in range(4):
        stamp = getattr(seen, name, None)
        if ok(stamp):
            return stamp
        cause = getattr(seen, "__cause__", None)
        if cause is None or cause is seen:
            return None
        seen = cause
    return None


def _paused_read_phase(exc: BaseException) -> Optional[str]:
    """The paused_read phase stamped on an exception (VG-51).

    Returns "entry", "pause", "read" or "restore", or None when
    no phase was stamped. A non-string stamp is ignored — the
    stamp is advisory, never trusted blindly.
    """
    return _paused_read_stamp(
        exc, "_paused_read_phase",
        lambda v: isinstance(v, str) and bool(v))


def paused_read_entry_paused(exc: BaseException) -> Optional[bool]:
    """The paused_read entry pause state stamped on an exception
    (VG-51 follow-up).

    True when the game was paused at the read's entry (so a
    "restore" death was the comparison read — the restore wrote
    nothing, the connection was already dead), False when it was
    running (so a "restore" death was the restore's SetPauseState
    write), None when unstamped (an entry-phase failure: the
    flag read itself died) or stamped with a non-bool. Never
    raises.
    """
    return _paused_read_stamp(
        exc, "_paused_read_entry_paused",
        lambda v: isinstance(v, bool))


# -- allowlist -----------------------------------------------------------
# Focus string (prefix match) -> (dismissable, reason). A focus is
# matched by prefix so sub-screens (e.g. topicmeeting_takerequests)
# inherit the parent's classification.
#
# Dismissable = ending the screen without choosing anything is safe:
# it declines to engage, it does not commit the game to anything.
#   textviewer: an announcement / help text. Dismissing closes it.
#     Proven live 2026-11-26 (dfhack.screen.dismiss).
#   topicmeeting: the outpost liaison meeting. NOT dismissable by
#     plain screen.dismiss — proven live 2026-11-27 (see DIALOGS.md):
#     dfhack.screen.dismiss on the child AND the parent marks
#     dismissed, but the game re-creates the meeting screen on the
#     next tick because the meeting is a scripted conversation
#     (dipscript) that only ends when the player makes the menu
#     choice ("a - Finish peeking in on conversation"). Writing
#     option_key_pressed and the popup close_screen flag are both
#     ignored, and feed() cannot express the letter key (no
#     single-letter interface_key exists). BUT it is resolvable
#     without any keypress: resolve_topicmeeting() jumps the
#     dipscript to its farewell step (cur_step write, proven live
#     the same day — the bye textviewer appears, the game sets
#     cur_step to -1, the liaison leaves, the clock runs). So
#     advance() routes a blocking topicmeeting to
#     resolve_topicmeeting() instead of refusing; the allowlist
#     entry stays "undismissable" only in the plain-dismiss sense.
#   announcelist: the announcements list. Dismissing closes it.
#   export_region: the game-over region-export prompt
#     (viewscreen_export_regionst, focus "export_region"). It opens
#     only after the fort has fallen, offering to write the region's
#     Legends export files (world history / sites & pops / maps —
#     the region1-*-world_*.txt/.bmp files in the DF root). The fort
#     is already dead when it appears, so dismissing it commits
#     nothing about the fort: dfhack.screen.dismiss only marks the
#     screen for removal and never runs its input handler, so no
#     export is chosen — dismissing is declining the export. The
#     export has no harness consumer (the diary/journal record the
#     fort's story from live state; nothing reads the export files)
#     and it is regenerable (the save's world.sav keeps all world
#     data; Legends-mode exportlegends regenerates the same files),
#     so skipping it loses nothing the harness uses. The screen is
#     not a scripted conversation (unlike topicmeeting), so nothing
#     re-creates it once dismissed; underneath it is the title
#     screen (focus "title", already NON_MODAL). Caveat, see
#     DIALOGS.md: the export only starts on an explicit menu choice
#     and no harness path ever makes that choice, so the daemon can
#     only meet this screen in its prompt state; dismissing it
#     mid-export (a human having chosen Export first) could leave
#     partial export files. advance() therefore also returns
#     game_over=True whenever it clears an export_region screen, so
#     the daemon can stop the loop cleanly instead of spinning
#     no-fort ticks on the title screen (LP-16).
#   option: the Esc main menu (viewscreen_optionst, focus
#     "option"). It is a plain menu screen, not a scripted
#     conversation: its items (Save Game, Abandon the Fortress,
#     ...) act only on an explicit menu choice, and
#     dfhack.screen.dismiss never runs the input handler, so
#     dismissing it chooses nothing — no save, no abandon, no
#     setting changed — and nothing re-creates it once dismissed;
#     underneath it is the map view it was opened from. Stranded
#     live 2026-12-02 14:16 UTC (daemon event 3347: the planner's
#     appoint flow left the game on it, dialog_blocked, tick
#     skipped) and dismissed live the same day by the coordinator
#     via the proven screen.dismiss path — the loop resumed (tick
#     12 done 14:24:16, game tick 48381) and the appoint retry
#     succeeded (decision 4086). The prefix also covers any
#     "option/..." sub-screen of the same menu, on the same
#     reasoning: a sub-screen of the Esc menu likewise acts only
#     on an explicit choice, which a dismiss never makes. See
#     DIALOGS.md (VG-57).
#   layer_noblelist/List: the nobles list screen
#     (viewscreen_noblest, focus "layer_noblelist/List"). It is the
#     screen the harness itself opens with 'n' in
#     ui.appoint_noble, and its designed exit is Escape — closing
#     it without choosing is the game's own back-out, not a commit:
#     an appointment only commits on the chooser Return, and when
#     the focus reads the list (topmost screen) no chooser is open,
#     so dismissing the list selects nobody. It is not a scripted
#     conversation (no dipscript), so nothing re-creates it once
#     dismissed; underneath it is the map view. Stranded live
#     2026-12-02 03:00 UTC (daemon event 2013: dialog_blocked,
#     tick skipped). The key is the full observed focus string, not
#     the "layer_noblelist" prefix: no other layer_noblelist
#     sub-focus has been observed live, and an unobserved sub-focus
#     (e.g. the unit chooser, whose focus string is unknown) stays
#     unknown/refused by default. Live dismiss proof for this
#     exact screen is still owed — see DIALOGS.md (VG-57).
# Undismissable = refusing to dismiss; the caller names the screen
# and returns it as a failure. These are screens where closing
# without choosing would either commit the game or lose state, or
# where dismissal does not work at all (the screen re-creates).
#   (Populated as screens are encountered live; anything not in this
#   table is REFUSED by default — an unknown modal is never dismissed.)
ALLOWLIST: dict[str, tuple[bool, str]] = {
    "textviewer": (True, "announcement/help text; closing it commits nothing; advance() reads its content before dismissing it (VG-14, LP-17/LP-23)"),
    "topicmeeting": (False, "liaison meeting; plain screen.dismiss re-creates it every tick — use resolve_topicmeeting() (dipscript jump to the farewell step, proven live 2026-11-27); see DIALOGS.md"),
    "announcelist": (True, "announcements list; closing it commits nothing"),
    "export_region": (True, "game-over region-export prompt; the fort is already dead, dismissing skips the optional Legends export files and commits nothing about the fort; advance() also flags game_over so the daemon can stop the loop cleanly; see DIALOGS.md (LP-16)"),
    "option": (True, "Esc main menu (viewscreen_optionst); a plain menu whose items act only on an explicit choice, which screen.dismiss never makes — dismissing chooses nothing (no save, no abandon); stranded live 2026-12-02 (daemon event 3347) and dismissed live the same day by the coordinator via the proven screen.dismiss path, loop resumed; see DIALOGS.md (VG-57)"),
    "layer_noblelist/List": (True, "nobles list screen (viewscreen_noblest); closing it without choosing commits nothing — an appointment only commits on the chooser Return, and with this focus topmost no chooser is open; the harness itself opens this screen ('n') and its designed exit is Escape; stranded live 2026-12-02 (daemon event 2013); live dismiss proof still owed — see DIALOGS.md (VG-57)"),
}

# Focus strings that are NOT modals at all (the game is playable).
NON_MODAL_PREFIXES = (
    "dwarfmode/",
    "title",
    "loadgame",
    "movieplayer",
)


def classify_focus(focus: str | None) -> tuple[str, bool, str]:
    """Classify a focus string.

    Returns (kind, dismissable, reason) where kind is one of
    "non_modal", "dismissable", "undismissable", "dfhack_menu",
    "unknown". "dfhack_menu" (VG-50) is a DFHack Lua menu over a
    loaded fort (e.g. dfhack/lua/hotkeys/menu): not a game dialog
    — no text to capture — but dismissable by the same proven
    screen.dismiss path. "undismissable" covers both
    game-committing screens (closing without choosing would commit
    the game or lose state) and screens where dismissal does not
    work at all (the screen re-creates); both are refused and
    named, never dismissed.
    A non-string focus (untrusted Lua JSON can return anything) is
    "unknown", never matched — the prefix match below is str-only.
    """
    if not isinstance(focus, str) or not focus:
        return ("unknown", False, "no focus string")
    for prefix in NON_MODAL_PREFIXES:
        if focus.startswith(prefix):
            return ("non_modal", False, "playable screen")
    # VG-50: a DFHack Lua menu over a loaded fort. It is not a
    # game dialog — there is no game text to capture — but it is
    # a stray screen, dismissed by the same proven screen.dismiss
    # path (coordinator's live recovery 2026-12-01: dismiss ->
    # focus dwarfmode/Default). It classifies as its own kind so
    # advance() can route it without touching the dialog
    # allowlist: textviewer/export_region keep their VG-43
    # capture-then-dismiss handling. The load_screen overlay is
    # excluded: it is DFHack's loading screen, not a menu, and
    # dismissing it mid-load is exactly what the 2026-11-26
    # crashes warn against — it stays "unknown" (refused).
    if focus.startswith("dfhack/lua/") and not focus.startswith(
            "dfhack/lua/load_screen"):
        return ("dfhack_menu", True,
                "DFHack menu over a loaded fort; closing it commits "
                "nothing — dismissed via screen.dismiss, no text "
                "capture (there is no game text to preserve)")
    for prefix, (ok, reason) in ALLOWLIST.items():
        if focus.startswith(prefix):
            return ("dismissable" if ok else "undismissable", ok, reason)
    return ("unknown", False, f"focus {focus!r} is not in the dialog allowlist")


def current_focus(client: DFHackClient) -> str | None:
    """Read the current focus string (GUI state only, safe while running)."""
    from .ui import get_focus

    probe = get_focus(client, timeout=10.0)
    return probe.get("focus") if probe.get("ok") else None


def _valid_prev_tick(prev_tick: Any) -> Optional[int]:
    """A usable cross-tick baseline, or None.

    The baseline is a caller-supplied absolute game tick (the
    daemon stores what is_blocking read on the previous planner
    tick). Anything that is not a non-negative int — a string, a
    bool, a float, a negative, a collection — is not a tick and
    reads as "no baseline", never a guessed value: a guessed
    baseline would fake a blocked / not-blocked verdict.
    """
    if isinstance(prev_tick, bool) or not isinstance(prev_tick, int):
        return None
    if prev_tick < 0:
        return None
    return prev_tick


def is_blocking(client: DFHackClient, *,
                prev_tick: Optional[int] = None) -> dict[str, Any]:
    """Is a modal blocking the clock? (VG-36c: no unpause.)

    Reads the focus and the game tick ONCE (a paused collect)
    and compares that tick with ``prev_tick``, the tick the
    previous planner tick read for the same focus. A modal is
    blocking when the focus is not a playable screen AND the
    tick did not advance since the baseline — except a DFHack
    menu (VG-50), which is blocked regardless of tick movement:
    the menu throttles the sim without freezing it, and the
    planner must never act through a menu. Returns a dict
    with focus, classification, tick_before (the baseline),
    tick_after (this read), and blocked (bool). The tick read
    pauses (verified) and restores the entry pause state
    through ``paused_read`` — the only ``set_paused`` calls on
    this path, and they run with ``send_space=False`` (VG-42),
    so a flag that will not stick fails loudly instead of
    injecting a Space keypress into the modal. There is no
    deliberate unpause-and-wait probe: the game is paused only
    for the read itself, never left running to observe a tick.

    ``prev_tick`` None means no baseline (first sighting of this
    focus, or a stale one the caller discarded): a modal focus
    is then assumed blocked — dismissing a dismissable modal on
    first sighting is safe (its content is captured before the
    dismiss, VG-14), while acting through a modal that might be
    blocking is not. The tick comparison itself is absolute
    (``clock.absolute_tick_from_status``), so a year boundary
    between the two reads is a +1 advance, never a wrap to 0.
    A tick that cannot be read (malformed status) cannot prove
    the clock blocked, so blocked is False — the pre-VG-36c
    behaviour for an unreadable tick.

    VG-36d: every inner RPC call is step-named (see
    AdvanceStepError) so a failure names the exact call that hit
    the dead connection instead of the advance as a whole. The
    VG-36c step set is smaller than VG-36d's — the unpause /
    re-pause / restore steps are gone with the calls they named
    (see INTEGRATION.md for the accounting).

    VG-42: the one tick read goes through ``paused_read`` with
    ``send_space=False`` — the pause flag is set only via RFR
    SetPauseState, and a flag that will not stick (a force-pause
    textviewer is exactly where SetPauseState(False) is known
    not to stick) fails loudly as ``AdvanceStepError`` instead
    of injecting a Space keypress into the modal. The tick fails;
    no key is ever sent on this path.
    """
    from .clock import absolute_tick_from_status
    from .observe import collect
    from .read_safety import paused_read

    baseline = _valid_prev_tick(prev_tick)
    focus = _guarded("is_blocking:focus", current_focus, client)
    kind, dismissable, reason = classify_focus(focus)
    if kind == "non_modal":
        return {"focus": focus, "kind": kind, "dismissable": False,
                "reason": reason, "blocked": False}
    # The one tick read: paused (safe), no unpause before or
    # after. The comparison is against the caller's baseline,
    # read one planner tick ago — not against a second read
    # after a wait.
    try:
        now = _guarded(
            "is_blocking:tick_after", paused_read, client,
            lambda: collect(client, sections=("status",)),
            send_space=False)
    except AdvanceStepError as exc:
        # VG-51: paused_read stamps the phase that died on the
        # exception (or its __cause__ chain); refine the step so
        # the journal row names the exact inner call. A phaseless
        # failure keeps the plain step (the existing contract).
        phase = _paused_read_phase(exc)
        if phase:
            raise AdvanceStepError(
                f"is_blocking:tick_after:{phase}", exc) from exc
        raise
    tick_after = absolute_tick_from_status(
        (now.get("status") if isinstance(now, dict) else None))
    if baseline is None:
        blocked = True
        reason = (f"{reason}; no prior tick to compare (first "
                  f"sighting — assumed blocked, no unpause probe)")
    elif tick_after is None:
        blocked = False
        reason = (f"{reason}; game tick unreadable — cannot prove "
                  f"the clock blocked")
    else:
        blocked = tick_after <= baseline
    if kind == "dfhack_menu":
        # VG-50: the menu throttles the sim (~244 ticks/min live
        # 2026-12-01 vs ~1900-3000 normal) but does not freeze it,
        # so the tick comparison above can read "advancing" while
        # the menu is still up — and the planner must never act
        # through a menu. A DFHack menu is blocked regardless of
        # tick movement; the advance dismisses it.
        blocked = True
        reason = (f"{reason}; DFHack menu blocks the planner even "
                  f"while the clock creeps")
    return {"focus": focus, "kind": kind, "dismissable": dismissable,
            "reason": reason, "tick_before": baseline,
            "tick_after": tick_after, "blocked": blocked}


def read_textviewer(client: DFHackClient) -> dict[str, Any]:
    """Read the current textviewer's content (VG-14, LP-17/LP-23).

    Runs ``lua/read_textviewer.lua`` and validates the result:
    only str/None title, page_filename, screen, focus, reason and
    error survive, only str text, only int line_count — anything
    else reads as absent, never a raise. Returns the capture dict
    (ok False + reason when the current screen is not a
    textviewer or the read fails). A static data/announcement
    page is flagged, never read as an epitaph: its text cannot
    name a cause of death (LP-23 correction).
    """
    from pathlib import Path

    lua_dir = Path(__file__).resolve().parent / "lua"
    prelude = (lua_dir / "json.lua").read_text()
    helper = (lua_dir / "read_textviewer.lua").read_text()
    raw = client.run_lua_json(prelude + "\n" + helper, timeout=15.0)
    if not isinstance(raw, dict):
        return {"ok": False,
                "reason": "textviewer read returned non-dict"}
    out: dict[str, Any] = {"ok": bool(raw.get("ok"))}
    for key in ("screen", "focus", "title", "page_filename",
                "reason", "error"):
        val = raw.get(key)
        out[key] = val if isinstance(val, str) else None
    text = raw.get("text")
    out["text"] = text if isinstance(text, str) else ""
    count = raw.get("line_count")
    out["line_count"] = (count if isinstance(count, int)
                         and not isinstance(count, bool) else 0)
    out["static_page"] = raw.get("static_page") is True
    return out


def textviewer_capture_detail(tv: Any) -> str:
    """The journal detail for one read_textviewer capture (VG-43).

    ``textviewer title=<title> page=<file>[static ...]; text: <text>``
    on a successful capture; ``textviewer capture failed: <reason>``
    when the capture is ok False (not a textviewer, a failed read)
    or malformed. The capture text is untrusted input (Lua JSON):
    a non-str title/page/text degrades to "?" / "", absurd
    lengths truncate, and a non-dict capture degrades — never a
    raise. journal_detail reuses this for the textviewer half of
    a dismiss line, and the daemon's kill-switch path journals
    it as its own dialog_text_captured row.
    """
    if not isinstance(tv, dict):
        return "textviewer capture unreadable (non-dict capture)"
    if not tv.get("ok"):
        reason = tv.get("reason")
        if not isinstance(reason, str) or not reason:
            reason = tv.get("error")
        if not isinstance(reason, str) or not reason:
            reason = "unknown reason"
        if len(reason) > 500:
            reason = reason[:500] + "… (truncated)"
        return f"textviewer capture failed: {reason}"
    title = tv.get("title")
    title = title if isinstance(title, str) else "?"
    fn = tv.get("page_filename")
    fn = fn if isinstance(fn, str) else "?"
    text = tv.get("text") or ""
    if not isinstance(text, str):
        text = ""
    if len(text) > 2000:
        text = text[:2000] + "… (truncated)"
    static = (" [static data/announcement page — generic stock "
              "text, not an epitaph; names no cause of death]"
              if tv.get("static_page") is True else "")
    return (f"textviewer title={title!r} page={fn}{static}; "
            f"text: {text!r}")


def capture_held_textviewer(client: DFHackClient,
                            focus: Any) -> dict[str, Any]:
    """Read-only capture of a HELD textviewer (VG-43).

    The kill-switch path (dialog_advance=false) never dismisses,
    so the LP-17 capture in dismiss_current never runs — the
    held dialog's text would be lost when a human dismisses it
    (fall 17, 2026-11-30: the ending textviewer was never
    captured). This is the read half only: no dismiss, no pause,
    no keys, no state change. A non-textviewer focus returns
    ok False + reason without touching the game; a failed read
    returns ok False + reason; never raises.
    """
    if not (isinstance(focus, str)
            and focus.startswith("textviewer")):
        return {"ok": False,
                "reason": (f"focus {focus!r} is not a textviewer; "
                           "no capture attempted")}
    try:
        return read_textviewer(client)
    except Exception as exc:  # noqa: BLE001 - best-effort capture
        return {"ok": False, "reason": f"capture failed: {exc}"}


def is_game_over_textviewer(capture: Any) -> bool:
    """Is a captured textviewer the game-over screen? (VG-51.)

    True only when the capture positively identifies the fall
    page: ``page_filename`` is ``data/announcement/end3`` OR the
    stripped title is ``Withered``. A combat-report popup carries
    no ``page_filename`` and report text, so it is not game-over.
    A failed or malformed capture (``ok`` False, a non-dict, a
    missing page/title) is NOT game-over: an unidentified screen
    is never ignored — the caller falls back to the existing
    engage path. The classifier is pure (no RPC), so it is safe
    to call on any value.
    """
    if not isinstance(capture, dict):
        return False
    if not capture.get("ok"):
        return False
    page = capture.get("page_filename")
    if isinstance(page, str) and page == "data/announcement/end3":
        return True
    title = capture.get("title")
    if isinstance(title, str) and title.strip() == "Withered":
        return True
    return False


def is_report_textviewer(capture: Any) -> bool:
    """Is a captured textviewer a positively identified report
    popup? (VG-51 follow-up.)

    True only when the capture is ok, is NOT the game-over
    screen (see :func:`is_game_over_textviewer`), and carries
    some content — a non-empty title, page_filename, or text.
    A capture that is ok but content-free (all three
    absent/empty) identifies nothing: the Lua field reads
    (``dfh_try``) fail silently to nil, so a Withered screen
    whose title/page reads failed would look exactly like
    this — and an unidentified screen is never ignored (the
    VG-51 rule), so the caller engages instead. A combat-report
    popup always carries its report text; a help textviewer
    carries its text; a positively identified fall page is
    game-over, not a report. The classifier is pure (no RPC),
    so it is safe to call on any value.
    """
    if not isinstance(capture, dict):
        return False
    if not capture.get("ok"):
        return False
    if is_game_over_textviewer(capture):
        return False
    for key in ("title", "page_filename", "text"):
        val = capture.get(key)
        if isinstance(val, str) and val:
            return True
    return False


def textviewer_gate_decision(capture: Any, capture_error: Any,
                             game_tick: Any,
                             baseline: Any) -> tuple[str, str]:
    """The VG-51 gate's decision for one textviewer sighting
    (VG-51 follow-up). Pure: no RPC, safe to call on any values.

    Returns ``("ignore", reason)`` ONLY when the capture
    positively identifies a report popup
    (:func:`is_report_textviewer`) AND the poller tick is past a
    VALID baseline — observed advancement with the screen held.
    Everything else engages, including a first sighting: with no
    baseline there is no evidence the clock advanced, so a
    world-freezing textviewer must be dismissed. Live grounding
    (S2, 2026-12-06): the dialog-tick baseline expires after
    ``_DIALOG_TICK_MAX_AGE_S`` while a real planner tick runs for
    minutes, so every sighting was a "first sighting"; the gate
    read baseline=none as "clock advancing" and ignored the
    held textviewer tick after tick while the fort stayed at
    222241 for ~30 minutes. The first sighting is now engaged
    (the same assumption ``is_blocking`` makes: no baseline is
    assumed blocked) and the existing
    :func:`dialogs.advance` dismissal path clears it.

    The reason names the decision inputs, so the daemon can
    journal it before the advance can die on it: a raised
    capture, a failed capture (with its reason), a game-over
    screen (with its title/page), a content-free capture
    (unidentified), a stale poller tick, a first sighting, or a
    stalled clock (baseline vs poller tick). A non-dict capture,
    a non-int game tick, and a non-int baseline all degrade to
    the engage side — an unidentified or unproven screen is
    never ignored.
    """
    if capture_error is not None:
        try:
            why = str(capture_error)
        except Exception:  # noqa: BLE001 - repr fallback
            why = repr(capture_error)
        if len(why) > 200:
            why = why[:200] + "… (truncated)"
        return ("engage", f"capture raised: {why}")
    if not isinstance(capture, dict):
        return ("engage", "capture unreadable (non-dict capture)")
    if not capture.get("ok"):
        reason = capture.get("reason")
        if not isinstance(reason, str) or not reason:
            reason = capture.get("error")
        if not isinstance(reason, str) or not reason:
            reason = "unknown reason"
        if len(reason) > 200:
            reason = reason[:200] + "… (truncated)"
        return ("engage", f"capture failed: {reason}")
    if is_game_over_textviewer(capture):
        title = capture.get("title")
        title_s = title if isinstance(title, str) else "?"
        page = capture.get("page_filename")
        page_s = page if isinstance(page, str) else "?"
        return ("engage",
                f"game-over screen: title={title_s!r} page={page_s!r}")
    if not is_report_textviewer(capture):
        return ("engage",
                "capture unidentified: no title/page/text")
    if isinstance(game_tick, bool) or not isinstance(game_tick, int):
        return ("engage", f"stale poller tick: {game_tick!r}")
    if isinstance(baseline, bool) or not isinstance(baseline, int):
        return ("engage",
                "first sighting (no valid baseline): no observed "
                f"advance; baseline={baseline!r} "
                f"poller_tick={game_tick}")
    if game_tick <= baseline:
        return ("engage",
                f"clock stalled: baseline={baseline} "
                f"poller_tick={game_tick}")
    return ("ignore",
            "report textviewer held; clock advancing with it up; "
            f"baseline={baseline} poller_tick={game_tick}")


def journal_detail(audit: dict[str, Any]) -> str:
    """The journal line for a dismissed dialog (VG-14).

    One line for the dismiss, plus the captured textviewer
    content when present: title, page filename, and the page
    text (truncated at 2000 chars — the fall page is short stock
    text, but a help textviewer can be long). A static
    data/announcement page is labelled as such: it is generic
    stock text, NOT a personalized epitaph, and it cannot name a
    cause of death (LP-23 correction) — the detail never claims
    otherwise. A malformed audit degrades to the dismiss line,
    never a raise.
    """
    if not isinstance(audit, dict):
        return "dialog dismissed (unreadable audit)"
    # VG-36c: removed is tri-state — True (gone), False (dismiss
    # refused), None (marked, removal verified next tick). A None
    # on a dismissed screen reads as pending, not as unknown.
    removed = audit.get("removed")
    if removed is None and audit.get("dismissed") is True:
        removed_s: Any = "pending (verified next tick)"
    else:
        removed_s = removed
    base = (f"{audit.get('focus')} -> {audit.get('focus_after')} "
            f"(dismissed={audit.get('dismissed')}, "
            f"removed={removed_s})")
    tv = audit.get("textviewer")
    if not isinstance(tv, dict) or not tv.get("ok"):
        return base
    return f"{base}; {textviewer_capture_detail(tv)}"


def dismiss_current(client: DFHackClient) -> dict[str, Any]:
    """Dismiss the current viewscreen programmatically. (VG-36c:
    no unpause.)

    Uses ``dfhack.screen.dismiss`` on the topmost viewscreen,
    verifies with ``isDismissed``, and re-reads the focus. It does
    NOT unpause the game: the removal happens when the game enters
    its event loop, which is the planner tick's end (the daemon's
    normal tick-end unpause) — so the removal is verified on the
    NEXT planner tick, not here. The audit's ``removed`` is
    tri-state: True when the screen is already gone at the
    re-read, False when the dismiss was refused, None when the
    screen was marked dismissed but is still up at the re-read
    (the expected case — removal pending, verified next tick).
    ``dismissed`` False is the only failure (not an exception);
    a transport failure raises.

    VG-14 (LP-17/LP-23): when the screen is a textviewer, its
    content is read FIRST (read_textviewer) and attached as
    ``textviewer`` on the audit — the journal call sites log it
    from there, so the fall page's title, filename and text
    survive the dismiss instead of being thrown away. A failed
    capture never blocks the dismiss: it attaches as ok False
    and the dismiss proceeds.
    """
    from pathlib import Path

    focus_before = _guarded("dismiss:focus_before", current_focus, client)
    # Guard (vg49-lp26-claim-mood, live scratch 2026-12-14):
    # dismiss_current had no allowlist check of its own —
    # advance() classified first, but a direct caller on the
    # playable dwarfmode screen dismissed viewscreen_dwarfmodest
    # itself and DF died on the next unpause (three scratch
    # deaths, previously misattributed to memory pressure; the
    # lp26-vg49-relief claim leg died the same way). Refuse
    # anything classify_focus does not call dismissable: no
    # Lua runs, the audit names the refusal.
    kind, dismissable, reason = classify_focus(focus_before)
    if not dismissable:
        return {"focus_before": focus_before,
                "focus_after": focus_before,
                "dismissed": False, "screen": None,
                "removed": False, "refused": True,
                "kind": kind,
                "reason": (f"refusing to dismiss {focus_before!r}: "
                           f"{kind} ({reason})")}
    # VG-14: capture before dismiss — after dismiss the screen
    # (and its text) is gone.
    textviewer = None
    if isinstance(focus_before, str) \
            and focus_before.startswith("textviewer"):
        try:
            # VG-36d: the capture is step-named, but it stays
            # best-effort — a dead connection here records the step
            # in the capture-failure reason and the dismiss still
            # proceeds (its own step names the failure if DF is
            # really dead).
            textviewer = _guarded(
                "dismiss:read_textviewer", read_textviewer, client)
        except Exception as exc:  # noqa: BLE001 - capture is best-effort
            step = getattr(exc, "step", None)
            why = (f"{step}: {exc}" if isinstance(step, str) and step
                   else str(exc))
            textviewer = {"ok": False, "reason": f"capture failed: {why}"}
    lua_dir = Path(__file__).resolve().parent / "lua"
    prelude = (lua_dir / "json.lua").read_text()
    code = prelude + """
local vs = dfhack.gui.getCurViewscreen()
local out = {}
out.vs = vs and tostring(vs) or "nil"
if vs then
  dfhack.screen.dismiss(vs)
  out.is_dismissed = dfhack.screen.isDismissed(vs)
else
  out.is_dismissed = false
end
dfh_print(out)
"""
    result = _guarded("dismiss:dismiss_lua", client.run_lua_json,
                      code, timeout=15.0)
    dismissed = bool(result.get("is_dismissed"))
    # VG-36c: NO unpause-and-repause here — that window is what
    # crash 6 died in (dismiss:focus_after, 2026-11-30). The
    # removal lands when the game next enters its event loop
    # (the tick-end unpause); the re-read below is expected to
    # still show the old screen, and that is pending, not a
    # failure. The pause state is untouched: no set_paused call
    # is made anywhere in this function.
    focus_after = _guarded("dismiss:focus_after", current_focus, client)
    if not dismissed:
        removed: Optional[bool] = False
    elif focus_after is not None and focus_after != focus_before:
        removed = True
    else:
        removed = None
    audit: dict[str, Any] = {
        "focus_before": focus_before, "focus_after": focus_after,
        "dismissed": dismissed, "screen": result.get("vs"),
        "removed": removed}
    if textviewer is not None:
        audit["textviewer"] = textviewer
    return audit


def resolve_topicmeeting(client: DFHackClient) -> dict[str, Any]:
    """Resolve a topicmeeting (liaison meeting peek view) programmatically.

    Proven live 2026-11-27 on the scratch fort (region5, tick 222291):
    the topicmeeting cannot be ended with ``dfhack.screen.dismiss`` —
    the game re-creates it every tick while the meeting's dipscript is
    mid-conversation (five failed experiments: dismiss child, parent,
    both, ``option_key_pressed`` write, popup close-flag write). The
    programmatic route runs ``lua/resolve_meeting.lua``: it writes
    ``meeting.cur_step`` to the LAST dipscript step (the farewell
    textviewer, whose ``next_step_idx`` is -1 = script end) and
    dismisses the topicmeeting child + parent meetingst. The next
    tick presents the bye textviewer (dismissable by the proven
    textviewer route); the game sets ``cur_step`` to -1 (its own done
    marker), the liaison leaves, and the clock runs. No keypress is
    used anywhere in this route — the 'a' keypress Mikey allowed as
    an absolute last resort was never needed.

    The jump skips only the remaining discussion DISPLAY: by the time
    the peek view is showing, the discussion steps' state effects
    (topic list built, history recorded) have already happened; the
    farewell text is still shown. No agreement is made (there is
    none in this script) and the liaison returns next year.

    Returns the Lua helper's audit dict (ok False + reason when the
    route does not apply — e.g. the last step is not a farewell
    textviewer — in which case nothing is written). The caller
    (``advance``) then clears the bye textviewer and verifies the
    clock.
    """
    from pathlib import Path

    lua_dir = Path(__file__).resolve().parent / "lua"
    prelude = (lua_dir / "json.lua").read_text()
    helper = (lua_dir / "resolve_meeting.lua").read_text()
    return client.run_lua_json(prelude + "\n" + helper, timeout=15.0)


def advance(client: DFHackClient, *, max_rounds: int = 5,
            prev_tick: Optional[int] = None,
            caravan: dict[str, Any] | None = None,
            has_depot: bool = False,
            leader_available: bool = False) -> dict[str, Any]:
    """The harness ``advance`` check (dfkit's ``advance`` equivalent).

    While time is not moving, check the current viewscreen; if a
    blocking screen is present, dismiss it programmatically (per the
    allowlist) and re-check. Names the last blocking screen in a
    zero-tick failure instead of timing out quietly.

    VG-36c (no unpause): ``is_blocking`` compares the game tick
    across planner ticks (``prev_tick`` — the tick the previous
    planner tick read, supplied by the caller; None on a first
    sighting, which is assumed blocked) instead of unpausing for
    2 s, and ``dismiss_current`` marks the screen for removal
    WITHOUT unpausing to force the event loop. The removal is
    therefore verified on the NEXT planner tick, not in this call:
    a dismiss that marks the screen but leaves it still up
    returns ``ok`` False with ``dismiss_pending`` True — the
    caller must still let the game run (the daemon's tick-end
    unpause) so the removal lands, and must NOT act through the
    dialog this tick. A dismiss that is refused (dismissed False)
    is a failure as before. ``prev_tick`` is threaded through to
    every ``is_blocking`` call in this advance.

    ``caravan`` is the at-depot caravan (a
    ``trade_screen.describe_caravan`` result) from the most recent
    collect, or None when unknown. It is used only to name a trade
    screen in the refusal — the screen stays refused either way.

    ``has_depot`` / ``leader_available`` are the fort's depot and
    leader state from the daemon's trading cache (one tick stale at
    most — the cache refreshes after every full collect). They
    decide a liaison meeting: with a depot and a leader the meeting
    is SURFACED to the agent (the fort can use the trade agreement)
    instead of auto-ended; without either it is ended with the
    proven dipscript jump, as before. A surfaced meeting carries
    ``liaison`` (the meeting summary + recommendation) and the tick
    is skipped — the meeting stays up until a human acts on it (or
    a future agreement action lands); it is never auto-ended when
    there is an agreement to gain. A resolved meeting also returns
    ``dismiss_pending`` True: the bye textviewer it produces
    appears only once the game runs its event loop, i.e. next
    tick — the advance must not loop re-resolving the same
    meeting inside this call.

    Returns a dict: ok (bool), cleared (list of audit dicts, one per
    screen dismissed — a dismissed textviewer carries its captured
    content under "textviewer", read before the dismiss, VG-14;
    a dismissed DFHack menu (VG-50) carries no capture — there is
    no game text to preserve on a menu — and never flags
    game_over),
    blocked_by (the focus string that could not be cleared, or None), reason, and game_over (bool — True only when
    an export_region screen was cleared: the fort has fallen and the
    game-over flow was dismissed, so the caller should stop the loop
    cleanly instead of ticking on; LP-16 hook, dialogs.py side only —
    the daemon wiring is described in docs/integrations/INTEGRATION-lp16-export-region.md). ``ok`` is False
    when a blocking screen is game-committing or unknown (refused) or
    when a dismiss did not remove the screen within ``max_rounds`` rounds. A refused trade
    screen also carries ``trade_state`` (the named state) and
    ``trade_route`` (the route_for decision: action + reason). A
    surfaced liaison meeting also carries ``liaison``. Every return
    carries ``tick`` — the freshest game tick ``is_blocking`` read
    in this call (None when no tick was read) — so the caller can
    store it as the next tick's ``prev_tick`` baseline.

    VG-36d: an RPC failure inside is_blocking or dismiss_current
    raises AdvanceStepError naming the exact inner call that died
    (``exc.step``, e.g. "is_blocking:tick_after") — the caller
    journals the step instead of the advance as a whole.
    """
    cleared: list[dict[str, Any]] = []
    # The freshest tick is_blocking read in this call (None until
    # the first check): threaded into every return as "tick" so
    # the caller can store it as the next tick's prev_tick.
    last_tick: Optional[int] = None
    # LP-16 hook: set only when an export_region dismiss actually
    # clears the screen (dismissed and removed). The daemon reads
    # this flag to stop the loop cleanly on game over; this module
    # never stops anything itself.
    game_over = False
    for _ in range(max_rounds):
        check = is_blocking(client, prev_tick=prev_tick)
        tick = check.get("tick_after")
        if isinstance(tick, int) and not isinstance(tick, bool):
            last_tick = tick
        if not check.get("blocked"):
            return {"ok": True, "cleared": cleared, "blocked_by": None,
                    "reason": "clock advancing; no blocking modal",
                    "game_over": game_over, "tick": last_tick}
        focus = check.get("focus")
        kind = check.get("kind")
        # A topicmeeting is not dismissable by screen.dismiss, but
        # it IS resolvable: jump the dipscript to its farewell step
        # (resolve_topicmeeting, proven live 2026-11-27). The bye
        # textviewer that follows is an ordinary dismissable screen,
        # cleared by the next TICK (VG-36c: it appears only once the
        # game runs its event loop, and the advance never unpauses
        # — so a resolved meeting returns dismiss_pending and the
        # caller lets the game run; looping here would re-resolve
        # the same un-removed meeting every round). BUT: when the
        # fort has a depot and a leader, the meeting is SURFACED
        # to the agent instead of auto-ended — the fort can use
        # the trade agreement (TRADING.md §6). The meeting stays
        # up until a human acts on it; it is never auto-ended
        # when there is an agreement to gain.
        if kind == "undismissable" and focus and focus.startswith("topicmeeting"):
            meeting = describe_liaison_meeting(
                focus, has_depot=has_depot,
                leader_available=leader_available)
            if meeting.get("recommendation") == "surface_to_agent":
                return {"ok": False, "cleared": cleared,
                        "blocked_by": focus,
                        "reason": (
                            f"liaison meeting surfaced to the agent: "
                            f"{meeting.get('summary')}; the meeting "
                            f"stays up until a human acts on it"),
                        "game_over": game_over,
                        "liaison": meeting, "tick": last_tick}
            audit = resolve_topicmeeting(client)
            audit["focus"] = focus
            cleared.append(audit)
            if not audit.get("ok"):
                return {"ok": False, "cleared": cleared,
                        "blocked_by": focus,
                        "reason": (f"topicmeeting could not be resolved "
                                   f"programmatically: "
                                   f"{audit.get('reason') or audit.get('error')}"),
                        "game_over": game_over, "tick": last_tick}
            return {"ok": False, "cleared": cleared,
                    "blocked_by": focus,
                    "reason": ("liaison meeting resolved; the bye "
                               "textviewer appears once the game "
                               "runs — verified next tick"),
                    "game_over": game_over, "dismiss_pending": True,
                    "tick": last_tick}
        if kind == "dfhack_menu":
            # VG-50: a DFHack menu is not a game dialog (no text
            # to capture — dismiss_current only captures textviewer
            # content, so no capture runs here) but it is dismissed
            # by the same proven screen.dismiss path. Route it
            # through the dismissable block below; the export_region
            # game_over flag keys off the focus string, so a menu
            # can never set it.
            kind = "dismissable"
        if kind != "dismissable":
            # R2-5: a refused trade screen is named, not just
            # refused by focus string. describe_trade_screen
            # names the screen + caravan; route_for is the
            # decision behind the refusal (no offer approved and
            # no proven route yet, so it returns "refuse"). The
            # screen stays refused — tradegoods is NOT added to
            # the dialog allowlist as dismissable.
            result: dict[str, Any] = {
                "ok": False, "cleared": cleared, "blocked_by": focus,
                "reason": (f"blocking modal {focus!r} is {kind} "
                           f"({check.get('reason')}); refusing to "
                           f"dismiss — returning as a failure"),
                "game_over": game_over, "tick": last_tick}
            if focus and is_trade_screen(focus):
                route = route_for(focus, caravan=caravan)
                result["trade_state"] = describe_trade_screen(
                    focus, caravan)
                result["trade_route"] = {
                    "action": route["action"],
                    "reason": route["reason"]}
            return result
        audit = dismiss_current(client)
        audit["focus"] = focus
        cleared.append(audit)
        if not audit.get("dismissed") or audit.get("removed") is False:
            return {"ok": False, "cleared": cleared, "blocked_by": focus,
                    "reason": (f"dismiss of {focus!r} did not remove "
                               f"the screen (dismissed="
                               f"{audit.get('dismissed')}, removed="
                               f"{audit.get('removed')})"),
                    "game_over": game_over, "tick": last_tick}
        if audit.get("removed") is None:
            # VG-36c: the screen is marked for removal but still
            # up — the removal lands only when the game enters
            # its event loop (the tick-end unpause), so it is
            # verified next tick, not here. Return now: looping
            # would re-dismiss the same un-removed screen, and
            # the caller must let the game run (dismiss_pending)
            # instead of acting through the dialog this tick.
            return {"ok": False, "cleared": cleared,
                    "blocked_by": focus,
                    "reason": (f"dismiss of {focus!r} marked for "
                               f"removal; verified next tick "
                               f"(no unpause — VG-36c)"),
                    "game_over": game_over, "dismiss_pending": True,
                    "tick": last_tick}
        # LP-16: a cleared export_region means the fort has fallen
        # and the game-over flow was dismissed. Flag it (only on a
        # successful clear — a failed dismiss is not a game over,
        # it is a stuck modal) so the caller can stop cleanly.
        # (A pending removal is NOT a clear yet: game_over waits
        # for the next tick's verification.)
        if focus and focus.startswith("export_region"):
            game_over = True
    check = is_blocking(client, prev_tick=prev_tick)
    tick = check.get("tick_after")
    if isinstance(tick, int) and not isinstance(tick, bool):
        last_tick = tick
    return {"ok": not check.get("blocked"), "cleared": cleared,
            "blocked_by": check.get("focus") if check.get("blocked") else None,
            "game_over": game_over, "tick": last_tick,
            "reason": ("clock still blocked after "
                       f"{max_rounds} dismiss rounds" if check.get("blocked")
                       else "clock advancing after dismiss rounds")}


def _read_status_tick(client: DFHackClient) -> Optional[int]:
    """Absolute game tick from a paused status-only collect.

    The status section carries ``year_tick`` (``status.lua``) —
    never a ``tick`` key — so a ``status.get("tick")`` read is
    always None. The track loaders' liaison-clear check read
    exactly that key and never saw the clock move, so every load
    reported "liaison clear unverified" even when the clock was
    running. Read it through ``clock.absolute_tick_from_status``
    instead: year + year_tick as one absolute tick (LP-14 —
    absolute ticks everywhere the timeline is ordered), so a year
    boundary between two reads is a +1 advance, never a wrap to
    0. A failed or malformed read is None, never a raise.
    """
    from .clock import absolute_tick_from_status
    from .observe import collect
    from .read_safety import paused_read
    try:
        st = paused_read(client, lambda: collect(
            client, sections=("status",)))
    except Exception:  # noqa: BLE001 - unreadable tick, never a raise
        return None
    if not isinstance(st, dict):
        return None
    return absolute_tick_from_status(st.get("status"))


def clear_liaison_meeting(
        client: DFHackClient, *, rounds: int = 5,
        settle_seconds: float = 2.0,
        ) -> tuple[bool, Optional[int], list[dict[str, Any]]]:
    """Clear the outpost-liaison meeting trap after a save load.

    Loading an S2 backup presents the outpost-liaison meeting,
    which force-pauses the game and freezes the clock — it looks
    exactly like broken job creation until it is cleared. This is
    the shared form of the track loaders' ``clear_liaison`` (the
    copy-pasted copies in the scratch loaders all read the tick
    from the wrong key — see :func:`_read_status_tick` — and so
    never verified the clear): unpause briefly so the event loop
    can process dismissals, run rounds of :func:`advance` until
    the clock moves, then re-pause. Returns ``(ok, tick,
    round_log)``: ``ok`` True when the clock moved between two
    reads, ``tick`` the ABSOLUTE tick at success (or the last
    read tick when the clock never moved), and ``round_log`` one
    dict per round (round, ok, blocked_by, cleared count, tick)
    for the caller's diagnostics.

    No new liaison logic: the same :func:`advance` /
    :func:`resolve_topicmeeting` route, the same 5 rounds, the
    same ``max_rounds=5``, the same 2 s settle between rounds as
    the loaders. An :func:`advance` failure propagates — a dead
    connection fails loudly, never as a silent "cleared". The
    game is re-paused on success and on failure (best effort);
    the unpause itself failing does not stop the rounds (the
    advance's own paused reads still run).
    """
    from .actions import set_paused
    try:
        set_paused(client, False)
    except Exception:  # noqa: BLE001 - rounds still run
        pass
    prev: Optional[int] = None
    round_log: list[dict[str, Any]] = []
    for rnd in range(1, rounds + 1):
        res = advance(client, max_rounds=5, prev_tick=prev)
        time.sleep(settle_seconds)
        tick = _read_status_tick(client)
        round_log.append({
            "round": rnd, "ok": res.get("ok"),
            "blocked_by": res.get("blocked_by"),
            "cleared": len(res.get("cleared") or []),
            "tick": tick})
        if tick is not None and prev is not None and tick > prev:
            try:
                set_paused(client, True)
            except Exception:  # noqa: BLE001 - already verified
                pass
            return True, tick, round_log
        prev = tick
    try:
        set_paused(client, True)
    except Exception:  # noqa: BLE001 - already verified
        pass
    return False, prev, round_log

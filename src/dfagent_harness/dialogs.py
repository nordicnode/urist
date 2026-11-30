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
when the game enters its event loop, so a dismiss is followed by a
short unpause-and-repause to let it take effect.

Detection: ``dfhack.gui.getCurFocus()`` gives the current focus
string; a modal is blocking when the focus is not the dwarfmode
screen AND the game clock (``year_tick``) is not advancing while the
game is unpaused. The daemon's focus probe already reads GUI state
only (safe while running); the clock check needs two tick reads
around a short wait.

Safety: not every modal may be dismissed. A modal whose only option
is game-committing must be NAMED and returned as a failure, never
chosen for the player. The allowlist below is built from live
evidence; anything outside it is refused.
"""

from __future__ import annotations

import time
from typing import Any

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
    "non_modal", "dismissable", "undismissable", "unknown".
    "undismissable" covers both game-committing screens (closing
    without choosing would commit the game or lose state) and
    screens where dismissal does not work at all (the screen
    re-creates); both are refused and named, never dismissed.
    A non-string focus (untrusted Lua JSON can return anything) is
    "unknown", never matched — the prefix match below is str-only.
    """
    if not isinstance(focus, str) or not focus:
        return ("unknown", False, "no focus string")
    for prefix in NON_MODAL_PREFIXES:
        if focus.startswith(prefix):
            return ("non_modal", False, "playable screen")
    for prefix, (ok, reason) in ALLOWLIST.items():
        if focus.startswith(prefix):
            return ("dismissable" if ok else "undismissable", ok, reason)
    return ("unknown", False, f"focus {focus!r} is not in the dialog allowlist")


def current_focus(client: DFHackClient) -> str | None:
    """Read the current focus string (GUI state only, safe while running)."""
    from .ui import get_focus

    probe = get_focus(client, timeout=10.0)
    return probe.get("focus") if probe.get("ok") else None


def is_blocking(client: DFHackClient, *, wait_s: float = 2.0) -> dict[str, Any]:
    """Is a modal blocking the clock?

    Reads the focus and the game tick, waits ``wait_s`` seconds with
    the game unpaused, and reads the tick again. A modal is blocking
    when the focus is not a playable screen AND the tick did not
    advance. Returns a dict with focus, classification, tick_before,
    tick_after, and blocked (bool). The game is left in the pause
    state it was found in.

    VG-36d: every inner RPC call is step-named (see AdvanceStepError)
    so a failure names the exact call that hit the dead connection
    instead of the advance as a whole.
    """
    from .actions import get_paused, set_paused
    from .observe import collect
    from .read_safety import paused_read

    focus = _guarded("is_blocking:focus", current_focus, client)
    kind, dismissable, reason = classify_focus(focus)
    if kind == "non_modal":
        return {"focus": focus, "kind": kind, "dismissable": False,
                "reason": reason, "blocked": False}
    was_paused = _guarded("is_blocking:pause_state", get_paused, client)
    # Tick before: a paused collect is the ground truth.
    before = _guarded(
        "is_blocking:tick_before", paused_read, client,
        lambda: collect(client, sections=("status",)))
    tick_before = ((before.get("status") or {}).get("year_tick"))
    if was_paused:
        _guarded("is_blocking:unpause", set_paused, client, False)
    time.sleep(wait_s)
    # Tick after: pause again first (a read while running is unsafe),
    # then collect. The pause also restores the entry state.
    _guarded("is_blocking:repause", set_paused, client, True)
    after = _guarded(
        "is_blocking:tick_after", paused_read, client,
        lambda: collect(client, sections=("status",)))
    tick_after = ((after.get("status") or {}).get("year_tick"))
    if not was_paused:
        _guarded("is_blocking:restore", set_paused, client, False)
    blocked = (tick_before is not None and tick_after is not None
               and tick_after <= tick_before)
    return {"focus": focus, "kind": kind, "dismissable": dismissable,
            "reason": reason, "tick_before": tick_before,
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
    base = (f"{audit.get('focus')} -> {audit.get('focus_after')} "
            f"(dismissed={audit.get('dismissed')}, "
            f"removed={audit.get('removed')})")
    tv = audit.get("textviewer")
    if not isinstance(tv, dict) or not tv.get("ok"):
        return base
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
              if tv.get("static_page") else "")
    return (f"{base}; textviewer title={title!r} page={fn}{static}; "
            f"text: {text!r}")


def dismiss_current(client: DFHackClient) -> dict[str, Any]:
    """Dismiss the current viewscreen programmatically.

    Uses ``dfhack.screen.dismiss`` on the topmost viewscreen, verifies
    with ``isDismissed``, then lets the game enter its event loop
    (a short unpause-and-repause) so the removal takes effect, and
    re-reads the focus. Returns an audit dict: focus_before,
    focus_after, dismissed (bool), and the screen that was cleared.
    Raises on a transport failure; returns dismissed False (not an
    exception) when the screen refuses the dismiss mark.

    VG-14 (LP-17/LP-23): when the screen is a textviewer, its
    content is read FIRST (read_textviewer) and attached as
    ``textviewer`` on the audit — the journal call sites log it
    from there, so the fall page's title, filename and text
    survive the dismiss instead of being thrown away. A failed
    capture never blocks the dismiss: it attaches as ok False
    and the dismiss proceeds.
    """
    from pathlib import Path

    from .actions import get_paused, set_paused

    focus_before = _guarded("dismiss:focus_before", current_focus, client)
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
    # The removal happens when the game enters its event loop.
    was_paused = _guarded("dismiss:pause_state", get_paused, client)
    if was_paused:
        _guarded("dismiss:unpause", set_paused, client, False)
        time.sleep(1.0)
        _guarded("dismiss:repause", set_paused, client, True)
    time.sleep(0.5)
    focus_after = _guarded("dismiss:focus_after", current_focus, client)
    audit: dict[str, Any] = {
        "focus_before": focus_before, "focus_after": focus_after,
        "dismissed": dismissed, "screen": result.get("vs"),
        "removed": focus_after != focus_before}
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
            wait_s: float = 2.0,
            caravan: dict[str, Any] | None = None,
            has_depot: bool = False,
            leader_available: bool = False) -> dict[str, Any]:
    """The harness ``advance`` check (dfkit's ``advance`` equivalent).

    While time is not moving, check the current viewscreen; if a
    blocking screen is present, dismiss it programmatically (per the
    allowlist) and re-check. Names the last blocking screen in a
    zero-tick failure instead of timing out quietly.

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
    there is an agreement to gain.

    Returns a dict: ok (bool), cleared (list of audit dicts, one per
    screen dismissed — a dismissed textviewer carries its captured
    content under "textviewer", read before the dismiss, VG-14),
    blocked_by (the focus string that could not be cleared, or None), reason, and game_over (bool — True only when
    an export_region screen was cleared: the fort has fallen and the
    game-over flow was dismissed, so the caller should stop the loop
    cleanly instead of ticking on; LP-16 hook, dialogs.py side only —
    the daemon wiring is described in docs/integrations/INTEGRATION-lp16-export-region.md). ``ok`` is False
    when a blocking screen is game-committing or unknown (refused) or
    when a dismiss did not remove the screen within ``max_rounds`` rounds. A refused trade
    screen also carries ``trade_state`` (the named state) and
    ``trade_route`` (the route_for decision: action + reason). A
    surfaced liaison meeting also carries ``liaison``.

    VG-36d: an RPC failure inside is_blocking or dismiss_current
    raises AdvanceStepError naming the exact inner call that died
    (``exc.step``, e.g. "is_blocking:tick_after") — the caller
    journals the step instead of the advance as a whole.
    """
    cleared: list[dict[str, Any]] = []
    # LP-16 hook: set only when an export_region dismiss actually
    # clears the screen (dismissed and removed). The daemon reads
    # this flag to stop the loop cleanly on game over; this module
    # never stops anything itself.
    game_over = False
    for _ in range(max_rounds):
        check = is_blocking(client, wait_s=wait_s)
        if not check.get("blocked"):
            return {"ok": True, "cleared": cleared, "blocked_by": None,
                    "reason": "clock advancing; no blocking modal",
                    "game_over": game_over}
        focus = check.get("focus")
        kind = check.get("kind")
        # A topicmeeting is not dismissable by screen.dismiss, but
        # it IS resolvable: jump the dipscript to its farewell step
        # (resolve_topicmeeting, proven live 2026-11-27). The bye
        # textviewer that follows is an ordinary dismissable screen,
        # cleared by the next round. BUT: when the fort has a depot
        # and a leader, the meeting is SURFACED to the agent instead
        # of auto-ended — the fort can use the trade agreement
        # (TRADING.md §6). The meeting stays up until a human acts
        # on it; it is never auto-ended when there is an agreement
        # to gain.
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
                        "liaison": meeting}
            audit = resolve_topicmeeting(client)
            audit["focus"] = focus
            cleared.append(audit)
            if not audit.get("ok"):
                return {"ok": False, "cleared": cleared,
                        "blocked_by": focus,
                        "reason": (f"topicmeeting could not be resolved "
                                   f"programmatically: "
                                   f"{audit.get('reason') or audit.get('error')}"),
                        "game_over": game_over}
            continue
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
                "game_over": game_over}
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
        if not audit.get("dismissed") or not audit.get("removed"):
            return {"ok": False, "cleared": cleared, "blocked_by": focus,
                    "reason": (f"dismiss of {focus!r} did not remove "
                               f"the screen (dismissed="
                               f"{audit.get('dismissed')}, removed="
                               f"{audit.get('removed')})"),
                    "game_over": game_over}
        # LP-16: a cleared export_region means the fort has fallen
        # and the game-over flow was dismissed. Flag it (only on a
        # successful clear — a failed dismiss is not a game over,
        # it is a stuck modal) so the caller can stop cleanly.
        if focus and focus.startswith("export_region"):
            game_over = True
    check = is_blocking(client, wait_s=wait_s)
    return {"ok": not check.get("blocked"), "cleared": cleared,
            "blocked_by": check.get("focus") if check.get("blocked") else None,
            "game_over": game_over,
            "reason": ("clock still blocked after "
                       f"{max_rounds} dismiss rounds" if check.get("blocked")
                       else "clock advancing after dismiss rounds")}

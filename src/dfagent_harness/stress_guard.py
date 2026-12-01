"""LP-26 imminent-break guard: detect a stress breakdown as it
starts and say so, so the tick spends its 2-action budget on the
relief/slab steps instead of survival queueing. Pure functions
only — no RPC, no live game; the one import is the stress
classifier (deferred, see below).

Live grounding (fall 13, 2026-11-30 ~12:10 UTC): the breakdown
sequence is a ghost battering Logem -> tantrum -> cancels Gather
Plants -> stumbling obliviously -> cancels Gather Plants -> a
second ghost batters Logem -> "Logem has gone berserk!". The
cancellations and the battering are the observable edge: they
arrive as events in the tick (job_cancelled from the reports,
dwarf_distress tantrum_risk from the stress category, report
with "batters" in the text) in the minutes before the berserk.
The planner calls :func:`break_imminent` from decide() and,
when it trips, logs a priority-1 guard decision and boosts the
relief (1f/1g) and slab (4a) steps to priority 1.

There is no "calm the dwarf" action in the harness — the guard
does not pretend to stop a berserk in progress. What it does is
reorder the tick: the relief/slab steps are the only work that
addresses the break (satisfy a need, lay the battering ghost to
rest), and without the boost they lose the 2-action budget to
brew/gather (priority 1-3) on the exact ticks they matter most.

Trip condition: a living citizen at stress category 0 (the
level — ``stress.classify``, fail-closed to 0 for an unreadable
category, same as the dig gate) AND a fresh trigger event in
this tick's events — one of:

* a ``job_cancelled`` event (the stress signature is the
  game's empty-cause cancellation; the event carries the report
  text, which names the dwarf and the job — when a breaking
  citizen's name is known the text must name them);
* a ``dwarf_distress`` event with data kind ``tantrum_risk``
  (edge-triggered when the dwarf hits category 0 or it worsens —
  attributed by unit_id or name when the event carries one, so
  another dwarf's tantrum risk does not trip this dwarf's
  guard);
* a ``report`` event whose text has "batters" in it and names
  the breaking citizen (the proximate trigger, live: "Es
  Oslanlumash Vathezoddom, Ghostly Miner batters Logem
  Uzolonul"). Names match accent-folded — the game folds
  accents in reports (the record reads "Uzolònul", the report
  "Uzolonul"), so an exact match would never trip.

"Fresh" means the event's tick is within the last in-game day
(1200 ticks) of the snapshot tick, inclusive of the snapshot
tick itself: the daemon hands decide() a rolling 200-event
window, so an unfiltered scan would re-trip on the same
cancellation for tick after tick; and the planner tick's state
is the poller's last state (one poll stale at most), so a
current-poll event lands at or just before the snapshot tick.
An event with no usable tick never trips (fail-safe: the guard
stays silent rather than firing on an unattributable event).
The guard does NOT trip on the level alone: Logem sits at
category 0 for the whole run, and a guard that is always on
is a mode, not a guard — it would permanently deprioritise
survival queueing for years of in-game recovery. It also does
not trip once the dwarf is already insane (berserk/melancholy/
raving): the caller gates on that (planner 1d2 owns the insane
state); this module is mood-agnostic by design.

Malformed input never raises: a non-list citizens/events, a
non-dict citizen/event, a missing/non-dict stress dict, a
non-int tick, or a non-str event text is skipped, never
counted. A citizen whose stress record is malformed is
skipped (the guard is advisory — the fail-closed reading
belongs to stress.py/rank_candidates, which own decisions
about the dwarf himself; the guard only reorders a tick).
"""

from __future__ import annotations

import unicodedata
from typing import Any, Optional

__all__ = [
    "BREAK_WINDOW_TICKS",
    "break_imminent",
]

#: The freshness window, in game ticks: an event trips the
#: guard only when it arrived within the last in-game day
#: (1200 ticks) of the snapshot tick. The planner tick runs
#: roughly once a day of game time apart on the live fort
#: (~40 s wall at ~30 ticks/s), so a current-poll event lands
#: inside the window on the tick after it is seen, and clears
#: the tick after that.
BREAK_WINDOW_TICKS = 1200


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _fold(text: str) -> str:
    """Accent- and case-folded text, for matching a citizen name
    against report text. The game's reports fold accents — live,
    the citizen record reads "Logem Uzolònul" but the battering
    report reads "Logem Uzolonul" (fall 13) — so an exact
    substring match would never trip on the battering signal,
    the proximate trigger. Folding both sides keeps the match
    while the reason still quotes the original text."""
    folded = unicodedata.normalize("NFKD", text)
    folded = folded.encode("ascii", "ignore").decode("ascii")
    return folded.casefold()


def _breaking_citizens(citizens: Any) -> list[dict[str, Any]]:
    """Living citizens at stress category 0, or [].

    Classification is stress.classify (fail-closed to 0 for an
    unreadable category); a citizen classify() rejects (a
    non-dict record, a missing/non-dict stress dict, a non-int
    level/category) is skipped, never counted — the guard is
    advisory and must never raise out of decide()."""
    if not isinstance(citizens, (list, tuple)):
        return []
    from .stress import classify
    out = []
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        try:
            _, category, _ = classify(citizen)
        except TypeError:
            continue
        if category == 0:
            out.append(citizen)
    return out


def _event_tick(event: dict[str, Any], tick: int) -> bool:
    """True when the event is fresh: its tick is an int within
    [tick - BREAK_WINDOW_TICKS, tick]. An event with no int tick
    is never fresh."""
    event_tick = event.get("tick")
    if not _is_int(event_tick):
        return False
    return tick - BREAK_WINDOW_TICKS <= event_tick <= tick


def _event_text(event: dict[str, Any]) -> str:
    data = event.get("data")
    if not isinstance(data, dict):
        return ""
    text = data.get("text")
    return text if isinstance(text, str) else ""


def _event_detail(event: dict[str, Any]) -> str:
    data = event.get("data")
    if not isinstance(data, dict):
        return ""
    detail = data.get("detail")
    return detail if isinstance(detail, str) else ""


def break_imminent(citizens: Any, events: Any, tick: Any
                   ) -> Optional[str]:
    """The imminent-break reason, or None.

    ``citizens`` is the snapshot citizen list (living only);
    ``events`` is the tick's event list (the daemon's rolling
    window — each event carries ``type``, ``tick``, and ``data``,
    see events.make_event); ``tick`` is the snapshot's year
    tick. Returns a one-line reason naming the trigger ("Logem
    Uzolònul cancels Gather Plants: ...", "ghost ... batters
    Logem ...", "tantrum risk: ...") when a category-0 citizen
    and a fresh trigger event coincide, else None. The caller
    (planner decide()) gates on the dwarf not already being
    insane and spends the reason in a priority-1 log decision
    plus the relief/slab priority boost. Malformed input never
    raises — see the module docstring.
    """
    if not _is_int(tick):
        return None
    breaking = _breaking_citizens(citizens)
    if not breaking:
        return None
    if not isinstance(events, (list, tuple)):
        return None
    names = []
    for citizen in breaking:
        name = citizen.get("name")
        if isinstance(name, str) and name:
            names.append(_fold(name))
    for event in events:
        if not isinstance(event, dict):
            continue
        if not _event_tick(event, tick):
            continue
        etype = event.get("type")
        if etype == "job_cancelled":
            text = _event_text(event)
            if not text:
                continue
            # The event carries no unit_id — the report text
            # names the cancelling dwarf ("<name> cancels
            # <job>"). When a breaking citizen's name is known
            # the text must name them (accent-folded — the game
            # folds accents in reports, see _fold); when no
            # breaking citizen has a name the cancellation still
            # trips (with a sole citizen it is necessarily his,
            # and the text is quoted in the reason so the reader
            # can see who cancelled).
            if names and not any(name in _fold(text)
                                 for name in names):
                continue
            return f"breaking imminent: {text}"
        if etype == "dwarf_distress":
            data = event.get("data")
            if isinstance(data, dict) \
                    and data.get("kind") == "tantrum_risk":
                # Attribute when the event names its dwarf: a
                # tantrum risk for ANOTHER dwarf is not this
                # dwarf's break. unit_id wins when present; the
                # name (accent-folded) otherwise; an event with
                # neither still trips — in a breaking fort the
                # edge itself is the signal, same as an
                # unattributable cancellation.
                _uid = data.get("unit_id")
                _dname = data.get("name")
                if _is_int(_uid):
                    if not any(_is_int(c.get("id"))
                               and c.get("id") == _uid
                               for c in breaking):
                        continue
                elif isinstance(_dname, str) and _dname:
                    if not any(_fold(_dname) == name
                               for name in names):
                        continue
                detail = _event_detail(event)
                who = ""
                if isinstance(_dname, str) and _dname:
                    who = f"{_dname} — "
                return (f"breaking imminent: {who}tantrum risk"
                        + (f" ({detail})" if detail else ""))
            continue
        if etype == "report":
            text = _event_text(event)
            if "batters" not in text.lower():
                continue
            if not any(name in _fold(text) for name in names):
                continue
            return f"breaking imminent: {text}"
    return None

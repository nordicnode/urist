"""Stress-first intervention (breaking-dwarf protocol): pure logic.

docs/STRESS.md is the spec; this module is the pure decision half.
No harness imports, no RPC, no game state — it reads only the
snapshot citizen dicts the coordinator hands it (the same pattern
as survival.py / clock.py). The coordinator wires it at merge time;
docs/integrations/INTEGRATION.md names the exact wiring points.

Live grounding (coordinator-verified on fort Erushtathtat,
2026-11-29 ~17:20-17:30 UTC — do not re-probe): Logem Uzolònul
(5073), stress level 99994, category 0 ("at breaking point"),
labors BREWER / HERBALIST / MINE / PLANT. His dig was cancelled
6x with an EMPTY reason before the pick-629 flag clear and 3x
after it — STRESS verdict, not the pick. The harness had no
stress-first path: _distressed (planner.py:365) logged the
distress and no rule acted on it, rules 1b/1c sorted idle-first
with no stress term (a breaking dwarf reads as idle, so he
sorted FIRST), and the dig rule proposed dig_to_completion
regardless of whether any miner could dig.

Fail-closed / fail-loud split (read this before touching the
validation): a *value* the game could plausibly produce that this
module does not recognise — a missing category, None, or an int
outside 0..6 — is treated as category 0, the most stressed band.
A breaking dwarf must never be handed labor because his stress
could not be read. A *type* error — a non-dict citizen, a missing
or non-dict stress dict, a non-int level/category, a non-list
citizen list — raises TypeError instead of silently passing:
that is corrupt or untrusted structure, and guessing would hide
it. (Malformed-input rule, AGENTS.md: every function parsing
untrusted input gets a malformed-input test table.)

Category table (dfhack.units.getStressCategory: 0 most stressed,
6 least; baseline fort is category 3). This is a COPY of
dwarves.STRESS_WORDS — the copy is deliberate, so this module
keeps zero harness imports; if dwarves.py changes the words,
change them here too.
"""

import re
from typing import Any, Optional

STRESS_WORDS = {
    0: "at breaking point",
    1: "highly stressed",
    2: "stressed",
    3: "content",
    4: "relaxed",
    5: "very relaxed",
    6: "serene",
}

# Bands: 0 breaking, 1 highly stressed, 2 able (category >= 2).
# _distressed (planner.py:365) already treats 0/1 as stressed;
# the dig gate and the hold predicate use the same line.
BREAKING = 0
HIGHLY_STRESSED = 1
ABLE_MIN_CATEGORY = 2

# A failure reason that carries no cause of its own. _block
# (planner.py:1798) stores exactly "unknown cause" for an empty
# reason, so both spellings count as unknown here.
_UNKNOWN_REASONS = ("", "unknown", "unknown cause")

# Marker a stress-cause reason string carries, so
# _cause_still_holds can dispatch to the stress branch without
# substring-guessing: "cancelled by <name> at breaking point
# (stress category 0)".
_STRESS_CAUSE_RE = re.compile(
    r"^cancelled by .+ \(stress category ([01])\)$")


def _is_int(value: Any) -> bool:
    """True for a real int; bools are not ints here (True == 1
    would silently read as category 1)."""
    return isinstance(value, int) and not isinstance(value, bool)


def classify(citizen: dict[str, Any]) -> tuple[Optional[int],
                                                int, str]:
    """(level, category, words) for one snapshot citizen.

    Reads ``citizen["stress"]`` ({"level", "category"}, the shape
    dwarves.py builds for the snapshot). Level is informational:
    missing reads as None. Category drives every decision, so a
    missing/None/out-of-range category fails CLOSED to 0 ("at
    breaking point") — never to a calm band. Raises TypeError on
    a non-dict citizen, a missing or non-dict stress dict, or a
    non-int level/category.
    """
    if not isinstance(citizen, dict):
        raise TypeError(
            f"citizen must be a dict, got {type(citizen).__name__}")
    stress = citizen.get("stress")
    if not isinstance(stress, dict):
        raise TypeError(
            "citizen['stress'] must be a dict, got "
            f"{type(stress).__name__}")
    level = stress.get("level")
    if level is not None and not _is_int(level):
        raise TypeError(
            f"stress level must be an int or None, got {level!r}")
    category = stress.get("category")
    if category is None:
        # Fail closed: unreadable stress reads as breaking.
        return level, 0, STRESS_WORDS[0]
    if not _is_int(category):
        raise TypeError(
            f"stress category must be an int, got {category!r}")
    if category not in STRESS_WORDS:
        # Fail closed: an unknown category is not content.
        return level, 0, STRESS_WORDS[0]
    return level, category, STRESS_WORDS[category]


def stress_band(category: Any) -> int:
    """Band for a raw category: 0 breaking, 1 highly stressed,
    2 able (>= 2). Anything unrecognised (None, non-int,
    out-of-range) fails closed to band 0."""
    if _is_int(category):
        if category == 0:
            return 0
        if category == 1:
            return 1
        if category in STRESS_WORDS:
            return 2
    return 0


def _citizen_id(citizen: dict[str, Any]) -> int:
    """A citizen's int id, or TypeError — ranking without a
    deterministic tiebreak would silently order by input order."""
    cid = citizen.get("id")
    if not _is_int(cid):
        raise TypeError(
            f"citizen id must be an int, got {cid!r}")
    return cid


def _citizen_name(citizen: dict[str, Any]) -> str:
    name = citizen.get("name")
    if isinstance(name, str) and name:
        return name
    return f"#{_citizen_id(citizen)}"


def rank_candidates(citizens: list[dict[str, Any]]
                    ) -> list[dict[str, Any]]:
    """Labor candidates, stress-aware (STRESS.md §2.1).

    Sort key: stress band FIRST (category >= 2 before 1), then
    idle-first, then peasant, then lowest id WITHIN a band.
    Category-0 citizens are EXCLUDED entirely — they cannot be
    given a new labor. Insane citizens (mood 5/6/7
    Melancholy/Raving/Berserk, LP-21) are EXCLUDED the same
    way: an insane dwarf takes no orders, so ranking him is a
    doomed labor_toggle — and the category check alone misses
    him when his stress reads calmer than breaking (VG-49's
    Raving-with-category-2 case: the diagnoser already pins
    mood alone as deciding, and the ranker must too). Idle-first
    therefore never promotes a breaking dwarf over a busy calm
    one: a breaking idle dwarf loses to a busy content dwarf,
    because the band decides before idleness is even looked
    at. Returns a new list; the input order is untouched.
    Raises TypeError on a non-list, a non-dict citizen, or a
    citizen classify() rejects.
    """
    if not isinstance(citizens, list):
        raise TypeError(
            f"citizens must be a list, got {type(citizens).__name__}")
    ranked = []
    for citizen in citizens:
        if not isinstance(citizen, dict):
            raise TypeError(
                "citizen must be a dict, got "
                f"{type(citizen).__name__}")
        _, category, _ = classify(citizen)
        if category == 0:
            continue
        if _is_insane(citizen):
            continue
        # Band rank first: able (category >= 2) before highly
        # stressed (1). Idle/peasant/id decide only within a band.
        ranked.append((0 if category >= ABLE_MIN_CATEGORY else 1,
                       citizen))
    ranked.sort(key=lambda bc: (
        bc[0],
        0 if bc[1].get("idle") else 1,
        0 if bc[1].get("profession") == "Peasant" else 1,
        _citizen_id(bc[1])))
    return [citizen for _, citizen in ranked]


#: Insane moods (planner _INSANE_MOOD_IDS / _INSANE_MOOD_NAMES,
#: idle._INSANE_MOOD_IDS / _INSANE_MOOD_NAMES — the same pair,
#: restated so this module keeps zero harness imports).
_INSANE_MOOD_IDS = frozenset({5, 6, 7})
_INSANE_MOOD_NAMES = frozenset({"Melancholy", "Raving", "Berserk"})


def _is_insane(citizen: dict[str, Any]) -> bool:
    """True when the record carries an insane mood, by id or
    name (idle._is_insane, same rule)."""
    mood = citizen.get("mood")
    if _is_int(mood) and mood in _INSANE_MOOD_IDS:
        return True
    name = citizen.get("mood_name")
    return isinstance(name, str) and name in _INSANE_MOOD_NAMES


def dig_allowed(miners: list[dict[str, Any]]) -> bool:
    """Whether a dig may be proposed (STRESS.md §2.2).

    ``miners`` is the citizens holding MINE. False when no holder
    is category >= 2 and sane — every holder breaking/highly
    stressed, or insane, or no holder at all. An insane holder
    never counts, even at category >= 2 (LP-21: mood 5/6/7 — he
    takes no orders, so a dig he alone could work is a
    designation nobody claims). Raises TypeError on a non-list,
    a non-dict miner, or a miner classify() rejects.
    """
    if not isinstance(miners, list):
        raise TypeError(
            f"miners must be a list, got {type(miners).__name__}")
    for miner in miners:
        if not isinstance(miner, dict):
            raise TypeError(
                "miner must be a dict, got "
                f"{type(miner).__name__}")
        if _is_insane(miner):
            continue
        if classify(miner)[1] >= ABLE_MIN_CATEGORY:
            return True
    return False


def dig_block_reason(miners: list[dict[str, Any]]
                     ) -> Optional[str]:
    """The log-decision reason when dig_allowed() is False, else
    None. Names the worst holder (lowest category, then lowest
    id) so the model sees WHO cannot dig, not just that the dig
    is off the table — and when that holder is insane, names the
    mood instead of the stress category (an insane category-2
    holder reads "Content", which would mislead). Raises
    TypeError on the same malformed inputs dig_allowed()
    rejects.
    """
    if dig_allowed(miners):
        return None
    if not miners:
        return ("no miner able to dig — no citizen holds MINE; "
                "waiting on stress recovery or migrants")
    worst = min(miners,
                key=lambda m: (classify(m)[1], _citizen_id(m)))
    _, category, words = classify(worst)
    if _is_insane(worst):
        # Name the mood: the mood_name when the record carries
        # one, else the mood id's name (planner
        # _insane_mood_label, same mapping), else "insane".
        mood_name = worst.get("mood_name")
        if isinstance(mood_name, str) \
                and mood_name in _INSANE_MOOD_NAMES:
            mood_txt = mood_name
        else:
            mood = worst.get("mood")
            mood_txt = ({5: "Melancholy", 6: "Raving",
                         7: "Berserk"}.get(mood, "insane")
                        if _is_int(mood) else "insane")
        return (f"no miner able to dig — {_citizen_name(worst)} "
                f"is {mood_txt} (insane, takes no orders); "
                "waiting on a sane miner (labor toggle or "
                "migrants)")
    return (f"no miner able to dig — {_citizen_name(worst)} "
            f"{words} (stress category {category}); waiting on "
            "stress recovery or migrants")


def stress_cause(actor: Optional[dict[str, Any]],
                 reason: Optional[str]) -> Optional[str]:
    """The failure-memory reason for a failed action (§2.3).

    An empty/unknown failure reason from a category-0/1 actor is
    recorded as stress-caused: "cancelled by <name> at breaking
    point (stress category 0)" (or "highly stressed", 1). Returns
    None when the failure is NOT stress-caused: the reason names
    a cause of its own ("site not free", "no planned entrance",
    ...), the actor is category >= 2, or no actor is known
    (actor None). A known reason keeps its own cause even from a
    breaking dwarf — the stress attribution covers only the
    game's empty cancellations, which is exactly the live dig
    case (9 empty cancellations, pick ruled out). Raises
    TypeError on a non-dict actor or a non-str reason.
    """
    if actor is None:
        return None
    if not isinstance(actor, dict):
        raise TypeError(
            f"actor must be a dict or None, got {type(actor).__name__}")
    if reason is not None and not isinstance(reason, str):
        raise TypeError(
            f"reason must be a str or None, got {type(reason).__name__}")
    if (reason or "").strip().lower() not in _UNKNOWN_REASONS:
        return None
    _, category, words = classify(actor)
    if category >= ABLE_MIN_CATEGORY:
        return None
    name = actor.get("name")
    who = name if isinstance(name, str) and name else "a dwarf"
    return (f"cancelled by {who} {words} "
            f"(stress category {category})")


def is_stress_cause(reason: Any) -> bool:
    """True when a recorded reason string is a stress cause
    (one stress_cause() built). The coordinator dispatches on
    this before calling stress_block_holds(); a non-str reason
    is simply not a stress cause, never an error."""
    return (isinstance(reason, str)
            and _STRESS_CAUSE_RE.match(reason.strip()) is not None)


def stress_block_holds(reason: str,
                       citizens: list[dict[str, Any]],
                       candidates: Optional[list[dict[str, Any]]] = None
                       ) -> bool:
    """Whether a stress-caused failure block still holds (§2.3).

    State-based, like the rest of _cause_still_holds — NOT a
    timer. Holds while every citizen who could take the action
    is still category <= 1; clears the tick a candidate reaches
    category >= 2 (the acting dwarf recovered, or a calmer
    candidate exists). ``candidates`` is that could-take-it set
    (for the dig: MINE holders plus adults who could be given
    MINE); None means every citizen. An empty candidate set
    holds (fail closed: nobody can do it). Raises ValueError
    when ``reason`` is not a stress cause — call
    is_stress_cause() first; the coordinator's _cause_still_holds
    fails closed on unrecognised reasons and must never route
    one here by accident. Raises TypeError on a non-list
    citizens/candidates or a non-dict citizen.
    """
    if not is_stress_cause(reason):
        raise ValueError(
            f"not a stress-cause reason: {reason!r}")
    pool = citizens if candidates is None else candidates
    if not isinstance(pool, list):
        raise TypeError(
            f"citizens must be a list, got {type(pool).__name__}")
    if not pool:
        return True
    for citizen in pool:
        if not isinstance(citizen, dict):
            raise TypeError(
                "citizen must be a dict, got "
                f"{type(citizen).__name__}")
        if classify(citizen)[1] >= ABLE_MIN_CATEGORY:
            return False
    return True


def has_meeting_area(buildings: Any) -> bool:
    """True when the buildings list carries a Civzone whose
    zone_kind is meeting_area (buildings.lua emits the kind
    from the zone_flags; a Civzone with no zone_kind — a
    pre-change collect, or a failed read — is NOT a meeting
    area, never a guess). A non-list buildings reads as no
    meeting area."""
    if not isinstance(buildings, list):
        return False
    for b in buildings:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "Civzone" \
                and b.get("zone_kind") == "meeting_area":
            return True
    return False


def breaking_dwarf_item(citizen: dict[str, Any],
                        interventions: Optional[str] = None
                        ) -> Optional[dict[str, Any]]:
    """The breaking-dwarf attention item for one citizen (§2.4),
    or None when they are not category 0. Pure data — the shape
    build_attention() emits (priority, kind, text, unit_id, pos,
    at_baseline, tick) — with no attention.py import. The model
    sees WHY nothing is proposed for this dwarf instead of a
    silent fort. ``interventions`` is the plain-words
    intervention lines for this dwarf (idle
    .breaking_interventions): when given, they are appended,
    so the item names the executable path — the need, the
    route, and whether it can run right now — instead of only
    the unblock condition. Raises TypeError on a citizen
    classify() rejects.
    """
    if not isinstance(citizen, dict):
        raise TypeError(
            f"citizen must be a dict, got {type(citizen).__name__}")
    _, category, _ = classify(citizen)
    if category != 0:
        return None
    pos = citizen.get("pos")
    if not (isinstance(pos, (list, tuple)) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        pos = None
    else:
        pos = list(pos)
    text = (f"{_citizen_name(citizen)} is at breaking point "
            "— no production is proposed for them; what "
            "would unblock it is stress recovery, a calmer "
            "dwarf, or migrants.")
    if isinstance(interventions, str) and interventions:
        text += f" {interventions}"
    return {
        "priority": 1,
        "kind": "breaking_dwarf",
        "text": text,
        "unit_id": _citizen_id(citizen),
        "pos": pos,
        "at_baseline": False,
        "tick": None,
    }


def breaking_dwarf_items(citizens: list[dict[str, Any]]
                         ) -> list[dict[str, Any]]:
    """One breaking-dwarf item per category-0 citizen, else [].
    Raises TypeError on a non-list or a citizen classify()
    rejects."""
    if not isinstance(citizens, list):
        raise TypeError(
            f"citizens must be a list, got {type(citizens).__name__}")
    out = []
    for citizen in citizens:
        item = breaking_dwarf_item(citizen)
        if item is not None:
            out.append(item)
    return out


def stressed_dwarf_item(citizen: dict[str, Any],
                        interventions: Optional[str] = None
                        ) -> Optional[dict[str, Any]]:
    """The early-warning attention item for one sane,
    highly stressed (category-1) citizen, or None.

    The earliest reliable breaking signal while the dwarf is
    still sane and reachable: S2 live, Fikod Mistêmseng was
    "highly stressed since the 2nd" (category 1) and only
    tipped into raving on the 9th of Hematite — a week of
    in-game time with a visible signal and no item, no rule,
    nothing done; by category 0 he was already raving and
    unreachable, and he died of thirst 334-06-08. So this
    item fires one cutoff step earlier than
    breaking_dwarf_item, on the same deeply-unmet-need line
    the relief rules fire on (focus <= NEED_FOCUS_DEEP):
    the dwarf is named while an intervention can still land.
    An insane dwarf never gets one (he takes no orders — the
    breaking item owns that state), and a category-1 dwarf
    with no deeply unmet need gets none either (nothing to
    relieve, no item). Same shape as breaking_dwarf_item
    (priority 1 — the P1 list is uncapped, so an early
    warning is never pushed out by lower items). Raises
    TypeError on a citizen classify() rejects.
    """
    if not isinstance(citizen, dict):
        raise TypeError(
            f"citizen must be a dict, got {type(citizen).__name__}")
    _, category, _ = classify(citizen)
    if category != HIGHLY_STRESSED:
        return None
    if _is_insane(citizen):
        return None
    from .stress_relief import NEED_FOCUS_DEEP
    needs = citizen.get("needs")
    worst: Optional[int] = None
    worst_need: Optional[str] = None
    if isinstance(needs, list):
        for entry in needs:
            if not isinstance(entry, dict):
                continue
            need = entry.get("need")
            focus = entry.get("focus")
            if not isinstance(need, str) or not need:
                continue
            if not _is_int(focus) or focus > NEED_FOCUS_DEEP:
                continue
            if worst is None or focus < worst:
                worst = focus
                worst_need = need
    if worst is None or worst_need is None:
        return None
    pos = citizen.get("pos")
    if not (isinstance(pos, (list, tuple)) and len(pos) == 3
            and all(_is_int(v) for v in pos)):
        pos = None
    else:
        pos = list(pos)
    text = (f"{_citizen_name(citizen)} is highly stressed — one "
            f"step from breaking point, with {worst_need} deeply "
            f"unmet (focus {worst}). Act now, while he is still "
            f"sane: a raving dwarf takes no orders.")
    if isinstance(interventions, str) and interventions:
        text += f" {interventions}"
    return {
        "priority": 1,
        "kind": "stressed_dwarf",
        "text": text,
        "unit_id": _citizen_id(citizen),
        "pos": pos,
        "at_baseline": False,
        "tick": None,
    }

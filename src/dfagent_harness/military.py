"""Military / invasion response (R2-10).

Detection exists; response does not. That is the whole gap. The
planner already sees hostiles (near at 15 tiles, critical at 5) and
its only answer is to hold the game paused; the briefings promise
"muster the military" and "seal the entrance", neither of which
exists. This module is the response half: pure logic over the
observe state dicts, no DFHack/RPC calls, no clock. The daemon
calls :func:`assess_threat` once per snapshot and proposes the
response from :func:`select_response`; the model decides. The
wiring lives in docs/integrations/INTEGRATION.md (the coordinator does it at merge
time).

What the module consumes — the shapes are the observe state's own:

* hostiles from ``state["units"]["hostiles"]`` (units.lua):
  ``id``, ``name``, ``race`` (a raw DF race id such as ``GOBLIN``,
  ``CRUNDLE``, ``DEMON_14`` — see :func:`_pretty_race`), ``pos``
  [x, y, z].
* citizens from ``state["units"]["citizens"]`` (units.lua): ``id``,
  ``name``, ``profession``, ``age``, ``sex`` (0 = female, 1 =
  male), ``pos`` [x, y, z], ``job`` (None, or ``{"type", "id",
  "pos"}``), ``skills`` (``{"skill", "rating", "rating_num"}`` —
  skill is a ``df.job_skill`` name, rating a word such as
  "Competent", rating_num the numeric rating), ``labors``
  (``df.unit_labor`` names), ``wound_count``.
* the tick from ``state["status"]["year_tick"]``.
* an optional ``readiness`` dict, supplied by the caller (it is
  what GET /v1/military will return once MILITARY.md phase 2
  lands): ``squads`` (``[{"id", "name", "size", "equipped",
  "state", "wounded"}]``), ``forge`` (bool), ``sealable`` (bool),
  ``traps`` (int), ``weapons_stocked`` (int), ``armor_stocked``
  (int). Every field is optional. A missing field is "unknown",
  never "zero" or "none": an unwired observation must not make the
  harness claim the fort has no squads, no forge, and no seal.
  One field needs no phase-2 route: ``sealable`` is derivable
  from the buildings collect the daemon already has (a Door
  with ``forbidden`` False is a door the seal can lock) — see
  :func:`readiness_from_state`. Squads, forge, traps, and stocks
  still need the phase-2 observation and stay unknown until then.

What the module does NOT know (named, not papered over):

* Hostile equipment is not in the observe state, so the
  winnable estimate is optimistic on that axis and says so in its
  reason. Enemy archers cannot be detected from the state.
* Squad creation, uniforms, barracks, burrows, alerts, and orders
  have no verified write path in 0.47.05-r8 (MILITARY.md §13:
  all UNVERIFIED). Everything in this module that names one of
  those is a *proposal* — data for the model to decide on — not
  an action the harness can execute today. :func:`set_alert` and
  :func:`station_order` return order data; they do not write it.
  The one exception is the door seal: ``lock_door`` /
  ``unlock_door`` are real actions (act_door_lock.lua /
  act_door_unlock.lua), and the planner issues them when
  :func:`select_response` says ``seal_and_wait`` / the map is
  clear — see :func:`readiness_from_state` and the planner's
  threat block.
* Whether civilians are outside the fort needs the entrance
  position, which is not in the observe state. The assessment
  reports citizens within the near tier of a hostile instead.

Threat kinds come from MILITARY.md §7.1, classified from the
race id plus the count plus the siege flag — never from a game
tag the state does not carry. A race the module does not
recognise is "unknown", not guessed into a kind.

The winnable rule (this track's documented choice, per the
R2-3/R2-4 precedent): a kill is winnable only when the fort's
squads are known, every hostile can be matched by an equipped
soldier (equipped soldiers >= hostile count), and no hostile is
a megabeast, werebeast, vampire, flier, or building destroyer.
Anything else is refused with the numbers named, and the
response falls back to sealing the entrance or holding paused.
Once dwarves are in combat there is no extraction (MILITARY.md
§7 step 6), so the bar is deliberately crude and conservative.
"""

from __future__ import annotations

import re
from typing import Any, Optional

# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------

#: Threat tiers, in tiles (Chebyshev distance hostile -> nearest
#: citizen). These mirror planner.py's THREAT_NEAR_TILES /
#: THREAT_CRITICAL_TILES; the drift-guard test in
#: tests/test_military.py asserts they stay equal.
THREAT_NEAR_TILES = 15
THREAT_CRITICAL_TILES = 5

#: A hostile on a different z-level from the nearest citizen is
#: not an immediate threat (planner._nearest_hostile_distance).
Z_LEVEL_PENALTY = 10

#: A squad holds at most 10 soldiers, leader included (Squad page).
MAX_SQUAD_SIZE = 10

#: Sieges do not start until the fort reaches 80 citizens (Siege
#: page). Wiki claim, UNVERIFIED against this fort — no siege has
#: been observed live yet.
SIEGE_CITIZEN_THRESHOLD = 80

#: Labors carrying the invisible "civilian uniform" that conflicts
#: with all military equipment (Bug 1451). A recruit with one of
#: these must have it cleared before drafting; the harness refuses
#: to draft a dwarf whose labors cannot be cleared. Names are
#: df.unit_labor enum names (tests/fixtures/
#: runtime-enums-0.47.05-r8.json).
CONFLICT_LABORS = frozenset({"MINE", "CUTWOOD", "HUNT"})

#: Default critical labors for the only-specialist rule
#: (MILITARY.md §3.2): never draft the fort's only miner, brewer,
#: or carpenter unless the fort is already under attack.
CRITICAL_LABORS = frozenset({"MINE", "BREWER", "CARPENTER"})

#: df.job_skill names that count as combat skill (fixture
#: job_skills). FIGHTING is not a df.job_skill name; the list is
#: exactly what the runtime enums carry.
COMBAT_SKILLS = frozenset({
    "AXE", "SWORD", "DAGGER", "MACE", "HAMMER", "SPEAR", "PIKE",
    "WHIP", "CROSSBOW", "BOW", "BLOWGUN", "THROW", "WRESTLING",
    "BITE", "GRASP_STRIKE", "STANCE_STRIKE", "DODGING", "SHIELD",
    "ARMOR", "MISC_WEAPON",
})

#: The four alerts (MILITARY.md §6.1). Swapping alerts is the whole
#: management interface once the write path exists.
ALERTS = ("Peacetime", "Invasion", "Caravan Guard", "Lockdown")

#: Snapshot cap (MILITARY.md §15.1): at most 3 squads named.
SNAPSHOT_MAX_SQUADS = 3

#: Races that are megabeasts by name (MILITARY.md §7.1). Matched
#: against the prettified race string, so "DEMON_14" and
#: "FORGOTTEN_BEAST_1" both land here.
MEGABEAST_RACES = frozenset({
    "forgotten beast", "titan", "demon", "dragon", "roc", "hydra",
    "cyclops", "ettin", "giant",
})

#: Races known to fly. Anything else is "flying: unknown", never
#: "grounded" — the observe state carries no flight tag.
FLYING_RACES = frozenset({
    "roc", "dragon", "giant eagle", "giant bat",
})

#: Races that tear apart doors and workshops (MILITARY.md §7.1).
#: Level 2 (any door material) plus level 1 (wooden doors and
#: hatches only) — wiki "Building destroyer", checked against
#: the 0.47.05 raws list 2026-12-13 (seal-hardening). Completed
#: constructions (walls/floors/stairs) are safe from both
#: levels; only buildings are destroyed. This race list is
#: the FALLBACK for states without the caste-raw level:
#: units.lua/units_lite.lua now carry building_destroyer
#: (caste.misc.buildingdestroyer, live-probed 2026-12-13 —
#: 2 for troll/forgotten beast/demon/night creature, 1 for
#: cave crocodile, 0 for goblin), which flags generated
#: destroyers whose race ids name nothing.
BUILDING_DESTROYER_RACES = frozenset({
    # level 2
    "troll", "ogre", "blind cave ogre", "ettin", "cyclops",
    "minotaur", "giant", "hydra", "dragon", "cave dragon",
    "bronze colossus", "sasquatch", "yeti",
    "voracious cave crawler", "amethyst man", "gabbro man",
    "iron man", "magma man", "mud man", "fire man", "titan",
    # level 1 (wooden doors/hatches)
    "cave crocodile", "giant cave spider", "giant olm",
    "giant cave toad",
})

#: df.skill_rating words, in order (Dabbling 0 .. Legendary 15).
#: Used only when a skill record has no numeric rating_num.
RATING_WORDS = {
    "Dabbling": 0, "Novice": 1, "Adequate": 2, "Competent": 3,
    "Skilled": 4, "Proficient": 5, "Talented": 6, "Adept": 7,
    "Expert": 8, "Professional": 9, "Accomplished": 10,
    "Great": 11, "Master": 12, "High Master": 13,
    "Grand Master": 14, "Legendary": 15,
}
_LEGENDARY_RE = re.compile(r"^Legendary\+(\d+)$")


# ----------------------------------------------------------------------
# Validation helpers (malformed input fails loudly)
# ----------------------------------------------------------------------

def _require_dict(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{what} must be a dict, got "
                        f"{type(value).__name__}")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{what} must be a list, got "
                        f"{type(value).__name__}")
    return value


def _pos3(value: Any, what: str) -> tuple[int, int, int]:
    """A [x, y, z] position of three ints (bools rejected)."""
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(isinstance(v, bool) or not isinstance(v, int)
                   for v in value)):
        raise ValueError(f"{what} must be [x, y, z] of three ints, "
                         f"got {value!r}")
    return (value[0], value[1], value[2])


def _nonneg_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{what} must be a non-negative int, "
                         f"got {value!r}")
    return value


def _pretty_race(race: Any) -> str:
    """Turn a raw DF race id into plain words.

    Mirrors attention.prettify_race ("CRUNDLE" -> "crundle",
    "DEMON_14" -> "demon", "BIRD_TURKEY" -> "turkey"); the
    drift-guard test asserts agreement on a sample. The raw id is
    never shown to the model without its plain form.
    """
    if not race or not isinstance(race, str):
        return "unknown creature"
    parts = race.lower().replace("_", " ").split()
    if parts and parts[-1].isdigit():
        parts = parts[:-1]
    if parts and parts[0] == "bird":
        parts = parts[1:]
    return " ".join(parts) or "unknown creature"


def _rating_num(skill: dict[str, Any]) -> int:
    """Numeric rating for a skill record, 0 when unreadable."""
    num = skill.get("rating_num")
    if isinstance(num, int) and not isinstance(num, bool):
        return max(0, num)
    word = skill.get("rating")
    if isinstance(word, str):
        if word in RATING_WORDS:
            return RATING_WORDS[word]
        m = _LEGENDARY_RE.match(word)
        if m:
            return 15 + int(m.group(1))
    return 0


def _chebyshev(a: tuple[int, int, int],
               b: tuple[int, int, int]) -> int:
    """Chebyshev distance, +10 when the z-levels differ (planner)."""
    d = max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))
    if a[2] != b[2]:
        d += Z_LEVEL_PENALTY
    return d


# ----------------------------------------------------------------------
# (1) Threat assessment
# ----------------------------------------------------------------------

def classify_hostile(hostile: dict[str, Any], *,
                     siege_reported: bool = False,
                     force_count: int = 1) -> dict[str, Any]:
    """Classify one hostile from its race id, the force size, and
    whether a siege was reported.

    Returns ``{"race", "kind", "flags"}`` where kind is one of
    "siege", "ambush", "thief", "wild_animal", "megabeast",
    "werebeast", "vampire", "unknown". The kind is a best-effort
    label from the race name plus the count plus the siege flag;
    a race the module does not recognise is "unknown", never
    guessed into a kind. Flags name what the response must
    respect: "building_destroyer", "flying".
    """
    _require_dict(hostile, "hostile")
    race = _pretty_race(hostile.get("race"))
    flags: list[str] = []
    # Caste-raw destroyer level from the observe state
    # (seal-limits): the general signal — it flags forgotten
    # beasts, demons and night creatures (werebeasts) whose
    # generated race ids the name list cannot. A malformed
    # level (bool/str/negative) is ignored, never guessed;
    # the race list remains the fallback for older states.
    level = hostile.get("building_destroyer")
    if (isinstance(level, int) and not isinstance(level, bool)
            and level >= 1) or race in BUILDING_DESTROYER_RACES:
        flags.append("building_destroyer")
    if race in FLYING_RACES:
        flags.append("flying")

    if race.startswith("were"):
        kind = "werebeast"
    elif race == "vampire":
        kind = "vampire"
    elif race in MEGABEAST_RACES or "beast" in race or "titan" in race:
        kind = "megabeast"
    elif siege_reported and force_count >= 10:
        # The SIEGE tag is the game's own word for a siege.
        kind = "siege"
    elif race in ("goblin", "kobold"):
        if force_count >= 10:
            kind = "siege"
        elif race == "kobold" and force_count == 1:
            kind = "thief"
        else:
            kind = "ambush"
    elif race in ("human", "elf"):
        kind = "siege" if force_count >= 10 else "ambush"
    else:
        kind = "unknown"
    return {"race": race, "kind": kind, "flags": flags}


def assess_threat(state: dict[str, Any], *,
                  siege_reported: bool = False,
                  readiness: Optional[dict[str, Any]] = None
                  ) -> dict[str, Any]:
    """Assess the threat in an observe state.

    ``state`` is the daemon's observe state (``units`` and
    ``status`` sections). ``siege_reported`` is True when an
    invasion event with the SIEGE tag fired; False means "not
    reported", not "no siege". ``readiness`` is the optional
    fort-readiness dict (see the module docstring); when it is
    None every readiness field is "unknown", never zero.

    Returns an assessment dict: hostile count, each hostile with
    kind/flags/distance to the nearest citizen (nearest first),
    the nearest distance, the tier ("none" | "far" | "near" |
    "critical"), how many citizens are inside the near tier of a
    hostile, the readiness block, and a one-line plain-words
    summary.
    """
    _require_dict(state, "state")
    if not isinstance(siege_reported, bool):
        raise TypeError("siege_reported must be a bool, got "
                        f"{type(siege_reported).__name__}")
    if readiness is not None:
        _require_dict(readiness, "readiness")

    units = state.get("units")
    if units is None:
        units = {}
    elif not isinstance(units, dict):
        raise TypeError("state['units'] must be a dict, got "
                        f"{type(units).__name__}")
    hostiles_raw = _require_list(units.get("hostiles") or [],
                                 "state['units']['hostiles']")
    citizens_raw = _require_list(units.get("citizens") or [],
                                 "state['units']['citizens']")

    citizens: list[dict[str, Any]] = []
    for c in citizens_raw:
        _require_dict(c, "citizen")
        pos = c.get("pos")
        citizens.append({"id": c.get("id"),
                         "pos": _pos3(pos, "citizen pos")
                         if pos is not None else None})

    hostiles: list[dict[str, Any]] = []
    for h in hostiles_raw:
        _require_dict(h, "hostile")
        pos = _pos3(h.get("pos"), "hostile pos")
        dist: Optional[int] = None
        for c in citizens:
            if c["pos"] is None:
                continue
            d = _chebyshev(pos, c["pos"])
            dist = d if dist is None else min(dist, d)
        hostiles.append({"id": h.get("id"),
                         "race": _pretty_race(h.get("race")),
                         "pos": list(pos),
                         "distance": dist,
                         # Caste-raw destroyer level (units.lua);
                         # classify_hostile validates it.
                         "building_destroyer":
                             h.get("building_destroyer")})
    hostiles.sort(key=lambda h: (h["distance"] is None,
                                 h["distance"] if h["distance"]
                                 is not None else 0))

    force_count = len(hostiles)
    for h in hostiles:
        cls = classify_hostile(
            {"race": h["race"],
             "building_destroyer": h.get("building_destroyer")},
            siege_reported=siege_reported,
            force_count=force_count)
        h["kind"] = cls["kind"]
        h["flags"] = cls["flags"]

    nearest = hostiles[0]["distance"] if hostiles else None
    if not hostiles or nearest is None:
        tier = "none"
    elif nearest <= THREAT_CRITICAL_TILES:
        tier = "critical"
    elif nearest <= THREAT_NEAR_TILES:
        tier = "near"
    else:
        tier = "far"

    in_danger = 0
    for c in citizens:
        if c["pos"] is None:
            continue
        for h in hostiles:
            if h["distance"] is not None and \
                    _chebyshev(tuple(h["pos"]), c["pos"]) \
                    <= THREAT_NEAR_TILES:
                in_danger += 1
                break

    readiness_block = _readiness_block(readiness)

    if not hostiles:
        summary = "No hostiles on the map."
    else:
        kinds = ", ".join(f"{h['race']} ({h['kind']})"
                          for h in hostiles[:3])
        if force_count > 3:
            kinds += f", and {force_count - 3} more"
        dist_txt = (f"nearest {nearest} tiles from a citizen"
                    if nearest is not None
                    else "distance unknown (no citizen positions)")
        summary = (f"{force_count} hostile(s): {kinds}; {dist_txt}; "
                   f"tier {tier}; {in_danger} citizen(s) inside "
                   f"{THREAT_NEAR_TILES} tiles of a hostile.")
    return {
        "tick": (state.get("status") or {}).get("year_tick"),
        "hostile_count": force_count,
        "hostiles": hostiles,
        "nearest_distance": nearest,
        "tier": tier,
        "siege_reported": siege_reported,
        "citizens_in_danger": in_danger,
        "citizen_count": len(citizens),
        "readiness": readiness_block,
        "summary": summary,
    }


def _readiness_block(readiness: Optional[dict[str, Any]]
                     ) -> dict[str, Any]:
    """Normalise the readiness input; unknown stays unknown."""
    block: dict[str, Any] = {"known": readiness is not None}
    if readiness is None:
        block["reason"] = (
            "military observation not wired yet (MILITARY.md phase "
            "2): squad, equipment, and seal state unknown, not zero")
        block["squads"] = None
        block["forge"] = None
        block["sealable"] = None
        block["traps"] = None
        block["weapons_stocked"] = None
        block["armor_stocked"] = None
        return block
    squads = readiness.get("squads")
    if squads is None:
        block["squads"] = None
    else:
        squads = _require_list(squads, "readiness['squads']")
        norm = []
        for s in squads:
            _require_dict(s, "squad")
            norm.append({
                "id": s.get("id"),
                "name": s.get("name") or "unnamed squad",
                "size": _nonneg_int(s.get("size", 0), "squad size"),
                "equipped": (None if s.get("equipped") is None else
                             _nonneg_int(s.get("equipped"),
                                         "squad equipped")),
                "state": s.get("state") or "unknown",
                "wounded": _nonneg_int(s.get("wounded", 0),
                                       "squad wounded"),
            })
        block["squads"] = norm
    for key in ("forge", "sealable"):
        value = readiness.get(key)
        if value is not None and not isinstance(value, bool):
            raise TypeError(f"readiness['{key}'] must be a bool or "
                            f"None, got {type(value).__name__}")
        block[key] = value
    for key in ("traps", "weapons_stocked", "armor_stocked"):
        value = readiness.get(key)
        block[key] = (None if value is None else
                      _nonneg_int(value, f"readiness['{key}']"))
    return block


def doors_in_state(state: dict[str, Any]
                   ) -> Optional[list[dict[str, Any]]]:
    """Well-formed Door entries from the observe buildings list.

    Returns one ``{"id", "pos", "forbidden"}`` row per Door
    (``pos`` is the building ``center``, or None when it is
    unreadable; ``forbidden`` is the buildings.lua lock bit, or
    None when the collect did not carry it). A malformed entry
    is skipped, never guessed — a Door without an int id cannot
    be locked by id. Returns None when the buildings section
    itself is missing or unreadable: no doors known, never zero
    doors. Hatches are not doors here: ``lock_door`` refuses
    anything that is not a Door, so a Hatch must never reach
    the seal.
    """
    _require_dict(state, "state")
    buildings = state.get("buildings")
    if buildings is None:
        return None
    if not isinstance(buildings, dict):
        return None
    lst = buildings.get("list")
    if not isinstance(lst, list):
        return None
    doors: list[dict[str, Any]] = []
    for b in lst:
        if not isinstance(b, dict):
            continue
        if b.get("type") != "Door":
            continue
        bid = b.get("id")
        if (isinstance(bid, bool) or not isinstance(bid, int)
                or bid < 0):
            continue
        center = b.get("center")
        pos = (list(center) if isinstance(center, (list, tuple))
               and len(center) == 3
               and all(isinstance(v, int)
                       and not isinstance(v, bool) for v in center)
               else None)
        forbidden = b.get("forbidden")
        if forbidden is not None and not isinstance(forbidden, bool):
            forbidden = None
        captured = b.get("captured")
        if captured is not None and not isinstance(captured, bool):
            captured = None
        doors.append({"id": bid, "pos": pos,
                      "forbidden": forbidden,
                      "captured": captured})
    return doors


def unlocked_doors(state: dict[str, Any]
                   ) -> list[dict[str, Any]]:
    """Doors the seal can lock: Door entries whose ``forbidden``
    bit reads False. A door whose lock state is unreadable
    (``forbidden`` None) is not plannable — the lock's
    postcondition needs the bit to verify, and an unreadable
    door must never read as unlocked. An unreadable buildings
    section reads as no plannable doors, never a raise: the
    planner degrades to the logged seal proposal.
    """
    doors = doors_in_state(state)
    if doors is None:
        return []
    return [d for d in doors if d["forbidden"] is False
            and d.get("captured") is not True]


def locked_doors(state: dict[str, Any]
                 ) -> list[dict[str, Any]]:
    """Doors that read locked: Door entries whose ``forbidden``
    bit reads True. The stand-down path unlocks only doors in
    this set (and only ones the seal locked), so a door the
    model locked for its own reasons is never silently
    re-opened by the threat response.
    """
    doors = doors_in_state(state)
    if doors is None:
        return []
    return [d for d in doors if d["forbidden"] is True]


def readiness_from_state(state: dict[str, Any]
                         ) -> dict[str, Any]:
    """Derive the seal half of readiness from an observe state.

    The buildings collect already carries every Door and its
    ``forbidden`` bit, so ``sealable`` needs no phase-2 route:
    True when at least one door reads unlocked, False when
    there is no door to lock or every readable bit reads
    locked, None when the buildings section is unreadable or
    no lock bit reads (unknown, never "no doors"). Squads,
    forge, traps, and stocks still need the phase-2
    observation and stay None. The daemon derives this once
    per tick and hands it to the planner; the snapshot section
    derives the same value, so the two agree on whether a seal
    is possible.
    """
    doors = doors_in_state(state)
    if doors is None:
        sealable = None
    elif not doors:
        # No doors at all: nothing to lock — a fact, not a
        # guess, so False, not unknown.
        sealable = False
    elif any(d["forbidden"] is False for d in doors):
        sealable = True
    elif any(d["forbidden"] is True for d in doors):
        sealable = False
    else:
        # Doors exist but no lock bit reads: unknown, never
        # "no doors" and never "no seal" — the seal path needs
        # the bit to verify, so unreadable is not lockable.
        sealable = None
    return {"squads": None, "forge": None, "sealable": sealable,
            "traps": None, "weapons_stocked": None,
            "armor_stocked": None}


# ----------------------------------------------------------------------
# (2) Response selection
# ----------------------------------------------------------------------

def _winnable(assessment: dict[str, Any]) -> tuple[bool, str]:
    """Whether a kill order is winnable, and the one-line why.

    The rule (documented choice): squads known, equipped soldiers
    >= hostile count, and no hostile a megabeast, werebeast,
    vampire, flier, or building destroyer. Hostile equipment is
    not in the observe state, so the estimate is optimistic on
    that axis and the reason says so.
    """
    readiness = assessment["readiness"]
    hostiles = assessment["hostiles"]
    if not readiness["known"] or readiness["squads"] is None:
        return False, ("squad state unknown (military observation "
                       "not wired yet)")
    squads = readiness["squads"]
    if not squads:
        return False, "no squads exist"
    equipped = 0
    for s in squads:
        if s["equipped"] is None:
            return False, (f"squad {s['name']!r} equipment state "
                           "unknown")
        equipped += s["equipped"]
    if equipped < len(hostiles):
        return False, (f"{equipped} equipped soldier(s) against "
                       f"{len(hostiles)} hostile(s)")
    for h in hostiles:
        reasons: list[str] = []
        if h["kind"] in ("megabeast", "werebeast", "vampire"):
            reasons.append(f"{h['race']} ({h['kind']}) is not a "
                           "fight a squad wins by drafting more "
                           "soldiers")
        if "flying" in h["flags"]:
            reasons.append(f"{h['race']} flies; melee cannot reach "
                           "it")
        if "building_destroyer" in h["flags"]:
            reasons.append(f"{h['race']} tears apart doors and "
                           "workshops; it must be fought behind "
                           "constructions, not in the open")
        if reasons:
            return False, "; ".join(reasons)
    return True, (f"{equipped} equipped soldier(s) against "
                  f"{len(hostiles)} hostile(s); hostile equipment "
                  "unknown from the observe state")


def select_response(assessment: dict[str, Any], *,
                    current_alert: Optional[str] = None
                    ) -> dict[str, Any]:
    """Propose the response to an assessment.

    Returns a proposal, never an executed action: ``response`` is
    one of "none" | "watch" | "hold_paused" | "seal_and_wait" |
    "muster_at_choke" | "stand_down"; ``reason`` names the numbers
    on both sides; ``steps`` walk the MILITARY.md §7 stages with
    per-step status ("done" | "propose" | "blocked" |
    "unavailable"); ``commits_to_fight`` is True only when the
    proposal stations the squad or issues a kill — the model must
    approve those, they are never auto-executed; ``refusals``
    names every action refused and why; ``alert`` is the proposed
    alert swap (or None). A kill order is proposed only when
    :func:`_winnable` says so.
    """
    _require_dict(assessment, "assessment")
    if current_alert is not None and current_alert not in ALERTS:
        raise ValueError(f"current_alert must be one of {ALERTS}, "
                         f"got {current_alert!r}")
    tier = assessment["tier"]
    hostiles = assessment["hostiles"]
    readiness = assessment["readiness"]
    refusals: list[dict[str, str]] = []
    steps: list[dict[str, str]] = [
        {"stage": "detect", "status": "done",
         "detail": assessment["summary"]},
        {"stage": "assess", "status": "done",
         "detail": assessment["summary"]},
    ]

    if not hostiles:
        if current_alert in ("Invasion", "Lockdown"):
            response, reason = "stand_down", (
                "No hostiles remain; lift the alert and return "
                "squads to their peacetime routine.")
            steps.append({"stage": "stand_down", "status": "propose",
                          "detail": "Cancel the alert and lift the "
                                    "burrow; do not chase retreating "
                                    "attackers off the map."})
            alert = "Peacetime"
        else:
            response, reason = "none", "No hostiles on the map."
            alert = None
        steps.append({"stage": "treat", "status": "unavailable",
                      "detail": "Hospital not built yet; wounded "
                                "dwarves are listed, not treated "
                                "(MILITARY.md §7 step 8)."})
        steps.append({"stage": "clear_up", "status": "unavailable",
                      "detail": "Nothing to clear: no hostiles."})
        return {"response": response, "reason": reason,
                "steps": steps, "commits_to_fight": False,
                "refusals": refusals, "alert": alert,
                "assessment": assessment["summary"]}

    win, win_why = _winnable(assessment)
    sealable = readiness["sealable"]

    if tier == "critical":
        if win:
            response = "muster_at_choke"
            reason = (f"Muster at the choke point: {win_why}. "
                      f"{len(hostiles)} hostile(s), nearest "
                      f"{assessment['nearest_distance']} tiles.")
            alert = "Invasion"
            steps.append({"stage": "alert", "status": "propose",
                          "detail": "Set the Invasion alert; "
                                    "civilians to the shelter burrow "
                                    "if one exists."})
            steps.append({"stage": "seal_or_muster",
                          "status": "propose",
                          "detail": "Muster at the choke point "
                                    "behind the traps, not at the map "
                                    "edge."})
            steps.append({"stage": "position", "status": "propose",
                          "detail": "Station the squad at the "
                                    "entrance choke point; "
                                    "marksdwarves behind "
                                    "fortifications."})
            steps.append({"stage": "fight", "status": "propose",
                          "detail": f"Kill order is winnable: "
                                    f"{win_why}."})
        elif sealable:
            response = "seal_and_wait"
            reason = (f"Seal the entrance and wait: kill refused "
                      f"({win_why}); the entrance can be sealed.")
            alert = "Lockdown"
            refusals.append({"action": "kill_order",
                             "reason": win_why})
            steps.append({"stage": "alert", "status": "propose",
                          "detail": "Set the Lockdown alert; "
                                    "civilians to the shelter burrow."})
            steps.append({"stage": "seal_or_muster",
                          "status": "propose",
                          "detail": "Raise the drawbridge / lock the "
                                    "doors and wait the siege out "
                                    "behind cover."})
            steps.append({"stage": "fight", "status": "blocked",
                          "detail": f"Kill order refused: {win_why}."})
        else:
            response = "hold_paused"
            reason = (f"Hold the fort: kill refused ({win_why}); "
                      f"sealing is "
                      f"{'unknown' if sealable is None else 'not possible'} "
                      f"— keep the game paused, do not send anyone out.")
            alert = None
            refusals.append({"action": "kill_order",
                             "reason": win_why})
            refusals.append({"action": "seal_entrance",
                             "reason": ("entrance seal state unknown "
                                        "(no lever/drawbridge read) "
                                        if sealable is None else
                                        "no drawbridge or lockable "
                                        "door on the entrance")})
            steps.append({"stage": "alert", "status": "unavailable",
                          "detail": "No alert to set: the only "
                                    "response that exists today is "
                                    "hold paused."})
            steps.append({"stage": "seal_or_muster",
                          "status": "blocked",
                          "detail": "No squad can win and no seal "
                                    "exists; hold paused."})
            steps.append({"stage": "fight", "status": "blocked",
                          "detail": f"Kill order refused: {win_why}."})
    elif tier == "near":
        kinds = {h["kind"] for h in hostiles}
        if win and kinds & {"siege", "ambush"}:
            response = "muster_at_choke"
            reason = (f"Muster at the choke point: {win_why}. "
                      f"{len(hostiles)} hostile(s), nearest "
                      f"{assessment['nearest_distance']} tiles.")
            alert = "Invasion"
            steps.append({"stage": "alert", "status": "propose",
                          "detail": "Set the Invasion alert; "
                                    "civilians to the shelter burrow "
                                    "if one exists."})
            steps.append({"stage": "seal_or_muster",
                          "status": "propose",
                          "detail": "Muster at the choke point "
                                    "behind the traps."})
            steps.append({"stage": "position", "status": "propose",
                          "detail": "Station the squad at the "
                                    "entrance choke point."})
            steps.append({"stage": "fight", "status": "propose",
                          "detail": f"Kill order is winnable: "
                                    f"{win_why}."})
        else:
            response = "watch"
            reason = (f"Watch the hostile: {len(hostiles)} hostile(s), "
                      f"nearest {assessment['nearest_distance']} "
                      f"tiles; kill refused ({win_why}).")
            alert = None
            refusals.append({"action": "kill_order",
                             "reason": win_why})
            steps.append({"stage": "seal_or_muster",
                          "status": "propose",
                          "detail": "No muster yet: watch, and seal "
                                    "or muster when it closes in."})
            steps.append({"stage": "fight", "status": "blocked",
                          "detail": f"Kill order refused: {win_why}."})
    else:  # tier "far"
        response = "none"
        reason = (f"Hostile {assessment['nearest_distance']} tiles "
                  "out, beyond the near tier: no action.")
        alert = None
        steps.append({"stage": "seal_or_muster",
                      "status": "unavailable",
                      "detail": "Threat is beyond the near tier."})

    commits = response == "muster_at_choke"
    steps.append({"stage": "treat", "status": "unavailable",
                  "detail": "Hospital not built yet; wounded "
                            "dwarves are listed, not treated "
                            "(MILITARY.md §7 step 8)."})
    steps.append({"stage": "clear_up", "status": "unavailable",
                  "detail": "After the threat clears: corpses to "
                            "refuse, loot collected, traps checked, "
                            "entrance re-opened only after a sweep."})
    return {"response": response, "reason": reason, "steps": steps,
            "commits_to_fight": commits, "refusals": refusals,
            "alert": alert,
            "assessment": assessment["summary"]}


# ----------------------------------------------------------------------
# (3) Squad management
# ----------------------------------------------------------------------

def rank_recruits(citizens: list[dict[str, Any]], *,
                  critical_labors: Any = None,
                  under_attack: bool = False,
                  spouses: Optional[set[Any]] = None
                  ) -> list[dict[str, Any]]:
    """Rank citizens as squad recruits, best first.

    MILITARY.md §3.2, in order: never draft the fort's only
    specialist (the only holder of a critical labor) unless the
    fort is already under attack; prefer dwarves with combat skill
    or with no civilian skill to lose; a recruit with a mining,
    woodcutting, or hunting labor must have it cleared first
    (Bug 1451) and is ranked down, not blocked. A married female
    dwarf is flagged "prefer ranged squad" (``spouses`` is the set
    of citizen ids with a spouse, from the relations data; when it
    is None the note is skipped, never assumed).

    Returns one entry per citizen: ``id``, ``name``, ``score``,
    ``reasons``, ``blocked``, ``block_reason`` (or None),
    ``labor_action`` ("clear MINE/CUTWOOD/HUNT first" or None),
    ``prefer_ranged`` (bool).
    """
    _require_list(citizens, "citizens")
    if critical_labors is None:
        critical_labors = CRITICAL_LABORS
    else:
        critical_labors = frozenset(critical_labors)
    if not isinstance(under_attack, bool):
        raise TypeError("under_attack must be a bool, got "
                        f"{type(under_attack).__name__}")
    if spouses is not None and not isinstance(spouses, (set, frozenset)):
        raise TypeError("spouses must be a set of citizen ids or "
                        f"None, got {type(spouses).__name__}")

    parsed: list[dict[str, Any]] = []
    for c in citizens:
        _require_dict(c, "citizen")
        skills = _require_list(c.get("skills") or [], "skills")
        labors = _require_list(c.get("labors") or [], "labors")
        combat = 0
        combat_names: list[str] = []
        civilian_best = 0
        for s in skills:
            _require_dict(s, "skill")
            name = s.get("skill")
            if not isinstance(name, str):
                raise ValueError(f"skill name must be a str, got "
                                 f"{name!r}")
            rating = _rating_num(s)
            if name in COMBAT_SKILLS:
                combat += rating
                combat_names.append(f"{name} {s.get('rating') or rating}")
            else:
                civilian_best = max(civilian_best, rating)
        parsed.append({"id": c.get("id"), "name": c.get("name"),
                       "sex": c.get("sex"), "labors": list(labors),
                       "combat": combat, "combat_names": combat_names,
                       "civilian_best": civilian_best})

    labor_holders: dict[str, int] = {}
    for p in parsed:
        for labor in p["labors"]:
            labor_holders[labor] = labor_holders.get(labor, 0) + 1

    ranked: list[dict[str, Any]] = []
    for p in parsed:
        reasons: list[str] = []
        blocked = False
        block_reason = None
        if not under_attack:
            only = [lab for lab in critical_labors
                    if lab in p["labors"]
                    and labor_holders.get(lab, 0) == 1]
            if only:
                blocked = True
                block_reason = (f"only dwarf with "
                                f"{'/'.join(sorted(only))}; drafting "
                                "them stops the fort's work")
        conflicts = sorted(set(p["labors"]) & CONFLICT_LABORS)
        labor_action = (f"clear {'/'.join(conflicts)} labors first "
                        "(Bug 1451: civilian uniform conflicts with "
                        "military equipment)") if conflicts else None
        score = p["combat"]
        if p["combat_names"]:
            reasons.append("combat skill: "
                           + ", ".join(p["combat_names"]))
        if p["civilian_best"] < 3:
            score += 2
            reasons.append("no civilian skill to lose")
        if conflicts:
            score -= 2
            reasons.append(labor_action or "")
        prefer_ranged = bool(
            spouses is not None and p["id"] in spouses
            and p["sex"] == 0)
        if prefer_ranged:
            reasons.append("married female: prefer a ranged squad "
                           "behind fortifications")
        ranked.append({"id": p["id"], "name": p["name"],
                       "score": score, "reasons": reasons,
                       "blocked": blocked,
                       "block_reason": block_reason,
                       "labor_action": labor_action,
                       "prefer_ranged": prefer_ranged})
    ranked.sort(key=lambda r: (r["blocked"], -r["score"]))
    return ranked


def size_squad(citizen_count: int, *, forge: bool = False,
               equipment_ready: bool = False) -> dict[str, Any]:
    """How big a squad the fort can field (MILITARY.md §3.4).

    Under 10 citizens: at most one squad of 5, and only after the
    fort has a forge and at least starter equipment. 10-20: one
    full squad of 10 (or two squads of 5). 20+: multiple squads,
    one always on training rotation. Returns ``max_squads``,
    ``max_size``, ``blocker`` (or None), and a ``note``.
    """
    _nonneg_int(citizen_count, "citizen_count")
    if not isinstance(forge, bool) or not isinstance(equipment_ready,
                                                     bool):
        raise TypeError("forge and equipment_ready must be bools")
    if citizen_count < 10:
        missing = []
        if not forge:
            missing.append("no forge yet")
        if not equipment_ready:
            missing.append("no starter equipment yet")
        return {"max_squads": 1, "max_size": 5,
                "blocker": ("; ".join(missing) if missing else None),
                "note": ("a 5-dwarf squad strips the workforce; "
                         "defense is traps, walls, and sealing the "
                         "entrance until the squad is armed")}
    if citizen_count < 20:
        return {"max_squads": 1, "max_size": MAX_SQUAD_SIZE,
                "blocker": None,
                "note": ("or two squads of 5 (one melee, one ranged) "
                         "once the second has equipment")}
    return {"max_squads": SNAPSHOT_MAX_SQUADS,
            "max_size": MAX_SQUAD_SIZE,
            "blocker": None,
            "note": ("multiple squads, with one squad always on "
                     "training rotation and one on patrol or station")}


#: The two uniform tiers (MILITARY.md §5.1). ``item`` is the plain
#: name the caller counts; ``per_dwarf`` is how many of it each
#: soldier needs; ``source`` is where it comes from.
STARTER_UNIFORM = [
    {"item": "weapon", "per_dwarf": 1,
     "source": "forge, or craftsdwarf's workshop (obsidian sword)"},
    {"item": "shield", "per_dwarf": 1,
     "source": "craftsdwarf's workshop (wood/leather)"},
    {"item": "helm", "per_dwarf": 1,
     "source": "craftsdwarf's workshop (bone)"},
    {"item": "mail shirt", "per_dwarf": 1,
     "source": "forge (metal, as soon as one exists)"},
    {"item": "leggings", "per_dwarf": 1,
     "source": "craftsdwarf's workshop (bone)"},
    {"item": "gauntlets", "per_dwarf": 1,
     "source": "craftsdwarf's workshop (bone)"},
    {"item": "armor", "per_dwarf": 1,
     "source": "leather works (leather) or forge"},
    {"item": "boots", "per_dwarf": 1,
     "source": "leather works (leather high boots)"},
]

BASIC_UNIFORM = [
    {"item": "weapon", "per_dwarf": 1, "source": "forge (metal)"},
    {"item": "shield", "per_dwarf": 1, "source": "forge (metal)"},
    {"item": "helm", "per_dwarf": 1, "source": "forge (metal)"},
    {"item": "mail shirt", "per_dwarf": 1, "source": "forge (metal)"},
    {"item": "breastplate", "per_dwarf": 1,
     "source": "forge (metal)"},
    {"item": "greaves", "per_dwarf": 1, "source": "forge (metal)"},
    {"item": "gauntlets", "per_dwarf": 1,
     "source": "forge (metal)"},
    {"item": "high boots", "per_dwarf": 1,
     "source": "forge (metal)"},
]


def check_uniform(uniform: list[dict[str, Any]],
                  counts: dict[str, Any],
                  squad_size: int) -> dict[str, Any]:
    """Have/need check for a uniform spec (MILITARY.md §5.5).

    ``uniform`` is a list of ``{"item", "per_dwarf", "source"}``;
    ``counts`` maps item names to stock counts (a missing key is
    "unknown", never zero); ``squad_size`` is the number of
    soldiers to equip. Fails fast naming both numbers when the
    fort is short: "have 2, need 5". Returns per-item rows,
    ``ready`` (True only when every item is known and covered),
    and a one-line ``summary``.
    """
    _require_list(uniform, "uniform")
    _require_dict(counts, "counts")
    _nonneg_int(squad_size, "squad_size")
    rows: list[dict[str, Any]] = []
    for entry in uniform:
        _require_dict(entry, "uniform entry")
        item = entry.get("item")
        per = entry.get("per_dwarf")
        if not isinstance(item, str) or not item:
            raise ValueError(f"uniform item must be a non-empty str, "
                             f"got {item!r}")
        if (isinstance(per, bool) or not isinstance(per, int)
                or per < 1):
            raise ValueError(f"per_dwarf for {item!r} must be an int "
                             f">= 1, got {per!r}")
        need = per * squad_size
        have = counts.get(item)
        if have is None:
            rows.append({"item": item, "have": None, "need": need,
                         "source": entry.get("source") or "unknown",
                         "ok": None, "shortfall": None})
        else:
            have = _nonneg_int(have, f"count for {item!r}")
            rows.append({"item": item, "have": have, "need": need,
                         "source": entry.get("source") or "unknown",
                         "ok": have >= need,
                         "shortfall": max(0, need - have)})
    ready = all(r["ok"] is True for r in rows)
    shorts = [f"{r['item']} (have {r['have']}, need {r['need']})"
              for r in rows if r["ok"] is False]
    unknowns = [r["item"] for r in rows if r["ok"] is None]
    if ready:
        summary = (f"Uniform ready for {squad_size} dwarf(s): "
                   f"{len(rows)} item(s) covered.")
    else:
        parts = []
        if shorts:
            parts.append("short: " + "; ".join(shorts))
        if unknowns:
            parts.append("unknown stock: " + ", ".join(unknowns))
        summary = ("Uniform not ready for "
                   f"{squad_size} dwarf(s): " + "; ".join(parts) + ".")
    return {"items": rows, "ready": ready, "summary": summary}


def set_alert(squads: list[dict[str, Any]], alert: str
              ) -> dict[str, Any]:
    """Propose swapping every squad to ``alert``.

    A proposal only: the alert write path is MILITARY.md phase 8
    (no DFHack API creates an alert), so this returns the change
    list for the model to approve, never a game write. ``squads``
    is a list of ``{"id", "name", "alert"}`` (current alert may be
    None when unknown). Returns ``{"alert", "changes", "unchanged"}``.
    """
    _require_list(squads, "squads")
    if alert not in ALERTS:
        raise ValueError(f"alert must be one of {ALERTS}, got "
                         f"{alert!r}")
    changes: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    for s in squads:
        _require_dict(s, "squad")
        current = s.get("alert")
        row = {"squad_id": s.get("id"),
               "name": s.get("name") or "unnamed squad",
               "from": current, "to": alert}
        if current == alert:
            unchanged.append(row)
        else:
            changes.append(row)
    return {"alert": alert, "changes": changes,
            "unchanged": unchanged}


def station_order(squad_id: Any, pos: Optional[Any] = None, *,
                  kind: str = "station",
                  route: Optional[list[Any]] = None
                  ) -> dict[str, Any]:
    """Build a station/patrol/defend-burrow order (proposal only).

    The order write path is unverified (MILITARY.md §13: no
    precedent for inserting an order into ``squad.orders``), so
    this returns order data for the model to approve. ``kind`` is
    "station" (one point), "patrol" (a route of >= 2 points), or
    "defend_burrow" (one point, inside a burrow). A patrol needs
    ``route``; the others need ``pos``.
    """
    if kind not in ("station", "patrol", "defend_burrow"):
        raise ValueError("kind must be 'station', 'patrol', or "
                         f"'defend_burrow', got {kind!r}")
    if kind == "patrol":
        if route is None:
            raise ValueError("a patrol order needs a route of >= 2 "
                             "points")
        route = _require_list(route, "route")
        if len(route) < 2:
            raise ValueError("a patrol route needs >= 2 points, got "
                             f"{len(route)}")
        points = [_pos3(p, "patrol point") for p in route]
        return {"squad_id": squad_id, "kind": kind,
                "pos": list(points[0]),
                "route": [list(p) for p in points],
                "note": "proposal only; the order write path is "
                        "unverified (MILITARY.md phase 5/9)"}
    if pos is None:
        raise ValueError(f"a {kind} order needs a pos")
    point = _pos3(pos, "pos")
    return {"squad_id": squad_id, "kind": kind,
            "pos": list(point), "route": None,
            "note": "proposal only; the order write path is "
                    "unverified (MILITARY.md phase 5/9)"}


# ----------------------------------------------------------------------
# Snapshot lines and the honest briefing (MILITARY.md §15)
# ----------------------------------------------------------------------

def military_snapshot_lines(state: dict[str, Any], *,
                            readiness: Optional[dict[str, Any]] = None
                            ) -> list[str]:
    """The Military snapshot section (MILITARY.md §15.1).

    An index, not a dump: line 1 readiness, line 2 threat, line 3
    only when something is wrong. Capped at 3 squads, 1 threat
    clause, 1 exception line. Costs about 36 tokens at 7 dwarves
    by the accountant's rates; it does not grow with population,
    hostile count, or stockpile size.
    """
    assessment = assess_threat(state, readiness=readiness)
    r = assessment["readiness"]
    lines: list[str] = []
    if not r["known"]:
        lines.append("Military: state unknown (observation not wired "
                     "yet).")
    else:
        squads = r["squads"]
        if squads is None:
            squad_txt = "Squad state unknown."
        elif not squads:
            squad_txt = "No squads."
        else:
            named = ", ".join(
                f"{s['name']}, {s['size']} dwarves, {s['state']}"
                for s in squads[:SNAPSHOT_MAX_SQUADS])
            extra = (f", and {len(squads) - SNAPSHOT_MAX_SQUADS} more"
                     if len(squads) > SNAPSHOT_MAX_SQUADS else "")
            squad_txt = f"{len(squads)} squad(s): {named}{extra}."
        equip: list[str] = []
        if r["weapons_stocked"] is not None:
            equip.append(f"{r['weapons_stocked']} weapons stockpiled")
        if r["armor_stocked"] is not None:
            equip.append(f"{r['armor_stocked']} armor stockpiled")
        if r["forge"] is True:
            equip.append("forge built")
        elif r["forge"] is False:
            equip.append("no forge")
        # Unknown stocks are never claimed absent: with no known
        # equipment field the line ends at the squad text. The
        # old else-clause read "No armor, no weapons stockpiled"
        # whenever every field was unknown — exactly the
        # unknown-as-zero the readiness block exists to forbid —
        # and the seal-only readiness the daemon now derives
        # (squads/forge/stocks all None) would have printed it
        # on every tick.
        # The seal is the one response that exists, so the
        # readiness line names it when it is known: how many
        # doors the seal can lock, or that there is no door to
        # lock. Unknown (no buildings section) says nothing.
        seal_txt = ""
        if r.get("sealable") is True:
            n = len(unlocked_doors(state))
            if n:
                seal_txt = (f" {n} door"
                            f"{'s' if n != 1 else ''} unlocked "
                            f"(seal possible).")
            else:
                seal_txt = " Seal possible."
        elif r.get("sealable") is False:
            seal_txt = " No door to lock (no seal possible)."
        lines.append("Military: " + squad_txt
                     + (" " + "; ".join(equip) + "." if equip else
                        "") + seal_txt)
    if not assessment["hostiles"]:
        lines.append("Threat: none in range. Last hostile: none.")
    else:
        nearest = assessment["hostiles"][0]
        lines.append(f"Threat: {assessment['hostile_count']} "
                     f"{nearest['race']} ({nearest['kind']}), nearest "
                     f"{assessment['nearest_distance']} tiles.")
    if r["known"] and r["squads"]:
        wounded = [(s["name"], s["wounded"]) for s in r["squads"]
                   if s["wounded"] > 0]
        if wounded:
            lines.append("Wounded: " + ", ".join(
                f"{name} ({n})" for name, n in wounded) + ".")
    return lines


def honest_threat_briefing(assessment: dict[str, Any]
                           ) -> dict[str, str]:
    """The honest threat briefing (MILITARY.md phase 1).

    The briefings in briefings.py promise "muster the military"
    and "seal the entrance" — neither exists. This is the
    replacement text, in the briefings.py shape, naming only what
    the harness can actually do today: hold paused, watch, log.
    The coordinator wires it into briefings.py at merge time.
    """
    _require_dict(assessment, "assessment")
    tier = assessment["tier"]
    hostiles = assessment["hostiles"]
    if not hostiles:
        what = "No hostile creature is on the map."
        options = "No action needed."
    else:
        kinds = ", ".join(sorted({h["race"] for h in hostiles}))
        what = (f"{len(hostiles)} hostile creature(s) ({kinds}) on "
                f"the map, nearest "
                f"{assessment['nearest_distance']} tiles from a "
                "citizen.")
        if tier == "critical":
            options = ("Hold the game paused and keep dwarves "
                       "inside. There is no military to muster yet; "
                       "when the hostile closes in, the harness "
                       "locks the fort's doors and waits it out, "
                       "then re-opens them when the map is clear.")
        elif tier == "near":
            options = ("Watch the hostile and keep work away from "
                       "it. There is no military to muster yet.")
        else:
            options = ("No action needed: the hostile is beyond the "
                       "near tier.")
    return {
        "what": what,
        "matters": ("How many there are, how close they are, and "
                    "whether your military can handle them. A single "
                    "wild animal is a nuisance; a group is a fight."),
        "options": options,
        "cost": ("Ignoring a hostile near the fort risks dwarf "
                 "deaths. Dwarves will keep working outside unless "
                 "you stop them."),
    }

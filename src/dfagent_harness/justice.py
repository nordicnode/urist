"""Justice (R2-16): crime classification, punishment planning, jail
management, and justice reporting.

The gap register's bar (R2-16): "Justice — zero code, no design doc".
This module is the code half: pure logic over the observe state plus
caller-supplied case records. No DFHack/RPC calls, no clock. The
daemon calls :func:`justice_summary` once per snapshot and acts on
the brief; the wiring lives in INTEGRATION-R2-16.md (the coordinator
does it at merge time).

Grounded in the DF wiki "Justice", "Dungeon (zone)", "Restraint",
and "Hammerer" pages (read via ``dfq.py`` 2026-11-28) and the
0.47.05 runtime enum (``tests/fixtures/runtime-enums-0.47.05-r8.json``).

What the game actually does (wiki):

* Justice is administered by a sheriff (later the captain of the
  guard) and the fortress guard. Crimes are listed on the justice
  screen (``j``): open cases, closed cases, cold cases (older than a
  year), the fortress-guard tab, the convicts tab, the intelligence
  tab.
* Punishments, in increasing severity: (1) beating by a fortress
  guard, (2) imprisonment, (3) hammering by the hammerer. The level
  is set by the civilisation's ethics: PUNISH_SERIOUS is a beating
  or a month in prison; PUNISH_CAPITAL is 8 months in prison or 50
  hammerstrikes. Any punishment of 50 or more hammerstrikes is an
  "execution" and deters future immigration. Punishments run
  sequentially: a dwarf sentenced to jail *and* hammering is not
  hammered until the whole jail term is served.
* Downgrades: if the crime calls for imprisonment and no jails are
  available, the guard downgrades it to a beating. If the crime
  calls for hammerstrikes and no justice restraints are available,
  the hammerer downgrades it to a beating. The downgraded criminal
  gets a happy thought for the reduced punishment; the injured party
  gets an unhappy thought for justice not being served.
* Beatings can kill: punches to the head have a very high fatality
  rate (Bug 2907). Fit the criminal with a metal helm first if you
  want them to live. Even without headstrikes, beatings can break
  bones or damage organs; prison is the less risky option.
* Conviction: mandate infractions are generally convicted without
  player input; murderers must be convicted by the player.
  Practically anybody can be blamed for a murder, including tame
  animals and long-dead persons, and the populace is affronted by
  nonsensical convictions. Witnesses sometimes make false reports
  to frame dwarves they hold grudges against; a vampire caught
  feeding typically makes a false report to frame another dwarf.
* Interrogation: the captain of the guard questions a suspect; a
  successful interrogation yields a confession and possibly the
  names of other members of a scheming organisation. Interrogating
  an innocent dwarf has no negative effects besides lost work time.
* No statute of limitations: delayed justice means a long backlog
  of delinquents, and the law chains up every delinquent it can,
  then beats the rest.
* Jails: a dungeon zone holding restraints. The fortress guard
  requests approximately one tenth of the population in combined
  cages plus restraints. A chain lets the prisoner move in a 3x3
  square (3x3x3 with stairs) to eat, drink, sleep and admire
  furniture; a tantruming prisoner can break a chain and attack
  anyone nearby. A cage holds the prisoner immobile: they must be
  fed and watered by others or they die. A restraint is a 1-tile
  building: a chain from 1 metal bar at a metalsmith's forge
  (Metalcrafting), a rope from 1 cloth at a clothier's shop
  (Clothesmaking). A built cage is 1 log at a carpenter's workshop
  or 1 metal bar at a forge (UNVERIFIED: not checked against the
  wiki in this session; verify live before relying on it).
* Exile is NOT a justice punishment in 0.47.05: the wiki lists
  only beating, imprisonment, and hammering. This module refuses
  an exile plan with that reason instead of inventing one.

What the harness can and cannot see today (honesty, read from the
repo, not assumed):

* ``units.lua`` emits citizens with ``id``, ``name``,
  ``profession``, ``idle``, ``job``, ``mood``, ``wounds``,
  ``needs``, ``skills``, ``labors``, ``pos``. It carries NO crime,
  conviction, imprisonment, or noble-position field. So who is a
  criminal, who is imprisoned, and who holds sheriff / hammerer /
  captain of the guard is UNKNOWN to the harness unless the caller
  supplies it. This module never guesses any of it.
* ``buildings.lua`` emits every building with ``type`` (a
  ``df.building_type`` name), ``type_id``, ``x1``/``y1``/``x2``/``y2``/
  ``z``, and a workshop ``subtype`` best-effort. ``Chain`` and
  ``Cage`` are building types in the runtime enum, so restraints
  ARE observable in the buildings list. Restraint occupancy is
  NOT observable (no field says who is chained), so a restraint's
  free/occupied state is ``None`` unless the caller passes it.
* There is NO zones section in the observe state and buildings.lua
  carries no zone-kind field (the R2-11 hospital finding), so a
  dungeon zone is NOT observable. ``assess_jail`` reports
  ``dungeon_present: None`` unless the caller passes a ``zones``
  list with ``{"kind": "dungeon", "x1", "y1", "x2", "y2", "z"}``
  records — the same pattern as the hospital module.
* ``create_zone`` (``actions.py``) is the verified-live route for
  zones, but ``ZONE_KINDS`` does not contain ``"dungeon"`` yet, so
  the jail plan's zone step is UNVERIFIED until the coordinator
  adds it and proves it live.
* There is NO structured justice data in the observe state: no
  open-cases list, no convict list. Case records are supplied by
  the caller (from the justice screen, or from a future Lua probe
  — see INTEGRATION.md). This module classifies what it is given
  and never invents a case.

Input shapes (the observe state's own, plus the case record):

* a case record: ``id`` (int), ``crime`` (str, a wiki crime name),
  ``suspect_id`` (int, optional) and/or ``suspect_name`` (str),
  ``status`` (``"open"`` | ``"convicted"`` | ``"closed"`` |
  ``"cold"``), optional ``victim_id`` / ``victim_name``,
  optional ``witnesses`` (list of unit ids), optional ``tier``
  (``"serious"`` | ``"capital"`` — the punishment level the game
  issued, when the caller knows it), optional ``tick_reported``
  (int). A crime name outside the wiki list is kept, flagged
  ``crime_known: False``, and given no tier — never silently
  mapped to a tier it does not have.
* citizens from ``state["units"]["citizens"]``: ``id``, ``name``,
  ``profession``, ``idle``, ``job``, ``skills`` (``{"skill",
  "rating", "rating_num", "experience"}``), ``labors``.
* buildings from ``state["buildings"]["list"]``: ``id``, ``type``,
  ``subtype``, ``x1``/``y1``/``x2``/``y2``/``z``.
* an optional ``officials`` mapping (unit id -> position) for
  staffing: ``"sheriff"``, ``"captain_of_the_guard"``,
  ``"hammerer"``, ``"guard"``. Without it every post is unknown,
  never assumed vacant or filled.
"""

from __future__ import annotations

import math
from typing import Any, Optional

__all__ = [
    "CRIMES",
    "MANDATE_CRIMES",
    "PUNISH_SERIOUS",
    "PUNISH_CAPITAL",
    "HAMMERSTRIKES_EXECUTION",
    "PRISON_MONTHS_SERIOUS",
    "PRISON_MONTHS_CAPITAL",
    "RESTRAINTS_PER_CITIZEN",
    "classify_case",
    "detect_crimes",
    "punishment_options",
    "plan_punishment",
    "assess_jail",
    "plan_jail",
    "staffing",
    "justice_summary",
    "justice_snapshot_lines",
]


#: Crime names on the wiki "Justice" page, in the page's order.
CRIMES: tuple[str, ...] = (
    "Violation of Production Order",
    "Violation of Export Prohibition",
    "Violation of Job Order",
    "Conspiracy to Slow Labor",
    "Murder",
    "Disorderly Conduct",
    "Building destruction",
    "Vandalism",
    "Theft",
    "Robbery",
    "Blood-drinking",
    "Embezzlement",
    "Attempted murder",
    "Kidnapping",
    "Attempted kidnapping",
    "Attempted theft",
    "Treason",
    "Espionage",
    "Bribery",
)

#: Mandate infractions are generally convicted without player input.
MANDATE_CRIMES: frozenset[str] = frozenset({
    "Violation of Production Order",
    "Violation of Export Prohibition",
    "Violation of Job Order",
})

#: Murder must be convicted by the player (wiki).
REQUIRES_CONVICTION: frozenset[str] = frozenset({"Murder"})

#: Case statuses, mirroring the justice screen's tabs.
CASE_STATUSES: frozenset[str] = frozenset(
    {"open", "convicted", "closed", "cold"})

#: Punishment tiers, set by the civilisation's ethics (wiki).
PUNISH_SERIOUS = "serious"
PUNISH_CAPITAL = "capital"

#: PUNISH_SERIOUS: a beating, or a month in prison.
PRISON_MONTHS_SERIOUS = 1
#: PUNISH_CAPITAL: 8 months in prison, or 50 hammerstrikes.
PRISON_MONTHS_CAPITAL = 8
HAMMERSTRIKES_CAPITAL = 50
#: Any punishment of 50 or more hammerstrikes is an "execution"
#: and deters future immigration.
HAMMERSTRIKES_EXECUTION = 50

#: The fortress guard requests approximately one tenth of the
#: population in combined cages plus restraints (wiki).
RESTRAINTS_PER_CITIZEN = 0.1

#: Restraint kinds the jail code knows, with their build cost.
#: Chain and rope are wiki-grounded ("Restraint" page). Cage is
#: UNVERIFIED (see the module docstring).
RESTRAINT_COSTS: dict[str, dict[str, Any]] = {
    "chain": {"material": "metal bar", "amount": 1,
              "workshop": "Metalsmith's forge", "labor": "Metalcrafting"},
    "rope": {"material": "cloth", "amount": 1,
             "workshop": "Clothier's shop", "labor": "Clothesmaking"},
    "cage": {"material": "log or metal bar", "amount": 1,
             "workshop": "Carpenter's workshop or Metalsmith's forge",
             "labor": "Carpentry or Metalcrafting",
             "unverified": True},
}

#: Posts of the justice system. The captain of the guard replaces
#: the sheriff once the fort is large enough to have one.
JUSTICE_POSTS: tuple[str, ...] = (
    "sheriff", "captain_of_the_guard", "hammerer", "guard")

#: Skills that make a dwarf a plausible sheriff / guard candidate
#: (MIGRANTS.md: "a dwarf with combat skill and the steadiness to
#: hold the post"). The pick is a heuristic over the observed
#: skills, named as such — steadiness is not a unit field.
_COMBAT_SKILLS: frozenset[str] = frozenset({
    "FIGHTING", "WRESTLING", "AXE", "SWORD", "MACE", "HAMMER",
    "SPEAR", "CROSSBOW", "BOW", "SHIELD", "ARMOR", "DODGING",
    "DISCIPLINE",
})


# ---------------------------------------------------------------------------
# Validation helpers (same convention as suspended_job.py: wrong type is
# a TypeError, a missing or out-of-range value is a ValueError).
# ---------------------------------------------------------------------------

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_dict(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{what} must be a dict, got {type(value).__name__}")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError(f"{what} must be a list, got {type(value).__name__}")
    return value


def _citizens(state: dict[str, Any]) -> list[dict[str, Any]]:
    _require_dict(state, "state")
    units = state.get("units")
    if units is None:
        return []
    _require_dict(units, "state['units']")
    citizens = units.get("citizens")
    if citizens is None:
        return []
    return _require_list(citizens, "state['units']['citizens']")


def _buildings(state: dict[str, Any]) -> list[dict[str, Any]]:
    _require_dict(state, "state")
    buildings = state.get("buildings")
    if buildings is None:
        return []
    _require_dict(buildings, "state['buildings']")
    rows = buildings.get("list")
    if rows is None:
        return []
    return _require_list(rows, "state['buildings']['list']")


def _validate_case(case: Any) -> dict[str, Any]:
    case = _require_dict(case, "case")
    case_id = case.get("id")
    if case_id is None:
        raise ValueError("case has no id")
    if not _is_int(case_id):
        raise ValueError(f"case id must be an int, got {case_id!r}")
    crime = case.get("crime")
    if crime is None:
        raise ValueError(f"case {case_id} has no crime")
    if not isinstance(crime, str) or not crime.strip():
        raise ValueError(f"case {case_id} crime must be a non-empty string")
    status = case.get("status")
    if status is None:
        raise ValueError(f"case {case_id} has no status")
    if status not in CASE_STATUSES:
        raise ValueError(
            f"case {case_id} status {status!r} not in "
            f"{sorted(CASE_STATUSES)}")
    suspect_id = case.get("suspect_id")
    if suspect_id is not None and not _is_int(suspect_id):
        raise ValueError(
            f"case {case_id} suspect_id must be an int, got {suspect_id!r}")
    suspect_name = case.get("suspect_name")
    if suspect_name is not None and not isinstance(suspect_name, str):
        raise ValueError(
            f"case {case_id} suspect_name must be a string, "
            f"got {suspect_name!r}")
    if suspect_id is None and suspect_name is None:
        raise ValueError(f"case {case_id} names no suspect")
    tier = case.get("tier")
    if tier is not None and tier not in (PUNISH_SERIOUS, PUNISH_CAPITAL):
        raise ValueError(
            f"case {case_id} tier {tier!r} not in "
            f"['{PUNISH_SERIOUS}', '{PUNISH_CAPITAL}']")
    witnesses = case.get("witnesses")
    if witnesses is not None:
        _require_list(witnesses, f"case {case_id} witnesses")
        for w in witnesses:
            if not _is_int(w):
                raise ValueError(
                    f"case {case_id} witness ids must be ints, got {w!r}")
    tick = case.get("tick_reported")
    if tick is not None and not _is_int(tick):
        raise ValueError(
            f"case {case_id} tick_reported must be an int, got {tick!r}")
    return case


def _validate_pos(pos: Any) -> tuple[int, int, int]:
    if not isinstance(pos, (list, tuple)) or len(pos) != 3:
        raise ValueError(f"pos must be a 3-element [x, y, z], got {pos!r}")
    if not all(_is_int(v) for v in pos):
        raise ValueError(f"pos values must be ints, got {pos!r}")
    return (pos[0], pos[1], pos[2])


def _validate_size(value: Any, what: str) -> int:
    if not _is_int(value) or value < 1:
        raise ValueError(f"{what} must be a positive int, got {value!r}")
    return value


# ---------------------------------------------------------------------------
# Crime detection / classification
# ---------------------------------------------------------------------------

def classify_case(case: dict[str, Any],
                  citizens: list[dict[str, Any]]) -> dict[str, Any]:
    """Classify one case record against the citizens on the fort.

    Returns the case with what the harness can actually say about
    it: whether the suspect is a citizen on the fort, whether the
    case needs the player to convict, whether its punishment tier
    is known, and the false-report risk. A suspect the fort has
    never seen is reported as such, never matched to the nearest
    name: the wiki warns that practically anybody can be blamed,
    including tame animals and long-dead persons, and the populace
    is affronted by nonsensical convictions.
    """
    case = _validate_case(case)
    _require_list(citizens, "citizens")
    by_id = {c.get("id"): c for c in citizens if _is_int(c.get("id"))}
    by_name = {c.get("name"): c for c in citizens
               if isinstance(c.get("name"), str)}

    crime = case["crime"]
    crime_known = crime in CRIMES
    suspect_id = case.get("suspect_id")
    suspect_name = case.get("suspect_name")
    suspect: Optional[dict[str, Any]] = None
    suspect_kind = "unknown"
    if suspect_id is not None and suspect_id in by_id:
        suspect = by_id[suspect_id]
        suspect_kind = "citizen"
    elif suspect_name is not None and suspect_name in by_name:
        suspect = by_name[suspect_name]
        suspect_kind = "citizen"
    elif suspect_id is not None or suspect_name is not None:
        # A named suspect who is not a citizen: a visitor, a tame
        # animal, or someone long dead. The game lets the player
        # convict them anyway; the harness reports the mismatch.
        suspect_kind = "not_in_fort"

    victim_id = case.get("victim_id")
    victim_known: Optional[bool] = None
    if victim_id is not None:
        victim_known = victim_id in by_id

    witnesses = case.get("witnesses") or []
    # Witnesses sometimes make false reports to frame dwarves they
    # hold grudges against, and a vampire caught feeding typically
    # makes a false report to frame another dwarf (wiki). A lone
    # witness, or a blood-drinking case at all, is flagged possible
    # rather than trusted outright.
    if crime == "Blood-drinking":
        false_report_risk = "possible"
    elif len(witnesses) == 1:
        false_report_risk = "possible"
    elif len(witnesses) >= 2:
        false_report_risk = "low"
    else:
        false_report_risk = "unknown"

    tier = case.get("tier")
    if not crime_known:
        tier = None
    return {
        "id": case["id"],
        "crime": crime,
        "crime_known": crime_known,
        "status": case["status"],
        "suspect_id": suspect_id,
        "suspect_name": suspect_name or (suspect or {}).get("name"),
        "suspect_kind": suspect_kind,
        "victim_id": victim_id,
        "victim_known": victim_known,
        "witnesses": len(witnesses),
        "false_report_risk": false_report_risk,
        "requires_conviction": crime in REQUIRES_CONVICTION,
        "auto_convicted": crime in MANDATE_CRIMES,
        "tier": tier,
        "tick_reported": case.get("tick_reported"),
    }


def detect_crimes(cases: list[dict[str, Any]],
                  citizens: list[dict[str, Any]]) -> dict[str, Any]:
    """Classify every supplied case and summarise the fort's justice
    load.

    This is classification, not detection from the observe state:
    the harness reads no crime data today, so there is nothing to
    detect crimes *from*. Cases come from the caller (the justice
    screen, or a future Lua probe). An empty case list means "no
    cases supplied", never "no crimes happened".
    """
    _require_list(cases, "cases")
    _require_list(citizens, "citizens")
    classified = [classify_case(c, citizens) for c in cases]
    open_cases = [c for c in classified if c["status"] == "open"]
    convicted = [c for c in classified if c["status"] == "convicted"]
    cold = [c for c in classified if c["status"] == "cold"]
    awaiting_conviction = [c for c in open_cases
                           if c["requires_conviction"]]
    unknown_suspects = [c for c in classified
                        if c["suspect_kind"] == "not_in_fort"]
    unknown_crimes = [c for c in classified if not c["crime_known"]]
    # No statute of limitations (wiki): a backlog does not age
    # out, it accumulates. Flag it when open cases outnumber the
    # fort's ability to hold them is handled by assess_jail; here
    # the backlog is simply the count of cases still open.
    return {
        "cases": classified,
        "open": len(open_cases),
        "convicted_awaiting_sentence": len(convicted),
        "cold": len(cold),
        "awaiting_conviction": len(awaiting_conviction),
        "suspects_not_in_fort": len(unknown_suspects),
        "unknown_crimes": len(unknown_crimes),
        "backlog": len(open_cases) + len(convicted),
    }


# ---------------------------------------------------------------------------
# Punishment planning
# ---------------------------------------------------------------------------

def punishment_options(tier: Optional[str],
                       jail: Optional[dict[str, Any]]) -> dict[str, Any]:
    """The punishment options for one tier, with the game's
    downgrades applied against the jail state.

    ``tier`` is ``"serious"`` or ``"capital"`` (the level the game
    issued), or ``None`` when the tier is not known — in which case
    no punishment is named, only the reason. ``jail`` is the
    :func:`assess_jail` result, or ``None`` when the jail state is
    unknown; an unknown jail never silently downgrades anything,
    it reports the options as conditional.

    Options are returned in the game's severity order (beating,
    imprisonment, hammering). A beating can kill (head strikes,
    Bug 2907) and a 50-strike hammering is an execution, so both
    carry ``requires_model_decision: True`` and are never
    auto-executed. Imprisonment is safe to queue when a free cell
    exists.
    """
    if tier is not None and tier not in (PUNISH_SERIOUS, PUNISH_CAPITAL):
        raise ValueError(
            f"tier {tier!r} not in ['{PUNISH_SERIOUS}', '{PUNISH_CAPITAL}']")
    if jail is not None:
        _require_dict(jail, "jail")
    if tier is None:
        return {
            "tier": None,
            "options": [],
            "reason": "punishment tier not known: the game has not "
                      "issued a sentence for this case yet",
        }
    free = None
    if jail is not None:
        free = jail.get("free_restraints")
    options: list[dict[str, Any]] = []
    if tier == PUNISH_SERIOUS:
        options.append({
            "punishment": "beating",
            "requires_model_decision": True,
            "reason": "beatings can kill: punches to the head have a "
                      "very high fatality rate (Bug 2907); fit the "
                      "criminal with a metal helm first if they are "
                      "to live",
        })
        if free is None:
            options.append({
                "punishment": "imprisonment",
                "months": PRISON_MONTHS_SERIOUS,
                "requires_model_decision": False,
                "conditional": "jail state unknown: needs a free "
                               "restraint to be carried out",
            })
        elif free > 0:
            options.append({
                "punishment": "imprisonment",
                "months": PRISON_MONTHS_SERIOUS,
                "requires_model_decision": False,
            })
        else:
            options.append({
                "punishment": "imprisonment",
                "months": PRISON_MONTHS_SERIOUS,
                "downgraded_to": "beating",
                "reason": "no free restraints: the guard downgrades "
                          "imprisonment to a beating",
                "requires_model_decision": True,
            })
    else:  # capital
        if free is None:
            options.append({
                "punishment": "imprisonment",
                "months": PRISON_MONTHS_CAPITAL,
                "requires_model_decision": False,
                "conditional": "jail state unknown: needs a free "
                               "restraint to be carried out",
            })
            options.append({
                "punishment": "hammering",
                "strikes": HAMMERSTRIKES_CAPITAL,
                "execution": True,
                "requires_model_decision": True,
                "reason": "50 hammerstrikes is an execution and "
                          "deters future immigration",
                "conditional": "jail state unknown: needs a free "
                               "restraint to be carried out",
            })
        elif free > 0:
            options.append({
                "punishment": "imprisonment",
                "months": PRISON_MONTHS_CAPITAL,
                "requires_model_decision": False,
            })
            options.append({
                "punishment": "hammering",
                "strikes": HAMMERSTRIKES_CAPITAL,
                "execution": True,
                "requires_model_decision": True,
                "reason": "50 hammerstrikes is an execution and "
                          "deters future immigration",
            })
        else:
            options.append({
                "punishment": "imprisonment",
                "months": PRISON_MONTHS_CAPITAL,
                "downgraded_to": "beating",
                "reason": "no free restraints: the guard downgrades "
                          "imprisonment to a beating",
                "requires_model_decision": True,
            })
            options.append({
                "punishment": "hammering",
                "strikes": HAMMERSTRIKES_CAPITAL,
                "execution": True,
                "downgraded_to": "beating",
                "reason": "no free restraints: the hammerer "
                          "downgrades hammering to a beating",
                "requires_model_decision": True,
            })
    return {"tier": tier, "options": options}


def plan_punishment(case: dict[str, Any],
                    jail: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Plan the punishment for one classified case.

    Returns the case's punishment options (see
    :func:`punishment_options`) plus the case facts the model
    needs: whether the player must convict first, and whether the
    sentence is sequential with any other sentence the convict is
    already serving (the game runs punishments sequentially, so a
    second sentence waits for the first). An "exile" request is
    refused outright: exile is not a justice punishment in
    0.47.05.
    """
    if not isinstance(case, dict):
        raise TypeError(
            f"case must be a dict, got {type(case).__name__}")
    if case.get("punishment") == "exile":
        return {
            "case_id": case.get("id"),
            "refused": True,
            "reason": "exile is not a justice punishment in 0.47.05: "
                      "the game issues only beating, imprisonment, "
                      "and hammering",
        }
    classified = case if "suspect_kind" in case else None
    if classified is None:
        # A raw case record: classify it against no citizens, which
        # leaves the suspect unresolved rather than guessed.
        classified = classify_case(case, [])
    opts = punishment_options(classified.get("tier"), jail)
    result: dict[str, Any] = {
        "case_id": classified["id"],
        "crime": classified["crime"],
        "status": classified["status"],
        "requires_conviction": classified["requires_conviction"],
        "tier": opts["tier"],
        "options": opts["options"],
    }
    if opts.get("reason"):
        result["reason"] = opts["reason"]
    if classified["status"] != "convicted":
        result["note"] = ("sentence not yet issued: the case must be "
                          "convicted before any punishment is carried out")
    return result


# ---------------------------------------------------------------------------
# Jail management
# ---------------------------------------------------------------------------

def _restraint_cells(buildings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cells = []
    for b in buildings:
        if not isinstance(b, dict):
            raise TypeError(
                f"building must be a dict, got {type(b).__name__}")
        if b.get("type") in ("Chain", "Cage"):
            cells.append(b)
    return cells


def _amenities_near(buildings: list[dict[str, Any]],
                    cell: dict[str, Any]) -> dict[str, bool]:
    """Bed / table / chair within the 3x3 around a chain.

    A chained prisoner can reach one tile in any direction, so
    furniture in that square keeps them fed, rested, and happier
    (wiki). A caged prisoner cannot move at all, so amenities do
    not help them — that is reported by the caller, not here.
    """
    x1 = cell.get("x1")
    y1 = cell.get("y1")
    z = cell.get("z")
    if not all(_is_int(v) for v in (x1, y1, z)):
        raise ValueError(f"restraint {cell.get('id')} has no rect")
    found = {"bed": False, "table": False, "chair": False}
    for b in buildings:
        if not isinstance(b, dict):
            continue
        btype = b.get("type")
        key = {"Bed": "bed", "Table": "table", "Chair": "chair"}.get(btype)
        if key is None or b.get("z") != z:
            continue
        bx1, by1, bx2, by2 = (b.get("x1"), b.get("y1"),
                              b.get("x2"), b.get("y2"))
        if not all(_is_int(v) for v in (bx1, by1, bx2, by2)):
            continue
        # Any overlap with the 3x3 centred on the restraint.
        if bx2 >= x1 - 1 and bx1 <= x1 + 1 and by2 >= y1 - 1 \
                and by1 <= y1 + 1:
            found[key] = True
    return found


def assess_jail(buildings: list[dict[str, Any]],
                zones: Optional[list[dict[str, Any]]] = None,
                *,
                citizens: Optional[list[dict[str, Any]]] = None,
                occupied: Optional[dict[int, int]] = None) -> dict[str, Any]:
    """Assess the fort's jail: restraints, capacity, and cell
    conditions.

    ``buildings`` is ``state["buildings"]["list"]``. ``zones`` is
    an optional list of ``{"kind", "x1", "y1", "x2", "y2", "z"}``
    records (the caller supplies them; the observe state has no
    zone-kind field, so without them the dungeon's presence is
    unknown, never a false negative). ``occupied`` is an optional
    mapping of restraint building id -> prisoner unit id; without
    it every restraint's free/occupied state is ``None`` — the
    harness cannot read who is chained.
    """
    _require_list(buildings, "buildings")
    if zones is not None:
        _require_list(zones, "zones")
    if occupied is not None:
        _require_dict(occupied, "occupied")
    cells = _restraint_cells(buildings)
    chains = [c for c in cells if c.get("type") == "Chain"]
    cages = [c for c in cells if c.get("type") == "Cage"]

    dungeon_present: Optional[bool] = None
    dungeon_rect: Optional[dict[str, Any]] = None
    if zones is not None:
        dungeon_present = False
        for zone in zones:
            if not isinstance(zone, dict):
                raise TypeError(
                    f"zone must be a dict, got {type(zone).__name__}")
            if zone.get("kind") == "dungeon":
                dungeon_present = True
                dungeon_rect = zone
                break

    population = None
    requested = None
    if citizens is not None:
        _require_list(citizens, "citizens")
        population = len(citizens)
        # Approximately one tenth of the population (wiki); at
        # least one restraint once the fort has any citizens.
        requested = max(1, math.ceil(population * RESTRAINTS_PER_CITIZEN))

    cell_rows = []
    for cell in cells:
        cell_id = cell.get("id")
        kind = cell.get("type")
        if not all(_is_int(cell.get(k))
                   for k in ("x1", "y1", "z")):
            raise ValueError(
                f"restraint {cell_id} has no rect")
        row: dict[str, Any] = {
            "id": cell_id,
            "kind": "chain" if kind == "Chain" else "cage",
            "pos": [cell.get("x1"), cell.get("y1"), cell.get("z")],
            "occupied_by": None,
        }
        if occupied is not None and _is_int(cell_id):
            row["occupied_by"] = occupied.get(cell_id)
        if kind == "Chain":
            row["amenities"] = _amenities_near(buildings, cell)
        else:
            # A caged prisoner cannot move: they must be fed and
            # watered by others or they die (wiki).
            row["amenities"] = None
            row["note"] = ("caged prisoners must be fed and watered "
                           "by others or they die")
        cell_rows.append(row)

    free: Optional[int] = None
    if occupied is not None:
        free = sum(1 for row in cell_rows if row["occupied_by"] is None)
    missing: Optional[int] = None
    if requested is not None:
        missing = max(0, requested - len(cells))
    return {
        "dungeon_present": dungeon_present,
        "dungeon_rect": dungeon_rect,
        "restraints": len(cells),
        "chains": len(chains),
        "cages": len(cages),
        "requested": requested,
        "missing": missing,
        "free_restraints": free,
        "cells": cell_rows,
    }


def plan_jail(pos: tuple[int, int, int], width: int, height: int, *,
              restraints: int, restraint_type: str = "chain") -> dict[str, Any]:
    """Plan a dungeon: the zone plus its restraints.

    Returns the ``create_zone`` args (zone_type ``"dungeon"``) and
    the restraint build orders with their materials. The zone step
    is UNVERIFIED: ``"dungeon"`` is not in ``ZONE_KINDS`` yet, so
    the coordinator must add it and prove the zone creation live
    before the model is allowed to build one. A restraint count
    below 1 is refused: a dungeon with no restraints holds nobody.
    """
    pos = _validate_pos(pos)
    width = _validate_size(width, "width")
    height = _validate_size(height, "height")
    if not _is_int(restraints) or restraints < 1:
        raise ValueError(
            f"restraints must be a positive int, got {restraints!r}")
    if restraint_type not in RESTRAINT_COSTS:
        raise ValueError(
            f"restraint_type {restraint_type!r} not in "
            f"{sorted(RESTRAINT_COSTS)}")
    cost = RESTRAINT_COSTS[restraint_type]
    builds = [{
        "building": "Chain" if restraint_type in ("chain", "rope")
                    else "Cage",
        "restraint": restraint_type,
        "count": restraints,
        "material": cost["material"],
        "amount_each": cost["amount"],
        "workshop": cost["workshop"],
        "labor": cost["labor"],
    }]
    result: dict[str, Any] = {
        "zone": {
            "action": "create_zone",
            "zone_type": "dungeon",
            "pos": list(pos),
            "width": width,
            "height": height,
        },
        "zone_unverified": True,
        "zone_reason": ('"dungeon" is not in ZONE_KINDS yet; the '
                        "coordinator must add it and prove the zone "
                        "creation live before this plan is executed"),
        "restraints": builds,
        "amenities": ("place a bed, a table, and a chair within one "
                      "tile of each chain, plus food and drink "
                      "stockpiles beside it, so chained prisoners "
                      "can eat, drink, sleep, and admire furniture"),
    }
    if cost.get("unverified"):
        result["restraint_unverified"] = True
        result["restraint_reason"] = (
            "cage construction (1 log at a carpenter's workshop or "
            "1 metal bar at a forge) was not verified against the "
            "wiki in this session; verify live before relying on it")
    return result


# ---------------------------------------------------------------------------
# Staffing
# ---------------------------------------------------------------------------

def _combat_rating(citizen: dict[str, Any]) -> int:
    skills = citizen.get("skills") or []
    total = 0
    for s in skills:
        if isinstance(s, dict) and s.get("skill") in _COMBAT_SKILLS:
            rating = s.get("rating_num")
            if _is_int(rating):
                total += rating
    return total


def staffing(citizens: list[dict[str, Any]],
             officials: Optional[dict[int, str]] = None) -> dict[str, Any]:
    """Who holds the justice posts, and who could hold them.

    ``officials`` maps unit id -> position (``"sheriff"``,
    ``"captain_of_the_guard"``, ``"hammerer"``, ``"guard"``).
    The harness reads no noble positions today, so without it
    every post is ``None`` with the reason — never assumed vacant
    or filled. Recommendations are heuristics over observed combat
    skill (MIGRANTS.md: a sheriff needs combat skill and
    steadiness; the hammerer is a job nobody wants), named as
    such.
    """
    _require_list(citizens, "citizens")
    if officials is not None:
        _require_dict(officials, "officials")
        for uid, post in officials.items():
            if not _is_int(uid):
                raise ValueError(
                    f"officials keys must be unit ids, got {uid!r}")
            if post not in JUSTICE_POSTS:
                raise ValueError(
                    f"officials post {post!r} not in {list(JUSTICE_POSTS)}")
    holders: dict[str, Optional[dict[str, Any]]] = {
        post: None for post in JUSTICE_POSTS}
    guards: list[dict[str, Any]] = []
    if officials is not None:
        by_id = {c.get("id"): c for c in citizens if _is_int(c.get("id"))}
        for uid, post in officials.items():
            citizen = by_id.get(uid)
            if citizen is None:
                continue
            record = {"id": uid, "name": citizen.get("name")}
            if post == "guard":
                guards.append(record)
            else:
                holders[post] = record
    # A captain of the guard replaces the sheriff once the fort
    # has one; either post covers the sheriff's job.
    sheriff_filled = holders["sheriff"] is not None \
        or holders["captain_of_the_guard"] is not None
    ranked = sorted(citizens,
                    key=lambda c: (_combat_rating(c),
                                   c.get("name") or ""),
                    reverse=True)
    best = ranked[0] if ranked else None
    recommendation: Optional[dict[str, Any]] = None
    if best is not None and _combat_rating(best) > 0:
        recommendation = {
            "id": best.get("id"),
            "name": best.get("name"),
            "combat_rating": _combat_rating(best),
            "heuristic": "highest observed combat skill; steadiness "
                         "is not a unit field, so the pick is a "
                         "candidate for the model, not an appointment",
        }
    return {
        "sheriff": holders["sheriff"],
        "captain_of_the_guard": holders["captain_of_the_guard"],
        "hammerer": holders["hammerer"],
        "guards": guards,
        "sheriff_filled": sheriff_filled,
        "officials_known": officials is not None,
        "officials_reason": None if officials is not None else (
            "noble positions are not read by the harness today: "
            "units.lua carries no position field, so every post is "
            "unknown unless the caller supplies an officials map"),
        "recommended_sheriff": recommendation,
        "hammerer_note": ("nobody wants the hammerer's job; the "
                          "post is filled only when the justice "
                          "system needs it"),
    }


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def justice_summary(state: dict[str, Any],
                    cases: list[dict[str, Any]],
                    *,
                    zones: Optional[list[dict[str, Any]]] = None,
                    officials: Optional[dict[int, str]] = None,
                    occupied: Optional[dict[int, int]] = None) -> dict[str, Any]:
    """One-call justice brief: cases + staffing + jail + a one-line
    summary for the model.
    """
    _require_dict(state, "state")
    citizens = _citizens(state)
    buildings = _buildings(state)
    detected = detect_crimes(cases, citizens)
    jail = assess_jail(buildings, zones, citizens=citizens,
                       occupied=occupied)
    staff = staffing(citizens, officials)
    backlog = detected["backlog"]
    parts = []
    if backlog:
        parts.append(f"{backlog} case(s) open")
    if detected["awaiting_conviction"]:
        parts.append(
            f"{detected['awaiting_conviction']} awaiting conviction")
    if jail["missing"]:
        parts.append(
            f"jail short {jail['missing']} restraint(s)")
    if backlog and not staff["sheriff_filled"]:
        parts.append("no sheriff or captain of the guard known")
    if detected["suspects_not_in_fort"]:
        parts.append(
            f"{detected['suspects_not_in_fort']} suspect(s) not in fort")
    brief = "Justice: " + ("; ".join(parts) if parts
                            else "no open cases, jail and staff in order")
    return {
        "cases": detected,
        "jail": jail,
        "staffing": staff,
        "brief": brief,
    }


def justice_snapshot_lines(state: dict[str, Any],
                           cases: list[dict[str, Any]],
                           *,
                           zones: Optional[list[dict[str, Any]]] = None,
                           officials: Optional[dict[int, str]] = None,
                           occupied: Optional[dict[int, int]] = None,
                           max_lines: int = 3) -> list[str]:
    """Snapshot lines for the model: exceptions only, capped.

    Zero lines when there is nothing pending: no open cases, no
    jail shortfall, and a sheriff or captain known. The line count
    is capped at ``max_lines`` (default 3) so justice never floods
    the snapshot.
    """
    if not _is_int(max_lines) or max_lines < 1:
        raise ValueError(f"max_lines must be a positive int, got {max_lines!r}")
    summary = justice_summary(state, cases, zones=zones,
                              officials=officials, occupied=occupied)
    lines: list[str] = []
    detected = summary["cases"]
    if detected["open"]:
        lines.append(
            f"Justice: {detected['open']} open case(s)"
            + (f", {detected['awaiting_conviction']} awaiting conviction"
               if detected["awaiting_conviction"] else "")
            + (f", {detected['suspects_not_in_fort']} suspect(s) not in fort"
               if detected["suspects_not_in_fort"] else ""))
    jail = summary["jail"]
    if jail["missing"]:
        lines.append(
            f"Justice: jail short {jail['missing']} restraint(s) "
            f"({jail['restraints']} of {jail['requested']} requested)")
    staff = summary["staffing"]
    if detected["backlog"] and not staff["sheriff_filled"]:
        lines.append(
            "Justice: cases open but no sheriff or captain of the "
            "guard is known to carry them out")
    return lines[:max_lines]

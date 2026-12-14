"""Justice (R2-16): crime classification, punishment planning, jail
management, and justice reporting.

The gap register's bar (R2-16): "Justice — zero code, no design doc".
This module is the code half: pure logic over the observe state plus
caller-supplied case records. No DFHack/RPC calls, no clock. The
daemon calls :func:`justice_summary` once per snapshot and acts on
the brief; the wiring lives in docs/integrations/INTEGRATION-R2-16.md (the coordinator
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
* Jails: in 0.47.05 a jail cell is a Chain/Cage building with
  BOTH ``is_room=true`` (room designated from the restraint)
  AND ``flags.justice=true`` (the q-menu justice toggle), NOT
  a civzone — the dungeon zone is the 50.x form. Room alone
  downgraded every staged prison sentence across ten variants
  (r2-16-remainder: extents, zones, squad, owner); both bits
  jailed live (r2-16-dungeon: rope Chain #9 assigned at
  sentencing, prison_counter serving; iron Cage #8 assigned,
  officer CageLargeCreature escort). A wooden cage with both
  bits still downgraded — cages must be metal; rope chains
  are eligible. No reserved-count field exists in ui or
  viewscreen_justicest (jails_present/needed are
  screen-computed). ``actions.designate_jail`` sets both
  bits; ``buildings.lua`` emits ``is_room``/``justice``/
  ``is_metal`` for restraints, and ``jail_inventory`` counts
  designated eligible cells (``inside_dungeon``), unknown
  (None) on an old collect without the fields. An
  undesignated or ineligible restraint is not counted as a free
  cell or toward the requested count. The fortress
  guard requests approximately one tenth of the population in
  combined cages plus restraints. A chain lets the prisoner
  move in a 3x3 square to eat, drink, sleep and admire
  furniture; a tantruming prisoner can break a chain. A cage
  holds the prisoner immobile: they must be fed and watered
  by others or they die. A chain is 1 metal bar at a
  metalsmith's forge; a wooden cage is 1 log at a carpenter's
  (make_cage, proven live 2026-12-12) but cannot jail; a
  metal cage is 3 bars + 1 fuel at the forge via a
  named-metal MakeCage manager order (make_metal_cage,
  RR4-2, proof/rr4-2-metal-cage) and the planner forges one
  when the jail is short and the route is ready.
* Exile is NOT a justice punishment in 0.47.05: the wiki lists
  only beating, imprisonment, and hammering. This module refuses
  an exile plan with that reason instead of inventing one.

What the harness can and cannot see today (honesty, read from the
repo, not assumed):

* ``units.lua`` carries NO crime, conviction, imprisonment, or
  noble-position field — that comes from the justice probe
  (``state["justice"]``) or a caller-supplied officials map.
  This module never guesses any of it.
* ``buildings.lua`` emits Chain/Cage buildings with
  ``is_room``/``justice``/``is_metal`` (the jail designation).
  Restraint
  occupancy is derived from active punishments' ``chain``
  field, never read directly.
* Structured justice data arrives from ``lua/probe_justice.lua``
  (the ``justice`` observe section, FAST): ``justice_active``,
  ``crimes``, ``incidents``, ``punishments`` (``ui.punishments``),
  ``officers`` (LAW_ENFORCEMENT / EXECUTIONS), the fortress
  guard (first squad in ``ui.squads.list``), and ``counts``.
  The probe is BOUNDED (justice-probe-timeout, 2026-12-11:
  ``world.crimes.all`` / ``world.incidents.all`` are unbounded
  history and the unbounded probe hit the 30 s RPC timeout on
  the year-341 fort): ``crimes`` carries full records only for
  the last 100 OPEN crimes (``flags.sentenced`` not true) plus
  the last 50 crimes overall, ``incidents`` only incidents
  linked to a shown crime, ``punishments`` the first 200 of
  the active queue, and per-record witnesses/victims are
  capped at 20 with the true total in ``witness_count`` /
  ``victim_count``. ``counts`` states every total, shown
  count, and truncation flag — dropped history is explicit,
  never silent. A section from an older collect (no ``counts``)
  parses with counts synthesised from its (complete) lists.
  Mandates arrive from the EXISTING ``mandates.lua`` probe on
  the poller's slow cadence
  (``state["mandates"]``). :func:`parse_justice_probe` validates
  the probe output; :func:`detect_new_crimes` /
  :func:`summarize_case` / :func:`punishment_readiness` /
  :func:`jail_inventory` / :func:`mandate_watch` /
  :func:`justice_event` are the design-doc (docs/integrations/INTEGRATION-R2-16.md)
  functions over it. The older :func:`classify_case` /
  :func:`detect_crimes` path classifies caller-supplied case
  records in the justice-screen shape (wiki crime names); it does
  not read the probe.
* The probe crime record (``lua/probe_justice.lua``): ``id`` (int),
  ``mode`` (int, raw — see CRIME_MODE_NAMES), ``mode_name``
  (the live-enum name when it resolves, informational only),
  ``punishment`` (``{"hammerstrikes", "prison_time", "flags"}``),
  ``criminal`` / ``accused`` / ``victim`` (unit ids),
  ``criminal_hf`` / ``accused_hf`` / ``victim_hf``,
  ``flags`` (``{"sentenced", "discovered", "needs_trial", ...}``),
  ``incident_id``, ``event_year`` / ``event_time``,
  ``discovered_year`` / ``discovered_time``, ``site``, ``entity``,
  ``item_id``, ``witnesses`` (list of ``witness_reportst`` dicts),
  ``agreement_id``, ``raw`` (the generic scalar dump).
* The probe punishment record (``ui.punishments``): ``criminal``,
  ``officer``, ``beating`` (bool), ``hammer_strikes``,
  ``prison_counter``, ``time_to_assign``, ``chain`` (restraint
  building id), ``victims`` (unit ids), ``raw``.
* The probe incident record (``world.incidents.all``): ``id``,
  ``type`` (int; 0 = Death, 1 = Crime), ``type_name``,
  ``witnesses`` (unit ids), ``victim`` / ``criminal`` (unit ids),
  ``crime_id`` (-1 when the incident is not a crime), ``site``,
  ``entity``, ``event_year`` / ``event_time``, ``flags``,
  ``death_cause``, ``conflict_level``, ``world_x`` / ``world_y`` /
  ``world_z``, ``raw``.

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

import json
import math
from typing import Any, Optional

__all__ = [
    "CRIMES",
    "CRIME_MODE_NAMES",
    "MANDATE_CRIMES",
    "PUNISH_SERIOUS",
    "PUNISH_CAPITAL",
    "HAMMERSTRIKES_EXECUTION",
    "PRISON_MONTHS_SERIOUS",
    "PRISON_MONTHS_CAPITAL",
    "RESTRAINTS_PER_CITIZEN",
    "MANDATE_EXPIRING_FRACTION",
    "classify_case",
    "detect_crimes",
    "detect_new_crimes",
    "summarize_case",
    "crime_mode_name",
    "crime_is_open",
    "punishment_options",
    "punishment_readiness",
    "plan_punishment",
    "assess_jail",
    "jail_inventory",
    "plan_jail",
    "staffing",
    "mandate_watch",
    "mandate_key",
    "justice_event",
    "occupied_from_punishments",
    "parse_justice_probe",
    "justice_summary",
    "justice_snapshot_lines",
]


#: Fortress-crime mode numbers, mapped ONLY from live crimes.
#: The r8 df.crime_type enum (NONE=-1, Bribery=0,
#: BringIntoNetwork=1, Corruption=2, Embezzlement=3, probed
#: 2026-12-04) does NOT name fortress crimes: mode 5 has no enum
#: name yet is Disorderly Conduct on the justice screen (live
#: 2026-12-04), and mode 0 is a production-mandate violation,
#: not Bribery (live 2026-12-12, r2-16-rest: mayor's Make
#: mandate expired unfulfilled, crime id 0 mode 0, criminal
#: Rakust, discovered+sentenced at creation). The enum names
#: were shipped here until that crime proved them false in
#: summaries/events. Any other mode number is UNMAPPED until a
#: live crime or the screen names it. Unknown is None.
CRIME_MODE_NAMES: dict[int, str] = {
    -1: "NONE",
    # Live mandate-violation crime (2026-12-12), not the enum's
    # "Bribery".
    0: "Violation of Production Order",
    # Guild-mandate expiry crime + justice-screen label
    # "Violation of Job Order" (live 2026-12-14,
    # proof/r2-16-remainder4). Mode 1 (export prohibition) is
    # still UNMAPPED: no live export-violation crime has been
    # produced yet, so it stays raw rather than inferred from
    # the wiki order.
    2: "Violation of Job Order",
    # Screen label, not an enum value (live 2026-12-04).
    5: "Disorderly Conduct",
}

#: A mandate counts as expiring when this fraction (or less) of its
#: timeout is left — the final stretch. The module's rule, stated
#: in the output, not the game's: the game gives no warning of its
#: own. ``timeout_counter`` counts once per 10 frames, so the
#: ticks-left figure is (limit - counter) * 10.
MANDATE_EXPIRING_FRACTION = 0.25

#: Mandate modes, as the struct names them (df.mandate.xml). A
#: STRING mode is named as-is. An int mode is mapped ONLY where a
#: live mandate proved the number: mode 0 is Export (live
#: 2026-12-12, r2-16-rest: mayor's mandate mode 0 arrived with
#: the NEW_MANDATE announcement "has imposed a ban on certain
#: exports"; mode 1 is Make, same run, announcement "has
#: mandated the construction of certain goods"; there is no
#: df.mandate_mode enum in r8). Guild is mode 2 (live
#: 2026-12-14, proof/r2-16-remainder4: a mode-2 mandate
#: expiring unfulfilled created a mode-2 crime sentenced at
#: creation, screen-labelled "Violation of Job Order" — the
#: guild job-order violation; natural guild-mandate generation
#: itself is still unobserved, the mode field was forced as
#: recorded manufacture, the expiry/crime/sentence mechanics
#: are the game's).
MANDATE_MODE_NAMES: frozenset[str] = frozenset(
    {"Export", "Make", "Guild"})
MANDATE_MODE_BY_INT: dict[int, str] = {
    0: "Export", 1: "Make", 2: "Guild"}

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


def _opt_int(value: Any, what: str) -> Optional[int]:
    """An int field that is not a bool, or None when absent."""
    if value is None:
        return None
    if not _is_int(value):
        raise ValueError(f"{what} must be an int, got {value!r}")
    return value


def _opt_count(value: Any, what: str,
               shown: Optional[int] = None) -> Optional[int]:
    """A bounded-probe total (``witness_count`` and friends): a
    non-negative int, or None when absent (an older collect).
    A total smaller than the number of records actually shown
    is malformed — the probe counted what it capped, so the
    total can never be below the shown list."""
    if value is None:
        return None
    if not _is_int(value) or value < 0:
        raise ValueError(
            f"{what} must be a non-negative int, got {value!r}")
    if shown is not None and value < shown:
        raise ValueError(
            f"{what} {value} is below the {shown} records shown")
    return value


def _opt_hfid(value: Any, what: str) -> Optional[int]:
    """An incident histfig id: an int, a dict with an int ``hfid``,
    or None. Anything else degrades to None, never raises — the
    r8 incident hf fields arrive as ``incident_hfid`` compounds,
    and the probe used to stringify them as
    ``'<incident_hfid: 0x...>'``; one unreadable reference must
    never kill the whole justice section (live 2026-12-04: the
    first real crimes' incidents carried those strings and the
    strict int check dropped every crime event, attention item,
    and snapshot line)."""
    if value is None:
        return None
    if _is_int(value):
        return value
    if isinstance(value, dict):
        hfid = value.get("hfid")
        if _is_int(hfid):
            return hfid
    return None


def _opt_bool(value: Any, what: str) -> Optional[bool]:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ValueError(f"{what} must be a bool, got {value!r}")
    return value


def _opt_str(value: Any, what: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{what} must be a str, got {value!r}")
    return value


def _opt_flags(value: Any, what: str) -> Optional[dict[str, Any]]:
    """A flags bitfield dump (dict of bit name -> bool), or None."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a dict, got {value!r}")
    out: dict[str, Any] = {}
    for key, val in value.items():
        if not isinstance(key, str):
            raise ValueError(f"{what} keys must be strs, got {key!r}")
        out[key] = bool(val) if isinstance(val, bool) else val
    return out


def _validate_crime(crime: Any) -> dict[str, Any]:
    """One probe crime record, normalised. A crime without an int
    id is malformed (the probe always emits one); every other
    field degrades to None when absent, and raises when present
    with the wrong type — a half-read crime is never presented
    as whole."""
    crime = _require_dict(crime, "crime")
    crime_id = crime.get("id")
    if crime_id is None:
        raise ValueError("crime has no id")
    if not _is_int(crime_id):
        raise ValueError(f"crime id must be an int, got {crime_id!r}")
    witnesses = crime.get("witnesses")
    if witnesses is not None:
        _require_list(witnesses, f"crime {crime_id} witnesses")
        for w in witnesses:
            _require_dict(w, f"crime {crime_id} witness")
    punishment = crime.get("punishment")
    if punishment is not None:
        _require_dict(punishment, f"crime {crime_id} punishment")
    raw = crime.get("raw")
    if raw is not None:
        _require_dict(raw, f"crime {crime_id} raw")
    return {
        "id": crime_id,
        "mode": _opt_int(crime.get("mode"), f"crime {crime_id} mode"),
        "mode_name": _opt_str(crime.get("mode_name"),
                              f"crime {crime_id} mode_name"),
        "punishment": punishment,
        "criminal": _opt_int(crime.get("criminal"),
                             f"crime {crime_id} criminal"),
        "accused": _opt_int(crime.get("accused"),
                            f"crime {crime_id} accused"),
        "victim": _opt_int(crime.get("victim"),
                           f"crime {crime_id} victim"),
        "criminal_hf": _opt_int(crime.get("criminal_hf"),
                                f"crime {crime_id} criminal_hf"),
        "accused_hf": _opt_int(crime.get("accused_hf"),
                               f"crime {crime_id} accused_hf"),
        "victim_hf": _opt_int(crime.get("victim_hf"),
                              f"crime {crime_id} victim_hf"),
        "flags": _opt_flags(crime.get("flags"),
                            f"crime {crime_id} flags"),
        "incident_id": _opt_int(crime.get("incident_id"),
                                f"crime {crime_id} incident_id"),
        "event_year": _opt_int(crime.get("event_year"),
                               f"crime {crime_id} event_year"),
        "event_time": _opt_int(crime.get("event_time"),
                               f"crime {crime_id} event_time"),
        "discovered_year": _opt_int(crime.get("discovered_year"),
                                    f"crime {crime_id} discovered_year"),
        "discovered_time": _opt_int(crime.get("discovered_time"),
                                    f"crime {crime_id} discovered_time"),
        "site": _opt_int(crime.get("site"),
                         f"crime {crime_id} site"),
        "entity": _opt_int(crime.get("entity"),
                           f"crime {crime_id} entity"),
        "item_id": _opt_int(crime.get("item_id"),
                            f"crime {crime_id} item_id"),
        "witnesses": witnesses,
        "witness_count": _opt_count(
            crime.get("witness_count"),
            f"crime {crime_id} witness_count",
            shown=len(witnesses) if witnesses is not None else None),
        "agreement_id": _opt_int(crime.get("agreement_id"),
                                  f"crime {crime_id} agreement_id"),
        "raw": raw,
    }


def _validate_incident(incident: Any) -> dict[str, Any]:
    incident = _require_dict(incident, "incident")
    inc_id = incident.get("id")
    if inc_id is None:
        raise ValueError("incident has no id")
    if not _is_int(inc_id):
        raise ValueError(f"incident id must be an int, got {inc_id!r}")
    witnesses = incident.get("witnesses")
    if witnesses is not None:
        _require_list(witnesses, f"incident {inc_id} witnesses")
        for w in witnesses:
            if not _is_int(w):
                raise ValueError(
                    f"incident {inc_id} witness ids must be ints, "
                    f"got {w!r}")
    raw = incident.get("raw")
    if raw is not None:
        _require_dict(raw, f"incident {inc_id} raw")
    return {
        "id": inc_id,
        "type": _opt_int(incident.get("type"),
                         f"incident {inc_id} type"),
        "type_name": _opt_str(incident.get("type_name"),
                              f"incident {inc_id} type_name"),
        "witnesses": witnesses,
        "witness_count": _opt_count(
            incident.get("witness_count"),
            f"incident {inc_id} witness_count",
            shown=len(witnesses) if witnesses is not None else None),
        "last_witness_year": _opt_int(
            incident.get("last_witness_year"),
            f"incident {inc_id} last_witness_year"),
        "last_witness_year_tick": _opt_int(
            incident.get("last_witness_year_tick"),
            f"incident {inc_id} last_witness_year_tick"),
        "victim": _opt_int(incident.get("victim"),
                           f"incident {inc_id} victim"),
        "criminal": _opt_int(incident.get("criminal"),
                             f"incident {inc_id} criminal"),
        "victim_hf": _opt_hfid(incident.get("victim_hf"),
                               f"incident {inc_id} victim_hf"),
        "criminal_hf": _opt_hfid(incident.get("criminal_hf"),
                                 f"incident {inc_id} criminal_hf"),
        "victim_race": _opt_int(incident.get("victim_race"),
                                f"incident {inc_id} victim_race"),
        "victim_caste": _opt_int(incident.get("victim_caste"),
                                 f"incident {inc_id} victim_caste"),
        "criminal_race": _opt_int(incident.get("criminal_race"),
                                  f"incident {inc_id} criminal_race"),
        "criminal_caste": _opt_int(incident.get("criminal_caste"),
                                   f"incident {inc_id} criminal_caste"),
        "crime_id": _opt_int(incident.get("crime_id"),
                             f"incident {inc_id} crime_id"),
        "site": _opt_int(incident.get("site"),
                         f"incident {inc_id} site"),
        "entity": _opt_int(incident.get("entity"),
                           f"incident {inc_id} entity"),
        "event_year": _opt_int(incident.get("event_year"),
                               f"incident {inc_id} event_year"),
        "event_time": _opt_int(incident.get("event_time"),
                               f"incident {inc_id} event_time"),
        "flags": _opt_flags(incident.get("flags"),
                            f"incident {inc_id} flags"),
        "death_cause": _opt_int(incident.get("death_cause"),
                                f"incident {inc_id} death_cause"),
        "conflict_level": _opt_int(incident.get("conflict_level"),
                                   f"incident {inc_id} conflict_level"),
        "world_x": _opt_int(incident.get("world_x"),
                            f"incident {inc_id} world_x"),
        "world_y": _opt_int(incident.get("world_y"),
                            f"incident {inc_id} world_y"),
        "world_z": _opt_int(incident.get("world_z"),
                            f"incident {inc_id} world_z"),
        "raw": raw,
    }


def _validate_punishment(punishment: Any) -> dict[str, Any]:
    punishment = _require_dict(punishment, "punishment")
    victims = punishment.get("victims")
    if victims is not None:
        _require_list(victims, "punishment victims")
        for v in victims:
            if not _is_int(v):
                raise ValueError(
                    f"punishment victim ids must be ints, got {v!r}")
    raw = punishment.get("raw")
    if raw is not None:
        _require_dict(raw, "punishment raw")
    # Live p.beating is an INT counter, not a bool (0 at
    # sentencing, 10 during the beating phase, 2026-12-12
    # mandate-violation punishment). The strict bool validator
    # raised on it, dropping the whole justice section and the
    # punishment event with it. Accept a non-negative int,
    # normalised to bool (non-zero = beating phase); anything
    # else still raises.
    beating = punishment.get("beating")
    if _is_int(beating) and beating >= 0:
        beating = beating != 0
    return {
        "criminal": _opt_int(punishment.get("criminal"),
                             "punishment criminal"),
        "officer": _opt_int(punishment.get("officer"),
                            "punishment officer"),
        "beating": _opt_bool(beating, "punishment beating"),
        "hammer_strikes": _opt_int(punishment.get("hammer_strikes"),
                                   "punishment hammer_strikes"),
        "prison_counter": _opt_int(punishment.get("prison_counter"),
                                   "punishment prison_counter"),
        "time_to_assign": _opt_int(punishment.get("time_to_assign"),
                                   "punishment time_to_assign"),
        "chain": _opt_int(punishment.get("chain"),
                          "punishment chain"),
        "victims": victims,
        "victim_count": _opt_count(
            punishment.get("victim_count"),
            "punishment victim_count",
            shown=len(victims) if victims is not None else None),
        "raw": raw,
    }


def _validate_officers(officers: Any) -> dict[str, list[dict[str, Any]]]:
    """The probe's officers map: responsibility -> assignment list.
    Unknown responsibilities are kept (never dropped); a malformed
    entry raises."""
    if officers is None:
        return {}
    _require_dict(officers, "officers")
    out: dict[str, list[dict[str, Any]]] = {}
    for key, entries in officers.items():
        if not isinstance(key, str):
            raise ValueError(
                f"officers keys must be strs, got {key!r}")
        _require_list(entries, f"officers[{key}]")
        clean: list[dict[str, Any]] = []
        for entry in entries:
            _require_dict(entry, f"officers[{key}] entry")
            clean.append({
                "id": _opt_int(entry.get("id"),
                               f"officers[{key}] id"),
                "position_id": _opt_int(entry.get("position_id"),
                                        f"officers[{key}] position_id"),
                "histfig_id": _opt_int(entry.get("histfig_id"),
                                       f"officers[{key}] histfig_id"),
                "unit_id": _opt_int(entry.get("unit_id"),
                                    f"officers[{key}] unit_id"),
                "name": _opt_str(entry.get("name"),
                                 f"officers[{key}] name"),
            })
        out[key] = clean
    return out


_COUNT_FIELDS = (
    "crimes_total", "crimes_open_total", "crimes_shown",
    "incidents_total", "incidents_matched", "incidents_shown",
    "punishments_total", "punishments_shown",
)
_TRUNCATED_FIELDS = (
    "crimes_truncated", "incidents_truncated",
    "punishments_truncated",
)


def _validate_counts(counts: Any, *, crimes: int, incidents: int,
                     punishments: int,
                     open_shown: int = 0) -> dict[str, Any]:
    """The bounded probe's ``counts`` block, normalised.

    Absent (an older collect, whose lists were complete):
    synthesised from the shown lists, nothing truncated.
    Present: every total/shown field must be a non-negative
    int, the shown counts must match the lists actually
    carried, totals must cover the shown counts, and the
    truncation flags must agree with total-vs-shown — a counts
    block that contradicts its own lists is malformed, never
    presented as the bound it claims to be."""
    shown = {"crimes_shown": crimes,
             "incidents_shown": incidents,
             "punishments_shown": punishments}
    if counts is None:
        out = {field: 0 for field in _COUNT_FIELDS}
        out.update({
            "crimes_total": crimes,
            "crimes_open_total": open_shown,
            "crimes_shown": crimes,
            "incidents_total": incidents,
            "incidents_matched": incidents,
            "incidents_shown": incidents,
            "punishments_total": punishments,
            "punishments_shown": punishments,
        })
        out.update({field: False for field in _TRUNCATED_FIELDS})
        return out
    _require_dict(counts, "justice.counts")
    out = {}
    for field in _COUNT_FIELDS:
        value = counts.get(field)
        if not _is_int(value) or value < 0:
            raise ValueError(
                f"justice.counts.{field} must be a non-negative "
                f"int, got {value!r}")
        out[field] = value
    for field, carried in shown.items():
        if out[field] != carried:
            raise ValueError(
                f"justice.counts.{field} {out[field]} does not "
                f"match the {carried} records carried")
    pairs = (("crimes_total", "crimes_shown"),
             ("incidents_total", "incidents_shown"),
             ("incidents_matched", "incidents_shown"),
             ("incidents_total", "incidents_matched"),
             ("punishments_total", "punishments_shown"),
             ("crimes_total", "crimes_open_total"))
    for total, part in pairs:
        if out[total] < out[part]:
            raise ValueError(
                f"justice.counts.{total} {out[total]} is below "
                f"{part} {out[part]}")
    if out["crimes_open_total"] < open_shown:
        raise ValueError(
            f"justice.counts.crimes_open_total "
            f"{out['crimes_open_total']} is below the "
            f"{open_shown} open crimes carried")
    expected = {
        "crimes_truncated":
            out["crimes_shown"] < out["crimes_total"],
        "incidents_truncated":
            out["incidents_shown"] < out["incidents_total"],
        "punishments_truncated":
            out["punishments_shown"] < out["punishments_total"],
    }
    for field in _TRUNCATED_FIELDS:
        value = counts.get(field)
        if not isinstance(value, bool):
            raise ValueError(
                f"justice.counts.{field} must be a bool, "
                f"got {value!r}")
        if value is not expected[field]:
            raise ValueError(
                f"justice.counts.{field} {value} contradicts "
                f"its totals (expected {expected[field]})")
        out[field] = value
    return out


def parse_justice_probe(raw: Any) -> dict[str, Any]:
    """Parse the ``probe_justice.lua`` output into a normalised
    ``justice`` section.

    ``raw`` is the decoded JSON object the probe prints
    (``{"ok": True, "section": "justice", "justice": {...}}``), a
    JSON string holding one, or the nested observe-section value
    (no ``ok`` key — treated as ok when the crimes list is
    present, the parse_burrow_dump pattern). An empty crimes list
    is valid (no crimes recorded); an empty punishments list is
    valid (no active sentences). ``ok: False`` or any malformed
    shape raises ValueError/TypeError loudly — a half-read justice
    state is never presented as whole. (The malformed-input rule
    applies to this Lua consumer too.)
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"justice probe is not valid JSON: "
                             f"{exc}") from exc
    if not isinstance(raw, dict):
        raise TypeError("justice probe must be a JSON object, got "
                        f"{type(raw).__name__}")
    if "ok" in raw and not raw["ok"]:
        raise ValueError("justice probe failed: "
                         f"{raw.get('error', 'ok is not true')!r}")
    section = raw.get("justice", raw)
    if not isinstance(section, dict):
        raise TypeError("justice probe section must be a dict, got "
                        f"{type(section).__name__}")
    crimes = section.get("crimes")
    if crimes is None:
        raise ValueError("justice probe section has no crimes list")
    crimes = _require_list(crimes, "justice.crimes")
    incidents = section.get("incidents")
    if incidents is None:
        raise ValueError("justice probe section has no incidents list")
    incidents = _require_list(incidents, "justice.incidents")
    punishments = section.get("punishments")
    if punishments is None:
        raise ValueError(
            "justice probe section has no punishments list")
    punishments = _require_list(punishments, "justice.punishments")
    guard = section.get("guard")
    if guard is not None:
        _require_dict(guard, "justice.guard")
    crimes = [_validate_crime(c) for c in crimes]
    incidents = [_validate_incident(i) for i in incidents]
    punishments = [_validate_punishment(p) for p in punishments]
    counts = _validate_counts(
        section.get("counts"), crimes=len(crimes),
        incidents=len(incidents), punishments=len(punishments),
        open_shown=sum(1 for c in crimes if crime_is_open(c)))
    return {
        "justice_active": _opt_bool(section.get("justice_active"),
                                    "justice.justice_active"),
        "crimes": crimes,
        "incidents": incidents,
        "punishments": punishments,
        "officers": _validate_officers(section.get("officers")),
        "guard": guard,
        "counts": counts,
    }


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

    This is classification, not detection from the probe: cases
    come from the caller in the justice-screen shape (wiki crime
    names). Detection from the game state is
    :func:`detect_new_crimes` over the probe's crime records. An
    empty case list means "no cases supplied", never "no crimes
    happened".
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


def crime_mode_name(mode: Any) -> Optional[str]:
    """The name for a probe crime's raw mode number, or None.

    Only live names (CRIME_MODE_NAMES) are ever named: the r8
    enum values, plus the justice screen's own label for mode 5.
    A mode outside it — the fortress crimes' numbers, still
    unmapped — stays None with the raw number reported alongside,
    never a guessed name from the df-structures master list."""
    if mode is None:
        return None
    if not _is_int(mode):
        raise ValueError(f"crime mode must be an int, got {mode!r}")
    return CRIME_MODE_NAMES.get(mode)


def _crime_flag(crime: dict[str, Any],
                name: str) -> Optional[bool]:
    """One boolean crime flag, or None when unknown. A present
    non-bool value is malformed, never coerced."""
    flags = crime.get("flags")
    if flags is None:
        return None
    if not isinstance(flags, dict):
        raise ValueError(
            f"crime {crime.get('id')} flags must be a dict, "
            f"got {flags!r}")
    value = flags.get(name)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ValueError(
            f"crime {crime.get('id')} {name} must be a bool, "
            f"got {value!r}")
    return value


def _crime_needs_trial(crime: dict[str, Any]) -> Optional[bool]:
    """The crime's ``needs_trial`` flag: True when the player must
    choose whom to convict, False when the struct says otherwise,
    None when the flags are unknown. A case with needs_trial is a
    decision owed to the PLAYER, never the model — but only once
    the crime is discovered (see crime_discovered)."""
    return _crime_flag(crime, "needs_trial")


def crime_discovered(crime: dict[str, Any]) -> Optional[bool]:
    """The crime's ``discovered`` flag. Live 2026-12-12 (scratch):
    a tantrum crime against a cat sat in crimes.all with
    discovered False, 0 witnesses and discovered_time -1 for
    ~18k ticks — recorded by the game, never reported, so there
    is no case on the justice screen to convict. Surfacing it as
    "awaiting player conviction" was wrong; the flag rides every
    record/summary so callers can say so. None = unknown."""
    return _crime_flag(crime, "discovered")


def crime_sentenced(crime: dict[str, Any]) -> Optional[bool]:
    """The crime's ``sentenced`` flag (None = unknown). The
    punishment struct carries a prospective sentence before
    sentencing; only this flag makes "sentenced to ..." true."""
    return _crime_flag(crime, "sentenced")


def crime_is_open(crime: dict[str, Any]) -> bool:
    """True when the crime is not yet sentenced. A crime whose
    flags are unknown counts as open — the harness must surface
    it, not assume it closed."""
    flags = crime.get("flags")
    if flags is None:
        return True
    if not isinstance(flags, dict):
        raise ValueError(
            f"crime {crime.get('id')} flags must be a dict, "
            f"got {flags!r}")
    return flags.get("sentenced") is not True


def detect_new_crimes(prev_crimes: Any,
                      curr_crimes: Any) -> list[dict[str, Any]]:
    """New crimes in ``curr_crimes`` that were not in
    ``prev_crimes`` (probe crime records, by id). Edge-triggered:
    a crime already present at the baseline fires nothing. Each
    record carries the mode as a raw number + name only when the
    live map knows it, criminal / accused / victim unit ids,
    the ``needs_trial`` flag, the discovered date, and the witness
    count. Unknown is None, never a guessed name or mode."""
    prev_crimes = _require_list(prev_crimes, "prev_crimes")
    curr_crimes = _require_list(curr_crimes, "curr_crimes")
    prev_ids = set()
    for crime in prev_crimes:
        prev_ids.add(_validate_crime(crime)["id"])
    new: list[dict[str, Any]] = []
    for crime in curr_crimes:
        crime = _validate_crime(crime)
        if crime["id"] in prev_ids:
            continue
        witnesses = crime.get("witnesses") or []
        new.append({
            "id": crime["id"],
            "mode": crime["mode"],
            "mode_name": crime_mode_name(crime["mode"]),
            "criminal": crime["criminal"],
            "accused": crime["accused"],
            "victim": crime["victim"],
            "needs_trial": _crime_needs_trial(crime),
            "discovered": crime_discovered(crime),
            "sentenced": crime_sentenced(crime),
            "open": crime_is_open(crime),
            "discovered_year": crime["discovered_year"],
            "discovered_time": crime["discovered_time"],
            "event_year": crime["event_year"],
            "event_time": crime["event_time"],
            "incident_id": crime["incident_id"],
            # The bounded probe caps the witness list; the
            # true total rides in witness_count when present.
            "witnesses": crime.get("witness_count")
            if crime.get("witness_count") is not None
            else len(witnesses),
            "item_id": crime["item_id"],
        })
    return new


def _citizen_name(citizens: list[dict[str, Any]],
                  unit_id: Optional[int]) -> Optional[str]:
    """A citizen's name by unit id, or None when the unit is not
    a citizen on the fort — a suspect the fort has never seen is
    reported as such, never matched to the nearest name."""
    if unit_id is None:
        return None
    for citizen in citizens:
        if isinstance(citizen, dict) and citizen.get("id") == unit_id:
            name = citizen.get("name")
            return name if isinstance(name, str) else None
    return None


def summarize_case(crime: Any, incidents: Any,
                   citizens: Any) -> dict[str, Any]:
    """One case in plain words: what happened (mode), who is
    accused, who was hurt, who reported it, whether it needs the
    player's conviction, and what punishment the struct already
    carries. Unknown is None, never a guessed name or mode.
    ``crime`` is a probe crime record; ``incidents`` is the probe
    incident list (the linked Crime incident, when one exists);
    ``citizens`` is the citizens list for name resolution."""
    crime = _validate_crime(crime)
    incidents = _require_list(incidents, "incidents")
    citizens = _require_list(citizens, "citizens")
    for incident in incidents:
        _require_dict(incident, "incident")
    mode = crime["mode"]
    mode_name = crime_mode_name(mode)
    if mode_name is not None:
        what = mode_name
    elif mode is not None:
        what = f"crime of unknown kind (mode {mode})"
    else:
        what = "crime of unknown kind (mode unknown)"
    accused_id = crime["criminal"]
    if accused_id is None:
        accused_id = crime["accused"]
    victim_id = crime["victim"]
    witnesses = crime.get("witnesses") or []
    witness_ids = [w.get("witness_id") for w in witnesses
                   if isinstance(w, dict)
                   and _is_int(w.get("witness_id"))]
    linked: Optional[dict[str, Any]] = None
    for incident in incidents:
        if incident.get("id") == crime["incident_id"]:
            linked = incident
            break
        if incident.get("crime_id") == crime["id"]:
            linked = incident
            break
    if linked is not None:
        for wid in linked.get("witnesses") or []:
            if _is_int(wid) and wid not in witness_ids:
                witness_ids.append(wid)
    witness_names = [_citizen_name(citizens, wid)
                     for wid in witness_ids]
    punishment = crime.get("punishment")
    sentence: Optional[dict[str, Any]] = None
    if isinstance(punishment, dict):
        sentence = {
            "hammerstrikes": punishment.get("hammerstrikes"),
            "prison_time": punishment.get("prison_time"),
        }
        flags = punishment.get("flags")
        if isinstance(flags, dict):
            sentence["flags"] = flags
    if victim_id is None and linked is not None:
        # The r8 crime struct carries no victim unit id (only
        # victim_hf); the linked incident is the case record and
        # names the victim unit (live 2026-12-04: case 0's victim
        # is incident 0's victim 1714, the crime struct's own
        # victim is None).
        linked_victim = linked.get("victim")
        if _is_int(linked_victim) and linked_victim >= 0:
            victim_id = linked_victim
    if victim_id is None:
        # No linked incident victim: resolve the crime's
        # victim_hf against the citizens' histfig ids.
        victim_hf = crime.get("victim_hf")
        if _is_int(victim_hf):
            for citizen in citizens:
                if (isinstance(citizen, dict)
                        and citizen.get("histfig_id") == victim_hf
                        and _is_int(citizen.get("id"))):
                    victim_id = citizen["id"]
                    break
    accused_name = _citizen_name(citizens, accused_id)
    victim_name = _citizen_name(citizens, victim_id)
    # The bounded probe caps witness lists at 20; the true
    # totals ride in witness_count. The union of shown ids is
    # a floor, each side's total is a floor — the count shown
    # is the largest floor, marked "+" when a cap hid any.
    witness_floor = len(witness_ids)
    witnesses_truncated = False
    for total in (crime.get("witness_count"),
                  linked.get("witness_count")
                  if linked is not None else None):
        if _is_int(total):
            witness_floor = max(witness_floor, total)
    if _is_int(crime.get("witness_count")) and \
            crime["witness_count"] > len(witnesses):
        witnesses_truncated = True
    if linked is not None and _is_int(linked.get("witness_count")) \
            and linked["witness_count"] > len(
                linked.get("witnesses") or []):
        witnesses_truncated = True
    discovered = crime_discovered(crime)
    sentenced = crime_sentenced(crime)
    # The punishment struct carries the prospective sentence
    # from creation (live mode-5 crimes carry prison_time 1
    # while needs_trial and unsentenced): "sentenced to" is
    # only true once the sentenced flag flips.
    sentence_bits = []
    if sentence and sentence.get("hammerstrikes"):
        sentence_bits.append(
            f"{sentence['hammerstrikes']} hammerstrikes")
    if sentence and sentence.get("prison_time"):
        sentence_bits.append(
            f"{sentence['prison_time']} month(s) in prison")
    sentence_text = ""
    if sentence_bits:
        label = "sentenced to" if sentenced \
            else "prospective sentence:"
        sentence_text = f"; {label} " + " and ".join(sentence_bits)
    if discovered is False:
        # Recorded but never reported (live 2026-12-12): no
        # justice-screen case exists yet, so neither a player
        # conviction nor a sentence can be acted on.
        status_text = ("; not yet discovered/reported — no case "
                       "to convict until a witness reports it")
    elif _crime_needs_trial(crime) and not sentenced:
        status_text = "; needs the player's conviction"
    else:
        status_text = ""
    summary = (
        f"Case {crime['id']}: {what} — accused "
        f"{accused_name or ('unit ' + str(accused_id) if accused_id is not None else 'unknown')}"
        f", victim "
        f"{victim_name or ('unit ' + str(victim_id) if victim_id is not None else 'unknown')}"
        f", {witness_floor}{'+' if witnesses_truncated else ''} "
        f"witness(es)"
        + status_text
        + sentence_text)
    return {
        "id": crime["id"],
        "mode": mode,
        "mode_name": mode_name,
        "what": what,
        "accused_id": accused_id,
        "accused_name": accused_name,
        "victim_id": victim_id,
        "victim_name": victim_name,
        "witness_ids": witness_ids,
        "witness_names": witness_names,
        "witness_count": witness_floor,
        "witnesses_truncated": witnesses_truncated,
        "needs_trial": _crime_needs_trial(crime),
        "discovered": discovered,
        "sentenced": sentenced,
        "open": crime_is_open(crime),
        "punishment": sentence,
        "incident_id": crime["incident_id"],
        "linked_incident_type": linked.get("type")
        if linked is not None else None,
        "discovered_year": crime["discovered_year"],
        "discovered_time": crime["discovered_time"],
        "summary": summary,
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


def occupied_from_punishments(punishments: Any) -> dict[int, int]:
    """Restraint occupancy derived from the ACTIVE sentences queue:
    a punishment whose ``chain`` field names a restraint building
    occupies it (the chain is assigned to that sentence — it is
    not free for another). A restraint no punishment names is
    free. This is a derivation from the probe, not a guess: the
    harness cannot read who is chained any other way."""
    occupied: dict[int, int] = {}
    for punishment in punishments:
        if not isinstance(punishment, dict):
            continue
        chain = punishment.get("chain")
        criminal = punishment.get("criminal")
        if _is_int(chain) and _is_int(criminal):
            occupied[chain] = criminal
    return occupied


def punishment_readiness(punishments: Any,
                         jail: Any = None) -> dict[str, Any]:
    """Readiness of the ACTIVE sentences queue (``ui.punishments``).

    For each active punishment: the officer, the sentence (beats /
    hammerstrikes / prison counter), the restraint building id when
    ``chain`` is set, and whether the sentence will DOWNGRADE
    (no jail -> beating; hammering with no free chain -> beating —
    hammering needs a CHAIN, a cage cannot be used, Bug:5172). A
    downgrade is SURFACED, never silently accepted. ``jail`` is
    the :func:`jail_inventory` / :func:`assess_jail` result, or
    None when the jail state is unknown; an unknown jail never
    silently downgrades anything, it reports the sentence as
    conditional."""
    punishments = _require_list(punishments, "punishments")
    if jail is not None:
        _require_dict(jail, "jail")
    free = jail.get("free_restraints") if jail is not None else None
    free_chains: Optional[int] = None
    if jail is not None and isinstance(jail.get("cells"), list):
        cells = jail["cells"]
        if all(isinstance(c, dict)
               and "occupied_by" in c for c in cells):
            free_chains = sum(
                1 for c in cells
                if c.get("kind") == "chain"
                and c.get("occupied_by") is None
                and c.get("designated") is not False)
    rows: list[dict[str, Any]] = []
    downgrades = 0
    for punishment in punishments:
        punishment = _validate_punishment(punishment)
        hammer = punishment["hammer_strikes"] or 0
        prison = punishment["prison_counter"] or 0
        beating = punishment["beating"] is True
        if beating:
            sentence = "beating"
        elif hammer:
            sentence = "hammering"
        elif prison:
            sentence = "imprisonment"
        else:
            sentence = "unknown"
        downgrades_to: Optional[str] = None
        missing: Optional[str] = None
        reason: Optional[str] = None
        if sentence == "imprisonment" and free is not None \
                and free == 0:
            downgrades_to = "beating"
            missing = "jail cells"
            reason = ("no free restraints: the guard downgrades "
                      "imprisonment to a beating")
        elif sentence == "hammering" and free_chains is not None \
                and free_chains == 0:
            downgrades_to = "beating"
            missing = "a free chain"
            reason = ("no free chain: the hammerer downgrades "
                      "hammering to a beating (hammering needs a "
                      "CHAIN; a cage cannot be used, Bug:5172)")
        elif sentence in ("imprisonment", "hammering") \
                and free is None:
            reason = ("jail state unknown: the sentence cannot be "
                      "carried out until a free restraint is known")
        if downgrades_to is not None:
            downgrades += 1
        rows.append({
            "criminal": punishment["criminal"],
            "officer": punishment["officer"],
            "sentence": sentence,
            "beating": beating,
            "hammer_strikes": punishment["hammer_strikes"],
            "prison_counter": punishment["prison_counter"],
            "time_to_assign": punishment["time_to_assign"],
            "chain": punishment["chain"],
            "victims": punishment["victims"],
            "downgrades_to": downgrades_to,
            "missing": missing,
            "reason": reason,
        })
    return {"punishments": rows, "active": len(rows),
            "downgrades": downgrades}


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

    ``buildings`` is ``state["buildings"]["list"]``. A restraint
    with ``is_room`` AND ``justice`` both True is a designated
    jail cell (r2-16-dungeon live); either False is not
    counted; either absent (old collect) is unknown. A Cage
    must also be metal (``is_metal`` True) to be eligible — a
    wooden cage with both bits downgraded live; a Chain of any
    material is eligible (rope jailed live).
    ``zones`` is a legacy optional list of dungeon-zone records
    (the 50.x form; kept for caller compatibility, it no longer
    decides presence when designated cells are read).
    ``occupied`` is an optional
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
        for _field in ("is_room", "justice", "is_metal"):
            _val = cell.get(_field)
            if _val is not None and not isinstance(_val, bool):
                raise ValueError(
                    f"restraint {cell_id} {_field} must be a bool, "
                    f"got {_val!r}")
        is_room = cell.get("is_room")
        justice_flag = cell.get("justice")
        if is_room is None or justice_flag is None:
            designated: Optional[bool] = None
        else:
            designated = is_room and justice_flag
        if kind == "Chain":
            eligible: Optional[bool] = True
        else:
            eligible = cell.get("is_metal")
        row: dict[str, Any] = {
            "id": cell_id,
            "kind": "chain" if kind == "Chain" else "cage",
            "pos": [cell.get("x1"), cell.get("y1"), cell.get("z")],
            "occupied_by": None,
            "designated": designated,
            "eligible": eligible,
            "room_desc": cell.get("room_desc")
            if isinstance(cell.get("room_desc"), str) else None,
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

    designated = sum(1 for row in cell_rows
                     if row["designated"] is True
                     and row["eligible"] is not False)
    undesignated = [row["id"] for row in cell_rows
                    if row["designated"] is False
                    and row["eligible"] is not False]
    ineligible = [row["id"] for row in cell_rows
                  if row["eligible"] is False]
    if designated:
        dungeon_present = True
    free: Optional[int] = None
    if occupied is not None:
        free = sum(1 for row in cell_rows
                   if row["occupied_by"] is None
                   and row["designated"] is not False
                   and row["eligible"] is not False)
    missing: Optional[int] = None
    if requested is not None:
        # Undesignated/ineligible restraints hold nobody, so
        # they do not meet the request; unknown-designation
        # ones count as before (old collect).
        usable = len(cells) - len(undesignated) - len(ineligible)
        missing = max(0, requested - usable)
    return {
        "dungeon_present": dungeon_present,
        "dungeon_rect": dungeon_rect,
        "designated_cells": designated,
        "undesignated": undesignated,
        "ineligible": ineligible,
        "restraints": len(cells),
        "chains": len(chains),
        "cages": len(cages),
        "requested": requested,
        "missing": missing,
        "free_restraints": free,
        "cells": cell_rows,
    }


def jail_inventory(buildings: Any,
                   zones: Any = None,
                   *,
                   citizens: Any = None,
                   occupied: Any = None) -> dict[str, Any]:
    """The jail inventory over the probe's buildings list (the
    design-doc function): Chain / Cage counts, designated jail
    cells vs undesignated restraints, occupied vs free, and the
    requested count (~population/10, labelled as the wiki rule,
    not a game read-back).

    ``inside_dungeon`` is the designated eligible-cell count
    (47.05: is_room + flags.justice, metal cage) when the
    buildings carry the designation fields — or 0 when there
    are no restraints at all. On an old collect whose
    restraints carry no designation fields it stays None
    (unknown, never guessed).
    """
    result = assess_jail(buildings, zones, citizens=citizens,
                         occupied=occupied)
    cells = result["cells"]
    if not cells:
        result["inside_dungeon"] = 0
        result["inside_dungeon_reason"] = (
            "no Chain/Cage restraints built, so no jail cells")
    elif any(row["designated"] is not None for row in cells):
        result["inside_dungeon"] = result["designated_cells"]
        result["inside_dungeon_reason"] = (
            "designated eligible jail cells (is_room + justice "
            "restraints, metal cage); undesignated/ineligible "
            "restraints hold nobody")
    else:
        result["inside_dungeon"] = None
        result["inside_dungeon_reason"] = (
            "unknown: this collect carries no is_room/justice "
            "fields on restraints (old buildings probe)")
    result["requested_rule"] = (
        "approximately one tenth of the population (wiki rule, "
        "not a game read-back: the requested number is UI state)")
    return result


def plan_jail(pos: tuple[int, int, int], width: int, height: int, *,
              restraints: int, restraint_type: str = "chain") -> dict[str, Any]:
    """Plan a jail: restraints plus their designation.

    In 0.47.05 there is no dungeon zone to create (that is the
    50.x form; a raw-96 civzone was never honoured, r2-16-rest):
    build each Chain/Cage (build_furniture) and designate it a
    jail cell (designate_jail: is_room + flags.justice; a Cage
    must be metal, a rope Chain works). Returns the restraint
    build orders with materials and the designate step. A
    restraint count below 1 is refused: a jail with no
    restraints holds nobody (presumed). ``pos``/``width``/``height`` bound
    the jail area the restraints are placed in.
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
    return {
        "area": {"pos": list(pos), "width": width, "height": height},
        "designate": {
            "action": "designate_jail",
            "per_restraint": True,
            "note": ("designate each built Chain/Cage as a jail "
                     "cell (is_room + flags.justice, live-proven "
                     "r2-16-dungeon; cage must be metal); an "
                     "undesignated restraint is not counted"),
        },
        "restraints": builds,
        "amenities": ("place a bed, a table, and a chair within one "
                      "tile of each chain, plus food and drink "
                      "stockpiles beside it, so chained prisoners "
                      "can eat, drink, sleep, and admire furniture"),
    }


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


def mandate_key(mandate: Any) -> str:
    """A stable key for one mandate (event dedup).

    The live mandate struct has NO id (proven 2026-12-12,
    r2-16-rest), so identity is the mandate's fixed fields:
    issuer, mode, item, material, amounts total, timeout limit.
    The volatile fields (timeout_counter, amount_remaining) are
    EXCLUDED — the old whole-record key changed every poll as
    the counter ticked, so the mandate / mandate_expiring events
    re-fired on every collect for the mandate's whole life.
    """
    if isinstance(mandate, dict):
        mid = mandate.get("id")
        if mid is not None:
            return f"mandate:{mid}"
        identity = {
            k: mandate.get(k) for k in (
                "unit_id", "mode", "item_type", "item_subtype",
                "mat_type", "mat_index", "amount_total",
                "timeout_limit", "punish_multiple")}
        return "mandate:%s" % json.dumps(identity, sort_keys=True,
                                         default=str)
    return "mandate:%s" % json.dumps(mandate, sort_keys=True,
                                     default=str)


def _mandate_key(mandate: Any) -> str:
    return mandate_key(mandate)


def mandate_watch(mandates: Any, *,
                  expiring_fraction: Any = MANDATE_EXPIRING_FRACTION
                  ) -> list[dict[str, Any]]:
    """Per-mandate watch over the mandates list (``state["mandates"]``,
    the mandates.lua generic dumps): what is wanted, amount
    remaining, time left from ``timeout_counter`` / ``timeout_limit``,
    and the punishment the mandate carries.

    The counter counts once per 10 frames, so ticks left is
    (limit - counter) * 10 — the conversion is stated in the
    output, not hidden. A mandate is ``expiring`` when the
    fraction of its timeout left is at or below
    ``expiring_fraction`` (default the final quarter — the
    module's rule, stated in the output, not the game's: the game
    gives no warning of its own). An expiring unfulfilled mandate
    is a warning, never an auto-order: fulfilling it is the
    model's call. A mandate with no timeout limit has unknown
    time left, never a guessed deadline; an int mode is named
    only where live-proven (0 = Export, 2026-12-12) and reported
    raw otherwise. The live record's item_type/item_subtype are
    ints — the names ride item_type_name / item_subtype_id from
    mandates.lua."""
    mandates = _require_list(mandates, "mandates")
    if isinstance(expiring_fraction, bool) \
            or not isinstance(expiring_fraction, (int, float)):
        raise ValueError(
            "expiring_fraction must be a number, got "
            f"{expiring_fraction!r}")
    if not 0 < expiring_fraction < 1:
        raise ValueError(
            "expiring_fraction must be between 0 and 1, got "
            f"{expiring_fraction!r}")
    out: list[dict[str, Any]] = []
    for mandate in mandates:
        mandate = _require_dict(mandate, "mandate")
        mode = mandate.get("mode")
        if isinstance(mode, str):
            mode_name: Optional[str] = mode
        elif _is_int(mode):
            mode_name = MANDATE_MODE_BY_INT.get(mode)
        else:
            mode_name = None
        amount_total = _opt_int(mandate.get("amount_total"),
                                "mandate amount_total")
        amount_remaining = _opt_int(mandate.get("amount_remaining"),
                                    "mandate amount_remaining")
        timeout_counter = _opt_int(mandate.get("timeout_counter"),
                                   "mandate timeout_counter")
        timeout_limit = _opt_int(mandate.get("timeout_limit"),
                                 "mandate timeout_limit")
        fraction_left: Optional[float] = None
        ticks_left: Optional[int] = None
        if timeout_counter is not None and timeout_limit is not None \
                and timeout_limit > 0:
            fraction_left = max(
                0.0, (timeout_limit - timeout_counter) / timeout_limit)
            ticks_left = max(0, (timeout_limit - timeout_counter) * 10)
        expiring = fraction_left is not None \
            and fraction_left <= expiring_fraction
        item_type = mandate.get("item_type")
        item_subtype = mandate.get("item_subtype")
        item_type_name = mandate.get("item_type_name")
        item_subtype_id = mandate.get("item_subtype_id")
        if isinstance(item_type_name, str) and item_type_name:
            item = item_type_name
            if isinstance(item_subtype_id, str) and item_subtype_id:
                item += f" ({item_subtype_id})"
        elif isinstance(item_type, str) and item_type:
            item = item_type
            if isinstance(item_subtype, str) and item_subtype:
                item += f" ({item_subtype})"
        else:
            item = None
        punishment = mandate.get("punishment")
        sentence: Optional[dict[str, Any]] = None
        if isinstance(punishment, dict):
            sentence = {
                "hammerstrikes": punishment.get("hammerstrikes"),
                "prison_time": punishment.get("prison_time"),
                "give_beating": punishment.get("give_beating"),
            }
        out.append({
            "key": _mandate_key(mandate),
            "id": mandate.get("id"),
            "unit_id": mandate.get("unit_id")
            if _is_int(mandate.get("unit_id")) else None,
            "mode": mode,
            "mode_name": mode_name,
            "item": item,
            "item_type": item_type_name
            if isinstance(item_type_name, str)
            else item_type if isinstance(item_type, str) else None,
            "item_subtype": item_subtype_id
            if isinstance(item_subtype_id, str)
            else item_subtype
            if isinstance(item_subtype, str) else None,
            "mat_type": mandate.get("mat_type"),
            "mat_index": mandate.get("mat_index"),
            "amount_total": amount_total,
            "amount_remaining": amount_remaining,
            "timeout_counter": timeout_counter,
            "timeout_limit": timeout_limit,
            "fraction_left": fraction_left,
            "ticks_left": ticks_left,
            "ticks_left_rule": ("timeout counts once per 10 frames; "
                                "ticks left = (limit - counter) * 10")
            if ticks_left is not None else None,
            "expiring": expiring,
            "punishment": sentence,
        })
    return out


def justice_event(prev_state: Any, curr_state: Any, *,
                  tick: Any = None) -> list[dict[str, Any]]:
    """Justice event records for a state transition, else [].

    ``prev_state`` / ``curr_state`` are observe states
    (``state["justice"]`` for crimes/punishments,
    ``state["mandates"]`` for mandates). A ``{"kind": "crime"}``
    record fires on a new crime, a ``{"kind": "punishment"}``
    record on a new active punishment, and a
    ``{"kind": "mandate_expiring"}`` record when a mandate crosses
    into its final stretch (expiring now, not expiring before).
    Edge-triggered: a persisting crime / punishment / expiring
    mandate does not re-fire. A crime already present at the
    baseline fires nothing. Malformed justice sections degrade
    to no events (the detector must never die on a bad section);
    a malformed mandates list degrades the same way.

    Bounded-probe windows (justice-probe-timeout): the shown
    crimes are the last open + last recent, so when the open
    backlog shrinks an older open crime can RE-ENTER the shown
    window without being new. When the previous section was
    crimes-truncated, a "new" crime whose id is not above every
    previously shown id is that re-entry, not a new crime, and
    is suppressed (crime ids are allocated in creation order —
    first live crime id 0 — and the recent window always shows
    the newest crimes, so a genuinely new crime's id exceeds
    the previous maximum). Punishments carry no id, so when the
    previous queue was punishments-truncated a re-entering
    sentence is indistinguishable from a new one and punishment
    events are suppressed for that transition; the truncation
    itself is surfaced by attention/snapshot instead."""
    if tick is not None and not _is_int(tick):
        raise ValueError(f"tick must be an int, got {tick!r}")
    events: list[dict[str, Any]] = []
    prev_state = prev_state if isinstance(prev_state, dict) else {}
    curr_state = curr_state if isinstance(curr_state, dict) else {}

    def _section(state: dict[str, Any]) -> dict[str, Any]:
        section = state.get("justice")
        if not isinstance(section, dict):
            return {"crimes": [], "punishments": [], "counts": {}}
        try:
            return parse_justice_probe(section)
        except (ValueError, TypeError):
            return {"crimes": [], "punishments": [], "counts": {}}

    prev_section = _section(prev_state)
    curr_section = _section(curr_state)
    prev_crimes = prev_section["crimes"]
    prev_counts = prev_section.get("counts") or {}
    # Re-entry guard (see docstring): only when the previous
    # window was truncated can an old crime look new.
    prev_max_id = None
    if prev_counts.get("crimes_truncated") and prev_crimes:
        prev_max_id = max(c["id"] for c in prev_crimes)
    for new in detect_new_crimes(prev_crimes,
                                 curr_section["crimes"]):
        if prev_max_id is not None and new["id"] <= prev_max_id:
            continue
        record: dict[str, Any] = {"kind": "crime"}
        record.update(new)
        if tick is not None:
            record["tick"] = tick
        events.append(record)
    # Identity excludes prison_counter: it counts down as the
    # sentence progresses (live 3360 -> 0, 2026-12-12) and
    # including it re-fired the punishment event mid-sentence.
    prev_pun = {(p.get("criminal"), p.get("officer"),
                 p.get("hammer_strikes"),
                 tuple(p.get("victims") or ()))
                for p in prev_section["punishments"]}
    # No punishment id exists, so a sentence re-entering a
    # previously truncated queue cannot be told from a new
    # one: suppress punishment events for that transition.
    pun_suppressed = bool(prev_counts.get("punishments_truncated"))
    for punishment in curr_section["punishments"]:
        if pun_suppressed:
            break
        key = (punishment.get("criminal"), punishment.get("officer"),
               punishment.get("hammer_strikes"),
               tuple(punishment.get("victims") or ()))
        if key in prev_pun:
            continue
        record = {"kind": "punishment"}
        record.update(punishment)
        if tick is not None:
            record["tick"] = tick
        events.append(record)
    try:
        prev_mandates = mandate_watch(prev_state.get("mandates") or [])
    except (ValueError, TypeError):
        prev_mandates = []
    try:
        curr_mandates = mandate_watch(curr_state.get("mandates") or [])
    except (ValueError, TypeError):
        curr_mandates = []
    prev_expiring = {m["key"] for m in prev_mandates if m["expiring"]}
    for mandate in curr_mandates:
        if not mandate["expiring"]:
            continue
        if mandate["key"] in prev_expiring:
            continue
        record = {"kind": "mandate_expiring"}
        record.update(mandate)
        if tick is not None:
            record["tick"] = tick
        events.append(record)
    return events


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


def justice_snapshot_lines(state: Any, *, limit: int = 3,
                           ) -> list[str]:
    """Snapshot lines for the model: exceptions only, capped.

    ``state`` is the observe state (``justice`` section,
    ``units.citizens``, ``buildings.list``, ``mandates``). One line
    per open case / active punishment / expiring mandate, plus a
    jail-shortfall line and a no-sheriff line when they apply —
    capped at ``limit`` (default 3) so justice never floods the
    snapshot. Zero lines when there is no open case, no active
    punishment, no expiring mandate, no jail shortfall, and a
    sheriff or captain known. A missing or malformed justice
    section degrades to no lines, never a crash; a malformed
    mandates list degrades the same way."""
    state = _require_dict(state, "state")
    if not _is_int(limit) or limit < 1:
        raise ValueError(f"limit must be a positive int, got {limit!r}")
    try:
        section = parse_justice_probe(state.get("justice") or {})
    except (ValueError, TypeError):
        section = {"justice_active": None, "crimes": [],
                   "incidents": [], "punishments": [], "officers": {},
                   "guard": None, "counts": {}}
    citizens = []
    buildings = []
    try:
        citizens = _citizens(state)
    except (ValueError, TypeError):
        citizens = []
    try:
        buildings = _buildings(state)
    except (ValueError, TypeError):
        buildings = []
    lines: list[str] = []
    open_crimes = [c for c in section["crimes"] if crime_is_open(c)]
    # Bounded probe: open cases beyond the shown window are
    # counted, not listed. The note rides on the FIRST case
    # line (attention maps lines[i] to the i-th open case, so
    # a separate leading line would break that mapping, and a
    # trailing line would fall off the limit cap).
    counts = section.get("counts") or {}
    open_total = counts.get("crimes_open_total")
    hidden_open = (open_total - len(open_crimes)
                   if _is_int(open_total) else 0)
    for crime in open_crimes:
        if len(lines) >= limit:
            break
        case = summarize_case(crime, section["incidents"], citizens)
        line = f"Justice: {case['summary']}"
        if hidden_open > 0 and not lines:
            line += (f" (+{hidden_open} older open case(s) not "
                     f"listed; {open_total} open in total)")
        lines.append(line)
    readiness = punishment_readiness(
        section["punishments"],
        jail_inventory(buildings, citizens=citizens,
                       occupied=occupied_from_punishments(
                           section["punishments"]))
        if buildings or citizens else None)
    pun_total = counts.get("punishments_total")
    hidden_pun = (pun_total - len(section["punishments"])
                  if _is_int(pun_total) else 0)
    for row in readiness["punishments"]:
        if len(lines) >= limit:
            break
        if row["downgrades_to"] is not None:
            line = (
                f"Justice: punishment for unit {row['criminal']} "
                f"({row['sentence']}) downgrades to a beating — "
                f"{row['reason']}")
        elif row["reason"] is not None:
            line = (
                f"Justice: punishment for unit {row['criminal']} "
                f"({row['sentence']}) — {row['reason']}")
        else:
            line = (
                f"Justice: active punishment for unit "
                f"{row['criminal']} ({row['sentence']})")
        if hidden_pun > 0:
            line += (f" (+{hidden_pun} further active "
                     f"punishment(s) not listed; {pun_total} "
                     f"in total)")
            hidden_pun = 0
        lines.append(line)
    try:
        watched = mandate_watch(state.get("mandates") or [])
    except (ValueError, TypeError):
        watched = []
    for mandate in watched:
        if len(lines) >= limit:
            break
        if not mandate["expiring"]:
            continue
        remaining = mandate["amount_remaining"]
        total = mandate["amount_total"]
        amount = (f"{remaining} of {total} left"
                  if remaining is not None and total is not None
                  else "amount unknown")
        ticks = mandate["ticks_left"]
        when = (f"{ticks} ticks left"
                if ticks is not None else "time left unknown")
        lines.append(
            f"Justice: mandate expiring ({mandate['item'] or 'unknown item'}, "
            f"{amount}, {when})")
    jail = jail_inventory(buildings, citizens=citizens)
    # The shortfall line only applies while justice is active
    # (a sheriff appointed): on a quiet fort with no sheriff it
    # would otherwise sit in every snapshot forever, which is
    # not an exception. Matches attention rule 5 and planner
    # rule 5, which gate the same way.
    if jail["missing"] and section["justice_active"]:
        if len(lines) < limit:
            lines.append(
                f"Justice: jail short {jail['missing']} restraint(s) "
                f"({jail['restraints']} of {jail['requested']} requested)")
    officers = section["officers"]
    sheriff_filled = bool((officers.get("LAW_ENFORCEMENT") or []))
    if (open_crimes or watched) and not sheriff_filled:
        if len(lines) < limit:
            lines.append(
                "Justice: cases open but no sheriff or captain of "
                "the guard is appointed to carry them out")
    return lines[:limit]

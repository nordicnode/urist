"""Traps (R2-13, harness-level).

Placement already computes trap sites (1x1, weapon/cage/stonefall)
but no creation action exists — this module is the creation half:
design and placement, construction planning, arming and linking,
and maintenance. Pure logic over the observe state dicts and the
placement site dicts; no DFHack/RPC calls, no clock, no harness
imports. The daemon calls it and acts on the verdicts; the wiring
lives in docs/integrations/INTEGRATION.md (the coordinator does it at merge time).

The spec is docs/ADVANCED_MECHANICS.md §4 (and §6 for levers).
Everything below is grounded in that doc. Anything the doc leaves
open, or that only a live game can settle, is marked UNVERIFIED
in the output that carries it — never asserted as fact.

What the module consumes — the shapes are the observe state's own:

* a placement site from ``placement.score_site``: ``pos`` [x, y, z],
  ``score`` (float), ``why`` / ``factors`` (optional).
* buildings from ``state["buildings"]["list"]`` (buildings.lua):
  ``id``, ``type`` (e.g. ``"Trap"``, ``"Workshop"``), ``subtype``
  (workshops only — buildings.lua does NOT emit a trap subtype
  today, see TRAP_READBACK_SPEC), ``x1``/``y1``/``x2``/``y2``/``z``,
  ``center`` [x, y, z], ``jobs``.
* stocks from ``state["stocks"]``: ``stone_units`` (checkable).
  Mechanisms, cages and weapons are ITEMS, not stocks — no stock
  key exists for them, so have/need records them as unknown and
  the construction plan verifies them by a state re-read instead
  of claiming a count it cannot see.
* an optional ``threats`` list of [x, y, z] hostile positions
  (the placement ``ScoreContext.threats`` shape). When absent,
  urgency is not computed and the diagnosis says so.
* a trap read-back record (the shape buildings.lua emits):
  ``id``, ``type`` == ``"Trap"``,
  ``trap_type`` (a ``df.trap_type`` name), ``loaded`` (bool or
  None), ``jammed`` (bool or None), ``contents`` (list or None),
  ``prisoner`` (a unit id or None). When a record lacks the
  fields, arming_state returns ``"unknown"`` with the reason — it never
  claims a trap is armed when the harness cannot see it.

Rules the module enforces (the doc's, not mine):

* Every trap needs 1 mechanism + a dwarf with mechanic labor
  (``MECHANIC``). Mechanism quality sets the attack skill for
  weapon and stone-fall traps only — Basic = Dabbling 0 ...
  Masterwork = Legendary 15. It has NO effect on cage traps.
  Only the endpoints are attested in the doc; the intermediate
  grades are UNVERIFIED and are not invented here.
* Conscious dwarves, guests, allies, caravans and domestic
  animals do NOT set off self-triggered traps; any unconscious
  creature (including your own dwarves) will trigger them.
  Traps block caravan wagons but not traders with pack animals.
* Stone-fall: 1 mechanism + 1 ordinary stone (never clay).
  Re-arming is required after EVERY use; a mechanic reloads
  with a new stone. It does not alert to ambushes, and the
  reload job can send a mechanic into danger.
* Weapon: 1 mechanism + 1-10 weapons. All weapons attack at
  once. Ranged weapons: one bolt per crossbow per trigger; when
  bolts run out the trap signals reload and stops firing.
  No reset is needed — it resets automatically after an unknown
  period of time (the wiki's own words; no number is asserted
  here). A kill has a 50% chance of jamming the trap (victim
  stuck); a mechanic cleans it. Only a direct kill jams it,
  not a bleed-out.
* Cage: 1 mechanism + 1 cage (any material; a glass terrarium
  is as strong as a steel cage). The victim is captured
  unharmed. It ALERTS to ambushes when triggered by hidden
  invaders. Re-arming means hauling an empty cage to it
  (a mechanic does it, only when the Trap Rearming standing
  order permits); dwarves only load empty cages. A captured
  creature survives indefinitely in a cage; left alone ~a year
  or longer the prisoner escapes. Titans, forgotten beasts and
  certain creatures are immune to traps entirely — except a
  webbed cage trap.
* Upright spear/spike: 1-10 spears/spikes, NO mechanism unless
  linked. They do not self-trigger and do not discriminate
  friend from foe. Without a link they never fire.

Refusal semantics: a design or plan that would commit the
fort's defenses or block an entrance is returned as a refusal
(``ok: False`` with a reason and a fix), never auto-executed.
Malformed input raises ValueError — loudly, at the point of
the bad call, never a silent skip.

UNVERIFIED (live proof must settle these before any of them is
trusted as fact):

* The DFHack table lists a mechanism only for cage traps (no
  cage in the filter list) while the wiki says a cage must be
  provided. The doc names this discrepancy; ``design_trap``
  follows the wiki (1 mechanism + 1 cage) and records the
  discrepancy on every cage design.
* The ``df.trap_type`` name for upright spear/spike traps is
  not in the doc. ``build_params`` refuses to emit it until
  the live proof reads it from DFHack's ``buildings.lua``
  ``trap_inputs`` table.
* The link route is the real ``LinkBuildingToTrigger`` job
  (``levers.link_job_spec`` + ``act_link_lever.lua``), PROVEN
  live 2026-11-30 on the scratch fort (Udibendok, region5):
  job 1301 linked lever 8 to door 9, the link read back
  complete, and two pulls moved the door closed→open→closed.
  ``advfort.lua`` ``fake_linking`` is only the read-back
  specification for verifying a link, never a construction
  route (Mikey, 2026-11-29). ``plan_link`` returns the
  job-creation steps; the caller supplies the two free
  mechanism ids per target. Lever linking is executed by the
  harness now (``link_lever`` action), via the proven job.
* No harness job spec exists for making mechanisms
  (``JOB_SPECS`` has no mechanism job). The construction plan
  names the missing step ("make mechanism at a Mechanic's
  workshop") and marks it unverified.
* Trap state (loaded/unloaded, contents, jammed) is not read
  by the harness today (``building_trapst`` fields are not
  collected). ``TRAP_READBACK_SPEC`` names the fields
  buildings.lua must add; until then every trap's arming state
  is ``"unknown"``.
* ``act_build.lua`` hardcodes its subtype lookup to
  ``df.workshop_type[...]`` — a trap subtype errors as
  "unknown workshop subtype". ``build_params`` emits the
  PARAMS for the fixed, type-aware lookup; the fix itself is
  named in docs/integrations/INTEGRATION.md.
"""

import math
from typing import Any, Optional

#: Trap subtypes as placement.py names them (placement.SUBTYPES
#: "trap" entry). The drift test asserts this mapping covers all
#: three, so a rename on either side fails loudly.
PLACEMENT_SUBTYPES = ("cage", "weapon", "stonefall")

#: df.trap_type names attested in ADVANCED_MECHANICS §4 (from
#: DFHack's buildings.lua trap_inputs table). Upright spear/spike
#: has no attested name — see UNVERIFIED above.
DF_TRAP_TYPE_NAMES = (
    "StoneFallTrap",
    "WeaponTrap",
    "CageTrap",
    "Lever",
    "PressurePlate",
    "TrackStop",
)

#: Mechanism quality -> attack skill (weapon and stone-fall traps
#: only). Only the endpoints are attested in the doc (Basic =
#: Dabbling 0 ... Masterwork = Legendary 15); the intermediate
#: grades are UNVERIFIED and are not invented here.
MECHANISM_QUALITY_SKILL: dict[str, int] = {
    "Basic": 0,
    "Masterwork": 15,
}

#: Trap-only weapons (ADVANCED_MECHANICS §4): forged for traps,
#: never carried by dwarves.
TRAP_ONLY_WEAPONS = (
    "menacing spike",
    "spiked ball",
    "enormous corkscrew",
    "large serrated disc",
    "giant axe blade",
)

#: Creatures immune to traps entirely — except a webbed cage trap.
TRAP_IMMUNE = ("titan", "forgotten beast")

#: df.unit_labor name for the labor every trap build needs.
MECHANIC_LABOR = "MECHANIC"

#: Maximum weapons in one weapon trap / spears in one upright
#: spear trap (ADVANCED_MECHANICS §4).
MAX_TRAP_WEAPONS = 10

#: A re-arm job sends a mechanic into the open; this is the
#: distance (tiles, 3D Manhattan) inside which a hostile makes
#: the re-arm unsafe. Same radius as placement's archer radius.
DANGER_RADIUS = 20

#: The read-back buildings.lua must add before any trap's arming
#: state can be known. Until it lands, arming_state returns
#: "unknown" — never a claimed state. The coordinator copies
#: this spec into the buildings.lua change (docs/integrations/INTEGRATION.md).
TRAP_READBACK_SPEC: dict[str, str] = {
    "trap_type": "df.trap_type name (StoneFallTrap / WeaponTrap / "
                 "CageTrap / Lever / PressurePlate / TrackStop), "
                 "from building_trapst.trap_type",
    "loaded": "bool: the trap is loaded (stone/cage/weapons "
              "present), from building_trapst state",
    "jammed": "bool: a victim is stuck in the trap (weapon traps "
              "only), from building_trapst state",
    "contents": "list of contained item ids (weapons, bolts, "
                "cage contents), from contained_items",
    "prisoner": "unit id of a captured creature, or None "
                "(cage traps only)",
}

#: Per-type design data, keyed by the placement subtype name.
#: "df_trap_type" is None for upright spear traps — the name is
#: UNVERIFIED (see the module docstring).
TRAP_TYPES: dict[str, dict[str, Any]] = {
    "stonefall": {
        "df_trap_type": "StoneFallTrap",
        "build_key": "b-t-t",
        "mechanisms": 1,
        "components": [{"kind": "stone", "count": 1,
                        "detail": "1 ordinary stone (never clay; "
                                  "respects economic stone "
                                  "restrictions)"}],
        "self_trigger": True,
        "discriminates": True,
        "alerts_ambush": False,
        "rearm": "after every use — a mechanic reloads with a "
                 "new stone",
        "jam": None,
        "notes": ("Usually will not kill outright but can break a "
                  "bone; stone weight affects damage. Does not "
                  "alert to ambushes. The reload job can send a "
                  "mechanic into danger."),
    },
    "weapon": {
        "df_trap_type": "WeaponTrap",
        "build_key": "b-t-o",
        "mechanisms": 1,
        "components": [{"kind": "weapon", "count": None,
                        "detail": "1-10 weapons (any weapon, "
                                  "including training weapons and "
                                  "trap-only weapons)"}],
        "self_trigger": True,
        "discriminates": True,
        "alerts_ambush": False,
        "rearm": "none — resets automatically after an unknown "
                 "period of time (no number asserted)",
        "jam": "50% chance a kill jams the trap (victim stuck); "
               "a mechanic cleans it. Only a direct kill jams "
               "it, not a bleed-out.",
        "notes": ("All weapons attack at once. Ranged weapons: "
                  "one bolt per crossbow per trigger; when bolts "
                  "run out the trap signals reload and stops "
                  "firing."),
    },
    "cage": {
        "df_trap_type": "CageTrap",
        "build_key": "b-t-g",
        "mechanisms": 1,
        "components": [{"kind": "cage", "count": 1,
                        "detail": "1 cage, any material (a glass "
                                  "terrarium is as strong as a "
                                  "steel cage)"}],
        "self_trigger": True,
        "discriminates": True,
        "alerts_ambush": True,
        "rearm": "haul an empty cage to it (a mechanic does it, "
                 "only when the Trap Rearming standing order "
                 "permits); dwarves only load empty cages",
        "jam": None,
        "notes": ("Victim captured unharmed. Alerts to ambushes "
                  "when triggered by hidden invaders. A captured "
                  "creature survives indefinitely; left alone ~a "
                  "year or longer the prisoner escapes."),
    },
    "upright_spear": {
        "df_trap_type": None,
        "build_key": "b-t-u",
        "mechanisms": 0,
        "components": [{"kind": "spear", "count": None,
                        "detail": "1-10 spears/spikes; no "
                                  "mechanism unless linked"}],
        "self_trigger": False,
        "discriminates": False,
        "alerts_ambush": False,
        "rearm": "none — no self-trigger, nothing to re-arm",
        "jam": None,
        "notes": ("Does not self-trigger and does not "
                  "discriminate friend from foe. Without a link "
                  "to a lever or pressure plate it never fires."),
    },
}

#: Building types a lever can be linked to (a link target must be
#: a building with a trigger state). Traps, doors, floodgates,
#: hatches, grates and bridges are the attested set from the
#: trading/flood docs; anything else is refused as unlinked.
LINKABLE_TARGET_TYPES = (
    "Trap",
    "Door",
    "Floodgate",
    "Hatch",
    "Grate",
    "Bridge",
)


# ------------------------------------------------------------------
# validation helpers (malformed input fails loudly, at the call)
# ------------------------------------------------------------------

def _require_mapping(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{what} must be a dict, got "
                         f"{type(value).__name__}")
    return value


def _require_list(value: Any, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{what} must be a list, got "
                         f"{type(value).__name__}")
    return value


def _pos3(value: Any, what: str = "pos") -> tuple[int, int, int]:
    """A [x, y, z] position of three ints. Floats, strings and
    short/long lists are malformed — a trap built at a wrong tile
    is a fort defense in the wrong place."""
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{what} must be [x, y, z], got {value!r}")
    out = []
    for coord in value:
        if isinstance(coord, bool) or not isinstance(coord, int):
            raise ValueError(f"{what} must be [x, y, z] of ints, "
                             f"got {value!r}")
        out.append(coord)
    return (out[0], out[1], out[2])


def _require_int(value: Any, what: str, low: int,
                 high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an int, got {value!r}")
    if value < low or value > high:
        raise ValueError(f"{what} must be {low}-{high}, "
                         f"got {value}")
    return value


def _manhattan3(a: tuple[int, int, int],
                b: tuple[int, int, int]) -> int:
    return (abs(a[0] - b[0]) + abs(a[1] - b[1])
            + abs(a[2] - b[2]))


def _point_segment_dist(p: tuple[int, int],
                        a: tuple[int, int],
                        b: tuple[int, int]) -> float:
    """Distance from point p to segment a-b (2D). Same shape as
    placement._point_segment_dist; the wagon-route check needs it
    and this module takes no harness imports."""
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / length_sq
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy)


# ------------------------------------------------------------------
# (1) design and placement
# ------------------------------------------------------------------

def design_trap(trap_type: str, pos: Any, *,
                weapons: int = 1, spears: int = 1) -> dict[str, Any]:
    """Design one trap at ``pos``.

    ``trap_type`` is a placement subtype name (``"stonefall"``,
    ``"weapon"``, ``"cage"``) or ``"upright_spear"``. ``weapons``
    is the weapon count for a weapon trap (1-10); ``spears`` the
    spear count for an upright spear trap (1-10). Passing a count
    for a type that does not use it is malformed — a design that
    silently drops a requested component is a trap built wrong.

    Returns the design dict: type, df_trap_type, build key,
    position, mechanism count, components with exact counts,
    labor, self-trigger / discrimination / ambush-alert flags,
    the re-arm rule, the jam rule, and any UNVERIFIED items.
    Raises ValueError on malformed input.
    """
    if not isinstance(trap_type, str) or trap_type not in TRAP_TYPES:
        raise ValueError(
            f"unknown trap type {trap_type!r} — expected one of "
            f"{sorted(TRAP_TYPES)}")
    xyz = _pos3(pos)
    spec = TRAP_TYPES[trap_type]
    if trap_type == "weapon":
        count = _require_int(weapons, "weapons", 1, MAX_TRAP_WEAPONS)
        if spears != 1:
            raise ValueError("spears is for upright_spear traps, "
                             f"not {trap_type!r}")
    elif trap_type == "upright_spear":
        count = _require_int(spears, "spears", 1, MAX_TRAP_WEAPONS)
        if weapons != 1:
            raise ValueError("weapons is for weapon traps, "
                             f"not {trap_type!r}")
    else:
        count = None
        if weapons != 1 or spears != 1:
            raise ValueError("weapons/spears counts apply only to "
                             "weapon / upright_spear traps, "
                             f"not {trap_type!r}")
    components = []
    for comp in spec["components"]:
        entry = dict(comp)
        if entry["count"] is None:
            entry["count"] = count
        components.append(entry)
    unverified: list[str] = []
    if trap_type == "cage":
        unverified.append(
            "DFHack's trap_inputs lists a mechanism only for cage "
            "traps (no cage in the filter list) while the wiki "
            "says a cage must be provided — resolve live before "
            "trusting either (ADVANCED_MECHANICS §4).")
    if spec["df_trap_type"] is None:
        unverified.append(
            "df.trap_type name for upright spear/spike traps is "
            "not in the doc — read it live from DFHack's "
            "buildings.lua trap_inputs table before building.")
    return {
        "type": trap_type,
        "df_trap_type": spec["df_trap_type"],
        "build_key": spec["build_key"],
        "pos": [xyz[0], xyz[1], xyz[2]],
        "mechanisms": spec["mechanisms"],
        "components": components,
        "labor": MECHANIC_LABOR,
        "self_trigger": spec["self_trigger"],
        "discriminates": spec["discriminates"],
        "alerts_ambush": spec["alerts_ambush"],
        "rearm": spec["rearm"],
        "jam": spec["jam"],
        "notes": spec["notes"],
        "unverified": unverified,
    }


def plan_trap_line(sites: Any, *, trap_type: str, count: int,
                   entrance: Any, centre: Any,
                   wagon_route: bool = True) -> dict[str, Any]:
    """Pick ``count`` trap positions from placement-scored sites.

    ``sites`` are ``placement.score_site`` outputs (``pos``,
    ``score``, ...), highest score first; the top ``count`` are
    taken. ``entrance`` and ``centre`` are [x, y, z] — the
    entrance-to-centre segment is the fort's approach and the
    caravan wagon route.

    Refusals (returned, never auto-executed): a site ON the
    entrance tile blocks the only way in and is refused outright.
    Warnings (named for the model to decide): a site on the
    approach segment blocks caravan wagons — the plan carries
    the warning and the model decides whether wagons matter
    more than the trap. Malformed sites raise ValueError.
    """
    site_list = _require_list(sites, "sites")
    count = _require_int(count, "count", 1, 100)
    ent = _pos3(entrance, "entrance")
    ctr = _pos3(centre, "centre")
    if not isinstance(trap_type, str) or trap_type not in TRAP_TYPES:
        raise ValueError(
            f"unknown trap type {trap_type!r} — expected one of "
            f"{sorted(TRAP_TYPES)}")
    scored: list[tuple[float, dict[str, Any]]] = []
    for site in site_list:
        site = _require_mapping(site, "site")
        pos = _pos3(site.get("pos"), "site pos")
        score = site.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ValueError(f"site score must be a number, "
                             f"got {score!r}")
        scored.append((float(score), site))
    scored.sort(key=lambda item: item[0], reverse=True)
    traps: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    warnings: list[str] = []
    for _score, site in scored:
        if len(traps) >= count:
            break
        pos = _pos3(site.get("pos"), "site pos")
        if (pos[0], pos[1], pos[2]) == ent:
            refused.append({
                "pos": [pos[0], pos[1], pos[2]],
                "reason": "site is the entrance tile — a trap "
                          "there blocks the only way in",
                "fix": "pick the next site off the entrance tile",
            })
            continue
        design = design_trap(trap_type, list(pos))
        if wagon_route:
            dist = _point_segment_dist(
                (pos[0], pos[1]), (ent[0], ent[1]),
                (ctr[0], ctr[1]))
            if dist == 0.0:
                design["blocks_wagons"] = True
                warnings.append(
                    f"trap at {list(pos)} sits on the approach "
                    f"segment — it blocks caravan wagons "
                    f"(traders with pack animals still pass). "
                    f"Build it only if wagons matter less than "
                    f"the trap.")
            else:
                design["blocks_wagons"] = False
        traps.append(design)
    return {
        "ok": len(refused) == 0,
        "trap_type": trap_type,
        "traps": traps,
        "refused": refused,
        "warnings": warnings,
    }


# ------------------------------------------------------------------
# (2) construction planning (have/need + the recipe steps)
# ------------------------------------------------------------------

def have_need(design: Any, state: Any) -> dict[str, Any]:
    """Have/need for one trap design against the observe state.

    Stone is checkable (``stocks["stone_units"]``). Mechanisms,
    cages and weapons are ITEMS, not stocks — no stock key exists
    for them, so they are reported under ``unknown`` with the
    reason, never as a claimed count. ``ok`` means every
    checkable component is present; ``missing`` names the
    checkable shortfall and its fix.
    """
    design = _require_mapping(design, "design")
    state = _require_mapping(state, "state")
    stocks = state.get("stocks")
    if stocks is not None and not isinstance(stocks, dict):
        raise ValueError("state stocks must be a dict or absent")
    stocks = stocks or {}
    components = design.get("components")
    if not isinstance(components, list):
        raise ValueError("design components must be a list, "
                         f"got {components!r}")
    have: dict[str, Any] = {}
    need: dict[str, Any] = {}
    missing: list[dict[str, str]] = []
    unknown: list[dict[str, str]] = []
    for comp in components:
        comp = _require_mapping(comp, "component")
        kind = comp.get("kind")
        want = comp.get("count")
        if not isinstance(kind, str) or not isinstance(want, int):
            raise ValueError(f"malformed component {comp!r}")
        need[kind] = want
        if kind == "stone":
            from .thread_reach import reachable_stock
            stone = reachable_stock(stocks, "stone_units")
            if stone is None:
                unknown.append({
                    "kind": "stone",
                    "reason": "stocks has no stone_units — the "
                              "state cannot say how much stone "
                              "there is",
                })
                have[kind] = None
            else:
                have[kind] = stone
                if stone < want:
                    missing.append({
                        "kind": "stone",
                        "have": str(stone),
                        "need": str(want),
                        "fix": "designate_dig for stone first "
                               "(dig stone, then rebuild the trap)",
                    })
        else:
            # Mechanisms, cages, weapons, spears: items, not
            # stocks. No count exists in the observe state.
            unknown.append({
                "kind": kind,
                "reason": f"{kind} is an item, not a stock — no "
                          f"stock key exists; verify via the "
                          f"items section (state re-read)",
            })
            have[kind] = None
    mechanisms = design.get("mechanisms")
    if not isinstance(mechanisms, int):
        raise ValueError(f"design mechanisms must be an int, "
                         f"got {mechanisms!r}")
    if mechanisms > 0:
        need["mechanism"] = mechanisms
        have["mechanism"] = None
        unknown.append({
            "kind": "mechanism",
            "reason": "mechanisms are items, not a stock — no "
                      "stock key exists; verify via the items "
                      "section (state re-read)",
        })
    return {
        "ok": len(missing) == 0,
        "have": have,
        "need": need,
        "missing": missing,
        "unknown": unknown,
    }


def plan_construction(designs: Any, state: Any) -> dict[str, Any]:
    """The build plan for a list of trap designs, in the §0
    recipe shape the daemon's RECIPE_DEFS already runs: steps
    are ``{"task": ...}`` / ``{"action": ..., "kwargs": ...}`` /
    ``{"verify": ...}`` dicts, so the coordinator can drop them
    into a recipe verbatim.

    Order per trap: (1) make the mechanism(s) at a Mechanic's
    workshop — UNVERIFIED, no harness job spec exists for it
    yet, so the step names the missing piece instead of
    pretending the job exists; (2) verify the components the
    state cannot count (mechanism, cage, weapons, spears) by
    state re-read; (3) build the trap via the fixed build action
    (``build_trap`` — the coordinator adds it to
    ``actions.ACTIONS``; see docs/integrations/INTEGRATION.md); (4) verify the
    trap exists in the buildings list (state re-read, no action).

    A checkable shortfall (no stone) fails the whole plan fast:
    ``ok: False`` with the missing component and its fix, and
    no steps — the harness never starts a build it cannot
    finish. Upright spear traps carry an unverified build step:
    their df.trap_type name is unknown, so the step is marked
    and the coordinator must resolve it live before running.
    """
    design_list = _require_list(designs, "designs")
    state = _require_mapping(state, "state")
    if not design_list:
        return {"ok": False, "steps": [], "missing": [],
                "unverified": [],
                "reason": "no trap designs to build",
                "fix": "design traps first (design_trap / "
                       "plan_trap_line)"}
    steps: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []
    unverified: list[str] = []
    preconditions: list[str] = []
    for design in design_list:
        design = _require_mapping(design, "design")
        if design.get("type") not in TRAP_TYPES:
            raise ValueError(
                f"design type must be one of "
                f"{sorted(TRAP_TYPES)}, got "
                f"{design.get('type')!r}")
        pos = _pos3(design.get("pos"), "design pos")
        hn = have_need(design, state)
        if not hn["ok"]:
            missing.extend(hn["missing"])
            continue
        label = (f"{design.get('type')} trap at {list(pos)}")
        mechanisms = design.get("mechanisms") or 0
        if mechanisms > 0:
            steps.append({
                "action": "make_mechanism",
                "kwargs": {"count": mechanisms},
                "verify": None,
                "unverified": True,
                "note": ("make mechanism at a Mechanic's workshop "
                         "— no harness job spec exists for it yet "
                         "(JOB_SPECS has no mechanism job); the "
                         "live proof must add it before this step "
                         "can run"),
            })
            unverified.append(
                f"{label}: mechanism production has no harness "
                f"job spec (UNVERIFIED)")
            preconditions.append(
                "a Mechanic's workshop; mechanism production "
                "(no harness job spec yet)")
        for item in hn["unknown"]:
            steps.append({
                "verify": f"{item['kind']} available",
                "note": item["reason"],
            })
        if design.get("df_trap_type") is None:
            steps.append({
                "action": "build_trap",
                "kwargs": {"trap_type": design.get("type"),
                           "x": pos[0], "y": pos[1], "z": pos[2]},
                "unverified": True,
                "note": ("df.trap_type name for upright spear "
                         "traps is UNVERIFIED — resolve it live "
                         "from DFHack's buildings.lua trap_inputs "
                         "table before running this step"),
            })
            unverified.append(
                f"{label}: df.trap_type name unknown (UNVERIFIED)")
        else:
            steps.append({
                "action": "build_trap",
                "kwargs": {"trap_type": design.get("type"),
                           "x": pos[0], "y": pos[1], "z": pos[2]},
            })
        steps.append({
            "verify": "trap_exists",
            "pos": list(pos),
            "note": (f"state re-read: a building of type Trap at "
                     f"{pos}"),
        })
        preconditions.append(
            f"{label}: {mechanisms} mechanism(s) + "
            + ", ".join(
                f"{c['count']} {c['kind']}"
                for c in design.get("components") or []))
        unverified.extend(design.get("unverified") or [])
    if missing:
        return {
            "ok": False,
            "steps": [],
            "missing": missing,
            "unverified": unverified,
            "reason": "checkable components are short — the "
                      "build cannot finish",
            "fix": "; ".join(m["fix"] for m in missing),
        }
    return {
        "ok": True,
        "steps": steps,
        "missing": [],
        "unverified": unverified,
        "preconditions": preconditions,
    }


def build_params(design: Any) -> dict[str, Any]:
    """The PARAMS for the fixed trap-build Lua helper.

    ``act_build.lua`` hardcodes its subtype lookup to
    ``df.workshop_type[...]`` — a trap subtype errors as
    "unknown workshop subtype". The fixed helper needs a
    type-aware lookup (``df.trap_type`` for ``Trap``); the fix
    itself is named in docs/integrations/INTEGRATION.md. This function emits the
    PARAMS that helper takes: kind ``"Trap"``, the df.trap_type
    name, and the position. For an upright spear trap the
    df.trap_type name is UNVERIFIED, so this raises ValueError
    rather than emitting a PARAMS the game would reject.
    """
    design = _require_mapping(design, "design")
    subtype = design.get("df_trap_type")
    if subtype is None:
        raise ValueError(
            "df.trap_type name for upright spear traps is "
            "UNVERIFIED — read it live from DFHack's "
            "buildings.lua trap_inputs table before building")
    pos = _pos3(design.get("pos"), "design pos")
    return {
        "kind": "Trap",
        "subtype": subtype,
        "x": pos[0],
        "y": pos[1],
        "z": pos[2],
        "lua_fix": ("act_build.lua must look the subtype up in "
                    "df.trap_type for Trap, not df.workshop_type"),
    }


# ------------------------------------------------------------------
# (3) arming and linking
# ------------------------------------------------------------------

def arming_state(trap_record: Any) -> dict[str, Any]:
    """The arming state of one trap, from its read-back record.

    The record shape is TRAP_READBACK_SPEC (the shape
    buildings.lua emits). When the fields are absent the answer
    is ``"unknown"`` with the reason — this module never claims
    a trap is armed when the harness cannot see it.

    Statuses: ``armed`` (loaded, not jammed), ``triggered_empty``
    (fired and waiting for a re-arm), ``jammed`` (a victim is
    stuck — weapon traps only), ``out_of_ammo`` (crossbow trap
    with no bolts left), ``prisoner_held`` (a cage trap holding
    a creature), ``unknown``.
    """
    rec = _require_mapping(trap_record, "trap_record")
    trap_type = rec.get("trap_type")
    loaded = rec.get("loaded")
    jammed = rec.get("jammed")
    contents = rec.get("contents")
    prisoner = rec.get("prisoner")
    if trap_type is None:
        return {
            "status": "unknown",
            "detail": ("this record carries no trap_type "
                       "(see TRAP_READBACK_SPEC) — the harness "
                       "cannot tell what kind of trap this is, "
                       "let alone whether it is armed"),
            "action": None,
        }
    if trap_type not in DF_TRAP_TYPE_NAMES:
        raise ValueError(f"unknown df.trap_type {trap_type!r} — "
                         f"expected one of {list(DF_TRAP_TYPE_NAMES)}")
    if loaded is None and jammed is None and contents is None \
            and prisoner is None:
        return {
            "status": "unknown",
            "detail": ("the trap's loaded / jammed / contents / "
                       "prisoner fields are all absent from this "
                       "record — the arming state cannot be known "
                       "from it"),
            "action": None,
        }
    if jammed:
        return {
            "status": "jammed",
            "detail": ("a victim is stuck in the trap (weapon "
                       "traps jam on a direct kill, 50% chance)"),
            "action": "a mechanic cleans the jam (automatic "
                      "clean job — verify it completes)",
        }
    if prisoner is not None:
        return {
            "status": "prisoner_held",
            "detail": (f"cage trap is holding a creature "
                       f"(unit {prisoner}); it survives "
                       f"indefinitely, but left alone ~a year or "
                       f"longer the prisoner escapes"),
            "action": "decide what to do with the prisoner "
                      "(pit, tame, kill, or leave it) — the "
                      "harness does not choose for the player",
        }
    if loaded is False:
        if trap_type == "WeaponTrap":
            return {
                "status": "out_of_ammo",
                "detail": ("weapon trap with crossbows has no "
                           "bolts left — it signals reload and "
                           "stops firing"),
                "action": "restock bolts (a mechanic reloads it)",
            }
        return {
            "status": "triggered_empty",
            "detail": ("the trap fired and is waiting for a "
                       "re-arm (stone-fall: a new stone; cage: "
                       "an empty cage)"),
            "action": "re-arm it (mechanic; cage traps only when "
                      "the Trap Rearming standing order permits)",
        }
    return {
        "status": "armed",
        "detail": "the trap is loaded and not jammed",
        "action": None,
    }


def plan_link(lever: Any, targets: Any,
              state: Optional[Any] = None,
              mechanism_ids: Optional[Any] = None) -> dict[str, Any]:
    """Plan linking a lever to its targets.

    A lever is ``building_trapst`` with ``trap_type == Lever``
    (it is NOT a ``building_type``). A link is a mechanism item
    in the lever's ``contained_items`` carrying general refs
    ``BUILDING_TRIGGER`` (lever) and ``BUILDING_TRIGGERTARGET``
    (target).

    The route is the real ``LinkBuildingToTrigger`` job
    (``df.job_type.LinkBuildingToTrigger``, id 148
    live-verified 2026-11-30 — the runtime fixture agrees
    since its 2026-12-04 re-derivation, gap VG-19's fixture
    half): the job on the lever, the target as
    ``triggertarget``, two TRAPPARTS job items with roles
    ``LinkToTarget`` / ``LinkToTrigger``, worked by a mechanic
    — built by ``levers.link_job_spec`` and
    ``act_link_lever.lua`` (LEVER-1) and PROVEN live
    2026-11-30 on the scratch fort (job 1301, lever 8, door 9,
    link read back complete, two pulls moved the door).
    ``mechanism_ids`` is the optional flat list of mechanism
    item ids, two per target in target order — the caller
    picks two free TRAPPARTS items per target from the items
    section, since the observe state carries no per-item ids.
    Without them the plan is refused with the fix naming what
    is missing. ``advfort.lua`` ``fake_linking`` is only the
    read-back specification for verifying a link, never a
    construction route (Mikey, 2026-11-29); if the job route
    fails, the failure is reported with evidence and the link
    stays blocked — there is no fallback. ``lever.rb``
    ``PullLever`` pulls a lever, it does not link one.
    Self-triggered traps need no link at all; an upright spear
    trap with no link never fires, and the plan refuses that
    combination outright.

    ``lever`` is a buildings-list record (``type`` == ``"Trap"``,
    ``trap_type`` == ``"Lever"``). ``targets`` is a list of
    buildings-list records. Malformed input raises ValueError.
    """
    lever = _require_mapping(lever, "lever")
    target_list = _require_list(targets, "targets")
    if state is not None:
        _require_mapping(state, "state")
    if lever.get("type") != "Trap":
        raise ValueError(
            f"lever must be a Trap building, got type "
            f"{lever.get('type')!r}")
    lever_type = lever.get("trap_type")
    if lever_type is None:
        return {
            "ok": False,
            "steps": [],
            "reason": ("lever identity unverified — this building "
                       "record carries no trap_type, so the harness "
                       "cannot tell this building is a lever"),
            "fix": ("re-observe the fort: buildings.lua emits "
                    "trap_type for Trap buildings; use a fresh "
                    "snapshot"),
        }
    if lever_type != "Lever":
        raise ValueError(
            f"lever trap_type must be 'Lever', got "
            f"{lever_type!r}")
    if not target_list:
        return {
            "ok": False,
            "steps": [],
            "reason": "no link targets given",
            "fix": "name the trap / door / floodgate / hatch / "
                   "grate / bridge to link the lever to",
        }
    bad: list[str] = []
    for target in target_list:
        target = _require_mapping(target, "target")
        if target.get("type") not in LINKABLE_TARGET_TYPES:
            bad.append(
                f"building {target.get('id')} type "
                f"{target.get('type')!r} is not linkable")
    if bad:
        return {
            "ok": False,
            "steps": [],
            "reason": "; ".join(bad),
            "fix": "link only to a Trap, Door, Floodgate, Hatch, "
                   "Grate or Bridge",
        }
    needs_link = [
        t for t in target_list
        if t.get("type") == "Trap"
        and t.get("trap_type") not in ("StoneFallTrap", "WeaponTrap",
                                       "CageTrap", None)
    ]
    refused: list[dict[str, str]] = []
    notes: list[str] = []
    for target in target_list:
        if target.get("type") == "Trap" \
                and target.get("trap_type") is None:
            # The harness cannot tell what kind of trap this is
            # from this record — its trap_type is absent — so
            # the link is refused, not guessed.
            refused.append({
                "target": str(target.get("id")),
                "reason": "target trap has no trap_type in the "
                          "state — the harness cannot tell "
                          "whether it self-triggers",
                "fix": "re-observe the fort: buildings.lua emits "
                       "trap_type for Trap buildings; use a fresh "
                       "snapshot",
            })
        elif target.get("type") == "Trap" \
                and target.get("trap_type") in ("StoneFallTrap",
                                                "WeaponTrap",
                                                "CageTrap"):
            notes.append(
                f"target {target.get('id')} is a self-triggered "
                f"{target.get('trap_type')} — it fires on its own "
                f"and needs no lever link")
    _ = needs_link  # an upright spear trap (once its df.trap_type
    # name is known live) is the trap target that genuinely needs
    # a link; until then the trap_type-absent refusal above is
    # the honest answer for every trap target.
    note = ("self-triggered traps (stone-fall, weapon, "
            "cage) need no link at all — they fire on their "
            "own. Only upright spear traps and flood "
            "control (floodgate, hatch, bridge) need a "
            "lever.")
    if mechanism_ids is None:
        # The route is proven; what is missing is the caller's
        # input — two free mechanism ids per target. The steps
        # name the job-creation shape, blocked on that input
        # alone: "blocked until the probe passes" is no longer
        # a reason, and is not named here.
        steps = [{
            "action": "link_lever",
            "kwargs": {
                "lever_id": lever.get("id"),
                "target_id": t.get("id"),
                "mechanism_ids": None,
            },
            "blocked": True,
            "reason": ("two free mechanism item ids are needed "
                       "for this link (one lever-end, one "
                       "target-end, TRAPPARTS, not in a job and "
                       "not in a building) and none were "
                       "supplied — the observe state carries no "
                       "per-item ids, so the caller picks them "
                       "from the items section, as the live "
                       "probe did (#6624/#6632)"),
            "note": note,
        } for t in target_list]
        return {
            "ok": False,
            "steps": steps,
            "refused": refused,
            "notes": notes,
            "reason": ("link step blocked: no mechanism ids "
                       "supplied"),
            "fix": ("pass mechanism_ids (two free TRAPPARTS item "
                    "ids per target, in target order, "
                    "[lever-end, target-end] each) — pick them "
                    "from the items section"),
        }
    mech_list = _require_list(mechanism_ids, "mechanism_ids")
    if len(mech_list) != 2 * len(target_list):
        raise ValueError("mechanism_ids must have exactly "
                         f"{2 * len(target_list)} entries (2 per "
                         f"target), got {len(mech_list)}")
    for mech in mech_list:
        if isinstance(mech, bool) or not isinstance(mech, int):
            raise ValueError("mechanism_ids entries must be ints, "
                             f"got {mech!r}")
    if len(set(mech_list)) != len(mech_list):
        raise ValueError("mechanism_ids must be distinct items, "
                         f"got {mech_list!r}")
    steps = []
    for i, target in enumerate(target_list):
        pair = mech_list[2 * i:2 * i + 2]
        steps.append({
            "action": "link_lever",
            "kwargs": {
                "lever_id": lever.get("id"),
                "target_id": target.get("id"),
                "mechanism_ids": list(pair),
            },
            "blocked": False,
            "detail": (
                "create a LinkBuildingToTrigger job (id 148, "
                "live-verified 2026-11-30) on the lever with "
                "the target as triggertarget and two TRAPPARTS "
                "job items with roles LinkToTarget / "
                "LinkToTrigger; a mechanic works it (proven "
                "live 2026-11-30, job 1301). advfort.lua "
                "fake_linking is only the read-back "
                "specification for verifying a link, never a "
                "construction route; lever.rb PullLever pulls, "
                "does not link"),
            "note": note,
        })
    return {
        "ok": True,
        "steps": steps,
        "refused": refused,
        "notes": notes,
    }


# ------------------------------------------------------------------
# (4) maintenance
# ------------------------------------------------------------------

def diagnose_trap(trap_record: Any, state: Any,
                  threats: Optional[Any] = None) -> dict[str, Any]:
    """Diagnose one trap: what state it is in, why, and the fix.

    ``trap_record`` is a TRAP_READBACK_SPEC record (or a plain
    buildings-list record, which yields ``"unknown"``). ``state``
    is the observe state (used for nothing today beyond its
    shape check — the diagnosis comes from the trap record).
    ``threats`` is an optional list of [x, y, z] hostile
    positions; when a re-arm would send a mechanic within
    DANGER_RADIUS tiles of a hostile, the diagnosis is urgent
    and says not to send the mechanic yet.
    """
    rec = _require_mapping(trap_record, "trap_record")
    state = _require_mapping(state, "state")
    if threats is not None:
        threats = _require_list(threats, "threats")
        for threat in threats:
            _pos3(threat, "threat")
    armed = arming_state(rec)
    status = armed["status"]
    detail = armed["detail"]
    action = armed["action"]
    urgent = False
    if status in ("triggered_empty", "jammed", "out_of_ammo") \
            and threats:
        pos = rec.get("center") or rec.get("pos")
        if pos is not None:
            xyz = _pos3(pos, "trap pos")
            for threat in threats:
                if _manhattan3(xyz, _pos3(threat, "threat")) \
                        <= DANGER_RADIUS:
                    urgent = True
                    detail += (" Hostiles are within "
                               f"{DANGER_RADIUS} tiles — do NOT "
                               f"send the mechanic to re-arm or "
                               f"clean it yet.")
                    break
    return {
        "trap_id": rec.get("id"),
        "trap_type": rec.get("trap_type"),
        "status": status,
        "cause": status,
        "detail": detail,
        "action": action,
        "urgent": urgent,
    }


def maintenance_sweep(trap_records: Any, state: Any,
                      threats: Optional[Any] = None) -> dict[str, Any]:
    """Diagnose every trap in the fort, worst first.

    Order: jammed, out_of_ammo, triggered_empty (the fort's
    defenses are down), then prisoner_held (a decision is owed),
    then armed (fine), then unknown (the harness cannot see the
    trap — the read-back is the fix, not a trap problem).
    """
    records = _require_list(trap_records, "trap_records")
    state = _require_mapping(state, "state")
    diagnoses = [diagnose_trap(rec, state, threats)
                 for rec in records]
    order = {"jammed": 0, "out_of_ammo": 1, "triggered_empty": 2,
             "prisoner_held": 3, "armed": 4, "unknown": 5}
    diagnoses.sort(key=lambda d: order.get(d["status"], 6))
    needs_attention = [d for d in diagnoses
                       if d["status"] in ("jammed", "out_of_ammo",
                                          "triggered_empty",
                                          "prisoner_held")]
    return {
        "diagnoses": diagnoses,
        "needs_attention": needs_attention,
        "ok": [d for d in diagnoses if d["status"] == "armed"],
        "unknown": [d for d in diagnoses
                    if d["status"] == "unknown"],
    }

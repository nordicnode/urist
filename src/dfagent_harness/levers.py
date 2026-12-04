"""Levers (lever deep-dive track, harness-level).

How levers actually operate in Dwarf Fortress 0.47.05, and how the
harness should let the AI use them. Pure logic over the observe state
dicts; no DFHack/RPC calls, no clock, no harness imports. The daemon
calls it and acts on the verdicts; the wiring lives in
INTEGRATION.md (the coordinator does it at merge time).

Everything below is grounded in the shipped DFHack 0.47.05-r8 code
and the DF wiki, read 2026-11-28. Sources are named in the doc
(docs/LEVERS.md) and in the per-function notes. Anything only a
live game can settle is marked UNVERIFIED in the output that
carries it, never asserted as fact.

What the module consumes: buildings from ``state["buildings"]["list"]``
(buildings.lua). A lever record is the shape INTEGRATION.md asks
buildings.lua to add: ``id``, ``type`` == ``"Trap"``, ``trap_type``
(a ``df.trap_type`` name, ``"Lever"``), ``state`` (0 or 1, or None),
``name`` (str, may be empty), ``center`` [x, y, z], ``jobs`` (a
list of ``{"type": ...}`` job records, as probe_link.lua emits —
or a job COUNT, as buildings.lua emits, in which case a pending
pull is unknown, never claimed), ``linked_mechanisms`` (list of
``{"target_id", "target_type", "target_state"}``). When a
record lacks a field, every function that needs it returns
``"unknown"`` with the reason. It never claims a lever is on,
off, or linked when the harness cannot see it.

Rules the module enforces (the game's, not mine):

* A lever is ``building_trapst`` with ``trap_type == Lever``. It is
  NOT a ``building_type``. It costs 1 mechanism to build
  (``trap_inputs[Lever]`` = 1 mechanism, Mechanics labor).
* A lever has an on/off state (``state`` 0/1). Pulling sends the
  lever's state to every linked device; devices follow the lever's
  state, they do not toggle. The sole exception is a gear assembly,
  which toggles on either signal.
* Linking costs 2 mechanisms per linked device (one at the device
  end, one at the lever end), plus a dwarf with the MECHANIC labor
  doing a LinkBuildingToTrigger job. A lever can link to any number
  of devices; a device can have any number of levers. There is no
  de-link without disassembling the lever or the device.
* The link route is ONE route: the real LinkBuildingToTrigger job
  (``link_job_spec`` + ``act_link_lever.lua``), PROVEN live
  2026-11-30 on the scratch fort (Udibendok, region5): job 1301
  linked lever 8 to door 9 with mechanisms #6624/#6632,
  ``verify_link_readback`` returned linked:true with all four
  checks, and two pulls moved the door closed→open→closed
  (~/workspace/goals/dwarf-fortress-0-47-05-autonomous-play-harness/hidden_files/lever1-probe-redo/PROBE-REPORT.md).
  ``fake_linking`` is NEVER a construction route — it is only the
  read-back specification (``READBACK_SPEC``) for verifying a
  link, checked by ``verify_link_readback``. If the job route
  fails, the failure is reported with evidence and the link
  stays blocked; there is no fallback (Mikey, 2026-11-29:
  "It's important that it gets properly implemented").
* Pulling is a PullLever job done by a dwarf with the PULL_LEVER
  labor. The dwarf may be far away, so a pull is never instant.
* One-shot targets (Support, Cage) are irreversible: pulling
  destroys them. The plan refuses those pulls unless the caller
  passes ``confirmed=True`` with the decision named.
* Delayed targets (floodgate, bridge, grate, bars: 100 steps;
  upright spear/spike: 40 steps) ignore subsequent signals until
  the first takes effect. A rapid on-then-off only delivers the
  first signal.
* Mechanism quality sets weapon-trap and stone-fall attack skill
  only. It does not affect jam probability, refire speed, or
  activation speed. Mechanisms next to magma must be magma-safe
  or they melt/burn and the linked object deconstructs.
"""

from typing import Any, Optional

from .typed_ids import format_id

LEVER_TRAP_TYPE = "Lever"

#: Mechanisms to build one lever (wiki Lever page; trap_inputs[Lever]).
MECHANISMS_PER_LEVER = 1

#: Mechanisms per link: one at the device end, one at the lever end.
MECHANISMS_PER_LINK = 2

#: Building types a lever can be linked to. These are the exact
#: ``df.building_type`` names from the harness runtime fixture
#: (tests/fixtures/runtime-enums-0.47.05-r8.json, building_types).
#: Track stop and Restraint are NOT in that fixture, so they are
#: not linkable here until their building_type names are verified
#: live (see docs/LEVERS.md).
LINKABLE_TARGET_TYPES = (
    "Trap",
    "Door",
    "Floodgate",
    "Hatch",
    "GrateWall",
    "GrateFloor",
    "BarsVertical",
    "BarsFloor",
    "Bridge",
    "Support",
    "Cage",
    "GearAssembly",
)

#: Trap subtypes that self-trigger and need no lever link at all.
SELF_TRIGGERED_TRAP_TYPES = (
    "StoneFallTrap",
    "WeaponTrap",
    "CageTrap",
)

#: What happens when a lever sends its state to a linked device.
#: ``delay_steps`` is how long the device takes to respond (0 means
#: it reacts at once). ``on`` / ``off`` name the device state the
#: lever's on/off state produces. ``toggles`` is True only for gear
#: assemblies: they flip on either signal instead of following the
#: lever state. ``one_shot`` means pulling destroys the device and
#: the pull is irreversible.
TARGET_BEHAVIOR: dict[str, dict[str, Any]] = {
    "Door": {
        "delay_steps": 0, "on": "opens", "off": "closes",
        "reversible": True, "toggles": False, "one_shot": False,
    },
    "Hatch": {
        "delay_steps": 0, "on": "opens", "off": "closes",
        "reversible": True, "toggles": False, "one_shot": False,
    },
    "Floodgate": {
        "delay_steps": 100, "on": "opens", "off": "closes",
        "reversible": True, "toggles": False, "one_shot": False,
    },
    "GrateWall": {
        "delay_steps": 100, "on": "opens", "off": "closes",
        "reversible": True, "toggles": False, "one_shot": False,
    },
    "GrateFloor": {
        "delay_steps": 100, "on": "opens", "off": "closes",
        "reversible": True, "toggles": False, "one_shot": False,
    },
    "BarsVertical": {
        "delay_steps": 100, "on": "opens", "off": "closes",
        "reversible": True, "toggles": False, "one_shot": False,
    },
    "BarsFloor": {
        "delay_steps": 100, "on": "opens", "off": "closes",
        "reversible": True, "toggles": False, "one_shot": False,
    },
    "Bridge": {
        "delay_steps": 100, "on": "raises or retracts",
        "off": "returns to normal",
        "reversible": True, "toggles": False, "one_shot": False,
    },
    "GearAssembly": {
        "delay_steps": 0, "on": "toggles", "off": "toggles",
        "reversible": True, "toggles": True, "one_shot": False,
    },
    "Support": {
        "delay_steps": 0, "on": "collapses (cave-in)",
        "off": "collapses (cave-in)",
        "reversible": False, "toggles": False, "one_shot": True,
    },
    "Cage": {
        "delay_steps": 0, "on": "deconstructs, releases occupants",
        "off": "deconstructs, releases occupants",
        "reversible": False, "toggles": False, "one_shot": True,
    },
}

#: The link job type. ``df.job_type.LinkBuildingToTrigger`` is
#: index 148 of the LIVE ``df.job_type`` enum — verified live by
#: the coordinator 2026-11-30 on the scratch fort, and the
#: runtime-enums fixture agrees since its 2026-12-04
#: re-derivation (it used to say 146 — the +1 shift, gap
#: VG-19's fixture half, closed by the re-derivation). The Lua
#: helper uses the enum name; the Python spec pins the live
#: number so a drift is caught by the tests, not by a live game.
LINK_JOB_TYPE = "LinkBuildingToTrigger"
LINK_JOB_TYPE_ID = 148

#: The ONE link route: the real in-game job. The commented-out
#: code in ``gui/advfort.lua`` ``LinkBuilding`` (~1073-1081)
#: shows the exact shape — a job of this type on the lever, the
#: target as ``triggertarget``, two TRAPPARTS job items with
#: roles ``LinkToTarget`` / ``LinkToTrigger``
#: (``df.job_item_ref.T_role``), pre-actions (set filters, assign
#: job items, assign link refs) and post-actions (assign building
#: ref, assign link roles) — but it was commented out in favour
#: of ``fake_linking`` and never run by the harness. Status is
#: PROVEN live 2026-11-30 on the scratch fort (Udibendok,
#: region5): job 1301 linked lever 8 to door 9, the link read
#: back complete, and two pulls moved the door closed→open→
#: closed (lever1-probe-redo/PROBE-REPORT.md). There is no
#: second route: if this job fails, the failure is reported with
#: evidence and the link stays blocked (Mikey, 2026-11-29).
LINK_JOB_ROUTE = {
    "route": "LinkBuildingToTrigger job",
    "job_type": LINK_JOB_TYPE,
    "job_type_id": LINK_JOB_TYPE_ID,
    "evidence": ("df.job_type.LinkBuildingToTrigger is 148 in the "
                 "live enum (verified 2026-11-30; the fixture "
                 "agrees since its 2026-12-04 re-derivation — it "
                 "used to say 146, gap VG-19's fixture half); "
                 "gui/advfort.lua LinkBuilding shows "
                 "the makeJob shape (two TRAPPARTS items, roles "
                 "LinkToTarget / LinkToTrigger, holder + "
                 "triggertarget refs) and the scratch-fort probe "
                 "ran it: job 1301, lever 8, door 9, mechanisms "
                 "#6624/#6632, link read back complete, two pulls "
                 "moved the door closed→open→closed"),
    "status": "PROVEN live 2026-11-30 on the scratch fort "
              "(Udibendok, region5): job 1301, lever 8, door 9, "
              "mechanisms #6624/#6632 — see "
              "docs/integrations/INTEGRATION-LEVER1.md and "
              "lever1-probe-redo/PROBE-REPORT.md",
}

#: The ``fake_linking`` end state as a READ-BACK SPECIFICATION
#: ONLY. ``gui/advfort.lua:1028-1049`` shows the four things a
#: real link produces; ``verify_link_readback`` checks exactly
#: these four, and nothing in this module constructs them.
#: ``fake_linking`` is NEVER a construction route: a link made
#: without a job has no mechanic, no travel time, and no failure
#: mode the game understands (Mikey, 2026-11-29).
READBACK_SPEC = {
    "name": "fake_linking end state (read-back spec only)",
    "source": "gui/advfort.lua:1028-1049",
    "note": ("the check, never the construction route: the "
             "harness never moves mechanisms, writes refs, or "
             "sets door flags itself"),
    "checks": (
        "the LinkToTrigger mechanism is in the lever's "
        "linked_mechanisms",
        "the LinkToTarget mechanism is in the lever's contained "
        "items with a BUILDING_TRIGGERTARGET ref to the target",
        "the LinkToTrigger mechanism is in the target's contained "
        "items with a BUILDING_TRIGGER ref to the lever",
        "doors and hatches have "
        "door_flags.operated_by_mechanisms set",
    ),
}

#: How many levers the snapshot names before it summarises the rest.
SNAPSHOT_LEVER_CAP = 5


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


def _require_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an int, got "
                         f"{type(value).__name__}")
    return value


def _pos3(value: Any, what: str) -> list[int]:
    pos = _require_list(value, what)
    if len(pos) != 3:
        raise ValueError(f"{what} must have 3 elements, got "
                         f"{len(pos)}")
    return [_require_int(p, f"{what} element") for p in pos]


# ------------------------------------------------------------------
# (1) naming a lever and its state
# ------------------------------------------------------------------

def lever_state(record: Any) -> dict[str, Any]:
    """The on/off state of one lever record.

    Returns ``{"state": "on" | "off" | "unknown", "detail": ...}``.
    ``state`` is the ``building_trapst.state`` field (0 = off,
    1 = on). When the field is absent the answer is ``"unknown"``
    with the reason: buildings.lua does not emit it yet, so the
    harness cannot tell which way the lever stands.
    """
    rec = _require_mapping(record, "lever record")
    state = rec.get("state")
    if state is None:
        return {
            "state": "unknown",
            "detail": ("buildings.lua does not emit the lever "
                       "state yet (see INTEGRATION.md), so the "
                       "harness cannot tell whether this lever "
                       "is on or off"),
        }
    if state not in (0, 1):
        raise ValueError(f"lever state must be 0 or 1, got "
                         f"{state!r}")
    return {
        "state": "on" if state == 1 else "off",
        "detail": (f"lever is {'on' if state == 1 else 'off'} "
                   f"(state {state})"),
    }


def linked_targets(record: Any) -> list[dict[str, Any]]:
    """The devices one lever is linked to, from its record.

    Each entry is ``{"target_id", "target_type", "target_state"}``
    where ``target_state`` is the target's current state when the
    read-back knows it, else None. When the record carries no
    ``linked_mechanisms`` the list is empty and the caller must
    treat the lever as unlinked-or-unknown (see describe_lever:
    the two are distinguished there, not here). Malformed entries
    raise ValueError.
    """
    rec = _require_mapping(record, "lever record")
    links = rec.get("linked_mechanisms")
    if links is None:
        return []
    links = _require_list(links, "linked_mechanisms")
    out: list[dict[str, Any]] = []
    for link in links:
        link = _require_mapping(link, "link entry")
        target_id = link.get("target_id")
        if target_id is None:
            raise ValueError("link entry has no target_id")
        out.append({
            "target_id": target_id,
            "target_type": link.get("target_type"),
            "target_state": link.get("target_state"),
        })
    return out


def describe_lever(record: Any) -> dict[str, Any]:
    """Name one lever from its buildings-list record.

    Returns ``{"id", "name", "pos", "state", "pending_pull",
    "links", "unknown"}``. ``pending_pull`` is True when a
    PullLever job is already queued on the lever. ``links`` is
    the linked_targets list. ``unknown`` names every field the
    harness cannot see yet (state, links, trap_type). A record
    that is not a Trap building, or whose trap_type is present
    and is not Lever, raises ValueError. A record with no
    trap_type at all is described as a possible lever with
    ``trap_type`` in ``unknown``: the harness cannot prove it
    is a lever from this record.
    """
    rec = _require_mapping(record, "lever record")
    if rec.get("type") != "Trap":
        raise ValueError(f"lever must be a Trap building, got "
                         f"type {rec.get('type')!r}")
    trap_type = rec.get("trap_type")
    if trap_type is not None and trap_type != LEVER_TRAP_TYPE:
        raise ValueError(f"lever trap_type must be 'Lever', got "
                         f"{trap_type!r}")
    unknown: list[str] = []
    if trap_type is None:
        unknown.append(
            "trap_type (buildings.lua does not emit it yet, so "
            "this Trap building cannot be proven to be a lever)")
    state = lever_state(rec)
    if state["state"] == "unknown":
        unknown.append("state")
    links = linked_targets(rec)
    if rec.get("linked_mechanisms") is None:
        unknown.append(
            "links (buildings.lua does not emit "
            "linked_mechanisms yet, so an empty link list may "
            "mean unlinked or simply unread)")
    name = rec.get("name") or ""
    if not isinstance(name, str):
        raise ValueError(f"lever name must be a str, got "
                         f"{type(name).__name__}")
    center = rec.get("center")
    pos = _pos3(center, "lever center") if center is not None \
        else None
    jobs = rec.get("jobs")
    jobs_is_count = isinstance(jobs, int) \
        and not isinstance(jobs, bool)
    if jobs_is_count:
        # buildings.lua emits a job COUNT, not job records, so a
        # snapshot record cannot say whether a PullLever job is
        # among them — pending_pull is unknown from this record,
        # never claimed. The pull action checks the jobs section
        # itself (actions.pull_lever), so the gate does not depend
        # on this field. probe_link.lua records carry the real
        # list and are read below.
        if jobs > 0:
            unknown.append(
                "pending_pull (buildings.lua carries a job count, "
                "not job types — the pull action checks the jobs "
                "section)")
        jobs = []
    jobs = _require_list(jobs if jobs is not None else [],
                         "lever jobs")
    pending = any(
        (j.get("type") if isinstance(j, dict) else None)
        == "PullLever" for j in jobs)
    return {
        "id": rec.get("id"),
        "name": name,
        "pos": pos,
        "state": state["state"],
        "pending_pull": pending,
        "links": links,
        "unknown": unknown,
    }


def _bldg(value: Any) -> str:
    """One building id as the model sees it (``bldg_12``); a
    non-int id renders bare, never invented — a malformed
    record degrades to its raw value, not a guessed id."""
    if isinstance(value, int) and not isinstance(value, bool):
        return format_id("bldg", value)
    return str(value)


def describe_lever_for_model(record: Any) -> str:
    """One line naming a lever for the model prompt.

    ``Lever bldg_12 'Main Gate' at [34, 23, 54]: off, linked to
    Floodgate bldg_41 (closed), Bridge bldg_55 (normal)``.
    Unknown fields are named, never guessed: ``state unknown
    (not read yet)``.
    """
    desc = describe_lever(record)
    bits = [f"Lever {_bldg(desc['id'])}"]
    if desc["name"]:
        bits.append(f"'{desc['name']}'")
    if desc["pos"] is not None:
        bits.append(f"at {desc['pos']}")
    bits.append(f"state {desc['state']}")
    if desc["pending_pull"]:
        bits.append("(pull order pending)")
    if desc["links"]:
        parts = []
        for link in desc["links"]:
            t = (f"{link['target_type'] or 'unknown'} "
                 f"{_bldg(link['target_id'])}")
            if link["target_state"] is not None:
                t += f" ({link['target_state']})"
            parts.append(t)
        bits.append("linked to " + ", ".join(parts))
    elif rec_links_unknown(record):
        bits.append("links unknown (not read yet)")
    else:
        bits.append("linked to nothing")
    if desc["unknown"]:
        bits.append("unknown: " + "; ".join(desc["unknown"]))
    return " ".join(bits)


# ------------------------------------------------------------------
# (2) what a linked device does when the lever moves
# ------------------------------------------------------------------

def target_behavior(target: Any) -> dict[str, Any]:
    """What a linked device does when its lever changes state.

    ``target`` is a buildings-list record (``type`` + ``trap_type``
    for Trap targets). Returns the TARGET_BEHAVIOR entry plus
    ``{"target_type", "detail"}``. A target type the lever cannot
    link to returns ``ok: False`` with the reason. A Trap target
    with no trap_type returns ``ok: False`` (the harness cannot
    tell what kind of trap it is). A self-triggered trap returns
    ``ok: True`` with ``needs_link: False``: it fires on its own
    and a lever link does nothing for it.
    """
    tgt = _require_mapping(target, "target")
    ttype = tgt.get("type")
    if ttype is None:
        raise ValueError("target has no type")
    if ttype not in LINKABLE_TARGET_TYPES:
        return {
            "ok": False,
            "target_type": ttype,
            "reason": (f"building type {ttype!r} is not linkable "
                       f"by a lever (linkable: "
                       f"{', '.join(LINKABLE_TARGET_TYPES)})"),
        }
    if ttype == "Trap":
        trap_type = tgt.get("trap_type")
        if trap_type is None:
            return {
                "ok": False,
                "target_type": ttype,
                "reason": ("target trap has no trap_type in the "
                           "state, so the harness cannot tell "
                           "whether it self-triggers or needs a "
                           "link"),
            }
        if trap_type in SELF_TRIGGERED_TRAP_TYPES:
            return {
                "ok": True,
                "target_type": ttype,
                "trap_type": trap_type,
                "needs_link": False,
                "detail": (f"{trap_type} is self-triggered: it "
                           f"fires on its own and a lever link "
                           f"does nothing for it"),
            }
        # Upright spear/spike is the trap that genuinely needs a
        # link. Its df.trap_type name is UNVERIFIED (not in the
        # runtime fixture, not in traps.py), so any other trap
        # type is refused rather than guessed to be a spear trap.
        return {
            "ok": False,
            "target_type": ttype,
            "trap_type": trap_type,
            "reason": (f"trap_type {trap_type!r} is not a known "
                       f"self-triggered type and the upright "
                       f"spear/spike df.trap_type name is "
                       f"UNVERIFIED, so this trap cannot be "
                       f"planned as a link target yet"),
        }
    behavior = TARGET_BEHAVIOR[ttype]
    return {
        "ok": True,
        "target_type": ttype,
        "needs_link": True,
        "delay_steps": behavior["delay_steps"],
        "on": behavior["on"],
        "off": behavior["off"],
        "reversible": behavior["reversible"],
        "toggles": behavior["toggles"],
        "one_shot": behavior["one_shot"],
        "detail": (
            f"{ttype}: lever on {behavior['on']}, lever off "
            f"{behavior['off']}"
            + (f", responds after {behavior['delay_steps']} steps"
               if behavior["delay_steps"] else ", reacts at once")
            + ("; TOGGLES on either signal, it does not follow "
               "the lever state" if behavior["toggles"] else "")
            + ("; ONE-SHOT, pulling destroys it and cannot be "
               "undone" if behavior["one_shot"] else "")
        ),
    }


# ------------------------------------------------------------------
# (3) pulling a lever
# ------------------------------------------------------------------

def plan_pull(lever: Any, *, purpose: Optional[str] = None,
              confirmed: bool = False,
              state: Optional[Any] = None) -> dict[str, Any]:
    """Plan pulling one lever, with the safety checks.

    ``lever`` is a buildings-list record. ``purpose`` names why
    the pull is wanted (required when the lever links to
    nothing: an unlinked pull moves a dwarf and does nothing
    else). ``confirmed`` must be True to pull a lever linked to
    a one-shot device (Support, Cage): those pulls are
    irreversible and the model must decide them, never the
    harness. ``state`` is the optional full observe state, used
    only to warn when another lever linked to the same target
    stands in the opposite state.

    Returns ``{"ok", "steps", "warnings", "refusals",
    "decision", "wiring_needed"}``. ``ok`` is False when the
    pull must not happen (lever identity unverified, a pull
    order already pending, a one-shot target without
    confirmation, no purpose for an unlinked pull). ``decision``
    names what the model must decide when ok is False for a
    one-shot pull. ``wiring_needed`` is empty: the pull is
    wired (``pull_lever`` JOB_SPECS entry in actions.py, a
    PullLever job with a GeneralRefBuildingHolderst ref to the
    lever, per lever.rb, via act_job.lua; the ``pull_lever``
    action runs this plan and refuses when ok is False).
    """
    lev = _require_mapping(lever, "lever")
    if state is not None:
        _require_mapping(state, "state")
    if purpose is not None and not isinstance(purpose, str):
        raise ValueError(f"purpose must be a str, got "
                         f"{type(purpose).__name__}")
    if not isinstance(confirmed, bool):
        raise ValueError(f"confirmed must be a bool, got "
                         f"{type(confirmed).__name__}")
    if lev.get("type") != "Trap":
        raise ValueError(f"lever must be a Trap building, got "
                         f"type {lev.get('type')!r}")
    trap_type = lev.get("trap_type")
    if trap_type is None:
        return {
            "ok": False,
            "steps": [],
            "warnings": [],
            "refusals": [],
            "decision": None,
            "wiring_needed": [],
            "reason": ("lever identity unverified: this building "
                       "record carries no trap_type, so the "
                       "harness cannot prove this building is a "
                       "lever"),
            "fix": ("re-observe the fort: buildings.lua emits "
                    "trap_type for Trap buildings; use a fresh "
                    "snapshot"),
        }
    if trap_type != LEVER_TRAP_TYPE:
        raise ValueError(f"lever trap_type must be 'Lever', got "
                         f"{trap_type!r}")
    desc = describe_lever(lev)
    if desc["pending_pull"]:
        return {
            "ok": False,
            "steps": [],
            "warnings": [],
            "refusals": ["a PullLever job is already queued on "
                         "this lever"],
            "decision": None,
            "wiring_needed": [],
            "reason": "a pull order is already pending on this "
                      "lever; wait for it to complete before "
                      "ordering another",
            "fix": None,
        }
    links = desc["links"]
    warnings: list[str] = []
    refusals: list[str] = []
    one_shot: list[str] = []
    if rec_links_unknown(lev):
        warnings.append(
            "links unknown (buildings.lua does not emit "
            "linked_mechanisms yet): this pull may control "
            "devices the harness cannot see")
    if not links and not rec_links_unknown(lev):
        if purpose is None:
            return {
                "ok": False,
                "steps": [],
                "warnings": [],
                "refusals": [],
                "decision": None,
                "wiring_needed": [],
                "reason": ("this lever links to nothing, so a "
                           "pull moves a dwarf to the lever and "
                           "does nothing else; name the purpose "
                           "before pulling it"),
                "fix": "pass purpose (for example, move a dwarf "
                       "to the lever, or the Urist's lever use)",
            }
        warnings.append(
            "this lever links to nothing: the pull moves the "
            "pulling dwarf to the lever and does nothing else")
    for link in links:
        behavior = target_behavior({
            "type": link["target_type"],
            "trap_type": None,
        }) if link["target_type"] != "Trap" else None
        if link["target_type"] == "Trap":
            # Trap link entries carry no trap_type when the
            # record lacks it; the behavior cannot be known.
            warnings.append(
                f"linked Trap {_bldg(link['target_id'])} has no "
                f"trap_type in the state, so what this pull "
                f"does to it is unknown")
            continue
        if behavior is None or not behavior["ok"]:
            refusals.append(
                behavior["reason"] if behavior is not None
                else f"linked target {_bldg(link['target_id'])} "
                     f"has no usable behavior")
            continue
        if behavior["one_shot"]:
            one_shot.append(
                f"{link['target_type']} "
                f"{_bldg(link['target_id'])} "
                f"({behavior['on']})")
        if behavior["delay_steps"]:
            warnings.append(
                f"{link['target_type']} "
                f"{_bldg(link['target_id'])} "
                f"responds after {behavior['delay_steps']} "
                f"steps and ignores further signals until the "
                f"first takes effect")
        if behavior["toggles"]:
            warnings.append(
                f"GearAssembly {_bldg(link['target_id'])} "
                f"TOGGLES on either signal: it does not follow "
                f"the lever state, so this pull flips it "
                f"whatever way it stands now")
    if one_shot and not confirmed:
        return {
            "ok": False,
            "steps": [],
            "warnings": warnings,
            "refusals": refusals,
            "decision": (
                "this pull destroys: " + "; ".join(one_shot) +
                ". Pulling is irreversible. Confirm the pull "
                "explicitly (confirmed=True) with the reason, "
                "or do not pull."),
            "wiring_needed": [],
            "reason": "one-shot target linked: the pull is "
                      "irreversible",
            "fix": None,
        }
    if refusals:
        return {
            "ok": False,
            "steps": [],
            "warnings": warnings,
            "refusals": refusals,
            "decision": None,
            "wiring_needed": [],
            "reason": "; ".join(refusals),
            "fix": None,
        }
    conflict = _multi_lever_conflict(lev, state)
    if conflict:
        warnings.append(conflict)
    return {
        "ok": True,
        "steps": [{
            "action": "pull_lever",
            "kwargs": {"lever_id": lev.get("id")},
            "job": "PullLever",
            "labor": "PULL_LEVER",
            "detail": ("queue a PullLever job on the lever; a "
                       "dwarf with the PULL_LEVER labor walks "
                       "over and pulls it (never instant, the "
                       "dwarf may be far away)"),
        }],
        "warnings": warnings,
        "refusals": [],
        "decision": None,
        "wiring_needed": [],
    }


def rec_links_unknown(lever: Any) -> bool:
    """True when the lever record carries no linked_mechanisms.

    An absent field means the read-back has not landed, so an
    empty link list must not be read as "unlinked".
    """
    rec = _require_mapping(lever, "lever")
    return rec.get("linked_mechanisms") is None


def _multi_lever_conflict(lever: Any,
                          state: Optional[Any]) -> Optional[str]:
    """Warn when another lever on the same target disagrees.

    A device follows the state of the lever last pulled. If
    another lever linked to the same target stands in the
    opposite state, this pull changes the device, but the other
    lever must then be pulled twice to change it back. The
    check needs the full state and linked_mechanisms on every
    lever; when either is absent it returns None (unknown, not
    "no conflict").
    """
    if state is None:
        return None
    lev = _require_mapping(lever, "lever")
    my_links = {link["target_id"] for link in
                linked_targets(lev)}
    if not my_links:
        return None
    my_state = lever_state(lev)["state"]
    if my_state == "unknown":
        return None
    buildings = state.get("buildings")
    if not isinstance(buildings, dict):
        return None
    blist = buildings.get("list")
    if not isinstance(blist, list):
        return None
    for other in blist:
        if not isinstance(other, dict):
            continue
        if other.get("id") == lev.get("id"):
            continue
        if other.get("type") != "Trap":
            continue
        if other.get("trap_type") != LEVER_TRAP_TYPE:
            continue
        if other.get("linked_mechanisms") is None:
            continue
        other_state = lever_state(other)["state"]
        if other_state == "unknown":
            continue
        for link in linked_targets(other):
            if link["target_id"] in my_links \
                    and other_state != my_state:
                return (
                    f"another lever ({_bldg(other.get('id'))}) is "
                    f"linked to the same target and stands "
                    f"{other_state} while this lever stands "
                    f"{my_state}: the device follows the last "
                    f"pull, so the other lever must be pulled "
                    f"twice to change it back")
    return None


# ------------------------------------------------------------------
# (4) linking a lever
# ------------------------------------------------------------------

def plan_link(lever: Any, targets: Any,
              state: Optional[Any] = None,
              mechanism_ids: Optional[Any] = None) -> dict[str, Any]:
    """Plan linking a lever to its targets.

    ``lever`` is a buildings-list record (``type`` == ``"Trap"``,
    ``trap_type`` == ``"Lever"``). ``targets`` is a list of
    buildings-list records. ``state`` is the optional full
    observe state, used only to count mechanisms on hand.
    ``mechanism_ids`` is the optional flat list of mechanism
    item ids, two per target in target order ([lever-end,
    target-end] per target, exactly as ``link_job_spec``
    takes them): the caller picks two free TRAPPARTS items per
    target — not in a job, not in a building — from the items
    section, as the live probe did (#6624/#6632). The observe
    state carries no per-item ids, so the plan cannot pick them
    itself; without them the plan is refused with the fix
    naming what is missing.

    The route is the real LinkBuildingToTrigger job (see
    LINK_JOB_ROUTE and ``link_job_spec``), PROVEN live
    2026-11-30 on the scratch fort (Udibendok, region5): job
    1301 linked lever 8 to door 9, the link read back complete
    against READBACK_SPEC, and two pulls moved the door
    closed→open→closed
    (docs/integrations/INTEGRATION-LEVER1.md,
    lever1-probe-redo/PROBE-REPORT.md). The plan's steps are
    the job-creation steps (one ``link_lever`` action per
    target, each carrying its ``link_job_spec``); the
    ``link_lever`` action runs them. ``fake_linking``
    (gui/advfort.lua:1028-1049) is NOT a route at all: it is
    only the read-back specification (READBACK_SPEC) that
    ``verify_link_readback`` checks a finished link against.
    If the job route fails, the failure is reported with
    evidence and the link stays blocked — there is no fallback.
    The plan still validates everything else (lever identity,
    target types, mechanism count) so a refused plan names its
    reason, not a guess. Malformed ``mechanism_ids`` (not a
    list, wrong length, non-int or duplicate ids) raises
    ValueError.
    """
    lev = _require_mapping(lever, "lever")
    target_list = _require_list(targets, "targets")
    if state is not None:
        _require_mapping(state, "state")
    if lev.get("type") != "Trap":
        raise ValueError(f"lever must be a Trap building, got "
                         f"type {lev.get('type')!r}")
    trap_type = lev.get("trap_type")
    if trap_type is None:
        return {
            "ok": False,
            "steps": [],
            "reason": ("lever identity unverified: this building "
                       "record carries no trap_type, so the "
                       "harness cannot prove this building is a "
                       "lever"),
            "fix": ("re-observe the fort: buildings.lua emits "
                    "trap_type for Trap buildings; use a fresh "
                    "snapshot"),
        }
    if trap_type != LEVER_TRAP_TYPE:
        raise ValueError(f"lever trap_type must be 'Lever', got "
                         f"{trap_type!r}")
    if not target_list:
        return {
            "ok": False,
            "steps": [],
            "reason": "no link targets given",
            "fix": "name the door / floodgate / hatch / grate / "
                   "bars / bridge / support / cage / gear "
                   "assembly / trap to link the lever to",
        }
    bad: list[str] = []
    notes: list[str] = []
    for target in target_list:
        target = _require_mapping(target, "target")
        behavior = target_behavior(target)
        if not behavior["ok"]:
            bad.append(behavior["reason"])
        elif behavior.get("needs_link") is False:
            notes.append(behavior["detail"])
    if bad:
        return {
            "ok": False,
            "steps": [],
            "reason": "; ".join(bad),
            "fix": "link only to a Trap, Door, Floodgate, Hatch, "
                   "GrateWall, GrateFloor, BarsVertical, "
                   "BarsFloor, Bridge, Support, Cage or "
                   "GearAssembly",
        }
    mechanisms = MECHANISMS_PER_LINK * len(target_list)
    if mechanism_ids is None:
        # The route is proven; what is missing is the caller's
        # input — two free mechanism ids per target. The steps
        # name the job-creation shape, blocked on that input
        # alone: "blocked until the probe passes" is no longer
        # a reason, and is not named here.
        steps = [{
            "action": "link_lever",
            "kwargs": {
                "lever_id": lev.get("id"),
                "target_id": t.get("id"),
                "mechanism_ids": None,
            },
            "blocked": True,
            "reason": (
                "two free mechanism item ids are needed for "
                "this link (one lever-end, one target-end, "
                "TRAPPARTS, not in a job and not in a building) "
                "and none were supplied — the observe state "
                "carries no per-item ids, so the caller picks "
                "them from the items section, as the live probe "
                "did (#6624/#6632)"),
            "mechanisms_needed": MECHANISMS_PER_LINK,
            "labor": "MECHANIC",
        } for t in target_list]
        return {
            "ok": False,
            "steps": steps,
            "notes": notes,
            "mechanisms_needed": mechanisms,
            "route": LINK_JOB_ROUTE,
            "readback_spec": READBACK_SPEC,
            "reason": ("link step blocked: no mechanism ids "
                       "supplied"),
            "fix": ("pass mechanism_ids (two free TRAPPARTS item "
                    "ids per target, in target order, "
                    "[lever-end, target-end] each) — pick them "
                    "from the items section"),
        }
    mech_list = _require_list(mechanism_ids, "mechanism_ids")
    if len(mech_list) != mechanisms:
        raise ValueError("mechanism_ids must have exactly "
                         f"{mechanisms} entries (2 per target), "
                         f"got {len(mech_list)}")
    for mech in mech_list:
        _require_int(mech, "mechanism_ids entry")
    if len(set(mech_list)) != len(mech_list):
        raise ValueError("mechanism_ids must be distinct items, "
                         f"got {mech_list!r}")
    steps = []
    for i, target in enumerate(target_list):
        pair = mech_list[2 * i:2 * i + 2]
        spec = link_job_spec(lev.get("id"), target.get("id"), pair)
        steps.append({
            "action": "link_lever",
            "kwargs": {
                "lever_id": lev.get("id"),
                "target_id": target.get("id"),
                "mechanism_ids": list(pair),
            },
            "blocked": False,
            "spec": spec,
            "detail": (
                "create a LinkBuildingToTrigger job "
                f"(id {LINK_JOB_TYPE_ID}) on the lever with the "
                "target as triggertarget and two TRAPPARTS job "
                "items with roles LinkToTarget / LinkToTrigger; "
                "a mechanic works it (proven live 2026-11-30, "
                "job 1301). fake_linking is only the read-back "
                "specification for verifying the link, never a "
                "construction route."),
            "mechanisms_needed": MECHANISMS_PER_LINK,
            "labor": "MECHANIC",
        })
    return {
        "ok": True,
        "steps": steps,
        "notes": notes,
        "mechanisms_needed": mechanisms,
        "route": LINK_JOB_ROUTE,
        "readback_spec": READBACK_SPEC,
    }


def link_job_spec(lever_id: Any, target_id: Any,
                    mechanism_ids: Any) -> dict[str, Any]:
    """The typed LinkBuildingToTrigger job spec for one link.

    ``lever_id`` is the lever building id, ``target_id`` the
    device building id, ``mechanism_ids`` exactly two mechanism
    item ids: [lever-end, target-end]. Returns the exact job
    shape ``act_link_lever.lua`` creates, so the coordinator's
    live probe and the Lua helper agree on every field:

    * ``job_type`` LinkBuildingToTrigger (id 148, live-verified
      2026-11-30 — the fixture agrees since its 2026-12-04
      re-derivation, gap VG-19's fixture half), on the lever
      building, with the target as ``triggertarget``.
    * Two TRAPPARTS job items (quantity 1 each) with roles
      ``LinkToTarget`` (items[0]) and ``LinkToTrigger``
      (items[1]) — ``df.job_item_ref.T_role``, exactly as the
      commented-out ``assign_link_roles`` in
      ``gui/advfort.lua:1020-1027`` sets them.
    * General refs: BUILDING_HOLDER to the lever (the ref
      ``act_job.lua`` proved a job needs, or the game segfaults
      when a dwarf claims it) and BUILDING_TRIGGERTARGET to the
      target (``assign_link_refs``, advfort.lua:1012-1019).
    * Labor MECHANIC: a mechanic dwarf works the job; the
      harness never moves the mechanisms itself.

    THE MAPPING — read this before "fixing" it, because the
    names look backwards. ``fake_linking``
    (advfort.lua:1028-1049) is the record of what the game does
    with these two items once the job completes:

    * items[0], role LinkToTarget — the mechanism that ends up
      IN THE LEVER, carrying a BUILDING_TRIGGERTARGET ref
      pointing at the target. It is "the item that links to
      the target".
    * items[1], role LinkToTrigger — the mechanism that ends up
      IN THE TARGET, carrying a BUILDING_TRIGGER ref pointing
      at the lever, and the entry inserted into the lever's
      ``linked_mechanisms``. It is "the item that links to the
      trigger".

    Malformed input raises ValueError: non-int ids, the lever
    and target being the same building, anything but exactly
    two distinct mechanism ids.
    """
    lever = _require_int(lever_id, "lever_id")
    target = _require_int(target_id, "target_id")
    if lever == target:
        raise ValueError("lever_id and target_id must differ "
                         f"(both {lever})")
    mechanisms = _require_list(mechanism_ids, "mechanism_ids")
    if len(mechanisms) != 2:
        raise ValueError("mechanism_ids must have exactly 2 "
                         f"entries, got {len(mechanisms)}")
    mech_a = _require_int(mechanisms[0], "mechanism_ids[0]")
    mech_b = _require_int(mechanisms[1], "mechanism_ids[1]")
    if mech_a == mech_b:
        raise ValueError("mechanism_ids must be two distinct "
                         f"items (both {mech_a})")
    return {
        "job_type": LINK_JOB_TYPE,
        "job_type_id": LINK_JOB_TYPE_ID,
        "building_id": lever,
        "triggertarget_id": target,
        "job_items": [
            {
                "item_type": "TRAPPARTS",
                "quantity": 1,
                "role": "LinkToTarget",
                "job_item_idx": 0,
                "mechanism_id": mech_a,
                "ends_up": "lever",
                "ref": "BUILDING_TRIGGERTARGET",
                "ref_target_id": target,
            },
            {
                "item_type": "TRAPPARTS",
                "quantity": 1,
                "role": "LinkToTrigger",
                "job_item_idx": 1,
                "mechanism_id": mech_b,
                "ends_up": "target",
                "ref": "BUILDING_TRIGGER",
                "ref_target_id": lever,
            },
        ],
        "general_refs": [
            {"ref": "BUILDING_HOLDER", "building_id": lever},
            {"ref": "BUILDING_TRIGGERTARGET",
             "building_id": target},
        ],
        "labor": "MECHANIC",
        "pos": "lever center (set by act_link_lever.lua)",
    }


def _record_items(record: dict[str, Any],
                  field: str) -> Optional[list[dict[str, Any]]]:
    """One contained-item list from a probe record, or None.

    Returns None when the field is absent (the read-back does
    not carry it yet) so the caller reports "unknown", never a
    false negative. A present-but-malformed field raises
    ValueError.
    """
    items = record.get(field)
    if items is None:
        return None
    items = _require_list(items, field)
    for item in items:
        _require_mapping(item, f"{field} entry")
    return items


def _item_refs(item: dict[str, Any]) -> Optional[list[dict[str, Any]]]:
    """The general refs of one contained-item record, or None."""
    refs = item.get("refs")
    if refs is None:
        return None
    refs = _require_list(refs, "item refs")
    for ref in refs:
        _require_mapping(ref, "item ref entry")
    return refs


def _has_ref(item: dict[str, Any], ref_type: str,
             building_id: int) -> Optional[bool]:
    """True when ``item`` carries ``ref_type`` to ``building_id``.

    None when the item carries no refs list at all (unknown,
    not absent). A ref entry without a building_id is ignored:
    it cannot be the ref this check is looking for.
    """
    refs = _item_refs(item)
    if refs is None:
        return None
    for ref in refs:
        if ref.get("ref_type") == ref_type \
                and ref.get("building_id") == building_id:
            return True
    return False


def verify_link_readback(lever_record: Any, target_record: Any,
                         mechanism_ids: Any) -> dict[str, Any]:
    """Check a finished link against the read-back spec.

    ``lever_record`` / ``target_record`` are buildings in the
    ``probe_link.lua`` output shape: ``id``, ``type``,
    ``contained_items`` (``[{"item_id", "item_type", "refs":
    [{"ref_type", "building_id"}]}]``), and for the lever
    ``linked_mechanisms`` (``[{"item_id", ...}]``) plus, for
    doors and hatches, ``door_flags_operated_by_mechanisms``
    (bool). ``mechanism_ids`` is [lever-end, target-end] as in
    ``link_job_spec``.

    This is the CHECK, never the construction: it reads state
    and reports, it writes nothing. It checks exactly the four
    READBACK_SPEC conditions. A missing field makes that check
    ``ok: None`` and names it in ``unknown`` — an unread link
    is not a failed link. ``linked`` is True only when every
    check passes; any unknown check makes it False — a
    half-read link never reports linked. The door-flags check
    applies only
    to Door/Hatch targets and only when the field is present;
    for other targets it is ``ok: None`` ("not applicable").

    Returns ``{"linked", "checks": [{"name", "ok",
    "applicable", "detail"}], "unknown"}``. Each check's
    ``ok`` is True / False / None (unknown); ``applicable``
    is False only for the door-flags check on a non-Door /
    non-Hatch target, which neither passes nor blocks.
    Malformed input raises ValueError.
    """
    lever = _require_mapping(lever_record, "lever_record")
    target = _require_mapping(target_record, "target_record")
    mechanisms = _require_list(mechanism_ids, "mechanism_ids")
    if len(mechanisms) != 2:
        raise ValueError("mechanism_ids must have exactly 2 "
                         f"entries, got {len(mechanisms)}")
    mech_lever_end = _require_int(mechanisms[0],
                                  "mechanism_ids[0]")
    mech_target_end = _require_int(mechanisms[1],
                                   "mechanism_ids[1]")
    if mech_lever_end == mech_target_end:
        raise ValueError("mechanism_ids must be two distinct "
                         f"items (both {mech_lever_end})")
    lever_id = lever.get("id")
    target_id = target.get("id")
    if lever_id is None or target_id is None:
        raise ValueError("lever and target records must carry "
                         "an id")
    checks: list[dict[str, Any]] = []
    unknown: list[str] = []

    # 1. The LinkToTrigger mechanism is in linked_mechanisms.
    linked_mechs = lever.get("linked_mechanisms")
    if linked_mechs is None:
        checks.append({
            "name": "linked_mechanisms holds the LinkToTrigger "
                    "mechanism",
            "ok": None,
            "applicable": True,
            "detail": ("lever record carries no "
                       "linked_mechanisms (read-back has not "
                       "landed), so this check is unknown"),
        })
        unknown.append("linked_mechanisms")
    else:
        linked_mechs = _require_list(linked_mechs,
                                     "linked_mechanisms")
        ids = [e.get("item_id") for e in linked_mechs
               if isinstance(e, dict)]
        checks.append({
            "name": "linked_mechanisms holds the LinkToTrigger "
                    "mechanism",
            "ok": mech_target_end in ids,
            "applicable": True,
            "detail": (f"mechanism {mech_target_end} "
                       + ("is" if mech_target_end in ids
                          else "is NOT")
                       + " in the lever's linked_mechanisms"),
        })

    # 2. The LinkToTarget mechanism is in the lever, with a
    # BUILDING_TRIGGERTARGET ref to the target.
    lever_items = _record_items(lever, "contained_items")
    if lever_items is None:
        checks.append({
            "name": "LinkToTarget mechanism in the lever with a "
                    "BUILDING_TRIGGERTARGET ref to the target",
            "ok": None,
            "applicable": True,
            "detail": ("lever record carries no contained_items "
                       "(read-back has not landed), so this "
                       "check is unknown"),
        })
        unknown.append("lever contained_items")
    else:
        found = None
        for item in lever_items:
            if item.get("item_id") == mech_lever_end:
                found = item
                break
        if found is None:
            checks.append({
                "name": "LinkToTarget mechanism in the lever "
                        "with a BUILDING_TRIGGERTARGET ref to "
                        "the target",
                "ok": False,
                "applicable": True,
                "detail": (f"mechanism {mech_lever_end} is not "
                           "in the lever's contained items"),
            })
        else:
            ref = _has_ref(found, "BUILDING_TRIGGERTARGET",
                           target_id)
            if ref is None:
                detail = (f"mechanism {mech_lever_end} is in "
                          "the lever but its refs are unread, so "
                          "the ref check is unknown")
            elif ref:
                detail = (f"mechanism {mech_lever_end} is in "
                          "the lever with a BUILDING_TRIGGERTARGET "
                          "ref to the target")
            else:
                detail = (f"mechanism {mech_lever_end} is in "
                          "the lever but carries no "
                          "BUILDING_TRIGGERTARGET ref to the "
                          "target")
            checks.append({
                "name": "LinkToTarget mechanism in the lever "
                        "with a BUILDING_TRIGGERTARGET ref to "
                        "the target",
                "ok": ref,
                "applicable": True,
                "detail": detail,
            })
            if ref is None:
                unknown.append("lever mechanism refs")

    # 3. The LinkToTrigger mechanism is in the target, with a
    # BUILDING_TRIGGER ref to the lever.
    target_items = _record_items(target, "contained_items")
    if target_items is None:
        checks.append({
            "name": "LinkToTrigger mechanism in the target with "
                    "a BUILDING_TRIGGER ref to the lever",
            "ok": None,
            "applicable": True,
            "detail": ("target record carries no contained_items "
                       "(read-back has not landed), so this "
                       "check is unknown"),
        })
        unknown.append("target contained_items")
    else:
        found = None
        for item in target_items:
            if item.get("item_id") == mech_target_end:
                found = item
                break
        if found is None:
            checks.append({
                "name": "LinkToTrigger mechanism in the target "
                        "with a BUILDING_TRIGGER ref to the "
                        "lever",
                "ok": False,
                "applicable": True,
                "detail": (f"mechanism {mech_target_end} is not "
                           "in the target's contained items"),
            })
        else:
            ref = _has_ref(found, "BUILDING_TRIGGER", lever_id)
            if ref is None:
                detail = (f"mechanism {mech_target_end} is in "
                          "the target but its refs are unread, "
                          "so the ref check is unknown")
            elif ref:
                detail = (f"mechanism {mech_target_end} is in "
                          "the target with a BUILDING_TRIGGER "
                          "ref to the lever")
            else:
                detail = (f"mechanism {mech_target_end} is in "
                          "the target but carries no "
                          "BUILDING_TRIGGER ref to the lever")
            checks.append({
                "name": "LinkToTrigger mechanism in the target "
                        "with a BUILDING_TRIGGER ref to the "
                        "lever",
                "ok": ref,
                "applicable": True,
                "detail": detail,
            })
            if ref is None:
                unknown.append("target mechanism refs")

    # 4. Doors and hatches: operated_by_mechanisms. Only when
    # the target is a Door/Hatch and the field is present.
    target_type = target.get("type")
    door_flag = target.get("door_flags_operated_by_mechanisms")
    if target_type not in ("Door", "Hatch"):
        checks.append({
            "name": "door_flags.operated_by_mechanisms set",
            "ok": None,
            "applicable": False,
            "detail": (f"target is a {target_type}, not a Door "
                       "or Hatch, so the door flag does not "
                       "apply"),
        })
    elif door_flag is None:
        checks.append({
            "name": "door_flags.operated_by_mechanisms set",
            "ok": None,
            "applicable": True,
            "detail": ("target record carries no "
                       "door_flags_operated_by_mechanisms "
                       "(read-back has not landed), so this "
                       "check is unknown"),
        })
        unknown.append("door_flags_operated_by_mechanisms")
    else:
        if not isinstance(door_flag, bool):
            raise ValueError("door_flags_operated_by_mechanisms "
                             "must be a bool, got "
                             f"{type(door_flag).__name__}")
        checks.append({
            "name": "door_flags.operated_by_mechanisms set",
            "ok": door_flag,
            "applicable": True,
            "detail": ("door_flags.operated_by_mechanisms is "
                       f"{'set' if door_flag else 'NOT set'}"),
        })

    # Every APPLICABLE check must be explicitly True: an unknown
    # check is not a pass, so a half-read link never reports
    # linked. A check that does not apply (the door flag on a
    # non-door target) neither passes nor blocks.
    applicable = [c for c in checks if c["applicable"]]
    linked_ok = bool(applicable) and all(c["ok"] is True
                                         for c in applicable)
    return {"linked": linked_ok, "checks": checks,
            "unknown": unknown}


# ------------------------------------------------------------------
# (5) mechanisms and the model snapshot
# ------------------------------------------------------------------

def mechanism_needs(n_levers: Any, n_links: Any) -> dict[str, int]:
    """Mechanisms needed for a lever plan.

    One mechanism builds a lever; two more link it to each
    device. Returns ``{"build", "link", "total"}``. Negative
    counts raise ValueError.
    """
    levers = _require_int(n_levers, "n_levers")
    links = _require_int(n_links, "n_links")
    if levers < 0 or links < 0:
        raise ValueError("lever and link counts must not be "
                         "negative")
    build = MECHANISMS_PER_LEVER * levers
    link = MECHANISMS_PER_LINK * links
    return {"build": build, "link": link, "total": build + link}


def lever_snapshot_lines(state: Any) -> list[str]:
    """The Lever section of the model snapshot, capped.

    One line per lever (at most SNAPSHOT_LEVER_CAP), then a
    summary line when more exist. A state with no Trap
    buildings at all returns []. Unknown fields are named,
    never guessed. The section answers: which levers exist,
    which way each stands, what each controls, and whether a
    pull is already pending.
    """
    st = _require_mapping(state, "state")
    buildings = st.get("buildings")
    if not isinstance(buildings, dict):
        return []
    blist = buildings.get("list")
    if not isinstance(blist, list):
        return []
    levers = [b for b in blist
              if isinstance(b, dict) and b.get("type") == "Trap"
              and b.get("trap_type") == LEVER_TRAP_TYPE]
    if not levers:
        return []
    lines: list[str] = []
    for lever in levers[:SNAPSHOT_LEVER_CAP]:
        lines.append(describe_lever_for_model(lever))
    if len(levers) > SNAPSHOT_LEVER_CAP:
        lines.append(
            f"... and {len(levers) - SNAPSHOT_LEVER_CAP} more "
            f"levers (query /v1/levers for the full list)")
    return lines

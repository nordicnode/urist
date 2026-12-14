"""General postcondition verifier (R2-2).

After an action runs, verify its claimed effect actually holds in the
game state — a second, independent check on top of the action's own
read-backs. The actions already verify themselves at run time (they
re-read the section they touched and refuse to report ok when the
effect is absent), but a caller that only sees ``ok=True`` cannot tell
a real effect from a read-back that lied. This module is the outside
check: given the action name, its kwargs, and the observe states from
before and after the action, it says whether the effect is visible in
the world.

Pure functions over the state dicts: no DFHack calls, no RPC, no
clock. That makes the checks testable offline and cheap enough to run
on every tick.

API::

    verdict = verify("build_workshop",
                     {"kind": "still", "pos": [95, 106, 54]},
                     state_before, state_after)
    verdict.outcome   # "pass" | "fail" | "unverifiable"
    verdict.reason    # short human-readable reason naming the
                      # expected effect and what was observed

Three outcomes, deliberately distinct:

* ``pass`` — the effect is positively observed in ``state_after``.
* ``fail`` — the effect is positively absent: the state shows the
  world did not change the way the action claimed.
* ``unverifiable`` — the state cannot show the effect either way
  (the section is missing, or the state does not carry that fact at
  all). This is NOT a pass: the caller must not treat it as one.

Checks are appearance / delta checks between the two states: a
building that appears, a job count that rises, a stock that moves.
Job-appearance checks (queue_job, lever jobs, plant designations)
judge by job IDENTITY, not net count (LP-7): a pre-existing
matching job completing concurrently cancels the new job out of
the count delta while its id sits in the after list, and the old
delta verdict false-failed a queue that had landed.
The caller must supply a *promptly* collected ``state_after`` — a
state collected a tick later can false-fail a transient effect (a
queued job that already completed, drink that thirsty dwarves
already drank). The reason names the numbers, so a false failure is
recognisable as one.

M6 (error surfacing): a queue_job shortfall names its limiting
factor, not just the delta — the stocks in ``state_after`` are
checked against the whole ask (see ``_queue_shortfall_suffix``).
When the stocks cover the ask, the reason says so with the
numbers instead of blaming a material that is plentiful.

Honest limits (the state cannot show everything):

* ``set_farm_crop`` — the observe state carries no farm-plot crop
  field, so the crop cannot be re-verified from state. Returns
  ``unverifiable``; the action's own ``plant_id`` read-back is the
  evidence for this action.
* ``set_item_forbidden`` — the observe state carries no per-item
  forbid field (the ``items`` section is aggregate by-type counts),
  so one item's flag cannot be re-verified from state. Returns
  ``unverifiable``; the action's own flag read-back is the evidence
  for this action.
* ``dig_to_completion`` — tile terrain is not carried in the observe
  state (the ``map`` section is cheap counts only). Returns
  ``unverifiable`` and points at ``digging.verify_dig`` (the
  column-probe check) as the authoritative verification.
* ``create_stockpile`` — the stockpile *category* is not carried in
  the observe state, so only existence + rect are verified; the
  reason says so.
* ``designate_dig`` — the designations section carries global
  counts only (no coordinates), so the check is a global
  ``dig_total`` delta, named as such in the reason.

Tables (workshop kinds, job specs) are copied from
``actions.WORKSHOP_CATALOG`` / ``actions.JOB_SPECS``, which are the
source of truth — if those grow, this module's tables must grow with
them. They are inlined (not imported) so this module has no harness
dependencies and stays importable standalone.

Malformed input fails loudly: a non-string or empty action name, a
non-dict kwargs or state, or a kwarg of the wrong type / missing
required kwarg raises :class:`ValueError`. A verifier that silently
passes bad input would be worse than no verifier.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PASS = "pass"
FAIL = "fail"
UNVERIFIABLE = "unverifiable"

#: Doc-short zone names -> live zone kinds (mirrors
#: placement.SUBTYPE_ALIASES["zone"]). The buildings section
#: carries the live kind in zone_kind; a decision may still pass
#: the doc name, so the check normalises before comparing.
_ZONE_ALIASES: dict[str, str] = {
    "meeting": "meeting_area",
    "pasture": "pen_pasture",
}

#: Workshop kind (lowercase, as the model passes it) -> (building
#: type, workshop subtype, width, height). Copied from
#: ``actions.WORKSHOP_CATALOG``.
_WORKSHOP_KINDS: dict[str, tuple[str, str, int, int]] = {
    "carpenter": ("Workshop", "Carpenters", 3, 3),
    "mason": ("Workshop", "Masons", 3, 3),
    "still": ("Workshop", "Still", 3, 3),
    "kitchen": ("Workshop", "Kitchen", 3, 3),
}

#: Furniture kind -> building type (the kind IS the building type in
#: DF). Copied from ``actions.FURNITURE_ITEMS`` keys.
_FURNITURE_KINDS: frozenset[str] = frozenset({
    "Bed", "Table", "Chair", "Door", "Coffin", "Chest", "Cabinet",
    "ArmorStand", "WeaponRack", "Statue", "Floodgate", "Hatch",
    "Grate", "Slab",
})

#: Queueable job name -> (numeric job_type, reaction_name or None).
#: Copied from ``actions.JOB_SPECS``. job_type 211 is CustomReaction;
#: the reaction_name selects the reaction. Plain jobs (cook) have no
#: reaction and are identified by job_type alone.
_JOB_SPECS: dict[str, tuple[int, str | None]] = {
    "brew": (211, "BREW_DRINK_FROM_PLANT"),
    "brew_fruit": (211, "BREW_DRINK_FROM_PLANT_GROWTH"),
    "cook": (115, None),
    "make_bed": (211, "MAKE WOODEN BED"),
    "make_table": (211, "MAKE WOODEN TABLE"),
    "make_chair": (211, "MAKE WOODEN CHAIR"),
    "make_door": (211, "MAKE WOODEN DOOR"),
    "make_barrel": (211, "MAKE WOODEN BARREL"),
    "make_bucket": (211, "MAKE WOODEN BUCKET"),
    "make_bin": (211, "MAKE WOODEN BIN"),
    "make_chest": (211, "MAKE WOODEN CHEST"),
    "make_cabinet": (211, "MAKE WOODEN CABINET"),
    # LP-13 (GLM T2f — the action-level specs these lacked):
    # memorial slabs are plain jobs, ConstructSlab 212 /
    # EngraveSlab 213 (LIVE values, probed 2026-12-01; the
    # fixture said 209/210 and that drift queued BringCrutch
    # jobs instead of slabs). LP-26: a stone craft is
    # the plain job MakeCrafts, fixture 83 == live 83. The
    # numbers were fixture-derived and drifted before the
    # 2026-12-04 re-derivation (PrepareMeal fixture 114 vs
    # live 115; PullLever fixture 147 vs live 149), so
    # _check_queue_job matches plain jobs by NAME (below), not
    # by these numbers — the numbers only gate the unknown-job
    # check and the manager-order naming.
    "make_slab": (212, None),
    "engrave_slab": (213, None),
    # G1/VG-37: ConstructCoffin 73 (fixture; re-probe live).
    "make_coffin": (73, None),
    "make_casket": (73, None),
    # ConstructDoor 69 (live df.job_type, seal-limits).
    "make_stone_door": (69, None),
    # R2-16: MakeCage 120 (live 2026-12-12); RR4-2 metal
    # cage is the same job type at the forge.
    "make_cage": (120, None),
    "make_metal_cage": (120, None),
    "make_craft": (83, None),
    # R2-12: ConstructBlocks 81 / MakeChain 121 (fixture;
    # re-probe live, wells PROOF bar).
    "construct_blocks": (81, None),
    "make_chain": (121, None),
    # R2-12 pumps: MakePipeSection 195 / MakeTrapComponent
    # 142 (live 2026-12-12).
    "make_pipe_section": (195, None),
    "make_corkscrew": (142, None),
}

#: Job-type name for a plain (non-reaction) job, by numeric job_type.
#: Used to name the expected manager order — and by
#: :func:`_check_queue_job`, which matches plain jobs by this NAME
#: (not by these numbers): the numbers used to drift from live
#: (PrepareMeal fixture 114 vs live 115; PullLever fixture 147
#: vs live 149) before the fixture's 2026-12-04 re-derivation,
#: and matching by name is the guard if they ever drift again.
#: (the jobs list carries the live name; the numeric id was
#: fixture-derived and drifted — the 114/115 and 147/149 gaps).
_PLAIN_JOB_TYPE_NAMES: dict[int, str] = {
    115: "PrepareMeal",
    212: "ConstructSlab",
    213: "EngraveSlab",
    83: "MakeCrafts",
}


def job_spec_name(job_type: Any, reaction: Any) -> str | None:
    """The JOB_SPECS name (``brew``, ``cook``, ...) for a queued
    job's numeric job_type + reaction_name, or None when the pair
    is not a queueable workshop job. The assembler names the
    queued jobs it shows the model with this: the catalog speaks
    JOB_SPECS names, not reaction codes or live type names, so
    "brew x15" is what the model can act on. A reaction job
    matches on both fields (CustomReaction 211 alone cannot tell
    a brew from a bed); a plain job matches on job_type alone
    (its reaction is None). A non-int job_type or a non-string
    reaction degrades to None, never a raise — the jobs collect
    carries whatever the game returned."""
    if not isinstance(job_type, int) or isinstance(job_type, bool):
        return None
    if reaction is not None and not isinstance(reaction, str):
        return None
    for name, (jt, rx) in _JOB_SPECS.items():
        if jt == job_type and rx == reaction:
            return name
    return None

#: Reaction name -> the CustomReaction job-type name it appears under.
_REACTION_JOB_TYPE_NAME = "CustomReaction"


@dataclass(frozen=True)
class Verdict:
    """The result of one postcondition check."""

    outcome: str  # "pass" | "fail" | "unverifiable"
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {"outcome": self.outcome, "reason": self.reason}


def _pass(reason: str) -> Verdict:
    return Verdict(PASS, reason)


def _fail(reason: str) -> Verdict:
    return Verdict(FAIL, reason)


def _cannot(reason: str) -> Verdict:
    return Verdict(UNVERIFIABLE, reason)


# -- input validation (malformed input fails loudly) -------------------


def _require_int(kwargs: dict[str, Any], name: str) -> int:
    value = kwargs.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(
            f"{name!r} must be an int, got {value!r}")
    return value


def _require_str(kwargs: dict[str, Any], name: str) -> str:
    value = kwargs.get(name)
    if not isinstance(value, str) or not value:
        raise ValueError(
            f"{name!r} must be a non-empty string, got {value!r}")
    return value


def _require_bool(kwargs: dict[str, Any], name: str) -> bool:
    value = kwargs.get(name)
    if not isinstance(value, bool):
        raise ValueError(
            f"{name!r} must be a bool, got {value!r}")
    return value


def _require_pos(kwargs: dict[str, Any], name: str) -> tuple[int, int, int]:
    value = kwargs.get(name)
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(isinstance(v, bool) or not isinstance(v, int)
                   for v in value)):
        raise ValueError(
            f"{name!r} must be 3 ints, got {value!r}")
    return (value[0], value[1], value[2])


def _require_box(kwargs: dict[str, Any], name: str) -> tuple[int, ...]:
    value = kwargs.get(name)
    if (not isinstance(value, (list, tuple)) or len(value) != 6
            or any(isinstance(v, bool) or not isinstance(v, int)
                   for v in value)):
        raise ValueError(
            f"{name!r} must be 6 ints, got {value!r}")
    return tuple(value)


def _optional_int(kwargs: dict[str, Any], name: str,
                  default: int) -> int:
    if name not in kwargs or kwargs[name] is None:
        return default
    return _require_int(kwargs, name)


# -- state readers ------------------------------------------------------


def _section(state: dict[str, Any],
             name: str) -> dict[str, Any] | None:
    section = state.get(name)
    return section if isinstance(section, dict) else None


def _buildings(state: dict[str, Any]) -> list[dict[str, Any]] | None:
    section = _section(state, "buildings")
    if section is None:
        return None
    entries = section.get("list")
    if not isinstance(entries, list):
        return None
    # A malformed state could carry non-dict entries; drop them
    # rather than letting a predicate crash on them.
    return [e for e in entries if isinstance(e, dict)]


def _jobs(state: dict[str, Any]) -> dict[str, Any] | None:
    return _section(state, "jobs")


def _job_list(state: dict[str, Any]) -> list[dict[str, Any]] | None:
    section = _jobs(state)
    if section is None:
        return None
    entries = section.get("list")
    if not isinstance(entries, list):
        return None
    return [e for e in entries if isinstance(e, dict)]


def _stocks(state: dict[str, Any]) -> dict[str, Any] | None:
    return _section(state, "stocks")


def _units(state: dict[str, Any]) -> dict[str, Any] | None:
    return _section(state, "units")


def _stock_number(state: dict[str, Any], key: str) -> int | None:
    stocks = _stocks(state)
    if stocks is None:
        return None
    value = stocks.get(key)
    return value if isinstance(value, int) and not isinstance(
        value, bool) else None


def _center(building: dict[str, Any]) -> tuple[int, int, int] | None:
    center = building.get("center")
    if (not isinstance(center, (list, tuple)) or len(center) != 3
            or any(isinstance(v, bool) or not isinstance(v, int)
                    for v in center)):
        return None
    return (center[0], center[1], center[2])


def _describe_building(building: dict[str, Any]) -> str:
    kind = building.get("subtype") or building.get("type") or "?"
    center = _center(building)
    where = f" @ {center}" if center is not None else ""
    return f"{kind} #{building.get('id')}{where}"


def _rect_overlap(building: dict[str, Any], x: int, y: int, z: int,
                  width: int, height: int) -> bool:
    """True when the building's rect overlaps the (x, y, z, w, h) rect."""
    try:
        x1, y1, x2, y2, bz = (building["x1"], building["y1"],
                              building["x2"], building["y2"],
                              building["z"])
    except (KeyError, TypeError):
        return False
    if any(isinstance(v, bool) or not isinstance(v, int)
           for v in (x1, y1, x2, y2, bz)):
        return False
    return (bz == z and x1 <= x + width - 1 and x2 >= x
            and y1 <= y + height - 1 and y2 >= y)


def _appeared(before: list[dict[str, Any]] | None,
              after: list[dict[str, Any]],
              predicate: Any) -> tuple[list[dict[str, Any]], bool]:
    """Entries in ``after`` matching ``predicate`` that are new.

    Returns (matched_after, is_new): ``is_new`` is True when at
    least one match has an id that was not present in ``before``.
    When ``before`` is None (no section to compare against) the
    check is existence-only and ``is_new`` is True when anything
    matched — the reason must say so.
    """
    matched = [e for e in after if predicate(e)]
    if before is None:
        return matched, bool(matched)
    before_ids = {e.get("id") for e in before
                  if isinstance(e, dict)}
    new = [e for e in matched if e.get("id") not in before_ids]
    return matched, bool(new)


def _new_note(before_list: list[dict[str, Any]] | None) -> str:
    """Honesty note when the before-state lacked the section.

    Without a before-list the check is existence-only, not proof
    the building is new — the pass reason must say so.
    """
    if before_list is None:
        return (" (state_before had no buildings section, so this "
                "is existence-only, not proof the building is new)")
    return ""


def _job_matches(job: dict[str, Any], job_type: int,
                 reaction: str | None) -> bool:
    if job.get("job_type") != job_type:
        return False
    if reaction is not None:
        return job.get("reaction") == reaction
    return True


def _count_jobs(state: dict[str, Any], job_type: int,
                reaction: str | None) -> int | None:
    entries = _job_list(state)
    if entries is None:
        return None
    return sum(1 for j in entries
               if isinstance(j, dict)
               and _job_matches(j, job_type, reaction))


def _valid_job_id(job: dict[str, Any]) -> int | None:
    job_id = job.get("id")
    if isinstance(job_id, int) and not isinstance(job_id, bool):
        return job_id
    return None


def _job_delta(before_jobs: list[dict[str, Any]],
               after_jobs: list[dict[str, Any]]
               ) -> tuple[int, int, list[int], list[int]]:
    """(landed, cleared, new_ids, gone_ids) for matched jobs.

    LP-7: a net count delta false-fails when a pre-existing
    matching job completes concurrently with the action — queue
    x1 with 2 brews before, 1 completes and the new one lands:
    counts go 2 -> 2 (delta 0) and the old verdict said fail
    while the new job sat in the list. Identity is the
    evidence: matching ids in ``after`` that were not matching
    in ``before`` landed, whatever the net count did; matching
    ids that vanished cleared, whatever replaced them.

    ``landed`` is the larger of the new-id count and the
    effective count delta, so a matched job with a missing/
    malformed id (identity unknowable) still counts through
    the delta exactly as before. Effective counts deduplicate
    valid ids, so a duplicated list entry cannot manufacture
    a second landed job. ``cleared`` is the mirror image.
    """
    def effective(jobs: list[dict[str, Any]]) -> int:
        ids = {_valid_job_id(j) for j in jobs}
        ids.discard(None)
        malformed = sum(1 for j in jobs
                        if _valid_job_id(j) is None)
        return len(ids) + malformed

    before_ids = {_valid_job_id(j) for j in before_jobs}
    before_ids.discard(None)
    after_ids = {_valid_job_id(j) for j in after_jobs}
    after_ids.discard(None)
    new_ids = sorted(after_ids - before_ids)
    gone_ids = sorted(before_ids - after_ids)
    delta = effective(after_jobs) - effective(before_jobs)
    landed = max(delta, len(new_ids))
    cleared = max(-delta, len(gone_ids))
    return landed, cleared, new_ids, gone_ids


def _identity_note(new_ids: list[int], gone_ids: list[int]) -> str:
    """The LP-7 clause naming new/gone matching job ids, or ""
    when identity adds nothing to the count delta."""
    parts = []
    if new_ids:
        parts.append(
            "new matching job id(s) "
            + ", ".join(str(i) for i in new_ids[:5]))
    if gone_ids:
        parts.append(
            "matching job id(s) gone (completed/cancelled "
            "concurrently) "
            + ", ".join(str(i) for i in gone_ids[:5]))
    return "; " + "; ".join(parts) if parts else ""


def _item_units(state: dict[str, Any], item_type: str) -> int | None:
    """Units of one item type from the items section, or None."""
    section = _section(state, "items")
    if section is None:
        return None
    entries = section.get("by_type")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if (isinstance(entry, dict)
                and str(entry.get("type") or "").upper()
                == item_type.upper()):
            units = entry.get("units")
            if isinstance(units, int) and not isinstance(units, bool):
                return units
    return 0


def _item_stacks(state: dict[str, Any], item_type: str) -> int | None:
    """Stacks of one item type from the items section, or None.

    The twin of :func:`_item_units`: cooking is verified by
    stacks, not units — a manager-order meal replaces one raw
    food stack with one FOOD stack of the same size, so the unit
    total never moves (live 2026-12-04, scratch fort: food
    32u/7 stacks before and after every cook, FOOD stacks 0 -> 6
    over six meals). An absent by_type entry reads as 0 stacks
    (the section is present and lists every type it saw), while
    a missing items section reads as None (unverifiable).
    """
    section = _section(state, "items")
    if section is None:
        return None
    entries = section.get("by_type")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if (isinstance(entry, dict)
                and str(entry.get("type") or "").upper()
                == item_type.upper()):
            stacks = entry.get("stacks")
            if isinstance(stacks, int) and not isinstance(stacks, bool):
                return stacks
    return 0


def _bar_units(state: dict[str, Any], product: str) -> int | None:
    """Units of BAR|INORGANIC:<product> from the stocks section's
    by_material, or None when the section is missing.

    The twin of :func:`_item_units` for bars: by_material rows
    are {type, material, units} (stocks.lua), and a bar reads as
    BAR|INORGANIC:GOLD — never BAR|METAL:GOLD. An absent row
    reads as 0 bars (the section is present and lists every
    material it saw), while a missing stocks section reads as
    None (unverifiable). This module inlines its tables (no
    harness imports), so the product token comes from kwargs —
    never from an ore->metal table here.
    """
    section = _section(state, "stocks")
    if section is None:
        return None
    entries = section.get("by_material")
    if not isinstance(entries, list):
        return None
    want = "INORGANIC:" + str(product or "").upper()
    for entry in entries:
        if (isinstance(entry, dict) and entry.get("type") == "BAR"
                and entry.get("material") == want):
            units = entry.get("units")
            if isinstance(units, int) and not isinstance(units, bool):
                return units
    return 0


def _weapon_units(state: dict[str, Any], product: str) -> int | None:
    """Units of WEAPON|INORGANIC:<product> from the stocks
    section's by_material, or None when the section is missing.

    The twin of :func:`_bar_units` for forged weapons: the
    stocks.lua by_material gate carries WEAPON rows, and a gold
    weapon reads as WEAPON|INORGANIC:GOLD — never WEAPON|GOLD.
    An absent row reads as 0 weapons (the section is present and
    lists every material it saw), while a missing stocks section
    reads as None (unverifiable).
    """
    section = _section(state, "stocks")
    if section is None:
        return None
    entries = section.get("by_material")
    if not isinstance(entries, list):
        return None
    want = "INORGANIC:" + str(product or "").upper()
    for entry in entries:
        if (isinstance(entry, dict) and entry.get("type") == "WEAPON"
                and entry.get("material") == want):
            units = entry.get("units")
            if isinstance(units, int) and not isinstance(units, bool):
                return units
    return 0


def _pending_manager_order_amount(state: dict[str, Any],
                                  job_type_name: str,
                                  order_id: Any = None) -> int | None:
    """Total amount_left on manager orders of one job type, or
    None when the jobs section has no manager orders to read.

    An order that is dispatched but not yet finished still holds
    its amount_left: a pending PrepareMeal order is a cook in
    progress, not a cook that never happened. When ``order_id``
    is given, only that order counts: a stale pending order from
    an earlier task must not pass this task's verification (gate
    fix-up 2026-12-04 — a timed-out task:cook leaves its order
    pending, and an unscoped pending pass would report the next
    task's meal-less finish as a success).
    """
    orders = _manager_orders(state)
    if orders is None:
        return None
    total = 0
    for order in orders:
        if not isinstance(order, dict):
            continue
        name = order.get("job_type_name")
        if not isinstance(name, str):
            continue
        if name.lower() != job_type_name.lower():
            continue
        if order_id is not None and order.get("id") != order_id:
            continue
        left = order.get("amount_left")
        if isinstance(left, int) and not isinstance(left, bool):
            total += left
    return total


# -- build-like actions ---------------------------------------------------


def _check_build_workshop(kwargs: dict[str, Any],
                          before: dict[str, Any],
                          after: dict[str, Any]) -> Verdict:
    kind = _require_str(kwargs, "kind").strip().lower()
    pos = _require_pos(kwargs, "pos")
    spec = _WORKSHOP_KINDS.get(kind)
    if spec is None:
        return _cannot(
            f"unknown workshop kind {kind!r} (known: "
            f"{', '.join(sorted(_WORKSHOP_KINDS))}); the verifier "
            f"cannot name what to look for")
    btype, subtype, width, height = spec
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        if b.get("type") != btype or b.get("subtype") != subtype:
            return False
        center = _center(b)
        if center is None:
            return False
        return (center[2] == pos[2]
                and pos[0] <= center[0] < pos[0] + width
                and pos[1] <= center[1] < pos[1] + height)

    matched, is_new = _appeared(before_list, after_list, predicate)
    if matched and is_new:
        found = _describe_building(matched[0])
        return _pass(f"{subtype} workshop built at {pos}: {found}"
                     f"{_new_note(before_list)}")
    # VG-34: the build waited on an already-under-construction
    # workshop instead of placing a second one (actions
    # build_workshop's pending-construction guard). No new
    # workshop appears at the requested pos — but a same-subtype
    # workshop that was under construction (stage 0) in the
    # before-state stands built (stage 1+) in the after-state
    # under the SAME id. That is the guard's claimed effect, and
    # it passes here. The same-id stage advance is the evidence,
    # so a workshop that merely exists elsewhere (a new id, no
    # stage advance — the test_build_elsewhere_fails shape) still
    # fails below, and a stage-0 workshop that never advanced
    # fails too.
    if before_list is not None:
        before_by_id = {e.get("id"): e for e in before_list}
        for after_b in after_list:
            if after_b.get("type") != btype \
                    or after_b.get("subtype") != subtype:
                continue
            before_b = before_by_id.get(after_b.get("id"))
            if before_b is None:
                continue
            stage_before = before_b.get("construction_stage")
            stage_after = after_b.get("construction_stage")
            if (isinstance(stage_before, int)
                    and not isinstance(stage_before, bool)
                    and stage_before == 0
                    and isinstance(stage_after, int)
                    and not isinstance(stage_after, bool)
                    and stage_after >= 1):
                return _pass(
                    f"{subtype} workshop "
                    f"{_describe_building(after_b)} completed "
                    f"construction (stage 0 -> {stage_after}); no "
                    f"new workshop was placed at {pos} (VG-34 "
                    f"pending-construction guard)")
    same_subtype = [b for b in after_list
                    if b.get("type") == btype
                    and b.get("subtype") == subtype]
    if same_subtype:
        places = ", ".join(_describe_building(b)
                           for b in same_subtype[:3])
        return _fail(
            f"expected a new {subtype} workshop at {pos} "
            f"({width}x{height}); the {subtype} workshops in "
            f"state_after are {places} — none is new at that site")
    return _fail(
        f"expected a new {subtype} workshop at {pos} "
        f"({width}x{height}); no {subtype} workshop in state_after "
        f"at all")


def _check_build_depot(kwargs: dict[str, Any],
                       before: dict[str, Any],
                       after: dict[str, Any]) -> Verdict:
    pos = _require_pos(kwargs, "pos")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        if b.get("type") != "TradeDepot":
            return False
        center = _center(b)
        if center is None:
            return False
        return (center[2] == pos[2]
                and pos[0] <= center[0] < pos[0] + 5
                and pos[1] <= center[1] < pos[1] + 5)

    matched, is_new = _appeared(before_list, after_list, predicate)
    if matched and is_new:
        found = _describe_building(matched[0])
        return _pass(f"trade depot built at {pos}: {found}"
                     f"{_new_note(before_list)}")
    depots = [b for b in after_list if b.get("type") == "TradeDepot"]
    if depots:
        places = ", ".join(_describe_building(b) for b in depots[:3])
        return _fail(
            f"expected a new trade depot at {pos} (5x5); the depots "
            f"in state_after are {places} — none is new at that site")
    return _fail(
        f"expected a new trade depot at {pos} (5x5); no trade depot "
        f"in state_after at all")


def _check_build_trap(kwargs: dict[str, Any],
                      before: dict[str, Any],
                      after: dict[str, Any]) -> Verdict:
    pos = _require_pos(kwargs, "pos")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        return (b.get("type") == "Trap"
                and _rect_overlap(b, pos[0], pos[1], pos[2], 1, 1))

    matched, is_new = _appeared(before_list, after_list, predicate)
    if matched and is_new:
        found = _describe_building(matched[0])
        return _pass(f"trap built at {pos}: {found}"
                     f"{_new_note(before_list)}")
    traps = [b for b in after_list if b.get("type") == "Trap"]
    if traps:
        places = ", ".join(_describe_building(b) for b in traps[:3])
        return _fail(
            f"expected a new trap at {pos} (1x1); the traps in "
            f"state_after are {places} — none is new at that site")
    return _fail(
        f"expected a new trap at {pos} (1x1); no trap in "
        f"state_after at all")


def _check_build_lever(kwargs: dict[str, Any],
                       before: dict[str, Any],
                       after: dict[str, Any]) -> Verdict:
    pos = _require_pos(kwargs, "pos")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        return (b.get("type") == "Trap"
                and b.get("trap_type") in (None, "Lever")
                and _rect_overlap(b, pos[0], pos[1], pos[2], 1, 1))

    matched, is_new = _appeared(before_list, after_list, predicate)
    if matched and is_new:
        found = _describe_building(matched[0])
        return _pass(f"lever built at {pos}: {found}"
                     f"{_new_note(before_list)}")
    levers = [b for b in after_list
              if b.get("type") == "Trap"
              and b.get("trap_type") in (None, "Lever")]
    if levers:
        places = ", ".join(_describe_building(b) for b in levers[:3])
        return _fail(
            f"expected a new lever at {pos} (1x1); the levers in "
            f"state_after are {places} — none is new at that site")
    return _fail(
        f"expected a new lever at {pos} (1x1); no lever in "
        f"state_after at all")


def _check_lever_job(kwargs: dict[str, Any],
                     before: dict[str, Any],
                     after: dict[str, Any],
                     job_type_name: str, what: str) -> Verdict:
    """One new lever job of ``job_type_name`` in the jobs list.

    LP-7: identity, not net count — a pre-existing lever job
    completing concurrently must not cancel the new one out
    of the verdict (see _job_delta). A job that itself
    completed between the states still leaves no trace, so
    this check needs a promptly collected state_after.
    """
    before_list = _job_list(before)
    after_list = _job_list(after)
    if before_list is None or after_list is None:
        return _cannot("one of the states has no jobs section")
    before_jobs = [j for j in before_list
                   if j.get("type") == job_type_name]
    after_jobs = [j for j in after_list
                  if j.get("type") == job_type_name]
    n_before, n_after = len(before_jobs), len(after_jobs)
    delta = n_after - n_before
    landed, _cleared, new_ids, gone_ids = _job_delta(
        before_jobs, after_jobs)
    note = _identity_note(new_ids, gone_ids)
    if landed >= 1:
        return _pass(f"{what}: {job_type_name} jobs "
                     f"{n_before} -> {n_after} (delta {delta}){note}")
    return _fail(f"expected 1 new {job_type_name} job ({what}), "
                 f"but matching jobs went {n_before} -> {n_after} "
                 f"(delta {delta}){note}")


def _check_pull_lever(kwargs: dict[str, Any],
                      before: dict[str, Any],
                      after: dict[str, Any]) -> Verdict:
    lever_id = _require_int(kwargs, "lever_id")
    return _check_lever_job(kwargs, before, after, "PullLever",
                            f"pull on lever #{lever_id}")


def _check_link_lever(kwargs: dict[str, Any],
                      before: dict[str, Any],
                      after: dict[str, Any]) -> Verdict:
    lever_id = _require_int(kwargs, "lever_id")
    target_id = _require_int(kwargs, "target_id")
    return _check_lever_job(
        kwargs, before, after, "LinkBuildingToTrigger",
        f"link of lever #{lever_id} to building #{target_id}")


def _check_build_farm_plot(kwargs: dict[str, Any],
                           before: dict[str, Any],
                           after: dict[str, Any]) -> Verdict:
    x = _require_int(kwargs, "x")
    y = _require_int(kwargs, "y")
    z = _require_int(kwargs, "z")
    width = _optional_int(kwargs, "width", 3)
    height = _optional_int(kwargs, "height", 3)
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        return (b.get("type") == "FarmPlot"
                and _rect_overlap(b, x, y, z, width, height))

    matched, is_new = _appeared(before_list, after_list, predicate)
    if matched and is_new:
        found = _describe_building(matched[0])
        return _pass(f"farm plot built at ({x},{y},{z}) "
                     f"({width}x{height}): {found}"
                     f"{_new_note(before_list)}")
    plots = [b for b in after_list if b.get("type") == "FarmPlot"]
    if plots:
        places = ", ".join(_describe_building(b) for b in plots[:3])
        return _fail(
            f"expected a new farm plot at ({x},{y},{z}) "
            f"({width}x{height}); the farm plots in state_after "
            f"are {places} — none is new at that site")
    return _fail(
        f"expected a new farm plot at ({x},{y},{z}) "
        f"({width}x{height}); no farm plot in state_after at all")


def _check_set_farm_crop(kwargs: dict[str, Any],
                         before: dict[str, Any],
                         after: dict[str, Any]) -> Verdict:
    _require_int(kwargs, "building_id")
    _require_str(kwargs, "plant")
    # The observe state carries no farm-plot crop field: there is
    # nothing in either state that could show the crop changed.
    return _cannot(
        "the observe state carries no farm-plot crop field, so the "
        "crop cannot be re-verified from state; the action's own "
        "plant_id read-back is the evidence for set_farm_crop")


def _check_set_kitchen_exclusion(kwargs: dict[str, Any],
                                 before: dict[str, Any],
                                 after: dict[str, Any]) -> Verdict:
    # VG-52: the kitchen section DOES carry the effect (unlike
    # set_farm_crop) — the exclusion is listed under
    # kitchen.brewable when present, absent when cleared. The
    # before state is not needed: the after state shows the
    # requested state directly, whether the action wrote it or it
    # was already so (the action is idempotent).
    plant = _require_str(kwargs, "plant")
    exc_type = kwargs.get("exc_type", "cook")
    if exc_type is None:
        exc_type = "cook"
    if not isinstance(exc_type, str) or not exc_type:
        raise ValueError(
            f"'exc_type' must be a non-empty string, got {exc_type!r}")
    if exc_type not in ("cook", "brew"):
        return _cannot(
            f"unknown exc_type {exc_type!r} (want 'cook' or 'brew'); "
            f"the verifier cannot name what to look for")
    enable = kwargs.get("enable", True)
    if enable is None:
        enable = True
    if not isinstance(enable, bool):
        raise ValueError(
            f"'enable' must be a bool, got {enable!r}")
    kitchen = _section(after, "kitchen")
    if kitchen is None:
        return _cannot("state_after has no kitchen section")
    brewable = kitchen.get("brewable")
    if not isinstance(brewable, list):
        return _cannot(
            "state_after kitchen section has no brewable list")
    present = any(
        isinstance(e, dict) and e.get("plant") == plant
        and str(e.get("type") or "").lower() == exc_type
        for e in brewable)
    if enable:
        if present:
            return _pass(
                f"{plant} is {exc_type}-forbidden in the kitchen "
                f"section")
        others = [str(e.get("plant")) for e in brewable
                  if isinstance(e, dict)
                  and isinstance(e.get("plant"), str)]
        return _fail(
            f"expected {plant} {exc_type}-forbidden in the kitchen "
            f"section; the {exc_type}-forbidden brewables there are "
            f"{', '.join(others) or 'none'}")
    if not present:
        return _pass(
            f"{plant} is not {exc_type}-forbidden in the kitchen "
            f"section")
    return _fail(
        f"expected {plant} {exc_type} allowed, but the exclusion "
        f"is still listed in the kitchen section")


def _check_set_item_forbidden(kwargs: dict[str, Any],
                              before: dict[str, Any],
                              after: dict[str, Any]) -> Verdict:
    _require_int(kwargs, "item_id")
    enable = kwargs.get("enable", True)
    if enable is None:
        enable = True
    if not isinstance(enable, bool):
        raise ValueError(
            f"'enable' must be a bool, got {enable!r}")
    # The observe state carries no per-item forbid field: the items
    # section is aggregate by-type counts (stocks.lua), so no state
    # could show one item's flag changed.
    return _cannot(
        "the observe state carries no per-item forbid field, so the "
        "flag cannot be re-verified from state; the action's own "
        "flag read-back is the evidence for set_item_forbidden")


def _check_lock_door(kwargs: dict[str, Any],
                     before: dict[str, Any],
                     after: dict[str, Any]) -> Verdict:
    """lock_door verified from the buildings section: the door
    must exist after, be a Door, and read forbidden. The field
    is buildings.lua's ``forbidden`` (door_flags.forbidden) —
    a state without it (an old collect) is unverifiable, never
    a pass on the action's word alone."""
    building_id = _require_int(kwargs, "building_id")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    target = next((b for b in after_list
                   if b.get("id") == building_id), None)
    if target is None:
        return _fail(
            f"building bldg_{building_id} is absent after lock_door "
            f"(it was deconstructed, or the id is wrong)")
    if target.get("type") != "Door":
        return _fail(
            f"building bldg_{building_id} is a "
            f"{target.get('type')}, not a Door — lock_door "
            f"locked nothing")
    if target.get("forbidden") is True:
        return _pass(
            f"door bldg_{building_id} is locked (forbidden) after "
            f"lock_door")
    if target.get("forbidden") is None:
        return _cannot(
            "the buildings section carries no forbidden field "
            "for this door, so the lock cannot be re-verified "
            "from state")
    return _fail(
        f"door bldg_{building_id} is not locked after lock_door "
        f"(forbidden reads false)")


def _check_unlock_door(kwargs: dict[str, Any],
                       before: dict[str, Any],
                       after: dict[str, Any]) -> Verdict:
    """unlock_door verified from the buildings section: the door
    must exist after, be a Door, and read not-forbidden. The
    field is buildings.lua's ``forbidden``
    (door_flags.forbidden) — a state without it (an old
    collect) is unverifiable, never a pass on the action's word
    alone. Unlike the lock, the door need not read closed: an
    open door unlocks fine, it just becomes passable.
    """
    building_id = _require_int(kwargs, "building_id")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    target = next((b for b in after_list
                   if b.get("id") == building_id), None)
    if target is None:
        return _fail(
            f"building bldg_{building_id} is absent after unlock_door "
            f"(it was deconstructed, or the id is wrong)")
    if target.get("type") != "Door":
        return _fail(
            f"building bldg_{building_id} is a "
            f"{target.get('type')}, not a Door — unlock_door "
            f"unlocked nothing")
    if target.get("forbidden") is False:
        return _pass(
            f"door bldg_{building_id} is unlocked (not forbidden) "
            f"after unlock_door")
    if target.get("forbidden") is None:
        return _cannot(
            "the buildings section carries no forbidden field "
            "for this door, so the unlock cannot be re-verified "
            "from state")
    return _fail(
        f"door bldg_{building_id} is still locked after unlock_door "
        f"(forbidden reads true)")


def _check_build_furniture(kwargs: dict[str, Any],
                           before: dict[str, Any],
                           after: dict[str, Any]) -> Verdict:
    kind = _require_str(kwargs, "kind")
    pos = _require_pos(kwargs, "pos")
    if kind not in _FURNITURE_KINDS:
        return _cannot(
            f"unknown furniture kind {kind!r} (known: "
            f"{', '.join(sorted(_FURNITURE_KINDS))}); the verifier "
            f"cannot name what to look for")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        return (b.get("type") == kind
                and _center(b) == pos)

    matched, is_new = _appeared(before_list, after_list, predicate)
    if matched and is_new:
        found = _describe_building(matched[0])
        return _pass(f"{kind} built at {pos}: {found}"
                     f"{_new_note(before_list)}")
    same = [b for b in after_list if b.get("type") == kind]
    if same:
        places = ", ".join(_describe_building(b) for b in same[:3])
        return _fail(
            f"expected a new {kind} at {pos}; the {kind}s in "
            f"state_after are {places} — none is new at that site")
    return _fail(f"expected a new {kind} at {pos}; no {kind} in "
                 f"state_after at all")


def _check_build_well(kwargs: dict[str, Any],
                      before: dict[str, Any],
                      after: dict[str, Any]) -> Verdict:
    """build_well verified from buildings: a NEW Well at pos.
    Water/active state is not in the observe state, so only
    existence + site are verified — never "active"."""
    pos = _require_pos(kwargs, "pos")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        return (b.get("type") == "Well"
                and _center(b) == pos)

    matched, is_new = _appeared(before_list, after_list,
                                predicate)
    if matched and is_new:
        return _pass(
            f"Well built at {pos}: "
            f"{_describe_building(matched[0])}"
            f"{_new_note(before_list)}; active/dry is not "
            f"carried in the observe state")
    return _fail(f"expected a new Well at {pos}; none is new "
                 f"at that site in state_after")


def _check_build_pump(kwargs: dict[str, Any],
                      before: dict[str, Any],
                      after: dict[str, Any]) -> Verdict:
    """build_pump verified from buildings: a NEW ScrewPump
    whose rect covers the input tile. Direction/water state
    is not in the observe state, so only existence + site
    are verified — never "pumping"."""
    pos = _require_pos(kwargs, "pos")
    direction = kwargs.get("direction")
    if direction not in ("north", "south", "east", "west"):
        return _cannot(f"bad direction {direction!r}")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        return (b.get("type") == "ScrewPump"
                and _rect_overlap(b, pos[0], pos[1], pos[2],
                                  1, 1))

    matched, is_new = _appeared(before_list, after_list,
                                predicate)
    if matched and is_new:
        return _pass(
            f"ScrewPump built at input {pos} pumping "
            f"{direction}: {_describe_building(matched[0])}"
            f"{_new_note(before_list)}; pumping itself is "
            f"not carried in the observe state")
    return _fail(f"expected a new ScrewPump covering input "
                 f"{pos}; none is new at that site in "
                 f"state_after")


def _check_create_stockpile(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    _require_str(kwargs, "category")
    pos = _require_pos(kwargs, "pos")
    width = _optional_int(kwargs, "width", 1)
    height = _optional_int(kwargs, "height", 1)
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)

    def predicate(b: dict[str, Any]) -> bool:
        return (b.get("type") == "Stockpile"
                and _rect_overlap(b, pos[0], pos[1], pos[2],
                                  width, height))

    matched, is_new = _appeared(before_list, after_list, predicate)
    if matched and is_new:
        found = _describe_building(matched[0])
        # The stockpile category is not carried in the observe
        # state: existence + rect are verified, the category is not.
        return _pass(
            f"stockpile exists at {pos} ({width}x{height}): {found}; "
            f"the category is not carried in the observe state, so "
            f"the category itself was not re-verified"
            f"{_new_note(before_list)}")
    piles = [b for b in after_list if b.get("type") == "Stockpile"]
    if piles:
        places = ", ".join(_describe_building(b) for b in piles[:3])
        return _fail(
            f"expected a new stockpile at {pos} ({width}x{height}); "
            f"the stockpiles in state_after are {places} — none is "
            f"new at that site")
    return _fail(
        f"expected a new stockpile at {pos} ({width}x{height}); no "
        f"stockpile in state_after at all")


def _check_create_zone(kwargs: dict[str, Any],
                       before: dict[str, Any],
                       after: dict[str, Any]) -> Verdict:
    zone_type = _require_str(kwargs, "zone_type")
    pos = _require_pos(kwargs, "pos")
    width = _optional_int(kwargs, "width", 5)
    height = _optional_int(kwargs, "height", 5)
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    before_list = _buildings(before)
    # The buildings section names a zone by its building_type
    # ("Civzone"), never "ActivityZone" — that is the
    # df.civzone_type value, not the building type (live proof
    # 2026-12-04: a hospital zone created by create_zone reads
    # back as Civzone #31 with zone_kind "hospital", and the old
    # "ActivityZone" predicate failed the postcondition even
    # though the zone existed). The kind is checked when the
    # entry carries zone_kind (buildings.lua emits it since
    # R2-11); a kind-less entry matches on type + rect only,
    # never rejected for a missing field. The doc-short names
    # ("meeting", "pasture") map to the live kinds, mirroring
    # placement.SUBTYPE_ALIASES["zone"].
    want = _ZONE_ALIASES.get(zone_type, zone_type)

    def predicate(b: dict[str, Any]) -> bool:
        if b.get("type") != "Civzone":
            return False
        if not _rect_overlap(b, pos[0], pos[1], pos[2],
                             width, height):
            return False
        kind = b.get("zone_kind")
        return kind is None or kind == want

    matched, is_new = _appeared(before_list, after_list, predicate)
    if matched and is_new:
        found = _describe_building(matched[0])
        return _pass(f"activity zone exists at {pos} "
                     f"({width}x{height}): {found}"
                     f"{_new_note(before_list)}")
    zones = [b for b in after_list
             if b.get("type") == "Civzone"]
    if zones:
        places = ", ".join(_describe_building(b) for b in zones[:3])
        return _fail(
            f"expected a new activity zone at {pos} "
            f"({width}x{height}); the zones in state_after are "
            f"{places} — none is new at that site")
    return _fail(
        f"expected a new activity zone at {pos} ({width}x{height}); "
        f"no activity zone in state_after at all")


def _check_set_coffin_burial(kwargs: dict[str, Any],
                             before: dict[str, Any],
                             after: dict[str, Any]) -> Verdict:
    """set_coffin_burial verified from the buildings section:
    the coffin must exist after, be a Coffin, and read
    burial_citizens matching the request. A state without the
    field (old collect / UNVERIFIED Lua field) is
    unverifiable, never a pass on the action's word."""
    building_id = _require_int(kwargs, "building_id")
    want = kwargs.get("allow_citizens", True)
    if not isinstance(want, bool):
        return _cannot("allow_citizens is not a bool")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    target = next((b for b in after_list
                   if b.get("id") == building_id), None)
    if target is None:
        return _fail(
            f"building bldg_{building_id} is absent after "
            f"set_coffin_burial")
    if target.get("type") != "Coffin":
        return _fail(
            f"building bldg_{building_id} is a "
            f"{target.get('type')}, not a Coffin")
    got = target.get("burial_citizens")
    if got is want:
        return _pass(
            f"coffin bldg_{building_id} burial_citizens="
            f"{got} after set_coffin_burial")
    if got is None:
        return _cannot(
            "the buildings section carries no burial_citizens "
            "field for this coffin (UNVERIFIED 47.x tomb "
            "fields), so burial cannot be re-verified")
    return _fail(
        f"coffin bldg_{building_id} burial_citizens={got!r}, "
        f"want {want!r}")


def _check_designate_jail(kwargs: dict[str, Any],
                          before: dict[str, Any],
                          after: dict[str, Any]) -> Verdict:
    """designate_jail verified from the buildings section: the
    restraint must exist after, be a Chain/Cage, and read
    is_room AND justice True (the 47.05 jail designation,
    r2-16-dungeon live). A state without the fields (old
    collect) is unverifiable, never a pass on the action's
    word."""
    building_id = _require_int(kwargs, "building_id")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    target = next((b for b in after_list
                   if b.get("id") == building_id), None)
    if target is None:
        return _fail(
            f"building bldg_{building_id} is absent after "
            f"designate_jail")
    if target.get("type") not in ("Chain", "Cage"):
        return _fail(
            f"building bldg_{building_id} is a "
            f"{target.get('type')}, not a Chain/Cage restraint")
    got = target.get("is_room")
    justice = target.get("justice")
    if got is True and justice is True:
        return _pass(
            f"{target.get('type')} bldg_{building_id} "
            f"is_room=True justice=True after designate_jail "
            f"(designated jail cell)")
    if got is None or justice is None:
        return _cannot(
            "the buildings section carries no is_room/justice "
            "fields for this restraint (old collect), so the "
            "jail designation cannot be re-verified")
    return _fail(
        f"restraint bldg_{building_id} is_room={got!r} "
        f"justice={justice!r} after designate_jail, "
        f"want both True")


def _check_activate_justice(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    """activate_justice verified from the justice section:
    justice_active must read True after (the status-screen
    flip, r2-16-remainder4 live). A state without the field
    is unverifiable, never a pass on the action's word."""
    section = _section(after, "justice")
    if not isinstance(section, dict):
        return _cannot("state_after has no justice section")
    got = section.get("justice_active")
    if got is True:
        return _pass("justice_active=True after activate_justice")
    if got is None:
        return _cannot(
            "the justice section carries no justice_active "
            "field (old collect), so activation cannot be "
            "re-verified")
    return _fail(
        f"justice_active={got!r} after activate_justice, "
        f"want True")


def _burrows(state: dict[str, Any]) -> dict[str, Any] | None:
    return _section(state, "burrows")


def _burrow_list(state: dict[str, Any]) -> list[dict[str, Any]] | None:
    section = _burrows(state)
    if section is None:
        return None
    entries = section.get("burrows")
    if not isinstance(entries, list):
        return None
    return [e for e in entries if isinstance(e, dict)]


def _check_create_burrow(kwargs: dict[str, Any],
                         before: dict[str, Any],
                         after: dict[str, Any]) -> Verdict:
    # The kwarg is burrow_name, not name: act(client, name, ...)
    # would collide with an action parameter literally called
    # "name" (caught by the offline action tests, 2026-12-04).
    name = _require_str(kwargs, "burrow_name")
    rect = kwargs.get("rect")
    if (not isinstance(rect, (list, tuple)) or len(rect) != 6
            or any(isinstance(v, bool) or not isinstance(v, int)
                    for v in rect)):
        raise ValueError(f"rect must be 6 ints, got {rect!r}")
    x0, y0, z0, x1, y1, z1 = rect
    if not (x0 <= x1 and y0 <= y1 and z0 == z1):
        raise ValueError(
            f"rect must be one z-level with x0<=x1, y0<=y1, "
            f"got {rect!r}")
    expected_tiles = (x1 - x0 + 1) * (y1 - y0 + 1)
    after_list = _burrow_list(after)
    if after_list is None:
        return _cannot("state_after has no burrows section")
    before_list = _burrow_list(before)

    def predicate(b: dict[str, Any]) -> bool:
        return b.get("name") == name

    matched, is_new = _appeared(before_list, after_list, predicate)
    if not matched:
        return _fail(f"expected a new burrow {name!r} in "
                     f"state_after; the burrows there are "
                     f"{[b.get('name') for b in after_list[:3]]}")
    if not is_new:
        return _fail(f"burrow {name!r} exists in state_after "
                     f"but was already there in state_before — "
                     f"not a new burrow")
    burrow = matched[0]
    if burrow.get("tiles") != expected_tiles:
        return _fail(f"burrow {name!r} has "
                     f"{burrow.get('tiles')} tiles in state_after, "
                     f"want {expected_tiles}")
    want_units: list[int] | None = None
    if isinstance(kwargs.get("citizen_ids"), list):
        want_units = sorted(
            u for u in kwargs["citizen_ids"]
            if isinstance(u, int) and not isinstance(u, bool))
    elif kwargs.get("assign_all_citizens"):
        units = _units(after)
        citizens = (units or {}).get("citizens")
        if isinstance(citizens, list):
            want_units = sorted(
                c["id"] for c in citizens
                if isinstance(c, dict) and isinstance(c.get("id"),
                                                     int))
    got_units = sorted(burrow.get("units") or [])
    if want_units is not None and got_units != want_units:
        return _fail(f"burrow {name!r} has units {got_units} in "
                     f"state_after, want {want_units}")
    return _pass(f"burrow {name!r} (id {burrow.get('id')}) exists "
                 f"with {expected_tiles} tiles and "
                 f"{len(got_units)} assigned citizen(s)"
                 f"{_new_note(before_list)}")


def _check_build_wall(kwargs: dict[str, Any],
                      before: dict[str, Any],
                      after: dict[str, Any]) -> Verdict:
    pos = kwargs.get("pos")
    if (not isinstance(pos, (list, tuple)) or len(pos) != 3
            or any(isinstance(v, bool) or not isinstance(v, int)
                   for v in pos)):
        raise ValueError(f"pos must be 3 ints, got {pos!r}")
    # A completed construction leaves no building struct —
    # the tile itself is the wall, and observe state carries
    # no tile shapes. The action verified the constructed
    # shape live (act_wall check); from state alone this is
    # unverifiable, never a pass on the action's word.
    return _cannot(
        f"wall tile {list(pos)} shape is not in observe "
        f"state (construction leaves no building)")


def _check_retarget_burrow(kwargs: dict[str, Any],
                           before: dict[str, Any],
                           after: dict[str, Any]) -> Verdict:
    name = _require_str(kwargs, "burrow_name")
    rect = kwargs.get("rect")
    if (not isinstance(rect, (list, tuple)) or len(rect) != 6
            or any(isinstance(v, bool) or not isinstance(v, int)
                    for v in rect)):
        raise ValueError(f"rect must be 6 ints, got {rect!r}")
    x0, y0, z0, x1, y1, z1 = rect
    if not (x0 <= x1 and y0 <= y1 and z0 == z1):
        raise ValueError(
            f"rect must be one z-level with x0<=x1, y0<=y1, "
            f"got {rect!r}")
    expected_tiles = (x1 - x0 + 1) * (y1 - y0 + 1)
    after_list = _burrow_list(after)
    if after_list is None:
        return _cannot("state_after has no burrows section")
    burrow = next((b for b in after_list
                   if b.get("name") == name), None)
    if burrow is None:
        return _fail(f"expected burrow {name!r} in "
                     f"state_after; the burrows there are "
                     f"{[b.get('name') for b in after_list[:3]]}")
    if burrow.get("tiles") != expected_tiles:
        return _fail(f"burrow {name!r} has "
                     f"{burrow.get('tiles')} tiles in "
                     f"state_after, want {expected_tiles}")
    if list(burrow.get("bbox") or []) != list(rect):
        return _fail(f"burrow {name!r} bbox "
                     f"{burrow.get('bbox')} in state_after, "
                     f"want {list(rect)}")
    return _pass(f"burrow {name!r} (id {burrow.get('id')}) "
                 f"covers {list(rect)} with "
                 f"{expected_tiles} tiles")


def _check_set_civilian_alert(kwargs: dict[str, Any],
                              before: dict[str, Any],
                              after: dict[str, Any]) -> Verdict:
    burrow_name = kwargs.get("burrow_name")
    if burrow_name is not None and not isinstance(burrow_name, str):
        raise ValueError(
            f"burrow_name must be a string or None, "
            f"got {burrow_name!r}")
    alert_name = kwargs.get("alert_name") or "Shelter Alert"
    if not isinstance(alert_name, str):
        raise ValueError(f"alert_name must be a string, "
                         f"got {alert_name!r}")
    section = _burrows(after)
    if section is None:
        return _cannot("state_after has no burrows section")
    alerts = section.get("alerts")
    if not isinstance(alerts, list):
        return _cannot("state_after burrows section has no "
                       "alerts list")
    idx = section.get("civ_alert_idx")
    if not isinstance(idx, int) or not 0 <= idx < len(alerts):
        return _fail(f"civ_alert_idx {idx!r} in state_after is "
                     f"not a valid alert entry")
    entry = alerts[idx]
    if not isinstance(entry, dict):
        return _fail(f"alert entry at index {idx} in state_after "
                     f"is not an object")
    if burrow_name is None:
        if idx == 0 and entry.get("name") == "Inactive":
            return _pass("civilian alert is lowered (Inactive)")
        return _fail(f"expected the alert lowered (Inactive, "
                     f"index 0); state_after has index {idx}, "
                     f"entry {entry.get('name')!r}")
    if entry.get("name") != alert_name:
        return _fail(f"expected the alert raised on "
                     f"{alert_name!r}; state_after has index "
                     f"{idx}, entry {entry.get('name')!r}")
    after_list = _burrow_list(after)
    burrow = next((b for b in after_list or []
                   if b.get("name") == burrow_name), None)
    if burrow is None:
        return _fail(f"alert {alert_name!r} is raised but "
                     f"burrow {burrow_name!r} is not in "
                     f"state_after at all")
    if list(entry.get("burrows") or []) != [burrow.get("id")]:
        return _fail(f"alert {alert_name!r} covers burrows "
                     f"{entry.get('burrows')} in state_after, "
                     f"want [{burrow.get('id')}] "
                     f"({burrow_name!r})")
    return _pass(f"civilian alert {alert_name!r} raised on "
                 f"burrow {burrow_name!r} (id {burrow.get('id')}) "
                 f"— all civilians restricted to it")


def _check_deconstruct_building(kwargs: dict[str, Any],
                                before: dict[str, Any],
                                after: dict[str, Any]) -> Verdict:
    building_id = _require_int(kwargs, "building_id")
    before_list = _buildings(before)
    if before_list is None:
        return _cannot("state_before has no buildings section")
    after_list = _buildings(after)
    if after_list is None:
        return _cannot("state_after has no buildings section")
    target = next((b for b in before_list
                   if b.get("id") == building_id), None)
    if target is None:
        return _fail(
            f"building #{building_id} was already absent before the "
            f"action ran (nothing was deconstructed); it is absent "
            f"after too")
    gone = all(b.get("id") != building_id for b in after_list)
    if gone:
        return _pass(
            f"building #{building_id} "
            f"({target.get('subtype') or target.get('type')}) "
            f"deconstructed: present before, absent after")
    return _fail(
        f"building #{building_id} "
        f"({target.get('subtype') or target.get('type')}) is still "
        f"present after deconstruction")


# -- designations / digging -------------------------------------------------


def _check_designate_dig(kwargs: dict[str, Any],
                         before: dict[str, Any],
                         after: dict[str, Any]) -> Verdict:
    _require_box(kwargs, "box")
    mode = kwargs.get("mode", "dig")
    if not isinstance(mode, str) or not mode:
        raise ValueError(f"{'mode'!r} must be a non-empty string, "
                         f"got {mode!r}")
    before_sec = _section(before, "designations")
    after_sec = _section(after, "designations")
    if before_sec is None or after_sec is None:
        return _cannot(
            "the designations section is on-demand only; collect it "
            "in both states to verify dig designations")
    total_before = before_sec.get("dig_total")
    total_after = after_sec.get("dig_total")
    if (not isinstance(total_before, int)
            or not isinstance(total_after, int)):
        return _cannot(
            "the designations section carries no dig_total in one "
            "of the states")
    # The section carries global counts only (no coordinates), so
    # this is a global delta, not a per-box check — the reason says so.
    if mode == "clear":
        if total_after < total_before:
            return _pass(
                f"dig designations cleared: dig_total "
                f"{total_before} -> {total_after} (global count — "
                f"the designations section carries no coordinates)")
        return _fail(
            f"expected dig designations to clear, but dig_total "
            f"went {total_before} -> {total_after}")
    if total_after > total_before:
        return _pass(
            f"dig designated ({mode}): dig_total {total_before} -> "
            f"{total_after} (global count — the designations "
            f"section carries no coordinates)")
    return _fail(
        f"expected dig designations to increase ({mode}), but "
        f"dig_total went {total_before} -> {total_after}")


def _smooth_counts(section: dict[str, Any]) -> dict[str, int] | None:
    """(smooth_total, smooth value-1 count, engrave value-2 count)
    from a designations section, or None when the section carries no
    smooth counts at all."""
    total = section.get("smooth_total")
    if not isinstance(total, int):
        return None
    by_value = section.get("smooth_by_value")
    counts = {1: 0, 2: 0}
    if isinstance(by_value, list):
        for e in by_value:
            if (isinstance(e, dict)
                    and isinstance(e.get("value"), int)
                    and isinstance(e.get("count"), int)):
                counts[e["value"]] = e["count"]
    return {"smooth_total": total, "smooth_count": counts.get(1, 0),
            "engrave_count": counts.get(2, 0)}


def _check_designate_smooth(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    _require_box(kwargs, "box")
    mode = kwargs.get("mode", "smooth")
    if not isinstance(mode, str) or not mode:
        raise ValueError(f"{'mode'!r} must be a non-empty string, "
                         f"got {mode!r}")
    before_sec = _section(before, "designations")
    after_sec = _section(after, "designations")
    if before_sec is None or after_sec is None:
        return _cannot(
            "the designations section is on-demand only; collect it "
            "in both states to verify smooth designations")
    counts_before = _smooth_counts(before_sec)
    counts_after = _smooth_counts(after_sec)
    if counts_before is None or counts_after is None:
        return _cannot(
            "the designations section carries no smooth_total in one "
            "of the states")
    # The section carries global counts only (no coordinates), so
    # this is a global delta, not a per-box check — the reason says so.
    if mode == "clear":
        if (counts_after["smooth_total"]
                < counts_before["smooth_total"]):
            return _pass(
                f"smooth designations cleared: smooth_total "
                f"{counts_before['smooth_total']} -> "
                f"{counts_after['smooth_total']} (global count — "
                f"the designations section carries no coordinates)")
        return _fail(
            f"expected smooth designations to clear, but "
            f"smooth_total went {counts_before['smooth_total']} -> "
            f"{counts_after['smooth_total']}")
    # A smooth is value 1, an engrave is value 2: only the
    # by-value split can tell them apart. A section without it
    # cannot verify a smooth at all — never fall back to the
    # undifferentiated smooth_total.
    before_by = before_sec.get("smooth_by_value")
    after_by = after_sec.get("smooth_by_value")
    if not isinstance(before_by, list) or not isinstance(after_by, list):
        return _cannot(
            "the designations section carries no smooth_by_value "
            "split in one of the states, so a smooth designation "
            "cannot be told from an engrave designation")
    if (counts_after["smooth_count"]
            > counts_before["smooth_count"]):
        return _pass(
            f"smooth designated: smooth value-1 count "
            f"{counts_before['smooth_count']} -> "
            f"{counts_after['smooth_count']} (global count — the "
            f"designations section carries no coordinates)")
    return _fail(
        f"expected smooth designations to increase, but the smooth "
        f"value-1 count went {counts_before['smooth_count']} -> "
        f"{counts_after['smooth_count']}")


def _check_designate_engrave(kwargs: dict[str, Any],
                             before: dict[str, Any],
                             after: dict[str, Any]) -> Verdict:
    _require_box(kwargs, "box")
    mode = kwargs.get("mode", "engrave")
    if not isinstance(mode, str) or not mode:
        raise ValueError(f"{'mode'!r} must be a non-empty string, "
                         f"got {mode!r}")
    before_sec = _section(before, "designations")
    after_sec = _section(after, "designations")
    if before_sec is None or after_sec is None:
        return _cannot(
            "the designations section is on-demand only; collect it "
            "in both states to verify engrave designations")
    counts_before = _smooth_counts(before_sec)
    counts_after = _smooth_counts(after_sec)
    if counts_before is None or counts_after is None:
        return _cannot(
            "the designations section carries no smooth_total in one "
            "of the states")
    # The section carries global counts only (no coordinates), so
    # this is a global delta, not a per-box check — the reason says so.
    if mode == "clear":
        if (counts_after["smooth_total"]
                < counts_before["smooth_total"]):
            return _pass(
                f"engrave designations cleared: smooth_total "
                f"{counts_before['smooth_total']} -> "
                f"{counts_after['smooth_total']} (global count — "
                f"the designations section carries no coordinates)")
        return _fail(
            f"expected engrave designations to clear, but "
            f"smooth_total went {counts_before['smooth_total']} -> "
            f"{counts_after['smooth_total']}")
    # An engrave is value 2, a smooth is value 1: only the
    # by-value split can tell them apart. A section without it
    # cannot verify an engrave at all — never fall back to the
    # undifferentiated smooth_total.
    before_by = before_sec.get("smooth_by_value")
    after_by = after_sec.get("smooth_by_value")
    if not isinstance(before_by, list) or not isinstance(after_by, list):
        return _cannot(
            "the designations section carries no smooth_by_value "
            "split in one of the states, so a smooth designation "
            "cannot be told from an engrave designation")
    if (counts_after["engrave_count"]
            > counts_before["engrave_count"]):
        return _pass(
            f"engrave designated: engrave value-2 count "
            f"{counts_before['engrave_count']} -> "
            f"{counts_after['engrave_count']} (global count — the "
            f"designations section carries no coordinates)")
    return _fail(
        f"expected engrave designations to increase, but the "
        f"engrave value-2 count went "
        f"{counts_before['engrave_count']} -> "
        f"{counts_after['engrave_count']}")


def _check_dig_to_completion(kwargs: dict[str, Any],
                             before: dict[str, Any],
                             after: dict[str, Any]) -> Verdict:
    _require_box(kwargs, "box")
    # Tile terrain is not carried in the observe state (the map
    # section is cheap counts only), so no state comparison can show
    # the tiles changed. The authoritative check is the column probe
    # in digging.verify_dig — this verifier must not pretend the
    # state can answer it.
    return _cannot(
        "tile terrain is not carried in the observe state, so the "
        "dug tiles cannot be re-verified from state; use "
        "digging.verify_dig (column probe) as the authoritative "
        "check for dig_to_completion")


def _check_plant_designation(kwargs: dict[str, Any],
                             before: dict[str, Any],
                             after: dict[str, Any],
                             job_type_name: str) -> Verdict:
    _require_box(kwargs, "box")
    mark = kwargs.get("mark", True)
    if not isinstance(mark, bool):
        raise ValueError(f"{'mark'!r} must be a bool, got {mark!r}")
    # Plant designations spawn jobs (FellTree / GatherPlants); the
    # jobs list is the evidence. Count by job-type name, which is
    # what the jobs section carries as "type".
    before_list = _job_list(before)
    after_list = _job_list(after)
    if before_list is None or after_list is None:
        return _cannot("one of the states has no jobs section")

    before_jobs = [j for j in before_list
                   if j.get("type") == job_type_name]
    after_jobs = [j for j in after_list
                  if j.get("type") == job_type_name]
    n_before, n_after = len(before_jobs), len(after_jobs)
    # LP-7: identity, not net count — a FellTree/GatherPlants
    # job completing (or spawning) concurrently must not cancel
    # the designation's own jobs out of the verdict.
    landed, cleared, new_ids, gone_ids = _job_delta(
        before_jobs, after_jobs)
    note = _identity_note(new_ids, gone_ids)
    if mark:
        if landed >= 1:
            return _pass(
                f"{job_type_name} jobs appeared: {n_before} -> "
                f"{n_after}{note}")
        return _fail(
            f"expected {job_type_name} jobs to appear, but the "
            f"count went {n_before} -> {n_after}{note}")
    if cleared >= 1:
        return _pass(
            f"{job_type_name} jobs cleared: {n_before} -> "
            f"{n_after}{note}")
    return _fail(
        f"expected {job_type_name} jobs to clear, but the count "
        f"went {n_before} -> {n_after}{note}")


def _check_designate_chop(kwargs: dict[str, Any],
                          before: dict[str, Any],
                          after: dict[str, Any]) -> Verdict:
    return _check_plant_designation(kwargs, before, after, "FellTree")


def _check_designate_gather(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    return _check_plant_designation(kwargs, before, after,
                                    "GatherPlants")


# -- orders, labors, jobs ----------------------------------------------------


def _expected_order_type(job_type: str) -> str:
    """Job-type name as it appears on a manager order.

    A JOB_SPECS name ("brew") or a reaction name
    ("BREW_DRINK_FROM_PLANT") both mean the CustomReaction order;
    anything else is used as-is.
    """
    key = job_type.strip().lower()
    if key in _JOB_SPECS:
        job_type_num, _reaction = _JOB_SPECS[key]
        return _PLAIN_JOB_TYPE_NAMES.get(
            job_type_num, _REACTION_JOB_TYPE_NAME)
    reactions = {reaction for _num, reaction in _JOB_SPECS.values()
                 if reaction is not None}
    if job_type.strip().upper() in reactions:
        return _REACTION_JOB_TYPE_NAME
    return job_type


def _manager_orders(state: dict[str, Any]) -> list[dict[str, Any]] | None:
    section = _jobs(state)
    if section is None:
        return None
    entries = section.get("manager_orders")
    return entries if isinstance(entries, list) else None


def _check_manager_order_create(kwargs: dict[str, Any],
                                before: dict[str, Any],
                                after: dict[str, Any]) -> Verdict:
    job_type = _require_str(kwargs, "job_type")
    amount = _optional_int(kwargs, "amount", 1)
    if amount < 1:
        raise ValueError(f"{'amount'!r} must be >= 1, got {amount}")
    expected = _expected_order_type(job_type)
    before_orders = _manager_orders(before)
    after_orders = _manager_orders(after)
    if before_orders is None or after_orders is None:
        return _cannot("one of the states has no manager orders")

    def matching(orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [o for o in orders
                if isinstance(o, dict)
                and str(o.get("job_type_name") or "").lower()
                == expected.lower()]

    def left(orders: list[dict[str, Any]]) -> int:
        total = 0
        for o in orders:
            amount_left = o.get("amount_left")
            if isinstance(amount_left, int) \
                    and not isinstance(amount_left, bool):
                total += amount_left
        return total

    before_match = matching(before_orders)
    after_match = matching(after_orders)
    grew = (len(after_match) > len(before_match)
            or left(after_match) > left(before_match))
    big_enough = any(
        isinstance(o.get("amount_total"), int)
        and o["amount_total"] >= amount for o in after_match)
    if grew and (big_enough or not before_match):
        return _pass(
            f"manager order for {expected} x{amount}: "
            f"{len(before_match)} order(s), {left(before_match)} "
            f"left before -> {len(after_match)} order(s), "
            f"{left(after_match)} left after")
    found = ([f"{o.get('job_type_name')} "
              f"{o.get('amount_left')}/{o.get('amount_total')}"
              for o in after_match[:3]]
             or ["none"])
    return _fail(
        f"expected a manager order for {job_type} ({expected}) "
        f"x{amount}; the matching orders in state_after are "
        f"{', '.join(found)} (before: {len(before_match)} order(s), "
        f"{left(before_match)} left)")


def _check_manager_order_remove(kwargs: dict[str, Any],
                                before: dict[str, Any],
                                after: dict[str, Any]) -> Verdict:
    order_id = _require_int(kwargs, "order_id")
    before_orders = _manager_orders(before)
    after_orders = _manager_orders(after)
    if before_orders is None or after_orders is None:
        return _cannot("one of the states has no manager orders")
    has_ids = any(isinstance(o, dict) and "id" in o
                  for o in before_orders + after_orders)
    if has_ids:
        existed = any(isinstance(o, dict)
                      and o.get("id") == order_id
                      for o in before_orders)
        if not existed:
            return _fail(
                f"no manager order #{order_id} existed before the "
                f"action ran (nothing was removed)")
        still_there = any(isinstance(o, dict)
                          and o.get("id") == order_id
                          for o in after_orders)
        if still_there:
            return _fail(f"manager order #{order_id} is still "
                         f"present after removal")
        return _pass(f"manager order #{order_id} removed: present "
                     f"before, absent after")
    # The order dump carries no id field: fall back to the count
    # (manager_order_count lives on the jobs section, not the state).
    before_jobs = _jobs(before)
    after_jobs = _jobs(after)
    before_count = (before_jobs.get("manager_order_count")
                    if before_jobs else None)
    after_count = (after_jobs.get("manager_order_count")
                   if after_jobs else None)
    if (not isinstance(before_count, int)
            or not isinstance(after_count, int)):
        return _cannot(
            "manager orders carry no id field and no order count, "
            "so removal cannot be verified from state")
    if after_count < before_count:
        return _pass(
            f"manager orders fell {before_count} -> {after_count} "
            f"(orders carry no id field, so this is a count check, "
            f"not proof order #{order_id} specifically is gone)")
    return _fail(
        f"expected manager orders to fall after removing "
        f"#{order_id}, but the count went {before_count} -> "
        f"{after_count}")


def _check_labor_toggle(kwargs: dict[str, Any],
                        before: dict[str, Any],
                        after: dict[str, Any]) -> Verdict:
    unit = kwargs.get("unit")
    if (isinstance(unit, bool)
            or (not isinstance(unit, int)
                and (not isinstance(unit, str) or not unit))):
        raise ValueError(
            f"{'unit'!r} must be a citizen id (int) or name "
            f"(non-empty string), got {unit!r}")
    labor = _require_str(kwargs, "labor")
    on = _require_bool(kwargs, "on")
    after_units = _units(after)
    if after_units is None:
        return _cannot("state_after has no units section")
    citizens = after_units.get("citizens")
    if not isinstance(citizens, list):
        return _cannot("state_after has no citizens list")
    target = None
    if isinstance(unit, int):
        target = next((c for c in citizens
                       if isinstance(c, dict)
                       and c.get("id") == unit), None)
    else:
        target = next((c for c in citizens
                       if isinstance(c, dict)
                       and c.get("name") == unit), None)
        if target is None:
            lowered = unit.lower()
            target = next((c for c in citizens
                           if isinstance(c, dict)
                           and str(c.get("name") or "").lower()
                           == lowered), None)
    if target is None:
        return _fail(f"no citizen matching {unit!r} in state_after")
    labors = target.get("labors")
    if not isinstance(labors, list):
        return _cannot(
            f"citizen {target.get('name')} has no labors list in "
            f"state_after")
    has = labor in labors
    name = target.get("name") or f"#{target.get('id')}"
    if has == on:
        return _pass(
            f"labor {labor} on {name} is "
            f"{'on' if on else 'off'} as requested")
    return _fail(
        f"labor {labor} on {name}: wanted "
        f"{'on' if on else 'off'}, observed "
        f"{'on' if has else 'off'}")


#: queue_job material rows, by JOB_SPECS name. Each job maps to a
#: tuple of ALTERNATIVES; each alternative is a tuple of rows
#: (stocks-section key, per-job need, label), all of which must hold
#: for that alternative to cover the ask. Copied from
#: materials.JOB_MATERIALS / JOB_MATERIAL_ALTERNATIVES, which are
#: the source of truth — if those tables grow, this one must grow
#: with them. The label is the stock as the model sees it ("empty
#: barrels", "brewable plants"); the per-job need qualifies it when
#: it is not 1 ("2 food stacks per job"). "brewable_plants" is the
#: computed key (PLANT units whose raw defines a DRINK — see
#: _brewable_plant_units); "brewable_stacks" is the plain
#: stocks-section key (brewable PLANT items — one brew job
#: consumes one whole stack, DF wiki Still page, 2026-12-03).
#: The stacks row is the binding check for brewing: units never
#: bind tighter than stacks (units >= stacks over the same
#: population), so with both known the units row can only clear,
#: never name the limiter. "empty_barrels" falls back to total
#: barrels on an old collect, the same rule as
#: materials.stock_count; "brewable_stacks" has no such fallback
#: (a stack count cannot be derived from a unit total) — an old
#: collect without the key skips just that row in
#: _queue_shortfall_suffix, so the units row still governs
#: exactly as before.
_QUEUE_JOB_MATERIALS: dict[str, tuple[tuple[tuple[str, int, str],
                                            ...], ...]] = {
    "brew": ((("brewable_plants", 1, "brewable plants"),
              ("brewable_stacks", 1, "brewable stacks"),
              ("empty_barrels", 1, "empty barrels")),),
    "brew_fruit": ((("brewable_plants", 1, "brewable plants"),
                    ("brewable_stacks", 1, "brewable stacks"),
                    ("empty_barrels", 1, "empty barrels")),),
    "cook": ((("cookable_stacks", 1, "cookable food stacks"),),),
    # Smelt (live 2026-12-04, job #1271): 1 ore boulder + 1
    # fuel per smelt (see materials.JOB_MATERIALS — the ore row
    # is token-specific and unresolvable by a generic check).
    "smelt_ore": ((("ore_boulders", 1, "ore boulders"),
                   ("fuel_units", 1, "fuel")),),
    # MakeWeapon (live 2026-12-04, job #266): 1 metal bar + 1
    # fuel per weapon (see materials.JOB_MATERIALS — the bar row
    # is metal-specific, so it reads unknown here too).
    "make_weapon": ((("metal_bars", 1, "metal bars"),
                     ("fuel_units", 1, "fuel")),),
    "make_bed": ((("wood_units", 1, "wood"),),),
    "make_table": ((("wood_units", 1, "wood"),),),
    "make_chair": ((("wood_units", 1, "wood"),),),
    "make_door": ((("wood_units", 1, "wood"),),),
    "make_barrel": ((("wood_units", 1, "wood"),),),
    "make_bucket": ((("wood_units", 1, "wood"),),),
    "make_bin": ((("wood_units", 1, "wood"),),),
    "make_chest": ((("wood_units", 1, "wood"),),),
    "make_cabinet": ((("wood_units", 1, "wood"),),),
    "make_slab": ((("stone_units", 1, "stone"),),),
    # G1/VG-37: stone coffin / wood casket (materials rows).
    "make_coffin": ((("stone_units", 1, "stone"),),),
    "make_casket": ((("wood_units", 1, "wood"),),),
    "make_stone_door": ((("stone_units", 1, "stone"),),),
    "make_cage": ((("wood_units", 1, "wood"),),),
    # LP-26: a craft is 1 stone OR 1 wood (see
    # materials.JOB_MATERIAL_ALTERNATIVES). The primary (stone)
    # row is listed first; either alternative covering the ask
    # means the stocks do not explain the shortfall.
    "make_craft": ((("stone_units", 1, "stone"),),
                   (("wood_units", 1, "wood"),)),
    # LP-13: "SLAB" is not a stocks-section key (slabs live in
    # items_by_type), so this row always reads unknown and the
    # clause never fires for engrave_slab — the row documents
    # the need, and the drift test keeps the tables in step.
    "engrave_slab": ((("SLAB", 1, "slabs"),),),
    # A lever pull needs no items.
    "pull_lever": (),
    # R2-21 animal jobs need animals, not items
    # (materials.JOB_MATERIALS rows are []).
    "milk_creature": (),
    "shear_creature": (),
    "slaughter_animal": (),
    # Fishery (fishery-route): raw fish has no stocks key (see
    # materials.JOB_MATERIALS); the outcome tracker verifies the
    # eat_now rise instead.
    "prepare_raw_fish": (),
    # R2-19 clothing: one thread per weave, one cloth per
    # garment (materials.JOB_MATERIALS).
    "weave_cloth": ((("thread_units", 1, "thread"),),),
    "make_shoes": ((("cloth_units", 1, "cloth"),),),
    "make_shirt": ((("cloth_units", 1, "cloth"),),),
    "make_trousers": ((("cloth_units", 1, "cloth"),),),
    "make_gloves": ((("cloth_units", 1, "cloth"),),),
    "make_helm": ((("cloth_units", 1, "cloth"),),),
    # R2-19 milling furniture: one wood per job
    # (materials.JOB_MATERIALS).
    "construct_quern": ((("wood_units", 1, "wood"),),),
    "construct_millstone": ((("wood_units", 1, "wood"),),),
    "construct_mechanisms": ((("wood_units", 1, "wood"),),),
    # R2-20 industries: one wood per job at the wood furnace
    # (materials.JOB_MATERIALS).
    "make_charcoal": ((("wood_units", 1, "wood"),),),
    "make_ash": ((("wood_units", 1, "wood"),),),
    # R2-12 wells (materials.JOB_MATERIALS).
    "construct_blocks": ((("stone_units", 1, "stone"),),),
    "make_chain": ((("metal_bars", 1, "metal bars"),
                    ("fuel_units", 1, "fuel")),),
    # RR4-2 metal cage (materials.JOB_MATERIALS).
    "make_metal_cage": ((("metal_bars", 3, "metal bars"),
                         ("fuel_units", 1, "fuel")),),
    # R2-12 pumps (materials.JOB_MATERIALS).
    "make_pipe_section": ((("wood_units", 1, "wood"),),),
    "make_corkscrew": ((("wood_units", 1, "wood"),),),
    # R2-21 remainder (materials.JOB_MATERIALS).
    "construct_blocks_wood": ((("wood_units", 1, "wood"),),),
    "make_nest_box": ((("wood_units", 1, "wood"),),),
    "geld_animal": (),
    "make_potash_from_ash": ((("ash_units", 1, "ash bar"),),),
    "make_lye": ((("ash_units", 1, "ash bar"),
                   ("bucket_units", 1, "empty bucket")),),
}


def _is_brewable_entry(entry: dict[str, Any]) -> bool:
    """True when one by_material entry counts as a brewable plant.

    Mirrors materials.is_brewable_entry: stocks.lua marks PLANT
    entries with ``brewable`` (true iff the plant raw defines a
    DRINK material); entries from an older collect carry no flag
    and fall back to the item type. Brewed drink is never
    counted: a DRINK entry is not a PLANT entry."""
    if not isinstance(entry, dict):
        return False
    flag = entry.get("brewable")
    if flag is not None:
        return flag is True
    return entry.get("type") == "PLANT"


def _brewable_plant_units(state: dict[str, Any]) -> int | None:
    """Brewable plant units in the stocks section, or None when
    the section carries no by_material table (unknown, never 0).
    Mirrors materials.brewable_plants; a malformed units value
    degrades to unknown for that entry, never a raise."""
    stocks = _stocks(state)
    if stocks is None:
        return None
    entries = stocks.get("by_material")
    if not isinstance(entries, list):
        return None
    total = 0
    for entry in entries:
        if not _is_brewable_entry(entry):
            continue
        units = entry.get("units")
        if isinstance(units, int) and not isinstance(units, bool):
            total += units
    return total


def _queue_stock(state: dict[str, Any], key: str) -> int | None:
    """Units on hand for one queue_job requirement key, or None
    when unknown (missing section/key, non-int, or bool — a
    failed collect must not invent a shortage or a surplus).
    "brewable_plants" is computed from by_material (see
    _brewable_plant_units); "brewable_stacks" is the plain
    stocks-section key (no fallback — a stack count cannot be
    derived from a unit total); "empty_barrels" falls back to total
    barrels on an old collect (same rule as
    materials.stock_count); "raw_food_stacks" falls back to
    food_stacks on an old collect (same rule — it over-approves
    on a meal-rich fort, but an old collect cannot do better).
    """
    if key == "brewable_plants":
        return _brewable_plant_units(state)
    stocks = _stocks(state)
    if stocks is None:
        return None
    if key == "brewable_stacks":
        value = stocks.get("brewable_stacks")
        return value if isinstance(value, int) \
            and not isinstance(value, bool) else None
    if key == "empty_barrels" and "empty_barrels" not in stocks:
        value = stocks.get("barrels")
        return value if isinstance(value, int) \
            and not isinstance(value, bool) else None
    if key == "cookable_stacks" and "cookable_stacks" not in stocks:
        value = stocks.get("raw_food_stacks",
                           stocks.get("food_stacks"))
        return value if isinstance(value, int) \
            and not isinstance(value, bool) else None
    value = stocks.get(key)
    return value if isinstance(value, int) \
        and not isinstance(value, bool) else None


def _queue_shortfall_suffix(job: str, count: int, landed: int,
                            after: dict[str, Any]) -> str:
    """The limiting-factor clause for a queue_job shortfall
    (M6), appended to the delta-only fail reason — or "" when
    the stocks cannot name one.

    The ask is ``count`` copies; ``landed`` landed (LP-7:
    new matching ids, not the net count delta), so
    ``count - landed`` are missing. A requirement row binds when
    its stock cannot cover the whole ask (have < per_job *
    count): the tightest such row is named ("2 short — only 8
    empty barrels in stock"), so the correct fix follows from
    the cause (make barrels / gather plants). When every row of
    some alternative covers the whole ask, the stocks do NOT
    explain the shortfall — the clause says so with the numbers
    ("stocks do not explain it (57 brewable plants, 8 empty
    barrels in stock)"), so the model does not chase a material
    that is plentiful; the jobs left the queue instead (the M7
    vanishing shape — live decision 437: brew x5 reported 5 job
    ids, the verifier counted 1). A row whose stock is unknown
    can neither bind nor clear: the alternative is skipped, and
    when no alternative is fully known the clause is "" — never
    a guess.

    Stacks, not units, bind a brew (2026-12-03): one brew job
    consumes one whole plant STACK (DF wiki Still page), so the
    clause carries a "brewable_stacks" row alongside the units
    row — units >= stacks over the same population, so with both
    known the units row can only clear, never name the limiter.
    When stacks bind, the clause names them with the units as
    the secondary number ("2 short — only 3 brewable stacks in
    stock (57 brewable plant units)"); when the stocks cover the
    ask, both numbers print. An old collect without the stacks
    key skips just that row — the units row still governs
    exactly as before — and a malformed stacks value degrades
    the same way, never a raise.
    """
    shortfall = count - landed
    if shortfall <= 0:
        return ""
    alternatives = _QUEUE_JOB_MATERIALS.get(job)
    if not alternatives:
        return ""
    # The covering alternative's rows, when one covers the ask
    # (for the "stocks do not explain it" numbers); the
    # tightest known row otherwise (for the limiter).
    covering: list[tuple[int, int, str, str]] | None = None
    tightest: tuple[int, int, str, str] | None = None
    for rows in alternatives:
        known: list[tuple[int, int, str, str]] = []
        unknown = False
        for key, per_job, label in rows:
            have = _queue_stock(after, key)
            if have is None:
                # An old collect carries no brewable_stacks key
                # (or a malformed one): skip just that row — the
                # units row still governs, exactly as before
                # this field existed. A collect with no units
                # either is genuinely unknown, so the alternative
                # is still skipped below.
                if (key == "brewable_stacks"
                        and _brewable_plant_units(after) is not None):
                    continue
                unknown = True
                break
            known.append((have, per_job, label, key))
        if unknown or not known:
            continue
        if all(have >= per_job * count
               for have, per_job, _label, _key in known):
            covering = known
            break
        # The tightest row of this alternative is its bottleneck;
        # across alternatives the best bottleneck wins (an OR
        # alternative with more headroom is the better chance).
        alt_tightest = min(
            known, key=lambda r: r[0] // r[1])
        if tightest is None or (alt_tightest[0] // alt_tightest[1]
                                > tightest[0] // tightest[1]):
            tightest = alt_tightest
    if covering is not None:
        stocks_txt = ", ".join(f"{have} {label}"
                               for have, _per_job, label, _key
                               in covering)
        return (f"; stocks do not explain it ({stocks_txt} "
                f"in stock)")
    if tightest is None:
        return ""
    have, per_job, label, key = tightest
    per_job_txt = (f" ({per_job} per job)" if per_job != 1 else "")
    # The unit count is the secondary number when stacks bind:
    # "3 stacks" alone would hide that the fort holds 57 units
    # in those stacks.
    units_txt = ""
    if key == "brewable_stacks":
        units = _brewable_plant_units(after)
        if units is not None:
            units_txt = f" ({units} brewable plant units)"
    return (f"; {shortfall} short — only {have} {label} in stock"
            f"{per_job_txt}{units_txt}")


def _check_queue_job(kwargs: dict[str, Any],
                     before: dict[str, Any],
                     after: dict[str, Any]) -> Verdict:
    _require_int(kwargs, "building_id")
    job = _require_str(kwargs, "job")
    count = _optional_int(kwargs, "count", 1)
    if count < 1:
        raise ValueError(f"{'count'!r} must be >= 1, got {count}")
    spec = _JOB_SPECS.get(job)
    if spec is None:
        return _cannot(
            f"unknown job {job!r} (known: "
            f"{', '.join(sorted(_JOB_SPECS))}); the verifier cannot "
            f"name what to look for")
    job_type, reaction = spec
    before_list = _job_list(before)
    after_list = _job_list(after)
    if before_list is None or after_list is None:
        return _cannot("one of the states has no jobs section")
    if reaction is None:
        # Plain job (cook, slab, craft): match by NAME, not by
        # the fixture-derived number — the number used to drift
        # (PrepareMeal fixture 114 vs live 115; PullLever
        # fixture 147 vs live 149 before the 2026-12-04
        # re-derivation), while jobs.lua emits the
        # live name. A queue that landed under the wrong number
        # (a drifted MakeCrafts index queuing MintCoins, say)
        # FAILS here instead of passing on a number match — the
        # name is the drift detector. No name on file falls
        # back to the numeric match (never a silent pass).
        plain_name = _PLAIN_JOB_TYPE_NAMES.get(job_type)
    else:
        plain_name = None
    if plain_name is not None:
        def matches(entry: dict[str, Any]) -> bool:
            return entry.get("type") == plain_name
        label = f"{plain_name} jobs"
        expected = (f"expected {count} new {job} job(s) "
                    f"({plain_name}) on building "
                    f"#{kwargs['building_id']}, but {plain_name} jobs")
    else:
        def matches(entry: dict[str, Any]) -> bool:
            return _job_matches(entry, job_type, reaction)
        label = "matching jobs"
        expected = (f"expected {count} new {job} job(s) on building "
                    f"#{kwargs['building_id']} (job_type {job_type}"
                    f"{', reaction ' + reaction if reaction else ''}), "
                    "but matching jobs")
    before_jobs = [j for j in before_list if matches(j)]
    after_jobs = [j for j in after_list if matches(j)]
    n_before, n_after = len(before_jobs), len(after_jobs)
    delta = n_after - n_before
    # LP-7: identity, not net count. A pre-existing matching
    # job completing concurrently cancels the new job out of
    # the delta (2 -> 2) while the new job id sits in the
    # list — that was a false fail, and it fed the planner a
    # backoff for a queue that had landed. Landed counts new
    # matching ids (see _job_delta); the shortfall clause is
    # computed from landed, not delta, for the same reason.
    landed, _cleared, new_ids, gone_ids = _job_delta(
        before_jobs, after_jobs)
    note = _identity_note(new_ids, gone_ids)
    if landed >= count:
        return _pass(
            f"queued {job} x{count} on building "
            f"#{kwargs['building_id']}: {label} "
            f"{n_before} -> {n_after} (delta {delta}){note}")
    return _fail(
        f"{expected} went {n_before} -> {n_after} "
        f"(delta {delta}){note}"
        f"{_queue_shortfall_suffix(job, count, landed, after)}")


def _check_job_suspended(kwargs: dict[str, Any],
                         before: dict[str, Any],
                         after: dict[str, Any],
                         want: bool) -> Verdict:
    """Shared body of the suspend/resume checks (VG-23): the job's
    suspend flag in state_after must read as wanted. The before
    state is not needed — like labor_toggle, the check is "the
    flag is set/clear after", so an already-suspended job counts
    as a pass for suspend_job (the action is idempotent)."""
    job_id = _require_int(kwargs, "job_id")
    job_list = _job_list(after)
    if job_list is None:
        return _cannot("state_after has no jobs section")
    job = next((j for j in job_list if j.get("id") == job_id), None)
    if job is None:
        return _cannot(
            f"job #{job_id} is not in state_after's jobs list — "
            f"it finished or was cancelled, so the flag cannot "
            f"be shown")
    flag = job.get("suspend") is True
    verb = "suspended" if want else "resumed"
    if flag == want:
        return _pass(
            f"job #{job_id} ({job.get('type')}) is {verb} in "
            f"state_after")
    return _fail(
        f"job #{job_id} ({job.get('type')}): wanted suspend "
        f"{'set' if want else 'clear'}, observed "
        f"{'set' if flag else 'clear'} in state_after")


def _check_suspend_job(kwargs: dict[str, Any],
                       before: dict[str, Any],
                       after: dict[str, Any]) -> Verdict:
    return _check_job_suspended(kwargs, before, after, True)


def _check_resume_job(kwargs: dict[str, Any],
                      before: dict[str, Any],
                      after: dict[str, Any]) -> Verdict:
    return _check_job_suspended(kwargs, before, after, False)


# -- composed tasks -----------------------------------------------------------


def _task_job_present(state: dict[str, Any], job_type: int,
                      reaction: str | None) -> bool:
    count = _count_jobs(state, job_type, reaction)
    return count is not None and count >= 1


def _task_job_item_count(state: dict[str, Any], job_type: int,
                         reaction: str | None) -> int | None:
    """job_items carried by the first matching queued job, or None
    when no such job is queued, the jobs section is missing, or the
    collect predates the ``job_item_count`` field (jobs.lua,
    2026-12-04). A bare plain job carries 0 — the defect
    signature: it runs its timer and vanishes producing nothing,
    so a check that only asks "is the job queued" passes a job
    that can never complete. Callers treat 0 as a fail and None
    as unverifiable, never as a pass."""
    entries = _job_list(state)
    if entries is None:
        return None
    for job in entries:
        if isinstance(job, dict) and _job_matches(job, job_type,
                                                  reaction):
            count = job.get("job_item_count")
            if isinstance(count, int) and not isinstance(count, bool):
                return count
            return None
    return None


def _check_task_brew(kwargs: dict[str, Any],
                     before: dict[str, Any],
                     after: dict[str, Any]) -> Verdict:
    _optional_int(kwargs, "count", 1)
    drink_before = _stock_number(before, "drink_units")
    drink_after = _stock_number(after, "drink_units")
    if drink_before is None or drink_after is None:
        return _cannot("one of the states has no drink stock")
    if drink_after > drink_before:
        return _pass(
            f"brew completed: drink {drink_before} -> {drink_after}")
    job_here = (_task_job_present(after, 211,
                                  "BREW_DRINK_FROM_PLANT")
                or _task_job_present(
                    after, 211, "BREW_DRINK_FROM_PLANT_GROWTH"))
    if job_here:
        return _pass(
            f"brew job queued (drink {drink_before} -> "
            f"{drink_after}, no increase yet — the job is still "
            f"running)")
    # Dwarves drink between states, so a late state_after can
    # false-fail a completed brew; the reason names the numbers.
    return _fail(
        f"expected drink to increase after brewing, but drink went "
        f"{drink_before} -> {drink_after} and no brew job is "
        f"queued")


def _check_task_cook(kwargs: dict[str, Any],
                     before: dict[str, Any],
                     after: dict[str, Any]) -> Verdict:
    # The product is the proof — but the product is a FOOD stack,
    # not a food_units rise. Live 2026-12-04 (scratch fort, six
    # manager-order meals): a meal replaces one raw food stack
    # with one FOOD stack of the same size, so food_units and
    # food_stacks are FLAT across real cooking (32u/7 stacks
    # before and after every cook) while FOOD stacks rise 0 -> 6.
    # The old rule ("food must increase") could never pass a real
    # cook and could pass on unrelated eating/fishing noise, so it
    # is gone: completion is FOOD stacks up by the asked count.
    # Still in flight is a queued PrepareMeal carrying an item
    # (a manager-created job carries exactly one placeholder item
    # and cooks) or a pending PrepareMeal manager order (its
    # amount_left has not run out yet). A bare queued cook
    # (0 job_items) still fails: a direct PrepareMeal with no
    # items runs its timer and vanishes producing nothing.
    count = _optional_int(kwargs, "count", 1)
    food_before = _item_stacks(before, "FOOD")
    food_after = _item_stacks(after, "FOOD")
    if food_before is None or food_after is None:
        return _cannot("one of the states has no items section")
    if food_after - food_before >= count:
        return _pass(
            f"cook completed: {count} prepared meal(s) in stock "
            f"(FOOD stacks {food_before} -> {food_after})")
    # Still in flight: a queued PrepareMeal carrying an item (a
    # manager-created job carries exactly one placeholder item
    # and cooks) or a pending PrepareMeal manager order (its
    # amount_left has not run out yet). The order check comes
    # before the bare-job fail: a pending order is real work in
    # progress even if a separate bare direct job is also queued.
    # When kwargs names order_id (the daemon's task:cook path),
    # only that order counts — a stale pending order from an
    # earlier timed-out task must not pass this one (see
    # _pending_manager_order_amount).
    if _task_job_present(after, 115, None):
        items = _task_job_item_count(after, 115, None)
        if items is not None and items >= 1:
            return _pass(
                f"cook job queued carrying {items} item(s) "
                f"(FOOD stacks {food_before} -> {food_after}, no "
                f"meal landed yet — the job is still running)")
    pending = _pending_manager_order_amount(
        after, "PrepareMeal", kwargs.get("order_id"))
    if pending is not None and pending > 0:
        scoped = (f"manager order #{kwargs['order_id']} "
                  if kwargs.get("order_id") is not None
                  else "manager order ")
        return _pass(
            f"{scoped}for PrepareMeal pending "
            f"({pending} meal(s) left; FOOD stacks "
            f"{food_before} -> {food_after}, no meal landed yet "
            f"— the order is still being worked)")
    if _task_job_present(after, 115, None):
        items = _task_job_item_count(after, 115, None)
        if items is None:
            return _cannot(
                "the queued cook job carries no job-item count in "
                "this state — a bare cook (0 items) produces "
                "nothing and cannot be told from a real one")
        return _fail(
            "cook job queued bare (0 job_items): a PrepareMeal "
            "with no items runs its timer and vanishes producing "
            "nothing, so this is not a cook in progress")
    return _fail(
        f"expected {count} prepared meal(s) after cooking, but "
        f"FOOD stacks went {food_before} -> {food_after} and no "
        f"cook job is queued and no PrepareMeal manager order "
        f"is pending")


def _check_task_smelt_ore(kwargs: dict[str, Any],
                          before: dict[str, Any],
                          after: dict[str, Any]) -> Verdict:
    # The product is the proof — BAR units of the named metal.
    # Live 2026-12-04 (scratch fort, job #1271 dumped — see
    # docs/ADVANCED_MECHANICS.md §9): 1 native-gold boulder +
    # 1 charcoal -> 4 gold bars, "Smelt native gold Ore (1) has
    # been completed". One boulder yields FOUR bars, so
    # completion is BAR|INORGANIC:<product> units up by 4 *
    # count. Still in flight is a queued SmeltOre carrying two
    # job_items (the manager-created job carries [BOULDER ore] +
    # [BAR fuel]) or a pending SmeltOre manager order (its
    # amount_left has not run out yet). A queued smelt with
    # fewer than 2 job_items still fails: a direct SmeltOre
    # with no items runs its timer and vanishes producing
    # nothing (r2-20), and a one-item smelt is not the working
    # shape either. ``product`` is REQUIRED in kwargs (a
    # ValueError when missing, per the module's malformed-input
    # rule): without the metal named no bar row can be read,
    # and this module never guesses a product from the ore.
    count = _optional_int(kwargs, "count", 1)
    product = kwargs.get("product")
    if not isinstance(product, str) or not product:
        raise ValueError(
            "task:smelt_ore needs 'product' in kwargs (the bar "
            "the ore yields, e.g. 'GOLD') — without it no bar "
            "row can be read")
    bars_before = _bar_units(before, product)
    bars_after = _bar_units(after, product)
    if bars_before is None or bars_after is None:
        return _cannot("one of the states has no stocks section")
    if bars_after - bars_before >= count * 4:
        return _pass(
            f"smelt completed: {count} smelt(s) produced "
            f"{bars_after - bars_before} {product} bar(s) "
            f"(BAR {bars_before} -> {bars_after})")
    # Still in flight: a queued SmeltOre carrying 2 job_items
    # (a manager-created job carries exactly two and smelts)
    # or a pending SmeltOre manager order (its amount_left has
    # not run out yet). The order check comes before the bare-job
    # fail: a pending order is real work in progress even if a
    # separate bare direct job is also queued. When kwargs names
    # order_id (the daemon's task:smelt_ore path), only that
    # order counts — a stale pending order from an earlier
    # timed-out task must not pass this one (see
    # _pending_manager_order_amount).
    if _task_job_present(after, 90, None):
        items = _task_job_item_count(after, 90, None)
        if items is not None and items >= 2:
            return _pass(
                f"smelt job queued carrying {items} item(s) "
                f"({product} bars {bars_before} -> {bars_after}, "
                f"no bar landed yet — the job is still running)")
    pending = _pending_manager_order_amount(
        after, "SmeltOre", kwargs.get("order_id"))
    if pending is not None and pending > 0:
        scoped = (f"manager order #{kwargs['order_id']} "
                  if kwargs.get("order_id") is not None
                  else "manager order ")
        return _pass(
            f"{scoped}for SmeltOre pending "
            f"({pending} smelt(s) left; {product} bars "
            f"{bars_before} -> {bars_after}, no bar landed yet "
            f"— the order is still being worked)")
    if _task_job_present(after, 90, None):
        items = _task_job_item_count(after, 90, None)
        if items is None:
            return _cannot(
                "the queued smelt job carries no job-item count in "
                "this state — a bare smelt (0 items) produces "
                "nothing and cannot be told from a real one")
        return _fail(
            f"smelt job queued with fewer than 2 job_items "
            f"({items}): the working SmeltOre job carries an ore "
            f"boulder and a fuel bar, so this is not a smelt in "
            "progress")
    return _fail(
        f"expected {count * 4} {product} bar(s) after smelting, "
        f"but BAR went {bars_before} -> {bars_after} and no "
        f"smelt job is queued and no SmeltOre manager order "
        f"is pending")


def _check_task_make_weapon(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    # The product is the proof — WEAPON units of the named metal.
    # Live 2026-12-04 (scratch fort, job #266 dumped — see
    # docs/ADVANCED_MECHANICS.md §9): 1 gold bar + 1 charcoal ->
    # 1 gold short sword (subtype 3, quality 1). One bar yields
    # ONE weapon, so completion is WEAPON|INORGANIC:<product>
    # units up by count. Still in flight is a queued MakeWeapon
    # carrying two job_items (the manager-created job carries
    # [BAR metal] + [BAR fuel]) or a pending MakeWeapon manager
    # order (its amount_left has not run out yet). A queued weapon
    # job with fewer than 2 job_items still fails: the working
    # shape carries a bar and a fuel bar, and a bare MakeWeapon
    # order is refused by manager_order_create. ``product`` is
    # REQUIRED in kwargs (a ValueError when missing, per the
    # module's malformed-input rule): without the metal named no
    # weapon row can be read, and this module never guesses a
    # product from the bar.
    count = _optional_int(kwargs, "count", 1)
    product = kwargs.get("product")
    if not isinstance(product, str) or not product:
        raise ValueError(
            "task:make_weapon needs 'product' in kwargs (the "
            "weapon material, e.g. 'GOLD') — without it no weapon "
            "row can be read")
    weapons_before = _weapon_units(before, product)
    weapons_after = _weapon_units(after, product)
    if weapons_before is None or weapons_after is None:
        return _cannot("one of the states has no stocks section")
    if weapons_after - weapons_before >= count:
        return _pass(
            f"weapon forged: {count} weapon(s) produced "
            f"{weapons_after - weapons_before} {product} weapon(s) "
            f"(WEAPON {weapons_before} -> {weapons_after})")
    # Still in flight: a queued MakeWeapon carrying 2 job_items
    # (a manager-created job carries exactly two and forges) or a
    # pending MakeWeapon manager order (its amount_left has not
    # run out yet). The order check comes before the bare-job
    # fail: a pending order is real work in progress even if a
    # separate bare direct job is also queued. When kwargs names
    # order_id (the daemon's task:make_weapon path), only that
    # order counts — a stale pending order from an earlier
    # timed-out task must not pass this one (see
    # _pending_manager_order_amount).
    if _task_job_present(after, 97, None):
        items = _task_job_item_count(after, 97, None)
        if items is not None and items >= 2:
            return _pass(
                f"weapon job queued carrying {items} item(s) "
                f"({product} weapons {weapons_before} -> "
                f"{weapons_after}, no weapon landed yet — the job "
                f"is still running)")
    pending = _pending_manager_order_amount(
        after, "MakeWeapon", kwargs.get("order_id"))
    if pending is not None and pending > 0:
        scoped = (f"manager order #{kwargs['order_id']} "
                  if kwargs.get("order_id") is not None
                  else "manager order ")
        return _pass(
            f"{scoped}for MakeWeapon pending "
            f"({pending} weapon(s) left; {product} weapons "
            f"{weapons_before} -> {weapons_after}, no weapon "
            f"landed yet — the order is still being worked)")
    if _task_job_present(after, 97, None):
        items = _task_job_item_count(after, 97, None)
        if items is None:
            return _cannot(
                "the queued weapon job carries no job-item count "
                "in this state — a bare weapon job (0 items) "
                "produces nothing and cannot be told from a real "
                "one")
        return _fail(
            f"weapon job queued with fewer than 2 job_items "
            f"({items}): the working MakeWeapon job carries a "
            f"metal bar and a fuel bar, so this is not a weapon "
            f"in progress")
    return _fail(
        f"expected {count} {product} weapon(s) after forging, "
        f"but WEAPON went {weapons_before} -> {weapons_after} "
        f"and no weapon job is queued and no MakeWeapon manager "
        f"order is pending")


def _check_ensure_manager_office(kwargs: dict[str, Any],
                                 before: dict[str, Any],
                                 after: dict[str, Any]) -> Verdict:
    # The office lives in the rooms read (rooms.lua), not in any
    # observe section — the buildings section carries no is_room
    # / owner_id — so no observe state can show it. The action
    # verifies itself by a rooms re-read before returning ok;
    # this check stays unverifiable rather than claiming an
    # office from a state that cannot show one. The registry
    # entry exists so the coverage test knows the gap is
    # deliberate, not an oversight.
    return _cannot(
        "the manager's office is not visible in an observe state "
        "(rooms.lua is not an observe section); the action "
        "verifies it by a rooms re-read instead")


def _check_task_make_bed(kwargs: dict[str, Any],
                         before: dict[str, Any],
                         after: dict[str, Any]) -> Verdict:
    _optional_int(kwargs, "count", 1)
    if _task_job_present(after, 211, "MAKE WOODEN BED"):
        return _pass("make-bed job queued")
    beds_before = _item_units(before, "BED")
    beds_after = _item_units(after, "BED")
    if beds_before is None or beds_after is None:
        return _cannot("one of the states has no items section")
    if beds_after > beds_before:
        return _pass(f"bed made: BED items {beds_before} -> "
                     f"{beds_after}")
    return _fail(
        f"expected a bed to be made, but BED items went "
        f"{beds_before} -> {beds_after} and no make-bed job is "
        f"queued")


def _check_task_make_barrel(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    _optional_int(kwargs, "count", 1)
    if _task_job_present(after, 211, "MAKE WOODEN BARREL"):
        return _pass("make-barrel job queued")
    barrels_before = _stock_number(before, "barrels")
    barrels_after = _stock_number(after, "barrels")
    if barrels_before is None or barrels_after is None:
        return _cannot("one of the states has no barrel stock")
    if barrels_after > barrels_before:
        return _pass(f"barrel made: barrels {barrels_before} -> "
                     f"{barrels_after}")
    return _fail(
        f"expected a barrel to be made, but barrels went "
        f"{barrels_before} -> {barrels_after} and no make-barrel "
        f"job is queued")


def _check_task_make_slab(kwargs: dict[str, Any],
                          before: dict[str, Any],
                          after: dict[str, Any]) -> Verdict:
    # LP-13: ConstructSlab is job_type 212, a plain job (no
    # reaction). The product is the proof: a finished slab raises
    # the SLAB count. A still-queued slab passes ONLY when it
    # carries its stone — the old check ("job queued" = pass)
    # masked the bare-slab defect for days: 8 bare jobs queued,
    # 0 slabs, stone untouched (2026-12-03). A bare queued job
    # (0 job_items) FAILS: it runs its timer and vanishes
    # producing nothing, so it is not work in progress. A collect
    # without job_item_count cannot tell the two apart and is
    # unverifiable, never a pass.
    _optional_int(kwargs, "count", 1)
    slabs_before = _item_units(before, "SLAB")
    slabs_after = _item_units(after, "SLAB")
    if slabs_before is None or slabs_after is None:
        return _cannot("one of the states has no items section")
    if slabs_after > slabs_before:
        return _pass(f"slab made: SLAB items {slabs_before} -> "
                     f"{slabs_after}")
    if not _task_job_present(after, 212, None):
        return _fail(
            f"expected a slab to be made, but SLAB items went "
            f"{slabs_before} -> {slabs_after} and no make-slab "
            f"job is queued")
    items = _task_job_item_count(after, 212, None)
    if items is None:
        return _cannot(
            "the queued make-slab job carries no job-item count "
            "in this state — a bare slab (0 items) produces "
            "nothing and cannot be told from a real one")
    if items >= 1:
        return _pass(
            f"make-slab job queued carrying {items} item(s) "
            f"(SLAB items {slabs_before} -> {slabs_after}, no "
            f"increase yet — the job is still running)")
    return _fail(
        "make-slab job queued bare (0 job_items): a "
        "ConstructSlab with no items runs its timer and "
        "vanishes producing nothing, so this is not a slab in "
        "progress")


def _check_task_engrave_slab(kwargs: dict[str, Any],
                             before: dict[str, Any],
                             after: dict[str, Any]) -> Verdict:
    # LP-13: EngraveSlab is job_type 213, a plain job. The items
    # section cannot tell a blank slab from an engraved one, so a
    # finished engraving with no queued job is unverifiable here
    # (the daemon counts completed slab:engrave decisions from the
    # journal instead). A still-queued engraving passes ONLY when
    # it carries its slab — a bare EngraveSlab (0 job_items)
    # vanishes in under 20 s with the slab still blank (live
    # 2026-12-04), so "job queued" alone must not pass. A
    # collect without job_item_count cannot tell the two apart
    # and is unverifiable, never a pass.
    _optional_int(kwargs, "count", 1)
    if not _task_job_present(after, 213, None):
        return _cannot(
            "engraved slabs cannot be read from state — the items "
            "section cannot tell blank from engraved")
    items = _task_job_item_count(after, 213, None)
    if items is None:
        return _cannot(
            "the queued engrave-slab job carries no job-item "
            "count in this state — a bare engraving (0 items) "
            "produces nothing and cannot be told from a real one")
    if items >= 1:
        return _pass(
            f"engrave-slab job queued carrying {items} item(s)")
    return _fail(
        "engrave-slab job queued bare (0 job_items): an "
        "EngraveSlab with no items vanishes producing nothing, "
        "so this is not an engraving in progress")


def _check_task_gather(kwargs: dict[str, Any],
                       before: dict[str, Any],
                       after: dict[str, Any]) -> Verdict:
    # GatherPlants jobs are the primary signal: a 0-yield gather
    # (fruit shrubs out of season bear nothing) produces no food
    # increase, so food alone cannot prove or disprove the gather.
    after_list = _job_list(after)
    if after_list is None:
        return _cannot("state_after has no jobs section")
    n_after = sum(1 for j in after_list
                  if isinstance(j, dict)
                  and j.get("type") == "GatherPlants")
    if n_after >= 1:
        return _pass(f"gather designated: {n_after} GatherPlants "
                     f"job(s) in the job list")
    food_before = _stock_number(before, "food_units")
    food_after = _stock_number(after, "food_units")
    if food_before is None or food_after is None:
        return _cannot("one of the states has no food stock")
    if food_after > food_before:
        return _pass(
            f"gather completed: food {food_before} -> {food_after} "
            f"(no GatherPlants job remains)")
    return _fail(
        f"expected a gather to happen, but no GatherPlants job is "
        f"queued and food went {food_before} -> {food_after}")


def _check_task_farm(kwargs: dict[str, Any],
                     before: dict[str, Any],
                     after: dict[str, Any]) -> Verdict:
    after_list = _job_list(after)
    if after_list is None:
        return _cannot("state_after has no jobs section")
    n_after = sum(1 for j in after_list
                  if isinstance(j, dict)
                  and j.get("type") == "PlantSeeds")
    if n_after >= 1:
        return _pass(f"farm planting underway: {n_after} PlantSeeds "
                     f"job(s) in the job list")
    seeds_before = _stock_number(before, "seeds_units")
    seeds_after = _stock_number(after, "seeds_units")
    if seeds_before is None or seeds_after is None:
        return _cannot("one of the states has no seed stock")
    if seeds_after < seeds_before:
        return _pass(
            f"farm planted: seeds {seeds_before} -> {seeds_after} "
            f"(no PlantSeeds job remains)")
    return _fail(
        f"expected farm planting, but no PlantSeeds job is queued "
        f"and seeds went {seeds_before} -> {seeds_after}")


def _check_task_drain_flood(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    # The drain's effect is a water drop in the flooded area. The
    # task verifies it itself with a re-scan (water_before /
    # water_after in its evidence) — the postcondition collect
    # carries no water section, so this check can only re-verify
    # when the caller passes water-bearing states; otherwise it
    # is unverifiable, never a false pass or fail. When both
    # states do carry water, the count is taken over the
    # before-detection's cluster tiles (the flooded area), never
    # over the whole map — pond/brook water elsewhere is normal
    # water, not the flood. With no detection in the before state
    # there is nothing to scope by, so the count falls back to
    # all before-water tiles (the drain only runs with a
    # detection, so this is a test/caller fallback, not the live
    # path).
    before_water = _water_tiles(before)
    after_water = _water_tiles(after)
    if before_water is None or after_water is None:
        return _cannot(
            "neither state carries a water section — the drain's "
            "own re-scan inside the task is the verification")
    cluster_pos = _flood_cluster_tiles(before)
    if cluster_pos is None:
        cluster_pos = {(t["x"], t["y"], t["z"])
                       for t in before_water}
    if not cluster_pos:
        return _cannot("no water in the before state to drain")
    n_before = sum(1 for t in before_water
                   if (t["x"], t["y"], t["z"]) in cluster_pos)
    n_after = sum(1 for t in after_water
                  if (t["x"], t["y"], t["z"]) in cluster_pos)
    if n_after < n_before:
        return _pass(
            f"drain completed: water in the flooded area "
            f"{n_before} -> {n_after}")
    return _fail(
        f"expected the water to drop after draining, but the "
        f"flooded area went {n_before} -> {n_after} — the source "
        f"is still open; closing it is decision-owed, not a dig "
        f"failure")


def _water_tiles(state: dict[str, Any]
                 ) -> list[dict[str, Any]] | None:
    """The water section's tile list, or None when the state
    carries no water section. Malformed tiles are skipped, never
    counted — a tile without int x/y/z is not a tile."""
    section = _section(state, "water")
    if section is None:
        return None
    tiles = section.get("tiles")
    if not isinstance(tiles, list):
        return None
    out = []
    for t in tiles:
        if not isinstance(t, dict):
            continue
        x, y, z = t.get("x"), t.get("y"), t.get("z")
        if any(not isinstance(v, int) or isinstance(v, bool)
               for v in (x, y, z)):
            continue
        out.append({"x": x, "y": y, "z": z})
    return out


def _flood_cluster_tiles(state: dict[str, Any]
                         ) -> set[tuple[int, int, int]] | None:
    """The (x, y, z) positions of the before-detection's flood
    clusters, or None when the state carries no flood detection.
    A detection without tile lists reads as an empty set (the
    cluster positions are unknown), never as a guess."""
    detection = state.get("flood")
    if not isinstance(detection, dict):
        return None
    clusters = detection.get("clusters")
    if not isinstance(clusters, list):
        return set()
    pos: set[tuple[int, int, int]] = set()
    for c in clusters:
        if not isinstance(c, dict):
            continue
        for t in c.get("tiles") or []:
            if not isinstance(t, dict):
                continue
            x, y, z = t.get("x"), t.get("y"), t.get("z")
            if any(not isinstance(v, int) or isinstance(v, bool)
                   for v in (x, y, z)):
                continue
            pos.add((x, y, z))
    return pos


def _check_task_stock_drink(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    # The recipe's end effect is drink (make a barrel, then brew).
    # Same check as task:brew.
    return _check_task_brew(kwargs, before, after)


def _check_task_weave_cloth(kwargs: dict[str, Any],
                            before: dict[str, Any],
                            after: dict[str, Any]) -> Verdict:
    # R2-19: a weave turns 1 thread into 1 cloth. The product
    # is the proof; a still-queued weave passes ONLY when it
    # carries its thread — the bare-job lesson (cook, slab): a
    # WeaveCloth with 0 job_items runs its timer and vanishes
    # producing nothing, and a thread-less job cancels with
    # "Needs 1 unused thread" (the clean base's silk sits in
    # the caverns, unreachable). A collect without
    # job_item_count cannot tell the two apart and is
    # unverifiable, never a pass.
    _optional_int(kwargs, "count", 1)
    cloth_before = _stock_number(before, "cloth_units")
    cloth_after = _stock_number(after, "cloth_units")
    if cloth_before is None or cloth_after is None:
        return _cannot("one of the states has no cloth stock")
    if cloth_after > cloth_before:
        return _pass(
            f"weave completed: cloth {cloth_before} -> "
            f"{cloth_after}")
    if not _task_job_present(after, 116, None):
        return _fail(
            f"expected cloth to increase after weaving, but cloth "
            f"went {cloth_before} -> {cloth_after} and no weave "
            f"job is queued")
    items = _task_job_item_count(after, 116, None)
    if items is None:
        return _cannot(
            "the queued weave job carries no job-item count in "
            "this state — a bare weave (0 items) produces nothing "
            "and cannot be told from a real one")
    if items >= 1:
        return _pass(
            f"weave job queued carrying {items} item(s) "
            f"(cloth {cloth_before} -> {cloth_after}, no increase "
            f"yet — the job is still running)")
    return _fail(
        "weave job queued bare (0 job_items): a WeaveCloth with "
        "no items runs its timer and vanishes producing nothing, "
        "so this is not a weave in progress")


def _make_garment_check(job_type: int, item_type: str,
                        label: str):
    """A clothier task check (R2-19): the garment count is the
    proof (shoes/gloves come in pairs, +2 per job); a
    still-queued job passes ONLY when it carries its cloth —
    the bare-job lesson, as for weave/cook/slab above."""
    def _check(kwargs: dict[str, Any],
               before: dict[str, Any],
               after: dict[str, Any]) -> Verdict:
        _optional_int(kwargs, "count", 1)
        if _task_job_present(after, job_type, None):
            items = _task_job_item_count(after, job_type, None)
            if items is None:
                return _cannot(
                    f"the queued {label} job carries no job-item "
                    f"count in this state — a bare job (0 items) "
                    f"produces nothing and cannot be told from a "
                    f"real one")
            if items >= 1:
                return _pass(
                    f"{label} job queued carrying {items} item(s)")
            return _fail(
                f"{label} job queued bare (0 job_items): it runs "
                f"its timer and vanishes producing nothing, so "
                f"this is not a {label} in progress")
        got_before = _item_units(before, item_type)
        got_after = _item_units(after, item_type)
        if got_before is None or got_after is None:
            return _cannot("one of the states has no items section")
        if got_after > got_before:
            return _pass(
                f"{label} made: {item_type} items {got_before} -> "
                f"{got_after}")
        return _fail(
            f"expected {label} to be made, but {item_type} items "
            f"went {got_before} -> {got_after} and no {label} job "
            f"is queued")
    return _check




def _make_fuel_check(job_type: int, stock_key: str, label: str):
    """A wood-furnace task check (R2-20): the fuel/ash bar count
    is the proof (1 log -> 1 charcoal bar / 1 ash bar, live
    jobs 145/146); a still-queued job passes ONLY when it
    carries its wood — the bare-job lesson, as for weave/cook/
    slab above."""
    def _check(kwargs: dict[str, Any],
               before: dict[str, Any],
               after: dict[str, Any]) -> Verdict:
        _optional_int(kwargs, "count", 1)
        if _task_job_present(after, job_type, None):
            items = _task_job_item_count(after, job_type, None)
            if items is None:
                return _cannot(
                    f"the queued {label} job carries no job-item "
                    f"count in this state — a bare job (0 items) "
                    f"produces nothing and cannot be told from a "
                    f"real one")
            if items >= 1:
                return _pass(
                    f"{label} job queued carrying {items} item(s)")
            return _fail(
                f"{label} job queued bare (0 job_items): it runs "
                f"its timer and vanishes producing nothing, so "
                f"this is not a {label} in progress")
        got_before = _stock_number(before, stock_key)
        got_after = _stock_number(after, stock_key)
        if got_before is None or got_after is None:
            return _cannot(
                f"one of the states has no {stock_key} stock")
        if got_after > got_before:
            return _pass(
                f"{label} made: {stock_key} {got_before} -> "
                f"{got_after}")
        return _fail(
            f"expected {label} to be made, but {stock_key} went "
            f"{got_before} -> {got_after} and no {label} job "
            f"is queued")
    return _check

# The recipe's end effect is shoes (weave, then cut).
# Same check as task:make_shoes.
def _check_task_make_shoes_from_thread(
        kwargs: dict[str, Any],
        before: dict[str, Any],
        after: dict[str, Any]) -> Verdict:
    return _make_garment_check(118, "SHOES", "make-shoes")(
        kwargs, before, after)


def _make_furniture_check(job_type: int, item_type: str,
                          label: str):
    """A milling-furniture task check (R2-19): the furniture
    count is the proof (1 quern/millstone/mechanism per job);
    a still-queued job passes ONLY when it carries its wood —
    the bare-job lesson, as for weave/cook/slab above."""
    def _check(kwargs: dict[str, Any],
               before: dict[str, Any],
               after: dict[str, Any]) -> Verdict:
        _optional_int(kwargs, "count", 1)
        if _task_job_present(after, job_type, None):
            items = _task_job_item_count(after, job_type, None)
            if items is None:
                return _cannot(
                    f"the queued {label} job carries no job-item "
                    f"count in this state — a bare job (0 items) "
                    f"produces nothing and cannot be told from a "
                    f"real one")
            if items >= 1:
                return _pass(
                    f"{label} job queued carrying {items} item(s)")
            return _fail(
                f"{label} job queued bare (0 job_items): it runs "
                f"its timer and vanishes producing nothing, so "
                f"this is not a {label} in progress")
        got_before = _item_units(before, item_type)
        got_after = _item_units(after, item_type)
        if got_before is None or got_after is None:
            return _cannot("one of the states has no items section")
        if got_after > got_before:
            return _pass(
                f"{label} made: {item_type} items {got_before} -> "
                f"{got_after}")
        return _fail(
            f"expected {label} to be made, but {item_type} items "
            f"went {got_before} -> {got_after} and no {label} job "
            f"is queued")
    return _check


# -- pseudo-actions -----------------------------------------------------------


def _check_pause(kwargs: dict[str, Any],
                 before: dict[str, Any],
                 after: dict[str, Any]) -> Verdict:
    wanted = _require_bool(kwargs, "paused")
    status = _section(after, "status")
    if status is None:
        return _cannot("state_after has no status section")
    paused = status.get("paused")
    if not isinstance(paused, bool):
        return _cannot("state_after status carries no paused flag")
    if paused == wanted:
        return _pass(f"game {'paused' if wanted else 'running'} as "
                     f"requested")
    return _fail(
        f"expected the game {'paused' if wanted else 'running'}, "
        f"but state_after says "
        f"{'paused' if paused else 'running'}")


def _check_log(kwargs: dict[str, Any],
               before: dict[str, Any],
               after: dict[str, Any]) -> Verdict:
    return _cannot("a log entry has no game-state effect to verify")


def _check_ui(action: str) -> Verdict:
    return _cannot(
        f"{action} drives menus by keystroke; its effect is not "
        f"named in the observe state")


# -- registry + entry point ---------------------------------------------------


def _make_unobservable_check(why: str):
    """An action's effect cannot be seen in the observe state.

    Used by the trade actions (no trade screen, depot flags or
    per-item depot stock in state) and by appoint_noble (no nobles
    section). Kept as one factory so the reasons sit together in the
    table and cannot drift apart. Never returns pass.
    """

    def check(kwargs: dict[str, Any],
              before: dict[str, Any],
              after: dict[str, Any]) -> Verdict:
        return _cannot(why)

    return check


_CHECKS: dict[str, Any] = {
    "designate_dig": _check_designate_dig,
    "designate_smooth": _check_designate_smooth,
    "designate_engrave": _check_designate_engrave,
    "dig_to_completion": _check_dig_to_completion,
    "designate_chop": _check_designate_chop,
    "designate_gather": _check_designate_gather,
    "manager_order_create": _check_manager_order_create,
    "manager_order_remove": _check_manager_order_remove,
    "build_workshop": _check_build_workshop,
    "build_depot": _check_build_depot,
    "build_trap": _check_build_trap,
    "build_lever": _check_build_lever,
    "pull_lever": _check_pull_lever,
    "link_lever": _check_link_lever,
    "labor_toggle": _check_labor_toggle,
    "queue_job": _check_queue_job,
    "suspend_job": _check_suspend_job,
    "resume_job": _check_resume_job,
    "build_farm_plot": _check_build_farm_plot,
    "set_farm_crop": _check_set_farm_crop,
    "set_kitchen_exclusion": _check_set_kitchen_exclusion,
    "set_item_forbidden": _check_set_item_forbidden,
    "lock_door": _check_lock_door,
    "unlock_door": _check_unlock_door,
    "build_furniture": _check_build_furniture,
    "ensure_manager_office": _check_ensure_manager_office,
    "deconstruct_building": _check_deconstruct_building,
    "create_stockpile": _check_create_stockpile,
    "create_zone": _check_create_zone,
    "set_coffin_burial": _check_set_coffin_burial,
    "designate_jail": _check_designate_jail,
    # R2-21 animal handling: the observe state carries no
    # per-animal pasture/slaughter fields (GET /v1/animals is
    # the read route); each action's Lua read-back is the
    # evidence, live-proved in proof/r2-21-farming.
    "assign_pasture": _make_unobservable_check(
        "the observe state carries no per-animal pasture "
        "assignment; the action's zone+ref read-back is the "
        "evidence (GET /v1/animals re-reads it)"),
    "unassign_pasture": _make_unobservable_check(
        "the observe state carries no per-animal pasture "
        "assignment; the action's cleared-assignment "
        "read-back is the evidence (GET /v1/animals "
        "re-reads it)"),
    "mark_slaughter": _make_unobservable_check(
        "the observe state carries no per-animal slaughter "
        "mark; the action's flags2.slaughter read-back is "
        "the evidence (GET /v1/animals re-reads it)"),
    "mark_gelding": _make_unobservable_check(
        "the observe state carries no per-animal gelding "
        "mark; the action's flags3 read-back is the "
        "evidence (GET /v1/animals re-reads it)"),
    "assign_training": _make_unobservable_check(
        "the observe state carries no per-animal training "
        "assignment; the action's assignment read-back is "
        "the evidence (GET /v1/animals re-reads it)"),
    "assign_cage": _make_unobservable_check(
        "the observe state carries no per-animal cage "
        "assignment; the action's assigned_units read-back "
        "is the evidence (GET /v1/animals re-reads it)"),
    "unassign_cage": _make_unobservable_check(
        "the observe state carries no per-animal cage "
        "assignment; the action's cleared-listing read-back "
        "is the evidence (GET /v1/animals re-reads it)"),
    "assign_restraint": _make_unobservable_check(
        "the observe state carries no per-animal restraint "
        "assignment; the action's assigned-pointer read-back "
        "is the evidence (GET /v1/animals re-reads it)"),
    "unassign_restraint": _make_unobservable_check(
        "the observe state carries no per-animal restraint "
        "assignment; the action's cleared-pointer read-back "
        "is the evidence (GET /v1/animals re-reads it)"),
    "assign_work_animal": _make_unobservable_check(
        "the observe state carries no per-animal owner; the "
        "action's Pet-slot read-back is the evidence "
        "(GET /v1/animals re-reads it)"),
    "forbid_clutch": _make_unobservable_check(
        "the observe state carries no nest-box clutch "
        "forbidden count; the action's egg-flag read-back "
        "is the evidence (GET /v1/animals re-reads it)"),
    "set_fertilize": _make_unobservable_check(
        "the buildings section carries seasonal_fertilize "
        "but the postcondition state shape does not compare "
        "it; the action's flag read-back is the evidence"),
    "irrigate": _make_unobservable_check(
        "the observe state carries no per-tile mud spatter, "
        "so muddying cannot be re-read from state — the "
        "action's own mud read-back (probe_irrigation.lua) "
        "is the evidence; the plot build on the mud is the "
        "state-visible follow-up"),
    "build_well": _check_build_well,
    "build_pump": _check_build_pump,
    # operate_pump: pump_manually is not in the observe
    # state; the action's flag read-back is the evidence.
    "operate_pump": _make_unobservable_check(
        "the observe state carries no pump_manually flag, "
        "so manual operation cannot be re-read from state "
        "— the action's own flag read-back is the evidence; "
        "water movement is proven by depth re-reads"),
    # Caravan-leg trade: the observe state carries no trade screen,
    # no depot trade flags and no per-item depot stock, so none of
    # these effects can be re-verified from state. Each returns
    # unverifiable with the reason, never a silent pass; the
    # action's own read-back is the evidence (see actions.py).
    "trade_request_trader": _make_unobservable_check(
        "the observe state carries no depot trade flags, so the "
        "trader request cannot be re-read from state — the action's "
        "own trade_flags read-back is the evidence"),
    "trade_move_goods": _make_unobservable_check(
        "the observe state carries no depot job list, so the created "
        "BringItemToDepot jobs cannot be re-read from state — the "
        "action's own jobs read-back is the evidence"),
    "trade_enter": _make_unobservable_check(
        "the observe state carries no viewscreen focus, so the open "
        "trade screen cannot be re-read from state — the action's own "
        "screen read-back is the evidence"),
    "trade_leave": _make_unobservable_check(
        "the observe state carries no viewscreen focus, so the closed "
        "trade screen cannot be re-read from state — the action's own "
        "focus read-back is the evidence"),
    "trade_sell": _make_unobservable_check(
        "the observe state carries no trade screen, so the selection "
        "cannot be re-read from state — the action's own screen "
        "read-back is the evidence"),
    "trade_buy": _make_unobservable_check(
        "the observe state carries no trade screen, so the selection "
        "cannot be re-read from state — the action's own screen "
        "read-back is the evidence"),
    "trade_confirm": _make_unobservable_check(
        "the trade screen and the depot's per-item stock are not in "
        "the observe state, so the trade_reply and the goods leaving "
        "the depot cannot be re-read from state — the action's own "
        "two read-backs are the evidence"),
    "appoint_noble": _make_unobservable_check(
        "the observe state carries no nobles section, so the seat's "
        "holder cannot be re-read from state — ui.appoint_noble's "
        "own nobles-screen read-back is the evidence"),
    "activate_justice": _check_activate_justice,
    "interrogate": _make_unobservable_check(
        "the observe state carries no interrogation state, so "
        "the captain's InterrogateSubject job cannot be "
        "re-read from state — ui.interrogate's justice-screen "
        "read-back is the evidence"),
    "create_burrow": _check_create_burrow,
    "retarget_burrow": _check_retarget_burrow,
    "build_wall": _check_build_wall,
    "remove_wall": _check_build_wall,
    "set_civilian_alert": _check_set_civilian_alert,
    "task:brew": _check_task_brew,
    "task:cook": _check_task_cook,
    "task:smelt_ore": _check_task_smelt_ore,
    "task:make_weapon": _check_task_make_weapon,
    "task:make_bed": _check_task_make_bed,
    "task:make_barrel": _check_task_make_barrel,
    "task:make_slab": _check_task_make_slab,
    "task:engrave_slab": _check_task_engrave_slab,
    "task:gather": _check_task_gather,
    "task:farm": _check_task_farm,
    "task:stock_drink": _check_task_stock_drink,
    "task:drain_flood": _check_task_drain_flood,
    # The live-loop action name for the same drain: the
    # planner routes drain_flood to the task, so its
    # postcondition is the task's water-drop check.
    "drain_flood": _check_task_drain_flood,
    "task:weave_cloth": _check_task_weave_cloth,
    "task:make_shoes": _make_garment_check(118, "SHOES",
                                          "make-shoes"),
    "task:make_shirt": _make_garment_check(101, "ARMOR",
                                          "make-shirt"),
    "task:make_trousers": _make_garment_check(103, "PANTS",
                                             "make-trousers"),
    "task:make_gloves": _make_garment_check(117, "GLOVES",
                                           "make-gloves"),
    "task:make_helm": _make_garment_check(102, "HELM",
                                         "make-helm"),
    "task:make_shoes_from_thread":
        _check_task_make_shoes_from_thread,
    "task:construct_quern": _make_furniture_check(
        203, "QUERN", "construct-quern"),
    "task:construct_millstone": _make_furniture_check(
        204, "MILLSTONE", "construct-millstone"),
    # Mechanisms are trap parts (item_type TRAPPARTS) — live on
    # the scratch fort 2026-12-04: after two ConstructMechanisms
    # jobs ran at the mechanic's, three TRAPPARTS items sat in
    # its contained items (the TRAPCOMP items on the fort are
    # three phantoms at (-30000,-30000,-30000), not stock). The
    # counted delta (3 -> 4 on the next job) is the proof.
    "task:construct_mechanisms": _make_furniture_check(
        141, "TRAPPARTS", "construct-mechanisms"),
    # R2-20 industries: charcoal (fuel) + ash at the wood
    # furnace — the bar count is the proof (jobs 145/146).
    "task:make_charcoal": _make_fuel_check(
        186, "fuel_units", "make-charcoal"),
    "task:make_ash": _make_fuel_check(
        187, "ash_units", "make-ash"),
    "pause": _check_pause,
    "log": _check_log,
}


def verify(action: str, kwargs: dict[str, Any],
           state_before: dict[str, Any],
           state_after: dict[str, Any]) -> Verdict:
    """Verify one action's claimed effect against the game state.

    ``action`` is the ``act()`` name (``"build_workshop"``) or a
    composed-task name (``"task:brew"``). ``kwargs`` are the action's
    kwargs. ``state_before`` / ``state_after`` are observe states
    (``observe.collect`` output) from before and after the action.

    Returns a :class:`Verdict`: ``pass`` (effect observed), ``fail``
    (effect absent), or ``unverifiable`` (the state cannot show it —
    never a silent pass). Malformed input raises :class:`ValueError`.
    """
    if not isinstance(action, str) or not action:
        raise ValueError(
            f"action must be a non-empty string, got {action!r}")
    if not isinstance(kwargs, dict):
        raise ValueError(f"kwargs must be a dict, got {kwargs!r}")
    if not isinstance(state_before, dict):
        raise ValueError(
            f"state_before must be a dict, got {state_before!r}")
    if not isinstance(state_after, dict):
        raise ValueError(
            f"state_after must be a dict, got {state_after!r}")
    if action.startswith("ui:"):
        return _check_ui(action)
    check = _CHECKS.get(action)
    if check is None:
        return _cannot(
            f"no postcondition defined for action {action!r}")
    return check(kwargs, state_before, state_after)

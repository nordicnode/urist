"""Typed ids: the one place that knows what an id means.

The game numbers buildings, jobs, items, units and manager orders
out of separate namespaces, but the model used to see them all as
bare ints — and the same int can be a building, a job and an item
at once. The S1 failure was set_farm_crop on #1 (a Stockpile) and
#2-#4 (which do not exist) while the real plot was #10; the S2
journal has the same shape live (decision 60, tick 124464:
set_farm_crop on #1, "building #1 is a Workshop, not a farm
plot"). A bare int carries no domain, so nothing could stop a
wrong-DOMAIN id from reaching the game, and the error did not
teach the model the domain.

The rule (stated here, pinned by tests):

* The model-facing surface speaks typed ids only: ``bldg_<n>``
  for buildings (workshops, farm plots, levers, doors — one DF
  building namespace), ``job_<n>`` for jobs, ``item_<n>`` for
  items, ``unit_<n>`` for dwarves, ``order_<n>`` for manager
  orders. The snapshot's id listings render them, the catalog
  describes them, the prompt demands them, and the validator
  requires them.
* The boundary is the id LISTINGS, not every prose string:
  existing action-result reasons keep the bare ``#N`` form
  (they echo an id the model already supplied, or report a
  newly built id the next tick's snapshot lists typed).
  Rewriting every reason string in the codebase would churn
  75+ pinned messages for no new safety — the validator
  rejects any bare int the model copies out of prose, with
  the self-correcting error naming the typed form. That
  rejection is the teaching mechanism; the listings are the
  source of truth. New code (lock_door) writes its reasons in
  the typed form.
* Inside the harness, ids stay bare ints — the planner, the rule
  engine, the journal and ``act()`` are unchanged. The validator
  normalises a validated typed id to its int before the Decision
  is built, and ``act()`` coerces a typed id to its int at the
  boundary (so the HTTP route, which bypasses the validator,
  accepts typed ids too). One parser serves both paths, so the
  rule engine and the model path cannot disagree about what an
  id means.
* Backwards compatibility with old journal rows / old snapshots
  is NOT kept: they are history, not input, and a bare int from
  the model is rejected. Internal callers are unaffected — they
  pass ints, which ``act()`` passes through unchanged.
* ``unit`` also accepts a dwarf's name (labor_toggle always
  did); a name is not an id and carries no prefix.

Every id-bearing catalog parameter is in :data:`ID_PARAMS` —
the audit table. A parameter not listed here takes no id.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "ID_PARAMS",
    "LIST_ID_PARAMS",
    "PREFIXES",
    "coerce_id",
    "coerce_kwargs",
    "format_id",
    "format_id_value",
    "parse_typed_id",
    "validate_kwargs",
]

#: prefix -> the domain it names, in the words the
#: self-correcting errors use.
PREFIXES: dict[str, str] = {
    "bldg": "building",
    "job": "job",
    "item": "item",
    "unit": "unit",
    "order": "manager order",
}

#: (action, parameter) -> the prefix the parameter's id must
#: carry. The audit of every id-bearing catalog parameter:
#: building_id (queue_job, set_farm_crop, deconstruct_building,
#: lock_door, unlock_door), lever_id and target_id (pull/link_lever
#: and its target ARE buildings, so they share the bldg_
#: namespace, not a lever_ one), mechanism_ids (link_lever, a
#: list of item ids), job_id (suspend/resume_job), unit
#: (labor_toggle, suspend/resume_job — id or name), citizen_ids
#: (create_burrow, a list of unit ids), item_id
#: (set_item_forbidden), order_id (manager_order_remove).
#: The audit test derives the set from the registered actions,
#: so a new id parameter cannot silently escape this table
#: the way citizen_ids did (it shipped in the catalog with
#: no entry here: a typed unit_<n> list then failed inside
#: the action while bare ints passed).
#: plant raw ids (MUSHROOM_HELMET_PLUMP), job_type names and
#: coordinates are not numeric ids and take no prefix.
ID_PARAMS: dict[str, dict[str, str]] = {
    "queue_job": {"building_id": "bldg"},
    "set_farm_crop": {"building_id": "bldg"},
    "deconstruct_building": {"building_id": "bldg"},
    "lock_door": {"building_id": "bldg"},
    "unlock_door": {"building_id": "bldg"},
    "set_coffin_burial": {"building_id": "bldg"},
    "designate_jail": {"building_id": "bldg"},
    "operate_pump": {"building_id": "bldg"},
    "pull_lever": {"lever_id": "bldg"},
    "link_lever": {
        "lever_id": "bldg",
        "target_id": "bldg",
        "mechanism_ids": "item",
    },
    "suspend_job": {"job_id": "job", "unit": "unit"},
    "resume_job": {"job_id": "job", "unit": "unit"},
    "labor_toggle": {"unit": "unit"},
    "set_item_forbidden": {"item_id": "item"},
    "manager_order_remove": {"order_id": "order"},
    "create_burrow": {"citizen_ids": "unit"},
    # The trade depot is a building; trade_enter's optional
    # depot_id names one (bldg_<n>). The item lists the other
    # trade actions take are nested {"item_id": ...} dicts, so
    # they take no prefix here (the module exports the parser
    # for them; the action normalises them itself).
    "trade_enter": {"depot_id": "bldg"},
    "appoint_noble": {"unit": "unit"},
    "interrogate": {"unit": "unit"},
    # R2-21 animal handling: the animal is a unit, the
    # pasture zone is a building.
    "assign_pasture": {"unit_id": "unit",
                       "building_id": "bldg"},
    "unassign_pasture": {"unit_id": "unit"},
    "mark_slaughter": {"unit_id": "unit"},
    "mark_gelding": {"unit_id": "unit"},
    "assign_training": {"unit_id": "unit",
                        "trainer_id": "unit"},
    "assign_cage": {"unit_id": "unit",
                    "building_id": "bldg"},
    "unassign_cage": {"unit_id": "unit"},
    "assign_restraint": {"unit_id": "unit",
                         "building_id": "bldg"},
    "unassign_restraint": {"unit_id": "unit"},
    "assign_work_animal": {"unit_id": "unit",
                           "owner_id": "unit"},
    "forbid_clutch": {"building_id": "bldg"},
    "set_fertilize": {"building_id": "bldg"},
}

#: (action, parameter) whose value is a LIST of typed ids
#: (mechanism_ids is the only one: [lever-end, target-end]).
LIST_ID_PARAMS: frozenset[tuple[str, str]] = frozenset({
    ("link_lever", "mechanism_ids"),
    ("create_burrow", "citizen_ids"),
})

#: (action, parameter) whose value may be a name instead of an
#: id (unit: a dwarf's id or name, as labor_toggle always took).
NAME_OK_PARAMS: frozenset[tuple[str, str]] = frozenset({
    ("labor_toggle", "unit"),
    ("suspend_job", "unit"),
    ("resume_job", "unit"),
})

_TYPED_RE = re.compile(r"^([A-Za-z]+)_(\d+)$")


def format_id(prefix: str, number: int) -> str:
    """One typed id: ``bldg_10``."""
    return f"{prefix}_{number}"


def _wrong_domain(prefix: str, value: str) -> str:
    """The self-correcting error for a typed id of the wrong
    domain: it names the expected prefix AND the id actually
    given, so the model can fix the reply next tick."""
    return f"Expected {prefix}_<id>, got {value}"


def _bare_int(prefix: str, value: int) -> str:
    """The self-correcting error for a bare int: no domain was
    given at all, so the fix names the typed form to use."""
    return (f"Expected {prefix}_<id>, got bare {value} — use "
            f"the typed id from the snapshot, e.g. "
            f"{prefix}_{value}")


def _malformed(prefix: str, value: Any) -> str:
    """The self-correcting error for a value that is no id at
    all (a non-numeric suffix, an empty string, a bool, a
    float, None)."""
    return (f"Expected {prefix}_<id>, got {value!r} — ids look "
            f"like {prefix}_12")


def parse_typed_id(value: Any, prefix: str, *,
                   allow_name: bool = False) -> tuple[Any, str | None]:
    """A model-supplied id, strictly: the typed form or nothing.

    Returns ``(parsed, None)`` or ``(None, why)``. ``parsed`` is
    the bare int, or — when ``allow_name`` and the value is a
    non-empty name string — the name itself. A bare int is
    rejected (it carries no domain); a typed id with the wrong
    prefix is rejected naming both the expected prefix and the
    id actually given; anything else is rejected as malformed.
    Never raises — untrusted model output fails closed.
    """
    if isinstance(value, bool) or value is None:
        return None, _malformed(prefix, value)
    if isinstance(value, int):
        return None, _bare_int(prefix, value)
    if isinstance(value, str):
        match = _TYPED_RE.match(value)
        if match is not None:
            given_prefix, digits = match.groups()
            if given_prefix == prefix:
                try:
                    return int(digits), None
                except ValueError:
                    # Absurdly long digit string: Python caps
                    # int() parsing, and it is no id either way.
                    return None, _malformed(prefix, value)
            return None, _wrong_domain(prefix, value)
        if allow_name and value.strip():
            return value, None
        return None, _malformed(prefix, value)
    return None, _malformed(prefix, value)


def coerce_id(value: Any, prefix: str, *,
              allow_name: bool = False) -> Any:
    """An id for the internal boundary (``act()``): a bare int
    passes through unchanged (internal callers pass ints), a
    typed string parses to its int, a name passes through when
    allowed. Anything else raises ValueError with the same
    self-correcting message the validator gives the model, so
    the HTTP route and the live loop cannot disagree about what
    an id means."""
    if isinstance(value, bool):
        raise ValueError(_malformed(prefix, value))
    if isinstance(value, int):
        return value
    parsed, why = parse_typed_id(value, prefix,
                                 allow_name=allow_name)
    if why is not None:
        raise ValueError(why)
    return parsed


def validate_kwargs(name: str, kwargs: dict[str, Any]
                    ) -> tuple[dict[str, Any] | None, str | None]:
    """Every id kwarg of one action, prefix-checked and
    normalised: returns ``(kwargs, None)`` with each typed id
    replaced by its bare int, or ``(None, why)`` naming the
    first bad id. An action with no id params passes through
    unchanged; a missing id param is not this function's
    business (the validator's missing-required check owns it).
    """
    params = ID_PARAMS.get(name)
    if not params:
        return kwargs, None
    out = dict(kwargs)
    for key, prefix in params.items():
        if key not in out:
            continue
        allow_name = (name, key) in NAME_OK_PARAMS
        if (name, key) in LIST_ID_PARAMS:
            value = out[key]
            if not isinstance(value, (list, tuple)):
                return None, (f"{key} must be a list of "
                              f"{prefix}_<id> values, got "
                              f"{value!r}")
            parsed_list: list[Any] = []
            for item in value:
                parsed, why = parse_typed_id(
                    item, prefix, allow_name=False)
                if why is not None:
                    return None, f"{key}: {why}"
                parsed_list.append(parsed)
            out[key] = parsed_list
            continue
        parsed, why = parse_typed_id(out[key], prefix,
                                     allow_name=allow_name)
        if why is not None:
            return None, f"{key}: {why}"
        out[key] = parsed
    return out, None


def coerce_kwargs(name: str, kwargs: dict[str, Any]
                  ) -> dict[str, Any]:
    """Every id kwarg of one action, coerced for ``act()``:
    ints pass through, typed strings become ints, names pass
    through where allowed. Raises ValueError (same message as
    the validator) on the first bad id."""
    params = ID_PARAMS.get(name)
    if not params:
        return dict(kwargs)
    out = dict(kwargs)
    for key, prefix in params.items():
        if key not in out:
            continue
        allow_name = (name, key) in NAME_OK_PARAMS
        if (name, key) in LIST_ID_PARAMS:
            value = out[key]
            if not isinstance(value, (list, tuple)):
                raise ValueError(
                    f"{key} must be a list of {prefix}_<id> "
                    f"values, got {value!r}")
            out[key] = [coerce_id(item, prefix)
                        for item in value]
            continue
        out[key] = coerce_id(out[key], prefix,
                             allow_name=allow_name)
    return out


def format_id_value(action: str, key: str, value: Any) -> str:
    """One kwarg value as the model should see it in rendered
    text (the Blocked section's generic branch): an int id
    renders typed, a typed string or a name renders as-is, a
    list of ids renders each typed, anything else renders
    plain. Never raises — a malformed value renders bare."""
    prefix = ID_PARAMS.get(action, {}).get(key)
    if prefix is None:
        return str(value)
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return format_id(prefix, value)
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(
            format_id(prefix, v)
            if isinstance(v, int) and not isinstance(v, bool)
            else str(v) for v in value) + "]"
    return str(value)

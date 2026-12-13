"""Battle play-by-play persistence (R2-30).

Zokunthob fell 2026-12-12 to a 28-undead siege and the
play-by-play had to be reconstructed by hand from journal
fragments: the spawn was a bus event, the tier was only in a
planner reason string, the shelter decisions were decision
rows, the deaths were Store rows, and the fall was a
``game_over`` daemon event. No single record replayed the
siege.

This module is the deterministic core of the fix. A
:class:`BattleTracker` observes each planner tick's threat
assessment (``military.assess_threat`` output: hostile ids,
races, positions, distances, tier, citizen count) and emits
play-by-play events ONLY on change:

- ``battle_spawn`` -- a hostile id not seen before (one per
  hostile, with race/pos/distance at first sight);
- ``battle_tier`` -- the overall threat tier changed
  (none/far/near/critical, the military tiers), carrying the
  previous tier, hostile count and nearest distance;
- ``battle_hostile_gone`` -- a hostile id left the map list.
  Honest label: the poll diff cannot tell died from left,
  captured, or caged, so it never claims a kill;
- ``battle_clear`` -- the last hostile left (count back to 0
  after being > 0): the siege is over, one line;
- ``battle_fort_fall`` -- citizens went from > 0 to 0 while
  hostiles were on the map. The ``game_over`` journal row
  (export_region dismissed) remains the authoritative fall
  record; this is the battle-side marker at the tick the
  last citizen died, which can precede the popup handling.

Citizen deaths and shelter decisions are NOT re-recorded
here: deaths already persist in the Store (with cause) and
shelter steps are journal decision rows (goal keys
``threat:shelter_*`` / ``threat:seal:*``). The replay query
(:func:`assemble_play_by_play`) merges those existing records
with the battle events into one chronological play-by-play,
so one happening still has exactly one record.

Determinism / rewind consistency:

- Every event carries a deterministic ``key``
  (``year:tick:kind:unit_id-or-tier``). The journal write
  dedupes on it, so re-observing the same tick (daemon
  restart, replayed collect) never double-records.
- The tracker seeds from persisted battle events
  (:meth:`BattleTracker.seed`): a restart mid-siege knows
  the hostiles already recorded and does not re-spawn them.
- A rewind (fort clock moves backward) reseeds the tracker
  from only the events at or before the rewound clock, and
  the replay query takes an ``until`` bound the same way:
  rows from the void future stay in the append-only journal
  (it is never rewound) but never appear in a replay of the
  current timeline. Season history records derived from
  battle events are voided by the existing LP-24 sweep.

Malformed input fails loudly (TypeError/ValueError), like
history.py: a corrupt assessment is a defect, not a quiet
"no battle".
"""

from __future__ import annotations

from typing import Any, Optional

#: Threat tiers, military.assess_threat's vocabulary.
TIERS = ("none", "far", "near", "critical")

#: Battle event kinds this module emits / persists.
BATTLE_KINDS = frozenset({
    "battle_spawn", "battle_tier", "battle_hostile_gone",
    "battle_clear", "battle_fort_fall",
})

#: Journal decision goal-key prefixes that are shelter steps
#: in the replay (siege-defense b6406cf + sealable shelter).
SHELTER_GOAL_PREFIXES = ("threat:shelter", "threat:seal:")


def _require_int(name: str, value: Any,
                 minimum: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(
            f"{name} must be an int, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _opt_int(name: str, value: Any) -> Optional[int]:
    if value is None:
        return None
    return _require_int(name, value, 0)


def _pos(value: Any) -> Optional[list[int]]:
    if value is None:
        return None
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(isinstance(v, bool) or not isinstance(v, int)
                   for v in value)):
        raise TypeError(f"pos must be [x, y, z] ints, got {value!r}")
    return [int(v) for v in value]


def event_key(year: int, tick: int, kind: str,
              unit_id: Optional[int] = None,
              tier: Optional[str] = None) -> str:
    """The deterministic dedupe key for one battle event."""
    ident = str(unit_id) if unit_id is not None else (tier or "")
    return f"{year}:{tick}:{kind}:{ident}"


def validate_battle_event(event: Any) -> dict[str, Any]:
    """Validate one battle event dict, return a clean copy.

    The same bar on write and on read-back: a journal row whose
    detail does not validate is skipped by the replay (named
    in its ``skipped`` count), never guessed at.
    """
    if not isinstance(event, dict):
        raise TypeError(
            f"battle event must be a dict, "
            f"got {type(event).__name__}")
    allowed = {"kind", "tick", "year", "key", "unit_id", "race",
               "pos", "distance", "tier", "prev_tier",
               "hostile_count", "nearest_distance", "citizens",
               "detail"}
    unknown = set(event) - allowed
    if unknown:
        raise ValueError(
            f"battle event has unknown keys: {sorted(unknown)}")
    kind = event.get("kind")
    if kind not in BATTLE_KINDS:
        raise ValueError(f"unknown battle kind: {kind!r}")
    tick = _require_int("tick", event.get("tick"), 0)
    year = _require_int("year", event.get("year"), 1)
    tier = event.get("tier")
    if tier not in TIERS:
        raise ValueError(f"unknown tier: {tier!r}")
    prev_tier = event.get("prev_tier")
    if prev_tier is not None and prev_tier not in TIERS:
        raise ValueError(f"unknown prev_tier: {prev_tier!r}")
    race = event.get("race")
    if race is not None and (not isinstance(race, str)
                             or not race.strip()):
        raise ValueError(f"race must be a non-empty str, got {race!r}")
    detail = event.get("detail")
    if detail is not None and not isinstance(detail, str):
        raise TypeError("detail must be a str")
    out: dict[str, Any] = {
        "kind": kind, "tick": tick, "year": year, "tier": tier,
        "hostile_count": _require_int(
            "hostile_count", event.get("hostile_count"), 0),
        "nearest_distance": _opt_int(
            "nearest_distance", event.get("nearest_distance")),
        "citizens": _opt_int("citizens", event.get("citizens")),
    }
    if prev_tier is not None:
        out["prev_tier"] = prev_tier
    unit_id = _opt_int("unit_id", event.get("unit_id"))
    if unit_id is not None:
        out["unit_id"] = unit_id
    if race is not None:
        out["race"] = race
    pos = _pos(event.get("pos"))
    if pos is not None:
        out["pos"] = pos
    distance = _opt_int("distance", event.get("distance"))
    if distance is not None:
        out["distance"] = distance
    if detail:
        out["detail"] = detail
    key = event.get("key")
    expected = event_key(year, tick, kind, unit_id,
                         tier if kind == "battle_tier" else None)
    if key is not None and key != expected:
        raise ValueError(
            f"battle event key {key!r} != deterministic {expected!r}")
    out["key"] = expected
    return out


class BattleTracker:
    """Change-only battle observer over threat assessments.

    Feed it ``military.assess_threat(state)`` plus the tick's
    ``(year, year_tick)``; it returns the battle events to
    persist (possibly empty). State is exactly what
    :meth:`seed` can rebuild from persisted events, so a
    restart or a rewind reseed loses nothing.
    """

    def __init__(self) -> None:
        self._known: dict[int, dict[str, Any]] = {}
        self._tier: str = "none"
        self._citizens: Optional[int] = None
        self._fallen: bool = False
        self._last_clock: Optional[tuple[int, int]] = None

    def seed(self, events: list[dict[str, Any]],
             until: Optional[tuple[int, int]] = None) -> None:
        """Rebuild tracker state from persisted battle events.

        Only events at or before ``until`` (year, tick) count --
        the rewind rule: void-future rows do not resurrect
        hostiles the rewound fort has not met. Invalid rows
        raise (the caller decides fail-safe); the journal read
        path filters them before seeding.
        """
        self.__init__()
        for raw in events:
            ev = validate_battle_event(raw)
            clock = (ev["year"], ev["tick"])
            if until is not None and clock > until:
                continue
            kind = ev["kind"]
            if kind == "battle_spawn":
                self._known[ev["unit_id"]] = {
                    "race": ev.get("race"), "pos": ev.get("pos")}
            elif kind == "battle_hostile_gone":
                self._known.pop(ev.get("unit_id"), None)
            elif kind == "battle_clear":
                self._known.clear()
            elif kind == "battle_fort_fall":
                self._fallen = True
            self._tier = ev["tier"]
            if ev.get("citizens") is not None:
                self._citizens = ev["citizens"]
            self._last_clock = clock

    def observe(self, year: int, tick: int,
                assessment: dict[str, Any]
                ) -> list[dict[str, Any]]:
        """Battle events for one tick's threat assessment."""
        _require_int("year", year, 1)
        _require_int("tick", tick, 0)
        if not isinstance(assessment, dict):
            raise TypeError(
                "assessment must be a dict, got "
                f"{type(assessment).__name__}")
        tier = assessment.get("tier")
        if tier not in TIERS:
            raise ValueError(f"unknown tier: {tier!r}")
        hostiles = assessment.get("hostiles")
        if not isinstance(hostiles, list):
            raise TypeError("assessment hostiles must be a list")
        citizens = _opt_int("citizen_count",
                            assessment.get("citizen_count"))
        nearest = _opt_int("nearest_distance",
                           assessment.get("nearest_distance"))
        current: dict[int, dict[str, Any]] = {}
        for h in hostiles:
            if not isinstance(h, dict):
                raise TypeError("hostile must be a dict")
            uid = _require_int("hostile id", h.get("id"), 0)
            race = h.get("race")
            if race is not None and not isinstance(race, str):
                raise TypeError("hostile race must be a str")
            current[uid] = {
                "race": race or None,
                "pos": _pos(h.get("pos")),
                "distance": _opt_int("hostile distance",
                                     h.get("distance")),
            }
        count = len(current)
        # assess_threat reads tier "none" when hostiles exist
        # but no citizen position gives a distance (the fort
        # has fallen). The play-by-play must not record that
        # as "none" mid-siege: with hostiles present and no
        # distance, the honest tier is the last known tier if
        # hostiles were already tracked, else "far" is a guess
        # -- record "critical" only when citizens are 0 (the
        # battle is decided), otherwise keep the prior tier.
        if count and tier == "none":
            tier = "critical" if citizens == 0 else (
                self._tier if self._tier != "none" else "far")
        base = {"tick": tick, "year": year, "tier": tier,
                "hostile_count": count,
                "nearest_distance": nearest, "citizens": citizens}
        events: list[dict[str, Any]] = []
        for uid in sorted(set(current) - set(self._known)):
            h = current[uid]
            ev = dict(base, kind="battle_spawn", unit_id=uid,
                      race=h["race"], pos=h["pos"],
                      distance=h["distance"])
            events.append(validate_battle_event(ev))
        for uid in sorted(set(self._known) - set(current)):
            known = self._known[uid]
            ev = dict(base, kind="battle_hostile_gone",
                      unit_id=uid, race=known.get("race"),
                      pos=known.get("pos"))
            events.append(validate_battle_event(ev))
        if tier != self._tier:
            events.append(validate_battle_event(dict(
                base, kind="battle_tier", prev_tier=self._tier)))
        if count == 0 and self._known:
            events.append(validate_battle_event(dict(
                base, kind="battle_clear")))
        if (citizens == 0 and self._citizens
                and (count or self._known) and not self._fallen):
            events.append(validate_battle_event(dict(
                base, kind="battle_fort_fall",
                detail="last citizen died with hostiles on the map")))
            self._fallen = True
        if citizens:
            # A living fort again (resurrection / new embark):
            # a later fall is a new event, not a duplicate.
            self._fallen = False
        self._known = {uid: {"race": h["race"], "pos": h["pos"]}
                       for uid, h in current.items()}
        self._tier = tier
        if citizens is not None:
            self._citizens = citizens
        self._last_clock = (year, tick)
        return events


def _clock(year: Any, tick: Any) -> Optional[tuple[int, int]]:
    if (isinstance(year, int) and not isinstance(year, bool)
            and isinstance(tick, int)
            and not isinstance(tick, bool)):
        return year, tick
    return None


def assemble_play_by_play(
        battle_events: list[dict[str, Any]],
        shelter_decisions: list[dict[str, Any]],
        deaths: list[dict[str, Any]],
        *,
        since: Optional[tuple[int, int]] = None,
        until: Optional[tuple[int, int]] = None,
        limit: Optional[int] = None) -> dict[str, Any]:
    """Merge the persisted records into one siege replay.

    Inputs are the journal's battle events (already validated),
    journal decision rows (only shelter goal keys are kept),
    and Store death rows (``unit_id``/``name``/``tick``/
    ``cause``; Store death ticks are ABSOLUTE ticks, reduced
    here to (year, year_tick) -- clock.year_of/year_tick_of).
    Everything is sorted on the absolute
    clock (year, tick); rows with no usable clock are counted
    in ``skipped``, never placed by guess. ``since``/``until``
    bound the replay (the rewind rule: ``until`` = the fort's
    current clock excludes void-future rows). ``limit`` keeps
    the last N entries. Deterministic: same inputs, same
    replay, ties broken by kind then unit id.
    """
    if limit is not None:
        _require_int("limit", limit, 1)
    entries: list[dict[str, Any]] = []
    skipped = 0

    def _in_window(clock: tuple[int, int]) -> bool:
        return ((since is None or clock >= since)
                and (until is None or clock <= until))

    for raw in battle_events:
        ev = validate_battle_event(raw)
        clock = (ev["year"], ev["tick"])
        if not _in_window(clock):
            continue
        entries.append(dict(ev, source="battle"))
    for d in shelter_decisions:
        if not isinstance(d, dict):
            skipped += 1
            continue
        goal = d.get("goal_key")
        if not isinstance(goal, str) or not goal.startswith(
                SHELTER_GOAL_PREFIXES):
            continue
        clock = _clock(d.get("year"), d.get("tick"))
        if clock is None:
            skipped += 1
            continue
        if not _in_window(clock):
            continue
        entries.append({
            "kind": "shelter_decision", "source": "journal",
            "year": clock[0], "tick": clock[1],
            "goal_key": goal, "action": d.get("action"),
            "decision": d.get("decision"),
            "reason": d.get("reason"), "ok": d.get("ok"),
        })
    for death in deaths:
        if not isinstance(death, dict):
            skipped += 1
            continue
        # Store death ticks are absolute (LP-14 form M): the
        # year is tick // TICKS_PER_YEAR, the year_tick the
        # remainder. A non-int/negative tick is skipped, never
        # guessed into a siege it may not belong to.
        dtick = death.get("tick")
        if isinstance(dtick, bool) or not isinstance(dtick, int) \
                or dtick < 0:
            skipped += 1
            continue
        clock = (dtick // 403200, dtick % 403200)
        if clock is None:
            skipped += 1
            continue
        if not _in_window(clock):
            continue
        entries.append({
            "kind": "death", "source": "store",
            "year": clock[0], "tick": clock[1],
            "unit_id": death.get("unit_id"),
            "dwarf": death.get("name"),
            "cause": death.get("cause"),
        })
    entries.sort(key=lambda e: (
        e["year"], e["tick"], e["kind"],
        e.get("unit_id") if isinstance(e.get("unit_id"), int)
        else -1,
        str(e.get("goal_key") or "")))
    if limit is not None:
        entries = entries[-limit:]
    return {"entries": entries, "count": len(entries),
            "skipped": skipped}

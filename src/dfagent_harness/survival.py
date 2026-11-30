"""LP-13 fort survival: trend-aware rules, distress-log gating, and
survival attention signals. Pure functions only — no harness imports,
no RPC, no live game (same pattern as hospital.py on its track).

Why this module exists (live fort Erushtathtat, 127-12-23, verified
by the coordinator 2026-11-29 ~14:12-14:30 UTC — do not re-probe):

* Food 26u falling 2.3/day = 11.2 days left, drink 30u falling
  0.3/day = 92 days left. Food is the binding constraint, yet the
  planner fires nothing: its rules read LEVELS only (planner.py
  DRINK_WARN 20 / FOOD_WARN 15, drink/food warn = max(base,
  citizens)), and 26 > 15. The trend data already exists — the
  Store computes burn_rate/days_remaining over a 7-day window
  (store.py) and the assembler's Stocks section already prints
  "food is falling 2.3/day, 11.2 days left" — but decide()'s state
  carries no trend fields (_summary has levels only) and
  build_attention() receives no store/trends. This module is the
  pure decision half; docs/integrations/INTEGRATION.md names the plumbing
  (daemon -> trends dict -> decide()/Planner.tick() and
  assembler -> build_attention()).
* The planner's last ~12 ticks are ALL ``log`` distress decisions
  (journal.db decisions, ticks 354106-396113), zero production.
  The distress rule (planner.py:771-781) emits a priority-1 ``log``
  decision, always ok=1, every tick, with no backoff — and at the
  live levels decide() returns NOTHING else actionable (drink 30 >
  warn 20; food 26 > warn 15; labor needs critical <= 5; kitchen
  needs stone >= 1, stone is 0; beds 8 >= citizens 7; farms at
  target; the dig site is exhausted so daemon._derive_dig_site
  returns None). Note the subtlety: a ``log`` decision does NOT
  consume one of the 2 actions/tick (Planner.execute logs it and
  continues without incrementing ``executed``) — the tick is not
  crowded out of a slot, it is empty of anything else to do. The
  fix is therefore two-part: rate-limit the log (this module) AND
  give decide() trend-driven production decisions (this module),
  so the tick has work again.
* Attention says "nothing needs acting on" while food has 11 days
  left, 3 citizens are past a distress line, and a ghost haunts the
  fort: build_attention() fires low-stock items only at level
  thresholds (food <= 15) and has no distress or ghost item at all.

Decision dicts returned here are plain dicts (priority, domain,
decision, reason, action, kwargs, goal_key) so the coordinator can
lift them verbatim into decide()'s Decision() calls without this
module importing planner (which would be circular).

Token budget: every new attention item is one short line (~25-35
tokens). At most 3 new items fire on one tick (one trend item per
stock, one distress line, one ghost line), ~120 tokens worst case,
and trend items fire only while days-left <= 20. The snapshot
stays an index: counts, exceptions, diffs only, never a dump.
"""

from __future__ import annotations

import math
from typing import Any, Optional

__all__ = [
    "TICKS_PER_DAY",
    "FOOD_DAYS_WARN",
    "FOOD_DAYS_CRITICAL",
    "DRINK_DAYS_WARN",
    "DRINK_DAYS_CRITICAL",
    "TREND_METRICS",
    "parse_trends",
    "days_left",
    "trend_tier",
    "distress_signature",
    "should_log_distress",
    "trend_survival_actions",
    "survival_attention_items",
    "wounded_citizens",
    "hospital_next_step",
]

#: One in-game day in ticks. Same value as store.TICKS_PER_DAY;
#: duplicated (not imported) so this module stays dependency-free.
TICKS_PER_DAY = 1200

#: Days-left thresholds. 20 days is the lead time a starving fort
#: needs: gather (immediate) + cook (needs a kitchen: stone, then
#: build, then a cook job) + farm (a 3x3 plot yields ~8 plants per
#: ~25-day cycle) cannot all happen inside a week. 7 days is
#: "act now or a citizen starves": the live fort at 11.2 days is
#: already inside the warn band and 4 days from critical.
FOOD_DAYS_WARN = 20.0
FOOD_DAYS_CRITICAL = 7.0
DRINK_DAYS_WARN = 20.0
DRINK_DAYS_CRITICAL = 7.0

#: Metrics the trend plumbing carries. Anything else is dropped by
#: parse_trends (fail closed: an unknown metric never drives a rule).
TREND_METRICS = ("drink", "food", "wood", "stone")

#: Distress names shown per attention item before collapsing.
_MAX_DISTRESS_NAMES = 3


def _is_number(value: Any) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value))


def parse_trends(raw: Any) -> dict[str, dict[str, Optional[float]]]:
    """Validate an untrusted trends dict into sanitised trend data.

    Input shape (what the daemon will build from the Store — see
    docs/integrations/INTEGRATION.md)::

        {"drink": {"level": 30, "burn_rate": 0.3, "days_left": 92.0},
         "food":  {"level": 26, "burn_rate": 2.3, "days_left": 11.2}}

    ``days_left`` may be None (stock not falling / no slope). Every
    other field must be a finite non-negative number; bools are not
    numbers here. A malformed metric is dropped, never raised over:
    a bad trend read must degrade to "no trend rule fires" (the
    level rules still run), never to a crash or a bogus decision.
    A non-dict input returns {}.
    """
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Optional[float]]] = {}
    for metric in TREND_METRICS:
        entry = raw.get(metric)
        if not isinstance(entry, dict):
            continue
        level = entry.get("level")
        burn = entry.get("burn_rate")
        days = entry.get("days_left")
        if not _is_number(level) or level < 0:
            continue
        if not _is_number(burn) or burn < 0:
            continue
        if days is not None and (not _is_number(days) or days < 0):
            continue
        out[metric] = {"level": float(level),
                       "burn_rate": float(burn),
                       "days_left": (None if days is None
                                     else float(days))}
    return out


def days_left(level: Any, burn_rate: Any) -> Optional[float]:
    """Stock / burn rate, in in-game days. None when the stock is
    not falling (burn <= 0), when either input is not a finite
    non-negative number, or when the level is 0 and there is no
    burn to divide by. 0.0 only when the stock genuinely is 0 and
    still burning. Mirrors store.days_remaining's contract without
    importing the Store."""
    if not _is_number(level) or not _is_number(burn_rate):
        return None
    if level < 0 or burn_rate < 0:
        return None
    if burn_rate == 0:
        return None
    if level == 0:
        return 0.0
    return float(level) / float(burn_rate)


def trend_tier(days: Optional[float], warn: float,
               critical: float) -> str:
    """Urgency tier for a days-left value: "critical" (<= critical),
    "warn" (<= warn), "ok" (above warn), "unknown" (no data)."""
    if days is None:
        return "unknown"
    if days <= critical:
        return "critical"
    if days <= warn:
        return "warn"
    return "ok"


def distress_signature(distressed: Any) -> tuple:
    """A hashable signature of the distressed set: sorted
    (unit id, kinds tuple) pairs. Malformed entries (not a dict,
    non-int id, non-list kinds) are skipped, never raised over —
    the signature only has to detect CHANGE, and a malformed entry
    is not a citizen. Two ticks with the same signature mean the
    same dwarves are distressed in the same ways: nothing new to
    log."""
    if not isinstance(distressed, list):
        return ()
    out = []
    for d in distressed:
        if not isinstance(d, dict):
            continue
        uid = d.get("id")
        if not isinstance(uid, int) or isinstance(uid, bool):
            continue
        kinds = d.get("kinds")
        if not isinstance(kinds, list):
            continue
        clean = tuple(sorted(str(k) for k in kinds
                             if isinstance(k, str)))
        out.append((uid, clean))
    return tuple(sorted(out))


def should_log_distress(distressed: Any,
                        last_signature: Optional[tuple],
                        last_tick: Optional[int],
                        tick: Optional[int],
                        min_interval_ticks: int = TICKS_PER_DAY
                        ) -> bool:
    """The distress-log gate (fix for root cause A).

    Fire only when there IS distress AND (the distressed set
    changed since the last log OR at least one in-game day —
    1200 ticks — has passed since it). The Planner holds
    ``last_signature`` / ``last_tick`` (stateful part, stays in
    Planner); this function is the pure gate. ``last_signature``
    None means "never logged": fire once, then the gate holds.
    A non-int tick degrades to "fire on change only" (the
    interval check cannot run without a clock).
    """
    if not isinstance(distressed, list) or not distressed:
        return False
    sig = distress_signature(distressed)
    if not sig:
        return False
    if sig != last_signature:
        return True
    if (isinstance(tick, int) and not isinstance(tick, bool)
            and isinstance(last_tick, int)
            and not isinstance(last_tick, bool)):
        return tick - last_tick >= min_interval_ticks
    return False


def _as_summary(summary: Any) -> dict[str, Any]:
    """Defensive read of the planner summary shape (planner
    _summary): levels as ints, presence flags as bools. Missing or
    malformed fields degrade to 0/False — the trend rules then
    abstain rather than fire on garbage. Bools are never ints."""
    if not isinstance(summary, dict):
        return {}
    def _num(key: str) -> int:
        v = summary.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) \
            else 0
    return {
        "drink": _num("drink"),
        "food": _num("food"),
        "stone": _num("stone"),
        "barrels": _num("barrels"),
        "citizens": _num("citizens"),
        "has_stocks": bool(summary.get("has_stocks")),
        "has_buildings": bool(summary.get("has_buildings")),
        "has_jobs": bool(summary.get("has_jobs")),
    }


def _as_context(context: Any) -> dict[str, Any]:
    """Defensive read of the trend-rule context (what decide()
    already knows from its own state — see docs/integrations/INTEGRATION.md):

    kitchen: a Kitchen workshop exists; stills: number of Still
    workshops; brewable: brewable plant units in stock;
    gather: a shrub-probed gather box is available this tick;
    workshop_sites: number of verified free workshop sites.
    """
    if not isinstance(context, dict):
        return {"kitchen": False, "stills": 0, "brewable": 0,
                "barrels": 0, "gather": False, "workshop_sites": 0}
    def _num(key: str) -> int:
        v = context.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) \
            else 0
    return {
        "kitchen": bool(context.get("kitchen")),
        "stills": _num("stills"),
        "brewable": _num("brewable"),
        "barrels": _num("barrels"),
        "gather": bool(context.get("gather")),
        "workshop_sites": _num("workshop_sites"),
    }


def trend_survival_actions(summary: Any, trends: Any,
                           context: Any) -> list[dict[str, Any]]:
    """Trend-driven survival decisions, highest priority first.

    Fires on DAYS LEFT, not levels — the live fort (food 26u,
    11.2 days left) fires a gather here while every level rule
    stays silent. When the trend for a stock is missing
    (``days_left`` None: not falling, or fewer than two samples
    in the Store's 7-day window), that stock's trend rule ABSTAINS:
    unknown is never read as safe OR as critical, and the existing
    level rules still run. At most one decision per stock per tick
    (the first applicable branch wins), so a single bad read cannot
    fire a cascade — the planner's one-corrective-per-domain rule.

    Priority order mirrors decide(): critical (P1) before warn
    (P2/P3). The kitchen-build and stone-dig decisions are NOT
    here: the kitchen build already exists in decide() §4 (gated
    on stone >= 1) and the deep-stone dig is stone_dig.py — this
    module only adds the decisions the level rules cannot see.
    """
    s = _as_summary(summary)
    if not s or not s["has_stocks"]:
        return []
    ctx = _as_context(context)
    trends = parse_trends(trends)
    out: list[dict[str, Any]] = []

    food_days = (trends.get("food") or {}).get("days_left")
    food_tier = trend_tier(food_days, FOOD_DAYS_WARN,
                           FOOD_DAYS_CRITICAL)
    if food_tier == "critical":
        if ctx["kitchen"]:
            out.append({
                "priority": 1, "domain": "needs",
                "decision": "cook a meal (food trend critical)",
                "reason": (f"food {s['food']}u, {food_days:.1f} days "
                           f"left (critical <= {FOOD_DAYS_CRITICAL:g}) "
                           f"— cook now, levels alone would wait "
                           f"until {s['food']}u hits the warn line"),
                "action": "queue_job",
                "kwargs": {"job": "cook", "count": 2},
                "goal_key": "food:cook:trend"})
        elif ctx["gather"]:
            out.append({
                "priority": 1, "domain": "needs",
                "decision": "gather plants for food (trend critical)",
                "reason": (f"food {s['food']}u, {food_days:.1f} days "
                           f"left (critical <= "
                           f"{FOOD_DAYS_CRITICAL:g}) and no kitchen "
                           f"— gather surface shrubs for raw food now"),
                "action": "designate_gather",
                "kwargs": {"gather": True},
                "goal_key": "food:gather:trend"})
    elif food_tier == "warn":
        if ctx["kitchen"]:
            out.append({
                "priority": 2, "domain": "needs",
                "decision": "cook a meal (food trend low)",
                "reason": (f"food {s['food']}u, {food_days:.1f} days "
                           f"left (warn <= {FOOD_DAYS_WARN:g}) — "
                           f"top up before it goes critical"),
                "action": "queue_job",
                "kwargs": {"job": "cook", "count": 2},
                "goal_key": "food:cook:trend"})
        elif ctx["gather"]:
            out.append({
                "priority": 2, "domain": "needs",
                "decision": "gather plants for food (trend low)",
                "reason": (f"food {s['food']}u, {food_days:.1f} days "
                           f"left (warn <= {FOOD_DAYS_WARN:g}) — "
                           f"gather now while there is still time"),
                "action": "designate_gather",
                "kwargs": {"gather": True},
                "goal_key": "food:gather:trend"})

    drink_days = (trends.get("drink") or {}).get("days_left")
    drink_tier = trend_tier(drink_days, DRINK_DAYS_WARN,
                            DRINK_DAYS_CRITICAL)
    if drink_tier == "critical":
        if ctx["stills"] > 0 and ctx["brewable"] > 0 \
                and ctx["barrels"] > 0:
            out.append({
                "priority": 1, "domain": "needs",
                "decision": "brew drink now (trend critical)",
                "reason": (f"drink {s['drink']}u, "
                           f"{drink_days:.1f} days left (critical <= "
                           f"{DRINK_DAYS_CRITICAL:g}) with "
                           f"{ctx['brewable']} brewable plants and "
                           f"{ctx['barrels']} empty barrels"),
                "action": "queue_job",
                "kwargs": {"job": "brew", "count": 5},
                "goal_key": "drink:brew:trend"})
        elif ctx["gather"]:
            out.append({
                "priority": 1, "domain": "needs",
                "decision": "gather plants for brewing (trend "
                            "critical)",
                "reason": (f"drink {s['drink']}u, "
                           f"{drink_days:.1f} days left (critical <= "
                           f"{DRINK_DAYS_CRITICAL:g}) and no brewable "
                           f"plants in stock — gather surface shrubs"),
                "action": "designate_gather",
                "kwargs": {"gather": True},
                "goal_key": "drink:gather:trend"})
    elif drink_tier == "warn":
        if ctx["stills"] > 0 and ctx["brewable"] > 0 \
                and ctx["barrels"] > 0:
            out.append({
                "priority": 3, "domain": "needs",
                "decision": "brew drink (trend low)",
                "reason": (f"drink {s['drink']}u, "
                           f"{drink_days:.1f} days left (warn <= "
                           f"{DRINK_DAYS_WARN:g}) — top up"),
                "action": "queue_job",
                "kwargs": {"job": "brew", "count": 3},
                "goal_key": "drink:brew:trend"})
    return out


def survival_attention_items(summary: Any, trends: Any,
                             distressed: Any,
                             ghosts: Any) -> list[dict[str, Any]]:
    """Attention items for the three things the live snapshot
    misses (root cause E). Shape matches attention.build_attention
    items: {priority, kind, text, unit_id, pos, at_baseline, tick,
    briefing}. Briefings reuse the existing low_drink/low_food
    kinds (briefings.py); distress and ghost have no briefing kind
    yet — docs/integrations/INTEGRATION.md names the two BRIEFINGS entries to add,
    and until then their briefing is None and the item stands on
    its text (same degradation as attention._briefing_for).

    Fires at most one item per stock (days-left <= warn), one
    distress item (names capped at 3, "+ N more"), one ghost item.
    Nothing fires on unknown trends: no data, no item. ``summary``
    is accepted for call-site symmetry; the levels in the text
    come from ``trends`` (the Store's current values), not from it.
    """
    trends = parse_trends(trends)
    items: list[dict[str, Any]] = []
    # VG-14 (LP-23): "1 living citizen" is a P0 attention item.
    # The citizen count is living-only since the VG-14 collect,
    # so this fires on the true last dwarf, never on a ghost
    # count — the LP-23 fort read "21 citizens" while only
    # Logem lived. It goes FIRST so it survives the snapshot's
    # 8-item attention cap even when twenty ghosts each carry
    # their own item below. A malformed summary reads as no
    # item, never a raise.
    try:
        _citizens = None
        if isinstance(summary, dict):
            _citizens = summary.get("citizens")
        _citizen_list = (summary.get("citizen_list")
                         if isinstance(summary, dict) else None)
        if isinstance(_citizens, int) and not isinstance(_citizens, bool) \
                and _citizens == 1:
            _sole = None
            if isinstance(_citizen_list, list):
                _dicts = [c for c in _citizen_list
                          if isinstance(c, dict)]
                if len(_dicts) == 1:
                    _sole = _dicts[0]
            _name = None
            _insane = False
            if _sole is not None:
                _name = _sole.get("name") \
                    if isinstance(_sole.get("name"), str) else None
                from .planner import _is_mood_insane as _mood_insane
                _insane = _mood_insane(_sole)
            _ghosts_n = len(ghosts) if isinstance(ghosts, list) else 0
            _who = f": {_name}" if _name else ""
            _state_txt = (" — insane, will not eat or drink"
                          if _insane else "")
            items.append({
                "priority": 1, "kind": "last_living_citizen",
                "text": (f"Only 1 living citizen left{_who}"
                         f"{_state_txt}. {_ghosts_n} ghost(s) "
                         f"haunt the fort. The fort falls when "
                         f"the last dwarf dies — the only levers "
                         f"are memorial slabs for the ghosts, or "
                         f"new migrants."),
                "unit_id": (_sole.get("id") if _sole is not None
                            else None),
                "pos": (_sole.get("pos") if _sole is not None
                        else None),
                "at_baseline": False,
                "tick": None, "briefing_kind": "last_living_citizen"})
    except Exception:  # noqa: BLE001 - no item, never a dead section
        pass
    for metric, label, warn, crit, brief in (
            ("drink", "Drink", DRINK_DAYS_WARN,
             DRINK_DAYS_CRITICAL, "low_drink"),
            ("food", "Food", FOOD_DAYS_WARN,
             FOOD_DAYS_CRITICAL, "low_food")):
        days = (trends.get(metric) or {}).get("days_left")
        if days is None:
            continue
        level = (trends.get(metric) or {}).get("level")
        if days <= crit:
            items.append({
                "priority": 1, "kind": f"trend_{metric}",
                "text": (f"{label} is CRITICAL on trend: "
                         f"{level:.0f} units left, {days:.1f} days "
                         f"at the current burn rate. The fort runs "
                         f"out in days even though the level is "
                         f"above the warn line."),
                "unit_id": None, "pos": None, "at_baseline": False,
                "tick": None, "briefing_kind": brief})
        elif days <= warn:
            items.append({
                "priority": 2, "kind": f"trend_{metric}",
                "text": (f"{label} is falling: {level:.0f} units "
                         f"left, {days:.1f} days at the current "
                         f"burn rate."),
                "unit_id": None, "pos": None, "at_baseline": False,
                "tick": None, "briefing_kind": brief})
    sig = distress_signature(distressed)
    if sig:
        names = []
        if isinstance(distressed, list):
            for d in distressed:
                if isinstance(d, dict) and d.get("name"):
                    kinds = d.get("kinds") or []
                    kind_txt = "/".join(str(k) for k in kinds) \
                        if isinstance(kinds, list) else ""
                    names.append(f"{d['name']} ({kind_txt})"
                                 if kind_txt else str(d["name"]))
        shown = ", ".join(names[:_MAX_DISTRESS_NAMES])
        extra = len(names) - _MAX_DISTRESS_NAMES
        if extra > 0:
            shown += f", and {extra} more"
        items.append({
            "priority": 2, "kind": "distress",
            "text": (f"{len(sig)} citizen(s) past a distress line: "
                     f"{shown} — check drink/food stocks first "
                     f"(the usual cause)."),
            "unit_id": None, "pos": None, "at_baseline": False,
            "tick": None, "briefing_kind": None})
    if isinstance(ghosts, list):
        for g in ghosts:
            if not isinstance(g, dict):
                continue
            name = g.get("name") or "a ghost"
            pos = g.get("pos")
            items.append({
                "priority": 1, "kind": "ghost",
                "text": (f"GHOST: {name} is haunting the fort. "
                         f"Engrave and place a memorial slab for "
                         f"them at the mason's workshop to lay them "
                         f"to rest."),
                "unit_id": g.get("id"), "pos": pos,
                "at_baseline": False, "tick": None,
                "briefing_kind": None})
    return items


def wounded_citizens(citizen_list: Any) -> list[dict[str, Any]]:
    """Citizens with wounds, validated (mirrors planner._wounded
    so the hospital hookup reads the same shape). Malformed
    entries are skipped; a missing wound_count reads as 0."""
    if not isinstance(citizen_list, list):
        return []
    out = []
    for c in citizen_list:
        if not isinstance(c, dict):
            continue
        wounds = c.get("wound_count")
        if isinstance(wounds, int) and not isinstance(wounds, bool) \
                and wounds > 0:
            out.append(c)
    return out


def hospital_next_step(wounded: Any,
                       hospital: Any) -> Optional[dict[str, Any]]:
    """The wounded-dwarf need mapped onto R2-11 (root cause F —
    design only, R2-11 is UNMERGED: do not implement the hospital
    here, do not import hospital.py, which is not on this branch).

    ``hospital`` is the shape hospital.hospital_summary(state)
    returns on the R2-11 branch: {"triage": {"needs_hospital":
    bool, ...}, "hospital": {"hospital_present": bool, ...},
    "staffing": {"gaps": [...]}, "supplies": {"short": bool}}.
    Returns the single next planner step as a plain decision dict,
    or None when there is nothing wounded or the summary is absent
    / malformed (unknown is never read as "no hospital needed").
    Order: hospital zone first (no zone, no treatment), then
    staffing gaps (no diagnostician, no treatment), then supplies.
    A surgery proposal is NEVER auto-queued here: R2-11 marks it
    requires_model_decision, so it surfaces to the model instead.
    """
    patients = wounded_citizens(wounded)
    if not patients:
        return None
    if not isinstance(hospital, dict):
        return None
    triage = hospital.get("triage")
    hosp = hospital.get("hospital")
    if not isinstance(triage, dict) or not isinstance(hosp, dict):
        return None
    if triage.get("needs_hospital") is True \
            and hosp.get("hospital_present") is not True:
        return {
            "priority": 2, "domain": "needs",
            "decision": "plan a hospital zone (wounded dwarves, "
                        "no hospital)",
            "reason": (f"{len(patients)} wounded citizen(s) and no "
                       f"hospital zone exists (R2-11 triage: "
                       f"needs_hospital) — zone first, then "
                       f"staffing, then supplies"),
            "action": "create_zone",
            "kwargs": {"zone_type": "hospital"},
            "goal_key": "needs:hospital:zone"}
    staffing = hospital.get("staffing")
    if isinstance(staffing, dict):
        gaps = staffing.get("gaps")
        if isinstance(gaps, list) and gaps:
            gap = gaps[0]
            # gaps are ROLE names ("diagnostician"); the labor is
            # roles[role]["labor"] ("DIAGNOSE"). The recommendation
            # names the best dwarf by NAME, not unit id — the
            # coordinator resolves name -> unit id from the
            # citizen list at wiring time before executing the
            # labor_toggle (this step carries the labor + the
            # recommendation text; it is not executable as-is).
            roles = staffing.get("roles")
            labor = None
            if isinstance(roles, dict):
                role = roles.get(gap)
                if isinstance(role, dict):
                    labor = role.get("labor")
            recs = staffing.get("recommendations")
            rec = None
            if isinstance(recs, list):
                for r in recs:
                    if isinstance(r, str) and str(gap) in r:
                        rec = r
                        break
            if isinstance(labor, str) and labor:
                return {
                    "priority": 2, "domain": "needs",
                    "decision": f"staff the hospital ({gap}: "
                                f"enable {labor})",
                    "reason": (f"{len(patients)} wounded "
                               f"citizen(s); hospital staffing gap: "
                               f"{gap} — enable {labor} (R2-11 "
                               f"staffing)"
                               + (f"; {rec}" if rec else "")),
                    "action": "labor_toggle",
                    "kwargs": {"labor": labor},
                    "goal_key": "needs:hospital:staffing"}
    supplies = hospital.get("supplies")
    if isinstance(supplies, dict) and supplies.get("short") is True:
        return {
            "priority": 3, "domain": "needs",
            "decision": "make hospital supplies (shortfall)",
            "reason": (f"{len(patients)} wounded citizen(s); "
                       f"hospital supplies short (R2-11 "
                       f"supply_status) — produce the missing "
                       f"supplies, never silently zero the "
                       f"shortfall"),
            "action": "log",
            "kwargs": {"message": "hospital supplies short"},
            "goal_key": "needs:hospital:supplies"}
    return None


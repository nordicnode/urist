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

from .moods import is_insane as _is_mood_insane

__all__ = [
    "TICKS_PER_DAY",
    "FOOD_DAYS_WARN",
    "FOOD_DAYS_CRITICAL",
    "DRINK_DAYS_WARN",
    "DRINK_DAYS_CRITICAL",
    "HUNGER_EAT_SUSPEND",
    "HUNGER_EAT_RESUME",
    "EAT_THRESHOLD",
    "THIRST_DRINK_SUSPEND",
    "THIRST_DRINK_RESUME",
    "DRINK_THRESHOLD",
    "EAT_SUSPENDABLE_JOBS",
    "EAT_NEVER_SUSPEND_JOBS",
    "NEED_JOB_TYPES",
    "TREND_METRICS",
    "SURVIVAL_IGNORE_TICKS",
    "DYING_THIRST",
    "DYING_HUNGER",
    "DISTRESS_THIRST",
    "DISTRESS_HUNGER",
    "ESCALATION_CANDIDATE_GOAL_KEYS",
    "ESCALATION_CANDIDATE_PREFIXES",
    "parse_trends",
    "days_left",
    "trend_tier",
    "distress_signature",
    "distress_drink_clause",
    "should_log_distress",
    "trend_survival_actions",
    "eat_boundary_actions",
    "drink_boundary_actions",
    "rebuild_eat_suspended",
    "rebuild_drink_suspended",
    "construction_boundary_actions",
    "pending_workshop_constructions",
    "survival_attention_items",
    "wounded_citizens",
    "hospital_next_step",
    "dying_citizens",
    "stuck_hungry_citizens",
    "rule_survival_family",
    "family_addressed",
    "model_survival_families",
    "is_escalation_candidate",
    "survival_immediate",
    "survival_block_text",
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

#: Hunger (counters2.hunger_timer) at which a dwarf's long job is
#: suspended so he can eat (VG-23), and the hunger below which the
#: suspended job is resumed after the meal. Live numbers (VG-18
#: characterization, 2026-11-30 — do not re-probe):
#:
#: * The game fires Eat at hunger ~39.7k: run B ate at 39726,
#:   the VG-18 watch ate at ~40069 (hunger 41074 -> 1019 after
#:   the meal). EAT_THRESHOLD below is the lower of the two, the
#:   conservative reference — a rule input is never taken from
#:   it: the harness must not change when the game decides a
#:   dwarf is hungry.
#: * Hunger rises ~1/tick, so the margin is in ticks.
#: * A PickupEquipment job takes ~5000 ticks (job 5754, a long
#:   walk to scattered gear), and the chain (5754 -> 5756 ->
#:   CleanSelf -> Sleep -> Eat) held Logem mid-job from hunger
#:   40264 past 43265 to berserk at 50885 — Eat never preempts
#:   mid-job, it fires only at a boundary while idle.
#: * The daemon plans every 30 s wall (planner_interval), ~210
#:   game ticks at ~7 FPS, so the observation gap is ~210 ticks;
#:   a failed suspend backs off 180 s wall, ~1260 ticks, before
#:   its retry.
#:
#: HUNGER_EAT_SUSPEND = 30000 leaves 9726 ticks of margin to the
#: eat boundary: a full ~5000-tick PickupEquipment job remainder
#: plus a ~1000-tick walk to food plus planner latency plus one
#: backoff retry (~1260), with ~2400 ticks to spare. Even with
#: the mechanism wholly failing, a dwarf at 30000 finishing a
#: full 5000-tick job reaches a boundary at ~35000 — still below
#: the eat threshold — and a job would need to run 20000 ticks
#: past 30000 to reach the 50000 starving line (no observed job
#: is that long; berserk was observed at 50885). The walk to
#: food after Eat fires still lands hunger at ~41000, ~9000
#: below starving.
#:
#: The idle cost is bounded by the job scope below: the rule
#: fires only while the dwarf is mid-suspendable-job (rare
#: episodes — embark, migrants, re-equip, a long gather or haul),
#: not for every job, so the ~8-day idle (30000 -> 39726)
#: happens only in the exact configuration that killed Logem in
#: run A. The margin still holds for the longest observed
#: suspendable job (a GatherPlants job ran ~14000 ticks, VG-29):
#: observed at hunger 30000 it is suspended at 30000, and even
#: wholly failing, a 14000-tick job from 30000 reaches a boundary
#: at ~44000 — past the eat threshold but still ~6000 below the
#: 50000 starving line, and the suspend is what keeps it from
#: getting there.
#:
#: HUNGER_EAT_RESUME = 10000: after eating hunger is ~1019, so
#: the resume fires on the next planner tick after the meal. The
#: 20000-tick dead band (30000 suspend / 10000 resume) means no
#: flapping — a resumed dwarf needs 20000 more ticks of hunger
#: to re-trigger, by which time the job is done or he has eaten
#: again.
HUNGER_EAT_SUSPEND = 30_000
HUNGER_EAT_RESUME = 10_000
EAT_THRESHOLD = 39_726

#: Thirst (counters2.thirst_timer) drink-boundary lines
#: (hunger-preemption track, live scratch 2026-12-12). Drink is
#: boundary-assigned like Eat, it does not preempt mid-job:
#: Mestthos staged at thirst 26000 on GatherPlants #101 worked
#: the job to completion (thirst 26001 -> 26935) and only then
#: took Drink2 at the boundary, drank to thirst 162, and
#: resumed gathering. The boundary choice does favour Drink
#: over the next gather (unlike Eat, where the chain took new
#: gathers past the eat threshold), so the thirst trap needs a
#: single very long job, not a chain — but a ~14000-tick
#: GatherPlants job claimed at thirst ~20000 (the idle drink
#: line: clean-base citizens sat on Drink2 at thirst
#: 19978-20436) ends near 34000, and a PickupEquipment chain
#: with no idle boundary is the VG-18 shape exactly. The
#: suspend line is the 30000 distress line: past it the dwarf
#: is named thirsty, Drink fires at once once he is idle
#: (threshold ~20000 already crossed, so no long idle wait
#: like the eat rule's 30000 -> 39726), and the margin to the
#: one observed thirst death (Fikod, 65190) is ~35000 ticks.
#: Resume below 5000: after drinking thirst is ~162, so the
#: resume fires on the next planner tick, and the 25000-tick
#: dead band prevents flapping.
THIRST_DRINK_SUSPEND = 30_000
THIRST_DRINK_RESUME = 5_000
DRINK_THRESHOLD = 20_000

#: Job types the eat-boundary rule may suspend (VG-29 widening of
#: the VG-23 PickupEquipment-only scope). Every member is a
#: NON-SURVIVAL long job: a pure walk-and-carry (or walk-and-work)
#: job with no workshop state and nothing that must finish for
#: another dwarf to live, so suspending it drops the dwarf to idle
#: and the job resumes cleanly afterwards — the same shape as the
#: VG-23 PickupEquipment suspend (a suspended-while-carrying
#: dwarf is the game's normal UI-suspend handling).
#:
#: * PickupEquipment — proven live (VG-18): ~5000 ticks per job,
#:   chained, held Logem from hunger 40264 to berserk at 50885.
#: * GatherPlants — proven live (VG-29): job #5777 lasted ~14000
#:   ticks; Logem was on GatherPlants #5816 at hunger 32091 and
#:   #5783 at 39139, both past the suspend line with no rule to
#:   fire. A gather is a long walk to a distant shrub and back,
#:   same shape as a far-gear PickupEquipment walk.
#: * StoreItemInStockpile — pure
#:   walk-carry-drop jobs, no workshop state, trivially resumable;
#:   a far haul (distant stone, scattered stockpiles) is a long
#:   walk that can span the eat threshold exactly like a
#:   PickupEquipment walk.
#:
#: OUT by the conservative rule (no live evidence the type holds a
#: dwarf past the threshold, or suspend-safety genuinely
#: ambiguous — do not suspend, record why):
#: * FellTree / Dig / PlantSeeds / HarvestPlants /
#:   ConstructBuilding / Fish / Hunt / workshop jobs
#:   (CustomReaction, PrepareMeal, ...) — one tile, one tree, one
#:   workshop stint each; short enough to reach a boundary on
#:   their own, with no observed case past 30000. If live evidence
#:   ever shows one holding a dwarf past the threshold, add it
#:   here with the numbers cited — never on a hunch.
#: * GiveWater / RecoverWounded (see EAT_NEVER_SUSPEND_JOBS
#:   below) — survival-adjacent: tending a wounded dwarf. The
#:   dwarf being fed or recovered may die while the job is
#:   suspended, so these are never suspendable however hungry the
#:   carrier is.
# Live df.job_type names only (tests/test_job_type_names.py):
# there are no Haul* job types in 0.47.05 — hauling reads as
# StoreItemInStockpile (and kin), so the Haul* names formerly
# listed here never matched a held job.
EAT_SUSPENDABLE_JOBS = frozenset({
    "PickupEquipment", "GatherPlants", "StoreItemInStockpile",
})

#: Job types that must never be suspended, however hungry the
#: dwarf on them is (VG-29). GiveWater / RecoverWounded are
#: survival-adjacent hospital jobs: the patient they serve may
#: die while the job is suspended, so they are out of the rule
#: entirely — not merely absent from EAT_SUSPENDABLE_JOBS, but
#: guarded explicitly, so a future edit widening the allowlist
#: cannot suspend one by accident (the NEED_JOB_TYPES guard
#: below is the same pattern). Any other hospital/medical job is
#: out by the closed allowlist even though it is not named here.
EAT_NEVER_SUSPEND_JOBS = frozenset({"GiveWater", "RecoverWounded"})

#: Need jobs that must never be suspended: Eat/Drink are the
#: goals themselves, and Sleep DOES preempt mid-job (VG-18 V11,
#: CleanSelf -> Sleep at sleepiness 57611) — suspending one
#: would block the need it serves. Drink does NOT preempt
#: mid-job (live scratch 2026-12-12: thirst 26001 -> 26935
#: across GatherPlants #101, Drink2 only at the boundary; the
#: V15 "drank at thirst ~26k" was a boundary drink) — that is
#: what drink_boundary_actions exists for. Drink2 is the second
#: Drink variant (same need, same guard).
NEED_JOB_TYPES = frozenset({"Eat", "Drink", "Drink2", "Sleep"})

#: Construction labors — REMOVED (VG-55, 2026-12-02): there is
#: no such gate. The set used to be frozenset({"CARPENTER",
#: "MASON"}) on the VG-33 premise that a ConstructBuilding job
#: needs the labor for its material (WOOD -> CARPENTER, BOULDER
#: -> MASON). Live on Udibendok that premise is false: Kogan
#: Zimdoren — who holds neither labor — built craftsdwarf's
#: workshops #21 (VG-35 attempt 4), #22, #23 and #24, the last
#: with no citizen holding CARPENTER, MASON or BUILD_CONSTRUCTION
#: at all (the CB job was verified unclaimed after the labors
#: were stripped, tick frozen, and it was claimed and completed
#: under the stripped state). Any idle dwarf takes a
#: ConstructBuilding job, so the construction-boundary rule
#: (VG-34, below) gates on any sane citizen being idle, not on a
#: labor-holder, and build_workshop no longer fails fast on a
#: missing labor. actions.CONSTRUCTION_LABOR_BY_ITEM_TYPE is
#: kept for the stress-relief labor-enable steps (which enable
#: the labor as a sequencing step, not a gate) — the planner-side
#: set had no other user, so it is gone rather than left to
#: drift. A test pins that no CONSTRUCTION_LABORS name survives
#: in this module.

#: Metrics the trend plumbing carries. Anything else is dropped by
#: parse_trends (fail closed: an unknown metric never drives a rule).
TREND_METRICS = ("drink", "food", "wood", "stone")

#: Survival escalation (2026-12-04, survival-escalation track):
#: consecutive model ticks that may ignore one survival need
#: before the harness takes the step itself. A planner tick is
#: ~30 s wall (~210 game ticks at ~7 FPS); two ignored ticks are
#: ~420 game ticks of thirst/hunger — patience for a model that
#: is mid-plan, not a licence to watch a dwarf die. The
#: immediate line below (a dwarf already at the dying line, or
#: a fresh diagnosed need-death) skips the wait entirely.
SURVIVAL_IGNORE_TICKS = 2

#: Distress lines (the planner._distressed lines, duplicated so
#: this module stays dependency-free): a citizen past either one
#: is named in the SURVIVAL block and as a P0 attention item.
#: Thirst 30000 is the "thirsty" line; hunger 50000 is the
#: "starving" line.
DISTRESS_THIRST = 30_000
DISTRESS_HUNGER = 50_000

#: Immediate-escalation counter lines: a dwarf at or past either
#: one is dying now, and the harness takes the survival step on
#: the FIRST ignored model tick instead of waiting out
#: SURVIVAL_IGNORE_TICKS. Hunger 50000 is the starving line
#: itself. Thirst has no measured death line — the only observed
#: thirst death is Fikod at 65190 (live S2, 2026-12-04), and the
#: Store's diagnosis fires at 20000 — so 50000 is chosen as
#: "past the distress line by a wide margin, approaching the one
#: observed death", not as a claimed death threshold. If live
#: evidence ever pins the real line, move this to it with the
#: numbers cited — never on a hunch.
DYING_THIRST = 50_000
DYING_HUNGER = 50_000

#: Rule goal keys the harness may take over on the escalation
#: ladder (planner.tick). The base is planner._SURVIVAL_GOAL_KEYS
#: (the level/trend/death rules' drink/food keys) — the two sets
#: must agree, and test_lp13_survival pins that every planner
#: survival key is a candidate here. Added here, because the
#: takeover must cover the whole survival chain, not just the
#: brew/cook: the still build (no still, no brew), the second
#: still (brew scale), the barrels build/make (0 barrels blocks
#: brewing), the survival labors (rule 1b: no hands, no brew),
#: and the eat suspend/resume (a hungry dwarf stuck mid-long-job
#: never reaches a meal). Log-only keys are NOT candidates:
#: "survival:last-dwarf-insane" and the ":held" block logs name
#: a state with no game action to take, so there is nothing to
#: take over. A candidate is one concrete game action (plus the
#: labor enables that staff it) — the ladder never takes over
#: production, expansion, or any other domain.
ESCALATION_CANDIDATE_GOAL_KEYS = frozenset({
    "drink:brew", "drink:gather", "food:cook", "food:gather",
    "drink:brew:trend", "drink:gather:trend",
    "food:cook:trend", "food:gather:trend",
    "drink:brew:death", "drink:gather:death",
    "drink:still:death",
    "food:cook:death", "food:gather:death",
    "drink:still", "drink:still2", "drink:barrels",
    # Animal food routes (rule 2b3): milk / slaughter / the
    # shops they need / pasture. The per-unit keys
    # (food:pasture:<id>, food:slaughter-mark:<id>) ride the
    # prefixes below; the held logs are not candidates.
    "food:milk", "food:cheese", "food:slaughter",
    "food:butcher",
    "food:farmers", "food:pasture-zone",
    # Fishing route (rule 2b4): the fishery build and the
    # prepare-raw-fish queue; the per-unit labor enables ride
    # the prefixes below; the held logs are not candidates.
    "food:fishery", "food:fish-prepare",
})

#: Goal-key prefixes that are candidates with a per-unit suffix
#: (the labor enables carry the unit id; the eat suspend/resume
#: keys carry it too).
ESCALATION_CANDIDATE_PREFIXES = (
    "labor:HERBALIST:", "labor:PLANT:", "labor:BREWER:",
    "labor:COOK:", "needs:eat-suspend:", "needs:eat-resume:",
    "needs:drink-suspend:", "needs:drink-resume:",
    "labor:MILK:", "labor:MAKE_CHEESE:", "labor:BUTCHER:",
    "food:pasture:", "food:slaughter-mark:",
    "food:fish-labor:", "food:fish-clean-labor:",
)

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


def distress_drink_clause(distressed: Any,
                            drink_level: Any) -> str:
    """One-clause reconciliation for the distress item (M8,
    error surfacing): thirsty citizens against the drink
    stock, so the model does not have to cross-reference the
    Units and Stocks sections and infer whether thirst is
    transient or structural.

    ``distressed`` is the planner._distressed shape (dicts
    with a ``kinds`` list); ``drink_level`` is the drink
    stock in units (the trend level, or the planner
    summary's drink count). Returns "" when no citizen is
    thirsty, or when the drink level is unknown — the item
    then stands on its old text, never on a guessed stock.
    Drink 0 is the structural case ("brew"); drink in stock
    is the transient case ("they will drink"). No trailing
    period: callers end the sentence. Malformed input
    degrades to "", never a raise.
    """
    if not isinstance(distressed, list):
        return ""
    thirsty = 0
    for d in distressed:
        if not isinstance(d, dict):
            continue
        kinds = d.get("kinds")
        if isinstance(kinds, list) and "thirsty" in kinds:
            thirsty += 1
    if thirsty == 0:
        return ""
    if (isinstance(drink_level, bool)
            or not isinstance(drink_level, (int, float))
            or drink_level != drink_level or drink_level < 0
            or drink_level == float("inf")):
        return ""
    if drink_level == 0:
        return f"{thirsty} thirsty and drink is 0 — brew"
    return (f"{thirsty} thirsty, but drink {drink_level:.0f} "
            f"is in stock — thirst is transient, they will "
            f"drink")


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
    brewable_stacks: brewable plant stacks in stock, or None
    when the collect did not carry the count (an old collect —
    unknown, never zero); brews_affordable: brews that can land
    right now (plants AND barrels, less copies already held),
    or None when unknown; gather: a shrub-probed gather box is
    available this tick; workshop_sites: number of verified free
    workshop sites.
    """
    if not isinstance(context, dict):
        return {"kitchen": False, "stills": 0, "brewable": 0,
                "barrels": 0, "gather": False, "workshop_sites": 0,
                "brewable_stacks": None, "brews_affordable": None}
    def _num(key: str) -> int:
        v = context.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) \
            else 0
    def _opt_int(key: str) -> Optional[int]:
        v = context.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) \
            else None
    return {
        "kitchen": bool(context.get("kitchen")),
        "stills": _num("stills"),
        "brewable": _num("brewable"),
        "barrels": _num("barrels"),
        "gather": bool(context.get("gather")),
        "workshop_sites": _num("workshop_sites"),
        "brewable_stacks": _opt_int("brewable_stacks"),
        "brews_affordable": _opt_int("brews_affordable"),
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
    (P2 — brew-warn-priority: warn brew/gather/cook all run
    on the survival budget; the drink trend warn was the last
    P3). The kitchen-build and stone-dig decisions are NOT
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
            # Stacks-led, like the planner's brew reasons: one
            # brew consumes one whole plant stack, so "5 brewable
            # plants" reads as 5 brews when 1 stack supports 1
            # (live scratch fort, 2026-12-07: 5u in 1 stack). The
            # affordable count names what will actually land —
            # the planner caps this x5 ask at it. An old context
            # without the stacks key keeps the units wording.
            _stacks = ctx["brewable_stacks"]
            if _stacks is not None:
                _stock = (f"{_stacks} brewable plant stack"
                          f"{'s' if _stacks != 1 else ''} "
                          f"({ctx['brewable']} units)")
            else:
                _stock = f"{ctx['brewable']} brewable plants"
            _afford = ctx["brews_affordable"]
            if _afford is not None:
                _stock += (f", {_afford} brew"
                           f"{'s' if _afford != 1 else ''} "
                           f"affordable")
            out.append({
                "priority": 1, "domain": "needs",
                "decision": "brew drink now (trend critical)",
                "reason": (f"drink {s['drink']}u, "
                           f"{drink_days:.1f} days left (critical <= "
                           f"{DRINK_DAYS_CRITICAL:g}) with "
                           f"{_stock} and "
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
                "priority": 2, "domain": "needs",
                "decision": "brew drink (trend low)",
                "reason": (f"drink {s['drink']}u, "
                           f"{drink_days:.1f} days left (warn <= "
                           f"{DRINK_DAYS_WARN:g}) — top up"),
                "action": "queue_job",
                "kwargs": {"job": "brew", "count": 3},
                "goal_key": "drink:brew:trend"})
    return out


def _needs_boundary_actions(citizens: Any, jobs: Any, stock: Any,
                            suspended_map: Any,
                            other_suspended: Any,
                            cfg: dict[str, Any]
                            ) -> list[dict[str, Any]]:
    """Shared core of the eat/drink boundary rules (VG-23/VG-29
    eat, hunger-preemption drink): suspend a sane citizen's
    suspendable long job once his need counter crosses the
    suspend line (with stock to consume), re-suspend each new
    long job he chains to at the created boundary, and resume
    ALL suspended jobs once the counter falls below the resume
    line. ``cfg`` carries the per-need counter name, lines,
    threshold, goal-key prefix, and reason wording; the two
    public wrappers below supply it. Malformed records abstain;
    need/hospital jobs are never suspended; units another rule
    suspended are skipped (that rule owns their resume).
    """
    if not isinstance(citizens, list):
        return []
    job_by_id: dict[int, dict[str, Any]] = {}
    if isinstance(jobs, list):
        for job in jobs:
            if not isinstance(job, dict):
                continue
            jid = job.get("id")
            if isinstance(jid, int) and not isinstance(jid, bool):
                job_by_id[jid] = job
    # The resume map is unit -> SET of job ids (one entry per
    # suspension — the VG-35 shape, adopted for the eat rule by
    # the chain-gap fix: the dwarf can take a NEW long job at
    # the boundary the first suspend creates, and the rule
    # re-suspends each new link). A legacy VG-23 int value
    # reads as a one-element set; a malformed value reads as
    # no map, never raised over.
    suspended: dict[int, set[int]] = {}
    if isinstance(suspended_map, dict):
        for uid, value in suspended_map.items():
            if isinstance(uid, int) and not isinstance(uid, bool):
                job_ids = _as_job_id_set(value)
                if job_ids:
                    suspended[uid] = job_ids
    # VG-34: units suspended by another rule (construction) — the
    # suspend branch skips them; the resume path above keys only
    # on ``suspended``, so the other rule keeps its own resume.
    # VG-35: the construction map is unit -> SET of job ids (one
    # per re-suspension), so a value here is an int (legacy
    # one-record shape) or an iterable of ints; a unit counts as
    # other-suspended only when at least one valid job id
    # survives validation (an empty set reads as no map).
    other: set[int] = set()
    if isinstance(other_suspended, dict):
        for uid, value in other_suspended.items():
            if (isinstance(uid, int) and not isinstance(uid, bool)
                    and _as_job_id_set(value)):
                other.add(uid)
    stock_units = (stock if isinstance(stock, int)
            and not isinstance(stock, bool) else 0)
    out: list[dict[str, Any]] = []
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        uid = citizen.get("id")
        if not isinstance(uid, int) or isinstance(uid, bool):
            continue
        if _is_mood_insane(citizen):
            continue
        counters = citizen.get("counters")
        level = (counters.get(cfg["counter"])
                  if isinstance(counters, dict) else None)
        if not isinstance(level, int) or isinstance(level, bool):
            continue
        name = citizen.get("name")
        name = name if isinstance(name, str) and name else f"#{uid}"
        if uid in suspended:
            # Resume path: jobs of ours are pending for this
            # dwarf. Once fed, resume ALL of them (one decision
            # per job id — VG-35: no suspended job may be
            # lost); a job that vanished is skipped here and
            # pruned by the Planner instead. While still hungry
            # there is no resume — fall through to the suspend
            # branch below, so a NEW job the dwarf took at the
            # boundary the first suspend created gets suspended
            # too (chain gap, live 2026-12-06: Mestthos #5412
            # suspended once on GatherPlants #364, took #265
            # instead and kept working to hunger 44722 — the
            # old code continued here and the rule stayed
            # silent while the chain ran). The suspend branch's
            # own guards still apply on the fall-through: a job
            # already in our set is never re-suspended
            # (run-review item 6), a need or hospital job is
            # never suspended, and no food means no suspend.
            ours = sorted(j for j in suspended[uid]
                          if j in job_by_id)
            if level < cfg["resume_line"]:
                for job_id in ours:
                    job = job_by_id[job_id]
                    job_type = job.get("type")
                    job_type = (job_type if isinstance(job_type, str)
                                else "job")
                    out.append({
                        "priority": 2, "domain": "needs",
                        "decision": (f"resume {job_type} for {name} "
                                     f"({cfg['done_label']})"),
                        "reason": (f"{name} {cfg['past']} "
                                   f"({cfg['counter']} {level}, "
                                   f"below the {cfg["resume_line"]} "
                                   f"resume line) — resume "
                                   f"{job_type} job {job_id} so he "
                                   f"picks up where he left off"),
                        "action": "resume_job",
                        "kwargs": {"job_id": job_id, "unit": uid},
                        "goal_key": f"{cfg['key_prefix']}-resume:{uid}"})
                continue
            # Still hungry: fall through to the suspend branch
            # below. The re-adoption block there is gated on
            # level < cfg["resume_line"], so it is skipped, and
            # the other-rule check keeps a unit the
            # construction rule owns out (VG-34).
        if uid in other:
            continue  # suspended by another rule (VG-34): that
            # rule owns the resume, so this rule neither
            # re-suspends the job nor touches it
        if level < cfg["resume_line"]:
            # Re-adoption (run-review item 6): the resume map is
            # per daemon run, so a restart between the suspend
            # and the meal loses it — and the resume branch
            # above keyed only on the map. But the game state
            # still names the job: the dwarf's current job IS
            # the suspended job. The game releases the worker
            # when IT suspends a job, so an attached suspended
            # job is the harness's own — a fed dwarf on it
            # resumes it, map or no map. Only for suspendable
            # types with the flag set, and only once fed: a
            # suspended CustomReaction (the game's or the
            # model's own suspension) is not this rule's to
            # resume, and a still-hungry dwarf stays suspended.
            _cur_job = citizen.get("job")
            if isinstance(_cur_job, dict):
                _rtype = _cur_job.get("type")
                _rid = _cur_job.get("id")
                if (isinstance(_rid, int)
                        and not isinstance(_rid, bool)
                        and _rtype in EAT_SUSPENDABLE_JOBS):
                    _listed = job_by_id.get(_rid)
                    if (isinstance(_listed, dict)
                            and (_listed.get("suspend") is True
                                 or _listed.get("suspended") is True)):
                        _rtype = (_rtype if isinstance(_rtype, str)
                                  else "job")
                        out.append({
                            "priority": 2, "domain": "needs",
                            "decision": (f"resume {_rtype} for "
                                       f"{name} "
                                       f"({cfg['done_label']})"),
                            "reason": (f"{name} {cfg['past']} "
                                       f"({cfg['counter']} "
                                       f"{level}, below the "
                                       f"{cfg["resume_line"]} "
                                       f"resume line) — resume "
                                       f"{_rtype} job {_rid} so "
                                       f"he picks up where he left "
                                       f"off (resume map lost to a "
                                       f"restart; re-adopted from "
                                       f"the attached suspended "
                                       f"job)"),
                            "action": "resume_job",
                            "kwargs": {"job_id": _rid, "unit": uid},
                            "goal_key": f"{cfg['key_prefix']}-resume:{uid}"})
                        continue
        if level < cfg["suspend_line"]:
            continue
        if stock_units <= 0:
            continue
        current = citizen.get("job")
        if not isinstance(current, dict):
            continue  # idle: the Eat check fires on its own
        job_type = current.get("type")
        if job_type in NEED_JOB_TYPES:
            continue  # a need job is never suspended, even if a
            # future edit adds its type to EAT_SUSPENDABLE_JOBS
        if job_type in EAT_NEVER_SUSPEND_JOBS:
            continue  # a hospital job is never suspended either:
            # the patient it serves may die while it is suspended
            # (VG-29) — same guard shape as the need jobs above
        if job_type not in EAT_SUSPENDABLE_JOBS:
            continue
        job_id = current.get("id")
        if not isinstance(job_id, int) or isinstance(job_id, bool):
            continue
        # Chain gap: never re-suspend a job already in our
        # resume set — the dwarf is not on it any more, so
        # there is nothing to suspend (the flag check below
        # is the second guard for the same shape).
        if job_id in suspended.get(uid, set()):
            continue
        # Run-review item 6: never re-suspend a job that is
        # already suspended. The flag is the game state;
        # setting it again verifies ok=1 but changes nothing
        # — a no-op journalled as a fresh suspend (live: Edëm
        # #15471 suspended 8x while the game sat paused).
        # A job absent from the jobs list (or a malformed
        # list) does NOT skip: the action itself fails its
        # precondition loudly then, and the suspend path must
        # not be blocked by a list it does not read.
        _listed = job_by_id.get(job_id)
        if (isinstance(_listed, dict)
                and (_listed.get("suspend") is True
                     or _listed.get("suspended") is True)):
            continue
        out.append({
            "priority": 1, "domain": "needs",
            "decision": (f"suspend {job_type} so {name} can {cfg['verb']}"),
            "reason": (f"{name} is {cfg['adjective']} "
                       f"({cfg['counter']} {level}, at or "
                       f"above the {cfg['suspend_line']} suspend "
                       f"line — {cfg['need']} fires at "
                       f"~{cfg['threshold']}"
                       f"{cfg['threshold_tail']}) and "
                       f"is mid-{job_type} job {job_id}, a long job "
                       f"{cfg['need']} never preempts "
                       f"({cfg['evidence']}) "
                       f"— suspend it so he goes idle and "
                       f"{cfg['verb']}s "
                       f"({stock_units} {cfg['stock_label']} "
                       f"in stock)"),
            "action": "suspend_job",
            "kwargs": {"job_id": job_id, "unit": uid},
            "goal_key": f"{cfg['key_prefix']}-suspend:{uid}"})
    return out


def eat_boundary_actions(citizens: Any, jobs: Any, eat_now: Any,
                         eat_suspended: Any = None,
                         other_suspended: Any = None
                         ) -> list[dict[str, Any]]:
    """Eat-boundary decisions for hungry dwarves stuck
    mid-long-job (VG-23, planner rule 1e; VG-29 allowlist).
    ``eat_now`` is the eat-now stock (edible raw + prepared
    meals); ``eat_suspended`` is the Planner's resume map;
    ``other_suspended`` names units another rule suspended.
    Suspend at hunger >= HUNGER_EAT_SUSPEND with food in stock,
    re-suspend chain links, resume all below
    HUNGER_EAT_RESUME — see _needs_boundary_actions."""
    return _needs_boundary_actions(
        citizens, jobs, eat_now, eat_suspended, other_suspended,
        {"counter": "hunger", "suspend_line": HUNGER_EAT_SUSPEND,
         "resume_line": HUNGER_EAT_RESUME,
         "threshold": EAT_THRESHOLD, "threshold_tail": "",
         "key_prefix": "needs:eat", "need": "Eat", "verb": "eat",
         "past": "ate", "adjective": "hungry",
         "done_label": "fed", "stock_label": "edible units",
         "evidence": "VG-18: starved to berserk at hunger 50885 "
                     "across the chain"})


def drink_boundary_actions(citizens: Any, jobs: Any, drink: Any,
                           drink_suspended: Any = None,
                           other_suspended: Any = None
                           ) -> list[dict[str, Any]]:
    """Drink-boundary decisions for thirsty dwarves stuck
    mid-long-job (hunger-preemption track, planner rule 1e4) —
    the thirst mirror of eat_boundary_actions. Drink does not
    preempt mid-job (live scratch 2026-12-12: thirst 26001 ->
    26935 across GatherPlants #101, Drink2 only at the
    boundary), so a dwarf on one very long suspendable job
    (EAT_SUSPENDABLE_JOBS — the same proven long-job allowlist)
    is freed at thirst >= THIRST_DRINK_SUSPEND with drink in
    stock, chain links are re-suspended, and all suspended
    jobs resume below THIRST_DRINK_RESUME. ``drink`` is the
    drink stock in units; ``drink_suspended`` is the Planner's
    resume map; ``other_suspended`` names units another rule
    suspended."""
    return _needs_boundary_actions(
        citizens, jobs, drink, drink_suspended, other_suspended,
        {"counter": "thirst", "suspend_line": THIRST_DRINK_SUSPEND,
         "resume_line": THIRST_DRINK_RESUME,
         "threshold": DRINK_THRESHOLD,
         "threshold_tail": " at a boundary",
         "key_prefix": "needs:drink", "need": "Drink",
         "verb": "drink", "past": "drank",
         "adjective": "thirsty", "done_label": "drank",
         "stock_label": "drink units",
         "evidence": "live scratch 2026-12-12: thirst 26001 to "
                     "26935 across GatherPlants #101, Drink2 "
                     "only at the boundary"})


def _rebuild_suspended(decisions: Any,
                       key_prefix: str) -> dict[int, set[int]]:
    """Rebuild a boundary rule's resume map from journal rows
    (``key_prefix`` is "needs:eat" or "needs:drink").

    Run-review item 6: the Planner's ``_eat_suspended`` map is
    per daemon run, so a restart loses it and the resume can
    never fire after one. The durable journal already records
    every landed eat suspend/resume, so the map is re-derived
    here at Planner construction by replaying those rows
    oldest -> newest (by id): a landed (ok==1) suspend with
    goal_key ``needs:eat-suspend:<uid>`` and int kwargs
    unit+job_id ADDS the job to the unit's set (chain gap:
    the map is unit -> SET of job ids, one entry per
    suspension — a dwarf re-suspended on a chain link keeps
    both jobs); a landed resume with goal_key
    ``needs:eat-resume:<uid>`` discards just THAT job from
    the set (the unit key goes when its set empties — the old
    pop-all would lose a still-suspended link). Rows of any
    other action or goal key, failed rows, and malformed rows
    (a missing or non-dict kwargs, a non-int unit/job_id, a
    goal key without the eat-suspend/eat-resume prefix) are
    skipped, never raised over — one corrupt row must not lose
    the good records, and a journal failure rebuilds to an
    empty map (the Planner wraps this call so construction
    never dies on it). Read-only derivation: no new schema,
    no writes.
    """
    out: dict[int, set[int]] = {}
    if not isinstance(decisions, list):
        return out
    rows = [r for r in decisions if isinstance(r, dict)]
    rows.sort(key=lambda r: r.get("id")
              if isinstance(r.get("id"), int)
              and not isinstance(r.get("id"), bool) else 0)
    for row in rows:
        if row.get("ok") != 1:
            continue
        action = row.get("action")
        goal_key = row.get("goal_key")
        if not isinstance(goal_key, str):
            continue
        kwargs = row.get("kwargs")
        if not isinstance(kwargs, dict):
            continue
        unit = kwargs.get("unit")
        job_id = kwargs.get("job_id")
        if (not isinstance(unit, int) or isinstance(unit, bool)
                or not isinstance(job_id, int)
                or isinstance(job_id, bool)):
            continue
        if (action == "suspend_job"
                and goal_key.startswith(key_prefix + "-suspend:")):
            out.setdefault(unit, set()).add(job_id)
        elif (action == "resume_job"
                and goal_key.startswith(key_prefix + "-resume:")):
            _jobs = out.get(unit)
            if _jobs is not None:
                _jobs.discard(job_id)
                if not _jobs:
                    del out[unit]
    return out

def rebuild_eat_suspended(decisions: Any) -> dict[int, set[int]]:
    """The eat rule's resume map from journal rows
    (needs:eat-suspend:/needs:eat-resume:)."""
    return _rebuild_suspended(decisions, "needs:eat")


def rebuild_drink_suspended(decisions: Any) -> dict[int, set[int]]:
    """The drink rule's resume map from journal rows
    (needs:drink-suspend:/needs:drink-resume:)."""
    return _rebuild_suspended(decisions, "needs:drink")


def _as_job_id_set(value: Any) -> set[int]:
    """A resume-map value as a set of job ids (VG-35).

    The construction map is unit -> SET of job ids (one entry
    per re-suspension); the legacy VG-34 shape is unit -> one
    int. Both read here: an int yields a one-element set, an
    iterable of ints yields the valid ids, anything else (a
    string, None, a dict, a set of non-ints) yields the empty
    set — malformed entries are dropped, never raised over.
    Bools are not ints here, as everywhere else in this module.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return {value}
    if isinstance(value, (list, tuple, set, frozenset)):
        return {v for v in value
                if isinstance(v, int) and not isinstance(v, bool)}
    return set()


def _workshop_centers(buildings: Any) -> set[tuple[int, int, int]]:
    """The centers of the Workshop buildings in the list.

    A malformed buildings section reads as no workshops: the
    callers stay silent on unknown state, never suspend or gate
    on it."""
    centers: set[tuple[int, int, int]] = set()
    if isinstance(buildings, list):
        for building in buildings:
            if not isinstance(building, dict):
                continue
            if building.get("type") != "Workshop":
                continue
            center = building.get("center")
            if (isinstance(center, (list, tuple))
                    and len(center) == 3
                    and all(isinstance(v, int)
                            and not isinstance(v, bool)
                            for v in center)):
                centers.add((center[0], center[1], center[2]))
    return centers


def _workshop_at_center(buildings: Any,
                        pos: Any) -> Optional[dict[str, Any]]:
    """The Workshop building whose center is pos, or None.

    The building a construction job belongs to, for the
    journal row and the blocked decision to name. A job at no
    workshop center is an orphan: None, never a guessed
    building."""
    if (not isinstance(pos, (list, tuple)) or len(pos) != 3
            or not all(isinstance(v, int)
                       and not isinstance(v, bool) for v in pos)):
        return None
    if not isinstance(buildings, list):
        return None
    for building in buildings:
        if not isinstance(building, dict):
            continue
        if building.get("type") != "Workshop":
            continue
        center = building.get("center")
        if (isinstance(center, (list, tuple))
                and len(center) == 3
                and all(isinstance(v, int)
                        and not isinstance(v, bool) for v in center)
                and (center[0], center[1], center[2])
                == (pos[0], pos[1], pos[2])):
            return building
    return None


def pending_workshop_constructions(
        citizens: Any, jobs: Any, buildings: Any
        ) -> list[dict[str, Any]]:
    """Pending workshop constructions (VG-34, extracted VG-35).

    Returns the ConstructBuilding jobs that are unsuspended,
    have no worker assigned, and whose pos is a Workshop
    building's center — the jobs rule 1e2 exists to serve, and
    the same list decide()'s VG-35 gather gate reads. A missing
    or malformed section reads as no pending construction: the
    callers stay silent on unknown state, never suspend or gate
    on it. ``citizens`` is the living citizen list (a job with
    a worker is in progress, however old it is) — without it no
    job can be proven unworked, so the answer is empty.
    """
    if not isinstance(citizens, list):
        return []
    workshop_centers = _workshop_centers(buildings)
    working: set[int] = set()
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        current = citizen.get("job")
        if isinstance(current, dict):
            job_id = current.get("id")
            if isinstance(job_id, int) \
                    and not isinstance(job_id, bool):
                working.add(job_id)
    pending: list[dict[str, Any]] = []
    if isinstance(jobs, list):
        for job in jobs:
            if not isinstance(job, dict):
                continue
            if job.get("type") != "ConstructBuilding":
                continue
            if job.get("suspend") is True:
                continue
            job_id = job.get("id")
            if (isinstance(job_id, int)
                    and not isinstance(job_id, bool)
                    and job_id in working):
                continue
            pos = job.get("pos")
            if (not isinstance(pos, (list, tuple))
                    or len(pos) != 3
                    or not all(isinstance(v, int)
                               and not isinstance(v, bool)
                               for v in pos)):
                continue
            if (pos[0], pos[1], pos[2]) not in workshop_centers:
                continue
            pending.append(job)
    return pending


def suspended_workshop_constructions(
        citizens: Any, jobs: Any, buildings: Any
        ) -> list[dict[str, Any]]:
    """Game-suspended workshop constructions (VG-35b).

    The mirror of :func:`pending_workshop_constructions` for the
    jobs the game suspended itself: ConstructBuilding jobs whose
    ``suspend`` flag is set and whose pos is a Workshop
    building's center — the jobs rule 1e3 exists to speak for
    (rule 1e2 is blind to them by design: ``pending`` skips
    suspended jobs, so the rule, the resume map and the gather
    gate all stay silent while one is suspended). Unlike
    ``pending`` there is no worker exclusion: a suspended job is
    never in progress, and a stale citizen record naming it
    must not hide the block. A missing or malformed section
    reads as no suspended construction, like ``pending``.
    """
    if not isinstance(citizens, list):
        return []
    workshop_centers = _workshop_centers(buildings)
    suspended: list[dict[str, Any]] = []
    if isinstance(jobs, list):
        for job in jobs:
            if not isinstance(job, dict):
                continue
            if job.get("type") != "ConstructBuilding":
                continue
            if job.get("suspend") is not True:
                continue
            job_id = job.get("id")
            if not isinstance(job_id, int) or isinstance(job_id, bool):
                continue
            pos = job.get("pos")
            if (not isinstance(pos, (list, tuple))
                    or len(pos) != 3
                    or not all(isinstance(v, int)
                               and not isinstance(v, bool)
                               for v in pos)):
                continue
            if (pos[0], pos[1], pos[2]) not in workshop_centers:
                continue
            suspended.append(job)
    return suspended


def suspended_construction_actions(
        citizens: Any, jobs: Any, buildings: Any,
        already_logged: Any = None, reachable: Any = None
        ) -> list[dict[str, Any]]:
    """Decisions for a game-suspended workshop construction
    (VG-35b, planner rule 1e3). Same shape as
    :func:`construction_boundary_actions` (plain decision dicts
    decide() lifts verbatim).

    One decision per suspended construction job, and never a
    blind resume. The game suspends a construction for no path
    ("Could not find path" — the diagnoser's cause for a
    suspended construction), and resuming without a path changes
    nothing (the catalog's resume_job constraint), so the resume
    fires only for a job id in ``reachable`` — the set the
    caller fills from a reachability probe (probe_site's
    canWalkBetween, from a sane citizen to the site centre:
    the live signal that the cause has cleared). Unknown state
    is never read as reachable: a missing or malformed
    ``reachable`` means no resume fires at all. Every other
    suspended construction gets a visible blocked decision
    (action ``log``: journaled as a decisions row, never
    executed as a game action, never consuming an action slot)
    naming the job, its building, its position and the cause,
    so the loop is never silent about the block the way attempt
    3 was. ``already_logged`` is the set of job ids whose
    blocked decision is already journaled (the Planner holds
    it, pruned each tick to jobs still suspended) — a logged
    suspension is not re-logged every tick, and a suspension
    that clears and re-appears logs again. The resume check
    outranks the logged skip: a job in both sets still resumes
    once the probe reads reachable — the common case is a
    suspension logged on tick N whose path clears on tick N+1,
    and checking ``logged`` first would strand it forever.
    Non-dict maps and
    malformed entries read as empty, never raise over.

    The resume is deliberately NOT recorded in the Planner's
    construction map: that map is jobs rule 1e2 suspended, and
    a game-suspended job was never ours — tick() routes
    suspend/resume outcomes by the 1e2 goal keys only, so a
    1e3 resume never lands there. The model may also resume a
    game-suspended construction itself (the diagnoser's
    suggestion names resume_job) once it has verified a path;
    this rule is the rule-loop half: log the block, resume
    only on a probed path.
    """
    if not isinstance(citizens, list):
        return []
    logged: set[int] = set()
    if isinstance(already_logged, (set, frozenset, list, tuple)):
        logged = {j for j in already_logged
                  if isinstance(j, int) and not isinstance(j, bool)}
    can_resume: set[int] = set()
    if isinstance(reachable, (set, frozenset, list, tuple)):
        can_resume = {j for j in reachable
                      if isinstance(j, int)
                      and not isinstance(j, bool)}
    able = False
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        if _is_mood_insane(citizen):
            continue
        # VG-55: "able" is any sane citizen — no construction
        # labor is needed to work a ConstructBuilding job (a
        # labor-less dwarf built workshops #21-#24 live on
        # Udibendok), so the text only records whether a dwarf
        # exists who could build once the job is resumed.
        able = True
        break
    able_txt = ("a sane dwarf is available to build once the "
                "construction is resumed"
                if able else
                "no sane citizen is available to build")
    out: list[dict[str, Any]] = []
    for job in suspended_workshop_constructions(citizens, jobs,
                                                buildings):
        job_id = job.get("id")
        pos = job.get("pos")
        building = _workshop_at_center(buildings, pos)
        building_id = building.get("id") \
            if building is not None else None
        building_txt = (f"workshop building {building_id}"
                        if isinstance(building_id, int)
                        and not isinstance(building_id, bool)
                        else "workshop building unknown")
        if job_id in can_resume:
            out.append({
                "priority": 2, "domain": "needs",
                "decision": (f"resume construction job {job_id} "
                             f"(path exists again)"),
                "reason": (f"construction job {job_id} at "
                           f"{list(pos)} ({building_txt}) was "
                           f"suspended by the game ('Could not find "
                           f"path'), but a path exists again — the "
                           f"reachability probe reaches the site "
                           f"from a sane citizen, so resuming "
                           f"changes something (VG-35b: never "
                           f"resume blind — without a path the "
                           f"game re-suspends at once) — resume it "
                           f"so the construction can be worked"),
                "action": "resume_job",
                "kwargs": {"job_id": job_id},
                "goal_key":
                    f"needs:construction-suspended-resume:{job_id}"})
            continue
        if job_id in logged:
            continue
        message = (f"construction job {job_id} at {list(pos)} "
                   f"({building_txt}) is suspended by the game — "
                   f"cause: suspended ('Could not find path'); "
                   f"{able_txt}, but no dwarf can work a suspended "
                   f"job until it is resumed, and resuming without "
                   f"a path changes nothing — resume once a path "
                   f"exists (reachability probe), or cancel it and "
                   f"rebuild where a dwarf can reach it")
        out.append({
            "priority": 2, "domain": "needs",
            "decision": (f"construction job {job_id} suspended — "
                         f"blocked, no resume (no path)"),
            "reason": message,
            "action": "log",
            "kwargs": {"job_id": job_id,
                       "building_id": building_id,
                       "pos": list(pos),
                       "message": message},
            "goal_key":
                f"needs:construction-suspended-blocked:{job_id}"})
    return out


def construction_boundary_actions(citizens: Any, jobs: Any,
                                  buildings: Any,
                                  construction_suspended: Any = None,
                                  eat_suspended: Any = None
                                  ) -> list[dict[str, Any]]:
    """Construction-boundary decisions for a pending workshop
    construction no dwarf takes (VG-34, planner rule 1e2). Same
    shape as :func:`eat_boundary_actions` (plain decision dicts
    decide() lifts verbatim) and the same machinery generalized
    beyond hunger: DF jobs do not preempt, so a dwarf chained on
    long walk-carry-drop jobs never hits the idle boundary at
    which the game would assign him the pending ConstructBuilding
    job — suspend his current job once and he goes idle and takes
    it.

    Live grounding (VG-34, 2026-11-30 ~13:36 UTC, main fort
    Erushtathtat): the LP-26 relief rule placed craftsdwarf's
    workshop #22 (decision 1686, tick 173774) with the CARPENTER
    labor held (decision 1682 ok=1), yet #22 was still "under
    construction" at tick 189527, ~16,000 ticks later, and
    unit_history shows Logem (sole citizen, #5073) on
    PickupEquipment continuously (ticks 179249-183773, hunger
    30041) — he never took the job. Same starvation shape as
    VG-18 (Eat never preempts PickupEquipment): the game-side job
    persisted (not cancelled), material (wood 85) and site were
    fine, and the labor was held — the dwarf simply never went
    idle. It is NOT a timeout-length issue (16k ticks >> the
    120 s build wait) and NOT the labor.

    ``citizens`` / ``jobs`` are the units.lua / jobs.lua lists.
    ``buildings`` is the buildings.lua list (a Workshop entry's
    ``center`` is what the pending job's ``pos`` is matched
    against — the same match actions.build_workshop's completion
    check uses). ``construction_suspended`` is the Planner's
    resume map (unit id -> SET of job ids, one per suspension
    this rule made and has not resumed yet — VG-35; a legacy
    VG-34 int value reads as a one-element set); ``eat_suspended``
    is the rule-1e map, unit id -> SET of job ids too (the
    chain-gap fix adopted the VG-35 shape for the eat map; a
    legacy one-record int reads as a one-element set) — a unit
    in it is skipped in the suspend branch (his job is already
    suspended; the eat rule owns its resume). Non-dict maps
    read as empty; malformed entries are dropped, never raised
    over.

    Suspend (priority 2): any sane citizen whose current job
    is a suspendable long job (EAT_SUSPENDABLE_JOBS —
    PickupEquipment and GatherPlants proven live to hold a
    dwarf past a threshold, plus the hauling family and
    StoreItemInStockpile, all pure walk-carry-drop, trivially
    resumable), while a workshop ConstructBuilding job is
    pending — unsuspended, with no worker assigned, its pos a
    Workshop building's center — and no sane citizen is idle
    (VG-55 scoped: no MATERIAL labor gates uptake — any sane
    citizen can take a craftsdwarf's build — but a workshop's
    OWN labor does gate its build (clothier needs CLOTHESMAKER,
    forge needs a forge labor). "Able" is any sane citizen for
    the unmapped kinds and the own-labor holder for the mapped
    ones; for a mapped kind the rule suspends the HOLDER's long
    job only — suspending a non-holder cannot create a boundary
    that builds anything, so no non-holder is suspended for it
    (and an idle non-holder does not count as an idle boundary:
    he cannot take the job, so the holder is still suspended).
    Both gates are per pending job (per-kind, not per-union):
    an idle holder of one pending kind does not cover another
    pending kind, and a holder of one pending kind is never
    suspended for another's construction. An idle ABLE dwarf
    takes the job at the next boundary, so nothing is suspended
    for that job). One
    suspend decision per citizen per tick; a citizen already in
    ``construction_suspended`` whose current job is a NEW
    suspendable job (not one already in his set) gets that job
    suspended too (VG-35 re-suspension — the live shape: the
    dwarf took a new PickupEquipment job at the boundary the
    first suspend created, and the old one-record map stayed
    silent while it ran). Each suspension removes one competing
    job from the game's assignment pool until the construction
    clears, so the pool shrinks by one per boundary instead of
    refilling — provided no new competing jobs arrive (the
    VG-35 gather gate in decide() stops the planner adding
    more; see the honest limit below).

    Resume (priority 2): a citizen in ``construction_suspended``
    once no workshop construction is pending any more — the job
    was completed or cancelled — resumes ALL of his suspended
    jobs, one resume decision per job id, so no suspended job
    is ever lost. No resume while a construction is still
    pending (the rule instead re-suspends the dwarf's new job),
    no resume for a job that is gone (the Planner prunes the
    record instead), and none when the citizen is gone or
    insane (an insane dwarf will not construct — VG-14).

    Never fires: an idle sane citizen ABLE to take a pending
    construction exists — per pending job: an idle holder of
    the OTHER pending kind does not count for this job (no
    suspension needed — for a mapped kind only the own-labor
    holder is able, so an idle non-holder does not count), the
    dwarf holds none of the own labors of any pending mapped
    kind that still lacks an idle able citizen (only the holder
    can claim a mapped construction — suspending his job cannot
    create a boundary that builds anything), the dwarf is on
    a need job (Eat/Drink/Drink2/
    Sleep) or a never-suspend hospital job (GiveWater/
    RecoverWounded), the dwarf is on any other job type
    (short jobs reach a boundary on their own, and unproven
    long-looking types stay out until live evidence shows they
    hold a dwarf past a threshold — the VG-29 conservative rule),
    the pending construction job is suspended by the game (a
    suspended job never runs until resumed — suspending the
    dwarf's job cannot help it; the R2-3 diagnosis names the
    resume) or already has a worker, or the job's pos matches no
    Workshop building (an orphaned job is not a workshop to
    build). A missing buildings section reads as no corroborated
    construction — the rule stays silent, never suspends on
    unknown state. A malformed record (a non-int job id, a
    missing counters dict — this rule reads no counters at all)
    abstains.

    Honest limit (VG-35 — the VG-34 "ONE idle boundary" limit,
    narrowed, not removed): re-suspension converges only while
    the competing-job pool does not refill faster than the rule
    drains it. Each suspend removes one job from the pool, and
    the VG-35 gather gate stops the planner designating new
    GatherPlants jobs while a construction is pending and the
    sole sane citizen is the only worker — but the game itself still
    creates jobs the planner cannot refuse (the PickupEquipment
    ground-gear chain: the planner never assigns those, VG-23),
    and the live evidence cannot tell whether job #5846 was the
    next chain link (finite gear — the pool drains) or a
    re-creation for the same gear #5830 served (the pool never
    drains). If the game re-creates PickupEquipment for the same
    gear indefinitely, the rule suspends one new job per tick
    and the construction still waits — that is the live-proof
    watch item, not something an offline pass can settle. The
    still precedent (constructions complete in this fort when a
    dwarf is idle) and VG-18 (Eat fires at once when idle) say
    the boundary is normally enough; a dwarf who repeatedly
    takes hauling over construction at idle boundaries is the
    next gap, not this one — the journal makes it visible
    (suspend, then a new long job, no construction).
    """
    if not isinstance(citizens, list):
        return []
    job_by_id: dict[int, dict[str, Any]] = {}
    if isinstance(jobs, list):
        for job in jobs:
            if not isinstance(job, dict):
                continue
            jid = job.get("id")
            if isinstance(jid, int) and not isinstance(jid, bool):
                job_by_id[jid] = job
    suspended: dict[int, set[int]] = {}
    if isinstance(construction_suspended, dict):
        for uid, value in construction_suspended.items():
            if isinstance(uid, int) and not isinstance(uid, bool):
                job_ids = _as_job_id_set(value)
                if job_ids:
                    suspended[uid] = job_ids
    eat_map: set[int] = set()
    if isinstance(eat_suspended, dict):
        for uid, value in eat_suspended.items():
            if (isinstance(uid, int) and not isinstance(uid, bool)
                    and _as_job_id_set(value)):
                eat_map.add(uid)
    # Pending workshop constructions: unsuspended, unworked, at a
    # Workshop center. A suspended construction never runs until
    # resumed, so it is not a starvation this rule can fix.
    pending = pending_workshop_constructions(citizens, jobs,
                                             buildings)
    # Holder scoping (own-labor holders first): for a pending
    # mapped-kind construction (clothier, forge) only the
    # own-labor holder can ever claim the job, so only his long
    # job is worth suspending — suspending twenty non-holders
    # is pointless disruption (their jobs resume only when the
    # construction clears). The kind comes from the pending
    # job's pos -> Workshop building at that center -> subtype
    # -> moods.WORKSHOP_SUBTYPE_TO_KIND, the same center match
    # pending_workshop_constructions uses; the labors from
    # actions.WORKSHOP_CONSTRUCTION_LABORS, the single source
    # of truth. A pending job whose kind is unknown or unmapped
    # keeps the old behaviour (any sane citizen is able), and
    # one unmapped pending job makes every citizen able for
    # the whole tick. The imports are lazy (the planner
    # precedent above): this module must stay importable
    # without actions. A missing/non-list labors reads as
    # holding nothing — the units.lua record carries labors,
    # and unknown state never invents a holder.
    try:
        from .actions import WORKSHOP_CONSTRUCTION_LABORS as _map
        from .moods import WORKSHOP_SUBTYPE_TO_KIND as _subtype_map
    except Exception:  # noqa: BLE001 - no map, no scoping
        _map = {}
        _subtype_map = {}
    # (job id, kind, own labors or None) per pending job, in
    # pending order. _labors None = unmapped/unknown kind: any
    # sane citizen is able for THAT job (the old behaviour,
    # fail open). A citizen is able for a pending job only when
    # he holds one of THAT job's labors; holding another pending
    # kind's labor does not make him able for this one. The old
    # union (_mapped_labors across all pending kinds) let an
    # idle holder of the OTHER kind count as able and block the
    # suspend for this kind, and let a holder of the other kind
    # be suspended for a job he cannot take — with two mapped
    # kinds pending at once (the common case since the
    # workshop-construction-labors-map track) that was the
    # corner, not the contract.
    _pending_kinds: list[tuple[Any, str | None,
                               tuple[str, ...] | None]] = []
    _any_unmapped = False
    _holder_note_parts: list[str] = []
    for _job in pending:
        _building = _workshop_at_center(buildings, _job.get("pos"))
        _subtype = (_building.get("subtype")
                    if isinstance(_building, dict) else None)
        _kind = (_subtype_map.get(_subtype)
                 if isinstance(_subtype, str) else None)
        _labors = _map.get(_kind) if _kind is not None else None
        if not _labors:
            _any_unmapped = True
            _pending_kinds.append((_job.get("id"), _kind, None))
        else:
            _pending_kinds.append((_job.get("id"), _kind,
                                   tuple(_labors)))
            _holder_note_parts.append(
                f"{_kind} needs {' / '.join(_labors)}")
    _holder_note = ""
    if pending and not _any_unmapped:
        _holder_note = (
            " — holder-first: " + "; ".join(_holder_note_parts)
            + "; only a holder can claim the job, so only a "
            "holder's job is suspended")

    def _able_for(citizen: dict,
                  labors: tuple[str, ...] | None) -> bool:
        if labors is None:
            return True
        held = citizen.get("labors")
        if not isinstance(held, list):
            return False
        return any(lab in held for lab in labors)

    # Per-job idle coverage: a pending job is covered when an
    # idle sane citizen is able for THAT job — he takes it at
    # the next boundary, so nothing is suspended for it. An idle
    # holder of the OTHER pending kind does not cover this job.
    # VG-55: any idle dwarf takes an unmapped kind's build — the
    # labor does not gate uptake there — so "able" is any sane
    # citizen for an unmapped job; for a mapped kind it is the
    # own-labor holder, and an idle non-holder does not count.
    _covered: set[int] = set()
    for _idx, (_jid, _kind, _labors) in enumerate(_pending_kinds):
        for citizen in citizens:
            if not isinstance(citizen, dict):
                continue
            if _is_mood_insane(citizen):
                continue
            if citizen.get("job") is None and _able_for(citizen,
                                                        _labors):
                _covered.add(_idx)
                break
    out: list[dict[str, Any]] = []
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        uid = citizen.get("id")
        if not isinstance(uid, int) or isinstance(uid, bool):
            continue
        if _is_mood_insane(citizen):
            continue
        name = citizen.get("name")
        name = name if isinstance(name, str) and name else f"#{uid}"
        if uid in suspended:
            # Resume path: jobs of ours are pending for this
            # dwarf. Once no construction is pending, resume ALL
            # of them (one decision per job id — VG-35: no
            # suspended job may be lost); a job that vanished is
            # skipped here and pruned by the Planner instead —
            # as is a job that is present but not suspended
            # (the prune drops it before decide() runs, so a
            # rewound job never reaches this branch).
            # While a construction is still pending there is no
            # resume — fall through to the suspend branch below,
            # so a NEW job the dwarf took at the last boundary
            # gets suspended too (VG-35 re-suspension).
            ours = sorted(j for j in suspended[uid]
                          if j in job_by_id)
            if not pending:
                for job_id in ours:
                    job = job_by_id[job_id]
                    job_type = job.get("type")
                    job_type = (job_type if isinstance(job_type, str)
                                else "job")
                    out.append({
                        "priority": 2, "domain": "needs",
                        "decision": (f"resume {job_type} for {name} "
                                     "(construction done)"),
                        "reason": (f"the pending workshop "
                                   f"construction cleared, so "
                                   f"{name}'s suspended {job_type} "
                                   f"job {job_id} can run again — "
                                   f"resume it so he picks up "
                                   f"where he left off"),
                        "action": "resume_job",
                        "kwargs": {"job_id": job_id, "unit": uid},
                        "goal_key":
                            f"needs:construction-resume:{uid}"})
                continue
            # Pending is non-empty here: fall through to the
            # suspend branch below (re-suspension).
        elif not pending:
            continue  # no workshop construction pending: nothing
            # to suspend for, and no resume is owed either
        if uid in eat_map:
            continue  # suspended for a meal (rule 1e): the eat
            # rule owns that suspension and its resume
        # Per-kind suspend: only the pending jobs this citizen
        # is able for AND that no idle able citizen covers
        # justify a suspend. A holder of the other pending
        # kind's labor only is never suspended for this job, and
        # an idle holder of the other kind never blocks the
        # suspend for this one — each kind's gate is its own.
        _uncovered = [_idx for _idx, (_jid, _kind, _labors)
                      in enumerate(_pending_kinds)
                      if _idx not in _covered
                      and _able_for(citizen, _labors)]
        if not _uncovered:
            continue  # cannot take any uncovered pending
            # construction: for a mapped kind only the own-labor
            # holder can claim it, so suspending this dwarf's job
            # cannot create a boundary that builds anything; and
            # every job he could take already has an idle able
            # dwarf to take it
        current = citizen.get("job")
        if not isinstance(current, dict):
            continue  # idle: the game assigns the construction
            # job at the next boundary on its own
        job_type = current.get("type")
        if job_type in NEED_JOB_TYPES:
            continue  # a need job is never suspended, even if a
            # future edit adds its type to EAT_SUSPENDABLE_JOBS
        if job_type in EAT_NEVER_SUSPEND_JOBS:
            continue  # a hospital job is never suspended either:
            # the patient it serves may die while it is suspended
            # (VG-29) — same guard shape as the need jobs above
        if job_type not in EAT_SUSPENDABLE_JOBS:
            continue
        job_id = current.get("id")
        if not isinstance(job_id, int) or isinstance(job_id, bool):
            continue
        if job_id in suspended.get(uid, set()):
            continue  # already suspended by us: the dwarf is not
            # on it any more, so there is nothing to suspend
        current_record = job_by_id.get(job_id)
        if current_record is not None \
                and current_record.get("suspend") is True:
            continue  # already suspended (by us or the game):
            # suspending again is a no-op that would double-record
        pending_ids = ", ".join(str(_pending_kinds[i][0])
                                for i in _uncovered)
        out.append({
            "priority": 2, "domain": "needs",
            "decision": (f"suspend {job_type} so {name} can build"),
            "reason": (f"a workshop construction job "
                       f"({pending_ids}) is pending unworked and "
                       f"no sane citizen able to take it is idle — "
                       f"{name} "
                       f"is mid-{job_type} "
                       f"job {job_id}, a long job the game never "
                       f"preempts (VG-34: workshop #22 sat "
                       f"unbuilt ~16,000 ticks across a "
                       f"PickupEquipment job; VG-35: a new long "
                       f"job taken at the created boundary is "
                       f"suspended again) — suspend it so he "
                       f"goes idle and takes the construction job"
                       f"{_holder_note}"),
            "action": "suspend_job",
            "kwargs": {"job_id": job_id, "unit": uid},
            "goal_key": f"needs:construction-suspend:{uid}"})
    return out


def _ghost_text(name: str, summary: Any) -> str:
    """The ghost attention text, naming the prerequisite chain
    instead of assuming the mason's workshop exists (audit #11).

    The facts come from the ``summary`` the caller already has
    (planner state_summary shape — the same ``buildings`` /
    ``stone`` slab.next_slab_step reads, so no new probe): a
    Masons workshop present keeps the engrave-and-place form;
    none present names the build, and stone 0 names the dig
    first. Unknown workshop presence (no buildings list, or the
    buildings section missing — ``has_buildings`` False) or an
    unknown stone level falls back to the old text / a build
    naming its 1-stone need, never a guessed stock. Kept short:
    the item competes for the 8-item attention cap.
    """
    _base = (f"GHOST: {name} is haunting the fort. Engrave and "
             f"place a memorial slab for them at the mason's "
             f"workshop to lay them to rest.")
    if not isinstance(summary, dict):
        return _base
    buildings = summary.get("buildings")
    if not isinstance(buildings, list):
        return _base
    if summary.get("has_buildings", True) is not True:
        return _base
    for b in buildings:
        if isinstance(b, dict) and b.get("type") == "Workshop" \
                and b.get("subtype") == "Masons":
            return _base
    stone = summary.get("stone")
    if isinstance(stone, int) and not isinstance(stone, bool):
        if stone < 1:
            return (f"GHOST: {name} is haunting the fort. No "
                    f"mason's workshop and no stone — dig stone "
                    f"first, then build a mason's workshop so a "
                    f"memorial slab can be made to lay them to "
                    f"rest.")
        return (f"GHOST: {name} is haunting the fort. No mason's "
                f"workshop — build one first (stone in stock), "
                f"then make and engrave a memorial slab to lay "
                f"them to rest.")
    return (f"GHOST: {name} is haunting the fort. No mason's "
            f"workshop — build one first (it needs 1 stone), "
            f"then make and engrave a memorial slab to lay them "
            f"to rest.")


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
    come from ``trends`` (the Store's current values), not from it
    — except the ghost item, which reads ``summary``'s buildings
    and stone for the slab prerequisite chain (audit #11).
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
                _insane = _is_mood_insane(_sole)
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
        # M8 (error surfacing): reconcile the distress with
        # the drink stock in the item itself — thirsty
        # citizens + drink in stock is transient, thirsty +
        # drink 0 is structural (brew). The level comes from
        # the parsed trends (the same numbers the trend items
        # above render); an unknown level renders no clause.
        _drink_level = (trends.get("drink") or {}).get("level")
        _clause = distress_drink_clause(distressed, _drink_level)
        _text = (f"{len(sig)} citizen(s) past a distress line: "
                 f"{shown} — check drink/food stocks first "
                 f"(the usual cause).")
        if _clause:
            _text += f" {_clause}."
        items.append({
            "priority": 2, "kind": "distress",
            "text": _text,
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
                "text": _ghost_text(name, summary),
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
    """The wounded-dwarf need mapped onto R2-11 (wired: the
    daemon calls hospital.hospital_summary(state) once per tick
    and passes this step to the planner, rule 2e).

    ``hospital`` is the shape hospital.hospital_summary(state)
    returns on the R2-11 branch: {"triage": {"needs_hospital":
    bool, ...}, "hospital": {"hospital_present": bool, ...},
    "staffing": {"gaps": [...]}, "supplies": {"short": bool}}.
    Returns the single next planner step as a plain decision dict,
    or None when there is nothing wounded or the summary is absent
    / malformed (unknown is never read as "no hospital needed").
    Order: hospital zone first (no zone, no treatment), then
    the bed inside the zone (a zone with no bed treats
    nobody), then staffing (diagnosis cannot wait on a
    table item being made — live 2026-12-14: no accessible
    TABLE item held the whole chain), then table/chest;
    traction bench is named
    in the summary but does not block, it is only for
    compound fractures and has no queue_job spec yet), then
    staffing gaps (no diagnostician, no treatment), then
    supplies. A surgery proposal is NEVER auto-queued here:
    R2-11 marks it requires_model_decision, so it surfaces
    to the model instead. Triage decides who is a patient:
    a wounded citizen the game requests no healthcare for
    (syndrome wounds, every rq_* flag false, live
    2026-12-14) is not a patient and fires no step.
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
    total = triage.get("total")
    if type(total) is int and total == 0:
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
    if hosp.get("hospital_present") is True:
        missing = hosp.get("missing")
        if isinstance(missing, list):
            kind_for = {"bed": "Bed", "table": "Table",
                        "chest": "Chest"}
            for name in ("bed",):
                if name in missing:
                    return {
                        "priority": 2, "domain": "needs",
                        "decision": (
                            f"furnish the hospital "
                            f"(build a {kind_for[name]} in "
                            f"the hospital zone)"),
                        "reason": (
                            f"{len(patients)} wounded "
                            f"citizen(s); hospital zone "
                            f"exists but has no {name} — "
                            f"patients cannot be treated "
                            f"in an unfurnished zone"),
                        "action": "build_furniture",
                        "kwargs": {"kind": kind_for[name]},
                        "goal_key":
                            f"needs:hospital:furniture:{name}"}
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
    if hosp.get("hospital_present") is True:
        missing = hosp.get("missing")
        if isinstance(missing, list):
            kind_for = {"table": "Table", "chest": "Chest"}
            for name in ("table", "chest"):
                if name in missing:
                    return {
                        "priority": 2, "domain": "needs",
                        "decision": (
                            f"furnish the hospital "
                            f"(build a {kind_for[name]} in "
                            f"the hospital zone)"),
                        "reason": (
                            f"{len(patients)} wounded "
                            f"citizen(s); hospital zone "
                            f"exists but has no {name}"),
                        "action": "build_furniture",
                        "kwargs": {"kind": kind_for[name]},
                        "goal_key":
                            f"needs:hospital:furniture:{name}"}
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


# ----------------------------------------------------------------------
# Survival escalation (2026-12-04, survival-escalation track).
#
# Live S2 evidence (2026-12-04): Fikod Mistêmseng died of thirst
# (Store diagnosis, thirst counter 65190) while drink sat at
# 85–94 in stock — an insane dwarf who does not drink, not a
# supply failure ("no drink available" is the diagnosis's fixed
# phrasing at thirst >= 20000, not a stock claim). Food fell
# 64 -> 38 -> 34 over two days with 22 of 24 dwarves idle, and
# the model noticed problems in the diary but did not chain a
# multi-step plan. The rule engine already has the survival
# answers (levels, trends, death rule 2d, eat boundary); on LLM
# ticks it never runs, and the snapshot's P1/P2 attention items
# are skimmable. So the harness does two things the snapshot
# alone cannot: it puts the survival need in a P0 block the
# model cannot skim past (survival_block_text, rendered first
# by the assembler), and when the model keeps ignoring it, it
# takes the one survival step itself (the ladder in
# planner.tick, driven by the helpers below). The model stays
# the decider for everything else; the ladder is bounded to one
# survival action per tick, only while the need persists, and
# every takeover is journaled with fallback_reason
# "survival_escalation".
# ----------------------------------------------------------------------


def _citizen_counters(citizen: Any) -> tuple[Any, Any]:
    """A citizen's (thirst, hunger) counters, or (None, None)
    when the record is malformed. Bools are not ints here, as
    everywhere else in this module."""
    if not isinstance(citizen, dict):
        return None, None
    counters = citizen.get("counters")
    if not isinstance(counters, dict):
        return None, None

    def _n(key: str) -> Optional[int]:
        v = counters.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) \
            else None
    return _n("thirst"), _n("hunger")


def dying_citizens(citizens: Any) -> list[dict[str, Any]]:
    """Citizens past a distress line (planner._distressed's
    lines: thirst >= 30000, hunger >= 50000), with their exact
    counters. Each row is {id, name, thirst, hunger, insane} —
    thirst/hunger None when that counter is unreadable (the
    other half can still fire the row). A malformed citizen list
    reads as no dying dwarves, never a raise: unknown is never
    read as dying, and the P0 item must never fire on a guessed
    counter. ``insane`` is the canonical mood check
    (moods.is_insane, top-level import — moods imports nothing
    from the harness, so no cycle); a record whose mood cannot
    be read is sane here, the same fail-open as _is_mood_insane
    itself."""
    if not isinstance(citizens, list):
        return []
    out: list[dict[str, Any]] = []
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        thirst, hunger = _citizen_counters(citizen)
        if not ((isinstance(thirst, int)
                 and thirst >= DISTRESS_THIRST)
                or (isinstance(hunger, int)
                    and hunger >= DISTRESS_HUNGER)):
            continue
        uid = citizen.get("id")
        name = citizen.get("name")
        out.append({
            "id": uid if isinstance(uid, int)
            and not isinstance(uid, bool) else None,
            "name": name if isinstance(name, str) and name
            else None,
            "thirst": thirst, "hunger": hunger,
            "insane": _is_mood_insane(citizen)})
    return out


def stuck_hungry_citizens(citizens: Any, jobs: Any,
                          eat_now: Any) -> list[dict[str, Any]]:
    """Citizens the eat-suspend rung would act on (the rung's
    full trigger, not just its hunger line): sane, hunger at or
    above HUNGER_EAT_SUSPEND, mid-suspendable long job
    (EAT_SUSPENDABLE_JOBS), with food in stock to eat — the
    suspend branch of eat_boundary_actions, minus the
    Planner's resume bookkeeping (a job already suspended is
    read off the world jobs list's ``suspend`` flag instead).
    Each row is {id, name, hunger, job_type, job_id} — the
    numbers the SURVIVAL block names so the model can take the
    rung's step itself (action suspend_job, job_id, unit).

    Why this shape, not the bare 30,000 line (block-rung
    decision, 2026-12-05): hunger alone trips constantly —
    the game fires Eat at ~39,726, so every dwarf spends
    ~9,726 ticks (~24% of each meal cycle) above 30,000 while
    perfectly healthy, and a 30,000 block line would be
    present on nearly every tick of every fort. The
    conjunction (past the rung line AND mid-long-job) is the
    rare configuration that killed Logem (VG-18/VG-29), and
    it is exactly what the ladder fires on — so the block and
    the ladder agree on the need by construction, and the
    50,000 starving line keeps meaning starving. The rung
    itself stays at 30,000: raising it to 50,000 would let a
    ~14,000-tick GatherPlants job run a dwarf to ~64,000,
    past the live hunger-death range (54–58,000), and past
    the game's own Eat boundary while still mid-job.

    Guards mirror the rule: an insane dwarf is skipped (he
    will not eat — VG-14), an idle dwarf is skipped (the Eat
    check fires on its own), a need job (Eat/Drink/Drink2/
    Sleep) or a never-suspend hospital job is skipped even
    though the allowlist already excludes them (the rule's
    defense-in-depth), a citizen with no food in stock is
    skipped (suspending gains no meal), and a malformed
    record abstains. A missing/non-bool ``suspend`` flag
    reads as not suspended: the flag is a second source (the
    rule reads the Planner's map), and showing a genuinely
    stuck dwarf beats hiding one — suspending an
    already-suspended job is a harmless verified no-op, while
    a hidden stuck dwarf is the failure this exists to fix.
    """
    if not isinstance(citizens, list):
        return []
    food = (eat_now if isinstance(eat_now, int)
            and not isinstance(eat_now, bool) else 0)
    if food <= 0:
        return []
    suspended_ids: set[int] = set()
    if isinstance(jobs, list):
        for job in jobs:
            if not isinstance(job, dict):
                continue
            jid = job.get("id")
            if (isinstance(jid, int) and not isinstance(jid, bool)
                    and job.get("suspend") is True):
                suspended_ids.add(jid)
    out: list[dict[str, Any]] = []
    for citizen in citizens:
        if not isinstance(citizen, dict):
            continue
        uid = citizen.get("id")
        if not isinstance(uid, int) or isinstance(uid, bool):
            continue
        if _is_mood_insane(citizen):
            continue
        _, hunger = _citizen_counters(citizen)
        if not isinstance(hunger, int) \
                or hunger < HUNGER_EAT_SUSPEND:
            continue
        current = citizen.get("job")
        if not isinstance(current, dict):
            continue  # idle: the Eat check fires on its own
        job_type = current.get("type")
        if job_type in NEED_JOB_TYPES:
            continue  # a need job is never suspended, even if a
            # future edit adds its type to EAT_SUSPENDABLE_JOBS
        if job_type in EAT_NEVER_SUSPEND_JOBS:
            continue  # a hospital job is never suspended either:
            # the patient it serves may die while it is suspended
            # (VG-29) — same guard shape as the need jobs above
        if job_type not in EAT_SUSPENDABLE_JOBS:
            continue
        job_id = current.get("id")
        if not isinstance(job_id, int) or isinstance(job_id, bool):
            continue
        if job_id in suspended_ids:
            continue  # already suspended: he is idle and will eat
        name = citizen.get("name")
        out.append({
            "id": uid,
            "name": name if isinstance(name, str) and name else None,
            "hunger": hunger,
            "job_type": job_type,
            "job_id": job_id})
    return out


def rule_survival_family(goal_key: Any) -> Optional[str]:
    """The need family of a rule goal key: "drink"/"food" (the
    supply needs), "eat"/"thirst" (the boundary suspend/resume
    needs — freeing one stuck dwarf, credited only by an
    exact-target or landed boundary step, never by supply
    work), "both" (a step that serves either supply need — the
    gather labors), or None when the key is not a survival
    need. A malformed key reads as None, never a guessed
    family."""
    if not isinstance(goal_key, str) or not goal_key:
        return None
    if goal_key.startswith("drink:"):
        return "drink"
    if goal_key.startswith("food:"):
        return "food"
    if goal_key.startswith(("labor:BREWER:",)):
        return "drink"
    if goal_key.startswith(("labor:COOK:", "labor:MILK:",
                            "labor:BUTCHER:")):
        return "food"
    if goal_key.startswith(("labor:HERBALIST:", "labor:PLANT:")):
        return "both"
    # The boundary suspend/resume needs are their OWN families,
    # not the supply families: cooking/gathering more food does
    # not free the specific dwarf stuck mid-long-job, and
    # brewing does not free the thirsty one. Live decisions
    # 698-701: the model's improvised eat suspends failed, it
    # then cooked/gathered, each landed food step credited the
    # "food" family and reset the ladder counter, and the
    # deterministic eat-suspend never took over while the
    # dwarves stayed on their gather jobs at hunger ~39k. Only
    # an exact-target suspend/resume (the planner's exact-target
    # check) or a landed needs:eat-/needs:drink- step addresses
    # these families.
    if goal_key.startswith(("needs:eat-suspend:",
                            "needs:eat-resume:")):
        return "eat"
    if goal_key.startswith(("needs:drink-suspend:",
                            "needs:drink-resume:")):
        return "thirst"
    return None


def family_addressed(family: Optional[str],
                     model_families: Any) -> bool:
    """True when the model's families cover a rule need's
    family: an exact match, a "both" model step (gather serves
    either supply need), or a "both" need (gather labors)
    covered by a supply step. Boundary families ("eat"/
    "thirst") are covered only by an exact match — supply work
    does not free a stuck dwarf, and a boundary suspend does
    not staff a gather labor. A None family is never addressed
    — the model cannot have addressed a need that has no
    family. Malformed model_families reads as empty."""
    if family is None:
        return False
    if not isinstance(model_families, (set, frozenset)):
        return False
    if family in model_families:
        return True
    if "both" in model_families and family in ("drink", "food"):
        return True
    if family == "both" and model_families & {
            "food", "drink", "both"}:
        return True
    return False


def _decision_fields(decision: Any) -> tuple[Any, Any, Any]:
    """(action, kwargs, goal_key) off a Decision or a plain
    dict, or (None, {}, None) when the shape is unreadable.
    The model decider's decisions are Decision objects; tests
    and the rule side may pass dicts — both read here."""
    if isinstance(decision, dict):
        return (decision.get("action"),
                decision.get("kwargs") if isinstance(
                    decision.get("kwargs"), dict) else {},
                decision.get("goal_key"))
    action = getattr(decision, "action", None)
    kwargs = getattr(decision, "kwargs", None)
    kwargs = kwargs if isinstance(kwargs, dict) else {}
    return action, kwargs, getattr(decision, "goal_key", None)


def model_survival_families(decisions: Any) -> set[str]:
    """The need families the model's decisions address, by the
    ACTION (never the goal_key — the decider derives a digest
    goal_key when the model omits one, so a model brew carries
    no "drink:brew" key to match on). queue_job brew, the
    composed survival tasks (task:brew / task:stock_drink are
    drink, task:cook is food, task:gather / task:farm either —
    G6: a model that proposes the task has addressed the need
    exactly as the raw action would, and the ladder must not
    escalate a duplicate brew beside it),
    manager_order_create PrepareMeal, designate_gather (either
    need), a Still/Kitchen build, the survival labor enables,
    and an eat-boundary suspend/resume named as such. A
    queue_job cook addresses nothing: a direct PrepareMeal job
    produces nothing (live 2026-12-04). Anything else — a
    kitchen exclusion, a production build, a bare suspend_job
    with no eat key — addresses nothing: the fail-closed
    direction is to keep counting the ignored need and let the
    ladder fire, not to credit the model for an ambiguous step.
    This is the PROPOSAL side only (what the model tried):
    whether a proposal counts as addressing the need is judged
    by its landing in the planner (2026-12-05), never here.
    """
    families: set[str] = set()
    if not isinstance(decisions, (list, tuple)):
        return families
    for decision in decisions:
        action, kwargs, goal_key = _decision_fields(decision)
        if action == "queue_job":
            job = kwargs.get("job")
            if job == "brew":
                families.add("drink")
            elif job in ("milk_creature",
                         "slaughter_animal",
                         "prepare_raw_fish", "make_nest_box",
                         "make_potash_from_ash"):
                families.add("food")
            # queue_job cook is NOT credited: a direct PrepareMeal
            # job runs its timer and vanishes producing nothing
            # (live 2026-12-04), so a model cook that goes
            # through queue_job has not addressed the food need —
            # the ladder must still fire its own manager-order
            # cook instead of standing down.
        elif action == "manager_order_create":
            # The cook route: a PrepareMeal manager order is the
            # meal the fort needs (live 2026-12-04).
            if kwargs.get("job_type") in (
                    "PrepareMeal", "MakePotashFromLye",
                    "MakeCheese"):
                families.add("food")
        elif action == "designate_gather":
            families.add("both")
        elif action in ("mark_slaughter", "assign_pasture",
                        "set_fertilize", "forbid_clutch"):
            families.add("food")
        elif action == "create_zone":
            if kwargs.get("zone_type") == "pen_pasture":
                families.add("food")
        elif action == "build_workshop":
            kind = kwargs.get("kind")
            kind = kind.lower() if isinstance(kind, str) else ""
            if kind == "still":
                families.add("drink")
            elif kind in ("kitchen", "butcher", "farmers",
                          "fishery"):
                families.add("food")
        elif action == "labor_toggle":
            labor = kwargs.get("labor")
            if labor == "BREWER":
                families.add("drink")
            elif labor in ("COOK", "MILK", "MAKE_CHEESE",
                           "BUTCHER", "FISH",
                           "CLEAN_FISH"):
                families.add("food")
            elif labor in ("HERBALIST", "PLANT"):
                families.add("both")
        elif action in ("task:brew", "task:stock_drink"):
            families.add("drink")
        elif action == "task:cook":
            families.add("food")
        elif action in ("task:gather", "task:farm"):
            families.add("both")
        elif action in ("suspend_job", "resume_job"):
            # Boundary steps credit only their own family (see
            # rule_survival_family): an eat suspend is not a
            # food-supply step, a drink suspend is not a brew.
            if isinstance(goal_key, str) and goal_key.startswith(
                    "needs:eat-"):
                families.add("eat")
            elif isinstance(goal_key, str) \
                    and goal_key.startswith("needs:drink-"):
                families.add("thirst")
    return families


def is_escalation_candidate(decision: Any) -> bool:
    """True when a rule decision is a step the ladder may take
    over: its goal_key is in ESCALATION_CANDIDATE_GOAL_KEYS or
    under one of the ESCALATION_CANDIDATE_PREFIXES. A malformed
    decision reads as not a candidate — the ladder never takes
    over a step it cannot name."""
    _, _, goal_key = _decision_fields(decision)
    if not isinstance(goal_key, str) or not goal_key:
        return False
    if goal_key.endswith(":held"):
        # A held log names a missing prerequisite; injecting it
        # would journal a note, not take a step.
        return False
    if goal_key in ESCALATION_CANDIDATE_GOAL_KEYS:
        return True
    return goal_key.startswith(ESCALATION_CANDIDATE_PREFIXES)


def survival_immediate(citizens: Any, death_needs: Any) -> bool:
    """True when the need is immediate — no patience budget:
    a citizen at or past a dying line (thirst/hunger >= 50000),
    or a recent diagnosed thirst/hunger death (the
    recent_death_needs counts: a death means the chain already
    failed once while a dwarf was dying of it). Malformed input
    reads as not immediate, never a guessed emergency."""
    if isinstance(citizens, list):
        for citizen in citizens:
            thirst, hunger = _citizen_counters(citizen)
            if ((isinstance(thirst, int)
                 and thirst >= DYING_THIRST)
                    or (isinstance(hunger, int)
                        and hunger >= DYING_HUNGER)):
                return True
    if isinstance(death_needs, dict):
        for key in ("thirst", "hunger"):
            v = death_needs.get(key)
            if isinstance(v, int) and not isinstance(v, bool) \
                    and v > 0:
                return True
    return False


def survival_block_text(summary: Any, trends: Any,
                        distressed: Any, death_needs: Any,
                        suggestion: Optional[str]) -> Optional[str]:
    """The SURVIVAL block: the one survival need the model must
    answer first, as plain text for the top of the snapshot.

    Fires when a citizen is past a distress line, when drink or
    eat-now is at/below critical (5), when a stock's trend says
    7 days or fewer left, when a recent diagnosed thirst /
    hunger death is on the record, or when a citizen is stuck
    hungry (stuck_hungry_citizens: past the 30,000 eat-suspend
    line AND mid-suspendable long job, with food in stock) —
    the rung's full trigger, so the block and the ladder agree
    on the need on the same tick. The hunger line alone is NOT
    a trigger: every dwarf spends ~24% of each meal cycle
    above 30,000 while healthy (Eat fires at ~39,726). Nothing
    fires on unknown state: a missing stock, a missing trend,
    or a malformed summary reads as no block, never a guessed
    emergency.

    ``summary`` is the planner _summary shape, ``trends`` the
    Store trend dict (re-parsed here), ``distressed`` the
    planner._distressed list, ``death_needs`` the
    recent_death_needs counts, ``suggestion`` the assembler's
    one suggested action (or None when there is none). The block
    names the dying dwarves with their exact counters and —
    the Fikod correction — says plainly when an insane dwarf
    will not be saved by brewing, so the model does not misread
    a breaking-dwarf death as a supply failure and does not
    brew at a fort that already has drink. When the last living
    citizen is insane, the block says so and names the slab
    route instead of demanding food or drink no dwarf will
    take (the planner rule 1d2 gate, in snapshot words).
    """
    if not isinstance(summary, dict):
        return None
    trends = parse_trends(trends)
    citizens = summary.get("citizen_list")
    dying = dying_citizens(citizens)
    drink = summary.get("drink")
    drink = drink if isinstance(drink, int) \
        and not isinstance(drink, bool) else None
    eat_now = summary.get("eat_now")
    eat_now = eat_now if isinstance(eat_now, int) \
        and not isinstance(eat_now, bool) else None
    stuck = stuck_hungry_citizens(
        citizens, summary.get("jobs"), eat_now)
    n_citizens = summary.get("citizens")
    n_citizens = n_citizens if isinstance(n_citizens, int) \
        and not isinstance(n_citizens, bool) else None
    drink_days = (trends.get("drink") or {}).get("days_left")
    food_days = (trends.get("food") or {}).get("days_left")
    deaths = False
    if isinstance(death_needs, dict):
        for key in ("thirst", "hunger"):
            v = death_needs.get(key)
            if isinstance(v, int) and not isinstance(v, bool) \
                    and v > 0:
                deaths = True
    critical_stock = (
        (drink is not None and drink <= 5)
        or (eat_now is not None and eat_now <= 5))
    critical_trend = (
        (isinstance(drink_days, (int, float))
         and drink_days <= 7.0)
        or (isinstance(food_days, (int, float))
            and food_days <= 7.0))
    if not dying and not stuck and not critical_stock \
            and not critical_trend and not deaths:
        return None
    # Last dwarf insane: no supply step can save him, and the
    # block must not demand one (rule 1d2) — whether or not he
    # is past a distress line yet. The slab route is the only
    # lever; name it and stop.
    if n_citizens == 1 and isinstance(citizens, list) \
            and len(citizens) == 1:
        _sole = citizens[0]
        if isinstance(_sole, dict) and _is_mood_insane(_sole):
            _name = _sole.get("name")
            _name = _name if isinstance(_name, str) and _name \
                else "the last dwarf"
            return (
                "SURVIVAL — ACT FIRST, before anything else this "
                f"tick: {_name} is the last living citizen and "
                "insane — he will not eat or drink, so no brew, "
                "cook, or gather can save him. The only levers "
                "are memorial slabs for the ghosts, or new "
                "migrants. Do not queue food or drink for him.")
    lines = ["SURVIVAL — ACT FIRST, before anything else this "
             "tick:"]
    for d in dying[:3]:
        name = d["name"] or (f"unit {d['id']}"
                             if d["id"] is not None else "a dwarf")
        if (isinstance(d["thirst"], int)
                and d["thirst"] >= DISTRESS_THIRST):
            lines.append(
                f"  {name} is dying of thirst (thirst "
                f"{d['thirst']})"
                + (" — raving/melancholy: insane dwarves do not "
                   "drink reliably even with drink in stock, so "
                   "brewing will not save him; it keeps the "
                   "other dwarves alive."
                   if d["insane"] else
                   " — he will drink if drink is in stock."))
        if (isinstance(d["hunger"], int)
                and d["hunger"] >= DISTRESS_HUNGER):
            lines.append(
                f"  {name} is starving (hunger {d['hunger']})"
                + (" — insane: he will not eat, so cooking will "
                   "not save him; it keeps the other dwarves "
                   "alive."
                   if d["insane"] else
                   " — he will eat if food is in stock."))
    if len(dying) > 3:
        lines.append(f"  (+{len(dying) - 3} more dwarves past a "
                     f"distress line)")
    for d in stuck[:3]:
        name = d["name"] or (f"unit {d['id']}"
                             if d["id"] is not None else "a dwarf")
        lines.append(
            f"  {name} is hungry (hunger {d['hunger']}) and stuck "
            f"mid-{d['job_type']} job {d['job_id']} — Eat never "
            f"preempts a long job, so he will not eat until it "
            f"ends; suspend the job (action suspend_job, job_id "
            f"{d['job_id']}, unit {d['id']}) so he can eat "
            f"({eat_now} edible units in stock).")
    if len(stuck) > 3:
        lines.append(f"  (+{len(stuck) - 3} more dwarves hungry and "
                     f"stuck mid-job)")
    if drink is not None and drink <= 5:
        lines.append(f"  Drink is CRITICAL: {drink}u left.")
    if eat_now is not None and eat_now <= 5:
        lines.append(f"  Edible food is CRITICAL: {eat_now}u left.")
    if isinstance(drink_days, (int, float)) \
            and drink_days <= 7.0:
        level = (trends.get("drink") or {}).get("level")
        level_txt = (f"{level:.0f}u" if isinstance(
            level, (int, float)) else "unknown stock")
        lines.append(f"  Drink runs out in {drink_days:.1f} days "
                     f"({level_txt} left at the current burn "
                     f"rate).")
    if isinstance(food_days, (int, float)) and food_days <= 7.0:
        level = (trends.get("food") or {}).get("level")
        level_txt = (f"{level:.0f}u" if isinstance(
            level, (int, float)) else "unknown stock")
        lines.append(f"  Food runs out in {food_days:.1f} days "
                     f"({level_txt} left at the current burn "
                     f"rate).")
    if deaths:
        if isinstance(death_needs, dict):
            thirst_n = death_needs.get("thirst")
            hunger_n = death_needs.get("hunger")
        else:
            thirst_n = hunger_n = None
        kinds = []
        if isinstance(thirst_n, int) and thirst_n > 0:
            kinds.append("thirst")
        if isinstance(hunger_n, int) and hunger_n > 0:
            kinds.append("hunger")
        lines.append(
            "  A dwarf died of "
            + (" and ".join(kinds) if kinds else "thirst/hunger")
            + " recently (Store diagnosis — the supply chain "
            "failed while a dwarf was dying of it).")
    stuck_only = (bool(stuck) and not dying and not critical_stock
                  and not critical_trend and not deaths)
    if stuck_only:
        _first = stuck[0]
        _name = _first["name"] or (
            f"unit {_first['id']}" if _first["id"] is not None
            else "a dwarf")
        lines.append(
            f"  DO THIS FIRST: action suspend_job, job_id "
            f"{_first['job_id']}, unit {_first['id']} — suspend "
            f"{_name}'s {_first['job_type']} job "
            f"{_first['job_id']} so he can eat.")
    elif suggestion:
        lines.append(f"  DO THIS FIRST: {suggestion}")
    else:
        lines.append(
            "  DO THIS FIRST: no survival action was suggested — "
            "check the Stocks/Buildings sections for the blocker "
            "(no still, no brewable plants, no gather box).")
    return "\n".join(lines)

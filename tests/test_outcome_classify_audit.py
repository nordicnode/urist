"""Outcome classification completeness audit (2026-12-13).

Live trigger (proof/brew-warn-priority/PROOF.md): the outcome
ladder's own escalation gather carries goal_key
"outcome:drink:gather", which classify read as FOOD gather
(the goal does not start with "drink") — its expectation
judged eat_now, a brewable-only yield false-failed it, the
food gather route got banned, and the drink gather route was
never verified or banned. The audit found the same shape in
outcome:drink:farm and outcome:drink:barrels (carpenter
build), kitchen:buffer:gather, capitalised workshop kinds,
task:make_barrel / task:stock_drink, manager-order
MakeBarrel, slaughter/mark_slaughter, still/kitchen builds,
and metric mismatches (carpenter build judged on
total_barrels, fishery build + FISH labor on eat_now,
planting/labor enabling steps ban-dropped as repeats).

The completeness tests enumerate every action / job / task /
workshop kind / labor / manager job_type / planner goal_key
the planner and model can emit and require each to be either
classified or explicitly allowlisted with a reason — a new
survival action cannot silently fall out of classify again.
"""

import ast
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import outcome  # noqa: E402
from dfagent_harness.actions import (  # noqa: E402
    ACTIONS, JOB_SPECS, UNIT_LABORS, WORKSHOP_CATALOG)
from dfagent_harness.daemon import TASK_DEFS  # noqa: E402
from dfagent_harness.outcome import OutcomeTracker  # noqa: E402
from dfagent_harness.planner import Decision, Journal, Planner  # noqa: E402

SRC = Path(__file__).resolve().parent.parent / "src"

# Actions with no survival route: non-survival work, policy /
# storage steps with no yield metric, and the animal routes
# with no ladder route (pasture — state-guarded by the animal
# planner). Every other catalog action must classify under
# some kwargs/goal probe below.
_NON_ROUTE_ACTIONS = frozenset({
    "appoint_noble", "assign_pasture", "build_depot",
    "activate_justice", "interrogate",  # R2-16 remainder4:
    # enabling/investigative, no ladder route
    "build_furniture", "build_lever", "build_pump", "build_trap",
    "build_wall", "build_well", "create_burrow",
    "create_stockpile", "create_zone", "deconstruct_building",
    "designate_jail",
    "designate_dig", "designate_engrave",
    "designate_smooth", "dig_to_completion",
    "ensure_manager_office", "link_lever", "lock_door",
    "mark_gelding",  # R2-21 remainder: enabling, no route
    # R2-21 remainder2: training/cage/clutch are enabling,
    # state-guarded by the animal planner, no ladder route.
    "assign_training", "assign_cage", "unassign_cage",
    # R2-21 animal-history: restraint/work-animal are
    # enabling, state-guarded, no ladder route.
    "assign_restraint", "unassign_restraint",
    "assign_work_animal",
    "forbid_clutch",
    "manager_order_remove", "operate_pump", "pull_lever",
    "remove_wall", "resume_job", "retarget_burrow",
    "set_civilian_alert", "set_coffin_burial",
    "set_item_forbidden", "set_kitchen_exclusion", "suspend_job",
    "trade_buy", "trade_confirm", "trade_enter", "trade_leave",
    "trade_move_goods", "trade_request_trader", "trade_sell",
    "unassign_pasture", "unlock_door",
})

# queue_job jobs with no outcome route. "cook" is deliberate:
# a direct PrepareMeal job produces nothing (live 2026-12-04),
# so crediting it as the cook route would ban the manager
# order that works. "milk_creature" has no ladder route
# (state-guarded by the animal planner).
_NON_ROUTE_JOBS = frozenset({
    "cook",
    "engrave_slab", "make_craft", "milk_creature",
    "pull_lever", "shear_creature", # R2-21 remainder: eggs/geld/potash are state-guarded by
    # the animal/fertilizer planner, no ladder route (the
    # milk_creature precedent); set_fertilize itself
    # classifies to food/farm as an enabling step.
    "geld_animal", # R2-21 remainder3: lye is state-guarded by the
    # planner soap/fertilizer rules, no ladder route.
    })

_NON_ROUTE_TASKS = frozenset({
    "drain_flood", "engrave_slab",
    })

# Workshop kinds with no survival route ("farmers" is the milk
# route's shop — no ladder route, see milk_creature above;
# "carpenter" classifies only under a drink goal).
_NON_ROUTE_KINDS = frozenset()  # RR4-3: every kind classifies (survival or production workshops)

_CLASSIFIED_LABORS = {
    "BREWER": ("drink", "brew"), "BUTCHER": ("food", "butcher"),
    "CLEAN_FISH": ("food", "fish"), "COOK": ("food", "cook"),
    "FISH": ("food", "fish"), "HERBALIST": ("food", "gather"),
    "PLANT": ("food", "farm"),
}

# Manager-order job_types the planner/tasks/catalog emit.
_MANAGER_JOB_TYPES = {
    "PrepareMeal": ("food", "cook"),
    "MakeBarrel": ("drink", "barrels"),
    "SmeltOre": ("production", "bars"),
    "MakeWeapon": ("production", "weapons"),
    "MakeChain": ("production", "chains"),
    "MakeCage": ("production", "cages"),
}


def _probes():
    variants = [{}]
    variants += [{"job": j} for j in JOB_SPECS]
    variants += [{"kind": k} for k in WORKSHOP_CATALOG]
    variants += [{"kind": k.capitalize()}
                 for k in WORKSHOP_CATALOG]
    variants += [{"job_type": j} for j in _MANAGER_JOB_TYPES]
    variants += [{"labor": labor, "on": True}
                 for labor in UNIT_LABORS]
    variants += [{"zone_type": "pen_pasture"},
                 {"category": "food"}]
    goals = ["", "drink:x", "food:x", "outcome:drink:gather",
             "outcome:food:farm"]
    return variants, goals


class TestCompleteness(unittest.TestCase):
    def test_every_catalog_action_classified_or_allowlisted(self):
        variants, goals = _probes()
        classified = set()
        for action in ACTIONS:
            if any(outcome.classify(action, v, g)
                   for v in variants for g in goals):
                classified.add(action)
        self.assertEqual(classified | _NON_ROUTE_ACTIONS,
                         set(ACTIONS))
        self.assertFalse(classified & _NON_ROUTE_ACTIONS)

    def test_every_job_classified_or_allowlisted(self):
        classified = {j for j in JOB_SPECS
                      if outcome.classify(
                          "queue_job", {"job": j}, "")}
        self.assertEqual(classified | _NON_ROUTE_JOBS,
                         set(JOB_SPECS))
        self.assertFalse(classified & _NON_ROUTE_JOBS)

    def test_every_task_classified_or_allowlisted(self):
        classified = {t for t in TASK_DEFS
                      if outcome.classify(f"task:{t}", {}, "")}
        self.assertEqual(classified | _NON_ROUTE_TASKS,
                         set(TASK_DEFS))
        self.assertFalse(classified & _NON_ROUTE_TASKS)

    def test_every_workshop_kind_classified_or_allowlisted(self):
        classified = {
            k for k in WORKSHOP_CATALOG
            if outcome.classify("build_workshop", {"kind": k}, "")
            or outcome.classify("build_workshop", {"kind": k},
                                "drink:barrels")}
        self.assertEqual(classified | _NON_ROUTE_KINDS,
                         set(WORKSHOP_CATALOG))
        self.assertFalse(classified & _NON_ROUTE_KINDS)
        # Capitalised kinds (the catalog example is "Still")
        # classify exactly like the planner's lowercase rows.
        for kind in WORKSHOP_CATALOG:
            for goal in ("", "drink:barrels"):
                self.assertEqual(
                    outcome.classify("build_workshop",
                                     {"kind": kind.capitalize()},
                                     goal),
                    outcome.classify("build_workshop",
                                     {"kind": kind}, goal),
                    kind)

    def test_every_labor_classified_or_not(self):
        for labor in UNIT_LABORS:
            self.assertEqual(
                outcome.classify(
                    "labor_toggle",
                    {"labor": labor, "on": True}, ""),
                _CLASSIFIED_LABORS.get(labor), labor)
            # Turning a labor OFF is never a route step.
            self.assertIsNone(outcome.classify(
                "labor_toggle", {"labor": labor, "on": False}, ""))

    def test_manager_job_types(self):
        for job_type, route in _MANAGER_JOB_TYPES.items():
            self.assertEqual(
                outcome.classify("manager_order_create",
                                 {"job_type": job_type}, ""),
                route, job_type)

    def test_planner_goal_key_literals_name_their_need(self):
        # Every goal_key literal in src/: a food:/drink: key
        # must parse to that need (the outcome:drink:gather
        # shape is an f-string, pinned separately below).
        seen = set()
        for path in SRC.rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                value = None
                if isinstance(node, ast.keyword) \
                        and node.arg == "goal_key" \
                        and isinstance(node.value, ast.Constant):
                    value = node.value.value
                elif isinstance(node, ast.Dict):
                    for k, v in zip(node.keys, node.values):
                        if isinstance(k, ast.Constant) \
                                and k.value == "goal_key" \
                                and isinstance(v, ast.Constant):
                            value = v.value
                if isinstance(value, str):
                    seen.add(value)
        self.assertTrue(seen)
        for goal in seen:
            if goal.startswith(("food:", "drink:")):
                self.assertEqual(outcome.goal_need(goal),
                                 goal.split(":")[0], goal)
        self.assertIn("kitchen:buffer:gather", seen)
        self.assertEqual(
            outcome.goal_need("kitchen:buffer:gather"), "drink")

    def test_escalation_decisions_classify_to_own_route(self):
        # The canonical shape _outcome_route_decision emits per
        # ladder route (planner.py), goal outcome:<need>:<route>
        # — each must classify back to its own route, with an
        # honest metric, or the ladder bans/verifies the wrong
        # family (the live drink:gather bug).
        shapes = {
            ("food", "gather"): ("designate_gather",
                                 {"box": [1] * 6}),
            ("food", "cook"): ("manager_order_create",
                               {"job_type": "PrepareMeal"}),
            ("food", "butcher"): ("build_workshop",
                                  {"kind": "butcher"}),
            ("food", "fish"): ("build_workshop",
                               {"kind": "fishery"}),
            ("food", "farm"): ("build_farm_plot", {}),
            ("drink", "brew"): ("queue_job", {"job": "brew"}),
            ("drink", "barrels"): ("queue_job",
                                   {"job": "make_barrel"}),
            ("drink", "gather"): ("designate_gather",
                                  {"box": [1] * 6}),
            ("drink", "farm"): ("build_farm_plot", {}),
        }
        ladder_routes = {(need, route)
                         for need, ladder
                         in outcome.ROUTE_LADDERS.items()
                         for route in ladder}
        self.assertEqual(set(shapes), ladder_routes)
        for (need, route), (action, kwargs) in shapes.items():
            goal = f"outcome:{need}:{route}"
            self.assertEqual(
                outcome.classify(action, kwargs, goal),
                (need, route), goal)
            self.assertIn(
                outcome.metric_for(action, kwargs, (need, route)),
                outcome.ROUTE_METRICS[(need, route)], goal)
            self.assertTrue(outcome.records_expectation(
                action, kwargs, goal), goal)
        # The barrels route's carpenter-build variant and the
        # fish route's labor variant, same goal shape.
        self.assertEqual(
            outcome.classify("build_workshop",
                             {"kind": "carpenter"},
                             "outcome:drink:barrels"),
            ("drink", "barrels"))
        self.assertEqual(
            outcome.metric_for("build_workshop",
                               {"kind": "carpenter"},
                               ("drink", "barrels")),
            "carpenter_shops")
        self.assertEqual(
            outcome.classify("labor_toggle",
                             {"labor": "FISH", "on": True},
                             "outcome:food:fish"),
            ("food", "fish"))


class TestClassifyAuditFixes(unittest.TestCase):
    def test_goal_need_shapes(self):
        cases = {
            "drink:gather": "drink", "food:cook:trend": "food",
            "outcome:drink:gather": "drink",
            "outcome:food:farm": "food",
            "outcome:drink:barrels": "drink",
            "kitchen:buffer:gather": "drink",
            "drink:barrels:death": "drink",
            "gather-for-brew": "drink",
            "designate_gather:abc123": None,
            "expansion:farm": None, "labor:PLANT:7": None,
            "": None,
        }
        for goal, need in cases.items():
            self.assertEqual(outcome.goal_need(goal), need, goal)
        for malformed in (None, 42, [], {}):
            self.assertIsNone(outcome.goal_need(malformed))

    def test_drink_gather_records_under_drink_family(self):
        # The live bug: outcome:drink:gather judged eat_now and
        # banned food gather. Now: brewable_units, drink ban.
        metrics = {"eat_now": 0, "brewable_units": 3}
        tr = OutcomeTracker()
        exp = tr.record("designate_gather", {"box": [1] * 6},
                        "outcome:drink:gather", metrics, 1000)
        self.assertEqual((exp.need, exp.route, exp.metric),
                         ("drink", "gather", "brewable_units"))
        # Brewable yield with no edible rise verifies drink.
        verdicts = tr.observe(
            {"eat_now": 0, "brewable_units": 9}, 2000)
        self.assertEqual([v.outcome for v in verdicts],
                         ["verified"])
        # No yield: the DRINK gather route bans, food does not.
        tr2 = OutcomeTracker()
        tr2.record("designate_gather", {}, "outcome:drink:gather",
                   metrics, 1000)
        deadline = 1000 + outcome.ROUTE_WINDOWS["gather"]
        verdicts = tr2.observe(metrics, deadline)
        self.assertEqual([v.outcome for v in verdicts], ["failed"])
        self.assertTrue(tr2.is_failed("drink", "gather", deadline))
        self.assertFalse(tr2.is_failed("food", "gather", deadline))

    def test_infrastructure_metrics(self):
        cases = [
            ("build_workshop", {"kind": "still"}, "drink:still",
             ("drink", "brew"), "stills"),
            ("build_workshop", {"kind": "Kitchen"},
             "production:kitchen", ("food", "cook"), "kitchens"),
            ("build_workshop", {"kind": "fishery"}, "food:fishery",
             ("food", "fish"), "fishery_shops"),
            ("build_workshop", {"kind": "carpenter"},
             "drink:barrels", ("drink", "barrels"),
             "carpenter_shops"),
            ("queue_job", {"job": "slaughter_animal"},
             "food:slaughter", ("food", "butcher"), "eat_now"),
            ("mark_slaughter", {"unit_id": 7},
             "food:slaughter-mark:7", ("food", "butcher"),
             "eat_now"),
            ("task:make_barrel", {}, "", ("drink", "barrels"),
             "total_barrels"),
            ("task:stock_drink", {}, "", ("drink", "brew"),
             "drink"),
        ]
        for action, kwargs, goal, route, metric in cases:
            self.assertEqual(outcome.classify(action, kwargs, goal),
                             route, (action, kwargs, goal))
            self.assertEqual(
                outcome.metric_for(action, kwargs, route), metric,
                (action, kwargs, goal))

    def test_metric_values_shop_counts(self):
        m = outcome.metric_values({
            "has_buildings": True,
            "buildings": [
                {"type": "Workshop", "subtype": "Still"},
                {"type": "Workshop", "subtype": "Kitchen"},
                {"type": "Workshop", "subtype": "Carpenters"},
                {"type": "Workshop", "subtype": "Fishery"},
                {"type": "Workshop", "subtype": "Butchers"},
                {"type": "FarmPlot"}, "junk"]})
        self.assertEqual(
            (m["stills"], m["kitchens"], m["carpenter_shops"],
             m["fishery_shops"], m["butcher_shops"],
             m["farm_plots"]), (1, 1, 1, 1, 1, 1))
        unknown = outcome.metric_values({})
        for metric in ("stills", "kitchens", "carpenter_shops",
                       "fishery_shops"):
            self.assertIsNone(unknown[metric])

    def test_enabling_steps_never_record_or_ban_drop(self):
        metrics = {"eat_now": 0, "farm_plots": 1, "drink": 0}
        tr = OutcomeTracker()
        for action, kwargs, goal in [
                ("task:farm", {"count": 1}, "food:farm"),
                ("set_farm_crop", {}, "needs:farm-crop"),
                ("labor_toggle", {"labor": "FISH", "on": True},
                 "food:fish-labor:3"),
                ("labor_toggle", {"labor": "BREWER", "on": True},
                 "labor:BREWER:3"),
                ("mark_slaughter", {"unit_id": 7},
                 "food:slaughter-mark:7")]:
            self.assertIsNotNone(
                outcome.classify(action, kwargs, goal), action)
            self.assertFalse(outcome.records_expectation(
                action, kwargs, goal), action)
            self.assertIsNone(
                tr.record(action, kwargs, goal, metrics, 1000),
                action)
        self.assertEqual(tr.pending(), [])

    def test_ban_drops_yield_repeat_not_enabling_remedy(self):
        # Farm route banned (plot build never landed): a repeat
        # plot build is dropped, planting the existing plot is
        # not — it is the remedy, not the failed yield.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "j.db")
            planner = Planner(client=object(), journal=journal,
                              backoff_s=0.0)
            planner._outcome.record(
                "build_farm_plot", {}, "outcome:food:farm",
                {"farm_plots": 0}, 0)
            planner._outcome.observe(
                {"farm_plots": 0}, outcome.ROUTE_WINDOWS["farm"])
            self.assertTrue(planner._outcome.is_failed(
                "food", "farm", outcome.ROUTE_WINDOWS["farm"]))
            planting = Decision(
                2, "needs", "plant", "plant the plot", "task:farm",
                {"count": 1}, goal_key="food:farm")
            rebuild = Decision(
                2, "needs", "build plot", "another plot",
                "build_farm_plot", {}, goal_key="expansion:farm")
            summary = {"citizens": 7, "eat_now": 0, "drink": 40,
                       "buildings": [], "jobs": [],
                       "livestock": 0, "seeds": 0,
                       "tick": outcome.ROUTE_WINDOWS["farm"]}
            kept = planner._outcome_escalate(
                [planting, rebuild], summary,
                now_tick=outcome.ROUTE_WINDOWS["farm"])
            actions = [d.action for d in kept]
            self.assertIn("task:farm", actions)
            self.assertNotIn("build_farm_plot", actions)
            journal.close()

    def test_rebuild_accepts_infrastructure_metric_only(self):
        rows = [{
            "id": 1, "kind": "outcome_expected", "abs_tick": 100,
            "detail": "drink:brew via build_workshop "
                      "(drink:still): expect stills > 0 by tick "
                      "6100"}]
        tr = outcome.rebuild_outcome(rows)
        self.assertEqual(
            [(e.need, e.route, e.metric) for e in tr.pending()],
            [("drink", "brew", "stills")])
        rows[0]["detail"] = (
            "drink:brew via build_workshop (drink:still): "
            "expect meals > 0 by tick 6100")
        self.assertEqual(outcome.rebuild_outcome(rows).pending(),
                         [])

    def test_classify_malformed_never_raises(self):
        for args in [(None, None, None), (42, "x", []),
                     ("build_workshop", {"kind": 7}, "drink:x"),
                     ("build_workshop", {"kind": None}, None),
                     ("labor_toggle", {"labor": 7, "on": True}, ""),
                     ("labor_toggle", {"labor": "FISH"}, ""),
                     ("manager_order_create", {"job_type": 7}, ""),
                     ("queue_job", {"job": ["brew"]}, ""),
                     ("manager_order_create",
                      {"job_type": ["MakeCage"]}, ""),
                     ("queue_job", {"job": {"x": 1}}, "")]:
            self.assertIsNone(outcome.classify(*args), args)
            self.assertFalse(outcome.records_expectation(*args))


if __name__ == "__main__":
    unittest.main()


class TestProductionRoutes(unittest.TestCase):
    """RR4-3: verification-only production routes -- classify
    + metric + rebuild, and NO ladder (escalation/ban-drop
    never see them)."""

    def test_production_classify_and_metrics(self):
        cases = [
            ("queue_job", {"job": "make_bed"}, "production:bed",
             ("production", "beds"), "bed_items"),
            ("task:make_bed", {}, "", ("production", "beds"),
             "bed_items"),
            ("queue_job", {"job": "make_coffin"}, "",
             ("production", "coffins"), "coffin_units"),
            ("designate_chop", {"box": [1] * 6}, "needs:wood",
             ("production", "wood"), "wood"),
            ("build_workshop", {"kind": "mason"}, "",
             ("production", "workshops"), "mason_shops"),
            ("build_workshop", {"kind": "carpenter"},
             "production:beds", ("production", "workshops"),
             "carpenter_shops"),
            ("manager_order_create", {"job_type": "MakeCage"},
             "", ("production", "cages"), "cage_items"),
        ]
        for action, kwargs, goal, route, metric in cases:
            self.assertEqual(
                outcome.classify(action, kwargs, goal), route,
                (action, kwargs, goal))
            self.assertEqual(
                outcome.metric_for(action, kwargs, route),
                metric, (action, kwargs, goal))
            self.assertIn(metric, outcome.ROUTE_METRICS[route])
        # Survival classification is untouched.
        self.assertEqual(
            outcome.classify("build_workshop",
                             {"kind": "carpenter"},
                             "drink:barrels"),
            ("drink", "barrels"))
        # No ladder: production never escalates or ban-drops.
        self.assertNotIn("production", outcome.ROUTE_LADDERS)
        # Subtype table stays in sync with the catalog shapes.
        self.assertEqual(
            outcome._WORKSHOP_SUBTYPES,
            {k: v["subtype"] for k, v in WORKSHOP_CATALOG.items()
             if k not in ("still", "kitchen", "butcher",
                          "fishery")})

    def test_production_metric_values_unknown_discipline(self):
        m = outcome.metric_values({
            "has_items": True, "items_by_type": {"CAGE": 2},
            "has_buildings": True,
            "buildings": [{"type": "Workshop",
                           "subtype": "Masons"}],
            "bed_items": 0, "wood": 5, "coffin_units": None})
        self.assertEqual(
            (m["cage_items"], m["slab_items"], m["mason_shops"],
             m["bed_items"], m["wood"], m["coffin_units"]),
            (2, 0, 1, 0, 5, None))
        unknown = outcome.metric_values({})
        for metric in ("cage_items", "mason_shops", "bed_items",
                       "wood"):
            self.assertIsNone(unknown[metric], metric)

    def test_production_rebuild_round_trip(self):
        rows = [{
            "id": 1, "kind": "outcome_expected", "abs_tick": 100,
            "detail": "production:beds via queue_job "
                      "(production:make_bed): expect bed_items "
                      "> 0 by tick 4900"}]
        tr = outcome.rebuild_outcome(rows)
        self.assertEqual(
            [(e.need, e.route, e.metric) for e in tr.pending()],
            [("production", "beds", "bed_items")])
        rows[0]["detail"] = (
            "production:beds via queue_job "
            "(production:make_bed): expect meals > 0 by tick "
            "4900")
        self.assertEqual(outcome.rebuild_outcome(rows).pending(),
                         [])

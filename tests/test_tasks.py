"""Tests for the composed tasks' causal chains (GOAL.md step 5,
layer 2). A task encodes the causal chain for a goal: it checks its
prerequisites before queuing, and it reports a cancelled job as a
failure, not a success. A task that claims success when the job was
cancelled is worse than one that fails — it hides the problem.
"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions, daemon as daemon_mod  # noqa: E402
from dfagent_harness import cancel_names  # noqa: E402
from dfagent_harness import read_safety  # noqa: E402
from dfagent_harness.postcondition import Verdict  # noqa: E402
from dfhack_rpc import DFHackClient, DFHackError  # noqa: E402

HOST = os.environ.get("DFH_TEST_HOST", "127.0.0.1")
PORT = int(os.environ.get("DFH_TEST_PORT", "5000"))
LIVE_DISABLED = os.environ.get("DFH_TEST_LIVE", "1") == "0"


def _game_is_up():
    if LIVE_DISABLED:
        return False
    try:
        with DFHackClient(HOST, PORT, timeout=3.0) as client:
            client.get_version()
    except DFHackError:
        return False
    return True


class TestTaskDefsOffline(unittest.TestCase):
    def test_every_task_names_its_need(self):
        # A task's 'need' is the workshop it cannot run without;
        # gather needs none (it designates plants in the open).
        for name, spec in daemon_mod.TASK_DEFS.items():
            self.assertIn("need", spec, name)
            self.assertIn("wait_job", spec, name)
            self.assertIn("action", spec, name)

    def test_brew_needs_a_still(self):
        self.assertEqual(daemon_mod.TASK_DEFS["brew"]["need"], "still")
        self.assertEqual(daemon_mod.TASK_DEFS["brew"]["wait_job"],
                         "CustomReaction")

    def test_cook_needs_a_kitchen(self):
        self.assertEqual(daemon_mod.TASK_DEFS["cook"]["need"], "kitchen")
        self.assertEqual(daemon_mod.TASK_DEFS["cook"]["wait_job"],
                         "PrepareMeal")

    def test_cook_routes_through_a_manager_order(self):
        # Live 2026-12-04: a direct queue_job cook produces
        # nothing — task:cook creates a PrepareMeal manager
        # order instead.
        spec = daemon_mod.TASK_DEFS["cook"]
        self.assertEqual(spec["action"], "manager_order_create")
        self.assertEqual(spec["job_type"], "PrepareMeal")

    def test_smelt_ore_needs_a_smelter(self):
        self.assertEqual(daemon_mod.TASK_DEFS["smelt_ore"]["need"],
                         "smelter")
        self.assertEqual(daemon_mod.TASK_DEFS["smelt_ore"]["wait_job"],
                         "SmeltOre")

    def test_smelt_routes_through_a_manager_order(self):
        # Live 2026-12-04 (job #1271): four direct SmeltOre
        # shapes consumed ore+fuel and produced no bar, while a
        # material-specific SmeltOre manager order smelted 1
        # native-gold boulder + 1 charcoal into 4 gold bars.
        spec = daemon_mod.TASK_DEFS["smelt_ore"]
        self.assertEqual(spec["action"], "manager_order_create")
        self.assertEqual(spec["job_type"], "SmeltOre")

    def test_make_weapon_needs_a_forge(self):
        self.assertEqual(daemon_mod.TASK_DEFS["make_weapon"]["need"],
                         "forge")
        self.assertEqual(
            daemon_mod.TASK_DEFS["make_weapon"]["wait_job"],
            "MakeWeapon")

    def test_weapon_routes_through_a_manager_order(self):
        # Live 2026-12-04 (job #266): a NAMED MakeWeapon manager
        # order (GOLD bar, short sword subtype 3) forged 1 gold
        # bar + 1 charcoal into 1 gold short sword in ~25 s. The
        # direct queue_job path is unproven for material-derived
        # products (the smelt precedent), so the task never emits
        # it.
        spec = daemon_mod.TASK_DEFS["make_weapon"]
        self.assertEqual(spec["action"], "manager_order_create")
        self.assertEqual(spec["job_type"], "MakeWeapon")


    def test_failed_task_names_its_reason(self):
        # The mock runs of 2026-11-27 drove task:brew three times
        # and the run log recorded reason "None": run_task's returns
        # carried "detail" but no "reason", and the driver reads
        # "reason". Every failure path must name its reason through
        # the standard field. The unknown-task path needs no game
        # (it returns before the client check).
        daemon = daemon_mod.Daemon()
        result = daemon.run_task("bogus_task")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "unknown task 'bogus_task'")
        self.assertEqual(result["detail"], result["reason"])

    def test_no_client_task_names_its_reason(self):
        daemon = daemon_mod.Daemon()
        result = daemon.run_task("brew")
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "daemon has no DFHack client")


class TestSmeltTaskOffline(unittest.TestCase):
    """The manager-order smelt task, offline (the action's own
    preconditions are tested in test_actions.py; the live path
    is the scratch-fort proof, job #1271). Helpers are stubbed
    with canned replies shaped like the live probes (the farm
    task's pattern above). The postcondition is stubbed — it is
    tested on its own in test_postcondition.py."""

    def _daemon(self):
        daemon = daemon_mod.Daemon()
        daemon.client = mock.Mock()
        return daemon

    def _state(self, ore=6, fuel=2, bars=0, held=0):
        return {
            "status": {"year": 125, "year_tick": 100800,
                       "date": "125-04-01"},
            "stocks": {
                "fuel_units": fuel,
                "fuel_by_kind": {"charcoal": fuel, "coke": 0},
                "by_material": [
                    {"type": "BOULDER",
                     "material": "INORGANIC:NATIVE_GOLD",
                     "units": ore},
                    {"type": "BAR", "material": "INORGANIC:GOLD",
                     "units": bars},
                ]},
            "jobs": {"list": ([{"id": 500, "type": "SmeltOre",
                                 "job_type": 90}]
                              if held else []),
                     "manager_orders": []},
        }

    def _run(self, state, count=1, bars_after=None,
             verdict=None, office_ok=True, reports=None,
             order_pending=False, kwargs=None):
        if kwargs is None:
            kwargs = {"ore_token": "NATIVE_GOLD", "product": "GOLD"}
        if bars_after is None:
            bars_after = (state["stocks"]["by_material"][1]["units"]
                          + count * 4)
        if verdict is None:
            verdict = Verdict("pass", "smelt completed")
        calls = {"act": []}

        def fake_act(client, action_name, **kw):
            calls["act"].append((action_name, kw))
            if action_name == "ensure_manager_office":
                if not office_ok:
                    return actions.ActionResult(
                        ok=False, action=action_name, before={},
                        after={}, reason="no chair on the fort",
                        error_kind="precondition",
                        detail={"manager_id": 1})
                return actions.ActionResult(
                    ok=True, action=action_name, before={},
                    after={"description": "Meager Office"},
                    reason="manager already has an office",
                    detail={"manager_id": 1})
            return actions.ActionResult(
                ok=True, action=action_name, before={}, after={},
                reason="manager order #3: SmeltOre x1",
                detail={"order_id": 3})

        def fake_collect(client, sections=None):
            if sections == ("reports",):
                return {"reports": {"reports": reports or []}}
            orders = ([{"id": 3, "job_type": "SmeltOre",
                        "job_type_name": "SmeltOre",
                        "amount_left": 1, "amount_total": 1}]
                      if order_pending else [])
            by_material = [
                {"type": "BOULDER",
                 "material": "INORGANIC:NATIVE_GOLD",
                 "units": state["stocks"]["by_material"][0]["units"]},
                {"type": "BAR", "material": "INORGANIC:GOLD",
                 "units": bars_after},
            ]
            return {"jobs": {"list": [], "manager_orders": orders},
                    "stocks": {"by_material": by_material}}

        def fake_wait(client, fn, timeout):
            return fn()

        daemon = self._daemon()
        with mock.patch.object(daemon_mod, "act",
                               side_effect=fake_act), \
            mock.patch.object(daemon_mod.observe, "collect",
                              side_effect=fake_collect), \
            mock.patch.object(actions, "_wait_for_paused",
                              side_effect=fake_wait), \
            mock.patch.object(
                daemon_mod.Daemon, "_verify_task_postcondition",
                return_value=verdict):
            return daemon._run_smelt_task(
                "smelt_ore", state, 0.0, 120.0, count, kwargs), calls

    def test_smelt_completes_via_manager_order(self):
        res, calls = self._run(self._state())
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls["act"][0][0], "ensure_manager_office")
        self.assertEqual(calls["act"][1][0], "manager_order_create")
        self.assertEqual(calls["act"][1][1]["job_type"], "SmeltOre")
        self.assertEqual(calls["act"][1][1]["amount"], 1)
        self.assertEqual(calls["act"][1][1]["ore_token"], "NATIVE_GOLD")
        self.assertIn("4", res["reason"])
        self.assertEqual(res["evidence"]["order_id"], 3)

    def test_smelt_short_on_ore_fails_fast(self):
        # One boulder on hand, two smelts asked: the shortage
        # names the free count, and nothing is ordered.
        res, calls = self._run(self._state(ore=1), count=2)
        self.assertFalse(res["ok"])
        self.assertIn("need 2 NATIVE_GOLD boulder", res["reason"])
        self.assertIn("have 1 free boulder", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_smelt_no_ore_row_fails_fast(self):
        # No boulder row at all (ore_on_hand drops 0-unit rows):
        # the ore is unreadable, not zero — fail, do not order.
        res, calls = self._run(self._state(ore=0))
        self.assertFalse(res["ok"])
        self.assertIn("ore unreadable", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_smelt_short_on_fuel_fails_fast(self):
        res, calls = self._run(self._state(fuel=0))
        self.assertFalse(res["ok"])
        self.assertIn("need 1 NATIVE_GOLD boulder", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_smelt_held_ore_does_not_double_spend(self):
        # One boulder on hand, one already held by a queued
        # SmeltOre job: nothing free to smelt.
        res, calls = self._run(self._state(ore=1, held=1))
        self.assertFalse(res["ok"])
        self.assertIn("have 0 free boulder", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_smelt_missing_product_fails(self):
        res, _ = self._run(self._state(),
                           kwargs={"ore_token": "NATIVE_GOLD"})
        self.assertFalse(res["ok"])
        self.assertIn("product is required", res["reason"])

    def test_smelt_wrong_product_fails(self):
        res, _ = self._run(
            self._state(),
            kwargs={"ore_token": "NATIVE_GOLD", "product": "LEAD"})
        self.assertFalse(res["ok"])
        self.assertIn("does not smelt to LEAD", res["reason"])

    def test_smelt_no_office_fails_before_ordering(self):
        res, calls = self._run(self._state(), office_ok=False)
        self.assertFalse(res["ok"])
        self.assertIn("no office", res["reason"])
        self.assertEqual([c[0] for c in calls["act"]],
                         ["ensure_manager_office"])

    def test_smelt_timeout_fails(self):
        # Bars never land and the order stays pending: the wait
        # returns False and the task fails, naming the order.
        res, _ = self._run(self._state(), bars_after=0,
                           order_pending=True)
        self.assertFalse(res["ok"])
        self.assertIn("did not finish", res["reason"])
        self.assertEqual(res["evidence"]["order_id"], 3)

    def test_smelt_cancellation_fails(self):
        reports = [{"time": 100900,
                    "text": "äs Oslanlumash, Miner cancels Smelt "
                            "native gold Ore: Needs galena"}]
        res, _ = self._run(self._state(), reports=reports)
        self.assertFalse(res["ok"])
        self.assertIn("cancelled", res["reason"])

    def test_dispatch_fails_fast_without_manager(self):
        # The _run_single_task branch: no manager appointed, so
        # the task fails before any action runs — the order would
        # sit unvalidated forever.
        from dfagent_harness import read_safety
        daemon = self._daemon()
        state = self._state()
        # The need lookup runs before the smelt branch: a smelter
        # must stand, or the failure is "no smelter", not the
        # manager fail-fast under test.
        state["buildings"] = {"list": [
            {"id": 14, "type": "Furnace", "subtype": "Smelter",
             "construction_stage": 3}]}
        calls = {"act": []}

        def fake_act(client, action_name, **kw):
            calls["act"].append((action_name, kw))
            raise AssertionError("no action may run without a manager")

        with mock.patch.object(daemon_mod, "act",
                               side_effect=fake_act), \
            mock.patch.object(daemon_mod.observe, "collect",
                              return_value=state), \
            mock.patch.object(read_safety, "paused_read",
                              side_effect=lambda c, fn: fn()), \
            mock.patch.object(daemon_mod.Daemon, "_manager_present",
                              return_value=False):
            res = daemon._run_single_task(
                "smelt_ore", daemon_mod.TASK_DEFS["smelt_ore"],
                0.0, 120.0, 1,
                {"ore_token": "NATIVE_GOLD", "product": "GOLD"})
        self.assertFalse(res["ok"])
        self.assertIn("no manager appointed", res["reason"])
        self.assertEqual(calls["act"], [])


class TestCookTaskOffline(unittest.TestCase):
    """The manager-order cook task, offline — the smelt shape:
    the office is ensured inside the task before the PrepareMeal
    order is created, and a missing office fails fast with no
    order. The postcondition is stubbed — it is tested on its own
    in test_postcondition.py."""

    def _daemon(self):
        daemon = daemon_mod.Daemon()
        daemon.client = mock.Mock()
        return daemon

    def _state(self, raw=2, food=0, held=0):
        return {
            "status": {"year": 125, "year_tick": 100800,
                       "date": "125-04-01"},
            "stocks": {"raw_food_stacks": raw, "food_stacks": food},
            "items": {"by_type": [{"type": "FOOD", "stacks": food}]},
            "jobs": {"list": ([{"id": 500, "type": "PrepareMeal",
                                "job_type": 115}]
                             if held else []),
                     "manager_orders": []},
        }

    def _run(self, state, count=1, food_after=None,
             verdict=None, office_ok=True, reports=None,
             order_pending=False):
        if food_after is None:
            food_after = (state["items"]["by_type"][0]["stacks"]
                          + count)
        if verdict is None:
            verdict = Verdict("pass", "cook completed")
        calls = {"act": []}

        def fake_act(client, action_name, **kw):
            calls["act"].append((action_name, kw))
            if action_name == "ensure_manager_office":
                if not office_ok:
                    return actions.ActionResult(
                        ok=False, action=action_name, before={},
                        after={}, reason="no chair on the fort",
                        error_kind="precondition",
                        detail={"manager_id": 1})
                return actions.ActionResult(
                    ok=True, action=action_name, before={},
                    after={"description": "Meager Office"},
                    reason="manager already has an office",
                    detail={"manager_id": 1})
            return actions.ActionResult(
                ok=True, action=action_name, before={}, after={},
                reason="manager order #3: PrepareMeal x1",
                detail={"order_id": 3})

        def fake_collect(client, sections=None):
            if sections == ("reports",):
                return {"reports": {"reports": reports or []}}
            orders = ([{"id": 3, "job_type": "PrepareMeal",
                        "job_type_name": "PrepareMeal",
                        "amount_left": 1, "amount_total": 1}]
                      if order_pending else [])
            return {"jobs": {"list": [], "manager_orders": orders},
                    "items": {"by_type": [{"type": "FOOD",
                                           "stacks": food_after}]}}

        def fake_wait(client, fn, timeout):
            return fn()

        daemon = self._daemon()
        with mock.patch.object(daemon_mod, "act",
                               side_effect=fake_act), \
            mock.patch.object(daemon_mod.observe, "collect",
                              side_effect=fake_collect), \
            mock.patch.object(actions, "_wait_for_paused",
                              side_effect=fake_wait), \
            mock.patch.object(
                daemon_mod.Daemon, "_verify_task_postcondition",
                return_value=verdict):
            return daemon._run_cook_task(
                "cook", state, 0.0, 120.0, count, {}), calls

    def test_cook_completes_via_manager_order(self):
        res, calls = self._run(self._state())
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls["act"][0][0], "ensure_manager_office")
        self.assertEqual(calls["act"][1][0], "manager_order_create")
        self.assertEqual(calls["act"][1][1]["job_type"], "PrepareMeal")
        self.assertEqual(calls["act"][1][1]["amount"], 1)
        self.assertIn("FOOD stacks 0 -> 1", res["reason"])
        self.assertEqual(res["evidence"]["order_id"], 3)

    def test_cook_no_office_fails_before_ordering(self):
        res, calls = self._run(self._state(), office_ok=False)
        self.assertFalse(res["ok"])
        self.assertIn("no office", res["reason"])
        self.assertEqual([c[0] for c in calls["act"]],
                         ["ensure_manager_office"])

    def test_cook_short_on_food_fails_fast(self):
        # No raw food on hand: the shortage names the free count,
        # and nothing is ordered — and the office is not ensured
        # either (the material check precedes it).
        res, calls = self._run(self._state(raw=0))
        self.assertFalse(res["ok"])
        self.assertIn("need 1 cookable food stack", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_cook_held_food_does_not_double_spend(self):
        # One raw stack on hand, one already held by a queued
        # PrepareMeal job: nothing free to cook.
        res, calls = self._run(self._state(raw=1, held=1))
        self.assertFalse(res["ok"])
        self.assertIn("have 0 free", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_cook_timeout_fails(self):
        # Meals never land and the order stays pending: the wait
        # returns False and the task fails, naming the order.
        res, _ = self._run(self._state(), food_after=0,
                           order_pending=True)
        self.assertFalse(res["ok"])
        self.assertIn("did not finish", res["reason"])
        self.assertEqual(res["evidence"]["order_id"], 3)

    def test_cook_cancellation_fails(self):
        reports = [{"time": 100900,
                    "text": "Mestthos Zassezuk, Cook cancels "
                            "Prepare Meal: Needs plump helmet"}]
        res, _ = self._run(self._state(), reports=reports)
        self.assertFalse(res["ok"])
        self.assertIn("cancelled", res["reason"])


class TestMakeWeaponTaskOffline(unittest.TestCase):
    """The manager-order make_weapon task, offline (the action's
    own preconditions are tested in test_actions.py; the live path
    is the scratch-fort proof, job #266). Helpers are stubbed
    with canned replies shaped like the live probes (the smelt
    task's pattern above). The postcondition is stubbed — it is
    tested on its own in test_postcondition.py."""

    def _daemon(self):
        daemon = daemon_mod.Daemon()
        daemon.client = mock.Mock()
        return daemon

    def _state(self, bars=3, fuel=2, weapons=0, held=0):
        return {
            "status": {"year": 125, "year_tick": 100800,
                       "date": "125-05-19"},
            "stocks": {
                "fuel_units": fuel,
                "fuel_by_kind": {"charcoal": fuel, "coke": 0},
                "by_material": [
                    {"type": "BAR", "material": "INORGANIC:GOLD",
                     "units": bars},
                    {"type": "WEAPON", "material": "INORGANIC:GOLD",
                     "units": weapons},
                ]},
            "jobs": {"list": ([{"id": 500, "type": "MakeWeapon",
                                 "job_type": 97}]
                              if held else []),
                     "manager_orders": []},
        }

    def _run(self, state, count=1, weapons_after=None,
             verdict=None, office_ok=True, reports=None,
             order_pending=False, kwargs=None):
        if kwargs is None:
            kwargs = {"mat_token": "GOLD", "product": "GOLD",
                      "item_subtype": 3}
        if weapons_after is None:
            weapons_after = (state["stocks"]["by_material"][1]["units"]
                             + count)
        if verdict is None:
            verdict = Verdict("pass", "weapon forged")
        calls = {"act": []}

        def fake_act(client, action_name, **kw):
            calls["act"].append((action_name, kw))
            if action_name == "ensure_manager_office":
                if not office_ok:
                    return actions.ActionResult(
                        ok=False, action=action_name, before={},
                        after={}, reason="no chair on the fort",
                        error_kind="precondition",
                        detail={"manager_id": 1})
                return actions.ActionResult(
                    ok=True, action=action_name, before={},
                    after={"description": "Meager Office"},
                    reason="manager already has an office",
                    detail={"manager_id": 1})
            return actions.ActionResult(
                ok=True, action=action_name, before={}, after={},
                reason="manager order #3: MakeWeapon x1",
                detail={"order_id": 3})

        def fake_collect(client, sections=None):
            if sections == ("reports",):
                return {"reports": {"reports": reports or []}}
            orders = ([{"id": 3, "job_type": "MakeWeapon",
                        "job_type_name": "MakeWeapon",
                        "amount_left": 1, "amount_total": 1}]
                      if order_pending else [])
            by_material = [
                {"type": "BAR", "material": "INORGANIC:GOLD",
                 "units": state["stocks"]["by_material"][0]["units"]},
                {"type": "WEAPON", "material": "INORGANIC:GOLD",
                 "units": weapons_after},
            ]
            return {"jobs": {"list": [], "manager_orders": orders},
                    "stocks": {"by_material": by_material}}

        def fake_wait(client, fn, timeout):
            return fn()

        daemon = self._daemon()
        with mock.patch.object(daemon_mod, "act",
                               side_effect=fake_act), \
            mock.patch.object(daemon_mod.observe, "collect",
                              side_effect=fake_collect), \
            mock.patch.object(actions, "_wait_for_paused",
                              side_effect=fake_wait), \
            mock.patch.object(
                daemon_mod.Daemon, "_verify_task_postcondition",
                return_value=verdict):
            return daemon._run_make_weapon_task(
                "make_weapon", state, 0.0, 120.0, count, kwargs), calls

    def test_weapon_completes_via_manager_order(self):
        res, calls = self._run(self._state())
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls["act"][0][0], "ensure_manager_office")
        self.assertEqual(calls["act"][1][0], "manager_order_create")
        self.assertEqual(calls["act"][1][1]["job_type"], "MakeWeapon")
        self.assertEqual(calls["act"][1][1]["amount"], 1)
        self.assertEqual(calls["act"][1][1]["ore_token"], "GOLD")
        self.assertEqual(calls["act"][1][1]["item_type"], "WEAPON")
        self.assertEqual(calls["act"][1][1]["item_subtype"], 3)
        self.assertIn("1", res["reason"])
        self.assertEqual(res["evidence"]["order_id"], 3)

    def test_weapon_short_on_bars_fails_fast(self):
        # No bars on hand: the shortage names the free count, and
        # nothing is ordered.
        res, calls = self._run(self._state(bars=0), count=1)
        self.assertFalse(res["ok"])
        self.assertIn("need 1 GOLD bar", res["reason"])
        self.assertIn("have 0 free bar", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_weapon_short_on_fuel_fails_fast(self):
        res, calls = self._run(self._state(fuel=0))
        self.assertFalse(res["ok"])
        self.assertIn("need 1 GOLD bar", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_weapon_held_bars_do_not_double_spend(self):
        # One bar on hand, one already held by a queued
        # MakeWeapon job: nothing free to forge.
        res, calls = self._run(self._state(bars=1, held=1))
        self.assertFalse(res["ok"])
        self.assertIn("have 0 free bar", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_weapon_missing_mat_token_fails(self):
        res, _ = self._run(
            self._state(),
            kwargs={"product": "GOLD", "item_subtype": 3})
        self.assertFalse(res["ok"])
        self.assertIn("mat_token is required", res["reason"])

    def test_weapon_missing_product_fails(self):
        res, _ = self._run(
            self._state(),
            kwargs={"mat_token": "GOLD", "item_subtype": 3})
        self.assertFalse(res["ok"])
        self.assertIn("product is required", res["reason"])

    def test_weapon_missing_subtype_fails(self):
        # No weapon named: the order would be bare, and the bare
        # order is refused — fail before any bar is burned.
        res, _ = self._run(
            self._state(),
            kwargs={"mat_token": "GOLD", "product": "GOLD"})
        self.assertFalse(res["ok"])
        self.assertIn("item_subtype is required", res["reason"])

    def test_weapon_no_office_fails_before_ordering(self):
        res, calls = self._run(self._state(), office_ok=False)
        self.assertFalse(res["ok"])
        self.assertIn("no office", res["reason"])
        self.assertEqual([c[0] for c in calls["act"]],
                         ["ensure_manager_office"])

    def test_weapon_timeout_fails(self):
        # No weapon lands and the order stays pending: the wait
        # returns False and the task fails, naming the order.
        res, _ = self._run(self._state(), weapons_after=0,
                           order_pending=True)
        self.assertFalse(res["ok"])
        self.assertIn("did not finish", res["reason"])
        self.assertEqual(res["evidence"]["order_id"], 3)

    def test_weapon_cancellation_fails(self):
        reports = [{"time": 100900,
                    "text": "Dîshmab, Metalsmith cancels Make "
                            "Weapon: Needs anvil"}]
        res, _ = self._run(self._state(), reports=reports)
        self.assertFalse(res["ok"])
        self.assertIn("cancelled", res["reason"])

    def test_dispatch_fails_fast_without_manager(self):
        # The _run_single_task branch: no manager appointed, so
        # the task fails before any action runs — the order would
        # sit unvalidated forever.
        from dfagent_harness import read_safety
        daemon = self._daemon()
        state = self._state()
        # The need lookup runs before the make_weapon branch: a
        # forge must stand, or the failure is "no forge workshop
        # exists", not the manager fail-fast under test.
        state["buildings"] = {"list": [
            {"id": 12, "type": "Workshop",
             "subtype": "MetalsmithsForge",
             "construction_stage": 3}]}
        calls = {"act": []}

        def fake_act(client, action_name, **kw):
            calls["act"].append((action_name, kw))
            raise AssertionError("no action may run without a manager")

        with mock.patch.object(daemon_mod, "act",
                               side_effect=fake_act), \
            mock.patch.object(daemon_mod.observe, "collect",
                              return_value=state), \
            mock.patch.object(read_safety, "paused_read",
                              side_effect=lambda c, fn: fn()), \
            mock.patch.object(daemon_mod.Daemon, "_manager_present",
                              return_value=False):
            res = daemon._run_single_task(
                "make_weapon", daemon_mod.TASK_DEFS["make_weapon"],
                0.0, 120.0, 1,
                {"mat_token": "GOLD", "product": "GOLD",
                 "item_subtype": 3})
        self.assertFalse(res["ok"])
        self.assertIn("no manager appointed", res["reason"])
        self.assertEqual(calls["act"], [])



class TestFarmTaskOffline(unittest.TestCase):
    """The farm task's choice logic, offline (the action's own
    preconditions are tested in test_farming.py; the live path in
    test_farming_live.py). The helpers are stubbed with canned
    replies shaped like the live probes (verified 2026-11-27)."""

    def _daemon(self):
        daemon = daemon_mod.Daemon()
        daemon.client = mock.Mock()
        return daemon

    def _run(self, state, site=None, seeds=None, crops=None,
             jobs_present=True, jobs_sequence=None,
             year_tick=100800, task_kwargs=None,
             plants_before=None, plants_after=None,
             baseline_error=False, wait_calls=1):
        """Run _run_farm_task with stubbed helpers. ``jobs_present``
        True: PlantSeeds jobs appear, then leave (the planting was
        worked). False: no job ever appears (the diagnosis path).
        ``jobs_sequence`` overrides: the per-collect job lists
        (appear wait reads [0], finish wait reads [1], clamped).
        ``year_tick`` is the live clock the plan reads (100800 =
        summer day 1, 84 days left). Unlisted crops get live-shaped
        default facts (seasons/growdur/depth from the 2026-12-04
        scratch probe); ``crops`` overrides individual raws.
        ``plants_before`` / ``plants_after`` are the counts of
        crop-species plants the farm-plants probe returns at the
        baseline read (first call) and later reads (default: none
        before, five after — the planting grew); ``baseline_error``
        makes the baseline probe fail (the guard then requires >= 1
        plant after). ``wait_calls`` is how many times the
        _wait_for_paused stub invokes its predicate per wait (the
        stall test needs 2: the first call arms the tracker, the
        second trips it)."""
        site = site if site is not None else {
            "ok": True,
            "farm": {"soil_tiles": 9, "stone_tiles": 0,
                     "other_tiles": 0, "light_tiles": 0,
                     "total_tiles": 9, "light": "dark",
                     "biomes": ["MOUNTAIN"]}}
        seeds = seeds if seeds is not None else {
            "ok": True,
            "by_plant": {"MUSHROOM_HELMET_PLUMP": {
                "units": 5, "in_wagon_units": 5, "stacks": 1}},
            "total_stacks": 6}
        crops = crops if crops is not None else {}
        plants_before = 0 if plants_before is None else plants_before
        plants_after = 5 if plants_after is None else plants_after
        probe_calls = {"n": 0}
        state = dict(state)
        state.setdefault("status", {"year": 125, "year_tick": year_tick,
                                    "date": "125-04-01"})
        calls = {"act": []}

        def _default_crop(raw):
            underground = raw in (
                "MUSHROOM_HELMET_PLUMP", "GRASS_TAIL_PIG",
                "GRASS_WHEAT_CAVE", "POD_SWEET", "BUSH_QUARRY",
                "MUSHROOM_CUP_DIMPLE")
            seasons = {
                "GRASS_TAIL_PIG": ["SUMMER", "AUTUMN"],
                "GRASS_WHEAT_CAVE": ["SUMMER", "AUTUMN"],
                "POD_SWEET": ["SPRING", "SUMMER"],
                "BUSH_QUARRY": ["SPRING", "SUMMER", "AUTUMN"],
            }.get(raw, ["SPRING", "SUMMER", "AUTUMN", "WINTER"])
            growdur = 500 if raw in (
                "GRASS_WHEAT_CAVE", "POD_SWEET", "BUSH_QUARRY",
                "MUSHROOM_CUP_DIMPLE") else 300
            return {"ok": True, "crop": raw, "index": 172,
                    "depth_min": 1 if underground else 0,
                    "depth_max": 3 if underground else 0,
                    "growdur": growdur, "seasons": seasons,
                    "biome_flags": [
                        "BIOME_SWAMP_TEMPERATE_SALTWATER",
                        "BIOME_FOREST_TEMPERATE_DECIDUOUS",
                        "BIOME_GRASSLAND_TEMPERATE",
                        "BIOME_SUBTERRANEAN_WATER"],
                    "cur_season": 1, "cur_season_name": "summer"}

        def fake_run_helper(client, name, params, timeout=30.0):
            if name == "probe_site.lua":
                return site
            if name == "probe_seeds.lua":
                return seeds
            if name == "probe_farm_plants.lua":
                # First call: the baseline read before the crop is
                # set; later calls: the verification reads after
                # the jobs finish. One entry per farm-crop species
                # per plant, so the task's species filter finds the
                # planted crop whatever the plan chose.
                probe_calls["n"] += 1
                if probe_calls["n"] == 1:
                    if baseline_error:
                        return {"ok": False,
                                "error": "probe boom"}
                    count = plants_before
                else:
                    count = plants_after
                species = ("MUSHROOM_HELMET_PLUMP", "BILBERRY",
                           "RASPBERRY", "TURNIP", "FINGER_MILLET",
                           "KANIWA", "REED_ROPE", "GRASS_LONGLAND",
                           "GRASS_TAIL_PIG", "GRASS_WHEAT_CAVE",
                           "POD_SWEET", "BUSH_QUARRY",
                           "MUSHROOM_CUP_DIMPLE")
                # Live shape (2026-12-13): a planted crop is a
                # SEEDS item in the plot with grow_counter /
                # planting_skill, reported under "planted".
                plants = [
                    {"pos": [82, 82, 49], "species": raw,
                     "grow_counter": 0, "planting_skill": 0}
                    for raw in species for _ in range(count)]
                # Malformed-input shape: a non-dict entry must be
                # ignored by the task's species filter, never
                # counted as a plant.
                plants.append("junk")
                return {"ok": True, "probe": "farm_plants",
                        "total": 0, "plants": [],
                        "planted": plants,
                        "planted_total": len(plants)}
            if name == "probe_crop.lua":
                raw = params["crop"]
                if raw in crops:
                    return crops[raw]
                known = (
                    "MUSHROOM_HELMET_PLUMP", "GRASS_TAIL_PIG",
                    "GRASS_WHEAT_CAVE", "POD_SWEET", "BUSH_QUARRY",
                    "MUSHROOM_CUP_DIMPLE", "REED_ROPE",
                    "GRASS_LONGLAND", "BILBERRY", "RASPBERRY",
                    "TURNIP", "FINGER_MILLET", "KANIWA")
                if raw in known:
                    return _default_crop(raw)
                return {"ok": False, "crop": raw,
                        "error": f"no plant raw {raw}"}
            raise AssertionError(f"unexpected helper {name}")

        def fake_act(client, action_name, **kwargs):
            calls["act"].append((action_name, kwargs))
            return actions.ActionResult(
                ok=True, action=action_name, before={}, after={},
                reason="farm plot set",
                detail={"tiles_plantable": 5, "tiles": 9})

        jobs_calls = {"n": 0}

        def fake_collect(client, sections=None):
            jobs_calls["n"] += 1
            if jobs_sequence is not None:
                idx = min(jobs_calls["n"] - 1, len(jobs_sequence) - 1)
                return {"jobs": {"list": jobs_sequence[idx]}}
            if not jobs_present:
                return {"jobs": {"list": []}}
            # First read: the jobs are there; later reads: worked.
            if jobs_calls["n"] == 1:
                return {"jobs": {"list": [
                    {"id": 201, "type": "PlantSeeds"},
                    {"id": 202, "type": "PlantSeeds"}]}}
            return {"jobs": {"list": []}}

        def fake_wait(client, fn, timeout):
            out = None
            for _ in range(wait_calls):
                out = fn()
            return out

        daemon = self._daemon()
        with mock.patch.object(actions, "_run_helper",
                               side_effect=fake_run_helper), \
            mock.patch.object(daemon_mod, "act",
                              side_effect=fake_act), \
            mock.patch.object(daemon_mod.observe, "collect",
                              side_effect=fake_collect), \
            mock.patch.object(actions, "_wait_for_paused",
                              side_effect=fake_wait):
            return daemon._run_farm_task(
                state, 0.0, 120.0,
                task_kwargs if task_kwargs is not None else {}), calls

    def _plot_state(self, stage=3):
        return {"buildings": {"list": [
            {"id": 1, "type": "FarmPlot", "x1": 82, "y1": 82,
             "x2": 84, "y2": 84, "z": 49,
             "construction_stage": stage}]}}

    def test_no_plot_fails_with_fix(self):
        res, _ = self._run({"buildings": {"list": []}})
        self.assertFalse(res["ok"])
        self.assertIn("no farm plot exists", res["reason"])
        self.assertIn("build_farm_plot", res["fix"])

    def test_plot_under_construction_fails(self):
        res, _ = self._run(self._plot_state(stage=2))
        self.assertFalse(res["ok"])
        self.assertIn("still under construction", res["reason"])

    def test_mixed_light_fails(self):
        site = {"ok": True, "farm": {
            "soil_tiles": 5, "stone_tiles": 4, "other_tiles": 0,
            "light_tiles": 5, "total_tiles": 9, "light": "mixed",
            "biomes": ["MOUNTAIN"]}}
        res, _ = self._run(self._plot_state(), site=site)
        self.assertFalse(res["ok"])
        self.assertIn("mixed", res["reason"])

    def test_fallow_by_biome_fix_names_the_biome(self):
        # The farm-plan track's why names the biome; the fix must
        # too — the generic seeds/workshop/season advice helps a
        # biome-mismatched plot not at all. Both seeded crops
        # grow only in swamp; the plot is temperate forest.
        site = {"ok": True, "farm": {
            "soil_tiles": 9, "stone_tiles": 0, "other_tiles": 0,
            "light_tiles": 9, "total_tiles": 9, "light": "all",
            "biomes": ["FOREST_TEMPERATE_DECIDUOUS"]}}
        seeds = {"ok": True,
                 "by_plant": {
                     "REED_ROPE": {"units": 5, "in_wagon_units": 5,
                                   "stacks": 1},
                     "BILBERRY": {"units": 5, "in_wagon_units": 5,
                                  "stacks": 1}},
                 "total_stacks": 2}
        crops = {raw: {"ok": True, "crop": raw, "index": 186,
                       "depth_min": 0, "depth_max": 0,
                       "growdur": 300,
                       "seasons": ["SPRING", "SUMMER", "AUTUMN",
                                   "WINTER"],
                       "biome_flags": [
                           "BIOME_SWAMP_TEMPERATE_SALTWATER"],
                       "cur_season": 1, "cur_season_name": "summer"}
                 for raw in ("REED_ROPE", "BILBERRY")}
        res, _ = self._run(self._plot_state(), site=site,
                           seeds=seeds, crops=crops)
        self.assertFalse(res["ok"])
        self.assertIn("BIOME_FOREST_TEMPERATE_DECIDUOUS",
                      res["reason"])
        self.assertIn("BIOME_FOREST_TEMPERATE_DECIDUOUS",
                      res["fix"])
        self.assertIn("grows none of the seeds on hand", res["fix"])
        self.assertNotIn("gather plants to get seeds", res["fix"])

    def test_fallow_without_seeds_keeps_generic_fix(self):
        # No seeds at all: the fallow is the seeds' fault, not
        # the biome's — the fix stays the generic one,
        # byte-identical.
        site = {"ok": True, "farm": {
            "soil_tiles": 9, "stone_tiles": 0, "other_tiles": 0,
            "light_tiles": 9, "total_tiles": 9, "light": "all",
            "biomes": ["FOREST_TEMPERATE_DECIDUOUS"]}}
        seeds = {"ok": True, "by_plant": {}, "total_stacks": 0}
        res, _ = self._run(self._plot_state(), site=site,
                           seeds=seeds)
        self.assertFalse(res["ok"])
        self.assertNotIn("BIOME_", res["reason"])
        self.assertEqual(
            res["fix"],
            "Fix: gather plants to get seeds, build the workshop "
            "the industrial crop needs, or wait for next season.")

    def test_fallow_by_workshop_keeps_generic_fix(self):
        # Rope reed grows in the plot's biome but has no workshop
        # (no Farmers): the fallow is the workshop's fault — the
        # fix stays the generic one, byte-identical, and the
        # reason names no biome.
        site = {"ok": True, "farm": {
            "soil_tiles": 9, "stone_tiles": 0, "other_tiles": 0,
            "light_tiles": 9, "total_tiles": 9, "light": "all",
            "biomes": ["SWAMP_TEMPERATE_SALTWATER"]}}
        seeds = {"ok": True,
                 "by_plant": {
                     "REED_ROPE": {"units": 5, "in_wagon_units": 5,
                                   "stacks": 1}},
                 "total_stacks": 1}
        res, _ = self._run(self._plot_state(), site=site,
                           seeds=seeds)
        self.assertFalse(res["ok"])
        self.assertNotIn("BIOME_", res["reason"])
        self.assertEqual(
            res["fix"],
            "Fix: gather plants to get seeds, build the workshop "
            "the industrial crop needs, or wait for next season.")

    def test_dark_plot_plants_plump_helmets(self):
        res, calls = self._run(self._plot_state())
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["evidence"]["plant"],
                         "MUSHROOM_HELMET_PLUMP")
        self.assertEqual(calls["act"][0][0], "set_farm_crop")
        self.assertEqual(calls["act"][0][1]["building_id"], 1)
        self.assertEqual(calls["act"][0][1]["plant"],
                         "MUSHROOM_HELMET_PLUMP")
        self.assertIn("5 of 9 tiles", res["reason"])
        self.assertIn("staple", res["reason"])
        self.assertEqual(res["evidence"]["plants_found"], 5)
        self.assertEqual(res["evidence"]["plants_baseline"], 0)

    # The guard: jobs finishing is not proof — the task fails
    # honestly when no planted seed item of the crop species
    # appears on the plot (a farm crop is a seed item with
    # grow_counter, never a plant object; live 2026-12-13).

    def test_guard_fails_when_no_plant_grows(self):
        res, _ = self._run(self._plot_state(), plants_after=0)
        self.assertFalse(res["ok"])
        self.assertIn("no MUSHROOM_HELMET_PLUMP seed",
                      res["reason"])
        self.assertIn("nothing grew", res["reason"])
        self.assertEqual(res["evidence"]["plants_found"], 0)
        self.assertIn("re-run task:farm", res["fix"])

    def test_guard_counts_only_new_plants(self):
        # A previous crop's planted seed of the same species
        # already in the rect never satisfies the guard:
        # baseline 1, still 1 after.
        res, _ = self._run(self._plot_state(),
                           plants_before=1, plants_after=1)
        self.assertFalse(res["ok"])
        self.assertEqual(res["evidence"]["plants_found"], 0)
        self.assertEqual(res["evidence"]["plants_baseline"], 1)

    def test_guard_passes_on_new_plants_over_baseline(self):
        res, _ = self._run(self._plot_state(),
                           plants_before=1, plants_after=3)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["evidence"]["plants_found"], 2)
        self.assertIn("2 of 9 tiles growing", res["reason"])

    def test_guard_falls_back_to_one_plant_on_baseline_error(self):
        res, _ = self._run(self._plot_state(), baseline_error=True)
        self.assertTrue(res["ok"], res)
        self.assertIsNone(res["evidence"]["plants_baseline"])
        self.assertEqual(res["evidence"]["plants_found"], 5)

    # The F2 fix: a PlantSeeds job set unchanged for the stall
    # window is stuck, not slow — the task suspends it and fails
    # with the diagnosis instead of burning the whole wait.

    def test_stuck_job_suspended_and_fails(self):
        stuck = [{"id": 201, "type": "PlantSeeds",
                  "pos": [82, 82, 49]}]
        with mock.patch.object(daemon_mod, "FARM_JOB_STALL_S", 0.0):
            res, calls = self._run(
                self._plot_state(), jobs_sequence=[stuck],
                wait_calls=2)
        self.assertFalse(res["ok"])
        self.assertIn("stalled", res["reason"])
        self.assertIn("201", res["reason"])
        self.assertEqual(res["evidence"]["stuck_job_ids"], [201])
        self.assertEqual(res["evidence"]["suspended_job_ids"], [201])
        self.assertEqual([c for c in calls["act"]
                          if c[0] == "suspend_job"],
                         [("suspend_job", {"job_id": 201})])
        self.assertIn("Re-run task:farm", res["fix"])

    def test_suspended_job_does_not_block_finish(self):
        # A job a previous run left suspended neither satisfies
        # the appear wait nor blocks the finish wait: the fresh
        # job appears, the suspended one is ignored, the planting
        # verifies.
        jobs = [[{"id": 202, "type": "PlantSeeds",
                  "pos": [82, 82, 49]}],
                [{"id": 201, "type": "PlantSeeds", "suspend": True,
                  "pos": [82, 82, 49]}]]
        res, _ = self._run(self._plot_state(), jobs_sequence=jobs)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["evidence"]["plants_found"], 5)

    # The season plan (FARMING_PLAN.md Phase 1): the farm task
    # takes the plan's crop instead of its hardcoded choice. Dark
    # plots still default to plump helmets; light plots choose
    # from the full surface list, ranked by need, not by seed
    # count alone.

    def _light_site(self):
        return {"ok": True,
                "farm": {"soil_tiles": 9, "stone_tiles": 0,
                         "other_tiles": 0, "light_tiles": 9,
                         "total_tiles": 9, "light": "all",
                         "biomes": ["SWAMP_TEMPERATE_SALTWATER"]}}

    def _surface_seeds(self, **units):
        return {"ok": True,
                "by_plant": {raw: {"units": n, "in_wagon_units": 0,
                                   "stacks": 1}
                             for raw, n in units.items()},
                "total_stacks": len(units)}

    def _light_state(self):
        return {"buildings": {"list": [
            {"id": 1, "type": "FarmPlot", "x1": 90, "y1": 90,
             "x2": 92, "y2": 92, "z": 50, "construction_stage": 3},
            {"id": 7, "type": "Workshop", "subtype": "Farmers",
             "x1": 94, "y1": 94, "x2": 96, "y2": 96, "z": 50,
             "construction_stage": 3}]}}

    def test_light_plot_prefers_industrial_over_most_seeds(self):
        # Rope reed (thread, Farmers present) beats bilberry
        # (drink variety) with fewer seeds — need first, seed
        # count second. The old choice picked the most seeds.
        res, calls = self._run(
            self._light_state(), site=self._light_site(),
            seeds=self._surface_seeds(REED_ROPE=2, BILBERRY=9))
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls["act"][0][1]["plant"], "REED_ROPE")
        self.assertIn("industrial", res["reason"])

    def test_light_plot_falls_back_to_variety_without_workshop(self):
        state = {"buildings": {"list": [
            {"id": 1, "type": "FarmPlot", "x1": 90, "y1": 90,
             "x2": 92, "y2": 92, "z": 50,
             "construction_stage": 3}]}}
        res, calls = self._run(
            state, site=self._light_site(),
            seeds=self._surface_seeds(REED_ROPE=5, BILBERRY=5))
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls["act"][0][1]["plant"], "BILBERRY")

    def test_second_dark_plot_takes_the_industrial_crop(self):
        state = {"buildings": {"list": [
            {"id": 1, "type": "FarmPlot", "x1": 82, "y1": 82,
             "x2": 84, "y2": 84, "z": 49, "construction_stage": 3},
            {"id": 2, "type": "FarmPlot", "x1": 86, "y1": 82,
             "x2": 88, "y2": 84, "z": 49, "construction_stage": 3},
            {"id": 7, "type": "Workshop", "subtype": "Farmers",
             "x1": 94, "y1": 94, "x2": 96, "y2": 96, "z": 49,
             "construction_stage": 3}]}}
        seeds = {"ok": True,
                 "by_plant": {
                     "MUSHROOM_HELMET_PLUMP": {
                         "units": 9, "in_wagon_units": 0, "stacks": 1},
                     "GRASS_TAIL_PIG": {
                         "units": 5, "in_wagon_units": 0, "stacks": 1}},
                 "total_stacks": 2}
        res, calls = self._run(state, seeds=seeds,
                               task_kwargs={"building_id": 2})
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls["act"][0][1]["building_id"], 2)
        self.assertEqual(calls["act"][0][1]["plant"],
                         "GRASS_TAIL_PIG")

    def test_late_season_plan_skips_the_42_day_crop(self):
        # Summer day 44: 41 days left. Cave wheat (42 days) is
        # out of the plan; pig tail (25 days) is the second
        # plot's crop. The action would refuse it too — the plan
        # just never offers it.
        state = {"buildings": {"list": [
            {"id": 1, "type": "FarmPlot", "x1": 82, "y1": 82,
             "x2": 84, "y2": 84, "z": 49, "construction_stage": 3},
            {"id": 2, "type": "FarmPlot", "x1": 86, "y1": 82,
             "x2": 88, "y2": 84, "z": 49, "construction_stage": 3},
            {"id": 7, "type": "Workshop", "subtype": "Farmers",
             "x1": 94, "y1": 94, "x2": 96, "y2": 96, "z": 49,
             "construction_stage": 3},
            {"id": 8, "type": "Workshop", "subtype": "Quern",
             "x1": 97, "y1": 94, "x2": 99, "y2": 96, "z": 49,
             "construction_stage": 3}]}}
        seeds = {"ok": True,
                 "by_plant": {
                     "MUSHROOM_HELMET_PLUMP": {
                         "units": 9, "in_wagon_units": 0, "stacks": 1},
                     "GRASS_TAIL_PIG": {
                         "units": 5, "in_wagon_units": 0, "stacks": 1},
                     "GRASS_WHEAT_CAVE": {
                         "units": 5, "in_wagon_units": 0, "stacks": 1}},
                 "total_stacks": 3}
        res, calls = self._run(
            state, seeds=seeds, year_tick=100800 + 43 * 1200,
            task_kwargs={"building_id": 2})
        self.assertTrue(res["ok"], res)
        self.assertEqual(calls["act"][0][1]["plant"],
                         "GRASS_TAIL_PIG")

    def test_plan_fallow_when_no_crop_fits(self):
        res, calls = self._run(
            self._plot_state(),
            seeds={"ok": True, "by_plant": {}, "total_stacks": 0})
        self.assertFalse(res["ok"])
        self.assertIn("no crop can be planted", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_other_plot_jobs_do_not_satisfy_appear(self):
        # Scoping (2026-11-27): a PlantSeeds job on another plot's
        # tiles must not satisfy this task's appear wait — live, jobs
        # already pending on plot #2 satisfied the appear wait before
        # plot #5 had any job at all. The plot here is (82-84, 82-84,
        # z49); the job is at (100, 100, 49).
        res, _ = self._run(
            self._plot_state(),
            jobs_sequence=[[{"id": 301, "type": "PlantSeeds",
                             "pos": [100, 100, 49]}]])
        self.assertFalse(res["ok"])
        self.assertIn("no PlantSeeds job appeared", res["reason"])

    def test_other_plot_jobs_do_not_block_finish(self):
        # Scoping (2026-11-27): a PlantSeeds job on another plot's
        # tiles must not block this task's finish wait — live, plot
        # #2's summer jobs kept the finish wait alive for 350+ s
        # after plot #5's own job had finished.
        res, _ = self._run(
            self._plot_state(),
            jobs_sequence=[
                [{"id": 302, "type": "PlantSeeds",
                  "pos": [83, 83, 49]}],
                [{"id": 303, "type": "PlantSeeds",
                  "pos": [100, 100, 49]}]])
        self.assertTrue(res["ok"], res)

    def test_job_without_pos_counts(self):
        # A job with no pos cannot be placed, so it counts — fail
        # toward waiting, never toward a false appear or finish.
        res, _ = self._run(
            self._plot_state(),
            jobs_sequence=[[{"id": 304, "type": "PlantSeeds"}], []])
        self.assertTrue(res["ok"], res)

    def test_malformed_pos_counts(self):
        # A job whose pos is not a numeric 3-list (dict, wrong
        # length, non-numeric) cannot be placed, so it counts — a
        # malformed entry must never fake an appear or a finish.
        res, _ = self._run(
            self._plot_state(),
            jobs_sequence=[
                [{"id": 305, "type": "PlantSeeds",
                  "pos": {"x": 100, "y": 100, "z": 49}},
                 {"id": 306, "type": "PlantSeeds",
                  "pos": [100, 100]},
                 {"id": 307, "type": "PlantSeeds",
                  "pos": ["a", "b", "c"]}],
                []])
        self.assertTrue(res["ok"], res)

    def test_light_plot_picks_industrial_with_workshop(self):
        # Phase 1 (FARMING_PLAN.md): the light plot's crop is the
        # plan's, not the most seeds. Rope reed (thread, Farmers
        # present) beats longland grass in-tier on seeds; without
        # the workshop neither industrial crop is offered at all.
        # (The old most-seeds test is superseded: seed count is
        # the tiebreak inside a tier, never the ranking.)
        state = {"buildings": {"list": [
            {"id": 1, "type": "FarmPlot", "x1": 90, "y1": 90,
             "x2": 92, "y2": 92, "z": 50, "construction_stage": 3},
            {"id": 7, "type": "Workshop", "subtype": "Farmers",
             "x1": 94, "y1": 94, "x2": 96, "y2": 96, "z": 50,
             "construction_stage": 3}]}}
        res, calls = self._run(
            state, site=self._light_site(),
            seeds=self._surface_seeds(REED_ROPE=9,
                                      GRASS_LONGLAND=2))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["evidence"]["plant"], "REED_ROPE")
        self.assertEqual(calls["act"][0][1]["plant"], "REED_ROPE")

    def test_light_plot_picks_seeded_brewable(self):
        # LP-2 (2026-11-29): the live fort has no rope reed or
        # longland grass seeds — only bilberry (8), raspberry (5),
        # turnip (4), finger millet (3), kaniwa (2). The task must
        # plant the most-seeded brewable it knows, not fail for
        # want of the original two. Under the plan these are all
        # the variety tier, so most seeds still decides.
        site = {"ok": True, "farm": {
            "soil_tiles": 9, "stone_tiles": 0, "other_tiles": 0,
            "light_tiles": 9, "total_tiles": 9, "light": "all",
            "biomes": ["FOREST_TEMPERATE_DECIDUOUS"]}}
        res, calls = self._run(
            self._plot_state(), site=site,
            seeds=self._surface_seeds(
                BILBERRY=8, RASPBERRY=5, TURNIP=4, FINGER_MILLET=3,
                KANIWA=2))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["evidence"]["plant"], "BILBERRY")
        self.assertEqual(calls["act"][0][1]["plant"], "BILBERRY")

    def test_light_plot_no_plantable_crop_fails(self):
        res, calls = self._run(
            self._plot_state(), site=self._light_site(),
            seeds={"ok": True, "by_plant": {}, "total_stacks": 0})
        self.assertFalse(res["ok"])
        self.assertIn("no crop can be planted", res["reason"])
        self.assertEqual(calls["act"], [])

    def test_no_jobs_appearing_fails_with_diagnosis(self):
        res, _ = self._run(self._plot_state(), jobs_present=False)
        self.assertFalse(res["ok"])
        self.assertIn("no PlantSeeds job appeared", res["reason"])
        self.assertIn("wagon", res["fix"])


class TestCancelBoundaryOffline(unittest.TestCase):
    """A cancellation recorded AT the task's start tick belongs to
    the previous run, not this task: the game sits paused at that
    tick between runs, and the task reads its start state before
    queueing the job, so the job did not exist yet. Found live
    2026-11-27 (P0-4 attempt 3): attempt 2's brew cancellation
    at time=168635 was blamed on attempt 3's make_barrel, whose
    start_tick was also 168635, even though the barrel completed
    and the cancellation named a different job and dwarf. The
    filter is <=, not <."""

    def _state(self):
        return {
            "status": {"year_tick": 100000, "population": 7},
            "buildings": {"list": [
                {"id": 7, "type": "Workshop", "subtype": "Carpenters"},
                {"id": 8, "type": "Workshop", "subtype": "Still"}]},
            "stocks": {
                "by_material": [{"type": "PLANT", "brewable": True,
                                 "units": 5}],
                "empty_barrels": 3, "barrels": 5,
                "drink_units": 97, "food_units": 23,
                "wood_units": 117, "stone_units": 0},
            "jobs": {"list": []},
            "units": {"citizens": [{"id": 5409, "pos": [97, 97, 175]}]},
        }

    def _run_brew(self, reports):
        daemon = daemon_mod.Daemon()
        daemon.client = mock.Mock()
        state = self._state()
        calls = {"act": [], "job_id": [100]}

        def fake_collect(client, sections=None):
            if sections == ("jobs",):
                return {"jobs": {"list": []}}
            if sections == ("reports",):
                return {"reports": {"reports": reports}}
            return state

        def fake_act(client, action_name, **kw):
            if action_name not in actions.ACTIONS:
                raise ValueError(f"unknown action {action_name!r}")
            calls["act"].append((action_name, kw))
            calls["job_id"][0] += 1
            return actions.ActionResult(
                ok=True, action=action_name, before={}, after={},
                reason=f"{action_name} done",
                detail={"job_ids": [calls["job_id"][0]]})

        def fake_paused_read(client, fn):
            return fn()

        def fake_wait(client, fn, timeout):
            return fn()

        # The postcondition verifier (R2-2) is mocked to pass: the
        # fake game returns a fixed state, so a real verification
        # would see no effect and fail — this test is about the
        # cancellation boundary, not the verifier. The verifier
        # itself is covered by its own 75 tests, the wiring tests,
        # and the live proof.
        with mock.patch.object(daemon_mod.observe, "collect",
                               side_effect=fake_collect), \
            mock.patch.object(daemon_mod, "act",
                              side_effect=fake_act), \
            mock.patch("dfagent_harness.read_safety.paused_read",
                       side_effect=fake_paused_read), \
            mock.patch.object(actions, "_wait_for_paused",
                              side_effect=fake_wait), \
            mock.patch.object(
                daemon_mod.Daemon, "_verify_task_postcondition",
                return_value=Verdict("pass", "mocked pass")):
            return daemon.run_task("brew")

    def test_cancellation_at_start_tick_is_skipped(self):
        # The stale cancellation is from the previous run: same
        # tick as the start state, different job and dwarf. The
        # brew completed (job left the list), so it succeeds.
        res = self._run_brew([{
            "text": "Mestthos Zassezuk, Herbalist cancels "
                    "Brew drink from plant: Needs ",
            "time": 100000}])
        self.assertTrue(res["ok"], res)
        self.assertIn("completed", res["reason"])

    def test_cancellation_after_start_tick_fails(self):
        # A cancellation one tick after the start state is this
        # task's own job being cancelled: it must fail.
        res = self._run_brew([{
            "text": "Mestthos Zassezuk, Herbalist cancels "
                    "Brew drink from plant: Needs ",
            "time": 100001}])
        self.assertFalse(res["ok"], res)
        self.assertIn("cancelled", res["reason"])


@unittest.skipUnless(_game_is_up(), "no live game on %s:%d" % (HOST, PORT))
class TestTasksLive(unittest.TestCase):
    """The causal chains, live (paused reads and writes only — no
    unpause, no game time advances, no drink consumed)."""

    @classmethod
    def setUpClass(cls):
        cls.client = DFHackClient(HOST, PORT, timeout=180.0)
        cls.client.connect()
        cls.was_paused = actions.get_paused(cls.client)
        if not cls.was_paused:
            actions.set_paused(cls.client, True)
        cls.daemon = daemon_mod.Daemon()
        # The daemon normally connects its own client in start();
        # here the test supplies the shared one (the daemon is not
        # started — run_task only needs client + lock + state dir).
        cls.daemon.client = cls.client

    @classmethod
    def tearDownClass(cls):
        if not cls.was_paused:
            actions.set_paused(cls.client, False)
        cls.client.close()

    def test_brew_without_a_still_fails_fast(self):
        # The fort has no still (only a carpenter's workshop), so
        # the brew task must fail on the prerequisite (a still), not
        # queue a job that can never be worked.
        result = self.daemon.run_task("brew")
        self.assertFalse(result["ok"])
        self.assertIn("no still workshop exists", result["detail"])
        # The failure reason must be readable through the standard
        # "reason" field (the driver and the run log read it there).
        self.assertEqual(result["reason"], result["detail"])
        self.assertIn("no still workshop exists", result["reason"])

    def test_gather_uses_a_surface_box(self):
        # The gather box is derived from the live state (a probe for
        # shrubs on the surface), never the old hardcoded GATHER_BOX
        # (Athelunol z=42, solid rock here). Designating is a paused
        # write; the game stays paused, so no GatherPlants job
        # spawns and no drink is consumed. The designation is
        # cleared afterwards (mark=False) to leave no trace.
        from dfagent_harness import observe
        state = observe.collect(self.client)
        citizens = (state.get("units") or {}).get("citizens") or []
        self.assertGreater(len(citizens), 0)
        surface_z = min(c["pos"][2] for c in citizens if c.get("pos"))
        result = self.daemon.run_task("gather")
        self.assertTrue(result["ok"], result)
        # The box is on the surface (never z=42) and shrubs were
        # actually marked (the action's own before/after read-back).
        self.assertEqual(result["box"][2], surface_z)
        self.assertGreater(result["after"]["total"], 0)
        self.assertEqual(result["after"]["marked"],
                         result["after"]["total"])
        # Clean up: unmark the shrubs.
        actions.act(self.client, "designate_gather",
                    box=tuple(result["box"]), mark=False)

    def test_unknown_task_fails_cleanly(self):
        result = self.daemon.run_task("bogus_task")
        self.assertFalse(result["ok"])
        self.assertIn("unknown task", result["detail"])
        self.assertIn("unknown task", result["reason"])

class TestSingleTaskCancelOffline(unittest.TestCase):
    """_run_single_task cancels only on the task's own job.

    The generic queue_job path used to fail the task on the FIRST
    cancel report after start_tick, whatever it named — live
    2026-12-05 a brew completed and the task still failed on an
    unrelated go-drink cancel. These tests drive _run_single_task
    for brew with the same fake-act/fake-collect harness as
    TestSmeltTaskOffline, and assert the cancel match is by job
    display name (derived in jobs.lua, e.g. "Brew drink from
    plant") with the spec-derived name as fallback.
    """

    BREW_JOB = {"id": 13529, "type": "CustomReaction",
                "job_type": 211, "reaction": "BREW_DRINK_FROM_PLANT",
                "name": "Brew drink from plant", "worker": None}
    DRINK_CANCEL = ("Minkot Seshrakust, manager cancels Drink: "
                    "Too depressed.")
    BREW_CANCEL = ("Kogan Zimdoren, Bone Carver cancels Brew drink "
                   "from plant: No empty barrel.")
    BARREL_CANCEL = ("Minkot Seshrakust, manager cancels Make wooden "
                     "barrel: Needs plant logs.")

    def _daemon(self):
        daemon = daemon_mod.Daemon()
        daemon.client = mock.Mock()
        return daemon

    def _state(self, jobs):
        return {
            "status": {"year": 243, "year_tick": 100800,
                       "paused": True},
            "buildings": {"list": [
                {"id": 12, "type": "Workshop", "subtype": "Still",
                 "pos": [1, 2, 3]}]},
            "stocks": {
                "brewable_stacks": 10, "empty_barrels": 12,
                "barrels": 15,
                "by_material": [
                    {"material": "PLANT_MAT:MUSHROOM_HELMET_PLUMP:PLANT",
                     "units": 10, "brewable": True}]},
            "jobs": {"list": jobs},
            "units": {"list": []},
        }

    def _run(self, reports, jobs_first=None, patch_derived=None):
        """Run task:brew count=1 with the given cancel reports.

        jobs_first is the jobs list the name-capture collect sees
        (defaults to the brew job with its live name); later jobs
        collects see an empty list (the job left). patch_derived
        replaces _task_cancel_names' return (None keeps it).
        """
        daemon = self._daemon()
        jobs_calls = {"n": 0}

        def fake_collect(client, sections=None, **kwargs):
            if sections == ("reports",):
                return {"reports": {"reports": reports}}
            if sections == ("jobs",):
                jobs_calls["n"] += 1
                if jobs_calls["n"] == 1:
                    return {"jobs": {"list": jobs_first
                                     if jobs_first is not None
                                     else [dict(self.BREW_JOB)]}}
                return {"jobs": {"list": []}}
            return self._state([])

        def fake_act(client, name, **kwargs):
            self.assertEqual(name, "queue_job")
            return actions.ActionResult(
                ok=True, action=name, detail={"job_ids": [13529]})

        def fake_wait(client, fn, timeout=None):
            return fn()

        patches = [
            mock.patch.object(daemon_mod, "act",
                              side_effect=fake_act),
            mock.patch.object(daemon_mod.observe, "collect",
                              side_effect=fake_collect),
            mock.patch.object(actions, "_wait_for_paused",
                              side_effect=fake_wait),
            mock.patch.object(
                read_safety, "paused_read",
                lambda client, fn: fn()),
            mock.patch.object(
                daemon_mod.Daemon, "_verify_task_postcondition",
                return_value=Verdict("pass", "brew complete")),
        ]
        if patch_derived is not None:
            patches.append(mock.patch.object(
                daemon_mod, "_task_cancel_names",
                return_value=patch_derived))
        for patch in patches:
            patch.start()
        try:
            return daemon.run_task("brew", count=1)
        finally:
            for patch in reversed(patches):
                patch.stop()

    def test_wait_pause_failure_is_a_task_failure_not_a_transport(self):
        # 2026-12-05: a wait whose pause control fails (_Fail: a modal
        # held the pause, no keypress allowed) must end the TASK with
        # its own reason. Unhandled it reached the HTTP net and read
        # "502 handler failed at the transport" while the game and
        # RPC were healthy (affordance Arm B tick 1).
        daemon = self._daemon()

        def fake_collect(client, sections=None, **kwargs):
            if sections == ("jobs",):
                return {"jobs": {"list": [dict(self.BREW_JOB)]}}
            return self._state([dict(self.BREW_JOB)])

        def fake_act(client, name, **kwargs):
            self.assertEqual(name, "queue_job")
            return actions.ActionResult(
                ok=True, action=name, detail={"job_ids": [13529]})

        def fake_wait(client, fn, timeout=None):
            raise actions._Fail(
                "verification",
                "pause flag did not stick: wanted False, got True "
                "(Space fallback disabled: no playable focus)")

        with mock.patch.object(daemon_mod, "act", side_effect=fake_act), \
                mock.patch.object(daemon_mod.observe, "collect",
                                  side_effect=fake_collect), \
                mock.patch.object(actions, "_wait_for_paused",
                                  side_effect=fake_wait), \
                mock.patch.object(read_safety, "paused_read",
                                  lambda client, fn: fn()):
            result = daemon.run_task("brew", count=1)
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["action"], "task:brew")
        self.assertEqual(result["reason"], result["detail"])
        self.assertIn("completion wait failed", result["reason"])
        self.assertIn("did not stick", result["reason"])
        self.assertIn("retry the task", result.get("fix") or "")
        self.assertEqual(result["evidence"]["job_ids"], [13529])

    def test_unrelated_drink_cancel_ignored(self):
        result = self._run(
            [{"time": 100900, "text": self.DRINK_CANCEL}])
        self.assertTrue(result["ok"], result)
        self.assertIn(self.DRINK_CANCEL,
                      result["evidence"].get("ignored_cancels") or [])
        self.assertEqual(result["evidence"]["job_ids"], [13529])

    def test_unrelated_barrel_cancel_ignored(self):
        result = self._run(
            [{"time": 100900, "text": self.BARREL_CANCEL}])
        self.assertTrue(result["ok"], result)
        self.assertIn(self.BARREL_CANCEL,
                      result["evidence"].get("ignored_cancels") or [])

    def test_same_job_cancel_fails(self):
        result = self._run(
            [{"year": 243, "time": 100900, "text": self.BREW_CANCEL}])
        self.assertFalse(result["ok"])
        self.assertIn("cancelled", result["reason"])
        self.assertIn("Brew drink from plant", result["reason"])

    def test_old_same_job_cancel_ignored(self):
        # At the start tick: predates the task (the <= boundary).
        result = self._run(
            [{"time": 100800, "text": self.BREW_CANCEL}])
        self.assertTrue(result["ok"], result)

    def test_previous_year_same_job_cancel_ignored(self):
        # The year boundary wrapped: a same-job cancel from the
        # previous year (time 378129 > start_tick 100800, but year
        # 242 < 243) predates the task and must not fail it — live
        # 2026-12-05 a brew task started in year 244 failed on a
        # year-243 Drink cancel by the time-only test.
        result = self._run(
            [{"year": 242, "time": 378129, "text": self.BREW_CANCEL}])
        self.assertTrue(result["ok"], result)
        self.assertNotIn("ignored_cancels", result["evidence"])

    def test_same_job_cancel_beats_unrelated(self):
        result = self._run([
            {"time": 100950, "text": self.DRINK_CANCEL},
            {"time": 100900, "text": self.BREW_CANCEL},
        ])
        self.assertFalse(result["ok"])
        self.assertIn("Brew drink from plant", result["reason"])
        self.assertNotIn("Too depressed", result["reason"])

    def test_live_name_used_when_derivation_empty(self):
        result = self._run(
            [{"time": 100900, "text": self.BREW_CANCEL}],
            patch_derived=set())
        self.assertFalse(result["ok"])
        self.assertIn("Brew drink from plant", result["reason"])

    def test_derivation_used_when_no_live_name(self):
        job = dict(self.BREW_JOB)
        del job["name"]
        result = self._run(
            [{"time": 100900, "text": self.BREW_CANCEL}],
            jobs_first=[job])
        self.assertFalse(result["ok"])
        self.assertIn("Brew drink from plant", result["reason"])
        result = self._run(
            [{"time": 100900, "text": self.DRINK_CANCEL}],
            jobs_first=[job])
        self.assertTrue(result["ok"], result)

    def test_report_after_start(self):
        after = daemon_mod._report_after_start
        self.assertTrue(after({"year": 243, "time": 100900},
                              243, 100800))
        self.assertFalse(after({"year": 243, "time": 100800},
                               243, 100800))
        self.assertFalse(after({"year": 243, "time": 100700},
                               243, 100800))
        # Previous year, later time: before the start (the wrap).
        self.assertFalse(after({"year": 242, "time": 378129},
                               243, 100800))
        # Missing year on either side: time-only fallback.
        self.assertTrue(after({"time": 100900}, 243, 100800))
        self.assertTrue(after({"year": 243, "time": 100900},
                              None, 100800))
        self.assertFalse(after({"time": 100800}, 243, 100800))
        # Missing time: cannot order, so do not exclude.
        self.assertTrue(after({"year": 243}, 243, 100800))
        self.assertTrue(after({"year": 243, "time": 100900},
                              243, None))

    def test_cancel_job_name_parsing(self):
        # The helper moved to cancel_names (shared with events);
        # daemon re-exports only what it uses.
        self.assertEqual(
            cancel_names._cancel_job_name(self.BREW_CANCEL),
            "brew drink from plant")
        self.assertEqual(
            cancel_names._cancel_job_name(self.DRINK_CANCEL), "drink")
        self.assertIsNone(
            cancel_names._cancel_job_name("No cancellation here"))
        self.assertIsNone(cancel_names._cancel_job_name("Minkot cancels"))

    def test_display_name_from_code(self):
        self.assertEqual(
            daemon_mod._display_name_from_code("BREW_DRINK_FROM_PLANT"),
            "brew drink from plant")
        self.assertEqual(
            daemon_mod._display_name_from_code("MAKE WOODEN BED"),
            "make wooden bed")
        self.assertEqual(
            daemon_mod._display_name_from_code("MakeCharcoal"),
            "make charcoal")
        self.assertEqual(
            daemon_mod._display_name_from_code("MakeArmor"),
            "make armor")

    def test_cancel_names_job_segment_equality(self):
        names = {"brew drink from plant"}
        self.assertTrue(
            daemon_mod._cancel_names_job(self.BREW_CANCEL, names))
        growth = ("Urist McDwarf, Brewer cancels Brew drink from "
                  "plant growth: Needs unrotten plants.")
        self.assertFalse(
            daemon_mod._cancel_names_job(growth, names))
        self.assertFalse(
            daemon_mod._cancel_names_job(self.DRINK_CANCEL, names))
        # Case-insensitive segment.
        self.assertTrue(
            daemon_mod._cancel_names_job(self.BREW_CANCEL.upper(),
                                         names))
        # No parseable segment: substring fallback still catches a
        # same-job cancel, and ignores an unrelated one.
        self.assertTrue(daemon_mod._cancel_names_job(
            "Brew drink from plant cancelled", names))
        self.assertFalse(daemon_mod._cancel_names_job(
            "Drink cancelled", names))
        # No names at all: nothing matches (a task that could not
        # name its job never fails on a cancel).
        self.assertFalse(
            daemon_mod._cancel_names_job(self.BREW_CANCEL, set()))


if __name__ == "__main__":
    unittest.main()

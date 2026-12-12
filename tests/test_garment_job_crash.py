"""Garment-job crash fix + save remediation (2026-12-08 root cause).

DF renders a garment/weapon job's name from
raws.itemdefs.<type>[job.item_subtype]; a job left at
item_type/item_subtype -1 reads one pointer before the table and
aborts ~8 s after unpause (56 SIGABRTs). Three layers are pinned
here: creation guards (queue_job / manager_order_create / the Lua
helpers refuse the bare shape), the repair scan's Python contract
(malformed Lua JSON fails closed), and the daemon gate (never
unpause a fort whose itemdef jobs are unproven/unrepairable).
The Lua scan itself is live-proven by the coordinator on a
scratch copy of the pulled save; offline, its source shape is
guarded like act_job.lua's in test_actions.py.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions  # noqa: E402
from dfagent_harness.daemon import Daemon, DaemonConfig  # noqa: E402

from test_actions import FakeGame, _run_with_fake  # noqa: E402


class TestDirectQueueRefusals(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        self.game.buildings += [
            {"id": 9, "type": "Workshop", "subtype": "Forge",
             "jobs": 0}]

    def test_manager_order_only_jobs_refused_direct(self):
        # make_weapon direct is the crash shape itself (bare
        # MakeWeapon job, item_subtype -1); cook/smelt direct
        # silently produce nothing. All three refuse at the
        # action layer and queue nothing.
        for job, order_type in (("make_weapon", "MakeWeapon"),
                                ("smelt_ore", "SmeltOre"),
                                ("cook", "PrepareMeal")):
            with self.subTest(job=job):
                r = actions.act(self.client, "queue_job",
                                building_id=9, job=job)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
                self.assertIn(order_type, r.reason)
        self.assertEqual(
            [c for c in self.game.calls if c[0] == "act_job.lua"],
            [])


class TestManagerOrderItemdefGuards(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_bare_garment_orders_refused(self):
        for job_type, want in (("MakeArmor", "ARMOR"),
                               ("MakePants", "PANTS"),
                               ("MakeGloves", "GLOVES"),
                               ("MakeHelm", "HELM"),
                               ("MakeShoes", "SHOES")):
            with self.subTest(job_type=job_type):
                r = actions.act(self.client, "manager_order_create",
                                job_type=job_type, amount=1)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
                self.assertIn(want, r.reason)
        self.assertEqual(self.game.orders, [])

    def test_garment_order_wrong_item_type_refused(self):
        r = actions.act(self.client, "manager_order_create",
                        job_type="MakeArmor", amount=1,
                        item_type="PANTS", item_subtype=0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.orders, [])

    def test_named_garment_order_accepted(self):
        r = actions.act(self.client, "manager_order_create",
                        job_type="MakeArmor", amount=1,
                        item_type="ARMOR", item_subtype=2)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(self.game.orders[0]["item_type"], "ARMOR")
        self.assertEqual(self.game.orders[0]["item_subtype"], 2)

    def test_half_named_and_negative_subtype_refused(self):
        # Malformed-input table: every half/negative/typed-wrong
        # pair is a precondition, never an order in the game.
        cases = [
            {"item_type": "WEAPON"},
            {"item_subtype": 3},
            {"item_type": "WEAPON", "item_subtype": -1},
            {"item_type": "WEAPON", "item_subtype": True},
            {"item_type": "WEAPON", "item_subtype": "3"},
            {"item_type": "", "item_subtype": 3},
            {"item_type": 7, "item_subtype": 3},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                r = actions.act(self.client, "manager_order_create",
                                job_type="MakeWeapon", amount=1,
                                **kwargs)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.orders, [])

    def test_itemdef_order_types_derived_from_specs(self):
        types = actions._itemdef_order_types()
        self.assertEqual(types, {
            "MakeWeapon": "WEAPON", "MakeShoes": "SHOES",
            "MakeArmor": "ARMOR", "MakePants": "PANTS",
            "MakeGloves": "GLOVES", "MakeHelm": "HELM",
            # 2026-12-11 structural extension, live-checked
            # 2026-12-12 (proof/small-fixes-live/PROOF.md):
            # Shield/Ammo/TrapComponent bare orders abort DF;
            # Toy/Tool bare orders complete vacuously. All five
            # stay guarded.
            "MakeShield": "SHIELD", "MakeAmmo": "AMMO",
            "MakeTrapComponent": "TRAPCOMP", "MakeToy": "TOY",
            "MakeTool": "TOOL"})

    def test_bare_subtype_product_orders_refused(self):
        for job_type, want in (("MakeShield", "SHIELD"),
                               ("MakeAmmo", "AMMO"),
                               ("MakeTrapComponent", "TRAPCOMP"),
                               ("MakeToy", "TOY"),
                               ("MakeTool", "TOOL")):
            with self.subTest(job_type=job_type):
                r = actions.act(self.client, "manager_order_create",
                                job_type=job_type, amount=1)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
                self.assertIn(want, r.reason)
                named = actions.act(
                    self.client, "manager_order_create",
                    job_type=job_type, amount=1,
                    item_type=want, item_subtype=0)
                self.assertTrue(named.ok, named.reason)


    def test_bare_toy_tool_refusal_names_vacuous_completion(self):
        # Live 2026-12-12: bare MakeToy/MakeTool orders do NOT
        # abort — they complete as "Make unknown material
        # Toy/Tool" producing nothing. The refusal must say
        # that, not claim an abort; the abort types keep the
        # abort wording.
        for job_type in ("MakeToy", "MakeTool"):
            with self.subTest(job_type=job_type):
                r = actions.act(self.client, "manager_order_create",
                                job_type=job_type, amount=1)
                self.assertFalse(r.ok)
                self.assertIn("vacuously", r.reason)
                self.assertNotIn("abort", r.reason)
        for job_type in ("MakeShield", "MakeAmmo",
                         "MakeTrapComponent"):
            with self.subTest(job_type=job_type):
                r = actions.act(self.client, "manager_order_create",
                                job_type=job_type, amount=1)
                self.assertFalse(r.ok)
                self.assertIn("abort", r.reason)
        self.assertEqual(self.game.orders, [])

    def test_malformed_order_inputs_refused(self):
        # 2026-12-12 live-proofs-prep audit: amount="2" crashed
        # TypeError, amount=True/1.5 and mat_index="x"/True
        # reached Lua, job_type=[...] crashed unhashable, and
        # SmeltOre mat_index=-1 bypassed the bare-order guard
        # (-1 IS the bare shape). Every shape is a named
        # precondition and creates no order.
        cases = [
            {"job_type": "ConstructCoffin", "amount": "2"},
            {"job_type": "ConstructCoffin", "amount": True},
            {"job_type": "ConstructCoffin", "amount": 1.5},
            {"job_type": "ConstructCoffin", "amount": 0},
            {"job_type": "ConstructCoffin", "amount": None},
            {"job_type": ["MakeShield"], "amount": 1},
            {"job_type": None, "amount": 1},
            {"job_type": "", "amount": 1},
            {"job_type": 73, "amount": 1},
            {"job_type": "SmeltOre", "amount": 1,
             "mat_index": -1},
            {"job_type": "SmeltOre", "amount": 1,
             "mat_index": "189"},
            {"job_type": "SmeltOre", "amount": 1,
             "mat_index": True},
            {"job_type": "SmeltOre", "amount": 1,
             "mat_type": -2, "mat_index": 189},
            {"job_type": "MakeChain", "amount": 1,
             "mat_index": 1.5},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                r = actions.act(self.client,
                                "manager_order_create", **kwargs)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.orders, [])


class TestRepairContract(unittest.TestCase):
    """repair_itemdef_jobs: params from JOB_SPECS, malformed
    helper output fails closed (never 'clean')."""

    def _client_returning(self, payload):
        client = mock.Mock()
        client.run_lua_json.return_value = payload
        return client

    def test_params_carry_every_garment_product(self):
        client = self._client_returning({
            "ok": True, "scanned_jobs": 3, "scanned_orders": 1,
            "repaired": [], "removed_orders": [],
            "unrepairable": []})
        out = actions.repair_itemdef_jobs(client)
        self.assertEqual(out["scanned_jobs"], 3)
        code = client.run_lua_json.call_args[0][0]
        # PARAMS strings are byte-escaped by _lua_str; the job
        # type ids are the readable shape (101/102/103/117/118
        # garments — live df.job_type values).
        for job_type in (101, 102, 103, 117, 118):
            self.assertIn(f"job_type = {job_type}", code)
        # The abort types ride as remove_order_types (live
        # 2026-12-12): weapon 97, shield 119, ammo 131,
        # trap component 142. Toy 125 / tool 218 are absent —
        # their bare orders complete vacuously, no repair.
        self.assertIn("remove_order_types", code)
        for job_type in (97, 119, 131, 142):
            self.assertIn(f"job_type = {job_type}", code)
        self.assertNotIn("job_type = 125", code)
        self.assertNotIn("job_type = 218", code)
        self.assertNotIn("weapon_job_type", code)

    def test_repair_types_match_live_fixture(self):
        import json
        fixture = json.loads(
            (Path(__file__).parent / "fixtures"
             / "runtime-enums-0.47.05-r8.json").read_text())
        live_index = {name: i for i, name
                      in enumerate(fixture["job_types"]) if name}
        self.assertEqual(
            set(actions._ITEMDEF_REPAIR_TYPES),
            {"MakeWeapon", "MakeShield", "MakeAmmo",
             "MakeTrapComponent"})
        for name, (job_type_id, item_type) in \
                actions._ITEMDEF_REPAIR_TYPES.items():
            self.assertEqual(live_index[name], job_type_id, name)
            self.assertEqual(
                actions._ITEMDEF_ORDER_TYPES_EXTRA[name],
                item_type, name)

    def test_malformed_reports_fail_closed(self):
        bad_payloads = [
            {"ok": True, "scanned_jobs": 1, "scanned_orders": 0,
             "repaired": "x", "removed_orders": [],
             "unrepairable": []},
            {"ok": True, "scanned_jobs": 1, "scanned_orders": 0,
             "repaired": [42], "removed_orders": [],
             "unrepairable": []},
            {"ok": True, "scanned_jobs": True, "scanned_orders": 0,
             "repaired": [], "removed_orders": [],
             "unrepairable": []},
            {"ok": True, "scanned_jobs": -1, "scanned_orders": 0,
             "repaired": [], "removed_orders": [],
             "unrepairable": []},
            {"ok": False, "error": "boom"},
            ["not", "a", "dict"],
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(Exception):
                    actions.repair_itemdef_jobs(
                        self._client_returning(payload))

    def test_repair_lua_shape(self):
        src = (actions._LUA_DIR
               / "repair_itemdef_jobs.lua").read_text()
        # Repairs from the spec pair, removes bare abort-type
        # orders, never removeJob/suspends a job (zombie/render
        # traps).
        self.assertIn("job.item_subtype = spec.item_subtype", src)
        self.assertIn("world.manager_orders:erase(idx)", src)
        self.assertIn("remove_by_job_type", src)
        self.assertIn("unrepairable", src)
        self.assertNotIn("dfhack.job.removeJob", src)
        self.assertNotIn("flags.suspend", src)

    def test_act_job_lua_refuses_bare_itemdef(self):
        src = (actions._LUA_DIR / "act_job.lua").read_text()
        self.assertIn("ITEMDEF_JOB_TYPES", src)
        # Abort types live-proven 2026-12-12 join the direct-job
        # refusal; Toy/Tool (vacuous, no abort) do not.
        for name in ("MakeShield", "MakeAmmo",
                     "MakeTrapComponent"):
            self.assertIn(f"df.job_type.{name}", src)
        self.assertNotIn("df.job_type.MakeToy", src)
        self.assertNotIn("df.job_type.MakeTool", src)
        self.assertIn("needs a product item_type/subtype", src)
        # job_items validated before the first job is created.
        self.assertLess(src.index("Validate job_items BEFORE"),
                        src.index("local made = {}"))

    def test_act_order_lua_validates_subtype_range(self):
        src = (actions._LUA_DIR / "act_order.lua").read_text()
        self.assertIn("getSubtypeCount(o.item_type)", src)
        self.assertIn("out of range", src)


class TestGarmentCancelName(unittest.TestCase):
    def test_jobs_lua_derives_subtype_noun(self):
        # Live 2026-12-12: mat -1 make_shirt/make_trousers
        # cancelled as "Make unknown material shirt/trousers"
        # — the noun is the product subtype def name, not the
        # job-type noun (armor/pants).
        src = (actions._LUA_DIR / "jobs.lua").read_text()
        self.assertIn("getSubtypeDef", src)
        self.assertIn("MakeArmor = 'ARMOR'", src)
        self.assertIn("MakePants = 'PANTS'", src)
        self.assertIn('"make unknown material " .. noun', src)


class TestDaemonRepairGate(unittest.TestCase):
    def _daemon(self, tmp):
        daemon = Daemon(
            config=DaemonConfig(df_dir=str(Path(tmp) / "df")),
            state_dir=Path(tmp))
        daemon.client = mock.Mock()
        return daemon

    def _close(self, daemon):
        daemon.journal.close()
        daemon.store.close()

    def _report(self, **over):
        report = {"ok": True, "scanned_jobs": 5,
                  "scanned_orders": 1, "repaired": [],
                  "removed_orders": [], "unrepairable": []}
        report.update(over)
        return report

    def test_clean_scan_clears_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._itemdef_repair_pending = True
            with mock.patch(
                    "dfagent_harness.daemon.repair_itemdef_jobs",
                    return_value=self._report()):
                self.assertTrue(daemon._repair_itemdef_jobs())
            self.assertFalse(daemon._itemdef_repair_pending)
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)

    def test_empty_scan_stays_pending_but_not_paused(self):
        # Title screen / no fort: nothing scanned is not proof.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._itemdef_repair_pending = True
            with mock.patch(
                    "dfagent_harness.daemon.repair_itemdef_jobs",
                    return_value=self._report(scanned_jobs=0,
                                              scanned_orders=0)):
                self.assertTrue(daemon._repair_itemdef_jobs())
            self.assertTrue(daemon._itemdef_repair_pending)
            self.assertFalse(daemon._loop_paused)
            self._close(daemon)

    def test_unrepairable_pauses_loop_and_blocks_unpause(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._itemdef_repair_pending = True
            report = self._report(unrepairable=[{
                "kind": "job", "id": 42, "job_type": "MakeWeapon",
                "reason": "names no valid weapon"}])
            with mock.patch(
                    "dfagent_harness.daemon.repair_itemdef_jobs",
                    return_value=report), \
                mock.patch("dfagent_harness.daemon.get_paused",
                           return_value=True), \
                mock.patch("dfagent_harness.daemon.set_paused") \
                    as fake_set:
                daemon._unpause_at_tick_end()
            fake_set.assert_not_called()
            self.assertTrue(daemon._loop_paused)
            self.assertTrue(daemon._itemdef_repair_pending)
            self._close(daemon)

    def test_repair_failure_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._itemdef_repair_pending = True
            with mock.patch(
                    "dfagent_harness.daemon.repair_itemdef_jobs",
                    side_effect=RuntimeError("rpc down")):
                self.assertFalse(daemon._repair_itemdef_jobs())
            self.assertTrue(daemon._loop_paused)
            self.assertTrue(daemon._itemdef_repair_pending)
            self._close(daemon)

    def test_pending_gate_repairs_then_unpauses(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._itemdef_repair_pending = True
            recorded = []
            with mock.patch(
                    "dfagent_harness.daemon.repair_itemdef_jobs",
                    return_value=self._report(
                        repaired=[{"kind": "job", "id": 7,
                                   "job_type": "MakeArmor"}])), \
                mock.patch("dfagent_harness.daemon.get_paused",
                           return_value=True), \
                mock.patch(
                    "dfagent_harness.daemon.set_paused",
                    side_effect=lambda c, p, send_space=True:
                    recorded.append(p)):
                daemon._unpause_at_tick_end()
            self.assertEqual(recorded, [False])
            self.assertFalse(daemon._itemdef_repair_pending)
            self._close(daemon)

    def test_fort_change_repends_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = self._daemon(tmp)
            daemon._itemdef_repair_pending = False
            daemon._on_fort_change("old-fort", "new-fort")
            self.assertTrue(daemon._itemdef_repair_pending)
            self._close(daemon)


if __name__ == "__main__":
    unittest.main()

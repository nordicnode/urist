"""R2-21 animal handling: pure logic + route + action shaping.

Fixture values are live-grounded (scratch clean base
125-04-01, 2026-12-12): yak unit 5418 female grazer 464
milkable, water buffalo 5419, dogs 5414/5415, cats 5416/5417,
sex 0 = female. The live proof is proof/r2-21-farming/.
"""
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "src"))

from dfagent_harness import actions, animals  # noqa: E402


def _animal(**over):
    base = {
        "id": 5418, "race": "YAK", "sex": 0, "age": 5.87,
        "pos": [47, 13, 179], "owner": None, "grazer": 464,
        "milkable": True, "milk_ready": True,
        "milk_counter": None, "shearable": False,
        "shear_ready": False, "egg_layer": False,
        "pregnant": False, "marked_slaughter": False,
        "gelded": False, "marked_gelding": False,
        "pasture": None, "pasture_ref": None,
        "pasture_listed": None, "training_level": 7,
        "wound_count": 0, "job": None,
    }
    base.update(over)
    return base


def _payload(animal_list=None, pastures=None):
    return {"ok": True, "probe": "animals",
            "animals": animal_list if animal_list is not None
            else [_animal()],
            "pastures": pastures or []}


class TestNormalize:
    def test_live_yak(self):
        out = animals.normalize_probe(_payload())
        yak = out["animals"][0]
        assert yak["sex_name"] == "female"
        # 20000/464 = 43.1 -> 44 tiles (wiki rule, §4.1).
        assert yak["pasture_tiles_needed"] == 44

    def test_pasture_capacity(self):
        pasture = {"id": 8, "pos": [60, 60, 179], "width": 5,
                   "height": 5, "tiles": 25, "active": True,
                   "assigned": [5418]}
        out = animals.normalize_probe(_payload(
            [_animal(pasture=8, pasture_ref=8,
                     pasture_listed=8)], [pasture]))
        assert out["pastures"][0]["tiles_needed"] == 44
        assert out["pastures"][0]["over_capacity"] is True

    @pytest.mark.parametrize("mutate", [
        lambda p: p.update(ok=False, error="boom"),
        lambda p: p.update(animals={}),
        lambda p: p.update(pastures="x"),
        lambda p: p["animals"][0].update(id="5418"),
        lambda p: p["animals"][0].update(id=True),
        lambda p: p["animals"][0].update(sex=2),
        lambda p: p["animals"][0].update(race=""),
        lambda p: p["animals"][0].update(pos=[47, 13]),
        lambda p: p["animals"][0].update(pos=[47, 13, "z"]),
        lambda p: p["animals"][0].update(milk_ready=1),
        lambda p: p["animals"][0].update(owner="unit_1"),
        lambda p: p["animals"][0].update(age="old"),
        # Half-written pasture assignment must not summarise.
        lambda p: p["animals"][0].update(pasture_ref=8),
        lambda p: p["animals"].append(_animal()),
        lambda p: p.update(pastures=[{
            "id": 8, "pos": [0, 0, 179], "width": 5,
            "height": 5, "tiles": 24, "active": True,
            "assigned": []}]),
        lambda p: p.update(pastures=[{
            "id": 8, "pos": [0, 0, 179], "width": 5,
            "height": 5, "tiles": 25, "active": "yes",
            "assigned": []}]),
        lambda p: p.update(pastures=[{
            "id": 8, "pos": [0, 0, 179], "width": 5,
            "height": 5, "tiles": 25, "active": True,
            "assigned": ["5418"]}]),
    ])
    def test_malformed_refused(self, mutate):
        payload = _payload()
        mutate(payload)
        with pytest.raises(ValueError):
            animals.normalize_probe(payload)

    def test_absent_optionals_are_null(self):
        # Lua JSON drops nil: the live probe omits pasture/
        # owner/milk_counter keys entirely when unset.
        yak = _animal()
        for field in ("owner", "pasture", "pasture_ref",
                      "pasture_listed", "milk_counter", "job"):
            del yak[field]
        out = animals.normalize_probe(_payload([yak]))
        assert out["animals"][0]["pasture"] is None
        assert animals.summarize(out)["grazers_unpastured"] \
            == [5418]

    def test_non_object_refused(self):
        with pytest.raises(ValueError):
            animals.normalize_probe([1, 2])


class TestSummarize:
    def test_guidance_names_grazer_and_milk(self):
        dog = _animal(id=5414, race="DOG", grazer=0,
                      milkable=False, milk_ready=False,
                      marked_slaughter=True)
        out = animals.normalize_probe(_payload([_animal(), dog]))
        summary = animals.summarize(out)
        assert summary["count"] == 2
        assert summary["grazers_unpastured"] == [5418]
        assert summary["milk_ready"] == [5418]
        assert summary["marked_slaughter"] == [5414]
        text = "\n".join(summary["guidance"])
        assert "assign_pasture" in text
        assert "milk_creature" in text
        assert "mark_slaughter" in text

    def test_quiet_when_pastured_and_not_ready(self):
        yak = _animal(pasture=8, pasture_ref=8, pasture_listed=8,
                      milk_ready=False, milk_counter=12000)
        pasture = {"id": 8, "pos": [0, 0, 179], "width": 7,
                   "height": 7, "tiles": 49, "active": True,
                   "assigned": [5418]}
        out = animals.normalize_probe(_payload([yak], [pasture]))
        summary = animals.summarize(out)
        assert summary["guidance"] == []
        assert summary["pastures_over_capacity"] == []


class TestActions:
    def test_registered(self):
        for name in ("assign_pasture", "unassign_pasture",
                     "mark_slaughter"):
            assert name in actions.ACTIONS
        assert actions.JOB_SPECS["milk_creature"]["job_type"] \
            == 109
        assert actions.JOB_SPECS["shear_creature"]["job_type"] \
            == 214

    def test_bad_ids_refused_before_game(self):
        client = mock.Mock()
        for call in (
                lambda: actions.assign_pasture(client, "x", 8),
                lambda: actions.assign_pasture(client, 5418, -1),
                lambda: actions.assign_pasture(client, True, 8),
                lambda: actions.unassign_pasture(client, None),
                lambda: actions.mark_slaughter(client, 5414,
                                               enable="yes")):
            with pytest.raises(actions._Fail):
                call()
        client.run_lua_json.assert_not_called()

    def test_assign_shapes_result(self):
        client = mock.Mock()
        with mock.patch.object(
                actions, "_helper_or_fail",
                return_value={
                    "ok": True, "op": "assign_pasture",
                    "unit_id": 5418, "race": "YAK",
                    "building_id": 8, "before_pasture": None,
                    "zone_tiles": 49, "zone_pos": [0, 0, 179],
                    "pos": [47, 13, 179]}) as helper:
            res = actions.assign_pasture(client, 5418, 8)
        assert helper.call_args[0][1] == "act_animal.lua"
        assert res.ok and res.after == {"pasture": 8}
        assert "yak unit_5418" in res.reason

    def test_mark_slaughter_reason(self):
        client = mock.Mock()
        with mock.patch.object(
                actions, "_helper_or_fail",
                return_value={
                    "ok": True, "op": "mark_slaughter",
                    "unit_id": 5414, "race": "DOG",
                    "before": False, "marked": True}):
            res = actions.mark_slaughter(client, 5414)
        assert res.ok
        assert res.after == {"marked_slaughter": True}
        assert "butcher" in res.reason


class TestRoute:
    def _ctx(self, payload):
        ctx = mock.Mock()
        ctx.client = mock.Mock()
        import threading
        ctx.rpc_lock = threading.RLock()
        return ctx

    def test_route_ok_and_malformed(self):
        from dfagent_harness.server import routes_units
        handler = mock.Mock()
        sent = {}

        def fake_json(h, status, body):
            sent["status"] = status
            sent["body"] = body

        def fake_error(h, status, code, message, detail=None):
            sent["status"] = status
            sent["code"] = code
            sent["message"] = message

        with mock.patch.object(routes_units, "_json", fake_json), \
                mock.patch.object(routes_units, "_error",
                                  fake_error), \
                mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value=_payload()), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=lambda c, fn: fn()):
            routes_units.animals(self._ctx(None), handler, {},
                                 "/v1/animals", None)
        assert sent["status"] == 200
        assert sent["body"]["summary"]["count"] == 1

        sent.clear()
        with mock.patch.object(routes_units, "_json", fake_json), \
                mock.patch.object(routes_units, "_error",
                                  fake_error), \
                mock.patch(
                    "dfagent_harness.actions._run_helper",
                    return_value={"ok": True, "animals": "x",
                                  "pastures": []}), \
                mock.patch(
                    "dfagent_harness.read_safety.paused_read",
                    side_effect=lambda c, fn: fn()):
            routes_units.animals(self._ctx(None), handler, {},
                                 "/v1/animals", None)
        assert sent["status"] == 503
        assert "malformed" in sent["message"]

        sent.clear()
        with mock.patch.object(routes_units, "_error",
                               fake_error):
            routes_units.animals(self._ctx(None), handler,
                                 {"bogus": ["1"]},
                                 "/v1/animals", None)
        assert sent["status"] == 400

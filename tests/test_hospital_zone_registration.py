"""Lua zone registration (hospital-zone track, 2026-12-14).

Root cause, live-proved on scratch Zokunthob: constructBuilding
registers a civzone in world.buildings.other by its initial
Home type; flipping type/zone_flags afterwards leaves it out
of ACTIVITY_ZONE, the vector the game's zone logic iterates.
A lua hospital zone was therefore inert (furnished, staffed,
CMD appointed, supplies_needed set — zero StoreItemInHospital
or healthcare jobs, cur_* all 0), while a UI-designated zone
beside it hauled supplies at once; inserting the lua zone into
ACTIVITY_ZONE started hauling immediately.

Fixtures grounded in that live run: UI zones of every kind
carry is_room=true and gather_flags
pick_trees/pick_shrubs/gather_fallen=true; a UI hospital also
carries hospital.supplies_needed all true and
supply_recheck_timer=100; buildings.lua emits zone_registered
from ACTIVITY_ZONE membership.
"""
from unittest import mock

import pytest

from dfagent_harness import actions

LUA = actions._LUA_DIR


def test_act_zone_registers_activity_zone_and_ui_defaults():
    src = (LUA / "act_zone.lua").read_text()
    # Registration into the vector the game iterates.
    assert "df.buildings_other_id.ACTIVITY_ZONE" in src
    assert "vec:insert('#', b)" in src
    # UI defaults for every kind.
    assert "b.is_room = true" in src
    for flag in ("pick_trees", "pick_shrubs", "gather_fallen"):
        assert f"b.gather_flags.{flag} = true" in src
    # Hospital supplies defaults.
    for supply in ("buckets", "cloth", "crutches", "plaster",
                   "soap", "splints", "thread"):
        assert f"'{supply}'" in src
    assert "b.hospital.supplies_needed[k] = true" in src
    assert "b.hospital.supply_recheck_timer = 100" in src
    assert "activity_zone_registered = registered" in src


def test_buildings_emits_zone_registered():
    src = (LUA / "buildings.lua").read_text()
    assert "df.buildings_other_id.ACTIVITY_ZONE" in src
    assert "entry.zone_registered" in src


def _fake_create(registered):
    """Scripted helper layer for create_zone's floor branch."""
    def run_helper(client, name, params, timeout=30.0):
        assert name == "probe_site.lua", name
        return {"ok": True, "free": True, "problems": []}

    def helper_or_fail(client, name, params, timeout=30.0):
        assert name == "act_zone.lua", name
        return {"ok": True, "building_id": 26,
                "zone_type": params["zone_type"],
                "is_pond": False, "is_room": True,
                "activity_zone_registered": True,
                "pos": [91, 105, 55], "width": 3, "height": 3}

    entry = {"id": 26, "type": "Civzone",
             "zone_kind": "hospital"}
    if registered is not ...:
        entry["zone_registered"] = registered
    return mock.patch.multiple(
        actions, _run_helper=run_helper,
        _helper_or_fail=helper_or_fail,
        _read_section=lambda c, s, timeout=30.0:
            {"count": 26, "list": [entry]})


def test_create_zone_registered_readback_passes():
    with _fake_create(True):
        res = actions.create_zone(
            object(), "hospital", (91, 105, 55),
            width=3, height=3)
    assert res.ok, res.reason
    assert res.after["building"]["zone_registered"] is True


@pytest.mark.parametrize("registered", [False, None, ...,
                                        "yes", 1])
def test_create_zone_unregistered_readback_refused(registered):
    # Malformed/absent registration read-back is a verification
    # failure, never a silent inert zone.
    with _fake_create(registered), \
            pytest.raises(actions._Fail) as ei:
        actions.create_zone(
            object(), "hospital", (91, 105, 55),
            width=3, height=3)
    assert "ACTIVITY_ZONE" in str(ei.value)
    assert "inert" in str(ei.value)

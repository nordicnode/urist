"""Offline tests for burrows.py (R2-15).

Pure logic over fabricated burrow plans, citizens, rooms and
zones: no game, no daemon, no RPC. The citizen dicts mirror
the observe shape (id / name / pos); the room dicts mirror
the shape the coordinator's room read will emit (id / type /
value / owner_id / pos); the zone plans mirror the
``create_zone`` argument shape. Room rank names and thresholds
are verbatim from the wiki "Zone" page.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.burrows import (
    BURROW_DUMP_LUA,
    ROOM_DUMP_LUA,
    ROOM_RANKS,
    ZONE_KINDS,
    assign_dwarves,
    assign_rooms,
    assignment_risk,
    burrow_covers,
    burrow_needs_check,
    burrow_snapshot_lines,
    design_alert,
    design_burrow,
    parse_burrow_dump,
    parse_room_dump,
    plan_zone,
    room_needs,
    room_rank,
    summarize,
    zone_inventory,
    zone_needs,
)


def _citizen(cid, name=None, pos=(95, 95, 42)):
    return {"id": cid, "name": name or f"Dwarf {cid}",
            "pos": list(pos)}


def _room(rid, rtype="bedroom", value=250, owner_id=None):
    return {"id": rid, "type": rtype, "value": value,
            "owner_id": owner_id, "pos": [90, 90, 42]}


def _rect(x1=90, y1=90, z=42, x2=99, y2=99):
    return {"x1": x1, "y1": y1, "z": z, "x2": x2, "y2": y2}


# -- burrow design ----------------------------------------------------------

def test_design_safe_burrow_defaults_unassigned():
    plan = design_burrow("Safe Room", [_rect()], "safe")
    assert plan["active"] is False
    assert plan["inside_only"] is False
    assert plan["purpose"] == "safe"


def test_design_work_burrow_defaults_active():
    plan = design_burrow("Carpentry", [_rect()], "work")
    assert plan["active"] is True


def test_design_explicit_active_overrides_default():
    plan = design_burrow("Safe Room", [_rect()], "safe", active=True)
    assert plan["active"] is True


def test_design_multi_z_noncontiguous_rects():
    plan = design_burrow("Split", [_rect(z=42), _rect(z=41)], "work")
    assert len(plan["rects"]) == 2
    assert plan["rects"][0]["z"] == 42
    assert plan["rects"][1]["z"] == 41


@pytest.mark.parametrize("bad", [
    ("", [_rect()], "safe"),            # blank name
    (None, [_rect()], "safe"),           # non-str name
    ("Safe", [], "safe"),                # no rects
    ("Safe", [_rect(x1=99, x2=90)], "safe"),  # inverted rect
    ("Safe", [{"x1": 90}], "safe"),      # missing rect keys
    ("Safe", [_rect()], "siege"),        # unknown purpose
    ("Safe", [_rect()], "safe", {"inside_only": "yes"}),  # bad flag
])
def test_design_burrow_malformed(bad):
    kwargs = {}
    if isinstance(bad[-1], dict):
        *args, kwargs = bad
    else:
        args = bad
    with pytest.raises((TypeError, ValueError)):
        design_burrow(*args, **kwargs)


# -- burrow coverage ----------------------------------------------------------

def test_burrow_covers():
    plan = design_burrow("Safe", [_rect(90, 90, 42, 99, 99)], "safe")
    assert burrow_covers(plan, (95, 95, 42))
    assert burrow_covers(plan, (90, 90, 42))
    assert burrow_covers(plan, (99, 99, 42))
    assert not burrow_covers(plan, (100, 95, 42))
    assert not burrow_covers(plan, (95, 95, 41))
    assert not burrow_covers(plan, (95, 95, 43))


def test_burrow_covers_split_rect_gap_not_covered():
    plan = design_burrow("Split",
                         [_rect(90, 90, 42, 94, 94),
                          _rect(96, 96, 42, 99, 99)], "work")
    assert burrow_covers(plan, (92, 92, 42))
    assert burrow_covers(plan, (97, 97, 42))
    # The gap between the two rects is NOT covered.
    assert not burrow_covers(plan, (95, 95, 42))


@pytest.mark.parametrize("bad_pos", ["x", [95, 95], [95, 95, 42, 1],
                                    [95.5, 95, 42], None])
def test_burrow_covers_malformed_pos(bad_pos):
    plan = design_burrow("Safe", [_rect()], "safe")
    with pytest.raises((TypeError, ValueError)):
        burrow_covers(plan, bad_pos)


# -- burrow needs -------------------------------------------------------------

def test_needs_all_covered():
    plan = design_burrow("Safe", [_rect()], "safe")
    state = {"food": True, "drink": True, "beds": True,
             "dining": True, "worship": True}
    result = burrow_needs_check(plan, state)
    assert result["ok"] is True
    assert result["missing"] == []
    assert result["unknown"] == []


def test_needs_missing_food_and_drink():
    plan = design_burrow("Safe", [_rect()], "safe")
    result = burrow_needs_check(
        plan, {"food": False, "drink": False, "beds": True,
               "dining": True, "worship": True})
    assert result["ok"] is False
    assert result["missing"] == ["food", "drink"]


def test_needs_unknown_is_none_not_false():
    plan = design_burrow("Safe", [_rect()], "safe")
    result = burrow_needs_check(plan, {"food": True})
    assert result["ok"] is None
    assert result["missing"] == []
    assert set(result["unknown"]) == {"drink", "beds", "dining",
                                      "worship"}


def test_needs_work_burrow_requires_workshops():
    plan = design_burrow("Carpentry", [_rect()], "work")
    result = burrow_needs_check(
        plan, {"food": True, "drink": True, "beds": True,
               "dining": True, "worship": True, "workshops": False})
    assert result["ok"] is False
    assert result["missing"] == ["workshops"]


def test_needs_safe_burrow_does_not_require_workshops():
    plan = design_burrow("Safe", [_rect()], "safe")
    result = burrow_needs_check(
        plan, {"food": True, "drink": True, "beds": True,
               "dining": True, "worship": True})
    assert result["ok"] is True
    assert "workshops" not in result["detail"]


@pytest.mark.parametrize("bad_state", [None, "x", [], {"food": "yes"},
                                      {"food": 1}])
def test_needs_malformed(bad_state):
    plan = design_burrow("Safe", [_rect()], "safe")
    with pytest.raises((TypeError, ValueError)):
        burrow_needs_check(plan, bad_state)


# -- burrow assignment --------------------------------------------------------

def test_assign_safe_excludes_soldiers():
    plan = design_burrow("Safe", [_rect()], "safe")
    citizens = [_citizen(1), _citizen(2), _citizen(3)]
    result = assign_dwarves(plan, citizens, squad_member_ids={2})
    by_id = {a["citizen_id"]: a for a in result["assignments"]}
    assert by_id[1]["assigned"] is True
    assert by_id[2]["assigned"] is False
    assert by_id[3]["assigned"] is True
    assert result["excluded_soldiers"] == [2]
    assert result["soldiers_excluded"] is True


def test_assign_safe_unknown_squads_says_so():
    plan = design_burrow("Safe", [_rect()], "safe")
    result = assign_dwarves(plan, [_citizen(1), _citizen(2)])
    assert result["soldiers_excluded"] is None
    assert "unknown" in result["note"]
    assert all(a["assigned"] for a in result["assignments"])


def test_assign_work_assigns_everyone_given():
    plan = design_burrow("Carpentry", [_rect()], "work")
    result = assign_dwarves(plan, [_citizen(1), _citizen(2)],
                            squad_member_ids={2})
    assert all(a["assigned"] for a in result["assignments"])
    assert result["excluded_soldiers"] == []


@pytest.mark.parametrize("bad", [
    ("Safe", "notalist"), ("Safe", [{}]), ("Safe", [{"name": "x"}]),
    ("Safe", [{"id": True}]),
])
def test_assign_malformed(bad):
    plan = design_burrow(bad[0], [_rect()], "safe")
    with pytest.raises((TypeError, ValueError)):
        assign_dwarves(plan, bad[1])


# -- assignment risk ------------------------------------------------------------

def test_risk_unassigned_is_safe_to_define():
    plan = design_burrow("Safe", [_rect()], "safe")
    assignment = assign_dwarves(plan, [_citizen(1)])
    needs = burrow_needs_check(plan, {"food": False})
    result = assignment_risk(assignment, plan, needs)
    assert result["safe"] is True
    assert result["decision_owed"] is None
    # 0.47.05 has no suspended state: the reason must say
    # "unassigned", never "suspended".
    assert "unassigned" in result["reason"]
    assert "suspended" not in result["reason"]


def test_risk_active_missing_food_is_decision_owed():
    plan = design_burrow("Safe", [_rect()], "safe", active=True)
    assignment = assign_dwarves(plan, [_citizen(1), _citizen(2)],
                                squad_member_ids=set())
    needs = burrow_needs_check(
        plan, {"food": False, "drink": True, "beds": True,
               "dining": True, "worship": True})
    result = assignment_risk(assignment, plan, needs)
    assert result["safe"] is False
    assert "food" in result["decision_owed"]
    assert result["assigned_count"] == 2


def test_risk_active_unknown_needs_is_none():
    plan = design_burrow("Safe", [_rect()], "safe", active=True)
    assignment = assign_dwarves(plan, [_citizen(1)],
                                squad_member_ids=set())
    needs = burrow_needs_check(plan, {"food": True})
    result = assignment_risk(assignment, plan, needs)
    assert result["safe"] is None
    assert "unknown" in result["decision_owed"]


def test_risk_active_unknown_squads_is_not_safe():
    plan = design_burrow("Safe", [_rect()], "safe", active=True)
    assignment = assign_dwarves(plan, [_citizen(1)])
    needs = burrow_needs_check(
        plan, {"food": True, "drink": True, "beds": True,
               "dining": True, "worship": True})
    result = assignment_risk(assignment, plan, needs)
    assert result["safe"] is False
    assert "squad" in result["decision_owed"]


def test_risk_active_all_covered_is_safe():
    plan = design_burrow("Safe", [_rect()], "safe", active=True)
    assignment = assign_dwarves(plan, [_citizen(1)],
                                squad_member_ids=set())
    needs = burrow_needs_check(
        plan, {"food": True, "drink": True, "beds": True,
               "dining": True, "worship": True})
    result = assignment_risk(assignment, plan, needs)
    assert result["safe"] is True
    assert result["decision_owed"] is None


# -- room ranks -----------------------------------------------------------------

@pytest.mark.parametrize("value,bedroom,dining,office", [
    (0, "Meager Quarters", "Meager Dining Room", "Meager Office"),
    (99, "Meager Quarters", "Meager Dining Room", "Meager Office"),
    (100, "Modest Quarters", "Modest Dining Room", "Modest Office"),
    (250, "Quarters", "Dining Room", "Office"),
    (500, "Decent Quarters", "Decent Dining Room", "Decent Office"),
    (1000, "Fine Quarters", "Fine Dining Room", "Splendid Office"),
    (1500, "Great Bedroom", "Great Dining Room", "Throne Room"),
    (2500, "Grand Bedroom", "Grand Dining Room",
     "Opulent Throne Room"),
    (10000, "Royal Bedroom", "Royal Dining Room",
     "Royal Throne Room"),
    (99999, "Royal Bedroom", "Royal Dining Room",
     "Royal Throne Room"),
])
def test_room_rank_table(value, bedroom, dining, office):
    assert room_rank("bedroom", value)["rank"] == bedroom
    assert room_rank("dining", value)["rank"] == dining
    assert room_rank("office", value)["rank"] == office
    assert room_rank("bedroom", value)["threshold"] <= value


def test_room_rank_table_thresholds_match_wiki():
    assert [row[0] for row in ROOM_RANKS] == [
        0, 100, 250, 500, 1000, 1500, 2500, 10000]


def test_room_rank_unknown_value_is_none():
    result = room_rank("bedroom", None)
    assert result["rank"] is None
    assert result["threshold"] is None
    assert "not reported" in result["reason"]


@pytest.mark.parametrize("bad", [("cellar", 100), ("bedroom", -1),
                                 ("bedroom", "rich"), (None, 100)])
def test_room_rank_malformed(bad):
    with pytest.raises((TypeError, ValueError)):
        room_rank(*bad)


# -- room assignment ------------------------------------------------------------

def test_assign_rooms_best_first_by_priority():
    rooms = [_room(10, value=100), _room(11, value=2500),
             _room(12, value=500)]
    citizens = [_citizen(1), _citizen(2), _citizen(3)]
    result = assign_rooms(rooms, citizens, priority=[2, 1, 3])
    by_citizen = {p["citizen_id"]: p for p in result["proposals"]}
    assert by_citizen[2]["room_id"] == 11
    assert by_citizen[2]["room_rank"] == "Grand Bedroom"
    assert by_citizen[1]["room_id"] == 12
    assert by_citizen[3]["room_id"] == 10
    assert result["unassigned_citizens"] == []


def test_assign_rooms_owner_keeps_room():
    rooms = [_room(10, value=250, owner_id=1),
             _room(11, value=500)]
    citizens = [_citizen(1), _citizen(2)]
    result = assign_rooms(rooms, citizens)
    assert len(result["proposals"]) == 1
    assert result["proposals"][0]["citizen_id"] == 2
    assert result["proposals"][0]["room_id"] == 11
    assert result["unassigned_citizens"] == []


def test_assign_rooms_shortage_lists_unassigned():
    rooms = [_room(10, value=250)]
    citizens = [_citizen(1), _citizen(2), _citizen(3)]
    result = assign_rooms(rooms, citizens)
    assert len(result["proposals"]) == 1
    assert result["unassigned_citizens"] == [2, 3]


def test_assign_rooms_communal_reported_not_assigned():
    rooms = [_room(10, value=250),
             _room(11, "dining", value=1000),
             _room(12, "office", value=500)]
    citizens = [_citizen(1)]
    result = assign_rooms(rooms, citizens)
    assert len(result["proposals"]) == 1
    assert len(result["communal_rooms"]) == 2
    assert {r["type"] for r in result["communal_rooms"]} == {
        "dining", "office"}


def test_assign_rooms_unknown_value_goes_last():
    rooms = [_room(10, value=None), _room(11, value=100)]
    citizens = [_citizen(1), _citizen(2)]
    result = assign_rooms(rooms, citizens)
    by_citizen = {p["citizen_id"]: p for p in result["proposals"]}
    assert by_citizen[1]["room_id"] == 11
    assert by_citizen[2]["room_id"] == 10
    assert by_citizen[2]["room_rank"] is None


@pytest.mark.parametrize("bad_rooms,bad_citizens", [
    ([{"id": 1, "type": "cellar"}], [_citizen(1)]),
    ([{"type": "bedroom"}], [_citizen(1)]),
    ([_room(1)], [{}]),
    ([_room(1)], [{"id": "x"}]),
])
def test_assign_rooms_malformed(bad_rooms, bad_citizens):
    with pytest.raises((TypeError, ValueError)):
        assign_rooms(bad_rooms, bad_citizens)


# -- room needs -----------------------------------------------------------------

def test_room_needs():
    rooms = [_room(10, value=250, owner_id=1),
             _room(11, value=500),
             _room(12, "dining", value=1000)]
    citizens = [_citizen(1), _citizen(2), _citizen(3)]
    result = room_needs(rooms, citizens)
    assert result["bedrooms"] == 2
    assert result["bedrooms_needed"] == 1
    assert result["citizens_without_bedroom"] == 2
    assert result["dining_hall"] is True
    assert result["offices_needed"] is None
    assert "office" in result["offices_reason"]


def test_room_needs_offices_with_officials():
    rooms = [_room(10, value=250)]
    citizens = [_citizen(1), _citizen(2)]
    result = room_needs(rooms, citizens, officials=[1, 2])
    assert result["offices_needed"] == 2
    result2 = room_needs(
        rooms + [_room(11, "office", value=500),
                 _room(12, "office", value=500)],
        citizens, officials=[1, 2])
    assert result2["offices_needed"] == 0


# -- zones ----------------------------------------------------------------------

def test_plan_zone():
    plan = plan_zone("hospital", (90, 90, 42), 5, 5)
    assert plan["zone_type"] == "hospital"
    assert plan["pos"] == [90, 90, 42]
    assert plan["width"] == 5


def test_plan_zone_defaults():
    plan = plan_zone("meeting_area", (90, 90, 42))
    assert plan["width"] == 5 and plan["height"] == 5


@pytest.mark.parametrize("bad", [
    ("bedroom", (90, 90, 42)),       # rooms are not zones
    ("hospital", (90, 90)),          # bad pos
    ("hospital", (90, 90, 42), 0, 5),    # width 0
    ("hospital", (90, 90, 42), 32, 5),   # width 32
    ("hospital", (90, 90, 42), 5, 0),
    (None, (90, 90, 42)),
])
def test_plan_zone_malformed(bad):
    with pytest.raises((TypeError, ValueError)):
        plan_zone(*bad)


def test_zone_inventory_with_kinds():
    buildings = [{"id": 1, "type": "Civzone"},
                 {"id": 2, "type": "Civzone"},
                 {"id": 3, "type": "Bed"},
                 {"id": 4, "type": "Civzone"}]
    zones = [{"building_id": 1, "kind": "hospital"},
             {"building_id": 2, "kind": "meeting_area"}]
    result = zone_inventory(buildings, zones)
    assert result["total"] == 3
    assert result["by_kind"] == {"hospital": 1, "meeting_area": 1}
    assert result["unknown"] == 1


def test_zone_inventory_unknown_without_kinds():
    buildings = [{"id": 1, "type": "Civzone"},
                 {"id": 2, "type": "Civzone"}]
    result = zone_inventory(buildings)
    assert result["total"] == 2
    assert result["unknown"] == 2
    assert result["by_kind"] == {}
    assert "zone_kind" in result["note"]


def test_zone_inventory_ignores_non_zones():
    result = zone_inventory([{"id": 1, "type": "Bed"}])
    assert result["total"] == 0


@pytest.mark.parametrize("bad_zones", [
    [{"building_id": 1}],                       # missing kind
    [{"building_id": 1, "kind": "bedroom"}],    # not a zone kind
    [{"building_id": "x", "kind": "hospital"}],
    "notalist",
])
def test_zone_inventory_malformed_zones(bad_zones):
    with pytest.raises((TypeError, ValueError)):
        zone_inventory([{"id": 1, "type": "Civzone"}], bad_zones)


def test_zone_needs():
    needs = zone_needs({"patients": 2, "animals": 0, "zones": {
        "by_kind": {"hospital": 1}, "unknown": 0, "total": 1}})
    assert needs["hospital"]["needed"] is True
    assert needs["hospital"]["have"] is True
    assert needs["pen_pasture"]["needed"] is False
    assert needs["meeting_area"]["needed"] is True
    assert needs["fishing"]["needed"] is None


def test_zone_needs_unknown_counts():
    needs = zone_needs({})
    assert needs["hospital"]["needed"] is None
    assert needs["hospital"]["have"] is None
    assert needs["pen_pasture"]["needed"] is None


# -- dump parsers ---------------------------------------------------------------

def test_parse_burrow_dump():
    dump = {"ok": True,
            "burrows": [{"id": 0, "name": "Safe Room", "tiles": 120,
                         "units": 7}],
            "create_probe": {"constructor_exists": True,
                             "has_name_field": True}}
    result = parse_burrow_dump(dump)
    assert result["ok"] is True
    assert result["burrows"][0]["name"] == "Safe Room"
    assert result["create_probe"]["constructor_exists"] is True


def test_parse_burrow_dump_failed():
    result = parse_burrow_dump({"ok": False, "error": "boom"})
    assert result["ok"] is False
    assert result["burrows"] == []
    assert result["error"] == "boom"


def test_parse_room_dump():
    dump = {"ok": True, "probe": {"world_rooms": False},
            "rooms": [{"building_id": 5, "type": "Bed",
                       "pos": [90, 90, 42],
                       "description": "Modest Quarters"}]}
    result = parse_room_dump(dump)
    assert result["ok"] is True
    assert result["rooms"][0]["description"] == "Modest Quarters"
    assert result["world_rooms"] is False


def test_parse_room_dump_failed():
    result = parse_room_dump({"ok": False, "error": "boom"})
    assert result["ok"] is False
    assert result["rooms"] == []
    assert result["world_rooms"] is None


@pytest.mark.parametrize("bad", [
    None, "x", {"ok": True}, {"ok": True, "burrows": [{}]},
    {"ok": True, "burrows": [{"id": "x", "name": "Safe"}]},
])
def test_parse_burrow_dump_malformed(bad):
    with pytest.raises((TypeError, ValueError)):
        parse_burrow_dump(bad)


@pytest.mark.parametrize("bad", [
    None, "x", {"ok": True}, {"ok": True, "rooms": [{}]},
    {"ok": True, "rooms": [{"building_id": 1, "type": "Bed",
                            "pos": [90, 90]}]},
])
def test_parse_room_dump_malformed(bad):
    with pytest.raises((TypeError, ValueError)):
        parse_room_dump(bad)


# -- summary --------------------------------------------------------------------

def test_summarize_empty_state():
    result = summarize({})
    assert result["burrows"]["count"] is None
    assert result["rooms"]["bedrooms"] is None
    assert result["zones"]["total"] is None
    assert "unknown" in result["brief"]


def test_summarize_with_data():
    state = {"burrows": {"ok": True, "burrows": [
        {"id": 0, "name": "Safe Room", "tiles": 120, "units": 7}],
        "create_probe": {}},
        "rooms": [_room(10, value=250, owner_id=1),
                  _room(11, value=500)],
        "citizens": [_citizen(1), _citizen(2)],
        "buildings": [{"id": 1, "type": "Civzone"}],
        "zones": [{"building_id": 1, "kind": "hospital"}]}
    result = summarize(state)
    assert result["burrows"]["count"] == 1
    assert result["burrows"]["names"] == ["Safe Room"]
    assert result["rooms"]["bedrooms"] == 2
    assert result["rooms"]["bedrooms_needed"] == 0
    assert result["zones"]["total"] == 1
    assert "burrows: 1" in result["brief"]


# -- lua constants + drift guards -------------------------------------------------

def test_lua_constants_present():
    assert "dfh_print" in BURROW_DUMP_LUA
    assert "dfhack.burrows" in BURROW_DUMP_LUA
    assert "df.burrow" in BURROW_DUMP_LUA
    assert "dfh_print" in ROOM_DUMP_LUA
    assert "getRoomDescription" in ROOM_DUMP_LUA


def test_zone_kinds_agree_with_actions():
    from dfagent_harness.actions import ZONE_KINDS as LIVE_KINDS
    assert ZONE_KINDS == set(LIVE_KINDS)


def test_burrow_dump_uses_ui_container_not_world():
    # The world container does not exist (proven live
    # 2026-12-04: "Cannot read field world.burrows"). The
    # dump must read df.global.ui.burrows.list, never the
    # old df.global.world.burrows.all container.
    assert "local ub = df.global.ui.burrows" in BURROW_DUMP_LUA
    assert "df.global.world.burrows.all" not in BURROW_DUMP_LUA


def test_room_dump_guards_world_rooms():
    # world.rooms does not exist either; a bare read throws
    # and kills the whole dump. The probe must pcall it.
    assert "pcall" in ROOM_DUMP_LUA
    assert "df.global.world.rooms" in ROOM_DUMP_LUA


def test_burrow_dump_matches_probe_file():
    # BURROW_DUMP_LUA and probe_burrows.lua are the same
    # reader in two places; drift means the observe section
    # and the constant disagree about the game.
    lua_path = (Path(__file__).resolve().parent.parent / "src"
                / "dfagent_harness" / "lua" / "probe_burrows.lua")
    assert BURROW_DUMP_LUA == lua_path.read_text()


def test_parse_burrow_dump_with_alerts():
    # The nested observe shape (no top-level "ok") plus the
    # raw probe shape both parse; alerts and the active index
    # come through, and units arrive as ids.
    nested = {
        "burrows": [{"id": 1, "name": "Shelter", "fg_color": 11,
                     "bg_color": 3, "tile": 43,
                     "limit_workshops": 0, "tiles": 121,
                     "units": [5407, 5408]}],
        "alerts": [{"id": 0, "name": "Inactive", "burrows": []},
                   {"id": 2, "name": "Shelter Alert",
                    "burrows": [1]}],
        "civ_alert_idx": 2,
        "next_burrow_id": 2,
        "next_alert_id": 3,
        "create_probe": {"constructor_exists": True,
                         "has_name_field": True},
    }
    result = parse_burrow_dump(nested)
    assert result["ok"] is True
    burrow = result["burrows"][0]
    assert burrow["units"] == [5407, 5408]
    assert burrow["units_count"] == 2
    assert burrow["fg_color"] == 11
    assert result["alerts"][1]["name"] == "Shelter Alert"
    assert result["civ_alert_idx"] == 2
    assert result["next_alert_id"] == 3
    # The raw probe shape (top-level ok) parses the same way.
    raw = {"ok": True, **nested}
    assert parse_burrow_dump(raw)["civ_alert_idx"] == 2


@pytest.mark.parametrize("bad", [
    None, "x", {"ok": True},
    {"ok": True, "burrows": [{}]},
    {"burrows": [{"id": "x", "name": "Safe"}]},
    {"burrows": [], "alerts": [{}]},
    {"burrows": [], "alerts": [{"id": 0, "name": "Inactive",
                                "burrows": ["x"]}]},
    {"burrows": [], "civ_alert_idx": "2"},
])
def test_parse_burrow_dump_with_alerts_malformed(bad):
    with pytest.raises((TypeError, ValueError)):
        parse_burrow_dump(bad)


# -- civilian alerts ----------------------------------------------------------

def test_design_alert_defaults():
    plan = design_alert("Shelter")
    assert plan == {"alert_name": "Shelter Alert",
                    "burrow_name": "Shelter"}


def test_design_alert_custom_name():
    plan = design_alert("Shelter", alert_name="Seige!")
    assert plan["alert_name"] == "Seige!"


@pytest.mark.parametrize("bad", [
    (None, {}), ("", {}), (123, {}),
    ("Shelter", {"alert_name": ""}),
    ("Shelter", {"alert_name": None}),
])
def test_design_alert_malformed(bad):
    with pytest.raises((TypeError, ValueError)):
        design_alert(bad[0], **bad[1])


# -- snapshot lines -----------------------------------------------------------

def _burrow_state(burrows, alerts, idx):
    return {"burrows": {"burrows": burrows, "alerts": alerts,
                        "civ_alert_idx": idx,
                        "next_burrow_id": 2,
                        "next_alert_id": 3}}


def test_snapshot_lines_no_burrows():
    lines = burrow_snapshot_lines(_burrow_state(
        [], [{"id": 0, "name": "Inactive", "burrows": []}], 0))
    assert lines[0] == "Burrows: none defined yet."
    assert "none (Inactive)" in lines[1]


def test_snapshot_lines_burrow_and_raised_alert():
    lines = burrow_snapshot_lines(_burrow_state(
        [{"id": 1, "name": "Shelter", "tiles": 121,
          "units": [5407, 5408], "units_count": 2}],
        [{"id": 0, "name": "Inactive", "burrows": []},
         {"id": 2, "name": "Shelter Alert", "burrows": [1]}],
        1))
    assert lines[0] == "Shelter: 2 citizen(s), 121 tile(s)"
    assert "RAISED on Shelter" in lines[1]
    assert "restricted" in lines[1]


def test_snapshot_lines_caps_at_three_burrows():
    burrows = [{"id": i, "name": f"B{i}", "tiles": 10,
                "units": [], "units_count": 0} for i in range(5)]
    lines = burrow_snapshot_lines(_burrow_state(
        burrows, [{"id": 0, "name": "Inactive", "burrows": []}], 0))
    assert len(lines) == 5  # 3 burrows + "and 2 more" + alert
    assert lines[3] == "... and 2 more burrow(s)"


def test_snapshot_lines_missing_section():
    with pytest.raises(ValueError):
        burrow_snapshot_lines({})
    with pytest.raises((TypeError, ValueError)):
        burrow_snapshot_lines({"burrows": None})

"""Placement system tests (offline, fake client).

The placement system (Mikey directive 2026-11-26): the harness
computes verified-free sites and the model never guesses
coordinates. A site is verified only when free (terrain,
occupancy, plants, units, overlap) AND reachable (canWalkBetween
from the fort centre). A build failure names a verified
alternative, not just "gather the blocker or move".
"""
from __future__ import annotations

import pytest

from dfagent_harness import placement


class _FakeClient:
    """Minimal DFHack client stub answering run_lua_json.

    The real transport is run_lua_json(code, timeout=...): the
    helpers are loaded by name (_run_helper / _helper_or_fail) and
    the code string contains the helper name. slice.lua returns
    {"slice": {"grid": [...], ...}}; probe_site.lua returns the
    probe dict directly.
    """

    def __init__(self, slices=None, probe_results=None):
        # slices: {(x0, y0, z, x1, y1): [grid rows]}; probe_results:
        # {(x, y, z): probe dict}
        self.slices = slices or {}
        self.probe_results = probe_results or {}
        self.lua_calls = []

    def run_lua_json(self, code, timeout=None):
        self.lua_calls.append(code)
        # Params are embedded as PARAMS = {x = 97, y = 95, ...}
        # (see actions._load_lua). Parse that block, not the
        # helper body.
        import re
        params = {}
        m = re.search(r"PARAMS\s*=\s*\{([^}]*)\}", code, re.S)
        if m:
            for key, val in re.findall(r"(\w+)\s*=\s*([\d.]+)",
                                       m.group(1)):
                params[key] = int(float(val))
        if "probe_site" in code:
            pos = (params.get("x", 0), params.get("y", 0),
                   params.get("z", 0))
            result = self.probe_results.get(pos)
            if result is None:
                return {"ok": True, "free": True, "reachable": True,
                        "problems": []}
            return result
        if "slice" in code:
            x0, y0, z = (params.get("x0", 0), params.get("y0", 0),
                         params.get("z", 0))
            x1, y1 = params.get("x1", 0), params.get("y1", 0)
            key = (x0, y0, z, x1, y1)
            grid = self.slices.get(key)
            if grid is None:
                # Default: all open floor over the requested rect.
                w, h = x1 - x0 + 1, y1 - y0 + 1
                grid = ["." * w for _ in range(h)]
            return {"ok": True,
                    "slice": {"grid": grid, "markers": [],
                              "bbox": {"x0": x0, "y0": y0, "z": z,
                                       "x1": x1, "y1": y1},
                              "counts": [], "hidden": [],
                              "above": None, "below": None,
                              "cost_ms": 1}}
        return {}


def _free_rect_slice(x0, y0, x1, y1):
    """An ASCII slice of all open floor ('.') for the rect."""
    w = x1 - x0 + 1
    h = y1 - y0 + 1
    return "\n".join(["." * w for _ in range(h)])


def test_find_sites_returns_verified_free_and_reachable():
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    out = placement.find_sites(
        client, "workshop", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3)
    assert len(out["sites"]) == 3
    for site in out["sites"]:
        # Verified means free AND reachable (free is implied by
        # being in the verified list — there is no "free" key).
        assert site["reachable"] is True
        assert site["pos"][2] == 175
        assert "why" in site and site["why"]


def test_find_sites_rejects_unreachable_site():
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    # Every probe says unreachable: no verified sites, and the
    # blocked list names the reason.
    client.probe_results = {
        (x, y, 175): {"ok": True, "free": True, "reachable": False,
                      "problems": ["no path from (97, 97, 175)"]}
        for x in range(90, 105) for y in range(90, 105)}
    out = placement.find_sites(
        client, "workshop", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3)
    assert out["sites"] == []
    assert out["blocked"], "unreachable candidates must be reported"
    assert "no path" in out["blocked"][0]["reason"]


def test_find_sites_no_from_pos_marks_reachability_unchecked():
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    out = placement.find_sites(
        client, "workshop", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=None, limit=3)
    # Without a from-point the finder must NOT claim reachability:
    # no site is verified, and the result says so.
    assert out["sites"] == []
    assert out["reason"] == "reachability_unchecked"


def test_verify_site_free_and_reachable():
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    out = placement.verify_site(
        client, "workshop", (97, 96, 175), 3, 3,
        from_pos=(97, 97, 175))
    assert out["free"] is True
    assert out["reachable"] is True


def test_verify_site_blocked_by_shrub():
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    client.probe_results[(96, 95, 175)] = {
        "ok": True, "free": False, "reachable": True,
        "problems": ["SHRUB at 96,95"]}
    out = placement.verify_site(
        client, "workshop", (96, 95, 175), 3, 3,
        from_pos=(97, 97, 175))
    assert out["free"] is False
    assert out["reachable"] is True
    assert any("SHRUB" in r for r in out["problems"])


def test_format_compact_token_light():
    sites = {
        "workshop": [
            {"pos": (97, 96, 175), "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "nearest the fort"},
            {"pos": (96, 96, 175), "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "1 tile west of the fort"},
        ],
        "stockpile": [
            {"pos": (93, 87, 176), "kind": "stockpile",
             "width": 5, "height": 5, "reachable": True,
             "why": "11 tiles north west of the fort"},
        ],
    }
    text = placement.format_compact(sites)
    assert "97,96,175" in text
    assert "93,87,176" in text
    assert "nearest the fort" in text
    # Compact: a handful of lines, not a dump.
    assert len(text.splitlines()) <= 6


def test_site_why_directions():
    centre = (97, 97)
    site = {"pos": (97, 96, 175)}
    assert "nearest" in placement.site_why(site, centre)
    site = {"pos": (100, 97, 175)}
    assert "east" in placement.site_why(site, centre)
    site = {"pos": (97, 90, 175)}
    assert "north" in placement.site_why(site, centre)


def test_placement_kinds_cover_all():
    # Every kind Mikey named (workshop, stockpile, zone,
    # farm_plot, furniture, trap, room) is in the registry.
    for kind in ("workshop", "stockpile", "zone", "farm_plot",
                 "furniture", "trap", "room"):
        assert kind in placement.PLACEMENT_KINDS
        assert placement.PLACEMENT_KINDS[kind]["default_size"]


def test_default_size_for_refuse_is_3x3():
    # A refuse stockpile needs open sky; a 5x5 open clearing is
    # scarce near a forested fort, so refuse defaults to 3x3 while
    # every other stockpile stays 5x5.
    assert placement.default_size_for("stockpile", "refuse") == (3, 3)
    assert placement.default_size_for("stockpile", "food") == (5, 5)
    assert placement.default_size_for("stockpile", None) == (5, 5)
    assert placement.default_size_for("workshop", None) == (3, 3)


def test_alternative_site_names_verified_alternative():
    from dfagent_harness import actions
    # A placement cache with a verified workshop site; the failed
    # site (96,95,175) is blocked by a shrub. The alternative must
    # be a DIFFERENT, verified site — never the failed one.
    cache = {
        "workshop": [
            {"pos": (97, 96, 175), "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "nearest the fort"},
            {"pos": (96, 95, 175), "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "nearest the fort"},
        ],
        "from": (97, 97, 175),
    }
    alt = actions._alternative_site(
        None, "workshop", 3, 3, (96, 95, 175), cache,
        from_pos=(97, 97, 175))
    assert alt is not None
    assert "(97,96,175)" in alt
    assert "(96,95,175)" not in alt


def test_alternative_site_none_when_no_verified_site():
    from dfagent_harness import actions
    # An empty cache says so explicitly — never an unverified site.
    alt = actions._alternative_site(
        None, "workshop", 3, 3, (96, 95, 175), {}, from_pos=None)
    assert alt is None or "no verified" in alt.lower() or \
        "cannot" in alt.lower()


def test_planner_no_build_when_sites_none():
    from dfagent_harness.planner import decide
    import json
    from pathlib import Path
    # With no sites, the planner must NOT emit a build decision
    # (the stale Athelunol WORKSHOP_SITES fallback is gone). The
    # state comes from the real observe fixture, with drink low
    # enough that the old code would have tried to build a still.
    fixture = (Path(__file__).resolve().parent / "fixtures"
               / "observe-athelunol.json")
    state = json.loads(fixture.read_text())
    state["stocks"]["drink_units"] = 5
    state["buildings"]["list"] = []
    state["buildings"]["summary"] = []
    state["buildings"]["count"] = 0
    decisions = decide(state, sites=None)
    build_actions = [d for d in decisions
                     if d.action in ("build_workshop",
                                     "build_farm_plot",
                                     "build_furniture",
                                     "create_stockpile")]
    assert build_actions == []


def test_assembler_placement_section():
    from dfagent_harness import assembler
    import json
    from pathlib import Path
    fixture = (Path(__file__).resolve().parent / "fixtures"
               / "observe-athelunol.json")
    state = json.loads(fixture.read_text())
    placement_cache = {
        "workshop": [
            {"pos": (97, 96, 175), "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "nearest the fort"},
        ],
        "stockpile": [
            {"pos": (93, 87, 176), "kind": "stockpile",
             "width": 5, "height": 5, "reachable": True,
             "why": "11 tiles north west of the fort"},
        ],
    }
    snap = assembler.assemble(state, placement=placement_cache)
    assert "placement" in snap["sections"]
    text = snap["sections"]["placement"]
    assert "97,96,175" in text
    assert "93,87,176" in text


def test_placement_short_form_carries_first_site_per_kind():
    # M1 run #10 ticks 3 and 6 stalled asking for verified free
    # sites the model had already been given on tick 1: the
    # placement short form ("16 verified sites") was just a count,
    # so the coordinates were lost when the section diffed to
    # "unchanged". The short form now carries the first site per
    # kind, compactly.
    from dfagent_harness.assembler import _placement
    placement_cache = {
        "workshop": [
            {"pos": (95, 108, 175), "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "nearest the fort"},
            {"pos": (96, 103, 175), "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "4 tiles north east of the fort"},
        ],
        "stockpile": [
            {"pos": (93, 86, 176), "kind": "stockpile",
             "width": 5, "height": 5, "reachable": True,
             "why": "19 tiles north of the fort"},
        ],
    }
    _text, short = _placement(placement_cache)
    assert "workshop (95,108,175)" in short
    assert "stockpile (93,86,176)" in short
    assert short != "3 verified sites"


def test_assembler_placement_cache_with_centre_and_from():
    # The daemon's placement cache also carries "centre" and
    # "from" (lists of ints, not site lists). The assembler must
    # ignore them — passing them to format_compact used to crash
    # the snapshot with "'int' object has no attribute 'get'"
    # (2026-11-27, live).
    from dfagent_harness import assembler
    import json
    from pathlib import Path
    fixture = (Path(__file__).resolve().parent / "fixtures"
               / "observe-athelunol.json")
    state = json.loads(fixture.read_text())
    placement_cache = {
        "workshop": [
            {"pos": (97, 96, 175), "kind": "workshop",
             "width": 3, "height": 3, "reachable": True,
             "why": "nearest the fort"},
        ],
        "centre": [97, 97, 175],
        "from": [97, 97, 175],
    }
    snap = assembler.assemble(state, placement=placement_cache)
    assert "placement" in snap["sections"]
    text = snap["sections"]["placement"]
    assert "97,96,175" in text
    assert "centre" not in text.lower()


def test_placement_anchor_prefers_buildings():
    # The anchor is the buildings' centroid + most common building
    # z, with the first citizen as the from-point (walkable ground).
    # The old derivation (Surface bbox centre + lowest citizen z)
    # gave (95,95,176) and 0 sites on the hilly map (2026-11-27).
    state = {
        "buildings": {"list": [
            {"center": [93, 105, 175]},
            {"center": [95, 105, 175]},
        ]},
        "units": {"citizens": [
            {"pos": [81, 74, 178]},
            {"pos": [93, 100, 176]},
        ]},
    }
    centre, surface_z, from_pos = placement.placement_anchor(state)
    assert centre == (94, 105)
    assert surface_z == 175
    # The from-point is the citizen NEAREST the building centroid
    # (93,100), not the first citizen in the list (81,74).
    assert from_pos == (93, 100, 176)


def test_placement_anchor_dug_in_fort_returns_surface_z():
    # VG-53 (Udibendok, live 2026-12-01): 7 buildings dug in at
    # z49, 5 on the surface at z50. The modal is 49; the anchor
    # must be 50. The centre is still the centroid of ALL
    # building centres.
    buildings = ([{"center": [40 + i, 40, 49]} for i in range(7)]
                 + [{"center": [40 + i, 50, 50]} for i in range(5)])
    state = {
        "buildings": {"list": buildings},
        "units": {"citizens": [
            {"pos": [87, 87, 49]},
            {"pos": [40, 40, 49]},
        ]},
    }
    centre, surface_z, from_pos = placement.placement_anchor(state)
    assert centre == (42, 44)
    assert surface_z == 50
    # The from-point is the citizen NEAREST the building centroid
    # (40,40), not the first citizen in the list (87,87).
    assert from_pos == (40, 40, 49)


def test_placement_anchor_lone_tower_is_ignored():
    # VG-53: one building a level above the fort is a tower, a
    # wall, or one hill-slope workshop — not a ground floor.
    buildings = ([{"center": [93 + i, 105, 175]} for i in range(5)]
                 + [{"center": [95, 105, 178]}])
    state = {
        "buildings": {"list": buildings},
        "units": {"citizens": [{"pos": [93, 100, 175]}]},
    }
    centre, surface_z, from_pos = placement.placement_anchor(state)
    assert surface_z == 175
    assert from_pos == (93, 100, 175)


def test_placement_anchor_falls_back_to_citizen():
    # No buildings: the first citizen's position is the anchor
    # (walkable ground by definition).
    state = {
        "buildings": {"list": []},
        "units": {"citizens": [{"pos": [97, 97, 175]}]},
    }
    centre, surface_z, from_pos = placement.placement_anchor(state)
    assert centre == (97, 97)
    assert surface_z == 175
    assert from_pos == (97, 97, 175)


def test_placement_anchor_falls_back_to_areas():
    # No buildings, no citizens: the Surface bbox centre + the
    # areas' surface_z (the old behaviour).
    areas = {"surface_z": 175,
             "areas": [{"kind": "surface",
                        "bbox": {"x0": 0, "y0": 0, "x1": 191,
                                 "y1": 191}}]}
    centre, surface_z, from_pos = placement.placement_anchor(
        {"buildings": {"list": []}, "units": {"citizens": []}}, areas)
    assert centre == (95, 95)
    assert surface_z == 175
    assert from_pos == (95, 95, 175)


def test_placement_anchor_no_citizens_returns_none_from_pos():
    # H6 (2026-11-27, external review): with buildings but no
    # citizen positions, the from-point was centres[0] — a building
    # centre, occupied ground the docstring says must never be the
    # from-point. canWalkBetween from it fails for every candidate,
    # so all sites came back unreachable. It is now None, and
    # find_sites reports "reachability_unchecked" instead.
    state = {
        "buildings": {"list": [
            {"center": [93, 105, 175]},
            {"center": [95, 105, 175]},
        ]},
        "units": {"citizens": []},
    }
    centre, surface_z, from_pos = placement.placement_anchor(state)
    assert centre == (94, 105)
    assert surface_z == 175
    assert from_pos is None


def test_placement_anchor_raises_with_nothing():
    with pytest.raises(ValueError):
        placement.placement_anchor(
            {"buildings": {"list": []}, "units": {"citizens": []}})


# ----------------------------------------------------------------------
# Scoring (docs/SITE_SELECTION.md §3): score_site is the ranking.
# find_sites must score every verified site and return them in
# SCORE order, not distance order; refused sites go to blocked.
# ----------------------------------------------------------------------

_OPEN_SKY = {"total_tiles": 9, "outside_tiles": 9, "light_tiles": 9}
_INDOOR = {"total_tiles": 9, "outside_tiles": 0, "light_tiles": 0}


def _ctx(**overrides):
    ctx = placement.ScoreContext(centre=(97, 97), surface_z=175,
                                 main_z=175)
    for key, value in overrides.items():
        setattr(ctx, key, value)
    return ctx


def test_score_site_refuse_needs_open_sky():
    # A refuse stockpile that is not in the open sky rots indoors
    # (miasma) — the hard gate refuses it.
    indoor = placement.score_site(
        {"pos": [100, 100, 175], "cover": _INDOOR},
        "stockpile", ctx=_ctx(), subtype="refuse")
    assert indoor["refused"] is True
    assert "open sky" in indoor["reason"]
    assert indoor["score"] == 0
    # The same site in the open sky is not refused.
    open_sky = placement.score_site(
        {"pos": [100, 100, 175], "cover": _OPEN_SKY},
        "stockpile", ctx=_ctx(), subtype="refuse")
    assert open_sky["refused"] is False
    assert open_sky["score"] > 0


def test_score_site_refuse_without_cover_is_refused():
    # No cover data means the gate cannot prove open sky — refuse
    # rather than risk putting refuse indoors. This is why the
    # probe must always report cover (probe_site.lua).
    no_cover = placement.score_site(
        {"pos": [100, 100, 175]},
        "stockpile", ctx=_ctx(), subtype="refuse")
    assert no_cover["refused"] is True


def test_score_site_archer_gate_refuses_near_hostile():
    # A workshop within 20 tiles (3D Manhattan) of a hostile is
    # in marksdwarf range — refused. Traps are exempt (unmanned).
    ctx = _ctx(threats=[(105, 100, 175)])
    near = placement.score_site({"pos": [100, 100, 175]},
                                "workshop", ctx=ctx)
    assert near["refused"] is True
    assert "20 tiles" in near["reason"]
    trap = placement.score_site({"pos": [100, 100, 175]},
                                "trap", ctx=ctx)
    assert trap["refused"] is False


def test_score_site_farm_light_gates():
    # Mixed light never fully plants; the wrong light class for
    # the crop class grows nothing.
    mixed = placement.score_site(
        {"pos": [100, 100, 175],
         "farm": {"total_tiles": 9, "soil_tiles": 9, "stone_tiles": 0,
                  "light": "mixed", "biomes": []}},
        "farm_plot", ctx=_ctx(), subtype="subterranean")
    assert mixed["refused"] is True
    lit = placement.score_site(
        {"pos": [100, 100, 175],
         "farm": {"total_tiles": 9, "soil_tiles": 9, "stone_tiles": 0,
                  "light": "all", "biomes": []}},
        "farm_plot", ctx=_ctx(), subtype="subterranean")
    assert lit["refused"] is True
    dark = placement.score_site(
        {"pos": [100, 100, 175],
         "farm": {"total_tiles": 9, "soil_tiles": 9, "stone_tiles": 0,
                  "light": "dark", "biomes": []}},
        "farm_plot", ctx=_ctx(), subtype="above-ground")
    assert dark["refused"] is True
    # The right light class for the crop class is not refused.
    ok = placement.score_site(
        {"pos": [100, 100, 175],
         "farm": {"total_tiles": 9, "soil_tiles": 9, "stone_tiles": 0,
                  "light": "dark", "biomes": []}},
        "farm_plot", ctx=_ctx(), subtype="subterranean")
    assert ok["refused"] is False


def test_score_site_unknown_subtype_is_refused():
    out = placement.score_site({"pos": [100, 100, 175]},
                               "stockpile", ctx=_ctx(),
                               subtype="nope")
    assert out["refused"] is True
    assert "unknown subtype" in out["reason"]


def test_score_site_nearer_exposed_ranks_below_farther_sheltered():
    # The core proof: a nearer site that is exposed (near a noise
    # source, for a bedroom) must rank below a farther sheltered
    # one, and the why must name the reason.
    ctx = _ctx(noise_sources=[((102, 100, 175), 8)])
    near_noisy = placement.score_site(
        {"pos": [101, 100, 175], "cover": _INDOOR, "width": 3,
         "height": 3, "enclosure": {"north": True, "east": True,
                                    "south": True, "west": True}},
        "room", ctx=ctx, subtype="bedroom")
    far_quiet = placement.score_site(
        {"pos": [112, 100, 175], "cover": _INDOOR, "width": 3,
         "height": 3, "enclosure": {"north": True, "east": True,
                                    "south": True, "west": True}},
        "room", ctx=ctx, subtype="bedroom")
    assert near_noisy["refused"] is False
    assert far_quiet["refused"] is False
    assert far_quiet["score"] > near_noisy["score"], (
        f"far sheltered {far_quiet['score']} must beat near noisy "
        f"{near_noisy['score']}")
    assert "noise" in near_noisy["why"].lower() or \
        "quiet" in near_noisy["why"].lower() or \
        "noisy" in near_noisy["why"].lower(), \
        f"why must name the noise: {near_noisy['why']!r}"


def test_find_sites_returns_scored_sites_in_score_order():
    # Two verified sites: the nearer one sits next to a noise
    # source (a workshop), the farther one is quiet. find_sites
    # must return the farther one FIRST (score order, not distance
    # order), each carrying score/why/factors.
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    # The probe returns open-sky cover so the shelter factor is
    # real; the fake client returns the same probe for every pos.
    client.probe_results[(97, 97, 175)] = {
        "ok": True, "free": True, "reachable": True, "problems": [],
        "cover": _OPEN_SKY}
    ctx = _ctx(noise_sources=[((98, 97, 175), 8)])
    out = placement.find_sites(
        client, "room", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3, ctx=ctx,
        subtype="bedroom")
    assert len(out["sites"]) >= 2
    for site in out["sites"]:
        assert "score" in site and isinstance(site["score"], int)
        assert 0 <= site["score"] <= 100
        assert "why" in site and site["why"]
        assert "factors" in site and site["factors"]
    scores = [s["score"] for s in out["sites"]]
    assert scores == sorted(scores, reverse=True), (
        f"sites must be in score order: {scores}")


def test_find_sites_refused_go_to_blocked():
    # A refuse search over indoor ground: every site is refused
    # by the open-sky gate, so sites is empty and blocked carries
    # the reason.
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    client.probe_results[(97, 97, 175)] = {
        "ok": True, "free": True, "reachable": True, "problems": [],
        "cover": _INDOOR}
    out = placement.find_sites(
        client, "stockpile", 5, 5, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3,
        subtype="refuse")
    assert out["sites"] == []
    assert out["blocked"], "refused sites must be reported, not dropped"
    assert "open sky" in out["blocked"][0]["reason"]


def test_find_sites_unknown_subtype_raises():
    client = _FakeClient()
    with pytest.raises(ValueError, match="unknown subtype"):
        placement.find_sites(
            client, "stockpile", 5, 5, centre=(97, 97, 175),
            surface_z=175, from_pos=(97, 97, 175),
            subtype="nope")


def test_find_sites_furniture_bed_verifies_1x1():
    # LP bed loop follow-up (2026-11-29): the daemon derives bed
    # sites as 1x1 "furniture" sites, subtype "bed". A WALL tile
    # never appears in the verified list: the probe layer keeps a
    # not-free candidate out, and the next free tile is offered
    # instead. (The fake client's default slice is all floor, so
    # the nearest candidate is the centre tile itself.)
    client = _FakeClient()
    # The nearest candidate (97, 97, 175) probes as a WALL tile.
    client.probe_results[(97, 97, 175)] = {
        "ok": True, "free": False, "reachable": False,
        "problems": ["tile 97,97 is WALL"]}
    out = placement.find_sites(
        client, "furniture", 1, 1, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3,
        subtype="bed")
    assert out["sites"], "a wall tile must not empty the list"
    assert all(site["pos"] != [97, 97, 175] for site in out["sites"])
    assert all(site["reachable"] is True for site in out["sites"])
    assert all(site["width"] == 1 and site["height"] == 1
               for site in out["sites"])
    assert out["blocked"], "the wall candidate must be reported"
    assert "WALL" in out["blocked"][0]["reason"]


def test_find_sites_furniture_bed_unknown_subtype_raises():
    # Malformed input fails loudly: an unknown furniture subtype
    # raises before any probe runs.
    client = _FakeClient()
    with pytest.raises(ValueError, match="unknown subtype"):
        placement.find_sites(
            client, "furniture", 1, 1, centre=(97, 97, 175),
            surface_z=175, from_pos=(97, 97, 175),
            subtype="nope")


def test_build_score_context_never_raises_on_empty_state():
    # The builder records None for missing pieces, never raises —
    # a factor that needs the missing piece scores neutral.
    ctx = placement.build_score_context({}, (97, 97), 175)
    assert ctx.threats == []
    assert ctx.buildings == []
    assert ctx.main_z is None
    out = placement.score_site({"pos": [100, 100, 175]},
                               "workshop", ctx=ctx)
    assert out["refused"] is False
    assert 0 <= out["score"] <= 100

def test_find_sites_shares_slice_renders_via_cache():
    # Region5 stall (2026-12-04): _derive_sites runs five
    # searches over the same centre/radius, and each rendered the
    # same z-level rect again (~1.7 s wall per render under load).
    # A shared slice_cache renders each distinct rect once: two
    # searches over the same rect issue one slice.lua call and
    # return identical sites.
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    cache: dict = {}
    first = placement.find_sites(
        client, "workshop", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3,
        slice_cache=cache)
    second = placement.find_sites(
        client, "stockpile", 5, 5, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3,
        slice_cache=cache)
    slice_calls = [c for c in client.lua_calls if "slice.lua" in c]
    assert len(slice_calls) == 1, (
        f"the shared rect must render once, got {len(slice_calls)}")
    assert first["sites"], "first search must still find sites"
    assert second["sites"], "second search must still find sites"
    assert first["deadline_hit"] is False
    assert second["deadline_hit"] is False
    # The cache key is the exact rect: a different z-level still
    # renders (the underground farm search needs its own level).
    third = placement.find_sites(
        client, "farm_plot", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3,
        z_levels=(174,), slice_cache=cache)
    slice_calls = [c for c in client.lua_calls if "slice.lua" in c]
    assert len(slice_calls) == 2, (
        f"a new z-level must render once more, got {len(slice_calls)}")
    assert third["sites"]


def test_find_sites_deadline_returns_verified_so_far():
    # Region5 stall (2026-12-04): an already-passed deadline
    # stops the search before any RPC runs and reports it — the
    # tick gets an empty (but honest) result instead of burning
    # sequential 30-60 s timeouts.
    import time

    client = _FakeClient()
    out = placement.find_sites(
        client, "workshop", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3,
        deadline=time.monotonic() - 1.0)
    assert out["sites"] == []
    assert out["deadline_hit"] is True
    assert client.lua_calls == [], "no RPC may run past the deadline"


def test_find_sites_deadline_mid_search_keeps_verified_sites():
    # A deadline that expires mid-search keeps the sites verified
    # before it expired: the result is partial, never unverified.
    # The fake client's probes are instant, so the first probe is
    # slowed to burn the budget (render + one probe fit inside
    # it, the next probe does not).
    import time

    class _SlowProbeClient(_FakeClient):
        def run_lua_json(self, code, timeout=None):
            if "probe_site" in code:
                # Burn most of the remaining budget in one probe.
                time.sleep(0.05)
            return super().run_lua_json(code, timeout=timeout)

    client = _SlowProbeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    # Gate fix (coordinator, 2026-12-04): the 0.06 s budget left
    # ~0.01 s of margin over render (~0.012 s, file reads) + one
    # 0.05 s probe, and on a loaded VM the sleep alone overshoots
    # to ~0.08 s — the test then failed 2/5 runs with zero sites
    # verified (the deadline expired before the first probe),
    # though placement.py is byte-identical to the green
    # 7719001 tree. 0.15 s keeps the shape (render + probes fit,
    # the deadline still expires mid-search) with real headroom.
    out = placement.find_sites(
        client, "workshop", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=8,
        deadline=time.monotonic() + 0.15)
    assert out["deadline_hit"] is True
    assert out["sites"], "sites verified before the deadline stay"
    assert all(s["reachable"] is True for s in out["sites"])


# -- search radius honesty (depot-plan radius refusal) --------------------
# The site finder promises to search every tile within the radius.
# A radius it cannot honour is refused, never clamped: a silent
# clamp is how a caller comes to say "no site exists" about ground
# nobody looked at (depot-plan radius-20 refusal on the clean base).


def test_find_sites_refuses_a_radius_below_the_minimum():
    client = _FakeClient()
    with pytest.raises(ValueError) as caught:
        placement.find_sites(
            client, "workshop", 3, 3, centre=(97, 97, 175),
            surface_z=175, from_pos=(97, 97, 175), search_radius=2)
    assert "outside 3..30" in str(caught.value)
    assert "will not clamp" in str(caught.value)


def test_find_sites_refuses_a_radius_above_the_maximum():
    client = _FakeClient()
    with pytest.raises(ValueError) as caught:
        placement.find_sites(
            client, "workshop", 3, 3, centre=(97, 97, 175),
            surface_z=175, from_pos=(97, 97, 175), search_radius=40)
    assert "outside 3..30" in str(caught.value)


def test_find_sites_refuses_a_non_int_radius():
    client = _FakeClient()
    for bad in ("20", 20.0, True, None):
        with pytest.raises(ValueError):
            placement.find_sites(
                client, "workshop", 3, 3, centre=(97, 97, 175),
                surface_z=175, from_pos=(97, 97, 175),
                search_radius=bad)


def test_find_sites_reports_the_radius_it_searched():
    client = _FakeClient()
    client.slices[(90, 90, 175, 104, 104)] = _free_rect_slice(
        90, 90, 104, 104)
    out = placement.find_sites(
        client, "workshop", 3, 3, centre=(97, 97, 175),
        surface_z=175, from_pos=(97, 97, 175), limit=3)
    assert out["radius"] == placement.MIN_SEARCH_RADIUS or \
        out["radius"] == 20
    assert out["radius_honored"] is True
    assert out["radius_clipped"] == {}
    assert out["radius_used"] == out["radius"]


def test_find_sites_names_the_map_edge_that_cuts_the_radius():
    # Centre (5, 5): a radius-20 request can only reach 5 tiles
    # west and north. The result says so instead of pretending.
    client = _FakeClient()
    out = placement.find_sites(
        client, "workshop", 3, 3, centre=(5, 5, 175),
        surface_z=175, from_pos=(5, 5, 175), search_radius=20)
    assert out["radius"] == 20
    assert out["radius_honored"] is False
    assert out["radius_clipped"] == {"west": 15, "north": 15}
    assert out["radius_used"] == 5


def test_find_sites_clip_is_reported_with_sites_too():
    client = _FakeClient()
    client.slices[(0, 0, 175, 14, 14)] = _free_rect_slice(0, 0, 14, 14)
    out = placement.find_sites(
        client, "workshop", 3, 3, centre=(5, 5, 175),
        surface_z=175, from_pos=(5, 5, 175), search_radius=20,
        z_levels=(175,))
    assert out["radius_honored"] is False
    assert out["radius_used"] == 5
    assert out["sites"], "a clipped search still returns what it found"

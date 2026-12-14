"""Unit tests for the verified action layer (phase 2).

The Python plumbing (pre/postcondition logic, failure paths, pause
restore, no-retry behaviour) is tested against a FakeClient that
simulates the game at the transport level: it parses the PARAMS block
out of the Lua the action layer generates and answers each helper the
way the real Lua helpers would, against a small in-memory fort. The Lua
helpers themselves are exercised by tests/test_actions_live.py against
the real game.
"""

import contextlib
import io
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness import actions  # noqa: E402
from dfhack_rpc import DFHackError, RemoteError, TransportError  # noqa: E402


# -- a tiny Lua-table parser for the PARAMS block --------------------------

def _parse_lua_table(text):
    """Parse the PARAMS literal the action layer generates."""
    pos = 0

    def skip_ws():
        nonlocal pos
        while pos < len(text) and text[pos] in " \t":
            pos += 1

    def parse_value():
        nonlocal pos
        skip_ws()
        ch = text[pos]
        if ch == "{":
            return parse_table()
        if ch == '"':
            return parse_string()
        m = re.compile(r"-?\d+").match(text, pos)
        if m:
            pos = m.end()
            return int(m.group(0))
        for word, val in (("true", True), ("false", False), ("nil", None)):
            if text.startswith(word, pos):
                pos += len(word)
                return val
        raise ValueError(f"cannot parse at {pos}: {text[pos:pos + 20]!r}")

    def parse_string():
        nonlocal pos
        assert text[pos] == '"'
        pos += 1
        out = bytearray()
        while text[pos] != '"':
            if text[pos] == "\\":
                m = re.compile(r"\\(\d+)").match(text, pos)
                if not m:
                    raise ValueError("bad escape in PARAMS string")
                out.append(int(m.group(1)))
                pos = m.end()
            else:
                out.extend(text[pos].encode("utf-8"))
                pos += 1
        pos += 1
        return bytes(out).decode("cp437")

    def parse_table():
        nonlocal pos
        assert text[pos] == "{"
        pos += 1
        arr, obj = [], {}
        while True:
            skip_ws()
            if text[pos] == "}":
                pos += 1
                return obj if obj else arr
            key = None
            m = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*=").match(text, pos)
            if m:
                key = m.group(1)
                pos = m.end()
            val = parse_value()
            if key is None:
                arr.append(val)
            else:
                obj[key] = val
            skip_ws()
            if text[pos] == ",":
                pos += 1

    return parse_value()


class _SingleBool:
    def __init__(self, value):
        self.Value = value


class FakeGame:
    """Minimal simulated fort: z=41 is all wall, z=42 is all floor."""

    def __init__(self):
        self.paused = True
        self.dig = {}  # (x, y, z) -> mode name
        self.smooth = {}  # (x, y, z) -> 1 (smooth) or 2 (engrave)
        # Tiles whose tiletype.special is SMOOTH (tests set per
        # case): the real act_smooth refuses smooth on them and
        # requires them for engrave. Tiles carrying an engraving
        # (tests set per case): the real act_smooth refuses
        # engrave on them (a tile can only be engraved once).
        self.smoothed = set()  # (x, y, z)
        self.engraved = set()  # (x, y, z)
        # Tiles with no allocated map block (live S1 755/756: the
        # deep z-levels). Tests set this per case.
        self.unallocated = set()  # (x, y, z)
        # Tiles probe_site reports as WALL (verified-sites-and-
        # gather): a build rect covering one fails site-not-free.
        # Tests set this per case.
        self.blocked_tiles = set()  # (x, y, z)
        # When set, probe_dig.lua fails with this error (the live
        # nil-index error, verbatim) instead of returning counts.
        self.probe_dig_error = None
        # Same, for probe_smooth.lua.
        self.probe_smooth_error = None
        self.plants = [
            {"pos": [101, 103, 32], "kind": "tree",
             "des": [101, 103, 32], "marked": False,
             "species": "OAK", "dead": False},
            {"pos": [97, 98, 42], "kind": "shrub",
             "des": [97, 98, 42], "marked": False,
             "species": "BILBERRY", "brewable": True, "dead": False},
            {"pos": [99, 106, 42], "kind": "shrub",
             "des": [99, 106, 42], "marked": False,
             "species": "RASPBERRY", "brewable": True, "dead": False},
            # A dead shrub (tiletype ShrubDead): designatable, but
            # the game never creates a GatherPlants job for it
            # (sterile-shrub gather, 2026-12-05). Outside every
            # existing test box, so those tests keep one live shrub.
            {"pos": [90, 90, 42], "kind": "shrub",
             "des": [90, 90, 42], "marked": False,
             "species": "STRING_BEAN", "brewable": False, "dead": True},
            # A sapling: neither tree nor shrub — both actions ignore it.
            {"pos": [100, 100, 32], "kind": "sapling",
             "des": [100, 100, 32], "marked": False,
             "species": None, "dead": False},
        ]
        # When True, probe_plants omits the `dead` flag (an old
        # probe): the action must read that as live, never refuse.
        self.plants_omit_dead = False
        self.jobs = []
        self.next_job_id = 1
        # Jobs whose removal was requested while paused: the real game
        # only drops them from world.jobs.list on a tick, so they stay
        # visible until the fake is unpaused (see FakeClient.call).
        self.pending_removal_ids = set()
        self.process_cancels = True  # False: cancellations never land
        self.orders = []
        self.next_order_id = 0
        self.buildings = [{"id": 0, "type": "Wagon", "type_id": 32,
                           "x1": 94, "y1": 94, "x2": 96, "y2": 96, "z": 42,
                           "center": [95, 95, 42], "construction_stage": 3,
                           "jobs": 0, "contained_items": 59}]
        self.next_building_id = 1
        self.citizens = [
            {"id": 1, "name": "Udil Testdwarf",
             "labors": ["MINE", "HAUL_STONE"],
             # Current job ({type, id, pos} or None) — the units
             # section shape (units.lua); the VG-26 re-verification
             # reads it to check the dwarf is still on the job.
             "job": None},
            {"id": 2, "name": "Deduk Stâkudunib",
             "labors": ["CARPENTER"], "job": None},
        ]
        self.material = {"WOOD": {"total": 3, "accessible": 3,
                                  # Stand-in wood material: the real
                                  # probe returns the first accessible
                                  # item's mat_type/mat_index, and the
                                  # action layer only needs a non-(-1)
                                  # value to pass an explicit filter.
                                  "mat_type": 0, "mat_index": 0}}
        # Stocks the queue_job material fail-fast reads (general
        # material awareness, 2026-11-27). Tests override per case.
        self.stocks = {"drink_units": 35, "food_units": 32,
                       "food_stacks": 12, "wood_units": 124,
                       "stone_units": 0, "seeds_units": 35,
                       "barrels": 15, "empty_barrels": 3,
                       "by_material": [
                           # Real plants (type PLANT, STRUCTURAL,
                           # flagged brewable by stocks.lua) — NOT
                           # the old DRINK-material entry, which
                           # counted brewed drink as plants
                           # (2026-11-27, external review C3).
                           {"type": "PLANT",
                            "material":
                            "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
                            "brewable": True, "units": 33}]}
        self.spawn_jobs = True       # tier-2: game spawns FellTree/etc.
        # Plants whose mark the game consumes on a tick without ever
        # spawning a job (live: dead STRING_BEAN (41,44,65) had its
        # mark consumed at ~59s with no job, 2026-12-05; 4 live
        # shrubs stayed sterile the same way). Positions as tuples.
        self.sterile_plants = set()
        # Plants that despawn on a tick (live: the same (41,44)
        # shrub despawned after its mark was consumed — dead shrubs
        # rot). Positions as tuples.
        self.despawn_plants = set()
        # Plants a test says were gathered on the next tick:
        # the plant is removed and ALL its jobs leave the list
        # with it — the game's own dedup (remark-duplicate-
        # gather-job, 2026-12-07: on the scratch fort the duplicate
        # GatherPlants job vanished in the same poll window as the
        # gather in 4/4 gathers, never lingering). Positions as
        # tuples. Tests set this per case.
        self.gather_plants = set()
        self.suspend_noop = False  # True: act_job_suspend reports ok
        self.stockpile_no_populate = False
        # without flipping the flag (read-back verification test).
        # VG-35b: items for set_item_forbidden — (id, type, forbid,
        # in_play, pos). Tests set this per case; the default fort
        # has no loose items to forbid.
        self.items = []
        self.forbid_noop = False  # True: act_item_forbid reports ok
        # without flipping the flag (read-back verification test).
        # VG-52: kitchen exclusions — (exc_type, plant_index) pairs
        # present in the fake fort's ui.kitchen vectors, keyed the
        # way the real helper reads them (off a live PLANT item).
        # plant_raws maps raw id -> plant raw index (live:
        # MUSHROOM_HELMET_PLUMP is 172); kitchen_plants is the set
        # of raw indices with a live PLANT item in stock (cave
        # wheat has a raw but no live item — the no-plant refusal).
        self.plant_raws = {"MUSHROOM_HELMET_PLUMP": 172,
                           "GRASS_WHEAT_CAVE": 173}
        self.kitchen_plants = {172}
        self.kitchen = set()
        self.complete_builds = True  # buildings finish construction
        self.build_polls = 0
        # Game clock (status section): advances 46 ticks per unpause
        # burst — the ~46 ticks/s measured burst pace the wait's
        # docstring states — the stand-in for game time the tick
        # budget reads.
        self.year_tick = 0
        # When a trap's material is assigned (VG-30: the live game
        # places a trap with mat NONE even though act_build passed
        # an explicit material filter — the mechanism is assigned
        # during construction): "placement" (default, the filter
        # lands on the building at once), "construction" (placed
        # mat NONE, assigned when construction completes), "never"
        # (construction completes and still no material). Trap
        # builds only; workshops keep placement assignment.
        self.mat_assign = "placement"
        self.pending_mat = {}  # building id -> (mat_type, mat_index)
        self.process_dig_requested = False
        self.calls = []              # (helper, params) for call counting
        # Picks probe_picks.lua reports (weapon records): tests set
        # this to the fort's pick census (Udibendok-shaped by
        # default: none). picks_fail makes the probe raise, for the
        # census-unavailable path.
        self.picks = []
        self.picks_fail = False
        # Smelt-ore track: noble appointments (probe_nobles.lua
        # shape: responsibility -> [{unit_id, name, ...}]) and
        # the inorganic raws (ore_index.lua: 0-based scan of
        # raws.inorganics — the fake table is small and the
        # tests name its indices, never the live world's: gold
        # is 189 there, 2 here; the shape is what is tested).
        self.nobles = {}
        # probe_nobles citizens count; None = field absent
        # (old probe shape, office ensure must fall through).
        self.nobles_citizens = None
        self.inorganics = ["LIMONITE", "GARNIERITE", "NATIVE_GOLD"]
        # resolve_material.lua: token -> (mat_type, mat_index).
        # Tests set the entries their case needs; an absent token
        # resolves to ok=false, like the real helper on an unknown
        # material. (Live pig-tail cloth is 422/173 in the S2 world;
        # the fake's indices are its own, never the live world's.)
        self.material_tokens = {}
        # R2-15: burrows + civilian alerts — the fake fort starts
        # like a fresh fort: no burrows, the two default alerts,
        # Inactive active.
        self.burrows = []
        self.alerts = [{"id": 0, "name": "Inactive", "burrows": []},
                       {"id": 1, "name": "Active/Training",
                        "burrows": []}]
        self.civ_alert_idx = 0
        self.next_burrow_id = 0
        self.next_alert_id = 2

    # -- shape of the observe sections the actions read --------------------
    def section(self, name):
        if name == "map":
            return {"size_tiles": [192, 192], "z_levels": 58}
        if name == "burrows":
            return {"burrows": [dict(b, units=list(b["units"]))
                                for b in self.burrows],
                    "alerts": [dict(a, burrows=list(a["burrows"]))
                               for a in self.alerts],
                    "civ_alert_idx": self.civ_alert_idx,
                    "next_burrow_id": self.next_burrow_id,
                    "next_alert_id": self.next_alert_id,
                    "create_probe": {"constructor_exists": True,
                                     "has_name_field": True}}
        if name == "jobs":
            return {"list": list(self.jobs), "count": len(self.jobs),
                    "counts_by_type": [],
                    "manager_orders": [dict(o) for o in self.orders],
                    "manager_order_count": len(self.orders)}
        if name == "buildings":
            return {"list": [dict(b) for b in self.buildings],
                    "count": len(self.buildings), "summary": []}
        if name == "status":
            return {"year_tick": self.year_tick, "paused": self.paused}
        if name == "units":
            return {"citizens": [
                {"id": c["id"], "name": c["name"],
                 "labors": list(c["labors"]),
                 "mood": c.get("mood", -1),
                 "mood_name": c.get("mood_name", "none"),
                 "job": (dict(c["job"]) if c.get("job") else None)}
                for c in self.citizens],
                "citizen_count": len(self.citizens)}
        if name == "reports":
            return {"announcements": [], "announcement_count": 0,
                    "reports": [], "report_count": 0}
        if name == "stocks":
            return dict(self.stocks)
        raise AssertionError(f"unexpected section {name!r}")

    # -- helper simulation --------------------------------------------------
    def run_helper(self, name, params):
        self.calls.append((name, params))
        if name == "probe_dig.lua":
            if self.probe_dig_error is not None:
                return {"ok": False, "probe": "dig",
                        "error": self.probe_dig_error}
            total = sum(1 for (x, y, z) in self.dig
                        if params["x0"] <= x <= params["x1"]
                        and params["y0"] <= y <= params["y1"]
                        and z == params["z0"])
            unallocated = sum(
                1 for x in range(params["x0"], params["x1"] + 1)
                for y in range(params["y0"], params["y1"] + 1)
                if (x, y, params["z0"]) in self.unallocated)
            return {"ok": True, "probe": "dig", "dig_total": total,
                    "dig_by_type": ([{"type": "Default", "count": total}]
                                    if total else []),
                    "unallocated": unallocated}
        if name == "act_dig.lua":
            if params["mode"] != "clear":
                bad = [[x, y, "unallocated"]
                       for x in range(params["x0"], params["x1"] + 1)
                       for y in range(params["y0"], params["y1"] + 1)
                       if (x, y, params["z0"]) in self.unallocated]
                if bad:
                    return {"ok": False, "action": "dig",
                            "kind": "precondition",
                            "error": "not all tiles are a valid shape for "
                            + params["mode"],
                            "bad_tiles": bad,
                            "unallocated_count": len(bad)}
                bad = [[x, y, "FLOOR"]
                       for x in range(params["x0"], params["x1"] + 1)
                       for y in range(params["y0"], params["y1"] + 1)
                       if params["z0"] == 42]
                if bad:
                    return {"ok": False, "action": "dig",
                            "kind": "precondition",
                            "error": "not all tiles are walls",
                            "bad_tiles": bad,
                            "unallocated_count": 0}
                for x in range(params["x0"], params["x1"] + 1):
                    for y in range(params["y0"], params["y1"] + 1):
                        self.dig[(x, y, params["z0"])] = params["mode"]
                return {"ok": True, "action": "dig",
                        "mode": params["mode"],
                        "set": (params["x1"] - params["x0"] + 1)
                        * (params["y1"] - params["y0"] + 1), "cleared": 0,
                        "skipped_unallocated": 0}
            cleared = sum(1 for (x, y, z) in list(self.dig)
                          if params["x0"] <= x <= params["x1"]
                          and params["y0"] <= y <= params["y1"]
                          and z == params["z0"]
                          and (x, y, z) not in self.unallocated)
            for k in list(self.dig):
                x, y, z = k
                if ((x, y, z) not in self.unallocated
                        and params["x0"] <= x <= params["x1"]
                        and params["y0"] <= y <= params["y1"]
                        and z == params["z0"]):
                    del self.dig[k]
            skipped = sum(
                1 for x in range(params["x0"], params["x1"] + 1)
                for y in range(params["y0"], params["y1"] + 1)
                if (x, y, params["z0"]) in self.unallocated)
            return {"ok": True, "action": "dig", "mode": "clear",
                    "set": 0, "cleared": cleared,
                    "skipped_unallocated": skipped}
        if name == "probe_smooth.lua":
            if self.probe_smooth_error is not None:
                return {"ok": False, "probe": "smooth",
                        "error": self.probe_smooth_error}
            in_rect = [(x, y, z) for (x, y, z) in self.smooth
                       if params["x0"] <= x <= params["x1"]
                       and params["y0"] <= y <= params["y1"]
                       and z == params["z0"]]
            unallocated = sum(
                1 for x in range(params["x0"], params["x1"] + 1)
                for y in range(params["y0"], params["y1"] + 1)
                if (x, y, params["z0"]) in self.unallocated)
            return {"ok": True, "probe": "smooth",
                    "smooth_total": len(in_rect),
                    "smooth_count": sum(
                        1 for k in in_rect if self.smooth[k] == 1),
                    "engrave_count": sum(
                        1 for k in in_rect if self.smooth[k] == 2),
                    "unallocated": unallocated}
        if name == "act_smooth.lua":
            kind = params["kind"]
            if kind != "clear":
                bad = []
                for x in range(params["x0"], params["x1"] + 1):
                    for y in range(params["y0"], params["y1"] + 1):
                        tile = (x, y, params["z0"])
                        if tile in self.unallocated:
                            bad.append([x, y, "unallocated"])
                        elif kind == "smooth" \
                                and tile in self.smoothed:
                            bad.append([x, y, "already smooth"])
                        elif kind == "engrave" \
                                and tile not in self.smoothed:
                            bad.append(
                                [x, y, "not smooth yet (smooth first)"])
                        elif kind == "engrave" \
                                and tile in self.engraved:
                            bad.append([x, y, "already engraved"])
                if bad:
                    return {"ok": False, "action": "smooth",
                            "kind": "precondition",
                            "error": "not all tiles are valid for "
                            + kind,
                            "bad_tiles": bad,
                            "unallocated_count": sum(
                                1 for t in bad
                                if t[2] == "unallocated")}
                value = 1 if kind == "smooth" else 2
                for x in range(params["x0"], params["x1"] + 1):
                    for y in range(params["y0"], params["y1"] + 1):
                        self.smooth[(x, y, params["z0"])] = value
                return {"ok": True, "action": "smooth", "kind": kind,
                        "set": (params["x1"] - params["x0"] + 1)
                        * (params["y1"] - params["y0"] + 1),
                        "cleared": 0, "skipped_unallocated": 0}
            cleared = sum(1 for (x, y, z) in list(self.smooth)
                          if params["x0"] <= x <= params["x1"]
                          and params["y0"] <= y <= params["y1"]
                          and z == params["z0"]
                          and (x, y, z) not in self.unallocated)
            for k in list(self.smooth):
                x, y, z = k
                if ((x, y, z) not in self.unallocated
                        and params["x0"] <= x <= params["x1"]
                        and params["y0"] <= y <= params["y1"]
                        and z == params["z0"]):
                    del self.smooth[k]
            skipped = sum(
                1 for x in range(params["x0"], params["x1"] + 1)
                for y in range(params["y0"], params["y1"] + 1)
                if (x, y, params["z0"]) in self.unallocated)
            return {"ok": True, "action": "smooth", "kind": "clear",
                    "set": 0, "cleared": cleared,
                    "skipped_unallocated": skipped}
        if name in ("probe_plants.lua", "act_plants.lua"):
            in_rect = [p for p in self.plants
                       if p["kind"] == params["kind"]
                       and p["pos"][2] == params["z0"]
                       and params["x0"] <= p["pos"][0] <= params["x1"]
                       and params["y0"] <= p["pos"][1] <= params["y1"]]
            if name == "probe_plants.lua":
                plants = []
                for q in in_rect:
                    entry = {"pos": q["pos"], "des": q["des"],
                             "marked": q["marked"],
                             "species": q.get("species"),
                             "brewable": q.get("brewable", False)}
                    if not self.plants_omit_dead:
                        entry["dead"] = q.get("dead", False)
                    plants.append(entry)
                return {"ok": True, "probe": "plants",
                        "kind": params["kind"], "total": len(in_rect),
                        "marked": sum(1 for p in in_rect if p["marked"]),
                        "plants": plants}
            if not in_rect:
                return {"ok": False, "action": "plants",
                        "kind": "precondition", "error": "no trees in area",
                        "found": 0}
            changed, already = [], []
            for p in in_rect:
                if params["mark"] and not p["marked"]:
                    p["marked"] = True
                    changed.append(p)
                    # A dead shrub never yields a job (the live
                    # game creates none for it); the mark still sets.
                    # A sterile plant (tests set per case) likewise
                    # never yields one: its mark is consumed on a
                    # tick instead (see FakeClient.call).
                    sterile = (
                        p["kind"] == "shrub"
                        and p.get("dead") is True) \
                        or tuple(p["pos"]) in self.sterile_plants
                    if self.spawn_jobs and not sterile:
                        jtype = ("FellTree" if p["kind"] == "tree"
                                 else "GatherPlants")
                        self.jobs.append(
                            {"id": self.next_job_id, "type": jtype,
                             "pos": list(p["des"])})
                        self.next_job_id += 1
                elif not params["mark"] and p["marked"]:
                    p["marked"] = False
                    changed.append(p)
                    # Removal is deferred: the jobs stay listed until
                    # the game ticks (unpause), like the real game.
                    for j in self.jobs:
                        if j["pos"] == p["des"]:
                            self.pending_removal_ids.add(j["id"])
                else:
                    already.append(p)
                    if not params["mark"] and p["kind"] == "shrub":
                        # Unmarking a shrub whose mark was already
                        # consumed at spawn (changed=0) still removes
                        # its GatherPlants jobs on ticks (live,
                        # remark-duplicate-gather-job unmark check,
                        # 2026-12-07: job 97 left ~680 ticks after
                        # an unmark that changed nothing). Shrubs
                        # only — FellTree jobs never leave the list
                        # live, so trees get no such removal.
                        for j in self.jobs:
                            if j["pos"] == p["des"] \
                                    and j["type"] == "GatherPlants":
                                self.pending_removal_ids.add(j["id"])
            return {"ok": True, "action": "plants",
                    "kind": params["kind"], "mark": params["mark"],
                    "found": len(in_rect),
                    "changed": [{"pos": p["pos"]} for p in changed],
                    "already": [{"pos": p["pos"]} for p in already]}
        if name == "probe_jobs_at.lua":
            tiles = [tuple(t) for t in params["tiles"]]
            found = [j for j in self.jobs
                     if j["type"] in params["types"]
                     and tuple(j["pos"]) in tiles]
            return {"ok": True, "probe": "jobs_at", "jobs": found,
                    "count": len(found)}
        if name == "probe_picks.lua":
            if self.picks_fail:
                raise RuntimeError("probe failed")
            # Mirrors the real helper: the pick census over the
            # fort's picks (subtype 7). The fake's records are used
            # as-is (digging.pick_census validates them).
            return {"ok": True, "weapons": [dict(p) for p in self.picks],
                    "miner": {}}
        if name == "probe_material.lua":
            m = self.material.get(params["item_type"],
                                  {"total": 0, "accessible": 0})
            return {"ok": True, "probe": "material",
                    "item_type": params["item_type"], **m}
        if name == "probe_site.lua":
            problems = []
            for x in range(params["x"],
                           params["x"] + params["width"]):
                for y in range(params["y"],
                               params["y"] + params["height"]):
                    if (x, y, params["z"]) in self.blocked_tiles:
                        problems.append(f"tile {x},{y} is WALL")
            return {"ok": True, "probe": "site",
                    "free": not problems, "problems": problems}
        if name == "probe_crop.lua":
            # Mirrors the real helper: resolves a plant raw id to
            # its live facts (index into raws.plants.all). Unknown
            # raw -> ok False, like the live probe.
            index = self.plant_raws.get(params["crop"])
            if index is None:
                return {"ok": False, "crop": params["crop"],
                        "error": "no plant raw "
                        f"{params['crop']}"}
            return {"ok": True, "crop": params["crop"],
                    "index": index, "depth_min": 1, "depth_max": 3,
                    "growdur": 300,
                    "seasons": ["SPRING", "SUMMER", "AUTUMN",
                               "WINTER"],
                    "biome_flags": ["BIOME_SUBTERRANEAN_WATER"],
                    "cur_season": 0, "cur_season_name": "spring"}
        if name == "act_kitchen.lua":
            # Mirrors the real helper: the key is read off a live
            # PLANT item, so a species with no live item refuses
            # (precondition); otherwise find/add/remove + read-back
            # over the fake's exclusion set. Row indices are fake
            # (0 when present, -1 when absent) — only the
            # present/absent distinction is contractual.
            exc = {"cook": 1, "brew": 2}.get(params["exc_type"])
            if exc is None or not isinstance(params.get("enable"),
                                              bool):
                return {"ok": False, "kind": "precondition",
                        "error": "bad kitchen params"}
            if params["plant_index"] not in self.kitchen_plants:
                return {"ok": False,
                        "action": "set-kitchen-exclusion",
                        "kind": "precondition",
                        "error": "no PLANT item of "
                        f"{params['plant']} in stock"}
            key = (exc, params["plant_index"])
            before = 0 if key in self.kitchen else -1
            if params["enable"]:
                if key in self.kitchen:
                    already = True
                else:
                    self.kitchen.add(key)
                    already = False
            else:
                if key not in self.kitchen:
                    already = True
                else:
                    self.kitchen.discard(key)
                    already = False
            after = 0 if key in self.kitchen else -1
            return {"ok": True, "action": "set-kitchen-exclusion",
                    "plant": params["plant"],
                    "plant_index": params["plant_index"],
                    "exc_type": params["exc_type"],
                    "enabled": params["enable"],
                    "already": already, "before": before,
                    "after": after,
                    "key": {"item_type": "PLANT",
                            # Live value (runtime-enums fixture:
                            # PLANT is list index 53, value 53 —
                            # index == live value since the
                            # 2026-12-04 re-derivation).
                            "item_type_id": 53, "item_subtype": -1,
                            "mat_type": 0,
                            "mat_index": params["plant_index"]}}
        if name == "act_order.lua":
            if params["mode"] == "create":
                oid = self.next_order_id
                self.next_order_id += 1
                self.orders.append(
                    {"id": oid, "job_type": params["job_type"],
                     "job_type_name": params["job_type"],
                     "amount_left": params["amount"],
                     "amount_total": params["amount"],
                     "mat_type": params.get("mat_type", -1),
                     "mat_index": params.get("mat_index", -1),
                     "item_type": params.get("item_type", -1),
                     "item_subtype": params.get("item_subtype", -1)})
                return {"ok": True, "action": "order", "mode": "create",
                        "id": oid, "job_type": params["job_type"],
                        "amount_left": params["amount"],
                        "amount_total": params["amount"],
                        "mat_type": params.get("mat_type", -1),
                        "mat_index": params.get("mat_index", -1),
                        "item_type": params.get("item_type", -1),
                        "item_subtype": params.get("item_subtype", -1)}
            keep = [o for o in self.orders
                    if o["id"] != params["order_id"]]
            if len(keep) == len(self.orders):
                return {"ok": False, "action": "order",
                        "kind": "precondition",
                        "error": "no manager order with id "
                        f"{params['order_id']}"}
            gone = [o for o in self.orders
                    if o["id"] == params["order_id"]][0]
            self.orders = keep
            return {"ok": True, "action": "order", "mode": "remove",
                    "id": params["order_id"],
                    "job_type": gone["job_type"]}
        if name == "ore_index.lua":
            # Mirrors the real helper: 0-based scan of
            # raws.inorganics. Unknown token -> ok False, like
            # the live probe.
            token = params.get("token")
            if token in self.inorganics:
                return {"ok": True, "token": token,
                        "index": self.inorganics.index(token)}
            return {"ok": False, "token": token,
                    "error": f"no inorganic raw {token!r}"}
        if name == "probe_nobles.lua":
            out = {"ok": True, "nobles": dict(self.nobles)}
            if self.nobles_citizens is not None:
                out["citizens"] = self.nobles_citizens
            return out
        if name == "rooms.lua":
            rooms = []
            for b in self.buildings:
                if b.get("type") != "Chair":
                    continue
                is_room = bool(b.get("is_room"))
                owner = b.get("owner_id", -1)
                rooms.append({
                    "building_id": b["id"], "type": "Chair",
                    "pos": list(b.get("center", [0, 0, 0])),
                    "description": ("Meager Office"
                                    if is_room and owner != -1 else ""),
                    "owner_id": owner, "is_room": is_room})
            return {"ok": True, "rooms": rooms}
        if name == "assign_office.lua":
            target = next((b for b in self.buildings
                           if b["id"] == params["building_id"]
                           and b.get("type") == "Chair"), None)
            if target is None:
                return {"ok": False,
                        "error": "no chair building #"
                        f"{params['building_id']}"}
            target["is_room"] = True
            target["owner_id"] = params["unit_id"]
            return {"ok": True, "building_id": target["id"],
                    "unit_id": params["unit_id"],
                    "description": "Meager Office",
                    "owner_id": params["unit_id"]}
        if name == "probe_bldg_mat.lua":
            target = next((b for b in self.buildings
                           if b["id"] == params["building_id"]), None)
            if target is None:
                return {"ok": False,
                        "error": "no building #"
                        f"{params['building_id']}"}
            return {"ok": True, "building_id": target["id"],
                    "mat_type": target.get("mat_type", -1),
                    "mat_index": target.get("mat_index", -1),
                    "mat_name": None,
                    "construction_stage":
                        target.get("construction_stage")}
        if name == "act_build.lua":
            bid = self.next_building_id
            self.next_building_id += 1
            # VG-30: the live game places a trap with mat NONE even
            # though act_build passed an explicit material filter —
            # the mechanism is assigned during construction.
            place_mat = (params.get("mat_type"),
                         params.get("mat_index"))
            if (params.get("type") == "Trap"
                    and self.mat_assign in ("construction", "never")):
                if self.mat_assign == "construction":
                    self.pending_mat[bid] = place_mat
                place_mat = (-1, -1)
            self.buildings.append(
                {"id": bid, "type": params.get("type", "Workshop"),
                 "type_id": 13,
                 "x1": params["x"], "y1": params["y"],
                 "x2": params["x"] + params["width"] - 1,
                 "y2": params["y"] + params["height"] - 1,
                 "z": params["z"],
                 "center": [params["x"] + 1, params["y"] + 1, params["z"]],
                 "construction_stage": 0, "jobs": 1,
                 "contained_items": 0,
                 # The real buildings.lua re-read carries the
                 # trap_type (df.trap_type) for Trap buildings,
                 # so the mock stores it the same way.
                 **({"trap_type": params.get("subtype")}
                    if params.get("type") == "Trap" else {}),
                 # No material filter in the params means the real
                 # game sometimes creates a mat-NONE building; the
                 # mock stores -1 so the fail-fast path is exercised.
                 "mat_type": place_mat[0]
                 if place_mat[0] is not None else -1,
                 "mat_index": place_mat[1]
                 if place_mat[1] is not None else -1})
            self.jobs.append({"id": self.next_job_id,
                              "type": "ConstructBuilding",
                              "pos": [params["x"] + 1, params["y"] + 1,
                                      params["z"]]})
            self.next_job_id += 1
            self.build_polls = 0
            return {"ok": True, "action": "build", "id": bid,
                    "center": [params["x"] + 1, params["y"] + 1,
                               params["z"]],
                    "construction_stage": 0}
        if name == "act_furniture.lua":
            bid = self.next_building_id
            self.next_building_id += 1
            self.buildings.append(
                {"id": bid, "type": params["kind"], "type_id": 0,
                 "x1": params["x"], "y1": params["y"],
                 "x2": params["x"], "y2": params["y"],
                 "z": params["z"],
                 "center": [params["x"], params["y"], params["z"]],
                 "construction_stage": 0, "jobs": 1,
                 "contained_items": 0})
            self.jobs.append({"id": self.next_job_id,
                              "type": "ConstructBuilding",
                              "pos": [params["x"], params["y"],
                                      params["z"]]})
            self.next_job_id += 1
            self.build_polls = 0
            return {"ok": True, "action": "build-furniture",
                    "kind": params["kind"], "id": bid,
                    "center": [params["x"], params["y"], params["z"]],
                    "x1": params["x"], "y1": params["y"],
                    "x2": params["x"], "y2": params["y"],
                    "z": params["z"], "construction_stage": 0}
        if name == "act_stockpile.lua":
            # Mirrors the real helper (VG-35 attempt 5): flag +
            # populated sub-vectors, or the stockpile accepts
            # nothing. stockpile_no_populate models the old
            # flag-only helper.
            bid = self.next_building_id
            self.next_building_id += 1
            self.buildings.append(
                {"id": bid, "type": "Stockpile",
                 "subtype": params["category"],
                 "center": [params["x"], params["y"],
                            params["z"]]})
            populated = ([] if self.stockpile_no_populate
                         else [f"{params['category']}.mats"])
            return {"ok": True, "building_id": bid,
                    "category": params["category"],
                    "flag_set": True,
                    "settings_populated": populated,
                    "vector_size": 922,
                    "pos": [params["x"], params["y"], params["z"]],
                    "width": params["width"],
                    "height": params["height"]}
        if name == "act_job_suspend.lua":
            # Mirrors the real helper: find the job by id in the
            # world jobs list and set job.flags.suspend. A missing
            # job is a precondition (it finished or was cancelled
            # between the action's before-read and the write).
            target = next((j for j in self.jobs
                           if j.get("id") == params["job_id"]), None)
            if target is None:
                return {"ok": False, "action": "job-suspend",
                        "kind": "precondition",
                        "error": "no job #"
                        f"{params['job_id']}"}
            was = target.get("suspend") is True
            worker_removed = None
            detach = None
            if not self.suspend_noop:
                target["suspend"] = params["suspend"]
                # VG-35 attempt 5 + hunger-preemption: suspend
                # also detaches the worker (flag alone does not
                # interrupt him; removeWorker alone only detaches
                # workshop jobs, so the helper unlinks the
                # UNIT_WORKER ref for the rest).
                if params["suspend"] \
                        and target.get("worker") is not None:
                    worker_removed = target["worker"]
                    target["worker"] = None
                    detach = "unlink"
            return {"ok": True, "action": "job-suspend",
                    "job_id": target["id"],
                    "job_type": target["type"],
                    "suspend": params["suspend"], "was": was,
                    "worker_removed": worker_removed,
                    "detach": detach,
                    "worker_after": target.get("worker")
                    if params["suspend"] else None}
        if name == "act_item_forbid.lua":
            # Mirrors the real helper: find the item by id, refuse
            # a missing item or one outside the in-play set, set
            # item.flags.forbid, read it back. Idempotent: already
            # in the wanted state succeeds without writing.
            iid = params.get("item_id")
            enable = params.get("enable")
            if (not isinstance(iid, int) or isinstance(iid, bool)
                    or iid < 0 or not isinstance(enable, bool)):
                return {"ok": False, "action": "item-forbid",
                        "kind": "precondition",
                        "error": "bad item-forbid params"}
            target = next((it for it in self.items
                           if it.get("id") == iid), None)
            if target is None:
                return {"ok": False, "action": "item-forbid",
                        "kind": "precondition",
                        "error": "no item #" f"{iid}"}
            if target.get("in_play") is not True:
                return {"ok": False, "action": "item-forbid",
                        "kind": "precondition",
                        "error": "item #" f"{iid} is not in play"}
            was = target.get("forbid") is True
            already = was == enable
            if not already and not self.forbid_noop:
                target["forbid"] = enable
            after = target.get("forbid") is True
            ok_out = {"ok": True, "action": "item-forbid",
                      "item_id": iid, "forbid": after, "was": was,
                      "already": already,
                      "item_type": target.get("type"),
                      "pos": list(target.get("pos") or [])}
            if self.forbid_noop and not already:
                # The lying-helper case: reports ok while the flag
                # never moved. The Python side has no independent
                # re-read for items (the observe items section is
                # aggregate), so it must catch this from the
                # helper's own reported flag — return ok=true
                # with the TRUE (unmoved) flag value.
                return ok_out
            if after != enable:
                return {"ok": False, "action": "item-forbid",
                        "error": "item #" f"{iid} forbid flag did "
                        "not stick"}
            return ok_out
        if name == "act_job.lua":
            # The real helper (fixed 2026-11-27) calls
            # linkIntoWorld(job, true), which assigns the next id
            # from the game's counter immediately — a fresh job
            # carries a real id, never -1. (-1 was the 1-arg
            # linkIntoWorld no-op; a -1 id is corrupt and the
            # action layer now rejects it.) It also attaches a
            # BUILDING_HOLDER general_ref to the workshop — without
            # it the game segfaults when a dwarf works the job
            # (run #12/#13/#14 deaths; 3/3 advances died without
            # the ref, 3/3 survived with it, and a bed job
            # completed). The mock records the holder the same way.
            count = params.get("count", 1)
            ids = []
            for _ in range(count):
                self.jobs.append({"id": self.next_job_id,
                                  "type": "CustomReaction",
                                  "holder_building_id":
                                      params["building_id"],
                                  "pos": [0, 0, 0]})
                ids.append(self.next_job_id)
                self.next_job_id += 1
            return {"ok": True, "action": "queue-job",
                    "job_ids": ids, "count": count}
        if name == "act_link_lever.lua":
            # The real helper creates a LinkBuildingToTrigger job
            # on the lever and returns its id; the mock records
            # that job so link_lever's id-presence verification
            # works. (job_type 148 is the LIVE id, 2026-11-30.)
            self.jobs.append({"id": self.next_job_id,
                              "type": "LinkBuildingToTrigger",
                              "job_type": 148,
                              "holder_building_id":
                                  params.get("lever_id"),
                              "pos": [0, 0, 0]})
            job_id = self.next_job_id
            self.next_job_id += 1
            return {"ok": True, "action": "link-lever",
                    "job_id": job_id,
                    "job_type": "LinkBuildingToTrigger"}
        if name == "act_labor.lua":
            # Mirrors the real helper: -1 is the by-name sentinel
            # (2026-11-27, external review Table 5 row 4); unit id
            # 0 is a real id and must be targetable. An insane
            # citizen (mood 5/6/7, LP-21) matches the snapshot's
            # sanity-ignoring rule but can never work: a sane
            # match wins, an insane-only match is refused by
            # name — never "no such citizen".
            target = None
            insane_target = None
            for c in self.citizens:
                if params["unit_id"] != -1 \
                        and c["id"] == params["unit_id"]:
                    hit = True
                elif params["unit_id"] == -1 \
                        and c["name"] == params["name"]:
                    hit = True
                else:
                    hit = False
                if not hit:
                    continue
                # Strict int, like the real Lua's enum read and
                # the Python gate: a float mood (6.0) is a
                # malformed fixture, not an insane dwarf — and
                # bool is not an int here (True == 1, not 5/6/7,
                # but the check states the rule instead of
                # relying on it).
                mood = c.get("mood", -1)
                if isinstance(mood, int) and not isinstance(mood, bool) \
                        and mood in (5, 6, 7):
                    insane_target = c
                else:
                    target = c
            if target is None and insane_target is not None:
                mood_names = {5: "Melancholy", 6: "Raving",
                              7: "Berserk"}
                return {"ok": False, "action": "labor",
                        "kind": "precondition",
                        "error": f"{insane_target['name']} is "
                        f"{mood_names[insane_target['mood']]} - "
                        f"insane dwarves cannot take labors"}
            if target is None:
                return {"ok": False, "action": "labor",
                        "kind": "precondition", "error": "no such citizen"}
            before = params["labor"] in target["labors"]
            if params["on"]:
                if params["labor"] not in target["labors"]:
                    target["labors"].append(params["labor"])
            else:
                target["labors"] = [l for l in target["labors"]
                                    if l != params["labor"]]
            return {"ok": True, "action": "labor", "id": target["id"],
                    "name": target["name"], "labor": params["labor"],
                    "before": before, "after": params["on"]}
        if name == "act_burrow.lua":
            # Mirrors the real helper's validation (duplicate
            # name, non-citizen id) at the level the action
            # layer needs; the rect itself is validated
            # Python-side before the helper runs.
            if any(b["name"] == params["name"]
                   for b in self.burrows):
                return {"ok": False, "kind": "precondition",
                        "error": "a burrow named "
                        + params["name"] + " already exists"}
            for uid in params.get("citizen_ids") or []:
                if not any(c["id"] == uid for c in self.citizens):
                    return {"ok": False, "kind": "precondition",
                            "error": "citizen_ids: unit "
                            f"{uid} is not a citizen of this fort"}
            tiles = ((params["x1"] - params["x0"] + 1)
                     * (params["y1"] - params["y0"] + 1))
            burrow_id = self.next_burrow_id
            self.next_burrow_id += 1
            burrow = {"id": burrow_id, "name": params["name"],
                      "fg_color": 11, "bg_color": 3, "tile": 43,
                      "limit_workshops":
                      1 if params.get("limit_workshops") else 0,
                      "tiles": tiles,
                      "bbox": [params["x0"], params["y0"],
                               params["z0"], params["x1"],
                               params["y1"], params["z1"]],
                      "units": list(params.get("citizen_ids")
                                    or [])}
            self.burrows.append(burrow)
            return {"ok": True, "burrow_id": burrow_id,
                    "name": params["name"],
                    "rect": [params["x0"], params["y0"],
                             params["z0"], params["x1"],
                             params["y1"], params["z1"]],
                    "tiles": tiles, "units": list(burrow["units"]),
                    "limit_workshops": burrow["limit_workshops"]}
        if name == "act_burrow_retarget.lua":
            burrow = next((b for b in self.burrows
                           if b["name"] == params["name"]), None)
            if burrow is None:
                return {"ok": False, "kind": "precondition",
                        "error": "no burrow named "
                        + params["name"]}
            cleared = burrow["tiles"]
            burrow["tiles"] = ((params["x1"] - params["x0"] + 1)
                               * (params["y1"] - params["y0"] + 1))
            burrow["bbox"] = [params["x0"], params["y0"],
                              params["z0"], params["x1"],
                              params["y1"], params["z1"]]
            return {"ok": True, "burrow_id": burrow["id"],
                    "name": params["name"],
                    "rect": list(burrow["bbox"]),
                    "tiles": burrow["tiles"],
                    "cleared": cleared}
        if name == "act_wall.lua":
            walls = getattr(self, "walls", None)
            if walls is None:
                walls = self.walls = set()
            pos = (params["x"], params["y"], params["z"])
            if params.get("mode") == "remove":
                if pos not in walls:
                    return {"ok": True, "already": True,
                            "shape": "Floor"}
                walls.discard(pos)
                return {"ok": True, "designated": True,
                        "shape": "ConstructedPillar"}
            if params.get("mode") == "check":
                return {"ok": True,
                        "shape": ("ConstructedPillar"
                                  if pos in walls else "Floor"),
                        "constructed": pos in walls}
            if pos in walls:
                return {"ok": True, "already": True,
                        "shape": "ConstructedPillar"}
            walls.add(pos)
            return {"ok": True, "building_id": 4242,
                    "shape": "Floor", "material_item": 7,
                    "material_type": "WOOD"}
        if name == "act_alert.lua":
            if params.get("mode") == "lower":
                self.civ_alert_idx = 0
                return {"ok": True, "mode": "lower",
                        "civ_alert_idx": 0, "alert": "Inactive"}
            burrow = next((b for b in self.burrows
                           if b["name"]
                           == params.get("burrow_name")), None)
            if burrow is None:
                return {"ok": False, "kind": "precondition",
                        "error": "no burrow named "
                        + str(params.get("burrow_name"))}
            aname = params.get("alert_name") or "Shelter Alert"
            alert = next((a for a in self.alerts
                          if a["name"] == aname), None)
            created = False
            if alert is None:
                alert = {"id": self.next_alert_id, "name": aname,
                         "burrows": []}
                self.next_alert_id += 1
                self.alerts.append(alert)
                created = True
            alert["burrows"] = [burrow["id"]]
            self.civ_alert_idx = self.alerts.index(alert)
            return {"ok": True, "mode": "raise",
                    "created": created, "alert_id": alert["id"],
                    "alert_name": aname,
                    "alert_idx": self.civ_alert_idx,
                    "civ_alert_idx": self.civ_alert_idx,
                    "burrow_id": burrow["id"],
                    "burrow_name": params["burrow_name"]}
        if name == "resolve_material.lua":
            token = params.get("token")
            pair = self.material_tokens.get(token)
            if pair is None:
                return {"ok": False,
                        "error": f"unknown material token: {token}"}
            return {"ok": True, "token": token,
                    "mat_type": pair[0], "mat_index": pair[1]}
        raise AssertionError(f"unexpected helper {name!r}")


class FakeClient:
    """Pretends to be DFHackClient for the action layer."""

    def __init__(self, game):
        self.game = game
        self.raise_transport = False
        self.run_lua_calls = []  # raw Lua snippets (e.g. process_dig flag)

    def run_lua(self, code, timeout=None):
        self.run_lua_calls.append(code)
        if "checkDesignationsNow" in code:
            self.game.process_dig_requested = True
        return ""

    def run_lua_json(self, code, timeout=None):
        if self.raise_transport:
            raise DFHackError("simulated transport failure")
        m = re.search(r"^PARAMS = (.*)$", code, re.MULTILINE)
        params = _parse_lua_table(m.group(1)) if m else {}
        # Match on the helper's own header line: the line right
        # after the PARAMS assignment (see _load_lua). A bare
        # substring match misroutes: act_link_lever.lua's
        # comments mention "-- act_job.lua" (its hard-won
        # lessons), so substring matching would send a link call
        # to the act_job branch, which then KeyErrors on
        # building_id. The header line is the only marker.
        lines = code.splitlines()
        header = ""
        for i, line in enumerate(lines):
            if line.startswith("PARAMS = ") \
                    and i + 1 < len(lines):
                header = lines[i + 1]
                break
        for name in ("probe_dig.lua", "act_dig.lua", "probe_smooth.lua",
                     "act_smooth.lua", "probe_plants.lua",
                     "act_plants.lua", "probe_jobs_at.lua",
                     "probe_picks.lua",
                     "probe_material.lua", "probe_site.lua",
                     "probe_bldg_mat.lua", "probe_crop.lua",
                     "act_kitchen.lua",
                     "act_order.lua", "act_build.lua", "act_labor.lua",
                     "act_furniture.lua", "act_job.lua",
                     "resolve_material.lua",
                     "act_job_suspend.lua", "act_stockpile.lua",
                     "act_link_lever.lua",
                     "act_item_forbid.lua", "act_burrow.lua",
                     "act_burrow_retarget.lua", "act_wall.lua",
                     "act_alert.lua", "ore_index.lua", "rooms.lua",
                     "assign_office.lua", "probe_nobles.lua"):
            if header.startswith(f"-- {name}"):
                return self.game.run_helper(name, params)
        raise AssertionError("no helper marker found in Lua code")

    def call(self, method, msg, output_cls=None, **kwargs):
        if method == "GetPauseState":
            return _SingleBool(self.game.paused), ""
        if method == "SetPauseState":
            self.game.paused = bool(msg.Value)
            if not self.game.paused:
                self.game.year_tick += 46
                if self.game.process_cancels:
                    # Ticks process pending cancellations: the jobs vanish.
                    self.game.jobs = [
                        j for j in self.game.jobs
                        if j["id"] not in self.game.pending_removal_ids]
                    self.game.pending_removal_ids.clear()
                # Ticks consume sterile marks and despawn plants.
                for pl in self.game.plants:
                    if pl["marked"] and tuple(pl["pos"]) \
                            in self.game.sterile_plants:
                        pl["marked"] = False
                # Ticks consume the designation of any plant that
                # has a job at its tile (remark-duplicate-gather-
                # job, 2026-12-07: live, the game consumes the mark
                # when the GatherPlants job spawns — marked goes
                # false as soon as the job exists — so a re-mark is
                # a fresh marking and spawns a second job). The
                # rule is written generally (any job at the tile);
                # only the GatherPlants case was observed live.
                # The fake spawns the job synchronously in act_plants,
                # so the consumption lands here, on the next tick;
                # the action's own wait usually short-circuits on
                # the synchronous job, so tests that need the mark
                # consumed tick the fake explicitly.
                for pl in self.game.plants:
                    if pl["marked"] and any(
                            j["pos"] == pl["des"]
                            for j in self.game.jobs):
                        pl["marked"] = False
                # A gathered plant takes ALL its jobs with it —
                # the game's own dedup of the duplicate (same
                # track: 4/4 gathers, same poll window, never
                # lingered).
                if self.game.gather_plants:
                    gathered = {tuple(p)
                                for p in self.game.gather_plants}
                    self.game.plants = [
                        pl for pl in self.game.plants
                        if tuple(pl["pos"]) not in gathered]
                    self.game.jobs = [
                        j for j in self.game.jobs
                        if tuple(j["pos"]) not in gathered]
                    self.game.gather_plants.clear()
                if self.game.despawn_plants:
                    self.game.plants = [
                        pl for pl in self.game.plants
                        if tuple(pl["pos"])
                        not in self.game.despawn_plants]
            return None, ""
        raise AssertionError(f"unexpected RPC {method!r}")


def _run_with_fake(testcase, game):
    """Patch actions._read_section to the fake; return the FakeClient."""
    client = FakeClient(game)
    patcher = mock.patch.object(
        actions, "_read_section",
        side_effect=lambda c, section, timeout=30.0: game.section(section))
    testcase.addCleanup(patcher.stop)
    patcher.start()
    # Buildings reads also drive build completion in the fake: after the
    # first post-placement poll, construction finishes (or never does).
    orig_section = game.section

    def section(name):
        if name == "buildings" and game.buildings:
            for b in game.buildings:
                # Any building with a pending construction job
                # (workshop or furniture) completes after the first
                # post-placement poll.
                if b.get("jobs") == 1:
                    game.build_polls += 1
                    if game.complete_builds and game.build_polls >= 2:
                        b["jobs"] = 0
                        b["construction_stage"] = 2
                        game.jobs = [j for j in game.jobs
                                     if j["type"] != "ConstructBuilding"]
                        # VG-30: the material is assigned during
                        # construction — a trap placed mat NONE
                        # gains its mechanism here.
                        pending = game.pending_mat.pop(b["id"], None)
                        if pending is not None:
                            b["mat_type"], b["mat_index"] = pending
        return orig_section(name)

    game.section = section
    return client


class TestDig(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_dig_set_and_clear_roundtrip(self):
        box = (90, 90, 41, 92, 92, 41)
        r = actions.act(self.client, "designate_dig", box=box, mode="dig")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.before, {"dig_total": 0})
        self.assertEqual(r.after["dig_total"], 9)
        r2 = actions.act(self.client, "designate_dig", box=box,
                         mode="clear")
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after["dig_total"], 0)
        self.assertEqual(self.game.dig, {})

    def test_dig_readback_nil_error_names_the_cause(self):
        # Live S1 decisions 755/756: both designate_dig calls died
        # with "(lua command):426: attempt to index a nil value
        # (local 'b')". The reason must name the cause (map blocks
        # the game never allocated) instead of leaking the Lua line.
        self.game.probe_dig_error = (
            "(lua command):426: attempt to index a nil value "
            "(local 'b')")
        r = actions.act(self.client, "designate_dig",
                        box=(90, 90, 41, 92, 92, 41), mode="dig")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "transport")
        self.assertIn("never allocated", r.reason)
        self.assertNotIn("(lua command)", r.reason)

    def test_dig_readback_other_error_passes_through(self):
        # The naming is only for the nil-index shape: any other
        # probe error still reads as a plain read-back failure.
        self.game.probe_dig_error = "probe exploded"
        r = actions.act(self.client, "designate_dig",
                        box=(90, 90, 41, 92, 92, 41), mode="dig")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "transport")
        self.assertEqual(r.reason, "dig read-back failed: probe exploded")

    def test_dig_set_over_unallocated_tiles_refuses_named(self):
        # A set over a box with an unallocated tile refuses with a
        # named precondition (the real act_dig reports the tile as
        # shape 'unallocated') and writes nothing — atomic.
        self.game.unallocated = {(91, 91, 41)}
        r = actions.act(self.client, "designate_dig",
                        box=(90, 90, 41, 92, 92, 41), mode="dig")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("unallocated map blocks", r.reason)
        self.assertIn("91,91", r.reason)
        self.assertEqual(self.game.dig, {})

    def test_dig_clear_over_unallocated_tiles_succeeds(self):
        # Clear has no shape precondition: unallocated tiles are
        # skipped and the allocated designations are cleared.
        box = (90, 90, 41, 92, 92, 41)
        r = actions.act(self.client, "designate_dig", box=box, mode="dig")
        self.assertTrue(r.ok, r.reason)
        self.game.unallocated = {(93, 93, 41)}
        r2 = actions.act(self.client, "designate_dig",
                         box=(90, 90, 41, 93, 93, 41), mode="clear")
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after["dig_total"], 0)
        self.assertEqual(r2.detail["skipped_unallocated"], 1)
        self.assertEqual(self.game.dig, {})

    def test_designate_dig_takes_only_box_and_mode(self):
        # GLM Tier 1 rework: the gate inputs (surface_z /
        # entrance / allow_* / enforce_gates) lived on this
        # signature in the first cut — and broke two things that
        # sniff it: the model catalog renders the real parameter
        # names (grew past its pin) and the decider's dig rewrite
        # stuffs surface_z/entrance onto the actions that accept
        # them. designate_dig takes only box + mode (+ the
        # timeout); the gates live at the HTTP route, which runs
        # digging.check_dig_box with daemon-owned inputs.
        import inspect
        params = inspect.signature(
            actions.designate_dig).parameters
        self.assertEqual([p for p in params if p != "client"],
                         ["box", "mode", "timeout"])

    def test_name_dig_act_error_malformed_bad_tiles(self):
        # Malformed-input table for the Lua-JSON consumer: bad
        # bad_tiles never crashes the naming, and the raw error
        # still reads.
        base = {"ok": False, "action": "dig",
                "error": "not all tiles are a valid shape for Default"}
        cases = [
            ({}, "no bad_tiles key"),
            ({"bad_tiles": "nope"}, "bad_tiles a string"),
            ({"bad_tiles": [["a", "b"]]}, "entry too short"),
            ({"bad_tiles": ["nope"]}, "entry a string"),
            ({"bad_tiles": [[90, 90, "FLOOR"]]},
             "bad shape, not unallocated"),
            ({"bad_tiles": [[90, 90, "unallocated"],
                            [91, 91, "unallocated"]]},
             "two unallocated tiles"),
        ]
        for extra, label in cases:
            with self.subTest(label):
                out = dict(base, **extra)
                reason = actions._name_dig_act_error(out)
                self.assertIn("not all tiles are a valid shape",
                              reason)
        two = actions._name_dig_act_error(
            dict(base, bad_tiles=[[90, 90, "unallocated"],
                                  [91, 91, "unallocated"]]))
        self.assertIn("2 tile(s)", two)
        self.assertIn("90,90", two)
        self.assertIn("91,91", two)
        # bad_tiles is capped at 10 by the helper: the true total
        # comes from unallocated_count, never the capped list.
        capped = actions._name_dig_act_error(
            dict(base, bad_tiles=[[90, 90, "unallocated"]],
                 unallocated_count=240))
        self.assertIn("240 tile(s)", capped)
        # A malformed count falls back to the listed tiles.
        malformed = actions._name_dig_act_error(
            dict(base, bad_tiles=[[90, 90, "unallocated"]],
                 unallocated_count="many"))
        self.assertIn("1 tile(s)", malformed)

    def test_dig_to_completion_reuses_existing_job(self):
        # LP-13 dedupe, 2026-11-29 (live): four duplicate
        # CarveDownwardStaircase jobs at [95,96,174] because every
        # timed-out dig re-designated the same tile. A non-suspended
        # job of the right type already at the box is waited on, not
        # re-designated: act_dig is never called and no new job
        # appears. The site check and verify are mocked (both need
        # column reads the fake cannot do); they are covered by
        # tests/test_digging.py.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "suspend": False, "worker": 5407})
        box = (95, 96, 41, 95, 96, 41)
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    return_value={"complete": True,
                                  "designations_left": 0,
                                  "terrain_ok": True,
                                  "reason": "dug"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, complete_timeout=1.0)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("5430", r.reason)
        self.assertNotIn("act_dig.lua",
                         [c[0] for c in self.game.calls])
        self.assertEqual(len(self.game.jobs), 1)
        self.assertIsNone(r.before["dig_total"])
        self.assertIsNone(r.after["dig_total"])

    def test_dig_to_completion_suspended_job_redesignates(self):
        # A suspended job is not waited on: the game will never
        # work it, so the designation must be re-laid. The fresh
        # job wait then times out (the fake never spawns dig jobs),
        # but the point is act_dig WAS called.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "suspend": True})
        box = (95, 96, 41, 95, 96, 41)
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=0.5, complete_timeout=0.5)
        self.assertFalse(r.ok)
        self.assertIn("act_dig.lua",
                      [c[0] for c in self.game.calls])

    def test_dig_to_completion_missing_suspend_reads_as_live(self):
        # A job record with no suspend key (old Lua, or the offline
        # mock) reads as not suspended: the dedupe fires.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "worker": 5407})
        box = (95, 96, 41, 95, 96, 41)
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    return_value={"complete": True,
                                  "designations_left": 0,
                                  "terrain_ok": True,
                                  "reason": "dug"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, complete_timeout=1.0)
        self.assertTrue(r.ok, r.reason)
        self.assertNotIn("act_dig.lua",
                         [c[0] for c in self.game.calls])

    def test_dig_to_completion_unclaimed_job_fails_fast(self):
        # 2026-12-02 (Udibendok): job 9880 sat unclaimed for 90k+
        # ticks while the only working miner held no pick. A posted
        # job no miner claims within the claim timeout is
        # unclaimable, not slow: fail fast with the RECOGNIZED
        # no-pick reason (and the pick census) instead of burning
        # the full completion wait. The completion timeout is long
        # on purpose (30 s) — the action must return well inside it.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "suspend": False})
        # Udibendok-shaped census: one forbidden pick on the
        # ground, one unforbidden pick on the ground, one pick held
        # by a non-citizen — and a crossbow that must not count.
        self.game.picks = [
            {"id": 1, "subtype": 7, "in_play": True, "forbid": True,
             "on_ground": True, "holder_citizen": False},
            {"id": 2, "subtype": 7, "in_play": True, "forbid": False,
             "on_ground": True, "holder_citizen": False},
            {"id": 3, "subtype": 7, "in_play": True, "forbid": False,
             "on_ground": False, "holder_citizen": False},
            {"id": 4, "subtype": 6, "in_play": True, "forbid": False,
             "on_ground": True, "holder_citizen": False},
        ]
        box = (95, 96, 41, 95, 96, 41)
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    return_value={"complete": False,
                                  "designations_left": 0,
                                  "terrain_ok": False,
                                  "reason": "still floor"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, claim_timeout=0.5,
                            complete_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertIn(digging.NO_PICK_CLAIM_REASON, r.reason)
        self.assertIn("picks in play: 3", r.reason)
        self.assertIn("on the ground: 1", r.reason)
        self.assertIn("held by a citizen: 0", r.reason)
        self.assertEqual(r.detail["picks"], {
            "in_play": 3, "on_ground": 1, "held_by_citizen": 0,
            "forbidden": 1})
        self.assertEqual(r.error_kind, "timeout")
        # Well inside the completion timeout: the completion wait
        # never ran.
        self.assertLess(r.took_ms, 10000)
        # The dedupe still holds: no re-designation.
        self.assertNotIn("act_dig.lua",
                         [c[0] for c in self.game.calls])

    def test_dig_to_completion_unclaimed_job_census_unavailable(self):
        # A failed pick census is "unknown", never zeros: the
        # fail-fast reason must not claim "picks in play: 0" when
        # the probe errored — the recognized reason is still there,
        # so the planner's block check still works.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "suspend": False})
        self.game.picks_fail = True
        box = (95, 96, 41, 95, 96, 41)
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    return_value={"complete": False,
                                  "designations_left": 0,
                                  "terrain_ok": False,
                                  "reason": "still floor"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, claim_timeout=0.5,
                            complete_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertIn(digging.NO_PICK_CLAIM_REASON, r.reason)
        self.assertIn("(pick census unavailable)", r.reason)
        self.assertNotIn("picks in play", r.reason)
        self.assertIsNone(r.detail["picks"])

    def test_dig_to_completion_unclaimed_job_pick_held(self):
        # The census-accurate reason (2026-12-02, Udibendok): a
        # citizen holds a pick but no miner claimed the job in the
        # watch — the failure must NOT say "no miner holds a pick"
        # (the live loop decision 3047 and a direct call the same
        # hour both carried the false phrase with the census
        # reading held_by_citizen: 1). The held reason is what the
        # planner's slow-claim branch keys on.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "suspend": False})
        # Live Udibendok shape after the HUNT-off fix: one pick
        # held by the miner, one unforbidden pick on the ground,
        # one forbidden pick on the ground, one crossbow that
        # must not count.
        self.game.picks = [
            {"id": 1, "subtype": 7, "in_play": True, "forbid": False,
             "on_ground": False, "holder_citizen": True},
            {"id": 2, "subtype": 7, "in_play": True, "forbid": False,
             "on_ground": True, "holder_citizen": False},
            {"id": 3, "subtype": 7, "in_play": True, "forbid": True,
             "on_ground": True, "holder_citizen": False},
            {"id": 4, "subtype": 6, "in_play": True, "forbid": False,
             "on_ground": True, "holder_citizen": False},
        ]
        box = (95, 96, 41, 95, 96, 41)
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    return_value={"complete": False,
                                  "designations_left": 0,
                                  "terrain_ok": False,
                                  "reason": "still floor"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, claim_timeout=0.5,
                            complete_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertIn(digging.PICK_HELD_UNCLAIMED_REASON, r.reason)
        self.assertNotIn(digging.NO_PICK_CLAIM_REASON, r.reason)
        self.assertIn("picks in play: 3", r.reason)
        self.assertIn("on the ground: 1", r.reason)
        self.assertIn("held by a citizen: 1", r.reason)
        self.assertEqual(r.detail["picks"], {
            "in_play": 3, "on_ground": 1, "held_by_citizen": 1,
            "forbidden": 1})
        self.assertEqual(r.error_kind, "timeout")

    def test_dig_to_completion_cancelled_job_is_not_a_slow_claim(self):
        # G3 (S1, live 2026-12-02): Fikod claimed Carve Downward
        # Staircase job 107 at (95, 95, 55) and the game cancelled
        # it ("Inappropriate dig square" — the wagon stands on the
        # tile). The job vanishes between claim polls with its
        # designation gone and the terrain unchanged: that triple
        # is a cancel, not a slow claim, so the reason carries the
        # cancel marker and NEITHER claim-watch phrase — the
        # planner blocks a cancelled site and never blocks a slow
        # claim, and the two must not be confused. Census is the
        # live decision-19 shape: 2 picks in play, 0 on the ground,
        # 1 held by a citizen, 0 forbidden (pick 6785 held by
        # Fikod, 6698 loose at the site but not on_ground-flagged).
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 107, "type": "CarveDownwardStaircase",
             "pos": [95, 95, 55], "suspend": False})
        # The real game drops a cancelled job from world.jobs.list
        # on a tick; the fake drops pending removals on unpause.
        self.game.pending_removal_ids = {107}
        self.game.picks = [
            {"id": 6785, "subtype": 7, "in_play": True,
             "forbid": False, "on_ground": False,
             "holder_citizen": True},
            {"id": 6698, "subtype": 7, "in_play": True,
             "forbid": False, "on_ground": False,
             "holder_citizen": False},
        ]
        box = (95, 95, 55, 95, 95, 55)
        # The live decision-19 verify text: designation gone,
        # terrain unchanged.
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    return_value={"complete": False,
                                  "designations_left": 0,
                                  "terrain_ok": False,
                                  "reason": "box [95, 95, 55, 95, 95, "
                                  "55] down-stair: designation gone "
                                  "but terrain unchanged — (x95, y95, "
                                  "z55) still floor, want passage"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, claim_timeout=0.5,
                            complete_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertIn(digging.DIG_CANCELLED_REASON, r.reason)
        self.assertIn("107", r.reason)
        self.assertNotIn(digging.PICK_HELD_UNCLAIMED_REASON, r.reason)
        self.assertNotIn(digging.NO_PICK_CLAIM_REASON, r.reason)
        self.assertNotIn("was not claimed by any miner", r.reason)
        self.assertIn("picks in play: 2", r.reason)
        self.assertIn("on the ground: 0", r.reason)
        self.assertIn("held by a citizen: 1", r.reason)
        self.assertEqual(r.detail["picks"], {
            "in_play": 2, "on_ground": 0, "held_by_citizen": 1,
            "forbidden": 0})
        self.assertTrue(r.detail["cancelled"])
        self.assertEqual(r.error_kind, "timeout")
        # Well inside the completion timeout: the completion wait
        # never ran.
        self.assertLess(r.took_ms, 10000)

    def test_dig_to_completion_cancelled_tile_in_multi_tile_box(self):
        # The flood drain's outlet box (2026-12-04): the edge
        # tile's Dig job is claimed then cancelled as
        # inappropriate while its siblings still hold
        # designations — the whole-box cancel check still reports
        # designations left, so the old watch timed out as "was
        # not claimed" for a job the game had cancelled. The
        # cancel triple is checked on the JOB'S OWN TILE: the
        # cancelled tile reads designation gone + terrain
        # unchanged even though the box still has a designation.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 107, "type": "Dig",
             "pos": [95, 95, 55], "suspend": False})
        self.game.jobs.append(
            {"id": 108, "type": "Dig",
             "pos": [96, 95, 55], "suspend": False})
        # The real game drops a cancelled job from world.jobs.list
        # on a tick; the fake drops pending removals on unpause.
        self.game.pending_removal_ids = {107}
        self.game.picks = [
            {"id": 6785, "subtype": 7, "in_play": True,
             "forbid": False, "on_ground": False,
             "holder_citizen": True},
            {"id": 6698, "subtype": 7, "in_play": True,
             "forbid": False, "on_ground": False,
             "holder_citizen": False},
        ]
        box = (95, 95, 55, 96, 95, 55)

        def _verify(client, vbox, mode, accept_water=False,
                      before=None):
            # dig_to_completion passes the pre-designation tile
            # shapes as a dict (the whole box, even for the job's
            # own tile check). The fake's shape probe reads
            # nothing, so the dict is empty here — the keys are
            # covered by the digging tests, not this mock.
            assert isinstance(before, dict), before
            if vbox == (95, 95, 55, 95, 95, 55):
                # The cancelled tile: designation gone, terrain
                # unchanged.
                return {"complete": False,
                        "designations_left": 0,
                        "terrain_ok": False,
                        "reason": "box [95, 95, 55, 95, 95, 55] "
                        "dig: designation gone but terrain "
                        "unchanged — (x95, y95, z55) still WALL, "
                        "want floor"}
            # The whole 2-tile box: the sibling's designation is
            # still set, so the whole-box check alone misses it.
            return {"complete": False,
                    "designations_left": 1,
                    "terrain_ok": False,
                    "reason": "box [95, 95, 55, 96, 95, 55] dig: "
                    "not complete — 1 designation(s) still set"}

        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    side_effect=_verify):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="dig",
                            job_timeout=1.0, claim_timeout=0.5,
                            complete_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertIn(digging.DIG_CANCELLED_REASON, r.reason)
        self.assertIn("107", r.reason)
        self.assertNotIn(digging.PICK_HELD_UNCLAIMED_REASON, r.reason)
        self.assertNotIn(digging.NO_PICK_CLAIM_REASON, r.reason)
        self.assertNotIn("was not claimed by any miner", r.reason)
        self.assertTrue(r.detail["cancelled"])
        self.assertEqual(r.error_kind, "timeout")
        # Well inside the completion timeout: the completion wait
        # never ran.
        self.assertLess(r.took_ms, 10000)

    def test_dig_to_completion_job_gone_designation_set_is_not_a_cancel(
            self):
        # Control on the cancel triple: the job vanished between
        # claim polls but the designation is STILL set — the game
        # did not cancel it (the job may respawn, or the read
        # raced), so this reads as unclaimed, not cancelled.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 107, "type": "CarveDownwardStaircase",
             "pos": [95, 95, 55], "suspend": False})
        self.game.pending_removal_ids = {107}
        self.game.picks = [
            {"id": 6785, "subtype": 7, "in_play": True,
             "forbid": False, "on_ground": False,
             "holder_citizen": True},
        ]
        box = (95, 95, 55, 95, 95, 55)
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    return_value={"complete": False,
                                  "designations_left": 1,
                                  "terrain_ok": False,
                                  "reason": "1 designation(s) "
                                  "still set"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, claim_timeout=0.5,
                            complete_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertNotIn(digging.DIG_CANCELLED_REASON, r.reason)
        self.assertIn(digging.PICK_HELD_UNCLAIMED_REASON, r.reason)

    def test_dig_to_completion_job_vanishes_but_dig_completes(self):
        # The job disappeared between claim polls (a fast dwarf
        # finished the 1-tile stair inside the claim window): the
        # verify read says complete, so the action succeeds instead
        # of failing fast on a job that is simply gone.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "suspend": False})
        # The real game drops a finished job from world.jobs.list
        # on a tick; the fake drops pending removals on unpause.
        self.game.pending_removal_ids = {5430}
        box = (95, 96, 41, 95, 96, 41)
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(
                    digging, "verify_dig",
                    return_value={"complete": True,
                                  "designations_left": 0,
                                  "terrain_ok": True,
                                  "reason": "dug"}):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, claim_timeout=5.0,
                            complete_timeout=1.0)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("5430", r.reason)

    def test_dig_to_completion_stair_flip_grace(self):
        # 2026-12-05 (scratch, twice): a DownStair extension on a
        # STAIR_UP tile returned ok in 1.5 s with the shape still
        # STAIR_UP — the flip to STAIR_UPDOWN landed within 10 s
        # of unpaused time. The claim watch must not declare a
        # cancel on the first job-gone poll: it keeps polling, and
        # the flip landing inside the watch completes the dig.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "suspend": False})
        # The real game drops a finished job from world.jobs.list
        # on a tick; the fake drops pending removals on unpause.
        self.game.pending_removal_ids = {5430}
        box = (95, 96, 41, 95, 96, 41)
        calls = {"n": 0}

        def _verify(client, vbox, mode, accept_water=False,
                    before=None):
            calls["n"] += 1
            # The flip lands on the second poll: the first sees
            # the tile still STAIR_UP (not complete), the second
            # sees STAIR_UPDOWN (complete).
            if calls["n"] < 2:
                return {"complete": False,
                        "designations_left": 0,
                        "terrain_ok": False,
                        "reason": "box [95, 96, 41, 95, 96, 41] "
                        "down-stair: designation gone but terrain "
                        "unchanged — (x95, y96, z41) still STAIR_UP, "
                        "want STAIR_DOWN or STAIR_UPDOWN",
                        "shapes": {"95,96,41": "STAIR_UP"}}
            return {"complete": True,
                    "designations_left": 0,
                    "terrain_ok": True,
                    "reason": "dug",
                    "shapes": {"95,96,41": "STAIR_UPDOWN"}}

        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(digging, "verify_dig",
                                  side_effect=_verify):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, claim_timeout=15.0,
                            complete_timeout=1.0)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("5430", r.reason)
        self.assertGreaterEqual(calls["n"], 2)

    def test_dig_to_completion_stair_cancel_after_grace_timeout(self):
        # The mirror of the grace: a stair tile that NEVER flips
        # (a real cancel) burns the watch and is still reported
        # cancelled — the G3 verdict moves to the timeout path
        # instead of being lost to "was not claimed".
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "CarveDownwardStaircase",
             "pos": [95, 96, 41], "suspend": False})
        self.game.pending_removal_ids = {5430}
        box = (95, 96, 41, 95, 96, 41)

        def _verify(client, vbox, mode, accept_water=False,
                    before=None):
            return {"complete": False,
                    "designations_left": 0,
                    "terrain_ok": False,
                    "reason": "box [95, 96, 41, 95, 96, 41] "
                    "down-stair: designation gone but terrain "
                    "unchanged — (x95, y96, z41) still STAIR_UP, "
                    "want STAIR_DOWN or STAIR_UPDOWN",
                    "shapes": {"95,96,41": "STAIR_UP"}}

        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(digging, "verify_dig",
                                  side_effect=_verify):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="down-stair",
                            job_timeout=1.0, claim_timeout=2.0,
                            complete_timeout=1.0)
        self.assertFalse(r.ok, r.reason)
        self.assertIn(digging.DIG_CANCELLED_REASON, r.reason)

    def test_dig_to_completion_clear_is_precondition(self):
        # H7 (2026-11-27, external review): mode='clear' has no
        # job type, and the bare DIG_JOB_TYPES index raised
        # KeyError — which act() does not catch — killing the
        # caller instead of failing the action. Clearing is
        # designate_dig's job.
        r = actions.act(self.client, "dig_to_completion",
                        box=(90, 90, 41, 91, 91, 41), mode="clear")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("clear", r.reason)

    def test_dig_multi_z_box_is_precondition(self):
        # H8 (2026-11-27, external review): the Lua helpers only
        # touch z0, so a multi-z box designated one layer while
        # the Python side verified the whole box. Boxes are one
        # layer; a multi-z box is refused before anything is
        # designated.
        r = actions.act(self.client, "designate_dig",
                        box=(90, 90, 41, 92, 92, 42), mode="dig")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.dig, {})

    def test_dig_refuses_floor_tiles_and_writes_nothing(self):
        box = (90, 90, 42, 91, 91, 42)  # z=42 is floor in the fake
        r = actions.act(self.client, "designate_dig", box=box, mode="dig")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.dig, {})

    def test_dig_bad_mode_is_precondition(self):
        r = actions.act(self.client, "designate_dig",
                        box=(90, 90, 41, 91, 91, 41), mode="explode")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_dig_box_outside_map_is_precondition(self):
        r = actions.act(self.client, "designate_dig",
                        box=(190, 90, 41, 195, 92, 41), mode="dig")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_name_dig_act_error_names_shape_bad_tiles(self):
        # The designate-dig-bad-tile flake (live 2026-12-06): a
        # FLOOR tile in a box verified WALL is a tile mined
        # between verification and designation. The reason must
        # name the tile and its shape, or the caller cannot tell
        # a raced box from a genuinely bad one.
        out = {"ok": False, "action": "dig", "kind": "precondition",
               "error": "not all tiles are a valid shape for Default",
               "bad_tiles": [[90, 90, "FLOOR"], [91, 91, "FLOOR"]]}
        reason = actions._name_dig_act_error(out)
        self.assertIn("not all tiles are a valid shape", reason)
        self.assertIn("FLOOR: 90,90, 91,91", reason)
        # Mixed shapes are named together; the unallocated
        # wording is unchanged.
        mixed = actions._name_dig_act_error(dict(
            out, bad_tiles=[[90, 90, "FLOOR"],
                            [91, 91, "unallocated"]],
            unallocated_count=1))
        self.assertIn("FLOOR: 90,90", mixed)
        self.assertIn("1 tile(s) in the box are unallocated map "
                      "blocks", mixed)
        self.assertIn("91,91", mixed)

    def test_designate_race_retry_narrows_to_valid_tiles(self):
        # A tile mined between verification and designation: the
        # first designate is refused, the retry designates the
        # tiles still valid for the mode only, and the dropped
        # tile is named with its before/current shapes.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 91, 41)  # 2x2
        before = {(x, y, 41): "WALL" for x in (90, 91)
                  for y in (90, 91)}
        current = {(x, y, 41): (("FLOOR", 0)
                                if (x, y) == (90, 90) else ("WALL", 0))
                   for x in (90, 91) for y in (90, 91)}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for Default")
        seen = []

        # The first designate already failed outside the helper
        # (that is what `orig` is); the stub only serves the
        # retry's narrowed runs, and succeeds for each.
        def fake_designate(client, b, mode="dig", timeout=30.0):
            seen.append(b)
            return actions.ActionResult(
                ok=True, action="designate_dig",
                before={"dig_total": 0},
                after={"dig_total": (b[3] - b[0] + 1)
                       * (b[4] - b[1] + 1)},
                reason="designated")

        with mock.patch.object(actions, "designate_dig",
                              side_effect=fake_designate), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=current):
            res, dropped = actions._designate_with_race_retry(
                self.client, box, "dig", 30.0, before, orig)
        self.assertTrue(res.ok)
        # The dropped tile is the (90,90) corner; the rest form
        # two row runs: (91,90) alone and (90,91)-(91,91).
        self.assertEqual(seen[0], (91, 90, 41, 91, 90, 41))
        self.assertEqual(res.detail["narrowed_to"],
                         [[91, 90, 41, 91, 90, 41],
                          [90, 91, 41, 91, 91, 41]])
        self.assertEqual(res.detail["dropped_tiles"],
                         [[90, 90, 41, "WALL", "FLOOR"]])
        self.assertEqual(dropped, [((90, 90, 41), "FLOOR")])
        self.assertEqual(res.after["dig_total"], 3)

    def test_designate_race_retry_narrows_pre_dug_tiles(self):
        # R2 (live 2026-12-06, scratch fort, job 13416): the box
        # ENTERED the call already partly dug — the (90,90) tile
        # was FLOOR at verification, so nothing "changed" during
        # the call, but the retry must still narrow to the tiles
        # valid for the mode instead of re-designating the dug one.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 91, 41)  # 2x2
        before = {(x, y, 41): ("FLOOR" if (x, y) == (90, 90)
                               else "WALL") for x in (90, 91)
                  for y in (90, 91)}
        current = {(x, y, 41): (("FLOOR", 0)
                                if (x, y) == (90, 90) else ("WALL", 0))
                   for x in (90, 91) for y in (90, 91)}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for Default")
        seen = []

        def fake_designate(client, b, mode="dig", timeout=30.0):
            seen.append(b)
            return actions.ActionResult(
                ok=True, action="designate_dig",
                before={"dig_total": 0},
                after={"dig_total": (b[3] - b[0] + 1)
                       * (b[4] - b[1] + 1)},
                reason="designated")

        with mock.patch.object(actions, "designate_dig",
                              side_effect=fake_designate), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=current):
            res, dropped = actions._designate_with_race_retry(
                self.client, box, "dig", 30.0, before, orig)
        self.assertTrue(res.ok)
        self.assertEqual(seen[0], (91, 90, 41, 91, 90, 41))
        self.assertEqual(res.detail["narrowed_to"],
                         [[91, 90, 41, 91, 90, 41],
                          [90, 91, 41, 91, 91, 41]])
        self.assertEqual(res.detail["dropped_tiles"],
                         [[90, 90, 41, "FLOOR", "FLOOR"]])
        self.assertEqual(dropped, [((90, 90, 41), "FLOOR")])
        self.assertEqual(res.after["dig_total"], 3)

    def test_designate_race_retry_all_pre_dug_returns_none(self):
        # The whole box was already dug before the call started
        # (nothing changed during it): the dig is already done.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before = {(90, 90, 41): "FLOOR", (91, 90, 41): "FLOOR"}
        current = {(90, 90, 41): ("FLOOR", 0),
                   (91, 90, 41): ("FLOOR", 0)}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for Default")
        with mock.patch.object(digging, "tile_shapes",
                              return_value=current):
            res = actions._designate_with_race_retry(
                self.client, box, "dig", 30.0, before, orig)
        self.assertIsNone(res)

    def test_designate_race_retry_down_stair_floor_reraises(self):
        # Mode-specific: a FLOOR tile IS valid for a down-stair,
        # so there is nothing to narrow and the original refusal
        # stands — the helper must not misread "already dug" from
        # a shape that is not this mode's post-dig shape (FLOOR
        # is not STAIR_DOWN / STAIR_UPDOWN).
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before = {(90, 90, 41): "FLOOR", (91, 90, 41): "FLOOR"}
        current = {(90, 90, 41): ("FLOOR", 0),
                   (91, 90, 41): ("FLOOR", 0)}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for DownStair")
        with mock.patch.object(actions, "designate_dig",
                              side_effect=AssertionError(
                                  "retry must not run")), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=current):
            with self.assertRaises(actions._Fail) as cm:
                actions._designate_with_race_retry(
                    self.client, box, "down-stair", 30.0, before, orig)
        self.assertIs(cm.exception, orig)

    def test_drop_already_dug_before_pops_post_tiles(self):
        # The shared pop, both evidence sources: from the
        # before-shapes themselves (dedupe path) and from the
        # re-read current shapes (retry path). Only tiles already
        # in the mode's post-dig shape are dropped; a WALL tile,
        # an unreadable tile (None), and every tile when the mode
        # is unknown (post None) all stay.
        before = {(90, 90, 41): "FLOOR", (91, 90, 41): "WALL",
                  (92, 90, 41): None}
        actions._drop_already_dug_before(
            before, frozenset({"FLOOR"}))
        self.assertEqual(before, {(91, 90, 41): "WALL",
                                  (92, 90, 41): None})
        before2 = {(90, 90, 41): "WALL", (91, 90, 41): "WALL"}
        actions._drop_already_dug_before(
            before2, frozenset({"FLOOR"}),
            {(90, 90, 41): "FLOOR", (91, 90, 41): "WALL"})
        self.assertEqual(before2, {(91, 90, 41): "WALL"})
        before3 = {(90, 90, 41): "FLOOR"}
        actions._drop_already_dug_before(before3, None)
        self.assertEqual(before3, {(90, 90, 41): "FLOOR"})

    def test_dig_to_completion_dedupe_drops_pre_dug_before(self):
        # Dedupe path (live 2026-12-06, job 14310): a live Dig job
        # already covers the box, so the designate retry never
        # runs — the pre-dug tile must be dropped from the
        # before-state the completion watch verifies, or the watch
        # fails the whole box on a carve this call never made.
        # verify_dig is mocked (column reads the fake cannot do);
        # what is pinned is the `before` it receives.
        from dfagent_harness import digging
        self.game.jobs.append(
            {"id": 5430, "type": "Dig", "pos": [91, 90, 41],
             "suspend": False, "worker": 5407})
        box = (90, 90, 41, 91, 90, 41)
        shapes = {(90, 90, 41): ("FLOOR", 0),
                  (91, 90, 41): ("WALL", 0)}
        seen_before = []

        def fake_verify(client, b, mode, **kw):
            seen_before.append(kw.get("before"))
            return {"complete": True, "designations_left": 0,
                    "terrain_ok": True, "reason": "dug"}

        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=shapes), \
                mock.patch.object(digging, "verify_dig",
                                  side_effect=fake_verify):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="dig",
                            job_timeout=1.0, complete_timeout=1.0)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("5430", r.reason)
        self.assertNotIn("act_dig.lua",
                         [c[0] for c in self.game.calls])
        self.assertEqual(len(seen_before), 1)
        self.assertNotIn((90, 90, 41), seen_before[0])
        self.assertIn((91, 90, 41), seen_before[0])

    def test_allowed_dig_shapes_matches_act_dig_lua(self):
        # digging.ALLOWED_DIG_SHAPES is the Python mirror of
        # act_dig.lua's `allowed` table: if the Lua changes and
        # the Python does not, the retry narrows against the
        # wrong shapes and the suite must fail, not the fort.
        from dfagent_harness import digging
        lua_path = (Path(__file__).resolve().parent.parent
                    / "src" / "dfagent_harness" / "lua"
                    / "act_dig.lua")
        text = lua_path.read_text()
        block = re.search(r"local allowed = \{(.*?)\n  \}",
                          text, re.S)
        self.assertIsNotNone(block, "allowed table not found")
        parsed = {}
        for mode, inner in re.findall(r"(\w+) = \{([^}]*)\}",
                                      block.group(1)):
            parsed[mode] = set(re.findall(r"(\w+) = true", inner))
        for py_mode, lua_mode in actions.DIG_MODES.items():
            if lua_mode == "clear":
                continue
            self.assertIn(lua_mode, parsed,
                          f"Lua has no allowed entry for {lua_mode}")
            self.assertEqual(
                digging.ALLOWED_DIG_SHAPES[py_mode], parsed[lua_mode],
                f"ALLOWED_DIG_SHAPES[{py_mode!r}] != act_dig.lua "
                f"{lua_mode}")
        self.assertEqual(
            set(parsed),
            {v for v in actions.DIG_MODES.values() if v != "clear"})

    def test_designate_race_retry_all_dug_returns_none(self):
        # Every tile changed into its post-dig shape: the dig is
        # already done, so the caller returns ok with that verdict
        # instead of designating anything.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before = {(90, 90, 41): "WALL", (91, 90, 41): "WALL"}
        current = {(90, 90, 41): ("FLOOR", 0),
                   (91, 90, 41): ("FLOOR", 0)}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for Default")
        with mock.patch.object(digging, "tile_shapes",
                              return_value=current):
            res = actions._designate_with_race_retry(
                self.client, box, "dig", 30.0, before, orig)
        self.assertIsNone(res)

    def test_designate_race_retry_genuinely_bad_box_reraises(self):
        # Every tile is still valid for the mode: nothing to
        # narrow, so the refusal is not a shape race and the
        # original refusal stands, with no retry designation
        # attempted.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before = {(90, 90, 41): "WALL", (91, 90, 41): "WALL"}
        current = {(90, 90, 41): ("WALL", 0),
                   (91, 90, 41): ("WALL", 0)}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for Default")
        with mock.patch.object(actions, "designate_dig",
                              side_effect=AssertionError(
                                  "retry must not run")), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=current):
            with self.assertRaises(actions._Fail) as cm:
                actions._designate_with_race_retry(
                    self.client, box, "dig", 30.0, before, orig)
        self.assertIs(cm.exception, orig)

    def test_designate_race_retry_all_changed_not_dug_reraises(self):
        # Every tile changed, but not into the mode's post-dig
        # shape: "already dug" would be a lie, so the original
        # refusal stands.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before = {(90, 90, 41): "WALL", (91, 90, 41): "WALL"}
        current = {(90, 90, 41): ("RAMP", 0),
                   (91, 90, 41): ("RAMP", 0)}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for Default")
        with mock.patch.object(digging, "tile_shapes",
                              return_value=current):
            with self.assertRaises(actions._Fail) as cm:
                actions._designate_with_race_retry(
                    self.client, box, "dig", 30.0, before, orig)
        self.assertIs(cm.exception, orig)

    def test_designate_race_retry_unreadable_reraises(self):
        # The re-read failed (empty shapes): a race cannot be
        # proven, so the original refusal stands (fail closed).
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before = {(90, 90, 41): "WALL", (91, 90, 41): "WALL"}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for Default")
        with mock.patch.object(digging, "tile_shapes",
                              return_value={}):
            with self.assertRaises(actions._Fail) as cm:
                actions._designate_with_race_retry(
                    self.client, box, "dig", 30.0, before, orig)
        self.assertIs(cm.exception, orig)

    def test_designate_race_retry_failed_retry_reraises(self):
        # The retry designation itself fails (another tile raced
        # in the meantime): one retry only, the original refusal
        # is what the caller sees.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before = {(90, 90, 41): "WALL", (91, 90, 41): "WALL"}
        current = {(90, 90, 41): ("FLOOR", 0),
                   (91, 90, 41): ("WALL", 0)}
        orig = actions._Fail(
            "precondition",
            "not all tiles are a valid shape for Default")
        with mock.patch.object(
                actions, "designate_dig",
                side_effect=actions._Fail("transport", "rpc down")), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=current):
            with self.assertRaises(actions._Fail) as cm:
                actions._designate_with_race_retry(
                    self.client, box, "dig", 30.0, before, orig)
        self.assertIs(cm.exception, orig)

    def test_dig_to_completion_race_retry_narrows_and_proceeds(self):
        # End-to-end race (live 2026-12-06): the first designate
        # is refused on a tile mined since verification; the
        # retry designates the unchanged tiles. The fake never
        # spawns Dig jobs, so the run ends at the job-wait timeout
        # — the point is the designation landed on the narrowed
        # box, not the refused one.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before_dict = {(90, 90, 41): ("WALL", 0),
                       (91, 90, 41): ("WALL", 0)}
        current_dict = {(90, 90, 41): ("FLOOR", 0),
                        (91, 90, 41): ("WALL", 0)}
        shape_calls = []

        def fake_shapes(client, tiles):
            shape_calls.append(list(tiles))
            return (before_dict if len(shape_calls) == 1
                    else current_dict)

        orig_des = actions.designate_dig
        calls = []

        def fake_des(client, b, mode="dig", timeout=30.0):
            calls.append(b)
            if len(calls) == 1:
                raise actions._Fail(
                    "precondition",
                    "not all tiles are a valid shape for Default")
            return orig_des(client, b, mode=mode, timeout=timeout)

        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(digging, "tile_shapes",
                                  side_effect=fake_shapes), \
                mock.patch.object(actions, "designate_dig",
                                  side_effect=fake_des):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="dig",
                            job_timeout=0.5, complete_timeout=0.5)
        self.assertFalse(r.ok)
        self.assertIn("no Dig job appeared", r.reason)
        self.assertEqual(calls, [box, (91, 90, 41, 91, 90, 41)])
        self.assertEqual(self.game.dig, {(91, 90, 41): "Default"})

    def test_dig_to_completion_already_dug_returns_ok(self):
        # The whole box was mined between verification and
        # designation: no designation is laid and the dig reports
        # ok — the terrain goal is already met.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        before_dict = {(90, 90, 41): ("WALL", 0),
                       (91, 90, 41): ("WALL", 0)}
        current_dict = {(90, 90, 41): ("FLOOR", 0),
                        (91, 90, 41): ("FLOOR", 0)}
        shape_calls = []

        def fake_shapes(client, tiles):
            shape_calls.append(list(tiles))
            return (before_dict if len(shape_calls) == 1
                    else current_dict)

        def fake_des(client, b, mode="dig", timeout=30.0):
            raise actions._Fail(
                "precondition",
                "not all tiles are a valid shape for Default")

        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(digging, "tile_shapes",
                                  side_effect=fake_shapes), \
                mock.patch.object(actions, "designate_dig",
                                  side_effect=fake_des):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="dig",
                            job_timeout=0.5, complete_timeout=0.5)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("already dug", r.reason)
        self.assertTrue(r.detail.get("already_dug"))
        self.assertEqual(self.game.dig, {})

    def test_dig_to_completion_genuinely_bad_box_still_refused(self):
        # A box whose tiles are undesignatable AND not in the
        # mode's post-dig shape (RAMP for mode dig): the retry
        # cannot narrow to anything and "already dug" would be a
        # lie, so the refusal stands, writing nothing — and the
        # reason names the RAMP tiles.
        from dfagent_harness import digging
        box = (90, 90, 41, 91, 90, 41)
        ramp = {(90, 90, 41): ("RAMP", 0),
                (91, 90, 41): ("RAMP", 0)}

        def fake_des(client, b, mode="dig", timeout=30.0):
            raise actions._Fail(
                "precondition",
                "not all tiles are a valid shape for Default — "
                "RAMP: 90,90, 91,90")

        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=ramp), \
                mock.patch.object(actions, "designate_dig",
                                  side_effect=fake_des):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="dig",
                            job_timeout=0.5, complete_timeout=0.5)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("RAMP", r.reason)
        self.assertEqual(self.game.dig, {})

    def test_dig_to_completion_already_dug_at_entry_returns_ok(self):
        # A box that was already dug before the call started
        # (z=42 is floor in the fake): no designation is laid
        # and the dig reports ok — the terrain goal is already
        # met, same as the race case.
        from dfagent_harness import digging
        box = (90, 90, 42, 91, 90, 42)  # z=42 is floor in the fake
        floor = {(90, 90, 42): ("FLOOR", 0),
                 (91, 90, 42): ("FLOOR", 0)}
        with mock.patch.object(
                digging, "check_dig_box",
                return_value={"ok": True, "reason": "ok"}), \
                mock.patch.object(digging, "tile_shapes",
                                  return_value=floor):
            r = actions.act(self.client, "dig_to_completion",
                            box=box, mode="dig",
                            job_timeout=0.5, complete_timeout=0.5)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("already dug", r.reason)
        self.assertTrue(r.detail.get("already_dug"))
        self.assertEqual(self.game.dig, {})

    def test_verification_failure_runs_mutation_exactly_once(self):
        # Sabotage the read-back: after the mutation the probe lies and
        # reports 0 designated tiles. The action must fail verification
        # and must NOT retry the mutation.
        box = (90, 90, 41, 91, 91, 41)
        orig = self.game.run_helper

        def lying(name, params):
            out = orig(name, params)
            if name == "probe_dig.lua" and self.game.dig:
                return {"ok": True, "probe": "dig", "dig_total": 0,
                        "dig_by_type": []}
            return out

        self.game.run_helper = lying
        r = actions.act(self.client, "designate_dig", box=box, mode="dig")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")
        mutates = [c for c in self.game.calls if c[0] == "act_dig.lua"]
        self.assertEqual(len(mutates), 1, "mutation must run exactly once")


class TestSmooth(unittest.TestCase):
    """designate_smooth / designate_engrave (R2-18).

    The smooth values are plain ints (0/1/2), not an enum — the
    fake mirrors the real act_smooth preconditions: smooth refuses
    an already-smooth tile, engrave requires a smoothed tile and
    refuses an already-engraved one, and a set over unallocated
    tiles refuses atomically.
    """

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_smooth_set_and_clear_roundtrip(self):
        box = (90, 90, 41, 92, 92, 41)
        r = actions.act(self.client, "designate_smooth", box=box)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.before, {"smooth_total": 0,
                                    "smooth_count": 0,
                                    "engrave_count": 0})
        self.assertEqual(r.after["smooth_total"], 9)
        self.assertEqual(r.after["smooth_count"], 9)
        self.assertEqual(r.after["engrave_count"], 0)
        r2 = actions.act(self.client, "designate_smooth", box=box,
                         mode="clear")
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after["smooth_total"], 0)
        self.assertEqual(self.game.smooth, {})

    def test_engrave_needs_smoothed_tile(self):
        # The game degrades an engrave on a rough tile to a smooth
        # (live 2026-12-04, job 94), so the action refuses the
        # rough tile outright — and writes nothing.
        box = (90, 90, 41, 90, 90, 41)
        r = actions.act(self.client, "designate_engrave", box=box)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("not smooth yet", r.reason)
        self.assertEqual(self.game.smooth, {})
        # On a smoothed tile it designates with value 2.
        self.game.smoothed = {(90, 90, 41)}
        r2 = actions.act(self.client, "designate_engrave", box=box)
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after["engrave_count"], 1)
        self.assertEqual(r2.after["smooth_count"], 0)

    def test_smooth_refuses_already_smooth_tile(self):
        self.game.smoothed = {(91, 91, 41)}
        r = actions.act(self.client, "designate_smooth",
                        box=(90, 90, 41, 92, 92, 41))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("already smooth", r.reason)
        self.assertIn("91,91", r.reason)
        self.assertEqual(self.game.smooth, {})

    def test_engrave_refuses_already_engraved_tile(self):
        self.game.smoothed = {(90, 90, 41)}
        self.game.engraved = {(90, 90, 41)}
        r = actions.act(self.client, "designate_engrave",
                        box=(90, 90, 41, 90, 90, 41))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("already engraved", r.reason)
        self.assertEqual(self.game.smooth, {})

    def test_smooth_set_over_unallocated_tiles_refuses_named(self):
        self.game.unallocated = {(91, 91, 41)}
        r = actions.act(self.client, "designate_smooth",
                        box=(90, 90, 41, 92, 92, 41))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("unallocated map blocks", r.reason)
        self.assertIn("91,91", r.reason)
        self.assertEqual(self.game.smooth, {})

    def test_smooth_clear_over_unallocated_tiles_succeeds(self):
        box = (90, 90, 41, 92, 92, 41)
        r = actions.act(self.client, "designate_smooth", box=box)
        self.assertTrue(r.ok, r.reason)
        self.game.unallocated = {(93, 93, 41)}
        r2 = actions.act(self.client, "designate_smooth",
                         box=(90, 90, 41, 93, 93, 41), mode="clear")
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after["smooth_total"], 0)
        self.assertEqual(r2.detail["skipped_unallocated"], 1)
        self.assertEqual(self.game.smooth, {})

    def test_smooth_readback_nil_error_names_the_cause(self):
        # Same shape as the dig read-back failure (live S1 755/756):
        # a nil-index in the probe names unallocated blocks.
        self.game.probe_smooth_error = (
            "(lua command):426: attempt to index a nil value "
            "(local 'b')")
        r = actions.act(self.client, "designate_smooth",
                        box=(90, 90, 41, 92, 92, 41))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "transport")
        self.assertIn("never allocated", r.reason)
        self.assertNotIn("(lua command)", r.reason)

    def test_unknown_smooth_mode_is_precondition(self):
        r = actions.act(self.client, "designate_smooth",
                        box=(90, 90, 41, 90, 90, 41), mode="engrave")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        r2 = actions.act(self.client, "designate_engrave",
                         box=(90, 90, 41, 90, 90, 41), mode="smooth")
        self.assertFalse(r2.ok)
        self.assertEqual(r2.error_kind, "precondition")

    def test_name_smooth_act_error_malformed_bad_tiles(self):
        # Malformed-input table for the Lua-JSON consumer: bad
        # bad_tiles never crashes the naming, and the raw error
        # still reads.
        base = {"ok": False, "action": "smooth",
                "error": "not all tiles are valid for smooth"}
        cases = [
            ({}, "no bad_tiles key"),
            ({"bad_tiles": "nope"}, "bad_tiles a string"),
            ({"bad_tiles": [["a", "b"]]}, "entry too short"),
            ({"bad_tiles": ["nope"]}, "entry a string"),
            ({"bad_tiles": [[90, 90, "already smooth"]]},
             "a named reason, not unallocated"),
            ({"bad_tiles": [[90, 90, "unallocated"],
                            [91, 91, "unallocated"]]},
             "two unallocated tiles"),
        ]
        for extra, label in cases:
            with self.subTest(label):
                out = dict(base, **extra)
                reason = actions._name_smooth_act_error(out)
                self.assertIn("not all tiles are valid", reason)
        two = actions._name_smooth_act_error(
            dict(base, bad_tiles=[[90, 90, "unallocated"],
                                  [91, 91, "unallocated"]]))
        self.assertIn("2 tile(s)", two)
        self.assertIn("90,90", two)
        self.assertIn("91,91", two)
        capped = actions._name_smooth_act_error(
            dict(base, bad_tiles=[[90, 90, "unallocated"]],
                 unallocated_count=240))
        self.assertIn("240 tile(s)", capped)
        malformed = actions._name_smooth_act_error(
            dict(base, bad_tiles=[[90, 90, "unallocated"]],
                 unallocated_count="many"))
        self.assertIn("1 tile(s)", malformed)
        named = actions._name_smooth_act_error(
            dict(base, bad_tiles=[[90, 90, "already smooth"],
                                  [91, 91, "already smooth"]]))
        self.assertIn("already smooth: 90,90, 91,91", named)


class TestPlants(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_chop_marks_and_unmarks(self):
        box = (98, 100, 32, 104, 106, 32)
        r = actions.act(self.client, "designate_chop", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after, {"total": 1, "marked": 1})
        self.assertTrue(any(j["type"] == "FellTree" for j in self.game.jobs))
        r2 = actions.act(self.client, "designate_chop", box=box, mark=False)
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after, {"total": 1, "marked": 0})
        # FellTree jobs are reported, not waited on (the game never
        # removes them): the fake job stays listed.
        self.assertFalse(r2.detail["waited_for_job_removal"])
        self.assertEqual(len(r2.detail["remaining_jobs"]), 1)
        self.assertEqual(r2.detail["remaining_jobs"][0]["type"], "FellTree")

    def test_gather_marks_shrub(self):
        box = (95, 96, 42, 99, 100, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after, {"total": 1, "marked": 1})

    def test_gather_no_shrubs_records_picked_out_and_fail_fasts(self):
        # Decision 777: the model re-designated a picked-out
        # gather area. The first attempt fails "no shrubs" and
        # records the box; the repeat fails fast without touching
        # the game — proved by the transport failure NOT firing
        # when the client is made to raise on every call.
        from dfagent_harness.blocked_sites import PickedOutAreas
        picked = PickedOutAreas()
        box = (50, 50, 42, 55, 55, 42)
        first = actions.act(self.client, "designate_gather",
                            box=box, picked_out=picked)
        self.assertFalse(first.ok, first.reason)
        self.assertTrue(first.reason.startswith("no shrubs in area"),
                        first.reason)
        self.assertEqual(len(picked), 1)
        self.client.raise_transport = True
        second = actions.act(self.client, "designate_gather",
                             box=box, picked_out=picked)
        self.assertFalse(second.ok, second.reason)
        self.assertIn("picked out", second.reason)
        self.assertEqual(second.error_kind, "precondition")
        self.assertTrue(second.detail.get("picked_out"))
        self.client.raise_transport = False
        # A sub-box of the picked-out area fail-fasts too.
        third = actions.act(self.client, "designate_gather",
                            box=(51, 51, 42, 54, 54, 42),
                            picked_out=picked)
        self.assertFalse(third.ok, third.reason)
        self.assertIn("picked out", third.reason)

    def test_gather_reason_summarizes_jobs_and_keeps_evidence(self):
        # M2 (error surfacing): the reason carries the spawn
        # count, not the job dicts; the full list stays in
        # detail["job_evidence"], which the planner persists to
        # the journal's detail column (served by /v1/journal).
        box = (95, 96, 42, 99, 100, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("1 GatherPlants job(s) spawned", r.reason)
        self.assertNotIn("{'id'", r.reason)
        self.assertNotIn("pos", r.reason)
        evidence = r.detail["job_evidence"]
        self.assertEqual(list(evidence.keys()), ["jobs"])
        self.assertEqual(len(evidence["jobs"]), 1)
        self.assertEqual(evidence["jobs"][0]["type"],
                         "GatherPlants")

    def test_chop_no_trees_is_precondition(self):
        r = actions.act(self.client, "designate_chop",
                        box=(50, 50, 42, 55, 55, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_chop_ignores_sapling(self):
        # The fake fort has a sapling at (100,100,32): it is neither a
        # tree nor a shrub, so chop and gather both refuse the box.
        box = (98, 98, 32, 102, 102, 32)
        r = actions.act(self.client, "designate_chop", box=box)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        r2 = actions.act(self.client, "designate_gather", box=box)
        self.assertFalse(r2.ok)
        self.assertEqual(r2.error_kind, "precondition")

    def test_mark_requests_process_dig(self):
        # Marking must flag the designation for the game's processing,
        # or the game may never spawn the job (verified live).
        box = (98, 100, 32, 104, 106, 32)
        r = actions.act(self.client, "designate_chop", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(self.game.process_dig_requested)

    def test_chop_job_timeout_restores_pause(self):
        self.game.spawn_jobs = False
        self.assertTrue(self.game.paused)
        r = actions.act(self.client, "designate_chop",
                        box=(98, 100, 32, 104, 106, 32), job_timeout=1.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "timeout")
        self.assertTrue(self.game.paused, "game must be re-paused")

    def test_chop_unmark_reports_stale_job_without_waiting(self):
        # FellTree jobs are never removed by the game, so the unmark
        # does not burn the wait bound on them: it reports the stale
        # job immediately and never unpauses.
        box = (98, 100, 32, 104, 106, 32)
        r = actions.act(self.client, "designate_chop", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(any(j["type"] == "FellTree" for j in self.game.jobs))
        r2 = actions.act(self.client, "designate_chop", box=box, mark=False,
                         job_timeout=5.0)
        self.assertTrue(r2.ok, r2.reason)
        self.assertFalse(r2.detail["waited_for_job_removal"],
                         "chop unmark must not wait on FellTree jobs")
        self.assertEqual(len(r2.detail["remaining_jobs"]), 1)
        self.assertEqual(r2.detail["remaining_jobs"][0]["type"], "FellTree")
        self.assertTrue(self.game.paused, "game must stay paused")

    def test_gather_unmark_waits_for_job_removal_on_ticks(self):
        # GatherPlants jobs do leave the list on ticks: the unmark
        # waits them out and re-pauses after.
        box = (95, 96, 42, 99, 100, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(any(j["type"] == "GatherPlants"
                            for j in self.game.jobs))
        r2 = actions.act(self.client, "designate_gather", box=box,
                         mark=False, job_timeout=5.0)
        self.assertTrue(r2.ok, r2.reason)
        self.assertTrue(r2.detail["waited_for_job_removal"],
                        "gather unmark should have waited for the job")
        self.assertEqual(r2.detail["remaining_jobs"], [])
        self.assertFalse(any(j["type"] == "GatherPlants"
                             for j in self.game.jobs))
        self.assertTrue(self.game.paused, "game must be re-paused")

    def test_gather_all_dead_shrubs_refuses_before_marking(self):
        # Sterile-shrub gather, 2026-12-05: a dead shrub can be
        # designated but the game never creates a GatherPlants job
        # for it (live: shrub 98,109,65 burned two 60s timeouts).
        # An all-dead box refuses as a precondition BEFORE marking:
        # nothing is written, no timeout burns, and the reason names
        # the species so the model gathers live shrubs instead.
        box = (88, 88, 42, 92, 92, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertFalse(r.ok, r.reason)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("dead", r.reason)
        self.assertIn("STRING_BEAN", r.reason)
        self.assertIn("never yield a GatherPlants job", r.reason)
        dead = [q for q in self.game.plants
                if q.get("dead") is True]
        self.assertEqual(len(dead), 1)
        self.assertFalse(dead[0]["marked"],
                         "refusal must not mark the dead shrub")
        self.assertEqual(self.game.jobs, [])

    def test_gather_mixed_dead_and_live_spawns_for_live(self):
        # One live shrub in the box is enough: the action proceeds
        # and the job spawns for the live one; the dead one is
        # marked alongside it (the game accepts the designation)
        # but yields no job of its own.
        box = (88, 88, 42, 100, 100, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        jobs = [j for j in self.game.jobs
                if j["type"] == "GatherPlants"]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["pos"], [97, 98, 42])
        self.assertIn("1 GatherPlants job(s) spawned", r.reason)

    def test_gather_timeout_names_dead_shrubs(self):
        # A mixed box whose live shrub also yields nothing (the
        # game spawns nothing here) still times out — but the
        # reason must say how much of the box was dead on arrival,
        # so the model does not re-mark it whole.
        self.game.spawn_jobs = False
        box = (88, 88, 42, 100, 100, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=1.0)
        self.assertFalse(r.ok, r.reason)
        self.assertEqual(r.error_kind, "timeout")
        self.assertIn("1 of them are dead", r.reason)
        self.assertIn("STRING_BEAN", r.reason)

    def test_gather_old_probe_without_dead_reads_as_live(self):
        # Fail open: a probe with no `dead` flag (old helper) must
        # never refuse a gather — the action proceeds to the wait
        # instead of precondition-failing on missing data.
        self.game.plants_omit_dead = True
        self.game.spawn_jobs = False
        box = (88, 88, 42, 92, 92, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=1.0)
        self.assertFalse(r.ok, r.reason)
        self.assertEqual(r.error_kind, "timeout",
                         "missing dead flag must not precondition-fail")

    def test_gather_unmark_reports_unremoved_jobs_and_repauses(self):
        # The game never processes the cancellation: the unmark still
        # succeeds (the designation is verified clear) but reports the
        # remaining job in detail — and re-pauses.
        self.game.process_cancels = False
        box = (95, 96, 42, 99, 100, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        r2 = actions.act(self.client, "designate_gather", box=box,
                         mark=False, job_timeout=1.0)
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(len(r2.detail["remaining_jobs"]), 1)
        self.assertEqual(r2.detail["remaining_jobs"][0]["type"],
                         "GatherPlants")
        self.assertTrue(self.game.paused, "game must be re-paused")

    def test_remark_jobbed_shrub_duplicates_then_gather_dedups(self):
        # remark-duplicate-gather-job (2026-12-07), NEGATIVE: no
        # harness dedup. Live scratch fort region2-00125-04-01:
        # re-marking a jobbed shrub spawns a DUPLICATE
        # GatherPlants job (jobs 92+93 at (44,94,179), 95+96 at
        # (52,26,179), 99+100 at (64,31,179)) because the game
        # consumes the designation when the job spawns, so the
        # re-mark is a fresh marking. The game dedups itself:
        # when the plant is gathered, the duplicate leaves the
        # list in the same poll window as the first job (4/4
        # gathers; it never lingers), and with one herbalist it
        # is never claimed at all. The harness adds no skip: the
        # duplicate is the game's own lifecycle — it also serves
        # as a retry when the first job fails its skill check
        # (run 2: the dwarf transferred to the duplicate after
        # the first vanished). Do not "fix" this by skipping
        # jobbed shrubs.
        box = (97, 98, 42, 97, 98, 42)
        r1 = actions.act(self.client, "designate_gather", box=box,
                         job_timeout=5.0)
        self.assertTrue(r1.ok, r1.reason)
        shrub = [p for p in self.game.plants
                 if p["pos"] == [97, 98, 42]][0]
        jobs = [j for j in self.game.jobs
                if j["type"] == "GatherPlants"]
        self.assertEqual(len(jobs), 1)
        # The fake spawns the job synchronously, so the mark is
        # still set right after the action (live, the wait's
        # bursts tick it away before the action returns); tick
        # once and the designation is consumed, exactly like live.
        actions.set_paused(self.client, False)
        actions.set_paused(self.client, True)
        self.assertFalse(shrub["marked"],
                         "mark must be consumed once the job exists")
        # Re-mark the jobbed shrub: the harness does NOT skip it
        # — a second GatherPlants job spawns, the duplicate.
        r2 = actions.act(self.client, "designate_gather", box=box,
                         job_timeout=5.0)
        self.assertTrue(r2.ok, r2.reason)
        jobs = [j for j in self.game.jobs
                if j["type"] == "GatherPlants"]
        self.assertEqual(len(jobs), 2,
                         "re-mark must spawn the duplicate (no skip)")
        # The plant is gathered: the game takes BOTH jobs with it.
        self.game.gather_plants.add((97, 98, 42))
        actions.set_paused(self.client, False)
        actions.set_paused(self.client, True)
        self.assertFalse(any(p["pos"] == [97, 98, 42]
                             for p in self.game.plants),
                         "gathered plant must be gone")
        self.assertEqual(
            [j for j in self.game.jobs
             if j["type"] == "GatherPlants"], [],
            "the duplicate must leave with the gather — the "
            "game's own dedup, not a harness skip")

    def test_gather_unmark_after_mark_consumed_removes_job(self):
        # Live unmark check, remark-duplicate-gather-job
        # (2026-12-07): unmarking a shrub whose mark was already
        # consumed at spawn (changed=0) still removes its
        # GatherPlants job — job 97 left ~680 ticks after such an
        # unmark. The unmark action waits for the job to leave
        # and reports none remaining.
        box = (97, 98, 42, 97, 98, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        # Tick once so the designation is consumed (see the
        # duplicate test above), then unmark: changed=0, but the
        # job must still leave on ticks.
        actions.set_paused(self.client, False)
        actions.set_paused(self.client, True)
        shrub = [p for p in self.game.plants
                 if p["pos"] == [97, 98, 42]][0]
        self.assertFalse(shrub["marked"])
        r2 = actions.act(self.client, "designate_gather", box=box,
                         mark=False, job_timeout=5.0)
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.detail["remaining_jobs"], [],
                         "job must leave after an unmark even when "
                         "the mark was already consumed")
        self.assertFalse(any(j["type"] == "GatherPlants"
                             for j in self.game.jobs))
        self.assertTrue(self.game.paused, "game must be re-paused")

    def test_mark_consumed_without_job_is_failure(self):
        # The mislabel, live-grounded: dead STRING_BEAN (41,44,65)
        # had its mark consumed at ~59s with no job and was reported
        # ok=True "already gathered/felled" (sterile-shrub-gather,
        # exp2.log). A mark consumed with no job is NOT a success:
        # the plant is still standing, ungathered.
        self.game.sterile_plants = {(97, 98, 42)}
        box = (97, 98, 42, 97, 98, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertFalse(r.ok, r.reason)
        self.assertEqual(r.error_kind, "mark_consumed", r.reason)
        self.assertNotIn("already gathered/felled", r.reason)
        self.assertIn("without a GatherPlants job", r.reason)
        self.assertIn("still standing but unmarked", r.reason)
        self.assertIn("nothing was gathered/felled", r.reason)
        ev = r.detail["job_evidence"]
        self.assertTrue(ev.get("mark_consumed"))
        self.assertEqual(ev.get("unmarked_count"), 1)
        # Ground truth: the shrub is still there, unmarked.
        probe = actions._run_helper(
            self.client, "probe_plants.lua",
            {"x0": 97, "y0": 98, "z0": 42, "x1": 97, "y1": 98,
             "z1": 42, "kind": "shrub"})
        self.assertEqual(probe["total"], 1)
        self.assertFalse(probe["plants"][0]["marked"])

    def test_mark_consumed_with_rot_reports_both(self):
        # Mark consumed AND a dead shrub rotted in the same wait:
        # the failure names both, and neither counts as a harvest.
        self.game.sterile_plants = {(97, 98, 42)}
        self.game.despawn_plants = {(90, 90, 42)}
        box = (90, 90, 42, 97, 98, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertFalse(r.ok, r.reason)
        self.assertEqual(r.error_kind, "mark_consumed", r.reason)
        self.assertNotIn("already gathered/felled", r.reason)
        self.assertNotIn("harvested", r.reason)
        self.assertIn("still standing but unmarked", r.reason)
        self.assertIn("dead shrub(s) rotted away", r.reason)
        ev = r.detail["job_evidence"]
        self.assertEqual(ev.get("unmarked_count"), 1)
        self.assertEqual(ev.get("rotted_count"), 1)

    def test_mark_consumed_settles_when_only_dead_marks_remain(self):
        # The wait must not burn the whole timeout on dead shrubs
        # whose marks will never clear: once the live plant's mark
        # is consumed and only dead shrubs remain marked, the outcome
        # is settled — dead shrubs can never yield a job.
        self.game.sterile_plants = {(97, 98, 42)}
        box = (90, 90, 42, 97, 98, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=30.0)
        self.assertFalse(r.ok, r.reason)
        self.assertEqual(r.error_kind, "mark_consumed", r.reason)
        self.assertLess(r.took_ms, 15000,
                        "must not burn the 30s bound on dead marks")
        self.assertIn("still standing but unmarked", r.reason)
        self.assertIn("dead shrub(s) still marked", r.reason)
        ev = r.detail["job_evidence"]
        self.assertEqual(ev.get("unmarked_count"), 1)
        self.assertEqual(ev.get("dead_still_marked"), 1)

    def test_dead_rot_alone_keeps_waiting_for_live_mark(self):
        # A dead shrub rotting mid-wait must NOT read as "plants
        # harvested" while live shrubs are still marked and may yet
        # job: the wait continues, and the outcome is the honest
        # timeout when no job appears.
        self.game.spawn_jobs = False
        self.game.despawn_plants = {(90, 90, 42)}
        box = (90, 90, 42, 99, 106, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=3.0)
        self.assertFalse(r.ok, r.reason)
        self.assertEqual(r.error_kind, "timeout", r.reason)
        self.assertNotIn("harvested", r.reason)
        self.assertNotIn("mark_consumed", r.reason)

    def test_live_plant_vanishing_still_counts_as_harvested(self):
        # The genuine already-gathered case must stay a success: a
        # LIVE plant that vanishes during the wait was gathered, even
        # though the poll never saw its job.
        self.game.spawn_jobs = False
        self.game.despawn_plants = {(97, 98, 42)}
        box = (97, 98, 42, 97, 98, 42)
        r = actions.act(self.client, "designate_gather", box=box,
                        job_timeout=5.0)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("plants harvested", r.reason)
        self.assertTrue(r.detail["job_evidence"].get("harvested"))


class TestSummarizeSeen(unittest.TestCase):
    """M2 (error surfacing): the mark-path reason summarizes the
    spawn evidence as a count; the full payload stays in
    detail["job_evidence"]."""

    def test_jobs_shape_counts(self):
        # Grounding (live, decision 640): 232 GatherPlants job
        # dicts, 7,978 chars as one result string. The fixture
        # mirrors the live probe_jobs_at.lua job shape
        # (id/type/pos/suspend/worker).
        jobs = [{"id": 1000 + i, "type": "GatherPlants",
                 "pos": [70 + (i % 56), 70 + (i // 56), 55],
                 "suspend": False, "worker": None}
                for i in range(232)]
        self.assertEqual(
            actions._summarize_seen({"jobs": jobs}, "GatherPlants"),
            "232 GatherPlants job(s) spawned")
        self.assertEqual(
            actions._summarize_seen(
                {"jobs": jobs[:1]}, "FellTree"),
            "1 FellTree job(s) spawned")

    def test_harvested_shape(self):
        self.assertEqual(
            actions._summarize_seen(
                {"harvested": True, "total_now": 210},
                "GatherPlants"),
            "plants harvested (total now 210)")

    def test_unmarked_plants_shape_never_claims_success(self):
        # The mark-consumed shape must never render as "already
        # gathered/felled": a plant that lost its mark while still
        # standing was NOT gathered. It is a failure now, and if the
        # shape ever reaches the summarizer it gets the generic clause.
        plants = [{"pos": [70, 70, 55], "marked": False}
                  for _ in range(3)]
        self.assertEqual(
            actions._summarize_seen(
                {"unmarked_plants": plants}, "GatherPlants"),
            "game saw the designation")

    def test_malformed_seen_never_dumps_payload(self):
        # Untrusted/malformed shapes get a generic clause, never
        # the payload itself.
        for bad in (None, "jobs", 42, {}, {"jobs": "not-a-list"},
                    {"harvested": True},
                    {"unmarked_plants": "not-a-list"}):
            summary = actions._summarize_seen(bad, "GatherPlants")
            self.assertNotIn("not-a-list", summary)
            self.assertLess(len(summary), 100)
        # bool is an int subclass: a True total_now is not a
        # count and must not render as "total now True".
        self.assertEqual(
            actions._summarize_seen(
                {"harvested": True, "total_now": True},
                "GatherPlants"),
            "plants harvested")


class TestOrders(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_create_then_remove(self):
        r = actions.act(self.client, "manager_order_create",
                        job_type="MakeBarrel", amount=5)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["order_id"], 0)
        self.assertEqual(r.after["manager_order_count"], 1)
        r2 = actions.act(self.client, "manager_order_remove", order_id=0)
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after["manager_order_count"], 0)

    def test_remove_missing_is_precondition(self):
        r = actions.act(self.client, "manager_order_remove", order_id=99)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")


class TestManagerOrderSmelt(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_smelt_order_with_ore_token_resolves_index(self):
        r = actions.act(self.client, "manager_order_create",
                        job_type="SmeltOre", amount=1,
                        ore_token="NATIVE_GOLD")
        self.assertTrue(r.ok, r.reason)
        # The fake's inorganics table is [LIMONITE, GARNIERITE,
        # NATIVE_GOLD] — the index is 0-based, like the live
        # world's (gold is 189 there; the value here is the fake
        # table's, the shape is what is tested).
        self.assertEqual(r.detail["mat_type"], 0)
        self.assertEqual(r.detail["mat_index"], 2)
        self.assertEqual(self.game.orders[0]["mat_index"], 2)
        self.assertEqual(self.game.orders[0]["mat_type"], 0)
        self.assertEqual(r.detail["ore_token"], "NATIVE_GOLD")

    def test_smelt_order_with_explicit_index(self):
        r = actions.act(self.client, "manager_order_create",
                        job_type="SmeltOre", amount=2,
                        mat_type=0, mat_index=189)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["mat_index"], 189)
        self.assertEqual(self.game.orders[0]["mat_index"], 189)

    def test_bare_smelt_order_is_refused(self):
        # A bare SmeltOre order dispatches as "Smelt unknown
        # material Ore" and produces no bar (live 2026-12-04) —
        # the action refuses it instead of creating it.
        r = actions.act(self.client, "manager_order_create",
                        job_type="SmeltOre", amount=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("unknown material", r.reason)
        self.assertEqual(self.game.orders, [])

    def test_smelt_order_unknown_token_is_refused(self):
        r = actions.act(self.client, "manager_order_create",
                        job_type="SmeltOre", amount=1,
                        ore_token="UNOBTANIUM")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("UNOBTANIUM", r.reason)
        self.assertEqual(self.game.orders, [])

    def test_plain_order_without_material_is_unaffected(self):
        r = actions.act(self.client, "manager_order_create",
                        job_type="MakeBarrel", amount=5)
        self.assertTrue(r.ok, r.reason)
        self.assertNotIn("mat_index", r.detail)

    def test_weapon_order_with_named_subtype_carries_it(self):
        r = actions.act(self.client, "manager_order_create",
                        job_type="MakeWeapon", amount=1,
                        mat_type=0, mat_index=1,
                        item_type="WEAPON", item_subtype=3)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["item_type"], "WEAPON")
        self.assertEqual(r.detail["item_subtype"], 3)
        self.assertEqual(r.detail["mat_index"], 1)
        self.assertEqual(self.game.orders[0]["item_type"], "WEAPON")
        self.assertEqual(self.game.orders[0]["item_subtype"], 3)
        self.assertEqual(self.game.orders[0]["mat_index"], 1)

    def test_coffin_order_is_refused(self):
        # A ConstructCoffin manager order completes vacuously
        # ("unknown material Coffin", no item), bare and
        # material-named alike (live 2026-12-12) — refused;
        # make_coffin/make_casket queue_job is the route.
        for kw in ({}, {"mat_type": 420, "mat_index": 197}):
            r = actions.act(self.client, "manager_order_create",
                            job_type="ConstructCoffin", amount=1,
                            **kw)
            self.assertFalse(r.ok)
            self.assertEqual(r.error_kind, "precondition")
            self.assertIn("vacuously", r.reason)
        self.assertEqual(self.game.orders, [])

    def test_bare_weapon_order_is_refused(self):
        # A bare MakeWeapon order names no weapon (item_subtype
        # -1), so the game cannot dispatch a specific weapon job
        # for it — refused like the bare SmeltOre order (live
        # 2026-12-04: two bare MakeWeapon orders were each
        # followed by a DF abort with the order pending).
        r = actions.act(self.client, "manager_order_create",
                        job_type="MakeWeapon", amount=1,
                        mat_type=0, mat_index=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("weapon", r.reason)
        self.assertEqual(self.game.orders, [])


class TestEnsureManagerOffice(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        self.game.nobles = {"MANAGE_PRODUCTION": {
            "1": {"id": 6, "position_id": 10, "histfig_id": 100,
                  "unit_id": 1, "name": "Udil Testdwarf"}}}
        self.game.buildings += [
            {"id": 7, "type": "Workshop", "subtype": "Carpenters",
             "x1": 90, "y1": 90, "x2": 92, "y2": 92, "z": 42,
             "center": [91, 91, 42], "construction_stage": 3,
             "jobs": 0, "contained_items": 0}]

    def _chair(self, bid, is_room=False, owner_id=-1):
        self.game.buildings.append(
            {"id": bid, "type": "Chair", "type_id": 0,
             "x1": 95, "y1": 95, "x2": 95, "y2": 95, "z": 42,
             "center": [95, 95, 42], "construction_stage": 3,
             "jobs": 0, "contained_items": 0,
             "is_room": is_room, "owner_id": owner_id})

    def test_already_has_office(self):
        self._chair(10, is_room=True, owner_id=1)
        r = actions.act(self.client, "ensure_manager_office")
        self.assertTrue(r.ok, r.reason)
        self.assertIn("already has", r.reason)
        self.assertEqual(r.after["building_id"], 10)
        self.assertEqual(len(self.game.buildings), 3)

    def test_assigns_unassigned_chair(self):
        self._chair(10)
        r = actions.act(self.client, "ensure_manager_office")
        self.assertTrue(r.ok, r.reason)
        chair = next(b for b in self.game.buildings if b["id"] == 10)
        self.assertTrue(chair["is_room"])
        self.assertEqual(chair["owner_id"], 1)
        self.assertIn("Meager Office", r.reason)

    def test_makes_chair_when_none(self):
        self.game.material["CHAIR"] = {"total": 1, "accessible": 1,
                                       "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "ensure_manager_office",
                        build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        chairs = [b for b in self.game.buildings
                  if b.get("type") == "Chair"]
        self.assertEqual(len(chairs), 1)
        self.assertTrue(chairs[0]["is_room"])
        self.assertEqual(chairs[0]["owner_id"], 1)

    def test_no_manager_fails(self):
        self.game.nobles = {}
        r = actions.act(self.client, "ensure_manager_office")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("no manager appointed", r.reason)

    def test_below_20_citizens_needs_no_office(self):
        # Live 2026-12-14 scratch, 7 citizens: the PrepareMeal
        # order validated with no office while ensure queued a
        # chair, waited 600 ticks and failed. Below pop 20 the
        # office is not required; ok without touching chairs.
        self.game.nobles_citizens = 7
        r = actions.act(self.client, "ensure_manager_office")
        self.assertTrue(r.ok, r.reason)
        self.assertIn("needs no office yet", r.reason)
        self.assertEqual(r.detail["citizens"], 7)
        self.assertFalse(r.detail["office_required"])
        chairs = [b for b in self.game.buildings
                  if b.get("type") == "Chair"]
        self.assertEqual(chairs, [])

    def test_at_20_citizens_office_still_ensured(self):
        self.game.nobles_citizens = 20
        self._chair(10)
        r = actions.act(self.client, "ensure_manager_office")
        self.assertTrue(r.ok, r.reason)
        self.assertIn("Meager Office", r.reason)

    def test_malformed_citizens_falls_through_to_ensure(self):
        for bad in ("7", True, 7.5, -1):
            self.game.nobles_citizens = bad
            self._chair(10 + len(str(bad)))
            r = actions.act(self.client, "ensure_manager_office")
            self.assertTrue(r.ok, (bad, r.reason))
            self.assertIn("Meager Office", r.reason)

    def test_no_chair_no_carpenter_fails(self):
        self.game.buildings = [b for b in self.game.buildings
                               if b.get("subtype") != "Carpenters"]
        r = actions.act(self.client, "ensure_manager_office")
        self.assertFalse(r.ok)
        self.assertIn("Carpenter", r.reason)


class TestNoblesNormalization(unittest.TestCase):
    """probe_nobles returns each responsibility as a dict keyed by
    assignment id ({"1": {...}}), not a list — nobles() normalizes
    each to a list sorted by assignment id (live 2026-12-04:
    ensure_manager_office iterated the raw dict, read its keys,
    and failed "no manager appointed" with Olon appointed)."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_dict_shape_becomes_sorted_list(self):
        self.game.nobles = {"MANAGE_PRODUCTION": {
            "2": {"unit_id": 2, "name": "Second"},
            "1": {"unit_id": 1, "name": "First"}}}
        out = actions.nobles(self.client)
        self.assertTrue(out["ok"])
        self.assertEqual(
            [a["unit_id"]
             for a in out["nobles"]["MANAGE_PRODUCTION"]], [1, 2])

    def test_list_shape_passes_through(self):
        self.game.nobles = {"MANAGE_PRODUCTION": [
            {"unit_id": 1, "name": "First"}]}
        out = actions.nobles(self.client)
        self.assertEqual(
            [a["unit_id"]
             for a in out["nobles"]["MANAGE_PRODUCTION"]], [1])


class TestBuild(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_build_completes(self):
        r = actions.act(self.client, "build_workshop", kind="carpenter",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)
        self.assertTrue(self.game.paused)

    def test_build_blocked_site_records_then_substitutes(self):
        # S2 decisions 768/771/775: the model retried blocked
        # sites instead of using the named alternative. The first
        # attempt fails and records the site; the repeat is
        # rebuilt at the verified alternative from the placement
        # cache — the build lands there, it does not fail again.
        from dfagent_harness.blocked_sites import BlockedSites
        self.game.blocked_tiles = {(85, 85, 42)}
        blocked = BlockedSites()
        placement = {
            "workshop": [{"pos": [90, 90, 42], "width": 3,
                          "height": 3, "reachable": True,
                          "why": "nearest the fort"}],
            "from": [95, 95, 42],
        }
        kwargs = dict(kind="carpenter", pos=(85, 85, 42),
                      build_timeout=30.0, placement=placement,
                      from_pos=(95, 95, 42), blocked=blocked)
        first = actions.act(self.client, "build_workshop", **kwargs)
        self.assertFalse(first.ok, first.reason)
        self.assertTrue(first.reason.startswith("site not free:"),
                        first.reason)
        self.assertIn("Verified alternative site: (90,90,42)",
                      first.reason)
        self.assertEqual(len(blocked), 1)
        second = actions.act(self.client, "build_workshop", **kwargs)
        self.assertTrue(second.ok, second.reason)
        self.assertEqual(second.detail["substituted_from"],
                         [85, 85, 42])
        self.assertEqual(second.detail["substituted_to"],
                         [90, 90, 42])
        self.assertTrue(second.reason.startswith(
            "Requested site (85,85,42) was blocked"), second.reason)
        self.assertIn("verified alternative (90,90,42)",
                      second.reason)
        # The workshop stands at the alternative, not the blocked
        # site: the fake's building centre is pos + (1, 1).
        self.assertEqual(second.after["building"]["center"],
                         [91, 91, 42])
        # The blocked site stays recorded (it is still blocked);
        # only the executed site is ever cleared.
        self.assertEqual(len(blocked), 1)

    def test_build_blocked_site_without_alternative_fails_again(self):
        # No verified alternative on hand (empty cache, no
        # from-point): the repeat fails the same way instead of
        # substituting an unverified site — and does not crash.
        from dfagent_harness.blocked_sites import BlockedSites
        self.game.blocked_tiles = {(85, 85, 42)}
        blocked = BlockedSites()
        kwargs = dict(kind="carpenter", pos=(85, 85, 42),
                      placement={}, from_pos=None, blocked=blocked)
        first = actions.act(self.client, "build_workshop", **kwargs)
        self.assertFalse(first.ok, first.reason)
        second = actions.act(self.client, "build_workshop", **kwargs)
        self.assertFalse(second.ok, second.reason)
        self.assertTrue(second.reason.startswith("site not free:"),
                        second.reason)
        self.assertNotIn("substituted_from", second.detail)

    def test_build_bad_pos_with_memory_is_precondition(self):
        # A malformed position fails open: the memory never
        # crashes the call, the action raises its own
        # precondition.
        from dfagent_harness.blocked_sites import BlockedSites
        r = actions.act(self.client, "build_workshop",
                        kind="carpenter", pos=(85, 85),
                        blocked=BlockedSites())
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_build_no_accessible_material(self):
        self.game.material["WOOD"] = {"total": 3, "accessible": 0}
        r = actions.act(self.client, "build_workshop", kind="carpenter",
                        pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        # The error names the fix (chop trees), not a generic hint.
        self.assertIn("chop trees", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_no_material_still_names_both_alternatives(self):
        self.game.material["WOOD"] = {"total": 0, "accessible": 0}
        self.game.material["BOULDER"] = {"total": 0, "accessible": 0}
        r = actions.act(self.client, "build_workshop", kind="still",
                        pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("1 stone (boulder)", r.reason)
        self.assertIn("1 wood (log)", r.reason)
        self.assertIn("dig stone", r.reason)
        self.assertIn("chop trees", r.reason)

    def test_build_unknown_kind(self):
        r = actions.act(self.client, "build_workshop", kind="sauna",
                        pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_build_timeout_reports_and_repauses(self):
        self.game.complete_builds = False
        r = actions.act(self.client, "build_workshop", kind="carpenter",
                        pos=(85, 85, 42), build_timeout=2.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "timeout")
        self.assertTrue(self.game.paused)

    def test_build_no_construction_labor_builds_anyway(self):
        # VG-55: the VG-33 fail-fast is gone — a wood build with
        # no dwarf holding the candidate labor places and
        # completes, for a kind with no own-labor gate. Live
        # 2026-12-06 on the scratch fort: a labor-less dwarf
        # (Cog #5075, no BREWER) built the still #45 in 2747
        # ticks. (Carpenter used to be the example here; it is
        # now mapped to CARPENTER, grounded live, so it fails
        # fast instead — see test_build_carpenter_no_carpenter_
        # fails_fast.)
        r = actions.act(self.client, "build_workshop", kind="still",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)
        self.assertIn("act_build.lua",
                      [c[0] for c in self.game.calls])

    def test_build_stone_no_mason_builds_anyway(self):
        # Same gate, stone side (VG-55): a still builds from
        # stone first, and it completes with nobody holding
        # MASON.
        self.game.material["BOULDER"] = {"total": 5, "accessible": 3,
                                         "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_workshop", kind="still",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)
        self.assertIn("act_build.lua",
                      [c[0] for c in self.game.calls])

    def test_build_stone_with_mason_completes(self):
        self.game.material["BOULDER"] = {"total": 5, "accessible": 3,
                                         "mat_type": 0, "mat_index": 0}
        self.game.citizens[0]["labors"] = ["MINE", "MASON"]
        r = actions.act(self.client, "build_workshop", kind="still",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)

    def test_build_clothier_no_clothesmaker_fails_fast(self):
        # build-workshop-timeout track, live 2026-12-06: a
        # clothier's shop construction job is claimable only by a
        # CLOTHESMAKER holder. The fake fort has none, so the
        # build refuses fast with the labor named — it never
        # places, never burns the wait.
        r = actions.act(self.client, "build_workshop", kind="clothier",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("CLOTHESMAKER", r.reason)
        self.assertIn("labor_toggle", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed
        self.assertNotIn("act_build.lua",
                         [c[0] for c in self.game.calls])

    def test_build_clothier_with_clothesmaker_builds(self):
        self.game.citizens[0]["labors"] = ["MINE", "CLOTHESMAKER"]
        r = actions.act(self.client, "build_workshop", kind="clothier",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)

    def test_build_clothier_insane_sole_holder_fails_fast(self):
        # VG-14: an insane dwarf will not construct, so a sole
        # CLOTHESMAKER holder in a raving mood is no holder at all.
        self.game.citizens[0]["labors"] = ["MINE", "CLOTHESMAKER"]
        self.game.citizens[0]["mood"] = 6
        r = actions.act(self.client, "build_workshop", kind="clothier",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("CLOTHESMAKER", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_forge_no_forge_labor_fails_fast(self):
        # forge-anvil track, live 2026-12-04: a forge's job is
        # claimable only by a forge-labor holder. The fake fort
        # has none, so the build refuses fast naming FORGE_WEAPON.
        # A forge builds from stone: seed it so the material
        # check passes and the labor gate is what fires.
        self.game.material["BOULDER"] = {"total": 5, "accessible": 3,
                                         "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_workshop", kind="forge",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("FORGE_WEAPON", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_forge_with_forge_weapon_builds(self):
        self.game.citizens[0]["labors"] = ["MINE", "FORGE_WEAPON"]
        self.game.material["BOULDER"] = {"total": 5, "accessible": 3,
                                         "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_workshop", kind="forge",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)

    # workshop-construction-labors-map track, live 2026-12-06:
    # one fail-fast case per newly mapped kind — the fake fort
    # holds none of the candidate labors, so each build refuses
    # fast naming the labor and places nothing.
    def test_build_carpenter_no_carpenter_fails_fast(self):
        self.game.citizens[1]["labors"] = ["MINE"]
        r = actions.act(self.client, "build_workshop", kind="carpenter",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("CARPENTER", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_kitchen_no_cook_fails_fast(self):
        r = actions.act(self.client, "build_workshop", kind="kitchen",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("COOK", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_craftsdwarf_no_wood_craft_fails_fast(self):
        r = actions.act(self.client, "build_workshop",
                        kind="craftsdwarf", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("WOOD_CRAFT", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_loom_no_weaver_fails_fast(self):
        r = actions.act(self.client, "build_workshop", kind="loom",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("WEAVER", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_bowyer_no_bowyer_fails_fast(self):
        r = actions.act(self.client, "build_workshop", kind="bowyer",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("BOWYER", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_tanner_no_tanner_fails_fast(self):
        r = actions.act(self.client, "build_workshop", kind="tanner",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("TANNER", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_leatherworks_no_leather_fails_fast(self):
        r = actions.act(self.client, "build_workshop",
                        kind="leatherworks", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("LEATHER", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_jeweler_no_cut_gem_fails_fast(self):
        r = actions.act(self.client, "build_workshop", kind="jeweler",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("CUT_GEM", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_mason_no_mason_fails_fast(self):
        # A mason builds from stone: seed it so the material
        # check passes and the labor gate is what fires.
        self.game.material["BOULDER"] = {"total": 5, "accessible": 3,
                                         "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_workshop", kind="mason",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("MASON", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_build_mechanic_no_mechanic_fails_fast(self):
        r = actions.act(self.client, "build_workshop", kind="mechanic",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("MECHANIC", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    # VG-55 kinds stay unmapped: a labor-less dwarf built them
    # live, so the build must NOT fail fast on the labor — it
    # places and completes with no candidate holder on the fort.
    def test_build_still_no_brewer_builds(self):
        r = actions.act(self.client, "build_workshop", kind="still",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)

    def test_build_farmers_no_miller_builds(self):
        r = actions.act(self.client, "build_workshop", kind="farmers",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)

    def test_build_butcher_no_butcher_builds(self):
        r = actions.act(self.client, "build_workshop", kind="butcher",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)

    def test_build_ashery_no_potash_making_builds(self):
        # An ashery builds from blocks: seed them so the material
        # check passes and the (absent) labor gate is what is
        # being tested — it must not fire.
        self.game.material["BLOCKS"] = {"total": 4, "accessible": 4,
                                        "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_workshop", kind="ashery",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["construction_stage"], 2)

    def test_build_tick_budget_expires_with_truthful_reason(self):
        # The wait is bounded by game ticks, not wall clock: the
        # fake never completes builds and its clock advances 46
        # ticks per burst, so a 150-tick budget expires in ~4
        # bursts while the 600 s wall backstop never fires — and
        # the reason names the tick budget and the ticks elapsed.
        self.game.complete_builds = False
        r = actions.act(self.client, "build_workshop", kind="carpenter",
                        pos=(85, 85, 42), build_timeout=600.0,
                        build_tick_budget=150.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "timeout")
        self.assertIn("150 game ticks", r.reason)
        self.assertIn("game advanced", r.reason)
        self.assertEqual(r.detail["tick_budget"], 150.0)
        self.assertIsNotNone(r.detail["ticks_elapsed"])
        self.assertTrue(self.game.paused)

    def test_build_pending_workshop_tick_budget_expires(self):
        # VG-34 guard path, tick bound: the pending craftsdwarf
        # build never finishes; the 150-tick budget expires and
        # the reason names it, with no second workshop placed.
        self.game.complete_builds = False
        self._seed_pending()
        r = actions.act(self.client, "build_workshop",
                        kind="craftsdwarf", pos=(85, 85, 42),
                        build_timeout=600.0, build_tick_budget=150.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "timeout")
        self.assertIn("150 game ticks", r.reason)
        self.assertEqual(r.detail["tick_budget"], 150.0)
        self.assertTrue(r.detail["already_under_construction"])
        self.assertNotIn("act_build.lua",
                         [c[0] for c in self.game.calls])
        self.assertEqual(len(self.game.buildings), 2)  # nothing placed

    def test_build_waits_on_pending_workshop_instead_of_placing(self):
        # VG-34: a craftsdwarf's workshop is already under
        # construction (stage 0, ConstructBuilding job at its
        # center). A second build call waits on it instead of
        # placing a second workshop: act_build.lua is never
        # called, the call succeeds when the pending construction
        # finishes, and the detail says so.
        self._seed_pending()
        r = actions.act(self.client, "build_workshop",
                        kind="craftsdwarf", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertNotIn("act_build.lua",
                         [c[0] for c in self.game.calls])
        self.assertEqual(len(self.game.buildings), 2)  # nothing placed
        self.assertEqual(r.after["building"]["id"], 22)
        self.assertEqual(r.after["building"]["construction_stage"], 2)
        self.assertTrue(r.detail["already_under_construction"])
        self.assertEqual(r.detail["building_id"], 22)
        self.assertEqual(r.detail["stage_at_guard"], 0)
        self.assertIn("already under construction", r.reason)
        self.assertIn("no second workshop placed", r.reason)

    def test_build_pending_workshop_timeout_places_nothing(self):
        # VG-34: the pending construction never finishes (the
        # fake never completes builds): the wait times out and no
        # second workshop is placed.
        self.game.complete_builds = False
        self._seed_pending()
        r = actions.act(self.client, "build_workshop",
                        kind="craftsdwarf", pos=(85, 85, 42),
                        build_timeout=2.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "timeout")
        self.assertNotIn("act_build.lua",
                         [c[0] for c in self.game.calls])
        self.assertEqual(len(self.game.buildings), 2)  # nothing placed
        self.assertTrue(r.detail["already_under_construction"])
        self.assertIn("no second workshop placed", r.reason)

    def test_build_places_when_pending_job_suspended(self):
        # A suspended construction never runs until resumed, so
        # the guard does not wait on it: the build places
        # normally (the old behaviour) and the R2-3 diagnosis
        # names the resume for the suspended one.
        self._seed_pending(suspend=True)
        r = actions.act(self.client, "build_workshop",
                        kind="craftsdwarf", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("act_build.lua",
                      [c[0] for c in self.game.calls])
        self.assertEqual(len(self.game.buildings), 3)

    def test_build_places_when_other_kind_pending(self):
        # A pending Still does not block a carpenter build: the
        # guard is per-kind (subtype).
        self._seed_pending(subtype="Still", bid=23,
                           center=(50, 50, 42))
        r = actions.act(self.client, "build_workshop",
                        kind="carpenter", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("act_build.lua",
                      [c[0] for c in self.game.calls])

    def _seed_pending(self, subtype="Craftsdwarfs", bid=22,
                      center=(106, 106, 175), stage=0, suspend=False,
                      job_id=6001):
        """A standing workshop under construction + its
        ConstructBuilding job, the VG-34 live shape (#22).
        Seeds a WOOD_CRAFT holder: craftsdwarf is mapped to
        WOOD_CRAFT (grounded live 2026-12-06), and the guard
        path fail-fasts with no holder — these tests are about
        the guard/wait, not the labor gate."""
        self.game.citizens[0]["labors"] = ["MINE", "HAUL_STONE",
                                           "WOOD_CRAFT"]
        self.game.buildings.append(
            {"id": bid, "type": "Workshop", "type_id": 13,
             "x1": center[0] - 1, "y1": center[1] - 1,
             "x2": center[0] + 1, "y2": center[1] + 1, "z": center[2],
             "center": list(center), "construction_stage": stage,
             "jobs": 1, "contained_items": 0, "subtype": subtype,
             "mat_type": 0, "mat_index": 0})
        self.game.jobs.append(
            {"id": job_id, "type": "ConstructBuilding",
             "pos": list(center), "suspend": suspend})

    def test_failed_material_probe_is_transport_not_mat_none(self):
        # Table 5 row 2: when the material read-back probe itself
        # fails, the read never happened — that is transport, not a
        # "placed with no material" verification failure. The old
        # code read mat_type off the failed probe, got -1, and
        # misclassified it.
        orig = actions._run_helper

        def _wrapped(client, name, params, timeout=30.0):
            if name == "probe_bldg_mat.lua":
                return {"ok": False, "error": "probe boom"}
            return orig(client, name, params, timeout=timeout)

        with mock.patch.object(actions, "_run_helper",
                               side_effect=_wrapped):
            r = actions.act(self.client, "build_workshop",
                            kind="carpenter", pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "transport")
        self.assertIn("read-back failed", r.reason)
        self.assertNotIn("mat NONE", r.reason)


class TestBuildTickBudgetGrounding(unittest.TestCase):
    """The tick budget is pinned to the measured build pace, not
    a round guess (build-workshop-tick-budget track, live
    2026-12-06, pristine 337-04-08 fort, clothier at (100,96,65),
    holder gather-pinned, holder-first suspends live).

    Finished totals: 10,688 / 13,767 / 14,945 / 17,862 / 23,420 /
    34,405 ticks (claim 4.2-9.7k, walk ~1.2-1.5k even from the
    far corner, build phase 5.0-25.5k — the holder drops the job
    to Drink/Eat and re-claims it). One run was still at stage 0
    past 40,000 ticks: the residual tail, documented in
    proof/build-workshop-tick-budget/PROOF.md, not covered by
    any flat bound that stays inside the wall backstop.
    """

    def test_budget_covers_worst_finished_build(self):
        # Worst finished build: 34,405 ticks (C-FAR-NE2). The
        # budget must not drop below it.
        self.assertGreaterEqual(actions.DEFAULT_BUILD_TICK_BUDGET,
                                34405)
        self.assertEqual(actions.DEFAULT_BUILD_TICK_BUDGET, 38000.0)

    def test_budget_stays_inside_wall_backstop_at_live_pace(self):
        # At the measured live pace (~77 ticks/s wall, daemon
        # route) the budget must expire on ticks before the 600 s
        # wall backstop fires, or the backstop — not the budget —
        # would be the bound.
        self.assertLess(actions.DEFAULT_BUILD_TICK_BUDGET / 77.0,
                        actions.DEFAULT_BUILD_WALL_BACKSTOP_S)


class TestAlternativeSiteNoPointer(unittest.TestCase):
    def test_no_alternative_points_at_placement_section(self):
        # Audit finding #9: a failed build's "no verified
        # alternative" text used to tell the model to query
        # /v1/sites — a route the live loop rejects. It now
        # points at the snapshot's Placement section, which is
        # live-legal in both modes.
        text = actions._alternative_site(
            None, "workshop", 3, 3, (90, 90, 175), None, None)
        self.assertIn("Placement section", text)
        self.assertNotIn("/v1/sites", text)


class TestPendingWorkshopConstruction(unittest.TestCase):
    """VG-34: the pending-construction reader never raises on
    malformed sections — it fails open (None), so a bad read
    places (the old behaviour) instead of waiting on a ghost."""

    def _sections(self, suspend=False, subtype="Craftsdwarfs",
                  center=(106, 106, 175), bid=22):
        buildings = {"list": [
            {"id": bid, "type": "Workshop", "subtype": subtype,
             "center": list(center), "construction_stage": 0,
             "jobs": 1}]}
        jobs = {"list": [
            {"id": 6001, "type": "ConstructBuilding",
             "pos": list(center), "suspend": suspend}]}
        return buildings, jobs

    def test_finds_pending_workshop(self):
        buildings, jobs = self._sections()
        found = actions._pending_workshop_construction(
            buildings, jobs, "Craftsdwarfs")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], 22)

    def test_malformed_input_is_none(self):
        buildings, jobs = self._sections()
        cases = [
            (None, jobs), ("state", jobs), ({}, jobs),
            ({"list": "nope"}, jobs),
            ({"list": [None, "nope", {"id": 1}]}, jobs),
            ({"list": [{"id": "x", "type": "Workshop",
                        "subtype": "Craftsdwarfs",
                        "center": [106, 106, 175]}]}, jobs),
            ({"list": [{"id": 22, "type": "Workshop",
                        "subtype": "Craftsdwarfs",
                        "center": "nope"}]}, jobs),
            (buildings, None), (buildings, "jobs"),
            (buildings, {}), (buildings, {"list": "nope"}),
            (buildings, {"list": [None, "nope"]}),
            (buildings, {"list": [
                {"id": 6001, "type": "ConstructBuilding",
                 "pos": "nope", "suspend": False}]}),
        ]
        for bad_b, bad_j in cases:
            with self.subTest(bad_b=bad_b, bad_j=bad_j):
                self.assertIsNone(
                    actions._pending_workshop_construction(
                        bad_b, bad_j, "Craftsdwarfs"))

    def test_wrong_subtype_is_none(self):
        buildings, jobs = self._sections()
        self.assertIsNone(actions._pending_workshop_construction(
            buildings, jobs, "Still"))

    def test_suspended_job_is_none(self):
        buildings, jobs = self._sections(suspend=True)
        self.assertIsNone(actions._pending_workshop_construction(
            buildings, jobs, "Craftsdwarfs"))

    def test_job_away_from_center_is_none(self):
        buildings, jobs = self._sections()
        jobs["list"][0]["pos"] = [50, 50, 175]
        self.assertIsNone(actions._pending_workshop_construction(
            buildings, jobs, "Craftsdwarfs"))


class TestBuildDepot(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        # Stone for a depot: 3 accessible boulders.
        self.game.material["BOULDER"] = {"total": 5, "accessible": 3,
                                         "mat_type": 0, "mat_index": 0}

    def test_depot_build_completes(self):
        r = actions.act(self.client, "build_depot",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["type"], "TradeDepot")
        self.assertEqual(r.after["building"]["construction_stage"], 2)
        self.assertTrue(self.game.paused)

    def test_depot_build_wood(self):
        r = actions.act(self.client, "build_depot",
                        pos=(85, 85, 42), material="wood_units",
                        build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["type"], "TradeDepot")

    def test_depot_insufficient_material(self):
        self.game.material["BOULDER"] = {"total": 5, "accessible": 2,
                                         "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_depot",
                        pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("3 stone_units", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_depot_unknown_material(self):
        r = actions.act(self.client, "build_depot",
                        pos=(85, 85, 42), material="glass_units")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_depot_timeout_reports_and_repauses(self):
        self.game.complete_builds = False
        r = actions.act(self.client, "build_depot",
                        pos=(85, 85, 42), build_timeout=2.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "timeout")
        self.assertTrue(self.game.paused)


class TestBuildTrap(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        # A mechanism in stock: 1 accessible TRAPPARTS (VG-25:
        # a mechanism is TRAPPARTS, not TRAPCOMP).
        self.game.material["TRAPPARTS"] = {
            "total": 2, "accessible": 1,
            "mat_type": 0, "mat_index": 0}

    def test_trap_build_completes(self):
        r = actions.act(self.client, "build_trap",
                        trap_type="stonefall", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["type"], "Trap")
        self.assertEqual(r.after["building"]["construction_stage"], 2)
        self.assertTrue(self.game.paused)

    def test_trap_build_weapon(self):
        r = actions.act(self.client, "build_trap",
                        trap_type="weapon", pos=(85, 85, 42),
                        weapons=3, build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["type"], "Trap")

    def test_trap_no_mechanism_is_precondition(self):
        self.game.material["TRAPPARTS"] = {
            "total": 0, "accessible": 0,
            "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_trap",
                        trap_type="stonefall", pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("mechanism", r.reason)
        self.assertIn("make_mechanism", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_trap_unknown_type_is_precondition(self):
        r = actions.act(self.client, "build_trap",
                        trap_type="spike", pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_trap_upright_spear_refused(self):
        # The df.trap_type name for upright spear traps is
        # UNVERIFIED — the action refuses rather than emitting a
        # PARAMS the game would reject.
        r = actions.act(self.client, "build_trap",
                        trap_type="upright_spear", pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("UNVERIFIED", r.reason)

    def test_trap_timeout_reports_and_repauses(self):
        self.game.complete_builds = False
        r = actions.act(self.client, "build_trap",
                        trap_type="stonefall", pos=(85, 85, 42),
                        build_timeout=2.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "timeout")
        self.assertTrue(self.game.paused)

    def test_trap_probes_trapparts_not_trapcomp(self):
        # VG-25: the material probe must ask for TRAPPARTS (a
        # mechanism), never TRAPCOMP. The fake stocks a decoy
        # TRAPCOMP entry with nothing accessible, so the old
        # code fails this build even though a mechanism is in
        # stock — exactly the live failure.
        self.game.material["TRAPCOMP"] = {
            "total": 5, "accessible": 0,
            "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_trap",
                        trap_type="stonefall", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        probed = [p["item_type"] for (name, p)
                  in self.game.calls
                  if name == "probe_material.lua"]
        self.assertEqual(probed, ["TRAPPARTS"])

    def test_trap_weapon_probes_trapparts(self):
        # A defensive trap type whose trap_inputs entry also
        # carries a second input (WeaponTrap: 1 mechanism + 1
        # weapon): the mechanism probe is still TRAPPARTS.
        r = actions.act(self.client, "build_trap",
                        trap_type="weapon", pos=(85, 85, 42),
                        weapons=3, build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        probed = [p["item_type"] for (name, p)
                  in self.game.calls
                  if name == "probe_material.lua"]
        self.assertEqual(probed, ["TRAPPARTS"])

    def test_trap_mat_none_at_placement_succeeds_once_built(self):
        # VG-30, the live failure: build_lever at (96,90,50) placed
        # trap #10 with mat NONE and failed, but one construction
        # window later the trap stood at stage 1 with
        # INORGANIC:SILTSTONE (mechanism #6915 consumed). The
        # material is assigned during construction, so mat NONE at
        # placement must not fail the build.
        self.game.mat_assign = "construction"
        self.game.material["TRAPPARTS"] = {
            "total": 3, "accessible": 3,
            "mat_type": 0, "mat_index": 162}
        r = actions.act(self.client, "build_trap",
                        trap_type="stonefall", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["type"], "Trap")
        self.assertEqual(r.after["building"]["construction_stage"], 2)
        # The placement-time probe saw mat NONE; the material only
        # arrived with construction.
        self.assertEqual(r.detail["mat_at_placement"]["mat_type"], -1)
        self.assertEqual(r.detail["mat_type"], 0)
        self.assertEqual(r.detail["mat_index"], 162)
        self.assertNotIn("mat NONE", r.reason)
        self.assertNotIn("deconstruct it and retry", r.reason)
        self.assertTrue(self.game.paused)

    def test_trap_mat_none_after_construction_still_fails(self):
        # VG-30 keeps the failure case: a build whose construction
        # genuinely brings no material still fails — but with the
        # true reason (construction finished, still no material),
        # not the placement-time "placed with no material" that
        # condemned good builds.
        self.game.mat_assign = "never"
        r = actions.act(self.client, "build_trap",
                        trap_type="stonefall", pos=(85, 85, 42),
                        build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")
        self.assertIn("finished construction with no material",
                      r.reason)
        self.assertNotIn("placed with no material", r.reason)
        self.assertNotIn("deconstruct it and retry", r.reason)
        self.assertTrue(self.game.paused)

    def test_trap_no_mechanism_names_verified_job_type(self):
        # VG-25: the failure names the true state — the job
        # type is settled (ConstructMechanisms 141, verified
        # live 2026-11-30) and only the harness job spec is
        # unwired (gap VG-20) — never "UNVERIFIED".
        self.game.material["TRAPPARTS"] = {
            "total": 0, "accessible": 0,
            "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_trap",
                        trap_type="stonefall", pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("ConstructMechanisms", r.reason)
        self.assertIn("141", r.reason)
        self.assertIn("VG-20", r.reason)
        self.assertNotIn("UNVERIFIED", r.reason)


def _lever_building(**over):
    building = {"id": 12, "type": "Trap", "trap_type": "Lever",
                "state": 0, "x1": 95, "y1": 95, "x2": 95, "y2": 95,
                "z": 175, "center": [95, 95, 175], "jobs": 0,
                "linked_mechanisms": [
                    {"item_id": 101, "target_id": 41,
                     "target_type": "Door", "target_state": "closed"}]}
    building.update(over)
    return building


class TestBuildLever(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        # A mechanism in stock: 1 accessible TRAPPARTS (VG-25:
        # a mechanism is TRAPPARTS, not TRAPCOMP).
        self.game.material["TRAPPARTS"] = {
            "total": 2, "accessible": 1,
            "mat_type": 0, "mat_index": 0}

    def test_lever_build_completes(self):
        r = actions.act(self.client, "build_lever",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.action, "build_lever")
        self.assertEqual(r.after["building"]["type"], "Trap")
        # The re-read carries the trap_type (the mock mirrors
        # buildings.lua): the placed building is a Lever.
        self.assertEqual(r.after["building"]["trap_type"], "Lever")
        self.assertEqual(r.after["building"]["construction_stage"], 2)
        self.assertTrue(self.game.paused)
        # A lever has no payload: no payload suffix on the reason.
        self.assertNotIn("payload", r.reason)

    def test_lever_build_no_mechanism_is_precondition(self):
        self.game.material["TRAPPARTS"] = {
            "total": 0, "accessible": 0,
            "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_lever",
                        pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("mechanism", r.reason)
        self.assertEqual(len(self.game.buildings), 1)  # nothing placed

    def test_lever_build_timeout_reports_and_repauses(self):
        self.game.complete_builds = False
        r = actions.act(self.client, "build_lever",
                        pos=(85, 85, 42), build_timeout=2.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "timeout")
        self.assertTrue(self.game.paused)

    def test_lever_mat_none_at_placement_succeeds_once_built(self):
        # VG-30, the live failure itself: build_lever at (96,90,50)
        # placed trap #10 with mat NONE and failed, but the lever
        # stood built after one construction window.
        self.game.mat_assign = "construction"
        self.game.material["TRAPPARTS"] = {
            "total": 3, "accessible": 3,
            "mat_type": 0, "mat_index": 162}
        r = actions.act(self.client, "build_lever",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.action, "build_lever")
        self.assertEqual(r.after["building"]["trap_type"], "Lever")
        self.assertEqual(r.detail["mat_at_placement"]["mat_type"], -1)
        self.assertEqual(r.detail["mat_index"], 162)
        self.assertNotIn("deconstruct it and retry", r.reason)
        self.assertTrue(self.game.paused)

    def test_lever_probes_trapparts_not_trapcomp(self):
        # VG-25, the live failure: build_lever at (96,90,50)
        # failed precondition with 3 free mechanisms in stock
        # because the probe asked for TRAPCOMP (0 in stock).
        self.game.material["TRAPCOMP"] = {
            "total": 5, "accessible": 0,
            "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_lever",
                        pos=(85, 85, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        probed = [p["item_type"] for (name, p)
                  in self.game.calls
                  if name == "probe_material.lua"]
        self.assertEqual(probed, ["TRAPPARTS"])


class TestPullLever(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        self.game.buildings.append(_lever_building())

    def test_pull_queues_pull_lever_job(self):
        r = actions.act(self.client, "pull_lever", lever_id=12)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.action, "pull_lever")
        self.assertEqual(r.detail["lever_id"], 12)
        self.assertFalse(r.detail["priority"])
        self.assertEqual(r.detail["job"], "pull_lever")
        self.assertEqual(len(r.detail["job_ids"]), 1)
        # The mock act_job records a placeholder type, so the
        # verification is by job-id presence, not type.
        queued = [j for j in self.game.jobs
                  if j["id"] == r.detail["job_ids"][0]]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["holder_building_id"], 12)

    def test_pull_priority_passes_do_now(self):
        r = actions.act(self.client, "pull_lever", lever_id=12,
                        priority=True)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(r.detail["priority"])
        queued = [c for c in self.game.calls
                  if c[0] == "act_job.lua"]
        self.assertEqual(len(queued), 1)
        self.assertTrue(queued[0][1]["do_now"])

    def test_pull_refuses_pending_pull(self):
        # The buildings record carries a job COUNT, not types,
        # so the pending pull is checked against the jobs
        # section directly (a PullLever job at the lever's
        # center) — the count alone cannot see it.
        self.game.jobs.append({"id": 5, "type": "PullLever",
                               "pos": [95, 95, 175]})
        r = actions.act(self.client, "pull_lever", lever_id=12)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("already queued", r.reason)

    def test_pull_refuses_unlinked_without_purpose(self):
        self.game.buildings[-1] = _lever_building(
            linked_mechanisms=[])
        r = actions.act(self.client, "pull_lever", lever_id=12)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("purpose", r.reason)
        # With a purpose the same unlinked pull is allowed.
        r = actions.act(self.client, "pull_lever", lever_id=12,
                        purpose="move a dwarf to the lever")
        self.assertTrue(r.ok, r.reason)

    def test_pull_refuses_one_shot_without_confirmation(self):
        self.game.buildings[-1] = _lever_building(
            linked_mechanisms=[
                {"item_id": 101, "target_id": 41,
                 "target_type": "Support", "target_state": None}])
        r = actions.act(self.client, "pull_lever", lever_id=12)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("confirmed=True", r.reason)
        r = actions.act(self.client, "pull_lever", lever_id=12,
                        confirmed=True)
        self.assertTrue(r.ok, r.reason)

    def test_pull_refuses_non_lever(self):
        self.game.buildings.append(
            {"id": 41, "type": "Door", "center": [90, 90, 175],
             "jobs": 0})
        r = actions.act(self.client, "pull_lever", lever_id=41)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_pull_refuses_missing_building(self):
        r = actions.act(self.client, "pull_lever", lever_id=999)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("no building #999", r.reason)


class TestLinkLever(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        self.game.buildings.append(_lever_building(
            linked_mechanisms=[]))
        self.game.buildings.append(
            {"id": 41, "type": "Door", "x1": 90, "y1": 90,
             "x2": 90, "y2": 90, "z": 175, "center": [90, 90, 175],
             "jobs": 0})

    def test_link_creates_link_job(self):
        before = len(self.game.jobs)
        r = actions.act(self.client, "link_lever", lever_id=12,
                        target_id=41, mechanism_ids=[101, 102])
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.action, "link_lever")
        self.assertEqual(r.detail["lever_id"], 12)
        self.assertEqual(r.detail["target_id"], 41)
        self.assertEqual(r.detail["mechanism_ids"], [101, 102])
        self.assertEqual(r.detail["spec"]["job_type"],
                         "LinkBuildingToTrigger")
        self.assertEqual(r.detail["spec"]["job_type_id"], 148)
        self.assertIsInstance(r.detail["job_id"], int)
        self.assertEqual(r.after["job_count"], before + 1)
        job = next(j for j in self.game.jobs
                   if j["id"] == r.detail["job_id"])
        self.assertEqual(job["type"], "LinkBuildingToTrigger")
        self.assertEqual(job["holder_building_id"], 12)

    def test_link_refuses_without_mechanism_ids(self):
        r = actions.act(self.client, "link_lever", lever_id=12,
                        target_id=41, mechanism_ids=None)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("mechanism", r.reason)
        self.assertNotIn("probe", r.reason)

    def test_link_refuses_unlinkable_target(self):
        self.game.buildings.append(
            {"id": 50, "type": "Workshop", "subtype": "Still",
             "center": [80, 80, 175], "jobs": 0})
        r = actions.act(self.client, "link_lever", lever_id=12,
                        target_id=50, mechanism_ids=[101, 102])
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("not linkable", r.reason)

    def test_link_refuses_missing_building(self):
        r = actions.act(self.client, "link_lever", lever_id=999,
                        target_id=41, mechanism_ids=[101, 102])
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("no building #999", r.reason)

    def test_link_refuses_wrong_mechanism_count(self):
        r = actions.act(self.client, "link_lever", lever_id=12,
                        target_id=41, mechanism_ids=[101])
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")


class TestBuildFurniture(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        # The fort has a Carpenter's workshop (#7), like the live
        # fort — the refusal message names it.
        self.game.buildings += [
            {"id": 7, "type": "Workshop", "subtype": "Carpenters",
             "jobs": 0},
            {"id": 8, "type": "Workshop", "subtype": "Still",
             "jobs": 0}]

    def test_placed_bed_does_not_satisfy_availability(self):
        # Table 5 row 1: the items section's by_type counts placed
        # (in_building) furniture, so a placed bed used to satisfy
        # this check with zero loose items and the Construct job
        # suspended until the action burned its full timeout. The
        # check now uses the probe's accessible count: total 1,
        # accessible 0 (the one bed is placed) must refuse.
        self.game.material["BED"] = {"total": 1, "accessible": 0}
        r = actions.act(self.client, "build_furniture", kind="Bed",
                        pos=(90, 80, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("make one first", r.reason)
        # The fix names the real Carpenter's workshop (#7 in the
        # fake): the lookup used to compare the subtype to
        # "Carpenter" while the game spells it "Carpenters", so it
        # always fell back to "build a Carpenter's workshop" even
        # when one already existed (caught live 2026-11-27).
        self.assertIn("building #7", r.reason)
        # Wagon + Carpenters + Still; nothing placed.
        self.assertEqual(len(self.game.buildings), 3)

    def test_cage_refusal_names_make_cage_not_make_bed(self):
        # R2-16: the refusal fix used to say make_bed for every
        # kind, so a Cage with no cage item told the model to make
        # a bed. Live shape: carpenter #7, zero CAGE items.
        self.game.material["CAGE"] = {"total": 0, "accessible": 0}
        r = actions.act(self.client, "build_furniture", kind="Cage",
                        pos=(96, 104, 175), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("job=make_cage", r.reason)
        self.assertIn("building #7", r.reason)
        self.assertNotIn("make_bed", r.reason)

    def test_make_cage_spec_is_live_job_120_wood(self):
        # MakeCage=120 live df.job_type (re-probed 2026-12-12);
        # wooden cage = 1 WOOD job_item at the carpenter.
        spec = actions.JOB_SPECS["make_cage"]
        self.assertEqual(spec["job_type"], 120)
        self.assertEqual(spec["skill"], "CARPENTRY")
        self.assertEqual(spec["job_items"][0]["item_type"], "WOOD")

    def test_accessible_bed_builds(self):
        self.game.material["BED"] = {"total": 1, "accessible": 1,
                                     "mat_type": 0, "mat_index": 0}
        r = actions.act(self.client, "build_furniture", kind="Bed",
                        pos=(90, 80, 42), build_timeout=30.0)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["building"]["type"], "Bed")

    def test_failed_material_probe_is_transport(self):
        orig = actions._run_helper

        def _wrapped(client, name, params, timeout=30.0):
            if name == "probe_material.lua":
                return {"ok": False, "error": "probe boom"}
            return orig(client, name, params, timeout=timeout)

        with mock.patch.object(actions, "_run_helper",
                               side_effect=_wrapped):
            r = actions.act(self.client, "build_furniture", kind="Bed",
                            pos=(90, 80, 42), build_timeout=30.0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "transport")


class TestQueueJobMaterials(unittest.TestCase):
    """queue_job fails fast on a material shortage (general material
    awareness, 2026-11-27): the job is never queued, nothing is
    written, and the error names the exact gathering fix."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        self.game.buildings += [
            {"id": 7, "type": "Workshop", "subtype": "Carpenters",
             "jobs": 0},
            {"id": 8, "type": "Workshop", "subtype": "Still",
             "jobs": 0},
            {"id": 9, "type": "Workshop", "subtype": "Masons",
             "jobs": 0}]

    def _queued(self, name):
        return [c for c in self.game.calls if c[0] == name]

    def test_brew_short_on_plants_fails_fast(self):
        self.game.stocks["by_material"] = []
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("designate_gather", r.reason)
        self.assertEqual(self._queued("act_job.lua"), [])

    def test_brew_short_on_barrels_names_make_barrel(self):
        self.game.stocks["empty_barrels"] = 0
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("make_barrel", r.reason)
        self.assertIn("#7", r.reason)
        self.assertEqual(self._queued("act_job.lua"), [])

    def test_brew_x5_with_3_empty_barrels_fails_fast(self):
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=5)
        self.assertFalse(r.ok)
        self.assertIn("need 5", r.reason)
        self.assertIn("have 3", r.reason)
        self.assertEqual(self._queued("act_job.lua"), [])

    def test_brew_fail_fast_counts_brews_in_progress(self):
        # 2026-12-05 live: 6 brews queued against 6 stacks while 6
        # brews were already in flight — a claimed brew leaves
        # the world job list, so the fail-fast only ever saw the
        # fresh stock. 2 stacks, 2 plants, 2 barrels, 1 citizen
        # already brewing: one more brew fits, two do not.
        self.game.stocks["brewable_stacks"] = 2
        self.game.stocks["empty_barrels"] = 2
        self.game.stocks["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 2}]
        self.game.citizens[0]["job"] = {
            "type": "CustomReaction", "id": 99, "pos": [0, 0, 0],
            "job_type": 211, "reaction": "BREW_DRINK_FROM_PLANT"}
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=2)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self._queued("act_job.lua"), [])
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=1)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(len(self._queued("act_job.lua")), 1)

    def test_make_bed_short_on_wood_fails_fast(self):
        self.game.stocks["wood_units"] = 0
        r = actions.act(self.client, "queue_job", building_id=7,
                        job="make_bed")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("designate_chop", r.reason)
        self.assertEqual(self._queued("act_job.lua"), [])

    def test_queue_succeeds_when_stocked(self):
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=3)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(len(self._queued("act_job.lua")), 1)
        self.assertTrue(any(j["type"] == "CustomReaction"
                            for j in self.game.jobs))

    def test_queue_success_carries_building_kind(self):
        # The diary feed groups queued jobs by workshop; the kind
        # (the buildings list subtype) rides in the result detail
        # where the driver can read it for the decision phrase.
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=3)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail.get("building_kind"), "Still")
        r = actions.act(self.client, "queue_job", building_id=7,
                        job="make_bed")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail.get("building_kind"), "Carpenters")

    def test_job_count_is_jobs_not_buildings(self):
        # Table 5 row 3: the before/after job_count fields used to
        # read the buildings count for before and the jobs count
        # for after — comparing two different things under one
        # label. Both now come from the jobs section. The fake has
        # 3 buildings (Wagon + 2 workshops) and 0 jobs before the
        # queue, so the old code would have reported before=3.
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=3)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.before, {"job_count": 0})
        self.assertEqual(r.after, {"job_count": 3})

    def test_negative_job_id_is_rejected(self):
        # 2026-11-27: the pre-fix helper returned [-1] (linkIntoWorld
        # with one arg is a no-op, so no id was ever assigned) and
        # the action layer reported ok — the game then crashed a few
        # ticks later processing the corrupt job. A -1 id is now a
        # verification failure, never "ok".
        orig = self.game.next_job_id
        self.game.next_job_id = -1
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")
        self.assertIn("-1", r.reason)
        self.game.next_job_id = orig

    def test_make_slab_passes_job_items(self):
        # 2026-12-03 (prerequisite chain): a plain ConstructSlab
        # with no job_items runs its timer and vanishes producing
        # nothing — 8 queued on the scratch fort, 0 slabs, stone
        # untouched. The spec carries 1 BOULDER (any stone) and
        # queue_job must pass it through to act_job.lua, which
        # builds the job_item from it.
        self.game.stocks["stone_units"] = 5
        r = actions.act(self.client, "queue_job", building_id=9,
                        job="make_slab")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(len(self._queued("act_job.lua")), 1)
        self.assertEqual(
            self._queued("act_job.lua")[0][1]["job_items"],
            [{"item_type": "BOULDER", "quantity": 1,
              "mat_type": -1, "mat_index": -1}])

    def test_cook_is_refused_as_direct_job(self):
        # 2026-12-04 (bare-plain-jobs): direct PrepareMeal jobs
        # produced nothing whatever they carried, while
        # manager-order jobs cooked. 2026-12-08 (garment crash):
        # the refusal moved into queue_job itself — catalog
        # steering alone left the direct path queueable, and the
        # same hole on make_weapon queues the item_subtype -1
        # shape that aborts DF. Cook routes through a manager
        # order; queue_job must say so and queue nothing.
        self.game.buildings += [
            {"id": 10, "type": "Workshop", "subtype": "Kitchen",
             "jobs": 0}]
        r = actions.act(self.client, "queue_job", building_id=10,
                        job="cook")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("manager_order_create", r.reason)
        self.assertIn("PrepareMeal", r.reason)
        self.assertEqual(self._queued("act_job.lua"), [])

    def test_engrave_slab_passes_job_items(self):
        # 2026-12-04 (bare-plain-jobs): the game's own EngraveSlab
        # job carries one SLAB job_item (item_type 86) and
        # engraves; the bare job vanishes with the slab blank.
        r = actions.act(self.client, "queue_job", building_id=9,
                        job="engrave_slab")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(len(self._queued("act_job.lua")), 1)
        self.assertEqual(
            self._queued("act_job.lua")[0][1]["job_items"],
            [{"item_type": "SLAB", "quantity": 1,
              "mat_type": -1, "mat_index": -1}])

    def test_make_craft_prefers_stone(self):
        # 2026-12-04 (bare-plain-jobs): the material is chosen at
        # queue time from what is on hand, stone first.
        self.game.stocks["stone_units"] = 5
        r = actions.act(self.client, "queue_job", building_id=9,
                        job="make_craft")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(
            self._queued("act_job.lua")[0][1]["job_items"],
            [{"item_type": "BOULDER", "quantity": 1,
              "mat_type": -1, "mat_index": -1}])

    def test_make_craft_falls_back_to_wood(self):
        # Stone 0 (the fake default) with wood on hand: the wood
        # alternative is chosen, and the job is a wood craft.
        r = actions.act(self.client, "queue_job", building_id=9,
                        job="make_craft")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(
            self._queued("act_job.lua")[0][1]["job_items"],
            [{"item_type": "WOOD", "quantity": 1,
              "mat_type": -1, "mat_index": -1}])

    def test_make_craft_stone_short_for_count_falls_back(self):
        # 1 stone with count 2: the stone alternative cannot cover
        # both copies (need 2), so the wood alternative is chosen
        # even though stone is present.
        self.game.stocks["stone_units"] = 1
        r = actions.act(self.client, "queue_job", building_id=9,
                        job="make_craft", count=2)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(
            self._queued("act_job.lua")[0][1]["job_items"],
            [{"item_type": "WOOD", "quantity": 1,
              "mat_type": -1, "mat_index": -1}])

    def test_make_craft_alternatives_agree_with_materials(self):
        # Drift: the spec's job_items_alternatives track
        # materials.JOB_MATERIAL_ALTERNATIVES set by set — the
        # queue-time choice and the fail-fast must agree on what
        # "stone or wood" means, or the choice names a material
        # the gate never checked.
        from dfagent_harness.materials import (
            JOB_MATERIAL_ALTERNATIVES)
        spec = actions.JOB_SPECS["make_craft"]
        alts = spec["job_items_alternatives"]
        want = [[row["stock"] for row in s]
                for s in JOB_MATERIAL_ALTERNATIVES["make_craft"]]
        got = [[a["stock"]] for a in alts]
        self.assertEqual(got, want)
        self.assertEqual([a["per_job"] for a in alts],
                         [row["per_job"]
                          for s in JOB_MATERIAL_ALTERNATIVES[
                              "make_craft"] for row in s])

    def test_resolve_job_items_unknown_stock_uses_primary(self):
        # Unknown stocks (no keys at all): no alternative covers,
        # so the primary (stone) is the honest attempt — the
        # fail-fast passed on unknown, and queueing must not
        # invent a shortage or pick the fallback on no evidence.
        spec = actions.JOB_SPECS["make_craft"]
        self.assertEqual(
            actions._resolve_job_items(spec, {}, 1, 0),
            [{"item_type": "BOULDER", "quantity": 1,
              "mat_type": -1, "mat_index": -1}])
        # Already-queued copies hold the same stock: 1 stone with
        # 1 already queued means the stone alternative cannot
        # cover another copy.
        self.assertEqual(
            actions._resolve_job_items(
                spec, {"stone_units": 1, "wood_units": 5}, 1, 1),
            [{"item_type": "WOOD", "quantity": 1,
              "mat_type": -1, "mat_index": -1}])
        # A fixed job_items spec passes through untouched, and a
        # spec with neither returns None (reaction jobs).
        self.assertEqual(
            actions._resolve_job_items(
                actions.JOB_SPECS["make_slab"],
                {"stone_units": 5}, 1, 0),
            [{"item_type": "BOULDER", "quantity": 1,
              "mat_type": -1, "mat_index": -1}])
        self.assertIsNone(actions._resolve_job_items(
            actions.JOB_SPECS["brew"], {}, 1, 0))

    def test_make_weapon_spec_is_manager_order_only(self):
        # Live 2026-12-04 (job #266): a NAMED MakeWeapon manager
        # order forged 1 gold bar + 1 charcoal into 1 gold short
        # sword. The direct queue_job path is unproven for
        # material-derived products (the smelt precedent), so the
        # spec carries NO job_items — the task routes through the
        # manager order — and the skill is the forge labor.
        spec = actions.JOB_SPECS["make_weapon"]
        self.assertEqual(spec["job_type"], 97)
        self.assertIsNone(spec["reaction_name"])
        self.assertEqual(spec["skill"], "FORGE_WEAPON")
        self.assertNotIn("job_items", spec)

    def test_reaction_job_passes_no_job_items(self):
        # Reaction jobs build their job_items from the reaction's
        # reagents in Lua; the Python side passes nothing.
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=1)
        self.assertTrue(r.ok, r.reason)
        self.assertIsNone(
            self._queued("act_job.lua")[0][1]["job_items"])


class TestQueueJobResolveMaterial(unittest.TestCase):
    """queue_job resolves a specific cloth material for garment
    jobs (live-df-crash-cluster, 2026-12-06): a CLOTH job_item
    with mat -1/-1 crashes the game — dfhack.job.getName segfaults
    on it and the viewscreen segfaults on it shortly after
    unpausing — so the queue path must never send mat -1 for a
    garment job. The material is the by_material CLOTH entry with
    the most units, resolved to (mat_type, mat_index) through
    resolve_material.lua (live matinfo, never a fixture)."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        self.game.buildings += [
            {"id": 10, "type": "Workshop", "subtype": "Clothiers",
             "jobs": 0},
            {"id": 8, "type": "Workshop", "subtype": "Still",
             "jobs": 0}]
        self.game.stocks["cloth_units"] = 14
        self.game.stocks["by_material"] = [
            {"type": "CLOTH",
             "material": "PLANT:GRASS_TAIL_PIG:THREAD", "units": 11},
            {"type": "CLOTH",
             "material": "CREATURE:SPIDER_CAVE:SILK", "units": 1},
            {"type": "CLOTH",
             "material": "CREATURE:LLAMA:HAIR", "units": 1},
            # Keep the default brewable plant so the non-garment
            # (brew) control case still passes its fail-fast.
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "brewable": True, "units": 33}]
        # The fake's (mat_type, mat_index) per token — its own
        # indices, never the live world's (live pig-tail is 422/173
        # in the S2 world; the shape is what is tested).
        self.game.material_tokens = {
            "PLANT:GRASS_TAIL_PIG:THREAD": (422, 173),
            "CREATURE:SPIDER_CAVE:SILK": (37, 616),
            "CREATURE:LLAMA:HAIR": (24, 186)}

    def _act_job_params(self):
        calls = [c for c in self.game.calls if c[0] == "act_job.lua"]
        self.assertEqual(len(calls), 1)
        return calls[0][1]

    def test_shoes_resolves_top_cloth_material(self):
        r = actions.act(self.client, "queue_job", building_id=10,
                        job="make_shoes")
        self.assertTrue(r.ok, r.reason)
        params = self._act_job_params()
        items = params["job_items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["item_type"], "CLOTH")
        # Pig-tail has the most units (11 vs 1 vs 1).
        self.assertEqual(items[0]["mat_type"], 422)
        self.assertEqual(items[0]["mat_index"], 173)
        # The resolver ran before act_job.
        self.assertIn(("resolve_material.lua",
                       {"token": "PLANT:GRASS_TAIL_PIG:THREAD"}),
                      self.game.calls)

    def test_shoes_never_sends_mat_minus_one(self):
        # Even when the top material has exactly 1 unit, the job
        # carries a real (mat_type, mat_index), never -1/-1.
        self.game.stocks["by_material"] = [
            {"type": "CLOTH",
             "material": "CREATURE:LLAMA:HAIR", "units": 1}]
        self.game.stocks["cloth_units"] = 1
        r = actions.act(self.client, "queue_job", building_id=10,
                        job="make_shoes")
        self.assertTrue(r.ok, r.reason)
        items = self._act_job_params()["job_items"]
        self.assertEqual((items[0]["mat_type"],
                          items[0]["mat_index"]), (24, 186))

    def test_no_cloth_material_fails_fast(self):
        self.game.stocks["by_material"] = [
            {"type": "PLANT",
             "material": "PLANT:MUSHROOM_HELMET_PLUMP:STRUCTURAL",
             "units": 33}]
        r = actions.act(self.client, "queue_job", building_id=10,
                        job="make_shoes")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(
            [c for c in self.game.calls if c[0] == "act_job.lua"], [])

    def test_unknown_token_fails_fast(self):
        # The resolver refuses an unresolvable token instead of
        # falling back to mat -1 (which would crash the game).
        del self.game.material_tokens["PLANT:GRASS_TAIL_PIG:THREAD"]
        r = actions.act(self.client, "queue_job", building_id=10,
                        job="make_shoes")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(
            [c for c in self.game.calls if c[0] == "act_job.lua"], [])

    def test_spec_fixed_list_is_not_mutated(self):
        # _resolve_job_items returns the spec's fixed list object;
        # queueing must copy it before setting the material, or the
        # second queue would carry the first queue's material (and
        # a later stocks change could never pick another cloth).
        from dfagent_harness.actions import JOB_SPECS
        before = list(JOB_SPECS["make_shoes"]["job_items"])
        r = actions.act(self.client, "queue_job", building_id=10,
                        job="make_shoes")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(JOB_SPECS["make_shoes"]["job_items"], before)
        self.assertEqual(
            JOB_SPECS["make_shoes"]["job_items"][0]["mat_type"], -1)

    def test_non_garment_job_skips_resolution(self):
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=1)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(
            [c for c in self.game.calls
             if c[0] == "resolve_material.lua"], [])

    def test_garment_job_carries_product_item_subtype(self):
        # 2026-12-08, live: DF renders a garment job's name from
        # raws.itemdefs.<type>[job.item_subtype]. A job left at -1
        # makes DF read index -1 (one pointer BEFORE the table) and
        # abort — 40 SIGABRTs in the dwarfmode render path. The
        # queue path must send the product pair the q-menu job
        # carries.
        r = actions.act(self.client, "queue_job", building_id=10,
                        job="make_shirt")
        self.assertTrue(r.ok, r.reason)
        params = self._act_job_params()
        self.assertEqual(params["product_item_type"], "ARMOR")
        self.assertEqual(params["product_subtype"], "shirt")

    def test_every_garment_spec_declares_its_product(self):
        from dfagent_harness.actions import JOB_SPECS
        want = {"make_shoes": ("SHOES", "shoe"),
                "make_shirt": ("ARMOR", "shirt"),
                "make_trousers": ("PANTS", "trousers"),
                "make_gloves": ("GLOVES", "glove"),
                "make_helm": ("HELM", "helm")}
        for job, (item_type, subtype) in want.items():
            with self.subTest(job=job):
                self.assertEqual(
                    JOB_SPECS[job]["product_item"],
                    {"item_type": item_type, "subtype": subtype})

    def test_non_garment_job_sends_no_product(self):
        # A reaction job carries its product in the reaction; it must
        # not be given a product item_type it does not have.
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=1)
        self.assertTrue(r.ok, r.reason)
        params = [c for c in self.game.calls
                  if c[0] == "act_job.lua"][0][1]
        self.assertIsNone(params["product_item_type"])
        self.assertIsNone(params["product_subtype"])

    def test_act_job_resolves_subtype_and_refuses_unknown(self):
        # Regression guard on the real Lua: the subtype index is
        # looked up in the world's raws by NAME, written to the job,
        # and an unknown name is a precondition failure — never a
        # silent -1 (the crash this fix removes).
        src = (actions._LUA_DIR / "act_job.lua").read_text()
        self.assertIn("dfhack.items.getSubtypeDef", src)
        self.assertIn("job.item_subtype = product_subtype", src)
        self.assertIn("subtype named", src)


class TestQueueJobHolderRef(unittest.TestCase):
    """Every workshop job carries a BUILDING_HOLDER general_ref to
    its workshop (2026-11-27): without it the game segfaults when a
    dwarf claims and works the job — the root cause of the run
    #12/#13/#14 deaths. 3/3 advances died with a correctly-built
    job lacking the ref; 3/3 survived with it, and a bed job
    completed and produced a bed."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        self.game.buildings += [
            {"id": 7, "type": "Workshop", "subtype": "Carpenters",
             "jobs": 0},
            {"id": 8, "type": "Workshop", "subtype": "Still",
             "jobs": 0}]

    def test_queued_jobs_carry_holder_building_id(self):
        r = actions.act(self.client, "queue_job", building_id=8,
                        job="brew", count=3)
        self.assertTrue(r.ok, r.reason)
        queued = [j for j in self.game.jobs
                  if j["type"] == "CustomReaction"]
        self.assertEqual(len(queued), 3)
        self.assertTrue(all(j.get("holder_building_id") == 8
                            for j in queued))

    def test_helper_creates_holder_ref_and_verifies_it(self):
        # Regression guard on the real Lua: the ref must be created
        # and the helper must fail fast if getHolder does not return
        # the workshop, or a future edit could silently reintroduce
        # the crash.
        src = (actions._LUA_DIR / "act_job.lua").read_text()
        self.assertIn("general_ref_building_holderst", src)
        self.assertIn("ref.building_id = b.id", src)
        self.assertIn("job.general_refs:insert('#', ref)", src)
        self.assertIn("dfhack.job.getHolder(job)", src)
        self.assertIn("has no BUILDING_HOLDER ref", src)

    def test_do_now_flag_is_wired(self):
        # Lever-wiring (pull_lever priority): act_job.lua must
        # honour a do_now PARAMS flag by setting
        # job.flags.do_now (lever.rb: a pull at high priority).
        src = (actions._LUA_DIR / "act_job.lua").read_text()
        self.assertIn("do_now", src)
        self.assertIn("job.flags.do_now = true", src)


class TestLuaHelpersSyntax(unittest.TestCase):
    """No Lua helper may contain a line starting with '#'
    (2026-11-27): a '#' comment line slipped into jobs.lua in
    1c0fd07 ('# (run #12): ...'), which is a Lua syntax error
    ('#' is the length operator, not a comment) — every jobs
    section read then failed, which broke queue_job verification
    and the snapshot. There is no Lua parser in the offline env,
    so this scans for the mistake directly: no helper line may
    start with optional whitespace followed by '#'."""

    def test_no_hash_comment_lines(self):
        bad = []
        for path in sorted(actions._LUA_DIR.glob("*.lua")):
            for i, line in enumerate(
                    path.read_text().splitlines(), 1):
                if re.match(r"^\s*#", line):
                    bad.append(f"{path.name}:{i}: {line.strip()}")
        self.assertEqual(bad, [])

    def test_probe_site_names_plant_kind(self):
        # probe_site must report the blocking plant's kind
        # (shrub/tree/sapling), never the bare "plant at x,y":
        # the kind-blind wording sent decision 777 to gather at a
        # tree/sapling. Classification is by structure, the same
        # as act_plants.lua / probe_plants.lua (tree_info set =
        # tree, is_shrub set = shrub, neither = sapling).
        src = (actions._LUA_DIR / "probe_site.lua").read_text()
        self.assertIn("p.tree_info ~= nil", src)
        self.assertIn("p.flags.is_shrub", src)
        self.assertIn("sapling", src)
        self.assertNotIn("'plant at '", src)


class TestLuaNilBlockGuards(unittest.TestCase):
    """Every getTileBlock read must be nil-guarded (live S1 755/756):
    dfhack.maps.getTileBlock returns nil for unallocated blocks
    (deep, unrevealed tiles), and indexing the nil block errored
    the whole helper. A site is guarded when a nil check for the
    block variable appears before the first index of it, when the
    check and the index share one line with the check first
    (``b ~= nil and b.designation...``), when the block is only
    returned to the caller (the caller owns the check), or when
    the read sits inside a dfh_try (a pcall — the error becomes
    the default)."""

    def _unguarded_sites(self, text):
        # Blank dfh_try(function() ... end, <default>) spans: a
        # nil-index inside one returns the default, never errors.
        text = re.sub(r"dfh_try\(function\(\)(.*?)end,\s*[^)]*\)",
                      "dfh_try(function() end)", text, flags=re.S)
        lines = text.splitlines()
        bad = []
        for i, line in enumerate(lines):
            if line.strip().startswith("--"):
                continue
            m = re.search(
                r"local\s+(\w+)\s*=\s*dfhack\.maps\.getTileBlock\b",
                line)
            if not m:
                m = re.search(
                    r"^\s*(\w+)\s*=\s*dfhack\.maps\.getTileBlock\b",
                    line)
            if not m:
                continue
            var = m.group(1)
            guarded = False
            for j in range(i + 1, min(i + 8, len(lines))):
                nxt = lines[j]
                if not nxt.strip() or nxt.strip().startswith("--"):
                    continue
                check = (re.search(rf"\b{var}\s*(==|~=)\s*nil\b", nxt)
                         or re.search(rf"\bif\s+{var}\s+then\b", nxt)
                         or re.search(rf"\b{var}\s+and\b", nxt))
                idx = re.search(rf"\b{var}\s*[.\[]", nxt)
                ret = re.search(rf"\breturn\s+{var}\b", nxt)
                if check and (idx is None
                              or check.start() < idx.start()):
                    guarded = True
                    break
                if ret and idx is None:
                    guarded = True
                    break
                if idx:
                    break
            if not guarded:
                bad.append(f"{i + 1}: {line.strip()}")
        return bad

    def test_all_get_tile_block_reads_are_nil_guarded(self):
        bad = []
        for path in sorted(actions._LUA_DIR.glob("*.lua")):
            for site in self._unguarded_sites(path.read_text()):
                bad.append(f"{path.name}:{site}")
        self.assertEqual(bad, [])

    def test_dig_probe_counts_unallocated_tiles(self):
        src = (actions._LUA_DIR / "probe_dig.lua").read_text()
        self.assertIn("unallocated = unallocated + 1", src)
        # The count reaches the result object (not just a local).
        self.assertIn("unallocated = unallocated}", src)

    def test_dig_act_names_unallocated_tiles(self):
        src = (actions._LUA_DIR / "act_dig.lua").read_text()
        self.assertIn("shape = 'unallocated'", src)
        self.assertIn("skipped_unallocated", src)

    def test_single_tile_probes_name_unallocated_blocks(self):
        for name in ("probe_tile.lua", "probe_dig_state.lua",
                     "probe_block_flags.lua", "probe_stair_extend.lua"):
            src = (actions._LUA_DIR / name).read_text()
            self.assertIn("map block not allocated at", src, name)

    def test_slice_call_sites_guard_the_cached_block(self):
        # slice.lua reads through block_at, which may return nil:
        # both use sites must take the nil-safe designation read.
        src = (actions._LUA_DIR / "slice.lua").read_text()
        self.assertEqual(
            src.count("local d = b and b.designation[lx][ly] or nil"), 2)


class TestSiteFixHint(unittest.TestCase):
    # M1 run #5: the model retried the same shrub-blocked still
    # site twice because the error named the blocker but not the
    # fix. The hint names the fix.
    def test_shrub_blocker_names_gather_fix(self):
        hint = actions._site_fix_hint(
            ["tile 96,95 is SHRUB; shrub at 96,95"])
        self.assertIn("designate_gather", hint)
        self.assertIn("96,95", hint)
        # M1 run #7 tick 4 retried the build before the gather
        # finished: the hint must say to wait for it.
        self.assertIn("wait for the gather to finish", hint)
        self.assertNotIn("designate_chop", hint)

    def test_tree_blocker_names_chop_fix(self):
        # Decision 777: the old kind-blind hint sent the model to
        # gather at a tree/sapling and it failed "no shrubs in
        # area". A tree must name designate_chop, never gather.
        hint = actions._site_fix_hint(
            ["tile 96,95 is TREE; tree at 96,95"])
        self.assertIn("designate_chop", hint)
        self.assertIn("96,95", hint)
        self.assertIn("wait for the chop to finish", hint)
        self.assertNotIn("designate_gather", hint)

    def test_sapling_blocker_names_different_site(self):
        # A sapling cannot be gathered or chopped, so the site
        # cannot be cleared: the hint must say to move, and name
        # neither clearing action.
        hint = actions._site_fix_hint(
            ["tile 96,95 is SAPLING; sapling at 96,95"])
        self.assertIn("different free 3x3 site", hint)
        self.assertIn("sapling", hint)
        self.assertNotIn("designate_gather", hint)
        self.assertNotIn("designate_chop", hint)

    def test_mixed_shrub_and_tree_names_both_fixes(self):
        hint = actions._site_fix_hint(
            ["shrub at 96,95; tree at 97,95"])
        self.assertIn("designate_gather", hint)
        self.assertIn("96,95", hint)
        self.assertIn("designate_chop", hint)
        self.assertIn("97,95", hint)

    def test_sapling_with_shrub_still_names_different_site(self):
        # The shrub could be gathered, but the sapling tile stays
        # blocked either way — the site cannot be cleared, so the
        # hint must not promise a gather-and-retry.
        hint = actions._site_fix_hint(
            ["shrub at 96,95; sapling at 97,95"])
        self.assertIn("different free 3x3 site", hint)
        self.assertNotIn("designate_gather", hint)
        self.assertNotIn("designate_chop", hint)

    def test_legacy_kindless_plant_keeps_gather_fix(self):
        # Pre-fix probe output / old journal records name the
        # blocker "plant" with no kind; the gather wording is the
        # fallback for those stale strings only.
        hint = actions._site_fix_hint(
            ["tile 96,95 is SHRUB; plant at 96,95"])
        self.assertIn("designate_gather", hint)
        self.assertIn("96,95", hint)
        self.assertIn("wait for the gather to finish", hint)

    def test_unit_blocker_names_wait_or_move(self):
        hint = actions._site_fix_hint(["tile 97,95 has a unit"])
        self.assertIn("wait", hint)

    def test_other_blocker_names_different_site(self):
        hint = actions._site_fix_hint(["tile is solid rock"])
        self.assertIn("different free 3x3 site", hint)

    def test_dead_shrub_blocker_names_different_site(self):
        # Sterile-shrub gather, 2026-12-05: a dead shrub has
        # nothing to gather — the game never creates a GatherPlants
        # job for it — so the old "gather the blocking shrub" hint
        # sent the model to burn two 60s timeouts on shrub
        # 98,109,65. The hint must say to move, naming neither
        # clearing action.
        hint = actions._site_fix_hint(["dead shrub at 98,109"])
        self.assertIn("different free 3x3 site", hint)
        self.assertIn("dead shrub", hint)
        self.assertIn("98,109", hint)
        self.assertNotIn("designate_gather", hint)
        self.assertNotIn("designate_chop", hint)

    def test_dead_shrub_with_live_shrub_still_names_different_site(self):
        # The live shrub could be gathered, but the dead one stays
        # blocked either way — the site cannot be cleared, so the
        # hint must not promise a gather-and-retry (same shape as
        # the sapling rule).
        hint = actions._site_fix_hint(
            ["shrub at 96,95; dead shrub at 98,109"])
        self.assertIn("different free 3x3 site", hint)
        self.assertNotIn("designate_gather", hint)
        self.assertNotIn("designate_chop", hint)

    def test_dead_shrub_with_tree_still_names_different_site(self):
        hint = actions._site_fix_hint(
            ["dead shrub at 96,95; tree at 97,95"])
        self.assertIn("different free 3x3 site", hint)
        self.assertNotIn("designate_gather", hint)
        self.assertNotIn("designate_chop", hint)



class TestLabor(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_toggle_by_name_roundtrip(self):
        r = actions.act(self.client, "labor_toggle",
                        unit="Deduk Stâkudunib", labor="CARPENTER", on=False)
        self.assertTrue(r.ok, r.reason)
        self.assertNotIn("CARPENTER", r.after["labors"])
        r2 = actions.act(self.client, "labor_toggle",
                         unit="Deduk Stâkudunib", labor="CARPENTER", on=True)
        self.assertTrue(r2.ok, r2.reason)
        self.assertIn("CARPENTER", r2.after["labors"])

    def test_toggle_by_id(self):
        r = actions.act(self.client, "labor_toggle", unit=1,
                        labor="MINE", on=False)
        self.assertTrue(r.ok, r.reason)
        self.assertNotIn("MINE", r.after["labors"])

    def test_toggle_unit_id_zero(self):
        # Table 5 row 4: unit id 0 is a real id — the old 0
        # sentinel ("look up by name") meant it could never be
        # targeted by id. The sentinel is now -1.
        self.game.citizens.append(
            {"id": 0, "name": "Zeroth Testdwarf",
             "labors": ["MINE"]})
        r = actions.act(self.client, "labor_toggle", unit=0,
                        labor="MINE", on=False)
        self.assertTrue(r.ok, r.reason)
        self.assertNotIn("MINE", r.after["labors"])
        self.assertEqual(r.detail["unit_id"], 0)
        self.assertEqual(r.detail["name"], "Zeroth Testdwarf")

    def test_unknown_citizen_is_precondition(self):
        r = actions.act(self.client, "labor_toggle", unit="Nobody Here",
                        labor="MINE", on=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_unit_labors_matches_runtime_fixture(self):
        # The guard's set is generated from the grounded source
        # (tests/fixtures/runtime-enums-0.47.05-r8.json, unit_labors
        # probed live 2026-12-04) — never hand-edited. If the
        # fixture changes, regenerate UNIT_LABORS from it.
        import json
        fixture = json.loads(
            (Path(__file__).resolve().parent
             / "fixtures" / "runtime-enums-0.47.05-r8.json").read_text())
        self.assertEqual(set(actions.UNIT_LABORS),
                         set(fixture["unit_labors"]))
        self.assertEqual(len(actions.UNIT_LABORS), 83)
        self.assertIn("PLANT", actions.UNIT_LABORS)
        self.assertIn("HERBALIST", actions.UNIT_LABORS)
        self.assertNotIn("FARMING", actions.UNIT_LABORS)
        self.assertNotIn("FARMER", actions.UNIT_LABORS)

    def test_malformed_labor_token_table(self):
        # Malformed-input table for the labor-token guard: an
        # unknown token fails fast as a precondition naming the
        # token and a legal value, with NO Lua call issued (the
        # guard sits before the units read and the act_labor
        # call) and the fort untouched. The valid-token control
        # still lands.
        cases = [
            # (token, substring the reason must contain)
            (None, "must be a string"),
            (42, "must be a string"),
            (["MINE"], "must be a string"),
            ("", "unknown labor ''"),
            ("", "Valid labors include"),
            ("plant", "unknown labor 'plant'"),
            ("plant", "did you mean PLANT"),
            ("FARMING", "unknown labor 'FARMING'"),
            ("FARMING", "did you mean PLANT"),
            ("FARMER", "unknown labor 'FARMER'"),
            ("FARMER", "did you mean PLANT"),
            ("PLANT_GATHERER", "unknown labor 'PLANT_GATHERER'"),
            ("PLANT_GATHERER", "did you mean HERBALIST"),
            ("MINER", "unknown labor 'MINER'"),
            ("MINER", "did you mean MINE"),
        ]
        for token, must_contain in cases:
            with self.subTest(token=token, must_contain=must_contain):
                with mock.patch.object(
                        actions, "_helper_or_fail",
                        wraps=actions._helper_or_fail) as spy:
                    r = actions.act(
                        self.client, "labor_toggle",
                        unit="Deduk Stâkudunib", labor=token, on=True)
                self.assertFalse(r.ok, r.reason)
                self.assertEqual(r.error_kind, "precondition")
                self.assertIn(must_contain, r.reason)
                # Every failure names a legal value the model can
                # self-correct to: either a "did you mean X"
                # suggestion or the "valid labors include" sample.
                self.assertTrue(
                    "did you mean" in r.reason
                    or "Valid labors include" in r.reason,
                    r.reason)
                spy.assert_not_called()
        # Control: a valid token still lands, via the Lua helper.
        r = actions.act(self.client, "labor_toggle",
                        unit="Deduk Stâkudunib", labor="MINE", on=True)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("MINE", r.after["labors"])
    def test_toggle_insane_dwarf_by_id_is_named_precondition(self):
        # Live values: Logem Uzolonul, mood 6 / "Raving"
        # (129-07-03 scratch fort). The snapshot lists him, so
        # the pre-check passes — the refusal must name the
        # insanity, never "no such citizen", and no Lua call
        # happens (the Python gate refuses first).
        self.game.citizens[0]["mood"] = 6
        self.game.citizens[0]["mood_name"] = "Raving"
        r = actions.act(self.client, "labor_toggle", unit=1,
                        labor="MINE", on=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("Raving", r.reason)
        self.assertIn("insane", r.reason)
        self.assertNotIn("no such citizen", r.reason)
        self.assertNotIn("act_labor.lua",
                         [c[0] for c in self.game.calls])

    def test_toggle_insane_dwarf_by_name_is_named_precondition(self):
        self.game.citizens[0]["mood"] = 5
        self.game.citizens[0]["mood_name"] = "Melancholy"
        r = actions.act(self.client, "labor_toggle",
                        unit="Udil Testdwarf", labor="MINE", on=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("Melancholy", r.reason)
        self.assertIn("insane", r.reason)
        self.assertNotIn("act_labor.lua",
                         [c[0] for c in self.game.calls])

    def test_toggle_insane_mood_name_only(self):
        # No mood id in the record (malformed shape) — the
        # mood_name leg alone refuses, naming the mood.
        self.game.citizens[0].pop("mood", None)
        self.game.citizens[0]["mood_name"] = "Melancholy"
        r = actions.act(self.client, "labor_toggle", unit=1,
                        labor="MINE", on=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("Melancholy", r.reason)

    def test_toggle_insane_mood_id_only(self):
        # No mood_name in the record — the id maps to the name.
        self.game.citizens[0]["mood"] = 7
        self.game.citizens[0].pop("mood_name", None)
        r = actions.act(self.client, "labor_toggle", unit=1,
                        labor="MINE", on=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("Berserk", r.reason)

    def test_toggle_malformed_mood_reads_sane(self):
        # Malformed mood fields fail open (the record is bad,
        # not the dwarf insane): the toggle proceeds as before.
        cases = [
            {"mood": True},
            {"mood": "6"},
            {"mood": 6.0},
            {"mood": None},
            {"mood": -1, "mood_name": 6},
            {"mood": -1, "mood_name": "Fey"},
            {"mood": -1, "mood_name": "none"},
        ]
        for patch in cases:
            with self.subTest(patch=patch):
                self.game.citizens[0].pop("mood", None)
                self.game.citizens[0].pop("mood_name", None)
                self.game.citizens[0].update(patch)
                r = actions.act(self.client, "labor_toggle", unit=1,
                                labor="MINE", on=False)
                self.assertTrue(r.ok, r.reason)
                self.assertNotIn("MINE", r.after["labors"])
                # Restore for the next subTest.
                self.game.citizens[0]["labors"] = ["MINE",
                                                   "HAUL_STONE"]

    def test_helper_names_insane_dwarf_direct(self):
        # The Lua layer itself, bypassing labor_toggle's Python
        # gate: the helper names the insanity instead of
        # "no such citizen".
        self.game.citizens[0]["mood"] = 6
        with self.assertRaises(actions._Fail) as cm:
            actions._helper_or_fail(
                self.client, "act_labor.lua",
                {"unit_id": 1, "name": "", "labor": "MINE",
                 "on": True}, timeout=30.0)
        self.assertEqual(cm.exception.kind, "precondition")
        self.assertIn("Raving", str(cm.exception))
        self.assertIn("insane", str(cm.exception))

    def test_helper_unknown_citizen_still_no_such_citizen(self):
        # The named-insanity branch must not swallow the old
        # string for a dwarf who is genuinely absent.
        with self.assertRaises(actions._Fail) as cm:
            actions._helper_or_fail(
                self.client, "act_labor.lua",
                {"unit_id": 999, "name": "", "labor": "MINE",
                 "on": True}, timeout=30.0)
        self.assertEqual(cm.exception.kind, "precondition")
        self.assertEqual(str(cm.exception), "no such citizen")


class TestInsaneMoodName(unittest.TestCase):
    def test_table(self):
        # LP-21 rule, both legs + the malformed-input table:
        # a bad mood reads as sane (None), never raises.
        cases = [
            ({"mood": 5, "mood_name": "Melancholy"}, "Melancholy"),
            ({"mood": 6, "mood_name": "Raving"}, "Raving"),
            ({"mood": 7, "mood_name": "Berserk"}, "Berserk"),
            ({"mood": 7}, "Berserk"),
            ({"mood_name": "Raving"}, "Raving"),
            ({"mood": -1, "mood_name": "none"}, None),
            ({"mood": -1, "mood_name": "Fey"}, None),
            ({"mood": 0}, None),
            ({"mood": True}, None),
            ({"mood": "6"}, None),
            ({"mood": 6.0}, None),
            ({"mood": None}, None),
            ({"mood_name": 6}, None),
            ({"mood_name": None}, None),
            ({}, None),
            (None, None),
            ([], None),
            ("Raving", None),
        ]
        for citizen, expected in cases:
            with self.subTest(citizen=citizen):
                self.assertEqual(
                    actions._insane_mood_name(citizen), expected)


class TestActEntryPoint(unittest.TestCase):
    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_unknown_action_raises(self):
        with self.assertRaises(ValueError):
            actions.act(self.client, "teleport")

    def test_transport_failure_is_reported_not_raised(self):
        self.client.raise_transport = True
        r = actions.act(self.client, "designate_dig",
                        box=(90, 90, 41, 91, 91, 41), mode="dig")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "transport")

    def test_missing_helper_key_is_transport_not_raised(self):
        # Table 5 row 5: a helper that returns ok without an
        # expected key (here: act_build with no "id") raised
        # KeyError, which escaped act()'s never-raise contract and
        # killed the caller. It is a transport failure now.
        with mock.patch.object(
                actions, "_helper_or_fail",
                return_value={"ok": True}):
            r = actions.act(self.client, "build_workshop",
                            kind="carpenter", pos=(85, 85, 42))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "transport")

    def test_result_is_json_serializable(self):
        import json
        r = actions.act(self.client, "designate_dig",
                        box=(90, 90, 41, 91, 91, 41), mode="dig")
        json.dumps(r.to_dict())


class TestWaitForPausedTransport(unittest.TestCase):
    # _wait_for_paused tolerates transient transport failures
    # (2026-11-27): a farm task's finish wait died on a single 5 s
    # handshake timeout after ~350 s of healthy bursts, while the
    # game + RPC answered fine immediately after. Up to 3 consecutive
    # TransportErrors are retried with a 1 s backoff; a 4th — or a
    # RemoteError, which is a real answer from the server, not a
    # hiccup — propagates.
    def _run(self, failures, predicate_values, error=None):
        client = mock.Mock()
        calls = {"set": 0}

        def fake_set(c, paused, send_space=True):
            calls["set"] += 1
            if calls["set"] <= failures:
                raise (error or TransportError("boom"))

        values = list(predicate_values)
        with mock.patch.object(actions, "get_paused",
                               return_value=True), \
            mock.patch.object(actions, "set_paused",
                              side_effect=fake_set):
            return actions._wait_for_paused(
                client, lambda: values.pop(0) if values else None,
                timeout=30.0, burst=0.01)

    def test_two_transport_failures_then_success(self):
        self.assertEqual(
            self._run(2, [None, None, "done"]), "done")

    def test_three_transport_failures_raise(self):
        with self.assertRaises(TransportError):
            self._run(3, [None, None, None, None])

    def test_remote_error_is_not_retried(self):
        with self.assertRaises(RemoteError):
            self._run(1, [None, "done"],
                      error=RemoteError(-1, "refused"))


class TestWaitForPausedNoSpace(unittest.TestCase):
    """VG-46: _wait_for_paused never sends Space.

    A modal can arrive mid-wait — a force-pause textviewer is
    exactly where SetPauseState(False) is known not to stick —
    so every set_paused call on this path passes
    send_space=False (VG-42 shape): the burst unpause, the
    re-pause, the pause-before-read, and the finally restore.
    A flag that will not stick fails loudly (_Fail) instead of
    injecting a keypress into the modal."""

    def test_all_set_paused_calls_pass_send_space_false(self):
        # Entry running, so every call shape fires: pause-before-
        # read (True), burst unpause (False), re-pause (True),
        # finally restore (False). Each must carry
        # send_space=False.
        client = mock.Mock()
        paused_reads = iter([False, False, True, True])
        recorded = []

        def fake_get(c):
            return next(paused_reads, True)

        def fake_set(c, paused, send_space=True):
            recorded.append((paused, send_space))

        values = [None, "done"]
        with mock.patch.object(actions, "get_paused",
                               side_effect=fake_get), \
            mock.patch.object(actions, "set_paused",
                              side_effect=fake_set):
            result = actions._wait_for_paused(
                client, lambda: values.pop(0),
                timeout=30.0, burst=0.01)
        self.assertEqual(result, "done")
        self.assertEqual(recorded, [
            (True, False), (False, False),
            (True, False), (False, False)])

    def test_stuck_burst_unpause_fails_loudly_with_no_space(self):
        # REAL set_paused against the toggle stub: SetPauseState
        # never sticks, one Space would toggle it — but the burst
        # unpause passes send_space=False, so the wait raises
        # _Fail ("did not stick") and no keypress is ever sent.
        client = _PauseToggleClient(paused=True)
        before = actions.space_fallback_count()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(actions._Fail) as caught:
                actions._wait_for_paused(
                    client, lambda: None,
                    timeout=30.0, burst=0.01)
        self.assertIn("did not stick", str(caught.exception))
        self.assertIn("Space fallback disabled",
                      str(caught.exception))
        self.assertEqual(actions.space_fallback_count(), before)
        self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)
        self.assertIn("Space fallback suppressed", buf.getvalue())

    def test_stuck_restore_unpause_fails_loudly_with_no_space(self):
        # Entry running, pause sticks, predicate done — but the
        # finally restore to running will not stick, and it too
        # passes send_space=False: the _Fail escapes the finally
        # instead of a Space being sent into whatever is up.
        client = _PauseRestoreStuckClient(paused=False)
        before = actions.space_fallback_count()
        with self.assertRaises(actions._Fail) as caught:
            actions._wait_for_paused(
                client, lambda: "done",
                timeout=30.0, burst=0.01)
        self.assertIn("did not stick", str(caught.exception))
        self.assertEqual(actions.space_fallback_count(), before)
        self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)

    def test_wait_completes_with_no_space_when_flag_sticks(self):
        # Positive control: a sticking flag runs the whole wait
        # (pause, burst, re-pause, restore) with no keypress and
        # no counter move.
        client = _PauseStickyClient(paused=False)
        before = actions.space_fallback_count()
        values = [None, "done"]
        result = actions._wait_for_paused(
            client, lambda: values.pop(0),
            timeout=30.0, burst=0.01)
        self.assertEqual(result, "done")
        self.assertEqual(actions.space_fallback_count(), before)
        self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)


class _PauseRestoreStuckClient:
    """Stub DFHackClient where SetPauseState(True) sticks but
    SetPauseState(False) never does (a force-pause modal holding
    the game paused while the wait's entry state was running)."""

    def __init__(self, paused=False):
        self.paused = paused
        self.calls = []

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "GetPauseState":
            return _SingleBool(self.paused), ""
        if method == "SetPauseState":
            if bool(msg.Value):
                self.paused = True
            return None, ""
        raise AssertionError(f"unexpected RPC {method!r}")


class TestSuspendResumeJob(unittest.TestCase):
    """VG-23: suspend_job / resume_job set and clear a job's
    suspend flag with a jobs-section read-back (the harness's
    established suspend pattern; never removeJob — VG-21)."""

    def setUp(self):
        self.game = FakeGame()
        self.game.jobs = [
            {"id": 5754, "type": "PickupEquipment",
             "pos": [29, 22, 180], "suspend": False}]
        # Citizen 1 is on the job (the VG-26 re-verification
        # reads the units section for this); tests that model a
        # stale race move him off it or remove him.
        self.game.citizens[0]["job"] = {
            "type": "PickupEquipment", "id": 5754,
            "pos": [29, 22, 180]}
        self.client = _run_with_fake(self, self.game)

    def _job(self, job_id=5754):
        return next(j for j in self.game.jobs
                    if j["id"] == job_id)

    def test_suspend_sets_flag_and_verifies(self):
        r = actions.suspend_job(self.client, 5754)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(self._job()["suspend"])
        self.assertEqual(r.before, {"suspend": False})
        self.assertEqual(r.after, {"suspend": True})
        self.assertEqual(r.detail["job_id"], 5754)
        self.assertEqual(r.detail["job_type"], "PickupEquipment")

    def test_suspend_detaches_worker(self):
        # VG-35 attempt 5 live 2026-12-12: flag-only suspend left
        # Rakust working haul jobs #88/#114/#135/#140 to
        # completion; the mechanic construction never claimed.
        # Suspend must detach the worker and verify it.
        self.game.jobs[0]["worker"] = 1
        r = actions.suspend_job(self.client, 5754, unit=1)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(self._job()["suspend"])
        self.assertIsNone(self._job()["worker"])
        self.assertEqual(r.detail["worker_removed"], 1)

    def test_suspend_worker_still_attached_is_verification(self):
        # Helper claimed ok, flag set, but the worker never
        # detached: that is the VG-35 failure shape and must not
        # verify as a fired suspend.
        self.game.jobs[0]["worker"] = 1
        orig = self.game.run_helper

        def _no_detach(name, params):
            out = orig(name, params)
            if name == "act_job_suspend.lua":
                self.game.jobs[0]["worker"] = 1
            return out

        with mock.patch.object(self.game, "run_helper",
                               side_effect=_no_detach):
            r = actions.suspend_job(self.client, 5754, unit=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")
        self.assertIn("still on", r.reason)

    def test_resume_clears_flag(self):
        self.game.jobs[0]["suspend"] = True
        r = actions.resume_job(self.client, 5754)
        self.assertTrue(r.ok, r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertEqual(r.before, {"suspend": True})
        self.assertEqual(r.after, {"suspend": False})

    def test_suspend_is_idempotent(self):
        self.game.jobs[0]["suspend"] = True
        r = actions.suspend_job(self.client, 5754)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(self._job()["suspend"])

    def test_resume_already_clear_flag_is_precondition(self):
        # Rebuild+restore (live decision 221, tick 181185: resume
        # GatherPlants #391 ok=1 on a job that was never suspended
        # in the rewound game): a resume whose flag is already
        # clear must fail closed as a precondition — clearing an
        # already-clear flag is a no-op, and ok=1 for doing
        # nothing is a lie the journal rebuild then replays. The
        # helper is never called: no flag is written.
        r = actions.act(self.client, "resume_job", job_id=5754)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("not suspended", r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 5754, "suspend": False}),
                         self.game.calls)

    def test_resume_with_suspended_key_set_still_ok(self):
        # jobs.lua emits "suspend"; "suspended" is the legacy
        # alternate the planner honours (assembler.py R2-3) — a
        # job carrying only the alternate key, set, is still a
        # suspended job, so the flag-set precondition passes.
        self.game.jobs[0] = {"id": 5754, "type": "PickupEquipment",
                             "pos": [29, 22, 180],
                             "suspended": True}
        r = actions.resume_job(self.client, 5754)
        self.assertTrue(r.ok, r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertEqual(r.before, {"suspend": True})

    def test_resume_with_suspended_key_clear_is_precondition(self):
        # Same alternate key, clear: not suspended, so the
        # resume fails closed like the "suspend" spelling.
        self.game.jobs[0] = {"id": 5754, "type": "PickupEquipment",
                             "pos": [29, 22, 180],
                             "suspended": False}
        r = actions.act(self.client, "resume_job", job_id=5754)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("not suspended", r.reason)
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 5754, "suspend": False}),
                         self.game.calls)

    def test_suspend_missing_job_is_precondition(self):
        r = actions.act(self.client, "suspend_job", job_id=9999)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("9999", r.reason)

    def test_resume_missing_job_is_precondition(self):
        r = actions.act(self.client, "resume_job", job_id=9999)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_helper_ok_but_flag_unset_is_verification(self):
        # The helper claimed ok but the re-read shows the flag
        # did not move: the action's own read-back must fail it,
        # never report a suspend that did not happen.
        self.game.suspend_noop = True
        r = actions.suspend_job(self.client, 5754)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")

    def test_job_vanishing_between_write_and_reread_is_verification(self):
        # The helper ran, then the job left the list before the
        # re-read: outcome unknown-to-absent, reported as a
        # verification failure (the job is gone either way).
        orig = self.game.run_helper

        def _vanishing(name, params):
            out = orig(name, params)
            if name == "act_job_suspend.lua":
                self.game.jobs = []
            return out

        with mock.patch.object(self.game, "run_helper",
                               side_effect=_vanishing):
            r = actions.suspend_job(self.client, 5754)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")

    # Malformed-input table: every row must fail closed as a
    # precondition through act(), never raise, never touch the game.
    def test_malformed_job_ids(self):
        for bad in ("5754", True, False, -1, 0, 1.5, None, [5754]):
            with self.subTest(bad=bad):
                r = actions.act(self.client, "suspend_job", job_id=bad)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
                self.assertFalse(self._job()["suspend"])
                r2 = actions.act(self.client, "resume_job", job_id=bad)
                self.assertFalse(r2.ok)
                self.assertEqual(r2.error_kind, "precondition")

    def test_malformed_unit_ids(self):
        for bad in (True, 1.5, [1]):
            with self.subTest(bad=bad):
                r = actions.act(self.client, "suspend_job",
                                job_id=5754, unit=bad)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
                self.assertFalse(self._job()["suspend"])

    def test_unit_id_is_recorded(self):
        # Unit 1 is the fake citizen on the job (setUp): the
        # VG-26 re-verification needs a real citizen in the units
        # section, so a made-up id no longer suspends.
        r = actions.suspend_job(self.client, 5754, unit=1)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["unit"], 1)

    # Audit finding #6: the catalog and the validator invite a
    # dwarf NAME for suspend/resume_job's unit, and the model
    # passes one (live decisions 1005/1368/1369) — the action
    # layer resolves it to its int id, like labor_toggle, instead
    # of refusing it with "unit must be an int". An unknown name
    # fails closed naming the unit_<id> form, and writes nothing.
    def test_suspend_with_unit_name_resolves_to_id(self):
        r = actions.act(self.client, "suspend_job",
                        job_id=5754, unit="Udil Testdwarf")
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(self._job()["suspend"])
        self.assertEqual(r.detail["unit"], 1)
        self.assertEqual(r.detail["unit_name"], "Udil Testdwarf")
        self.assertIn("Udil Testdwarf", r.reason)

    def test_resume_with_unit_name_resolves_to_id(self):
        self.game.jobs[0]["suspend"] = True
        self.game.citizens[0]["job"] = None
        r = actions.act(self.client, "resume_job",
                        job_id=5754, unit="Udil Testdwarf")
        self.assertTrue(r.ok, r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertEqual(r.detail["unit"], 1)
        self.assertEqual(r.detail["unit_name"], "Udil Testdwarf")

    def test_suspend_with_unknown_unit_name_fails_cleanly(self):
        r = actions.act(self.client, "suspend_job",
                        job_id=5754, unit="Logem")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("no citizen matching", r.reason)
        self.assertIn("unit_<id>", r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 5754, "suspend": True}),
                         self.game.calls)

    def test_suspend_with_unit_name_off_job_fails_vg26(self):
        # The name resolves, then the VG-26 check still fires:
        # the dwarf has moved off the job, so no flag is written.
        self.game.citizens[0]["job"] = None
        r = actions.act(self.client, "suspend_job",
                        job_id=5754, unit="Udil Testdwarf")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 5754, "suspend": True}),
                         self.game.calls)

    # VG-26 stale race: the decision fires from the planner's
    # snapshot, but the job can finish (or the dwarf move on) in
    # the gap before the action runs. The action must re-verify
    # from a fresh read that the job still exists AND the dwarf
    # is still on it immediately before writing the flag; a stale
    # race fails cleanly with the distinct race text, writes
    # nothing, and never calls the helper.
    def test_suspend_with_unit_on_job_writes_flag(self):
        r = actions.suspend_job(self.client, 5754, unit=1)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(self._job()["suspend"])
        self.assertIn(("act_job_suspend.lua",
                       {"job_id": 5754, "suspend": True}),
                      self.game.calls)

    def test_suspend_stale_dwarf_moved_on_fails_cleanly(self):
        # The job finished between decision and action, so the
        # dwarf is idle now — the VG-26 race in its other shape
        # (decision 1512's job #5864 was gone when the action
        # ran; here the dwarf has already moved on).
        self.game.citizens[0]["job"] = None
        r = actions.act(self.client, "suspend_job",
                        job_id=5754, unit=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)
        self.assertIn("stale suspend", r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 5754, "suspend": True}),
                         self.game.calls)

    def test_suspend_stale_dwarf_on_other_job_fails_cleanly(self):
        # The dwarf finished job 5754 and took another job: the
        # flag for 5754 must not be written.
        self.game.citizens[0]["job"] = {
            "type": "GatherPlants", "id": 5756, "pos": [1, 2, 3]}
        r = actions.act(self.client, "suspend_job",
                        job_id=5754, unit=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)
        self.assertIn("5756", r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 5754, "suspend": True}),
                         self.game.calls)

    def test_suspend_stale_unit_gone_fails_cleanly(self):
        # The citizen left the units section (gone or dead).
        self.game.citizens = [self.game.citizens[1]]
        r = actions.act(self.client, "suspend_job",
                        job_id=5754, unit=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 5754, "suspend": True}),
                         self.game.calls)

    def test_suspend_stale_job_gone_names_the_race(self):
        # The job itself vanished between decision and action
        # (decision 1512, job #5864): same distinct text, and the
        # diagnose layer-4 fix still recognises it.
        r = actions.act(self.client, "suspend_job", job_id=9999,
                        unit=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)
        self.assertIn("9999", r.reason)
        self.assertIn("flag NOT written", r.reason)

    def test_suspend_malformed_units_section_fails_cleanly(self):
        # The units section cannot be read as citizens at all:
        # fail closed (race text), never write a flag we cannot
        # verify the dwarf is still on.
        orig_section = self.game.section

        def _bad(name):
            if name == "units":
                return {"citizens": "nope"}
            return orig_section(name)

        with mock.patch.object(self.game, "section",
                               side_effect=_bad):
            r = actions.act(self.client, "suspend_job",
                            job_id=5754, unit=1)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)
        self.assertFalse(self._job()["suspend"])
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 5754, "suspend": True}),
                         self.game.calls)

    def test_resume_with_idle_unit_still_succeeds(self):
        # Resume has no dwarf-on-it check: a suspended dwarf is
        # idle by design, so the flag clears even though he is
        # not on the job.
        self.game.jobs[0]["suspend"] = True
        self.game.citizens[0]["job"] = None
        r = actions.resume_job(self.client, 5754, unit=1)
        self.assertTrue(r.ok, r.reason)
        self.assertFalse(self._job()["suspend"])

    def test_unknown_action_still_raises(self):
        self.assertIn("suspend_job", actions.ACTIONS)
        self.assertIn("resume_job", actions.ACTIONS)


class TestSuspendAlreadyGone(unittest.TestCase):
    """Stale-suspend reclassification: a suspend whose job was
    in this tick's tick-start jobs list but is gone by the time
    the action runs has its purpose already achieved — the dwarf
    is no longer on that job — so it reports ok (already gone),
    not a precondition failure (live S2 decisions 3174/3202/
    3204/3205, all HAL, all ok=0 "stale suspend (VG-26 race)",
    3175 showing the ok=0 then poisoned needs:eat-suspend with
    a 180 s backoff). The distinguishing test is the tick-start
    evidence: the job id was in the jobs list act() was handed
    (the same collect _validate checked), so it existed this
    tick and vanished since. A job id with no such evidence —
    never in any list the harness saw — still fails closed, so
    a hallucinated id never reads as a success."""

    def setUp(self):
        self.game = FakeGame()
        self.game.jobs = []
        self.client = _run_with_fake(self, self.game)

    def _tick_start_state(self, job_id, job_type="GatherPlants"):
        # The tick-start collect: the job was listed when the
        # tick began (live 3174: job #16426 GatherPlants, unit
        # #4912, suspended by the rule at 3171, gone by the
        # time HAL's re-suspend ran).
        return {"jobs": {"list": [{"id": job_id, "type": job_type,
                                   "suspend": False}]}}

    def test_gone_job_with_tick_start_evidence_is_already_gone(self):
        state = self._tick_start_state(16426)
        r = actions.act(self.client, "suspend_job", job_id=16426,
                        unit=4912, state=state)
        self.assertTrue(r.ok, r.reason)
        self.assertIn("already gone", r.reason)
        self.assertIn("16426", r.reason)
        self.assertTrue(r.detail.get("already_gone"))
        self.assertNotIn(("act_job_suspend.lua",
                          {"job_id": 16426, "suspend": True}),
                         self.game.calls)

    def test_gone_job_without_evidence_still_fails(self):
        # No state at all (a direct caller, no tick-start
        # collect): fail closed exactly as before.
        r = actions.act(self.client, "suspend_job", job_id=16426,
                        unit=4912)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)

    def test_gone_job_not_in_tick_start_list_still_fails(self):
        # The hallucinated-id control: the tick-start list names
        # real jobs only (live 3202/3204/3205 shapes aside — those
        # WERE in the tick-start list, which is why they reached
        # the action); an id in no list fails.
        state = self._tick_start_state(16426)
        r = actions.act(self.client, "suspend_job", job_id=99999,
                        unit=4912, state=state)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)

    def test_malformed_tick_start_jobs_fail_closed(self):
        for bad_jobs in (None, "nope", {"list": "nope"},
                         {"list": [{"id": "16426"}]},
                         {"list": [{"type": "GatherPlants"}]}):
            with self.subTest(bad_jobs=bad_jobs):
                state = {"jobs": bad_jobs}
                r = actions.act(self.client, "suspend_job",
                                job_id=16426, unit=4912, state=state)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")

    def test_live_3202_3204_3205_shapes(self):
        # The other three live stale suspends: each job was in
        # the tick-start list (they passed _validate) and gone by
        # execution time — same already-gone outcome.
        for job_id, unit in ((16991, 14911), (17164, 4752),
                             (17163, 7126)):
            with self.subTest(job_id=job_id):
                state = self._tick_start_state(job_id)
                r = actions.act(self.client, "suspend_job",
                                job_id=job_id, unit=unit, state=state)
                self.assertTrue(r.ok, r.reason)
                self.assertTrue(r.detail.get("already_gone"))

    def test_vanish_after_write_with_evidence_is_already_gone(self):
        # The post-write shape: the flag was written, then the
        # job left the list before the re-read (the game cancelled
        # the suspended gather). With tick-start evidence the job
        # is gone either way — purpose achieved, not a
        # verification failure.
        self.game.jobs = [{"id": 16426, "type": "GatherPlants",
                           "suspend": False}]
        # Citizen #4912 (the live unit) is on the job when the
        # action runs, so the VG-26 dwarf check passes and the
        # helper runs before the job vanishes on re-read.
        self.game.citizens = [
            {"id": 4912, "name": "Testdwarf",
             "labors": ["HERBALIST"],
             "job": {"type": "GatherPlants", "id": 16426,
                     "pos": [150, 30, 175]}}]
        orig = self.game.run_helper

        def _vanishing(name, params):
            out = orig(name, params)
            if name == "act_job_suspend.lua":
                self.game.jobs = []
            return out

        state = self._tick_start_state(16426)
        with mock.patch.object(self.game, "run_helper",
                               side_effect=_vanishing):
            r = actions.act(self.client, "suspend_job", job_id=16426,
                            unit=4912, state=state)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(r.detail.get("already_gone"))

    def test_resume_of_gone_job_still_fails_with_evidence(self):
        # Resume is excluded: a vanished job cannot be resumed,
        # so its purpose is NOT achieved — evidence or not, it
        # fails closed.
        state = self._tick_start_state(16426)
        r = actions.act(self.client, "resume_job", job_id=16426,
                        unit=4912, state=state)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_model_supplied_known_jobs_are_ignored(self):
        # A caller cannot forge the evidence: act() derives it
        # from state, never from kwargs — a smuggled
        # known_jobs with no state behind it fails closed.
        r = actions.act(self.client, "suspend_job", job_id=16426,
                        unit=4912,
                        known_jobs=frozenset({16426}))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")


class TestSuspendStaleRaceVG32(unittest.TestCase):
    """VG-32 residual: the job-gone stale shape was reclassified
    already-gone, but the moved-on shape (job still listed,
    dwarf idle or on a new job — live decisions 1610 GatherPlants
    #5776, 1863 #5784) still failed as a plain precondition and
    poisoned the eat-suspend goal with 180 s backoff. With
    tick-start evidence the dwarf WAS on the named job at
    collect (units.citizens[].job.id — the field the suspend
    rules derive from), the failure carries detail stale_race
    so the planner skips backoff/loop-detector. Without that
    evidence (hallucinated pairing, no state, malformed units)
    it fails closed with no flag."""

    def setUp(self):
        self.game = FakeGame()
        self.game.jobs = [
            {"id": 5776, "type": "GatherPlants",
             "pos": [150, 30, 175], "suspend": False}]
        self.game.citizens[0]["job"] = {
            "type": "GatherPlants", "id": 5776,
            "pos": [150, 30, 175]}
        self.client = _run_with_fake(self, self.game)

    def _state(self):
        # Tick-start collect: citizen 1 on job 5776, job listed.
        return {"jobs": {"list": [dict(self.game.jobs[0])]},
                "units": {"citizens": [
                    {"id": 1, "job": {"type": "GatherPlants",
                                      "id": 5776,
                                      "pos": [150, 30, 175]}}]}}

    def test_moved_to_new_job_with_evidence_is_stale_race(self):
        state = self._state()
        self.game.citizens[0]["job"] = {
            "type": "GatherPlants", "id": 5784,
            "pos": [151, 30, 175]}
        r = actions.act(self.client, "suspend_job", job_id=5776,
                        unit=1, state=state)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("VG-26 race", r.reason)
        self.assertTrue(r.detail.get("stale_race"))
        self.assertEqual(r.detail.get("current_job_id"), 5784)
        self.assertFalse(self.game.jobs[0]["suspend"])

    def test_idle_with_evidence_is_stale_race(self):
        state = self._state()
        self.game.citizens[0]["job"] = None
        r = actions.act(self.client, "suspend_job", job_id=5776,
                        unit=1, state=state)
        self.assertFalse(r.ok)
        self.assertTrue(r.detail.get("stale_race"))
        self.assertIsNone(r.detail.get("current_job_id"))

    def test_moved_on_without_evidence_has_no_flag(self):
        # No state: a direct caller / hallucinated pairing must
        # not earn the exemption.
        self.game.citizens[0]["job"] = None
        r = actions.act(self.client, "suspend_job", job_id=5776,
                        unit=1)
        self.assertFalse(r.ok)
        self.assertNotIn("stale_race", r.detail)

    def test_wrong_pairing_in_state_has_no_flag(self):
        # State shows a DIFFERENT citizen on the job: the named
        # pairing was never true at collect.
        state = self._state()
        state["units"]["citizens"][0]["id"] = 2
        self.game.citizens[0]["job"] = None
        r = actions.act(self.client, "suspend_job", job_id=5776,
                        unit=1, state=state)
        self.assertFalse(r.ok)
        self.assertNotIn("stale_race", r.detail)

    def test_malformed_state_units_have_no_flag(self):
        for bad in (None, "nope", {"citizens": "nope"},
                    {"citizens": [{"id": "1", "job": {"id": 5776}}]},
                    {"citizens": [{"id": 1, "job": {"id": "5776"}}]},
                    {"citizens": [{"id": True,
                                   "job": {"id": 5776}}]},
                    {"citizens": [{"id": 1, "job": None}]}):
            with self.subTest(bad=bad):
                state = self._state()
                state["units"] = bad
                self.game.citizens[0]["job"] = None
                r = actions.act(self.client, "suspend_job",
                                job_id=5776, unit=1, state=state)
                self.assertFalse(r.ok)
                self.assertNotIn("stale_race", r.detail)

    def test_citizen_gone_with_evidence_has_no_flag(self):
        # Gone/dead is not a proven moved-on race.
        state = self._state()
        self.game.citizens = [self.game.citizens[1]]
        r = actions.act(self.client, "suspend_job", job_id=5776,
                        unit=1, state=state)
        self.assertFalse(r.ok)
        self.assertNotIn("stale_race", r.detail)

    def test_model_supplied_known_unit_jobs_ignored(self):
        self.game.citizens[0]["job"] = None
        r = actions.act(self.client, "suspend_job", job_id=5776,
                        unit=1,
                        known_unit_jobs=frozenset({(1, 5776)}))
        self.assertFalse(r.ok)
        self.assertNotIn("stale_race", r.detail)


class TestSetItemForbidden(unittest.TestCase):
    """VG-35b: set_item_forbidden sets/clears item.flags.forbid
    in place, with the helper's read-back as the verification
    (the observe items section is aggregate by-type counts and
    cannot name one item, so there is no Python-side re-read).
    Loose items are the Udibendok ones from the trigger design
    doc: armor at (71,78,50), shoes at (92,93,49), a forbidden
    seeds item at (106,70,50)."""

    def setUp(self):
        self.game = FakeGame()
        self.game.items = [
            {"id": 101, "type": "ARMOR", "forbid": False,
             "in_play": True, "pos": [71, 78, 50]},
            {"id": 102, "type": "SHOES", "forbid": False,
             "in_play": True, "pos": [92, 93, 49]},
            {"id": 103, "type": "SEEDS", "forbid": True,
             "in_play": True, "pos": [106, 70, 50]},
            # Trader-held: exists, but outside the in-play set.
            {"id": 104, "type": "BAR", "forbid": False,
             "in_play": False, "pos": [0, 0, 0]},
        ]
        self.client = _run_with_fake(self, self.game)

    def _item(self, item_id):
        return next(it for it in self.game.items
                    if it["id"] == item_id)

    def test_forbid_sets_flag_and_verifies(self):
        r = actions.set_item_forbidden(self.client, 101)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(self._item(101)["forbid"])
        self.assertEqual(r.before, {"forbidden": False})
        self.assertEqual(r.after, {"forbidden": True})
        self.assertEqual(r.detail["item_id"], 101)
        self.assertEqual(r.detail["item_type"], "ARMOR")
        self.assertEqual(r.detail["pos"], [71, 78, 50])
        self.assertIn(("act_item_forbid.lua",
                       {"item_id": 101, "enable": True}),
                      self.game.calls)

    def test_unforbid_clears_flag(self):
        r = actions.set_item_forbidden(self.client, 103,
                                       enable=False)
        self.assertTrue(r.ok, r.reason)
        self.assertFalse(self._item(103)["forbid"])
        self.assertEqual(r.before, {"forbidden": True})
        self.assertEqual(r.after, {"forbidden": False})

    def test_forbid_is_idempotent(self):
        r = actions.set_item_forbidden(self.client, 103)
        self.assertTrue(r.ok, r.reason)
        self.assertTrue(self._item(103)["forbid"])
        self.assertTrue(r.detail["already"])
        self.assertIn("already so", r.reason)

    def test_unforbid_is_idempotent(self):
        r = actions.set_item_forbidden(self.client, 101,
                                       enable=False)
        self.assertTrue(r.ok, r.reason)
        self.assertFalse(self._item(101)["forbid"])
        self.assertTrue(r.detail["already"])

    def test_forbid_missing_item_is_precondition(self):
        r = actions.act(self.client, "set_item_forbidden",
                        item_id=9999)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("9999", r.reason)
        self.assertIn(("act_item_forbid.lua",
                       {"item_id": 9999, "enable": True}),
                      self.game.calls)

    def test_forbid_not_in_play_is_precondition(self):
        r = actions.act(self.client, "set_item_forbidden",
                        item_id=104)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("not in play", r.reason)
        self.assertFalse(self._item(104)["forbid"])

    def test_helper_ok_but_flag_unset_is_verification(self):
        # The helper claimed ok but its own reported flag reads
        # unmoved: the action's check on the returned flag must
        # fail it, never report a forbid that did not happen.
        # There is no independent re-read for items, so this is
        # the only net for a lying helper.
        self.game.forbid_noop = True
        r = actions.set_item_forbidden(self.client, 101)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")
        self.assertFalse(self._item(101)["forbid"])

    # Malformed-input tables: every row must fail closed as a
    # precondition through act(), never raise, never touch the
    # game (the helper is never called for a type failure).
    def test_malformed_item_ids(self):
        for bad in ("101", True, False, -1, 1.5, None, [101]):
            with self.subTest(bad=bad):
                before = [dict(it) for it in self.game.items]
                r = actions.act(self.client, "set_item_forbidden",
                                item_id=bad)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
                self.assertEqual(self.game.items, before)
                self.assertNotIn(
                    ("act_item_forbid.lua",
                     {"item_id": bad, "enable": True}),
                    self.game.calls)

    def test_missing_item_id_zero_is_precondition(self):
        # 0 passes the type check (a real fort could hold item
        # #0) but this fake has no such item, so the helper
        # refuses it as a precondition — the same shape as the
        # suspend_job table's 0 row.
        r = actions.act(self.client, "set_item_forbidden",
                        item_id=0)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertIn("0", r.reason)

    def test_malformed_enable_values(self):
        for bad in ("yes", 1, 0, None, [True]):
            with self.subTest(bad=bad):
                r = actions.act(self.client, "set_item_forbidden",
                                item_id=101, enable=bad)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
                self.assertFalse(self._item(101)["forbid"])
                self.assertNotIn(
                    ("act_item_forbid.lua",
                     {"item_id": 101, "enable": bad}),
                    self.game.calls)

    def test_action_is_registered(self):
        self.assertIn("set_item_forbidden", actions.ACTIONS)


class TestCreateBurrow(unittest.TestCase):
    """R2-15: create_burrow creates a burrow over one rect with
    the UI-copied defaults, assigns the named citizens, and
    verifies by re-reading the burrows section. The fake game
    mirrors the real helper's duplicate-name and non-citizen
    refusals; the rect itself is validated Python-side."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_create_assigns_tiles_and_units(self):
        r = actions.act(self.client, "create_burrow",
                        burrow_name="Shelter",
                        rect=(90, 88, 42, 92, 90, 42),
                        citizen_ids=[1])
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["tiles"], 9)
        self.assertEqual(r.detail["burrow_id"], 0)
        self.assertEqual(r.after["burrow"]["units"], [1])
        self.assertEqual(r.after["burrow"]["tiles"], 9)
        self.assertEqual(r.after["burrow"]["fg_color"], 11)
        self.assertEqual(r.after["burrow"]["tile"], 43)
        self.assertIn(("act_burrow.lua",
                       {"name": "Shelter", "x0": 90, "y0": 88,
                        "z0": 42, "x1": 92, "y1": 90, "z1": 42,
                        "limit_workshops": False,
                        "citizen_ids": [1]}),
                      self.game.calls)

    def test_create_assign_all_citizens(self):
        r = actions.act(self.client, "create_burrow",
                        burrow_name="Shelter",
                        rect=(90, 88, 42, 91, 89, 42),
                        assign_all_citizens=True)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["citizen_ids"], [1, 2])
        self.assertEqual(r.after["burrow"]["units"], [1, 2])

    def test_create_duplicate_name_refuses(self):
        r = actions.act(self.client, "create_burrow",
                        burrow_name="Shelter",
                        rect=(90, 88, 42, 91, 89, 42))
        self.assertTrue(r.ok, r.reason)
        r2 = actions.act(self.client, "create_burrow",
                         burrow_name="Shelter",
                         rect=(90, 88, 42, 91, 89, 42))
        self.assertFalse(r2.ok)
        self.assertEqual(r2.error_kind, "precondition")
        self.assertEqual(len(self.game.burrows), 1)

    def test_create_non_citizen_refuses(self):
        r = actions.act(self.client, "create_burrow",
                        burrow_name="Shelter",
                        rect=(90, 88, 42, 91, 89, 42),
                        citizen_ids=[999])
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.burrows, [])

    def test_create_bad_rect_refuses_before_any_call(self):
        for bad in ((92, 88, 42, 90, 90, 42),
                    (90, 88, 42, 92, 90, 43),
                    (90, 88, 42, 92, 90)):
            with self.subTest(bad=bad):
                r = actions.act(self.client, "create_burrow",
                                burrow_name="Shelter", rect=bad)
                self.assertFalse(r.ok)
                self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.burrows, [])
        self.assertNotIn("act_burrow.lua",
                         [c[0] for c in self.game.calls])

    def test_create_both_assignment_modes_refuses(self):
        r = actions.act(self.client, "create_burrow",
                        burrow_name="Shelter",
                        rect=(90, 88, 42, 91, 89, 42),
                        citizen_ids=[1], assign_all_citizens=True)
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.burrows, [])

    def test_action_is_registered(self):
        self.assertIn("create_burrow", actions.ACTIONS)


class TestRetargetBurrow(unittest.TestCase):
    """Shelter-sealing: a surface Shelter burrow is moved
    underground in place (same id/units), verified by bbox."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        r = actions.act(self.client, "create_burrow",
                        burrow_name="Shelter",
                        rect=(80, 80, 42, 104, 104, 42),
                        citizen_ids=[1])
        self.assertTrue(r.ok, r.reason)

    def test_retarget_moves_tiles_keeps_id_and_units(self):
        r = actions.act(self.client, "retarget_burrow",
                        burrow_name="Shelter",
                        rect=(98, 95, 41, 100, 97, 41))
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["tiles"], 9)
        self.assertEqual(r.detail["cleared"], 625)
        self.assertEqual(r.after["burrow"]["id"], 0)
        self.assertEqual(r.after["burrow"]["units"], [1])
        self.assertEqual(r.after["burrow"]["bbox"],
                         [98, 95, 41, 100, 97, 41])

    def test_retarget_missing_burrow_refuses(self):
        r = actions.act(self.client, "retarget_burrow",
                        burrow_name="Nope",
                        rect=(98, 95, 41, 100, 97, 41))
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

    def test_retarget_bad_rect_refuses(self):
        for bad in ((100, 95, 41, 98, 97, 41),
                    (98, 95, 41, 100, 97, 42), (98, 95, 41)):
            r = actions.act(self.client, "retarget_burrow",
                            burrow_name="Shelter", rect=bad)
            self.assertFalse(r.ok, bad)
            self.assertEqual(r.error_kind, "precondition")

    def test_action_is_registered(self):
        self.assertIn("retarget_burrow", actions.ACTIONS)


class TestBuildWall(unittest.TestCase):
    """Shelter-sealing: constructed wall closes an open
    doorway flank; verified by tile shape, idempotent."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_build_wall_places_and_verifies(self):
        r = actions.act(self.client, "build_wall",
                        pos=(96, 96, 174))
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["shape"], "ConstructedPillar")
        r2 = actions.act(self.client, "build_wall",
                         pos=(96, 96, 174))
        self.assertTrue(r2.ok, r2.reason)
        self.assertTrue(r2.detail["already"])

    def test_build_wall_bad_pos_refuses(self):
        for bad in ((96, 96), ("x", 96, 174), (96, 96, True)):
            r = actions.act(self.client, "build_wall", pos=bad)
            self.assertFalse(r.ok, bad)

    def test_remove_wall_roundtrip_and_noop(self):
        r = actions.act(self.client, "build_wall",
                        pos=(97, 95, 174))
        self.assertTrue(r.ok, r.reason)
        r = actions.act(self.client, "remove_wall",
                        pos=(97, 95, 174))
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.after["shape"], "Floor")
        r2 = actions.act(self.client, "remove_wall",
                         pos=(97, 95, 174))
        self.assertTrue(r2.ok, r2.reason)
        self.assertTrue(r2.detail["already"])
        for bad in ((97, 95), ("x", 95, 174)):
            r = actions.act(self.client, "remove_wall", pos=bad)
            self.assertFalse(r.ok, bad)

    def test_action_is_registered(self):
        self.assertIn("build_wall", actions.ACTIONS)
        self.assertIn("remove_wall", actions.ACTIONS)


class TestSetCivilianAlert(unittest.TestCase):
    """R2-15: set_civilian_alert raises the alert on a burrow
    (all civilians restricted to it) and lowers it back to
    Inactive, verified by re-reading the burrows section."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)
        r = actions.act(self.client, "create_burrow",
                        burrow_name="Shelter",
                        rect=(90, 88, 42, 91, 89, 42))
        self.assertTrue(r.ok, r.reason)

    def test_raise_and_lower_roundtrip(self):
        r = actions.act(self.client, "set_civilian_alert",
                        burrow_name="Shelter")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["mode"], "raise")
        self.assertEqual(r.after["civ_alert_idx"], 2)
        self.assertEqual(r.after["alert"], "Shelter Alert")
        r2 = actions.act(self.client, "set_civilian_alert",
                         burrow_name=None)
        self.assertTrue(r2.ok, r2.reason)
        self.assertEqual(r2.after["civ_alert_idx"], 0)
        self.assertEqual(r2.after["alert"], "Inactive")

    def test_raise_reuses_the_alert_entry(self):
        actions.act(self.client, "set_civilian_alert",
                    burrow_name="Shelter")
        actions.act(self.client, "set_civilian_alert",
                    burrow_name=None)
        actions.act(self.client, "set_civilian_alert",
                    burrow_name="Shelter")
        self.assertEqual(len(self.game.alerts), 3)
        self.assertEqual(self.game.next_alert_id, 3)

    def test_raise_unknown_burrow_refuses(self):
        r = actions.act(self.client, "set_civilian_alert",
                        burrow_name="NO-SUCH-BURROW")
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")
        self.assertEqual(self.game.civ_alert_idx, 0)

    def test_action_is_registered(self):
        self.assertIn("set_civilian_alert", actions.ACTIONS)


class TestSetPausedSpaceFallback(unittest.TestCase):
    """VG-36d: every set_paused Space-fallback firing is logged (one
    daemon-log line) and counted, so a keypress injected into a
    dialog is visible instead of silent."""

    def test_fallback_fires_once_logged_and_counted(self):
        # SetPauseState never sticks in this stub, but one Space
        # keypress (down + up) toggles the pause flag, so the
        # retry sticks: exactly one fallback, one log line, and
        # the call returns the wanted state.
        client = _PauseToggleClient(paused=True)
        before = actions.space_fallback_count()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = actions.set_paused(client, False)
        self.assertFalse(result)
        self.assertEqual(actions.space_fallback_count(), before + 1)
        self.assertIn("Space fallback fired", buf.getvalue())
        self.assertIn("wanted False", buf.getvalue())
        self.assertEqual(client.calls.count("PassKeyboardEvent"), 2)

    def test_no_fallback_when_set_sticks(self):
        # When SetPauseState sticks first time, there is no log
        # line and the counter does not move.
        client = _PauseStickyClient(paused=True)
        before = actions.space_fallback_count()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = actions.set_paused(client, False)
        self.assertFalse(result)
        self.assertEqual(actions.space_fallback_count(), before)
        self.assertNotIn("Space fallback", buf.getvalue())

    def test_no_space_when_send_space_false(self):
        # VG-42: the dialog path passes send_space=False. A flag
        # that will not stick fails loudly (_Fail, "did not
        # stick") instead of sending Space — in BOTH directions
        # (the restore unpause is the dangerous one: a
        # force-pause textviewer is exactly where
        # SetPauseState(False) is known not to stick). No
        # PassKeyboardEvent, no counter move, and the log line
        # names the suppression so the live log shows the hole
        # stayed closed.
        for wanted in (False, True):
            client = _PauseToggleClient(paused=not wanted)
            before = actions.space_fallback_count()
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaises(actions._Fail) as caught:
                    actions.set_paused(client, wanted,
                                       send_space=False)
            self.assertIn("did not stick", str(caught.exception))
            self.assertIn("Space fallback disabled",
                          str(caught.exception))
            self.assertEqual(actions.space_fallback_count(), before)
            self.assertEqual(client.calls.count("PassKeyboardEvent"),
                             0)
            self.assertIn("Space fallback suppressed", buf.getvalue())

    def test_send_space_defaults_true(self):
        # VG-42: the default is True — every existing caller
        # keeps the Space recovery unless it opts out. Pinned
        # both as the signature default and behaviourally (the
        # toggle client only sticks after one Space).
        import inspect

        param = inspect.signature(actions.set_paused).parameters[
            "send_space"]
        self.assertIs(param.default, True)
        client = _PauseToggleClient(paused=True)
        before = actions.space_fallback_count()
        result = actions.set_paused(client, False)
        self.assertFalse(result)
        self.assertEqual(actions.space_fallback_count(), before + 1)
        self.assertEqual(client.calls.count("PassKeyboardEvent"), 2)

    def test_transport_error_reraised_when_send_space_false(self):
        # VG-42: when the first attempt itself raises (the game
        # is dead), a no-keypress caller gets the real error,
        # not a verification failure masking it — and no Space
        # is sent at a dead connection.
        client = _PauseDeadClient()
        before = actions.space_fallback_count()
        with self.assertRaises(TransportError):
            actions.set_paused(client, False, send_space=False)
        self.assertEqual(actions.space_fallback_count(), before)
        self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)


class TestUnpauseWithGuard(unittest.TestCase):
    """2026-12-05: the burst unpause recovers the post-load flake
    behind the VG-46 guard — never a blind Space.

    Live cause: a pristine load (PAUSE_ON_LOAD:YES) left
    SetPauseState(False) not sticking inside task:brew's completion
    wait, and the task died as an HTTP 502 "handler failed at the
    transport" while the game and RPC were healthy (affordance Arm B
    tick 1; the same flake failed build_workshop in Arm A). Space is
    the proven recovery, but an in-dwarfmode announcement popup
    keeps the focus on the map, so the guard (focus + reports +
    clock) decides — the same one the daemon's tick-end retry uses.
    """

    _ALLOWED = {"allowed": True, "blocked": None,
                "focus": "dwarfmode/Default", "reports_empty": True,
                "newest_age": None, "now": (333, 38790)}
    _BLOCKED = {"allowed": False, "blocked": "focus",
                "focus": "dwarfmode/UnitList", "reports_empty": None,
                "newest_age": None, "now": None}
    _FRESH = {"allowed": False, "blocked": "fresh-announcement",
              "focus": "dwarfmode/Default", "reports_empty": False,
              "newest_age": 5, "now": (333, 38790)}

    def _fail_then_stick(self):
        """set_paused raises the load-flake _Fail once, then sticks."""
        calls = []

        def fake_set(c, paused, send_space=True):
            calls.append((paused, send_space))
            if len(calls) == 1:
                raise actions._Fail(
                    "verification",
                    "pause flag did not stick: wanted False, got True")

        return calls, fake_set

    def test_space_fires_only_with_the_guard_allowed(self):
        client = _PauseToggleClient(paused=True)
        before = actions.space_fallback_count()
        buf = io.StringIO()
        with mock.patch("dfagent_harness.announcement_popup."
                        "space_recovery_guard",
                        return_value=self._ALLOWED), \
                contextlib.redirect_stdout(buf):
            actions.unpause_with_guard(client)
        self.assertFalse(actions.get_paused(client))
        self.assertEqual(actions.space_fallback_count(), before + 1)
        self.assertEqual(client.calls.count("PassKeyboardEvent"), 2)
        self.assertIn("Space recovery allowed", buf.getvalue())

    def test_blocked_guard_keeps_the_loud_failure_and_sends_no_space(self):
        client = _PauseToggleClient(paused=True)
        before = actions.space_fallback_count()
        with mock.patch("dfagent_harness.announcement_popup."
                        "space_recovery_guard",
                        return_value=self._BLOCKED):
            with self.assertRaises(actions._Fail) as caught:
                actions.unpause_with_guard(client)
        self.assertIn("did not stick", str(caught.exception))
        self.assertEqual(actions.space_fallback_count(), before)
        self.assertEqual(client.calls.count("PassKeyboardEvent"), 0)

    def test_wait_completes_after_a_load_flake(self):
        # The live shape end to end: every burst unpause needs the
        # recovery, the guard allows it, and the wait finishes
        # instead of raising _Fail.
        client = _PauseLoadFlakeClient(paused=True)
        values = [None, "done"]
        with mock.patch("dfagent_harness.announcement_popup."
                        "space_recovery_guard",
                        return_value=self._ALLOWED):
            result = actions._wait_for_paused(
                client, lambda: values.pop(0),
                timeout=30.0, burst=0.01)
        self.assertEqual(result, "done")
        # One recovered burst (down + up), then the re-pause sticks.
        self.assertEqual(
            client.calls.count("PassKeyboardEvent"), 2)

    def test_wait_still_fails_loudly_when_the_guard_blocks(self):
        client = _PauseLoadFlakeClient(paused=True)
        before = actions.space_fallback_count()
        with mock.patch("dfagent_harness.announcement_popup."
                        "space_recovery_guard",
                        return_value=self._BLOCKED):
            with self.assertRaises(actions._Fail):
                actions._wait_for_paused(
                    client, lambda: None,
                    timeout=30.0, burst=0.01)
        self.assertEqual(actions.space_fallback_count(), before)

    def test_fresh_announcement_is_resolved_by_the_installed_resolver(self):
        client = mock.Mock()
        calls, fake_set = self._fail_then_stick()
        resolver = mock.Mock(return_value=True)
        with mock.patch.object(actions, "set_paused",
                               side_effect=fake_set), \
                mock.patch("dfagent_harness.announcement_popup."
                           "space_recovery_guard",
                           return_value=self._FRESH), \
                actions.popup_resolver(resolver):
            actions.unpause_with_guard(client)
        resolver.assert_called_once_with()
        # The retry is the plain no-keypress unpause, once.
        self.assertEqual(calls, [(False, False), (False, False)])

    def test_fresh_announcement_without_a_resolver_still_raises(self):
        client = mock.Mock()
        calls, fake_set = self._fail_then_stick()
        with mock.patch.object(actions, "set_paused",
                               side_effect=fake_set), \
                mock.patch("dfagent_harness.announcement_popup."
                           "space_recovery_guard",
                           return_value=self._FRESH):
            with self.assertRaises(actions._Fail):
                actions.unpause_with_guard(client)
        self.assertEqual(len(calls), 1)

    def test_fresh_announcement_resolver_refusal_still_raises(self):
        client = mock.Mock()
        calls, fake_set = self._fail_then_stick()
        resolver = mock.Mock(return_value=False)
        with mock.patch.object(actions, "set_paused",
                               side_effect=fake_set), \
                mock.patch("dfagent_harness.announcement_popup."
                           "space_recovery_guard",
                           return_value=self._FRESH), \
                actions.popup_resolver(resolver):
            with self.assertRaises(actions._Fail):
                actions.unpause_with_guard(client)
        resolver.assert_called_once_with()
        self.assertEqual(len(calls), 1)

    def test_fresh_announcement_resolver_error_still_raises(self):
        client = mock.Mock()
        calls, fake_set = self._fail_then_stick()
        resolver = mock.Mock(side_effect=RuntimeError("journal down"))
        with mock.patch.object(actions, "set_paused",
                               side_effect=fake_set), \
                mock.patch("dfagent_harness.announcement_popup."
                           "space_recovery_guard",
                           return_value=self._FRESH), \
                actions.popup_resolver(resolver):
            with self.assertRaises(actions._Fail):
                actions.unpause_with_guard(client)
        resolver.assert_called_once_with()

    def test_non_fresh_block_never_calls_the_resolver(self):
        client = mock.Mock()
        calls, fake_set = self._fail_then_stick()
        resolver = mock.Mock(return_value=True)
        with mock.patch.object(actions, "set_paused",
                               side_effect=fake_set), \
                mock.patch("dfagent_harness.announcement_popup."
                           "space_recovery_guard",
                           return_value=self._BLOCKED), \
                actions.popup_resolver(resolver):
            with self.assertRaises(actions._Fail):
                actions.unpause_with_guard(client)
        resolver.assert_not_called()

    def test_wait_recovers_from_a_fresh_announcement_popup(self):
        client = _FreshAnnouncementClient()

        def resolve():
            client.popup_up = False
            return True

        values = [None, "done"]
        with mock.patch("dfagent_harness.announcement_popup."
                        "space_recovery_guard",
                        return_value=self._FRESH), \
                actions.popup_resolver(resolve):
            result = actions._wait_for_paused(
                client, lambda: values.pop(0),
                timeout=30.0, burst=0.01)
        self.assertEqual(result, "done")
        self.assertFalse(client.popup_up)

    def test_resolver_scope_is_reset(self):
        self.assertIsNone(actions._POPUP_RESOLVER.get())
        resolver = lambda: True  # noqa: E731 - identity only
        with actions.popup_resolver(resolver):
            self.assertIs(actions._POPUP_RESOLVER.get(), resolver)
        self.assertIsNone(actions._POPUP_RESOLVER.get())


class _FreshAnnouncementClient:
    """A fresh announcement popup force-pauses: SetPauseState(False)
    does not stick while the popup is up; the installed resolver
    clears it (popup_up=False), after which the flag sticks."""

    def __init__(self):
        self.paused = True
        self.popup_up = True
        self.calls = []

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "GetPauseState":
            return _SingleBool(self.paused), ""
        if method == "SetPauseState":
            value = getattr(msg, "Value", None)
            if value is True:
                self.paused = True
            elif not self.popup_up:
                self.paused = False
            return None, ""
        raise AssertionError(f"unexpected RPC {method!r}")


class _PauseLoadFlakeClient:
    """Stub of the live post-load flake: SetPauseState(False) never
    sticks (SetPauseState(True) does — pausing a paused game always
    sticks), and EVERY Space keypress toggles the flag, as the real
    game does (down + up is one toggle). The single-toggle
    _PauseToggleClient below cannot model a wait's repeated bursts."""

    def __init__(self, paused=True):
        self.paused = paused
        self.calls = []

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "GetPauseState":
            return _SingleBool(self.paused), ""
        if method == "SetPauseState":
            if getattr(msg, "Value", None) is True:
                self.paused = True
            return None, ""
        if method == "PassKeyboardEvent":
            if getattr(msg, "type", None) == 2:
                self.paused = not self.paused
            return None, ""
        raise AssertionError(f"unexpected RPC {method!r}")


class _PauseToggleClient:
    """Stub DFHackClient where SetPauseState never sticks and one
    Space keypress toggles the pause flag (the real game's
    behaviour: down + up is one toggle)."""

    def __init__(self, paused=True):
        self.paused = paused
        self.calls = []
        self._space_sent = False

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "GetPauseState":
            return _SingleBool(self.paused), ""
        if method == "SetPauseState":
            return None, ""
        if method == "PassKeyboardEvent":
            if not self._space_sent:
                self._space_sent = True
                self.paused = not self.paused
            return None, ""
        raise AssertionError(f"unexpected RPC {method!r}")


class _PauseDeadClient:
    """Stub DFHackClient whose SetPauseState raises TransportError
    (the game is dead): the error must propagate unmasked, and no
    keypress may be sent at a dead connection."""

    def __init__(self):
        self.calls = []

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "SetPauseState":
            raise TransportError("connection closed by server")
        if method == "GetPauseState":
            return _SingleBool(True), ""
        raise AssertionError(f"unexpected RPC {method!r}")


class _PauseStickyClient:
    """Stub DFHackClient where SetPauseState sticks first time."""

    def __init__(self, paused=True):
        self.paused = paused
        self.calls = []

    def call(self, method, msg, output_cls=None, **kwargs):
        self.calls.append(method)
        if method == "GetPauseState":
            return _SingleBool(self.paused), ""
        if method == "SetPauseState":
            self.paused = bool(msg.Value)
            return None, ""
        raise AssertionError(f"unexpected RPC {method!r}")


if __name__ == "__main__":
    unittest.main()


class TestCreateStockpileSettings(unittest.TestCase):
    """VG-35 attempt 5: a flag-only stockpile accepts nothing
    (zero StoreItemInStockpile jobs in 2000+ ticks live
    2026-12-12); create_stockpile must populate the category
    sub-vectors and fail verification when it did not."""

    def setUp(self):
        self.game = FakeGame()
        self.client = _run_with_fake(self, self.game)

    def test_populated_settings_verify_ok(self):
        r = actions.create_stockpile(self.client, "wood",
                                     (95, 82, 176))
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.detail["settings_populated"],
                         ["wood.mats"])
        self.assertEqual(r.detail["vector_size"], 922)

    def test_flag_only_is_verification_failure(self):
        self.game.stockpile_no_populate = True
        r = actions.act(self.client, "create_stockpile",
                        category="wood", pos=[95, 82, 176])
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "verification")
        self.assertIn("accepts nothing", r.reason)

    def test_unknown_category_is_precondition(self):
        r = actions.act(self.client, "create_stockpile",
                        category="bogus", pos=[95, 82, 176])
        self.assertFalse(r.ok)
        self.assertEqual(r.error_kind, "precondition")

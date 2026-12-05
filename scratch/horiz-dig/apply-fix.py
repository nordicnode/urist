#!/usr/bin/env python3
"""Apply the horizontal-surface-dig-vanishing fix to the worktree.
Exact-match replacements; asserts each old string occurs once.
Run on Mikey's machine from the worktree root.
"""
import sys
from pathlib import Path

W = Path("/home/mikey/urist-worktrees/horizontal-surface-dig-vanishing")


def edit(rel, old, new):
    p = W / rel
    s = p.read_text()
    n = s.count(old)
    if n == 0 and s.count(new) >= 1:
        print(f"already applied, skip {rel}")
        return
    assert n == 1, f"{rel}: old text occurs {n}x (want 1): {old[:80]!r}"
    p.write_text(s.replace(old, new))
    print(f"edited {rel}")


# --- 1. column.lua: tree trunks read as class "tree", not "stone" ---
edit("src/dfagent_harness/lua/column.lua",
     """-- Classes: soil, stone, mineral, aquifer (solid + water_table bit),
-- water, magma, floor, passage (ramp/stair), air, plant. Each run
""",
     """-- Classes: soil, stone, mineral, aquifer (solid + water_table bit),
-- water, magma, floor, passage (ramp/stair), air, plant, tree. A
-- tree trunk (tiletype TreeTrunk*, material TREE) has WALL shape,
-- so without the tree class it reads as "stone" — and a dig
-- designation on it vanishes into a FellTree job instead of a Dig
-- job (horizontal-surface-dig-vanishing, 2026-12-05). Each run
""")
edit("src/dfagent_harness/lua/column.lua",
     """    if info.solid then
      if d.water_table then return 'aquifer', 0, hidden end
      if info.mat == 'MINERAL' then return 'mineral', 0, hidden end
      if info.mat == 'SOIL' then return 'soil', 0, hidden end
      return 'stone', 0, hidden
    end
""",
     """    if info.solid then
      if d.water_table then return 'aquifer', 0, hidden end
      if info.mat == 'MINERAL' then return 'mineral', 0, hidden end
      if info.mat == 'SOIL' then return 'soil', 0, hidden end
      -- A tree trunk is solid WALL shape with TREE material: it
      -- is a tree, not stone (see the header note).
      if info.mat == 'TREE' then return 'tree', 0, hidden end
      return 'stone', 0, hidden
    end
""")

# --- 2. column.py: name the tree trunk in words ---
edit("src/dfagent_harness/column.py",
     """        elif cls == "plant":
            parts.append(f"plants {span}")
""",
     """        elif cls == "plant":
            parts.append(f"plants {span}")
        elif cls == "tree":
            parts.append(f"tree trunk {span}")
""")
edit("src/dfagent_harness/column.py",
     """              "hidden (unrevealed)": "hidden (unrevealed) rock",
              "plant": "plants", "open sky": "open sky"}
""",
     """              "hidden (unrevealed)": "hidden (unrevealed) rock",
              "plant": "plants", "tree": "tree trunk",
              "open sky": "open sky"}
""")

# --- 3. digging.py: gate refusal for tree-trunk tiles ---
edit("src/dfagent_harness/digging.py",
     """    ``buildings`` is the state's buildings list (rects with
    type/id): a tile a building stands on is refused — the game
    cancels the dig there ("Inappropriate dig square"). None
    means the check has no building data and does not refuse on
    that ground (the claim watch is then the backstop).
    \"\"\"
""",
     """    ``buildings`` is the state's buildings list (rects with
    type/id): a tile a building stands on is refused — the game
    cancels the dig there ("Inappropriate dig square"). None
    means the check has no building data and does not refuse on
    that ground (the claim watch is then the backstop).

    Tree trunk (2026-12-05, horizontal-surface-dig-vanishing):
    a tile whose class is "tree" (a TreeTrunk* tiletype, WALL
    shape, TREE material) is refused for every mode — the game
    never turns a dig designation there into a Dig job (it drops
    the designation and queues a FellTree chop job instead), so
    the gate refuses it naming the tree. The §7.2 / §7.3 checks
    below are untouched: a non-tree tile reaches them exactly
    as before.
    \"\"\"
""")
edit("src/dfagent_harness/digging.py",
     """    hazards: list[str] = []
    detail: dict[str, Any] = {"tile_class": _class_at(col, z)}
    # -- hazards: what the dig hits ----------------------------------
""",
     """    hazards: list[str] = []
    detail: dict[str, Any] = {"tile_class": _class_at(col, z)}
    # Tree trunk, not stone (horizontal-surface-dig-vanishing,
    # 2026-12-05, live on Udibendok): a tree trunk reads as WALL
    # shape, so the column used to call it "stone" and the gate
    # passed a dig on it — and the game dropped the designation
    # within a tick of unpausing, queuing a FellTree chop job at
    # the tile instead (no Dig job, no cancel announcement; 7
    # instances, while the underground horizontal dig at
    # (8,87,49) carved normally). Refuse at the gate, naming the
    # tree, before the hazards / §7.2 sections — a non-tree tile
    # reaches them exactly as before.
    if detail["tile_class"] == "tree":
        reason = (f"tile (x{x}, y{y}, z{z}) is a tree trunk, not "
                  "stone — a dig designation on it never becomes "
                  "a Dig job (the game drops it and queues a "
                  "FellTree chop job instead); chop it for wood "
                  "with designate_chop, or dig stone underground")
        return {"ok": False, "reachable": False,
                "hazards": [reason],
                "reason": reason, "detail": detail}
    # -- hazards: what the dig hits ----------------------------------
""")

# --- 4. catalog.py: model-facing guidance ---
edit("src/dfagent_harness/catalog.py",
     """            "A buried-soil down-stair is unreachable: no dwarf can "
            "stand on it, so the game never turns it into a job. "
            "Use dig_to_completion (it checks) or "
            "digging.derive_dig_site for a valid site.",
""",
     """            "A buried-soil down-stair is unreachable: no dwarf can "
            "stand on it, so the game never turns it into a job. "
            "Use dig_to_completion (it checks) or "
            "digging.derive_dig_site for a valid site.",
            "A surface 'stone outcrop' can be a tree trunk, not "
            "stone: a tree-trunk tile (WALL shape, TREE material) "
            "reads as stone, but a dig designation on it vanishes "
            "within a tick and the game queues a chop (FellTree) "
            "job instead — never a Dig job. Do not dig tree "
            "trunks; chop them with designate_chop for wood, or "
            "dig stone underground.",
""")
edit("src/dfagent_harness/catalog.py",
     """            "Digging works (verified live 2026-11-26, f0e8617): "
            "the designation sets the map-block flag and the wait "
            "covers the job type the mode creates.",
""",
     """            "Digging works (verified live 2026-11-26, f0e8617): "
            "the designation sets the map-block flag and the wait "
            "covers the job type the mode creates.",
            "A dig on a tree-trunk tile is refused at the gate "
            "(the tile is a tree, not stone) — chop it, or dig "
            "underground.",
""")

# --- 5. docs/ACTIONS.md: record the finding ---
edit("docs/ACTIONS.md",
     """* **Live evidence:** rect (90,90,41)–(91,91,41) went 0→4 designated
  tiles, then 4→0 on clear; no Dig job spawned while paused.
""",
     """* **Live evidence:** rect (90,90,41)–(91,91,41) went 0→4 designated
  tiles, then 4→0 on clear; no Dig job spawned while paused.
* **Tree trunks are not stone (2026-12-05, Udibendok):** a tree-trunk
  tile (tiletype `TreeTrunk*`, material TREE) has WALL shape, so the
  column used to read it as stone — and a horizontal dig designated
  on one vanished within a tick of unpausing (7 instances: (3,95,50),
  (15,95,50), (18,58,50), (5,101,50), (20,95,50)), with no Dig job
  and no cancel announcement: the game queues a FellTree (chop) job
  at the tile instead. Each futile designation leaves a permanent
  stale FellTree job behind (FellTree jobs never leave the list, see
  below). The dig gate (`check_dig_box`, used by
  `dig_to_completion`) now refuses a dig on a tree-trunk tile naming
  the tree (column.lua reads the trunk as class `"tree"`); chop it
  with `designate_chop` for wood, or dig stone underground (the
  underground horizontal dig at (8,87,49) carved normally).
""")

# --- 6. tests/test_digging.py ---
edit("tests/test_digging.py",
     """def _areas():
""",
     """def _tree_col(x=97, y=97):
    \"\"\"The Udibendok surface tree trunk (live 2026-12-05): open
    sky above, a tree trunk at the surface level (z175-176),
    stone below. The trunk's WALL shape is what the column used
    to read as stone.\"\"\"
    return _col(x, y, [
        {"z0": 177, "z1": 196, "class": "air"},
        {"z0": 175, "z1": 176, "class": "tree"},
        {"z0": 174, "z1": 174, "class": "stone"},
        {"z0": 0, "z1": 173, "class": "stone"},
    ])


def _areas():
""")
edit("tests/test_digging.py",
     """    def test_column_failure_is_not_ok(self):
""",
     """    def test_dig_on_tree_trunk_is_refused(self):
        # Horizontal-surface-dig-vanishing (2026-12-05, live on
        # Udibendok): a tree trunk reads as WALL shape, so the
        # column used to call it stone and the gate passed a dig
        # on it — and the game dropped the designation within a
        # tick, queuing a FellTree job instead of a Dig job.
        out = self._check(_tree_col(), z=175, mode="dig",
                          surface_z=175, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("tree trunk", out["reason"])
        self.assertIn("FellTree", out["reason"])

    def test_down_stair_on_tree_trunk_is_refused(self):
        # Same tile, any mode: the tile is a tree, not a floor.
        out = self._check(_tree_col(), z=175, mode="down-stair",
                          surface_z=175, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("tree trunk", out["reason"])

    def test_ramp_on_tree_trunk_is_refused(self):
        out = self._check(_tree_col(), z=175, mode="ramp",
                          surface_z=175, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("tree trunk", out["reason"])

    def test_column_failure_is_not_ok(self):
""")
edit("tests/test_digging.py",
     """    def test_dig_box_on_wagon_tile_is_refused(self):
""",
     """    def test_dig_box_on_tree_trunk_is_refused(self):
        # The gate refuses the box naming the tree tile; a
        # legitimate down-stair beside it still passes (the
        # existing surface tests).
        with mock.patch.object(digging.column_mod, "read_column",
                               return_value=_tree_col()):
            out = digging.check_dig_box(
                self.client, (97, 97, 175, 97, 97, 175), "dig",
                surface_z=175, entrance=(97, 97))
        self.assertFalse(out["ok"])
        self.assertIn("tree trunk", out["reason"])
        self.assertEqual(out["detail"]["tile"], [97, 97, 175])

    def test_dig_box_tree_neighbour_is_not_open(self):
        # A stone wall whose only same-z neighbour is a tree trunk
        # has no dwarf-standable tile beside it: a trunk is not
        # open space (and not a standable shape).
        wall = _col(97, 97, [
            {"z0": 174, "z1": 174, "class": "stone"},
            {"z0": 0, "z1": 173, "class": "stone"},
        ])
        tree = _tree_col(98, 97)

        def _read(client, x, y):
            return tree if (x, y) == (98, 97) else wall

        with mock.patch.object(digging.column_mod, "read_column",
                               side_effect=_read):
            out = digging.check_dig_box(
                self.client, (97, 97, 174, 97, 97, 174), "dig")
        self.assertFalse(out["ok"])
        self.assertFalse(out["reachable"])
        self.assertIn("no open tile beside it", out["reason"])

    def test_dig_box_on_wagon_tile_is_refused(self):
""")

# --- 7. tests/test_column.py ---
edit("tests/test_column.py",
     """    def test_floor_passage_air_merge(self):
""",
     """    def test_tree_runs_pass_through_unmerged(self):
        # The Udibendok trunk column: sky above, the trunk itself,
        # stone below. "tree" is a class of its own — it neither
        # merges into open space nor counts as stone.
        strata = [
            {"class": "air", "z1": 65, "z0": 52, "max_depth": 0},
            {"class": "tree", "z1": 51, "z0": 50, "max_depth": 0},
            {"class": "stone", "z1": 49, "z0": 0, "max_depth": 0},
        ]
        runs = col.merge_strata(strata, surface_z=50)
        self.assertEqual([r["class"] for r in runs],
                         ["open sky", "tree", "stone"])

    def test_floor_passage_air_merge(self):
""")
edit("tests/test_column.py",
     """    def test_hazards_name_aquifer_and_magma(self):
""",
     """    def test_profile_names_a_tree_trunk(self):
        c = {"x": 3, "y": 95, "z_count": 66, "strata": [
            {"class": "air", "z1": 65, "z0": 52, "max_depth": 0},
            {"class": "tree", "z1": 51, "z0": 50, "max_depth": 0},
            {"class": "stone", "z1": 49, "z0": 49, "max_depth": 0},
            {"class": "soil", "z1": 48, "z0": 0, "max_depth": 0}]}
        d = col.describe_column(c, surface_z=50)
        self.assertIn("tree trunk z51..z50", d["profile"])
        self.assertEqual(d["hazards"], [])

    def test_hazards_name_aquifer_and_magma(self):
""")
edit("tests/test_column.py",
     """    def test_dig_into_the_aquifer(self):
""",
     """    def test_dig_down_words_a_tree_trunk(self):
        c = {"x": 3, "y": 95, "z_count": 66, "strata": [
            {"class": "air", "z1": 65, "z0": 52, "max_depth": 0},
            {"class": "tree", "z1": 51, "z0": 50, "max_depth": 0},
            {"class": "stone", "z1": 49, "z0": 0, "max_depth": 0}]}
        text = col.dig_down(c, 2, 52, 50)
        self.assertIn("tree trunk for 2 levels (z51..z50)", text)

    def test_dig_into_the_aquifer(self):
""")
edit("tests/test_column.py",
     """    def test_no_ground_without_solid(self):
""",
     """    def test_ground_ignores_a_tree_trunk(self):
        # The ground is one above the top SOLID run (stone at
        # z49), not above the tree trunk standing on it.
        strata = [
            {"class": "air", "z1": 65, "z0": 52, "max_depth": 0},
            {"class": "tree", "z1": 51, "z0": 50, "max_depth": 0},
            {"class": "stone", "z1": 49, "z0": 0, "max_depth": 0},
        ]
        self.assertEqual(col.ground_level(strata, 50), 50)

    def test_no_ground_without_solid(self):
""")

print("ALL EDITS APPLIED")

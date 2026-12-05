"""Unit tests for the clothing chain (R2-19, docs/CLOTHING.md).

Pure-function tests over fabricated states grounded in
live-observed values from the region2 clean base (2026-12-04,
scratch): cloth 5, thread 275 (163 cave spider silk + 107
giant cave spider silk + 5 pig tail), garments ARMOR 14 /
PANTS 7 / SHOES 28 / GLOVES 14 / HELM 7, 7 citizens each
wearing 2 upper garments, trousers, 4 footwear items, 2
gloves and a cap, all wear 0.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import clothing as cl  # noqa: E402


def _worn(*specs):
    """Worn items: (type, subtype, wear) triples."""
    return [{"type": t, "subtype": s, "wear": w}
            for (t, s, w) in specs]


#: One clean-base citizen's wardrobe, from the live inventory
#: walk (probe_inv, 2026-12-04): dress + coat, trousers, shoes
#: + socks x2, gloves x2, cap.
_FULL_WARDROBE = _worn(
    ("ARMOR", 10, 0), ("ARMOR", 3, 0), ("PANTS", 0, 0),
    ("SHOES", 5, 0), ("SHOES", 0, 0), ("SHOES", 5, 0),
    ("SHOES", 0, 0), ("GLOVES", 1, 0), ("GLOVES", 1, 0),
    ("HELM", 1, 0))


def _citizen(cid, name, wardrobe=None, profession="Dwarven Peasant"):
    return {"id": cid, "name": name, "profession": profession,
            "clothing": list(wardrobe if wardrobe is not None
                             else _FULL_WARDROBE)}


def _clean_base_state():
    """The region2 clean base as the harness reads it."""
    citizens = [_citizen(5407 + i, name)
                for i, name in enumerate(
                    ["Äs", "Rakust", "Olon", "Lòr",
                     "Zulban", "Mestthos", "Ral"])]
    return {
        "status": {"year_tick": 105000, "year": 125},
        "stocks": {
            "cloth_units": 5, "thread_units": 275,
            "leather_units": 0, "dye_units": 0,
            "garments": {"upper_clothes": 14, "upper_armor": 0,
                         "lower": 7, "footwear": 28,
                         "hand": 14, "head": 7},
            "by_material": [
                {"type": "THREAD",
                 "material": "CREATURE:SPIDER_CAVE:SILK",
                 "units": 163},
                {"type": "THREAD",
                 "material": "CREATURE:SPIDER_CAVE_GIANT:SILK",
                 "units": 107},
                {"type": "THREAD",
                 "material": "PLANT:GRASS_TAIL_PIG:THREAD",
                 "units": 5},
                {"type": "CLOTH",
                 "material": "PLANT:GRASS_TAIL_PIG:THREAD",
                 "units": 5},
            ],
        },
        "items": {"by_type": [
            {"type": "THREAD", "units": 275},
            {"type": "CLOTH", "units": 5},
            {"type": "ARMOR", "units": 14},
            {"type": "PANTS", "units": 7},
            {"type": "SHOES", "units": 28},
            {"type": "GLOVES", "units": 14},
            {"type": "HELM", "units": 7},
            {"type": "SKIN_TANNED", "units": 0},
            {"type": "POWDER_MISC", "units": 0},
        ]},
        "units": {"citizens": citizens},
        "buildings": {
            "summary": [{"type": "Workshop", "count": 1}],
            "count": 1,
            "list": [
                {"id": 7, "type": "Workshop",
                 "subtype": "Carpenters",
                 "center": [93, 105, 175]}]},
        "jobs": {"list": []},
    }


class TestCitizenCoverage(unittest.TestCase):
    def test_fully_dressed(self):
        row = cl.citizen_coverage(_citizen(1, "Udil"))
        self.assertTrue(row["covered"])
        self.assertFalse(row["barefoot"])
        self.assertFalse(row["uncovered"])
        self.assertFalse(row["naked"])
        self.assertEqual(row["tattered"], [])
        self.assertEqual(row["max_wear"], 0)

    def test_barefoot(self):
        wardrobe = [w for w in _FULL_WARDROBE
                    if w["type"] != "SHOES"]
        row = cl.citizen_coverage(_citizen(1, "Udil", wardrobe))
        self.assertTrue(row["barefoot"])
        self.assertFalse(row["naked"])
        self.assertFalse(row["covered"])
        self.assertTrue(row["upper"])
        self.assertTrue(row["lower"])

    def test_naked(self):
        row = cl.citizen_coverage(_citizen(1, "Udil", []))
        self.assertTrue(row["naked"])
        self.assertTrue(row["barefoot"])
        self.assertTrue(row["uncovered"])
        self.assertFalse(row["covered"])

    def test_tattered_at_x(self):
        wardrobe = _worn(
            ("ARMOR", 10, 0), ("ARMOR", 3, 2), ("PANTS", 0, 0),
            ("SHOES", 5, 0), ("SHOES", 0, 0), ("SHOES", 5, 0),
            ("SHOES", 0, 0), ("GLOVES", 1, 0), ("GLOVES", 1, 0),
            ("HELM", 1, 0))
        row = cl.citizen_coverage(_citizen(1, "Udil", wardrobe))
        self.assertEqual(len(row["tattered"]), 1)
        self.assertEqual(row["tattered"][0]["wear"], 2)
        self.assertEqual(row["max_wear"], 2)
        # Covered in every slot, but tattered: not "covered".
        self.assertFalse(row["covered"])
        self.assertTrue(row["upper"])

    def test_lowercase_x_is_not_tattered(self):
        wardrobe = _worn(
            ("ARMOR", 10, 0), ("ARMOR", 3, 1), ("PANTS", 0, 0),
            ("SHOES", 5, 0), ("SHOES", 0, 0), ("SHOES", 5, 0),
            ("SHOES", 0, 0), ("GLOVES", 1, 0), ("GLOVES", 1, 0),
            ("HELM", 1, 0))
        row = cl.citizen_coverage(_citizen(1, "Udil", wardrobe))
        self.assertEqual(row["tattered"], [])
        self.assertTrue(row["covered"])

    def test_malformed_citizen_is_none(self):
        self.assertIsNone(cl.citizen_coverage(None))
        self.assertIsNone(cl.citizen_coverage({"name": "NoId"}))
        self.assertIsNone(cl.citizen_coverage({"id": 1}))
        self.assertIsNone(cl.citizen_coverage({"id": True,
                                               "name": "Bool"}))

    def test_no_clothing_key_is_unknown_not_naked(self):
        # A citizen with no clothing key (an old collect, a
        # fixture predating the units.lua read) is unknown, not
        # naked: reading them naked fired naked/barefoot
        # attention and garment jobs on forts whose coverage was
        # never read. A present empty list IS naked.
        self.assertIsNone(cl.citizen_coverage(
            {"id": 1, "name": "Logem"}))
        row = cl.citizen_coverage(
            {"id": 1, "name": "Logem", "clothing": []})
        self.assertIsNotNone(row)
        self.assertTrue(row["naked"])
        # A non-dict clothing entry is skipped, never a raise.
        row = cl.citizen_coverage(
            {"id": 1, "name": "Udil", "clothing": ["junk", None,
                                                  {"type": "SHOES",
                                                   "wear": 0}]})
        self.assertTrue(row["footwear"])


class TestComputeClothing(unittest.TestCase):
    def test_clean_base(self):
        s = cl.compute_clothing(_clean_base_state())
        self.assertTrue(s["available"])
        self.assertEqual(s["cloth"], 5)
        self.assertEqual(s["thread"], 275)
        self.assertEqual(s["leather"], 0)
        self.assertEqual(s["dye"], 0)
        self.assertEqual(s["citizens"], 7)
        self.assertEqual(s["covered"], 7)
        self.assertEqual(s["barefoot"], [])
        self.assertEqual(s["naked"], [])
        self.assertEqual(s["tattered"], [])
        # On hand is IN_PLAY minus worn: every garment is worn.
        self.assertEqual(s["on_hand"], {"upper": 0, "lower": 0,
                                        "footwear": 0, "hand": 0,
                                        "head": 0})
        # Floor 8 per slot (7 citizens + 1 spare); 7 covered.
        self.assertEqual(s["floor"], {"upper": 8, "lower": 8,
                                      "footwear": 8})
        self.assertEqual(s["need"], {"upper": 1, "lower": 1,
                                     "footwear": 1})
        self.assertEqual(
            s["bottleneck"],
            "275 thread un-woven, 5 cloth, no loom")
        self.assertEqual(s["weaveable"], 265)
        # Cloth 5 is exactly the healthcare reserve: nothing
        # may be cut until more is woven.
        self.assertEqual(s["makeable"], 0)
        self.assertEqual(
            s["thread_top"],
            [{"material": "CREATURE:SPIDER_CAVE:SILK",
              "units": 163},
             {"material": "CREATURE:SPIDER_CAVE_GIANT:SILK",
              "units": 107}])

    def test_baby_excluded(self):
        state = _clean_base_state()
        state["units"]["citizens"].append(
            _citizen(5414, "Baby", [], "Dwarven Baby"))
        s = cl.compute_clothing(state)
        self.assertEqual(s["citizens"], 7)
        self.assertEqual(s["covered"], 7)

    def test_citizens_without_clothing_read_are_skipped(self):
        # No clothing key anywhere: the coverage population is
        # 0 (unknown, never naked), but the chain read still
        # works — the bottleneck is about thread and cloth, not
        # coverage.
        state = _clean_base_state()
        for c in state["units"]["citizens"]:
            del c["clothing"]
        s = cl.compute_clothing(state)
        self.assertEqual(s["citizens"], 0)
        self.assertEqual(s["covered"], 0)
        self.assertEqual(s["naked"], [])
        self.assertEqual(s["barefoot"], [])
        self.assertEqual(s["need"], {"upper": 0, "lower": 0,
                                     "footwear": 0})
        self.assertEqual(
            s["bottleneck"],
            "275 thread un-woven, 5 cloth, no loom")

    def test_barefoot_dwarf_raises_need(self):
        state = _clean_base_state()
        state["units"]["citizens"][0]["clothing"] = [
            w for w in _FULL_WARDROBE if w["type"] != "SHOES"]
        # The dwarf's shoes are gone from the fort too (not
        # merely unworn — unworn shoes on hand would cover the
        # shortfall: 4 on hand + 6 covered already meets the
        # floor of 8).
        state["stocks"]["garments"]["footwear"] = 24
        for e in state["items"]["by_type"]:
            if e["type"] == "SHOES":
                e["units"] = 24
        s = cl.compute_clothing(state)
        self.assertEqual(s["barefoot"], ["Äs"])
        self.assertEqual(s["covered"], 6)
        self.assertEqual(s["need"]["footwear"], 2)

    def test_naked_dwarf(self):
        state = _clean_base_state()
        state["units"]["citizens"][0]["clothing"] = []
        # Likewise: the dwarf's garments leave the fort's
        # totals with them.
        state["stocks"]["garments"].update(
            {"upper_clothes": 12, "lower": 6, "footwear": 24,
             "hand": 12, "head": 6})
        for e in state["items"]["by_type"]:
            if e["type"] in ("ARMOR", "PANTS", "SHOES",
                             "GLOVES", "HELM"):
                e["units"] -= {"ARMOR": 2, "PANTS": 1,
                               "SHOES": 4, "GLOVES": 2,
                               "HELM": 1}[e["type"]]
        s = cl.compute_clothing(state)
        self.assertEqual(s["naked"], ["Äs"])
        self.assertEqual(s["uncovered"], ["Äs"])
        self.assertEqual(s["barefoot"], ["Äs"])
        self.assertEqual(s["need"]["footwear"], 2)
        self.assertEqual(s["need"]["upper"], 2)
        self.assertEqual(s["need"]["lower"], 2)

    def test_tattered_counts_as_replacement_need(self):
        state = _clean_base_state()
        state["units"]["citizens"][0]["clothing"] = _worn(
            ("ARMOR", 10, 0), ("ARMOR", 3, 2), ("PANTS", 0, 0),
            ("SHOES", 5, 0), ("SHOES", 0, 0), ("SHOES", 5, 0),
            ("SHOES", 0, 0), ("GLOVES", 1, 0), ("GLOVES", 1, 0),
            ("HELM", 1, 0))
        s = cl.compute_clothing(state)
        self.assertEqual(len(s["tattered"]), 1)
        self.assertEqual(s["tattered"][0]["name"], "Äs")
        self.assertEqual(s["tattered"][0]["wear"], 2)
        # Shortfall 1 + 1 replacement.
        self.assertEqual(s["need"]["upper"], 2)
        self.assertEqual(s["need"]["footwear"], 1)

    def test_empty_chain_bottleneck(self):
        state = _clean_base_state()
        state["stocks"]["cloth_units"] = 0
        state["stocks"]["thread_units"] = 0
        state["stocks"]["by_material"] = []
        s = cl.compute_clothing(state)
        self.assertEqual(
            s["bottleneck"],
            "no cloth, no thread — nothing to make clothes from")
        self.assertEqual(s["weaveable"], 0)
        self.assertEqual(s["makeable"], 0)

    def test_no_cloth_read_is_unknown_not_empty(self):
        # No headlines, no by_material, no items section: the
        # numbers are unknown, never a claimed empty chain.
        state = _clean_base_state()
        del state["stocks"]["cloth_units"]
        del state["stocks"]["thread_units"]
        del state["stocks"]["by_material"]
        del state["items"]
        s = cl.compute_clothing(state)
        self.assertFalse(s["cloth_known"])
        self.assertFalse(s["thread_known"])
        self.assertEqual(
            s["bottleneck"],
            "cloth/thread stock unknown (no cloth read)")
        lines = cl.clothing_snapshot_lines(s)
        self.assertIn("cloth ?, thread ?", lines[0])

    def test_by_material_fallback_reads_old_collect(self):
        # Headlines absent but by_material present: the old
        # collect's rows are the numbers, known.
        state = _clean_base_state()
        del state["stocks"]["cloth_units"]
        del state["stocks"]["thread_units"]
        s = cl.compute_clothing(state)
        self.assertTrue(s["cloth_known"])
        self.assertTrue(s["thread_known"])
        self.assertEqual(s["cloth"], 5)
        self.assertEqual(s["thread"], 275)

    def test_loom_present_changes_bottleneck(self):
        state = _clean_base_state()
        state["buildings"]["list"].append(
            {"id": 8, "type": "Workshop", "subtype": "Loom",
             "center": [92, 99, 175]})
        s = cl.compute_clothing(state)
        self.assertEqual(s["workshops"]["Loom"], 1)
        self.assertEqual(s["bottleneck"],
                         "5 cloth, no clothier")

    def test_malformed_state_is_unavailable(self):
        self.assertFalse(cl.compute_clothing(None)["available"])
        self.assertFalse(cl.compute_clothing({})["available"])
        self.assertFalse(
            cl.compute_clothing({"stocks": {}})["available"])
        self.assertFalse(
            cl.compute_clothing({"units": {}})["available"])
        # A bool where a count belongs is malformed, never 0.
        state = _clean_base_state()
        state["stocks"]["cloth_units"] = True
        self.assertFalse(cl.compute_clothing(state)["available"])
        state = _clean_base_state()
        state["stocks"]["thread_units"] = "275"
        self.assertFalse(cl.compute_clothing(state)["available"])

    def test_old_collect_falls_back_to_by_type(self):
        state = _clean_base_state()
        del state["stocks"]["garments"]
        del state["stocks"]["leather_units"]
        del state["stocks"]["dye_units"]
        s = cl.compute_clothing(state)
        self.assertTrue(s["available"])
        self.assertEqual(s["leather"], 0)
        self.assertEqual(s["dye"], 0)
        # ARMOR total stands in for upper clothes.
        self.assertEqual(s["on_hand"]["upper"], 0)


class TestThreadReachability(unittest.TestCase):
    """The reachability-aware chain (clothing-weave-reachability).

    Grounded in the live Udibendok probe (2026-12-05): thread
    2,320, all at z=27-43, 0 reachable from the loom at
    (77, 97, 50); the old code said "chain clear" on that fort
    while WeaveCloth cancelled for lack of reachable material.
    """

    def _stranded(self, **over):
        state = _clean_base_state()
        state["buildings"]["list"].append(
            {"id": 23, "type": "Workshop", "subtype": "Loom",
             "center": [77, 97, 50]})
        state["buildings"]["list"].append(
            {"id": 25, "type": "Workshop", "subtype": "Clothiers",
             "center": [89, 77, 50]})
        state["stocks"]["cloth_units"] = 7
        state["stocks"]["thread_units"] = 2320
        state["stocks"]["thread_reachable_units"] = 0
        state["stocks"]["thread_reachable_known"] = True
        state["stocks"]["thread_reach_levels"] = [
            {"z": 27, "units": 5, "tested": 4, "reachable": False},
            {"z": 28, "units": 7, "tested": 4, "reachable": False},
            {"z": 29, "units": 8, "tested": 4, "reachable": False},
            {"z": 30, "units": 99, "tested": 4, "reachable": False},
            {"z": 31, "units": 184, "tested": 4, "reachable": False},
            {"z": 32, "units": 409, "tested": 4, "reachable": False},
            {"z": 33, "units": 326, "tested": 4, "reachable": False},
            {"z": 34, "units": 190, "tested": 4, "reachable": False},
            {"z": 38, "units": 66, "tested": 4, "reachable": False},
            {"z": 39, "units": 112, "tested": 4, "reachable": False},
            {"z": 40, "units": 165, "tested": 4, "reachable": False},
            {"z": 41, "units": 483, "tested": 4, "reachable": False},
            {"z": 42, "units": 199, "tested": 4, "reachable": False},
            {"z": 43, "units": 67, "tested": 4, "reachable": False},
        ]
        state["stocks"].update(over)
        return state

    def test_stranded_thread_bottleneck_names_stairwell(self):
        s = cl.compute_clothing(self._stranded())
        self.assertEqual(s["thread_reachable"], 0)
        self.assertTrue(s["thread_reachable_known"])
        self.assertEqual(s["weaveable"], 0)
        self.assertEqual(
            s["bottleneck"],
            "2320 thread stranded below the fort (z=27-43), "
            "0 reachable from the loom — dig stairs down to "
            "the thread")

    def test_reachable_thread_weave_first(self):
        state = self._stranded(
            cloth_units=0, thread_units=100,
            thread_reachable_units=90)
        s = cl.compute_clothing(state)
        self.assertEqual(s["weaveable"], 80)
        self.assertEqual(
            s["bottleneck"],
            "90 thread reachable, 0 cloth — weave first")

    def test_unknown_reach_falls_back_to_headline(self):
        state = self._stranded(cloth_units=0, thread_units=100)
        del state["stocks"]["thread_reachable_units"]
        del state["stocks"]["thread_reachable_known"]
        del state["stocks"]["thread_reach_levels"]
        s = cl.compute_clothing(state)
        # Unknown is transient (the probe runs every planner
        # tick when a loom stands), so the weave falls back to
        # the headline — but the bottleneck never claims the
        # chain is clear on an unknown reach.
        self.assertEqual(s["weaveable"], 90)
        self.assertEqual(
            s["bottleneck"],
            "thread reachability unknown (loom read failed)")

    def test_chain_clear_when_cloth_covers_need(self):
        state = self._stranded(
            cloth_units=20, thread_units=100,
            thread_reachable_units=90)
        s = cl.compute_clothing(state)
        self.assertEqual(s["bottleneck"], "chain clear")

    def test_cloth_short_and_no_thread_names_it(self):
        state = self._stranded(cloth_units=7, thread_units=0,
                               thread_reachable_units=0)
        s = cl.compute_clothing(state)
        self.assertEqual(
            s["bottleneck"],
            "cloth 7 covers 2 of 3 needed, no thread to weave more")

    def test_snapshot_line_names_reachable(self):
        lines = cl.clothing_snapshot_lines(
            cl.compute_clothing(self._stranded()))
        self.assertIn("0 reachable", lines[0])
        self.assertIn("stranded below the fort", lines[2])


class TestSnapshotLines(unittest.TestCase):
    def test_clean_base_lines(self):
        lines = cl.clothing_snapshot_lines(
            cl.compute_clothing(_clean_base_state()))
        self.assertEqual(lines, [
            "Clothing: cloth 5, thread 275 (spider cave 163, "
            "spider cave giant 107), leather 0, dye 0.",
            "  Cover: 7 citizens, 7 covered.",
            "  Need: 1 shoes, 1 upper, 1 lower. Chain: 275 thread "
            "un-woven, 5 cloth, no loom.",
            "  Shops: loom 0, clothier 0, tanner 0, dyer 0.",
        ])

    def test_barefoot_names_the_dwarf(self):
        state = _clean_base_state()
        state["units"]["citizens"][0]["clothing"] = [
            w for w in _FULL_WARDROBE if w["type"] != "SHOES"]
        lines = cl.clothing_snapshot_lines(
            cl.compute_clothing(state))
        self.assertIn("Äs barefoot", lines[1])

    def test_unavailable(self):
        lines = cl.clothing_snapshot_lines({"available": False})
        self.assertEqual(lines, [
            "Clothing: unavailable (stocks or units failed "
            "to collect)."])


class TestAssemblerSection(unittest.TestCase):
    def test_clothing_section_renders(self):
        from dfagent_harness import assembler
        text, short = assembler._clothing(
            _clean_base_state())
        self.assertIn("Clothing: cloth 5, thread 275", text)
        self.assertIn("275 thread un-woven, 5 cloth, no loom",
                      text)
        self.assertEqual(short, "Clothing: cloth 5, thread 275 "
                                "(spider cave 163, spider cave "
                                "giant 107), leather 0, dye 0.")

    def test_assemble_includes_clothing_section(self):
        from dfagent_harness import assembler
        result = assembler.assemble(_clean_base_state())
        sections = result["sections"]
        self.assertIn("clothing", sections)
        self.assertTrue(sections["clothing"].startswith(
            "Clothing:"))

    def test_assemble_without_clothing_data(self):
        from dfagent_harness import assembler
        state = _clean_base_state()
        del state["stocks"]
        result = assembler.assemble(state)
        sections = result["sections"]
        self.assertIn("clothing", sections)
        self.assertIn("unavailable", sections["clothing"])


class TestAttentionKinds(unittest.TestCase):
    def _state_with(self, **over):
        state = _clean_base_state()
        state["reports"] = {"announcements": [], "combat": []}
        state.update(over)
        return state

    def _kinds(self, state):
        from test_attention import StubDetector
        from dfagent_harness import attention
        return {it["kind"] for it in
                attention.build_attention(state, StubDetector([]))}

    def test_clean_base_fires_nothing(self):
        self.assertFalse(
            self._kinds(self._state_with())
            & {"naked_dwarf", "barefoot_dwarf",
               "tattered_clothing", "empty_cloth_stock"})

    def test_barefoot_fires_p2_with_clothing_briefing(self):
        from test_attention import StubDetector
        from dfagent_harness import attention
        state = self._state_with()
        state["units"]["citizens"][0]["clothing"] = [
            w for w in _FULL_WARDROBE if w["type"] != "SHOES"]
        items = attention.build_attention(state, StubDetector([]))
        bare = [it for it in items
                if it["kind"] == "barefoot_dwarf"]
        self.assertEqual(len(bare), 1)
        self.assertEqual(bare[0]["priority"], 2)
        self.assertIsNotNone(bare[0]["briefing"])
        self.assertIn("Äs", bare[0]["text"])

    def test_naked_fires_p1(self):
        from test_attention import StubDetector
        from dfagent_harness import attention
        state = self._state_with()
        state["units"]["citizens"][0]["clothing"] = []
        items = attention.build_attention(state, StubDetector([]))
        naked = [it for it in items
                 if it["kind"] == "naked_dwarf"]
        self.assertEqual(len(naked), 1)
        self.assertEqual(naked[0]["priority"], 1)
        self.assertIsNotNone(naked[0]["briefing"])

    def test_tattered_fires_p2(self):
        from test_attention import StubDetector
        from dfagent_harness import attention
        state = self._state_with()
        state["units"]["citizens"][0]["clothing"] = _worn(
            ("ARMOR", 10, 0), ("ARMOR", 3, 2), ("PANTS", 0, 0),
            ("SHOES", 5, 0), ("SHOES", 0, 0), ("SHOES", 5, 0),
            ("SHOES", 0, 0), ("GLOVES", 1, 0), ("GLOVES", 1, 0),
            ("HELM", 1, 0))
        items = attention.build_attention(state, StubDetector([]))
        tat = [it for it in items
               if it["kind"] == "tattered_clothing"]
        self.assertEqual(len(tat), 1)
        self.assertEqual(tat[0]["priority"], 2)
        self.assertIn("Äs", tat[0]["text"])

    def test_empty_stock_fires_only_when_both_zero(self):
        state = self._state_with()
        state["stocks"]["cloth_units"] = 0
        self.assertNotIn("empty_cloth_stock",
                         self._kinds(state))
        state["stocks"]["thread_units"] = 0
        self.assertIn("empty_cloth_stock",
                      self._kinds(state))

    def test_empty_stock_silent_when_unread(self):
        # No cloth read at all (no headlines, no by_material,
        # no items): unknown, never an empty-stock item.
        state = self._state_with()
        del state["stocks"]["cloth_units"]
        del state["stocks"]["thread_units"]
        del state["stocks"]["by_material"]
        del state["items"]
        self.assertNotIn("empty_cloth_stock",
                         self._kinds(state))


def _planner_state(**over):
    """Clean-base state shaped for decide(): wood/stone and
    stress/counters on citizens so rank_candidates works. The
    fort already has a kitchen (and a carpenter's): the loom
    rule is the one-build-per-tick gate's subject, and with no
    kitchen the kitchen build would claim the tick's build
    first and the loom would (correctly) wait."""
    state = _clean_base_state()
    state["buildings"]["list"].append(
        {"id": 11, "type": "Workshop", "subtype": "Kitchen",
         "center": [95, 106, 175]})
    state["buildings"]["summary"].append(
        {"type": "Workshop", "count": 2})
    state["stocks"].update({"wood_units": 123,
                            "stone_units": 10,
                            "drink_units": 50,
                            "food_units": 50})
    for c in state["units"]["citizens"]:
        c["labors"] = []
        c["stress"] = {"level": 0, "category": 3}
        c["idle"] = False
    state.update(over)
    return state


def _sites():
    from test_planner import _sites as _planner_sites
    return _planner_sites()


class TestPlannerClothing(unittest.TestCase):
    def _decisions(self, state, sites=None):
        from dfagent_harness.planner import decide
        return decide(state, sites=sites if sites is not None
                      else _sites())

    def _of(self, decisions, action, **match):
        return [d for d in decisions
                if d.action == action and all(
                    d.kwargs.get(k) == v
                    for k, v in match.items())]

    def test_builds_loom_when_thread_and_no_loom(self):
        ds = self._decisions(_planner_state())
        loom = self._of(ds, "build_workshop", kind="loom")
        self.assertEqual(len(loom), 1)
        self.assertEqual(loom[0].domain, "production")
        self.assertEqual(loom[0].priority, 4)

    def test_no_loom_without_thread(self):
        state = _planner_state()
        state["stocks"]["thread_units"] = 0
        self.assertEqual(
            self._of(self._decisions(state), "build_workshop",
                     kind="loom"), [])

    def test_weaves_when_loom_stands(self):
        from test_planner import _add_building
        state = _planner_state()
        _add_building(state, "Workshop", subtype="Loom")
        ds = self._decisions(state)
        self.assertEqual(
            len(self._of(ds, "queue_job", job="weave_cloth")),
            1)
        # Cloth 5 is the reserve, so no garment is queued yet.
        self.assertEqual(
            self._of(ds, "queue_job", job="make_shoes"), [])

    def test_make_shoes_for_barefoot_dwarf(self):
        from test_planner import _add_building
        state = _planner_state()
        _add_building(state, "Workshop", subtype="Clothiers")
        state["stocks"]["cloth_units"] = 12
        state["units"]["citizens"][0]["clothing"] = [
            w for w in _FULL_WARDROBE if w["type"] != "SHOES"]
        state["stocks"]["garments"]["footwear"] = 24
        ds = self._decisions(state)
        shoes = self._of(ds, "queue_job", job="make_shoes")
        self.assertEqual(len(shoes), 1)
        self.assertEqual(shoes[0].domain, "production")
        self.assertEqual(shoes[0].kwargs["building_id"], 99)
        self.assertIn("barefoot", shoes[0].reason)

    def test_cloth_reserve_blocks_make_shoes(self):
        from test_planner import _add_building
        state = _planner_state()
        _add_building(state, "Workshop", subtype="Clothiers")
        state["units"]["citizens"][0]["clothing"] = [
            w for w in _FULL_WARDROBE if w["type"] != "SHOES"]
        state["stocks"]["garments"]["footwear"] = 24
        ds = self._decisions(state)
        self.assertEqual(
            self._of(ds, "queue_job", job="make_shoes"), [])

    def test_weaver_labor_when_loom_stands(self):
        from test_planner import _add_building
        state = _planner_state()
        _add_building(state, "Workshop", subtype="Loom")
        ds = self._decisions(state)
        tog = self._of(ds, "labor_toggle", labor="WEAVER")
        self.assertEqual(len(tog), 1)
        self.assertEqual(tog[0].kwargs["unit"], 5407)
        self.assertEqual(tog[0].kwargs["on"], True)

    def _stranded_planner(self):
        """Planner state with the live Udibendok strand: a loom
        stands, thread 2,320 is all in the caverns (reachable 0,
        known), cloth 7, garments still needed."""
        from test_planner import _add_building
        state = _planner_state()
        _add_building(state, "Workshop", subtype="Loom")
        state["stocks"]["cloth_units"] = 7
        state["stocks"]["thread_units"] = 2320
        state["stocks"]["thread_reachable_units"] = 0
        state["stocks"]["thread_reachable_known"] = True
        state["stocks"]["thread_reach_levels"] = [
            {"z": 39, "units": 112, "tested": 4,
             "reachable": False}]
        return state

    def test_no_weave_when_thread_stranded(self):
        ds = self._decisions(self._stranded_planner())
        self.assertEqual(
            self._of(ds, "queue_job", job="weave_cloth"), [])

    def test_no_weaver_labor_when_thread_stranded(self):
        ds = self._decisions(self._stranded_planner())
        self.assertEqual(
            self._of(ds, "labor_toggle", labor="WEAVER"), [])

    def test_no_loom_when_thread_stranded(self):
        state = _planner_state()
        state["stocks"]["thread_units"] = 2320
        state["stocks"]["thread_reachable_units"] = 0
        state["stocks"]["thread_reachable_known"] = True
        ds = self._decisions(state)
        self.assertEqual(
            self._of(ds, "build_workshop", kind="loom"), [])

    def test_stairwell_rule_fires_when_stranded(self):
        from dfagent_harness.planner import decide
        state = self._stranded_planner()
        state["stairwell"] = {
            "column": [85, 85], "surface_z": 50,
            "bottom_z": 49, "bottom_shape": "STAIR_DOWN",
            "next": {"mode": "up-stair", "x": 85, "y": 85,
                     "z": 48},
            "pending": False, "reason": None}
        ds = decide(state, sites=_sites(),
                    dig_site={"stairs": [85, 85, 50],
                              "surface_z": 50, "stage": "stairs"})
        digs = self._of(ds, "dig_to_completion", mode="up-stair")
        self.assertEqual(len(digs), 1)
        self.assertEqual(digs[0].goal_key, "expansion:stairwell")
        self.assertEqual(digs[0].kwargs["box"],
                         [85, 85, 48, 85, 85, 48])
        self.assertEqual(digs[0].kwargs["entrance"], [85, 85])

    def test_stairwell_rule_silent_without_strand(self):
        from dfagent_harness.planner import decide
        state = _planner_state()
        state["stairwell"] = {
            "column": [85, 85], "surface_z": 50,
            "bottom_z": 49, "bottom_shape": "STAIR_DOWN",
            "next": {"mode": "up-stair", "x": 85, "y": 85,
                     "z": 48},
            "pending": False, "reason": None}
        ds = decide(state, sites=_sites(),
                    dig_site={"stairs": [85, 85, 50],
                              "surface_z": 50, "stage": "stairs"})
        self.assertEqual(
            [d for d in ds if d.goal_key == "expansion:stairwell"],
            [])


class TestMillingFurniture(unittest.TestCase):
    """ConstructQuern / ConstructMillstone / ConstructMechanisms
    (R2-19): live job-type ids from df.job_type on the scratch
    fort 2026-12-04 (the runtime-enums fixture now agrees since
    its 2026-12-04 re-derivation: 203/204/141). The quern job was claimed by the
    carpenter and produced 1 QUERN item in ~160 s."""

    def test_job_specs(self):
        from dfagent_harness.actions import JOB_SPECS
        quern = JOB_SPECS["construct_quern"]
        self.assertEqual(quern["job_type"], 203)
        self.assertEqual(quern["skill"], "CARPENTRY")
        self.assertEqual(quern["job_items"], [
            {"item_type": "WOOD", "quantity": 1,
             "mat_type": -1, "mat_index": -1}])
        mill = JOB_SPECS["construct_millstone"]
        self.assertEqual(mill["job_type"], 204)
        self.assertEqual(mill["skill"], "CARPENTRY")
        mech = JOB_SPECS["construct_mechanisms"]
        self.assertEqual(mech["job_type"], 141)
        self.assertEqual(mech["skill"], "MECHANICS")

    def test_task_defs(self):
        from dfagent_harness.daemon import TASK_DEFS
        self.assertEqual(
            TASK_DEFS["construct_quern"]["need"], "carpenter")
        self.assertEqual(
            TASK_DEFS["construct_quern"]["wait_job"],
            "ConstructQuern")
        self.assertEqual(
            TASK_DEFS["construct_millstone"]["need"], "carpenter")
        self.assertEqual(
            TASK_DEFS["construct_mechanisms"]["need"], "mechanic")
        self.assertEqual(
            TASK_DEFS["construct_mechanisms"]["wait_job"],
            "ConstructMechanisms")

    def test_workshop_catalog_uses_furniture_items(self):
        # A quern/millstone workshop build consumes the furniture
        # item, not raw stone/wood (live: "Needs pecan wood
        # quern" with a non-pecan quern in stock).
        from dfagent_harness.actions import WORKSHOP_CATALOG
        self.assertEqual(WORKSHOP_CATALOG["quern"]["materials"],
                         ["QUERN"])
        self.assertEqual(
            WORKSHOP_CATALOG["millstone"]["materials"],
            ["MILLSTONE"])

    def test_workshop_materials_name_the_furniture(self):
        from dfagent_harness.materials import WORKSHOP_MATERIALS
        self.assertEqual(WORKSHOP_MATERIALS["quern"][0]["stock"],
                         "quern_units")
        self.assertEqual(
            WORKSHOP_MATERIALS["millstone"][0]["stock"],
            "millstone_units")

    def _furn_state(self, quern=0, jobs=()):
        return {
            "stocks": {"quern_units": quern,
                       "millstone_units": 0},
            "items": {"by_type": [
                {"type": "QUERN", "units": quern},
                {"type": "MILLSTONE", "units": 0},
                {"type": "TRAPPARTS", "units": 0},
            ]},
            "jobs": {"list": list(jobs)},
        }

    def test_furniture_check_passes_on_increase(self):
        from dfagent_harness.postcondition import verify
        out = verify("task:construct_quern", {},
                     self._furn_state(quern=0),
                     self._furn_state(quern=1))
        self.assertEqual(out.outcome, "pass")

    def test_furniture_check_passes_queued_with_items(self):
        from dfagent_harness.postcondition import verify
        job = {"id": 100, "type": "ConstructQuern",
               "job_type": 203, "job_item_count": 1}
        out = verify("task:construct_quern", {},
                     self._furn_state(quern=0),
                     self._furn_state(quern=0, jobs=[job]))
        self.assertEqual(out.outcome, "pass")

    def test_furniture_check_fails_queued_bare(self):
        from dfagent_harness.postcondition import verify
        job = {"id": 100, "type": "ConstructQuern",
               "job_type": 203, "job_item_count": 0}
        out = verify("task:construct_quern", {},
                     self._furn_state(quern=0),
                     self._furn_state(quern=0, jobs=[job]))
        self.assertEqual(out.outcome, "fail")


if __name__ == "__main__":
    unittest.main()

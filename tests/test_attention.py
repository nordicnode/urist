"""Unit tests for the attention section (offline, fabricated state).

The attention section is the "agent is told" surface: threats first,
then new arrivals, in plain words with class and position. These
tests use a stub detector (an object with an ``arrivals`` list) so
they never touch the game.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import attention as at  # noqa: E402
from wiki_fixture import WikiFixtureMixin  # noqa: E402


class StubDetector:
    def __init__(self, arrivals, mood_started=None):
        self._arrivals = arrivals
        self._mood_started = mood_started or {}

    @property
    def arrivals(self):
        return list(self._arrivals)

    @property
    def mood_started(self):
        return dict(self._mood_started)


def _state(tick=200000, citizens=((97, 97, 175),), hostiles=(),
           year=125):
    return {
        "status": {"year_tick": tick, "year": year},
        "units": {
            "citizens": [{"id": i + 1, "pos": list(p)}
                         for i, p in enumerate(citizens)],
            "hostiles": [{"id": i + 9000, "race": race,
                          "pos": list(pos)}
                         for i, (race, pos) in enumerate(hostiles)],
        },
    }


#: Two citizens (VG-14): a 1-citizen state fires the
#: last-living-citizen P0 attention item, so the arrival /
#: threat / loop tests below use two citizens to keep their
#: assertions about their subject. The second citizen sits
#: one tile further from the (100, 100) hostile than the
#: first, so the "3 tiles from the nearest dwarf" assertion
#: still holds.
_TWO_CITIZENS = ((97, 97, 175), (96, 96, 175))


def _arrival(uid, kind, race, pos, tick=200000, at_baseline=False,
             dist=None, year=125):
    data = {"unit_id": uid, "name": race.title(), "race": race,
            "kind": kind, "role": "visitor" if kind == "visitor"
            else ("pet" if kind == "livestock" else "wild"),
            "pos": list(pos), "at_baseline": at_baseline}
    if dist is not None:
        data["dist_nearest_citizen"] = dist
    return {"tick": tick, "year": year, "data": data,
            "at_baseline": at_baseline}


class TestPrettifyRace(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(at.prettify_race("CRUNDLE"), "crundle")
        self.assertEqual(at.prettify_race("DEMON_14"), "demon")
        self.assertEqual(at.prettify_race("BIRD_TURKEY"), "turkey")
        self.assertEqual(at.prettify_race("WATER_BUFFALO"),
                         "water buffalo")
        self.assertEqual(at.prettify_race(None), "unknown creature")


class TestDescribeArrival(unittest.TestCase):
    def test_troll_in_caverns(self):
        text = at.describe_arrival(
            _arrival(5490, "visitor", "TROLL", (148, 65, 123),
                     dist=120)["data"], surface_z=175)
        self.assertIn("troll (visitor)", text)
        self.assertIn("deep underground, in the caverns", text)
        self.assertIn("(148, 65, z123)", text)
        self.assertIn("120 tiles from the nearest dwarf", text)
        self.assertIn("It just arrived.", text)

    def test_arrival_states_level_gap(self):
        # Fix 6 (2026-11-27): the model could not tell a threat
        # 174 levels down from one 3 levels down — the attention
        # said "deep underground, in the caverns" with no level
        # gap. A demon at z1 is 174 levels below the fort (z175).
        text = at.describe_arrival(
            _arrival(7002, "wildlife", "DEMON", (50, 50, 1),
                     dist=10)["data"], surface_z=175)
        self.assertIn("174 levels below the fort", text)
        # A troll at z123 is 52 levels below.
        text = at.describe_arrival(
            _arrival(5490, "visitor", "TROLL", (148, 65, 123),
                     dist=120)["data"], surface_z=175)
        self.assertIn("52 levels below the fort", text)

    def test_baseline_timing(self):
        text = at.describe_arrival(
            _arrival(5490, "visitor", "TROLL", (148, 65, 123),
                     at_baseline=True)["data"], surface_z=175)
        self.assertIn("It was already here when monitoring started.",
                      text)

    def test_surface_wildlife(self):
        text = at.describe_arrival(
            _arrival(7001, "wildlife", "CRUNDLE", (120, 88, 174),
                     dist=50)["data"], surface_z=175)
        self.assertIn("crundle (wild animal)", text)
        self.assertIn("on the surface", text)

    def test_no_surface_z_no_where_clause(self):
        text = at.describe_arrival(
            _arrival(7001, "wildlife", "CRUNDLE", (120, 88, 174),
                     dist=50)["data"])
        self.assertIn("(120, 88, z174)", text)
        self.assertNotIn("surface", text)


class TestDescribeUnit(unittest.TestCase):
    def test_citizen_idle_with_state(self):
        text = at.describe_unit({
            "id": 2, "name": "Udil Sodelkosh", "profession": "Miner",
            "pos": [97, 91, 175], "idle": True,
            "counters": {"hunger": 25000, "thirst": 12000,
                         "sleepiness": 10000},
            "stress": {"category": 4}, "wound_count": 0},
            surface_z=175)
        self.assertIn("Udil Sodelkosh, a citizen dwarf (miner)",
                      text)
        self.assertIn("on the surface, at (97, 91, z175)", text)
        self.assertIn("idle", text)
        self.assertIn("Getting hungry", text)
        self.assertIn("getting thirsty", text)

    def test_citizen_working_and_wounded(self):
        text = at.describe_unit({
            "id": 3, "name": "Mistem", "profession": "Woodcutter",
            "pos": [100, 93, 175], "idle": False,
            "job": {"type": "FellTree", "id": 10,
                    "pos": [100, 93, 175]},
            "counters": {"hunger": 5000, "thirst": 5000,
                         "sleepiness": 5000},
            "stress": {"category": 0}, "wound_count": 2},
            surface_z=175)
        self.assertIn("cutting down a tree", text)
        self.assertIn("Highly stressed", text)
        self.assertIn("wounded (2 wounds)", text)

    def test_citizen_very_thirsty(self):
        text = at.describe_unit({
            "id": 4, "name": "Aban", "profession": "Brewer",
            "pos": [97, 97, 175], "idle": True,
            "counters": {"hunger": 1000, "thirst": 21000,
                         "sleepiness": 1000},
            "stress": {"category": 5}, "wound_count": 0},
            surface_z=175)
        self.assertIn("Very thirsty", text)

    def test_wildlife_compact(self):
        text = at.describe_unit({
            "id": 7001, "race": "CRUNDLE", "pos": [38, 176, 124],
            "kind": "wildlife", "dist_nearest_citizen": 120},
            surface_z=175)
        self.assertIn("a crundle (wild animal)", text)
        self.assertIn("deep underground, in the caverns", text)
        self.assertIn("120 tiles from the nearest dwarf", text)

    def test_visitor_and_livestock(self):
        text = at.describe_unit({
            "id": 5490, "race": "TROLL", "pos": [148, 65, 123],
            "kind": "visitor", "role": "visitor"},
            surface_z=175)
        self.assertIn("a troll (visitor)", text)
        text = at.describe_unit({
            "id": 8001, "race": "CAT", "pos": [97, 97, 175],
            "kind": "livestock", "role": "pet"},
            surface_z=175)
        self.assertIn("a cat (pet)", text)

    def test_hostile(self):
        text = at.describe_unit({
            "id": 9001, "race": "GOBLIN", "pos": [100, 100, 175],
            "kind": "hostile"}, surface_z=175)
        self.assertIn("(HOSTILE)", text)

    def test_describe_unit_malformed_values(self):
        # Per-value coercion (events per-value track): each bad
        # value degrades only its own state words, never the
        # description and never the snapshot. Bool is not an int.
        base = {
            "id": 2, "name": "Udil Sodelkosh", "profession": "Miner",
            "pos": [97, 91, 175], "idle": True,
            "counters": {"hunger": 25000, "thirst": 12000,
                         "sleepiness": 10000},
            "stress": {"category": 4, "level": 0}, "wound_count": 0,
            "mood_name": "none"}
        # (label, overrides, words that must NOT appear)
        cases = [
            ("counters str", {"counters": "x"}, ("Hungry",)),
            ("counters None", {"counters": None}, ("Hungry",)),
            ("hunger str",
             {"counters": {"hunger": "60000", "thirst": 12000,
                           "sleepiness": 10000}},
             ("Hungry",)),
            ("hunger bool",
             {"counters": {"hunger": True, "thirst": 12000,
                           "sleepiness": 10000}},
             ("Hungry",)),
            ("stress str", {"stress": "x"}, ("stressed",)),
            ("stress None", {"stress": None}, ("stressed",)),
            ("category str 0",
             {"stress": {"category": "0", "level": 0}},
             ("Highly stressed",)),
            ("category bool True",
             {"stress": {"category": True, "level": 0}},
             ("Highly stressed",)),
            ("category float 0",
             {"stress": {"category": 0.0, "level": 0}},
             ("Highly stressed",)),
            ("wound str", {"wound_count": "2"}, ("wounded",)),
            ("wound bool", {"wound_count": True},
             ("wounded", "True")),
            ("mood int", {"mood_name": 5}, ("mood",)),
        ]
        for label, overrides, absent in cases:
            with self.subTest(label=label):
                rec = dict(base)
                rec.update(overrides)
                text = at.describe_unit(rec, surface_z=175)
                self.assertIsInstance(text, str)
                for word in absent:
                    self.assertNotIn(word, text)

    def test_describe_unit_malformed_dist_bool(self):
        # A True distance is malformed, not 1 tile away.
        text = at.describe_unit({
            "id": 7001, "race": "CRUNDLE", "pos": [38, 176, 124],
            "kind": "wildlife", "dist_nearest_citizen": True},
            surface_z=175)
        self.assertNotIn("tiles from the nearest dwarf", text)
        self.assertNotIn("True", text)


class TestBuildAttention(WikiFixtureMixin, unittest.TestCase):
    # Runs against the repo-local fixture dfq.py (see wiki_fixture.py),
    # not the external DF wiki export, so the offline suite is hermetic.
    def test_empty_when_nothing_to_say(self):
        items = at.build_attention(
            _state(citizens=_TWO_CITIZENS), StubDetector([]))
        self.assertEqual(items, [])

    def test_low_drink_item_carries_briefing_with_wiki(self):
        # The low-drink item is the one the model faces every run —
        # it must carry the briefing (with wiki refs) so the
        # snapshot can teach the model how brewing works. Before
        # 2026-11-27 the low items had no briefing at all, and the
        # assembler dropped the field anyway.
        state = _state()
        state["stocks"] = {"drink_units": 9, "food_units": 30}
        items = at.build_attention(state, StubDetector([]))
        kinds = [it["kind"] for it in items]
        self.assertIn("low_drink", kinds)
        item = items[kinds.index("low_drink")]
        briefing = item.get("briefing")
        self.assertIsNotNone(briefing)
        self.assertIn("Still", briefing.get("what", ""))
        self.assertGreater(len(briefing.get("wiki") or []), 0)
        slugs = [w["slug"] for w in briefing["wiki"]]
        self.assertIn("still", slugs)

    def test_death_item_live_drops_diagnosis_pointer(self):
        # Audit finding #9: the death item's /v1/memory/why
        # pointer is a query route the live loop rejects — live
        # drops it, and the diagnosed cause stays (it IS the full
        # diagnosis: counters, insanity, slab).
        from dfagent_harness.clock import absolute_tick
        deaths = [{"unit_id": 5,
                   "tick": absolute_tick(125, 199900),
                   "cause": ("died of thirst (thirst counter 21000, "
                             "drinks at 20,000; no drink available)"),
                   "fort": ""}]
        items = at.build_attention(
            _state(citizens=_TWO_CITIZENS), StubDetector([]),
            deaths=deaths, live=True)
        kinds = [it["kind"] for it in items]
        self.assertIn("unit_death", kinds)
        item = items[kinds.index("unit_death")]
        self.assertIn("died of thirst (thirst counter 21000",
                      item["text"])
        self.assertNotIn("/v1/memory/why", item["text"])
        items = at.build_attention(
            _state(citizens=_TWO_CITIZENS), StubDetector([]),
            deaths=deaths)
        item = items[[it["kind"] for it in items]
                     .index("unit_death")]
        self.assertIn("/v1/memory/why/5", item["text"])

    def test_threat_before_arrival(self):
        det = StubDetector([
            _arrival(5490, "visitor", "TROLL", (148, 65, 123),
                     dist=120)])
        state = _state(citizens=_TWO_CITIZENS,
                       hostiles=(("GOBLIN", (100, 100, 175)),))
        items = at.build_attention(state, det, surface_z=175)
        self.assertEqual([it["kind"] for it in items],
                         ["threat", "new_arrival"])
        self.assertEqual(items[0]["priority"], 1)
        self.assertIn("HOSTILE", items[0]["text"])
        self.assertIn("(100, 100, z175)", items[0]["text"])
        self.assertIn("3 tiles from the nearest dwarf",
                      items[0]["text"])

    def test_visitor_outranks_far_wildlife(self):
        # A genuine surface visitor (priority 2) outranks far
        # wildlife (priority 3). The visitor is at the fort's level
        # (z175): a "visitor" 52 levels down is reclassified as a
        # cavern creature (priority 3), so a deep troll does not
        # belong in this test — see test_deep_visitor_is_cavern.
        det = StubDetector([
            _arrival(7001, "wildlife", "ELK_BIRD", (150, 150, 178),
                     dist=80, tick=199000),
            _arrival(5490, "visitor", "TROLL", (148, 65, 175),
                     dist=120, tick=200000),
        ])
        items = at.build_attention(
            _state(citizens=_TWO_CITIZENS), det, surface_z=175)
        self.assertEqual([it["priority"] for it in items], [2, 3])
        self.assertEqual(items[0]["unit_id"], 5490)

    def test_deep_visitor_is_cavern(self):
        # 2026-11-27 (run #12): demons, trolls and troglodytes in
        # the caverns arrived labelled "visitor" with immigration
        # wiki refs. A humanoid more than 40 levels below the fort
        # is a cavern creature, not a visitor — priority 3 like
        # far wildlife, and the cavern-creature briefing, not the
        # visitor one.
        det = StubDetector([
            _arrival(5490, "visitor", "TROLL", (148, 65, 123),
                     dist=120, tick=200000),
        ])
        items = at.build_attention(
            _state(citizens=_TWO_CITIZENS), det, surface_z=175)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["priority"], 3)
        self.assertIn("cavern creature", items[0]["text"])

    def test_arrival_drops_out_after_window(self):
        det = StubDetector([
            _arrival(5490, "visitor", "TROLL", (148, 65, 123),
                     tick=198000)])
        # 200000 - 198000 = 2000 ticks > the 1200-tick window.
        items = at.build_attention(
            _state(tick=200000, citizens=_TWO_CITIZENS), det,
            surface_z=175)
        self.assertEqual(items, [])
        # Inside the window it is still there.
        det = StubDetector([
            _arrival(5490, "visitor", "TROLL", (148, 65, 123),
                     tick=199000)])
        items = at.build_attention(
            _state(tick=200000, citizens=_TWO_CITIZENS), det,
            surface_z=175)
        self.assertEqual(len(items), 1)

    def test_arrival_age_is_absolute_across_year_boundary(self):
        # RA-2: arrival ticks are year_ticks. The bare subtraction
        # wrapped at the year boundary, so a late-December arrival
        # (age 3,200 ticks, past the 1,200 window) still read "It
        # just arrived." in January — live scratch record: IMP_FIRE
        # unit 5488 at (22, 5, z12), re-dated across the boundary.
        det = StubDetector([
            _arrival(5488, "wildlife", "IMP_FIRE", (22, 5, 12),
                     tick=402000, year=125)])
        items = at.build_attention(
            _state(tick=2000, year=126, citizens=_TWO_CITIZENS),
            det, surface_z=175)
        self.assertEqual(items, [])
        # Fresh across the boundary (age 300) still just arrived.
        det = StubDetector([
            _arrival(5488, "wildlife", "IMP_FIRE", (22, 5, 12),
                     tick=403000, year=125)])
        items = at.build_attention(
            _state(tick=100, year=126, citizens=_TWO_CITIZENS),
            det, surface_z=175)
        self.assertEqual(len(items), 1)
        self.assertIn("It just arrived.", items[0]["text"])
        # Older but inside the window (age 1,000) names the
        # arrival's OWN date (125-12-28), not the current year.
        det = StubDetector([
            _arrival(5488, "wildlife", "IMP_FIRE", (22, 5, 12),
                     tick=402600, year=125)])
        items = at.build_attention(
            _state(tick=400, year=126, citizens=_TWO_CITIZENS),
            det, surface_z=175)
        self.assertEqual(len(items), 1)
        self.assertIn("It arrived on 125-12-28.", items[0]["text"])
        self.assertNotIn("just arrived", items[0]["text"])

    def test_baseline_arrival_never_just_arrived_and_ages_out(self):
        # RA-2 original bar, live values: baseline IMP_FIRE at
        # tick 101323 (125-04-01 scratch fort), read at 102189
        # (age 866 > 300) — "already here", never "just arrived";
        # past the 7-day baseline window it drops out, including
        # across the year boundary.
        det = StubDetector([
            _arrival(5488, "wildlife", "IMP_FIRE", (22, 5, 12),
                     tick=101323, at_baseline=True)])
        items = at.build_attention(
            _state(tick=102189, citizens=_TWO_CITIZENS), det,
            surface_z=175)
        self.assertEqual(len(items), 1)
        self.assertIn("already here when monitoring started",
                      items[0]["text"])
        self.assertNotIn("just arrived", items[0]["text"])
        det = StubDetector([
            _arrival(5488, "wildlife", "IMP_FIRE", (22, 5, 12),
                     tick=400000, at_baseline=True, year=125)])
        items = at.build_attention(
            _state(tick=6000, year=126, citizens=_TWO_CITIZENS),
            det, surface_z=175)
        self.assertEqual(items, [])

    def test_future_arrival_from_rewind_is_dropped(self):
        # A record dated after "now" (rewind left it in the
        # detector) has not happened in this timeline: dropped,
        # never "just arrived". Malformed tick/year values degrade
        # to undatable (kept, as before), never raise.
        det = StubDetector([
            _arrival(5488, "wildlife", "IMP_FIRE", (22, 5, 12),
                     tick=200000, year=125)])
        items = at.build_attention(
            _state(tick=100000, citizens=_TWO_CITIZENS), det,
            surface_z=175)
        self.assertEqual(items, [])
        for bad in ({"tick": True, "year": 125},
                    {"tick": "200000", "year": 125},
                    {"tick": 200000, "year": "125"},
                    {"tick": None, "year": None}):
            rec = _arrival(5488, "wildlife", "IMP_FIRE", (22, 5, 12))
            rec.update(bad)
            items = at.build_attention(
                _state(tick=200000, citizens=_TWO_CITIZENS),
                StubDetector([rec]), surface_z=175)
            self.assertEqual(len(items), 1, bad)

    def test_far_below_wildlife_demoted(self):
        # Fix 6 (2026-11-27): dist_nearest_citizen is a 2D
        # Chebyshev distance (+10 when z differs), so a demon at
        # z1 directly below a dwarf scores dist 10 and was flagged
        # P2 — the same priority as a real near-surface threat.
        # Far below the fort (> 40 levels) demotes a wildlife
        # arrival to P3. Visitors are never demoted.
        det = StubDetector([
            _arrival(7002, "wildlife", "DEMON", (50, 50, 1),
                     dist=10, tick=200000)])
        items = at.build_attention(
            _state(citizens=_TWO_CITIZENS), det, surface_z=175)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["priority"], 3)
        self.assertIn("174 levels below the fort",
                      items[0]["text"])

    def test_loop_blocks_surface_at_priority_one(self):
        # R2-1 intervention: the planner's active loop blocks ride
        # the attention list at priority 1, naming the blocked
        # action+site and its cause, so the model sees what it must
        # not repeat. Without loops the same state is empty.
        loops = [{"action": "build_furniture",
                  "goal_key": "production:bed",
                  "site": [94, 101, 175],
                  "reason": ("site not free: tile 94,101 has stale "
                             "building occupancy; building Bed #12 "
                             "overlaps site."),
                  "suggestion": "Do not retry this action."}]
        items = at.build_attention(
            _state(citizens=_TWO_CITIZENS), StubDetector([]),
            loops=loops)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["priority"], 1)
        self.assertEqual(items[0]["kind"], "loop")
        self.assertIn("LOOP: build_furniture", items[0]["text"])
        self.assertIn("[94, 101, 175]", items[0]["text"])
        self.assertIn("site not free", items[0]["text"])
        self.assertIn("Do not retry", items[0]["text"])
        self.assertEqual(items[0]["pos"], [94, 101, 175])
        # Malformed loop entries are skipped, never fatal.
        items = at.build_attention(
            _state(citizens=_TWO_CITIZENS), StubDetector([]),
            loops=["not-a-dict", None])
        self.assertEqual(items, [])


class TestMalformedLowStock(unittest.TestCase):
    """Malformed stock values never raise and never alarm.

    Pre-fix control (repro /tmp/repro_coercion.py, 2026-12-03):
    drink_units=True rendered a false low_drink CRITICAL (bool is
    an int), and a non-dict stocks/units section raised
    AttributeError out of build_attention. A malformed stock
    degrades to no low-stock item; a genuine 0 still fires.
    """

    def _kinds(self, state):
        return [it["kind"]
                for it in at.build_attention(state, StubDetector([]),
                                             surface_z=175)]

    def test_malformed_drink_never_alarms(self):
        for bad in (True, "30", 5.5, None, [30], {"n": 30}):
            with self.subTest(drink_units=bad):
                state = _state(citizens=_TWO_CITIZENS)
                state["stocks"] = {"drink_units": bad,
                                   "food_units": 30}
                self.assertNotIn("low_drink", self._kinds(state))

    def test_malformed_food_never_alarms(self):
        for bad in (True, "30", 5.5, None, [30], {"n": 30}):
            with self.subTest(food_units=bad):
                state = _state(citizens=_TWO_CITIZENS)
                state["stocks"] = {"drink_units": 30,
                                   "food_units": bad}
                self.assertNotIn("low_food", self._kinds(state))

    def test_genuine_zero_still_fires(self):
        state = _state(citizens=_TWO_CITIZENS)
        state["stocks"] = {"drink_units": 0, "food_units": 0}
        kinds = self._kinds(state)
        self.assertIn("low_drink", kinds)
        self.assertIn("low_food", kinds)

    def test_genuine_one_still_fires_critical(self):
        state = _state(citizens=_TWO_CITIZENS)
        state["stocks"] = {"drink_units": 1, "food_units": 30}
        items = at.build_attention(state, StubDetector([]),
                                   surface_z=175)
        item = [it for it in items if it["kind"] == "low_drink"][0]
        self.assertIn("CRITICAL", item["text"])
        self.assertIn("1 units", item["text"])

    def test_malformed_sections_never_raise(self):
        for mutate in (
                lambda s: s.update(stocks="x"),
                lambda s: s.update(stocks=5),
                lambda s: s.update(units="x"),
                lambda s: s.update(status="x"),
                lambda s: s["units"].update(citizens=5),
                lambda s: s["units"].update(hostiles=5)):
            with self.subTest(mutate=mutate):
                state = _state(citizens=_TWO_CITIZENS)
                state["stocks"] = {"drink_units": 30,
                                   "food_units": 30}
                mutate(state)
                self.assertEqual(
                    at.build_attention(state, StubDetector([]),
                                       surface_z=175), [])

    def test_malformed_loops_and_arrivals_never_raise(self):
        state = _state(citizens=_TWO_CITIZENS)
        state["stocks"] = {"drink_units": 30, "food_units": 30}
        self.assertEqual(
            at.build_attention(state, StubDetector([]),
                               surface_z=175, loops=5), [])
        self.assertEqual(
            at.build_attention(state, StubDetector([]),
                               surface_z=175, loops=["x"]), [])
        self.assertEqual(
            at.build_attention(
                state, StubDetector(arrivals=["x"]),
                surface_z=175), [])
        items = at.build_attention(
            state,
            StubDetector(arrivals=[{
                "tick": "x",
                "data": {"kind": "visitor", "race": "TROLL",
                         "pos": [148, 65, 123]}}]),
            surface_z=175)
        self.assertEqual([it["kind"] for it in items],
                         ["new_arrival"])


class TestBreakingDwarfItem(unittest.TestCase):
    """LP-stress: a dwarf at breaking point gets a P1 attention
    item so the model sees WHY nothing is proposed for them."""

    def _state(self, citizens):
        return {
            "status": {"year_tick": 200000, "year": 129},
            "units": {"citizens": citizens, "hostiles": []},
        }

    def test_breaking_dwarf_item_present(self):
        state = self._state([
            {"id": 5073, "name": "Logem Uzolònul",
             "pos": [95, 97, 175],
             "stress": {"level": 99994, "category": 0}},
            {"id": 5074, "name": "Calm", "pos": [96, 97, 175],
             "stress": {"level": 0, "category": 3}},
        ])
        items = at.build_attention(state, None)
        breaking = [i for i in items if i["kind"] == "breaking_dwarf"]
        self.assertEqual(len(breaking), 1)
        self.assertEqual(breaking[0]["priority"], 1)
        self.assertEqual(breaking[0]["unit_id"], 5073)
        self.assertIn("breaking point", breaking[0]["text"])

    def test_content_dwarf_gets_no_item(self):
        state = self._state([
            {"id": 5074, "name": "Calm", "pos": [96, 97, 175],
             "stress": {"level": 0, "category": 3}},
        ])
        items = at.build_attention(state, None)
        self.assertFalse([i for i in items
                          if i["kind"] == "breaking_dwarf"])

    def test_citizen_without_stress_dict_is_skipped(self):
        # A citizen with no stress dict is not a real snapshot
        # citizen (units.lua always emits it) — attention must
        # not raise on partial data.
        state = self._state([
            {"id": 5073, "name": "Logem", "pos": [95, 97, 175]},
        ])
        items = at.build_attention(state, None)
        self.assertFalse([i for i in items
                          if i["kind"] == "breaking_dwarf"])

    def test_malformed_stress_is_skipped_not_raised(self):
        # Per-value coercion (events per-value track): a citizen
        # classify() rejects carries no classifiable stress and
        # is skipped — same degrade as
        # stress_guard._breaking_citizens. classify()'s own
        # fail-loud contract is untouched.
        shapes = [
            ("stress str", "x"),
            ("stress None", None),
            ("category str", {"level": 0, "category": "0"}),
            ("category bool", {"level": 0, "category": True}),
            ("category float", {"level": 0, "category": 0.0}),
            ("level str", {"level": "high", "category": 0}),
            ("level bool", {"level": True, "category": 0}),
        ]
        for label, stress in shapes:
            with self.subTest(label=label):
                state = self._state([
                    {"id": 5073, "name": "Logem",
                     "pos": [95, 97, 175], "stress": stress},
                ])
                items = at.build_attention(state, None)
                self.assertFalse([i for i in items
                                  if i["kind"] == "breaking_dwarf"])

    def test_malformed_citizen_does_not_block_genuine_breaking(self):
        state = self._state([
            {"id": 5073, "name": "Logem Uzolònul",
             "pos": [95, 97, 175],
             "stress": {"level": 99994, "category": 0}},
            {"id": 5074, "name": "Broken",
             "pos": [96, 97, 175],
             "stress": {"level": 0, "category": True}},
        ])
        items = at.build_attention(state, None)
        breaking = [i for i in items if i["kind"] == "breaking_dwarf"]
        self.assertEqual(len(breaking), 1)
        self.assertEqual(breaking[0]["unit_id"], 5073)


class TestMassIdlenessItem(unittest.TestCase):
    """Idle-and-breaking-dwarf: mass idleness is a first-class
    attention item — the idle count plus the specific work
    waiting — not a number buried in the Population line."""

    def _citizen(self, cid, idle=True, category=3):
        return {"id": cid, "name": f"Dwarf {cid}",
                "profession": "Peasant", "idle": idle,
                "pos": [90 + cid, 90, 175],
                "stress": {"level": 0, "category": category},
                "labors": [], "mood_name": "none"}

    def _state(self, citizens, jobs=(), buildings=()):
        return {
            "status": {"year_tick": 200000, "year": 334},
            "stocks": {"drink_units": 105, "food_units": 80},
            "units": {"citizens": citizens, "hostiles": []},
            "buildings": {"list": list(buildings), "summary": [],
                          "count": len(buildings)},
            "jobs": {"list": list(jobs), "manager_orders": []},
            "items": {"by_type": [], "picks": {}},
        }

    def _idle_citizens(self, n_idle=6, n_busy=1):
        citizens = [self._citizen(i, idle=True)
                    for i in range(n_idle)]
        citizens += [self._citizen(100 + i, idle=False)
                     for i in range(n_busy)]
        return citizens

    def test_item_present_with_waiting_jobs(self):
        jobs = [{"type": "GatherPlants", "id": i}
                for i in range(3)]
        items = at.build_attention(
            self._state(self._idle_citizens(), jobs=jobs), None)
        idle_items = [i for i in items
                      if i["kind"] == "mass_idleness"]
        self.assertEqual(len(idle_items), 1)
        self.assertEqual(idle_items[0]["priority"], 2)
        self.assertIn("6 of 7 adult dwarves are idle",
                      idle_items[0]["text"])
        self.assertIn("3 GatherPlants job(s) queued",
                      idle_items[0]["text"])

    def test_item_names_no_waiting_work(self):
        items = at.build_attention(
            self._state(self._idle_citizens()), None)
        idle_items = [i for i in items
                      if i["kind"] == "mass_idleness"]
        self.assertEqual(len(idle_items), 1)
        self.assertIn("no work is queued", idle_items[0]["text"])

    def test_no_item_without_mass_idleness(self):
        citizens = [self._citizen(i, idle=True)
                    for i in range(2)]
        citizens += [self._citizen(100 + i, idle=False)
                     for i in range(5)]
        items = at.build_attention(self._state(citizens), None)
        self.assertFalse([i for i in items
                          if i["kind"] == "mass_idleness"])

    def test_breaking_item_carries_interventions(self):
        # A breaking dwarf with a deeply unmet CraftObject need
        # and no workshop: the item names the craft relief, not
        # just the unblock condition.
        breaking = {"id": 5073, "name": "Logem Uzolònul",
                    "pos": [95, 97, 175],
                    "stress": {"level": 99994, "category": 0},
                    "needs": [{"need": "CraftObject", "level": 5,
                               "focus": -70330}],
                    "labors": [], "mood_name": "none"}
        citizens = [breaking] + \
            [self._citizen(i, idle=False) for i in range(1, 7)]
        state = self._state(citizens)
        state["stocks"]["stone_units"] = 3
        items = at.build_attention(state, None)
        breaking_items = [i for i in items
                          if i["kind"] == "breaking_dwarf"]
        self.assertEqual(len(breaking_items), 1)
        self.assertIn("Interventions:", breaking_items[0]["text"])
        self.assertIn("CraftObject deeply unmet",
                      breaking_items[0]["text"])
        self.assertIn("build a craftsdwarf's workshop",
                      breaking_items[0]["text"])

    def test_early_warning_for_highly_stressed_dwarf(self):
        # Breaking-dwarf-early-response: a sane category-1
        # dwarf with a deeply unmet need gets a P1 item while
        # an intervention can still land — Fikod spent a week
        # there with no item at all.
        stressed = {"id": 5074, "name": "Fikod Mistêmseng",
                    "pos": [95, 97, 175],
                    "stress": {"level": 40000, "category": 1},
                    "needs": [{"need": "Socialize", "level": 1,
                               "focus": -30000}],
                    "labors": [], "mood_name": "none"}
        citizens = [stressed] + \
            [self._citizen(i, idle=False) for i in range(1, 7)]
        items = at.build_attention(self._state(citizens), None)
        early = [i for i in items
                 if i["kind"] == "stressed_dwarf"]
        self.assertEqual(len(early), 1)
        self.assertEqual(early[0]["priority"], 1)
        self.assertEqual(early[0]["unit_id"], 5074)
        self.assertIn("highly stressed", early[0]["text"])
        self.assertIn("Interventions:", early[0]["text"])
        self.assertIn("meeting-area relief", early[0]["text"])
        self.assertFalse([i for i in items
                          if i["kind"] == "breaking_dwarf"])

    def test_no_early_warning_without_deep_need(self):
        stressed = {"id": 5074, "name": "Fikod Mistêmseng",
                    "pos": [95, 97, 175],
                    "stress": {"level": 40000, "category": 1},
                    "needs": [{"need": "Socialize", "level": 1,
                               "focus": -5000}],
                    "labors": [], "mood_name": "none"}
        citizens = [stressed] + \
            [self._citizen(i, idle=False) for i in range(1, 7)]
        items = at.build_attention(self._state(citizens), None)
        self.assertFalse([i for i in items
                          if i["kind"] == "stressed_dwarf"])

    def test_no_early_warning_for_insane_dwarf(self):
        stressed = {"id": 5074, "name": "Fikod Mistêmseng",
                    "pos": [95, 97, 175],
                    "stress": {"level": 40000, "category": 1},
                    "needs": [{"need": "Socialize", "level": 1,
                               "focus": -30000}],
                    "labors": [], "mood": 6, "mood_name": "Raving"}
        citizens = [stressed] + \
            [self._citizen(i, idle=False) for i in range(1, 7)]
        items = at.build_attention(self._state(citizens), None)
        self.assertFalse([i for i in items
                          if i["kind"] == "stressed_dwarf"])

    def test_malformed_state_never_raises(self):
        for bad in ({"status": {}, "units": {}},
                    {"status": {"year_tick": "x"},
                     "units": {"citizens": "x"}},
                    {"status": {}, "units": {"citizens": [None]}}):
            with self.subTest(bad=repr(bad)[:40]):
                items = at.build_attention(bad, None)
                self.assertIsInstance(items, list)


class TestDyingDwarfItem(unittest.TestCase):
    """The P0 dying-dwarf items (survival-escalation, 2026-12-04):
    a citizen past a distress line is named individually, first
    in the list, with the exact counter — the P2 distress line
    was skimmable while Fikod died of thirst at 65190."""

    def _dying_state(self, thirst=1000, hunger=1000, mood=0,
                     mood_name="none"):
        return {
            "status": {"year_tick": 200000, "year": 334},
            "units": {
                "citizens": [
                    {"id": 1, "name": "Fikod", "pos": [97, 97, 175],
                     "counters": {"thirst": thirst,
                                  "hunger": hunger},
                     "mood": mood, "mood_name": mood_name},
                    {"id": 2, "name": "Catten", "pos": [96, 96, 175],
                     "counters": {"thirst": 1000, "hunger": 1000}},
                ],
                "hostiles": [],
            },
        }

    def _dying_items(self, state):
        return [i for i in at.build_attention(state, None)
                if i["kind"] == "dying_dwarf"]

    def test_thirst_is_priority_0_and_first(self):
        items = at.build_attention(
            self._dying_state(thirst=40000), None)
        self.assertEqual(items[0]["priority"], 0)
        self.assertEqual(items[0]["kind"], "dying_dwarf")
        self.assertIn("Fikod is dying of thirst (thirst 40000)",
                      items[0]["text"])

    def test_insane_dwarf_is_named_insane(self):
        items = self._dying_items(
            self._dying_state(thirst=65190, mood=6,
                              mood_name="Raving"))
        self.assertEqual(len(items), 1)
        self.assertIn("insane", items[0]["text"])
        self.assertIn("will not save him", items[0]["text"])

    def test_starving_item(self):
        items = self._dying_items(
            self._dying_state(hunger=50000))
        self.assertEqual(len(items), 1)
        self.assertIn("Fikod is starving (hunger 50000)",
                      items[0]["text"])

    def test_below_the_lines_is_no_item(self):
        items = self._dying_items(
            self._dying_state(thirst=29999, hunger=49999))
        self.assertEqual(items, [])

    def test_one_item_per_need(self):
        # Thirst + hunger on one dwarf is two items: the
        # suggestion maps each to its own supply step.
        items = self._dying_items(
            self._dying_state(thirst=40000, hunger=60000))
        self.assertEqual(len(items), 2)


def _moody_state(tick=200000, stage="announced", probe=None,
                 stocks=None):
    """A state with one moody citizen (id 1, Urist the mason)."""
    job = None
    if stage == "at_workshop":
        job = {"type": "StrangeMoodMason", "id": 77,
               "pos": [10, 20, 130]}
    elif stage == "gathering":
        job = {"type": "SeekArtifact", "id": 78,
               "pos": [10, 20, 130]}
    state = {
        "status": {"year_tick": tick, "year": 125},
        "units": {
            "citizens": [{
                "id": 1, "name": "Urist McTest",
                "profession": "Mason", "pos": [97, 97, 175],
                "mood": 0, "mood_name": "Fey", "job": job,
                "skills": [{"skill": "MASONRY", "rating_num": 5}],
            }],
            "hostiles": [],
        },
        "stocks": stocks if stocks is not None else {},
        "buildings": {"list": []},
    }
    if probe is not None:
        state["moods"] = probe
    return state


def _probe_demands(demands):
    return {"active": True, "dwarf_id": 1, "name": "Urist McTest",
            "mood": 0, "mood_name": "Fey",
            "job_type": "StrangeMoodMason", "job_id": 77,
            "job_pos": [10, 20, 130],
            "claimed_workshop": None, "demands": demands}


class TestBuildAttentionMoods(unittest.TestCase):
    """R2-17: an active strange mood is a P1 attention item."""

    def test_no_mood_no_item(self):
        items = at.build_attention(_state(), StubDetector([]))
        self.assertEqual(
            [i for i in items if i["kind"] == "strange_mood"], [])

    def test_announced_mood_names_no_workshop(self):
        items = at.build_attention(_moody_state(), StubDetector([]))
        moods = [i for i in items if i["kind"] == "strange_mood"]
        self.assertEqual(len(moods), 1)
        self.assertEqual(moods[0]["priority"], 1)
        self.assertEqual(moods[0]["unit_id"], 1)
        self.assertIn("Fey mood", moods[0]["text"])
        self.assertIn("no workshop claimed yet", moods[0]["text"])
        self.assertEqual(moods[0]["briefing"]["kind"], "strange_mood")

    def test_at_workshop_mood_names_claimed_workshop(self):
        state = _moody_state(stage="at_workshop")
        state["buildings"]["list"] = [{
            "id": 5, "type": "Workshop", "subtype": "Masons",
            "center": [10, 20, 130]}]
        items = at.build_attention(state, StubDetector([]))
        moods = [i for i in items if i["kind"] == "strange_mood"]
        self.assertEqual(len(moods), 1)
        self.assertIn("claimed a Masons", moods[0]["text"])
        # No probe ran yet: demands are unknown, said so.
        self.assertIn("Demanded materials unknown",
                      moods[0]["text"])

    def test_next_demanded_item_with_have_need(self):
        state = _moody_state(
            stage="at_workshop",
            probe=_probe_demands([
                {"item_type": "BOULDER", "item_subtype": -1,
                 "material": None, "quantity": 3,
                 "flags1": 0, "flags2": 0, "flags3": 0,
                 "label": "3 boulders"},
            ]),
            stocks={"stone_units": 0, "wood_units": 40,
                    "metal_bar_units": 12, "cloth_units": 8,
                    "thread_units": 3, "by_material": []})
        items = at.build_attention(state, StubDetector([]))
        moods = [i for i in items if i["kind"] == "strange_mood"]
        self.assertEqual(len(moods), 1)
        self.assertIn("Next demanded: 3 boulders (have 0, need 3).",
                      moods[0]["text"])

    def test_all_demands_on_hand(self):
        state = _moody_state(
            stage="at_workshop",
            probe=_probe_demands([
                {"item_type": "BOULDER", "item_subtype": -1,
                 "material": None, "quantity": 3,
                 "flags1": 0, "flags2": 0, "flags3": 0,
                 "label": "3 boulders"},
            ]),
            stocks={"stone_units": 120, "wood_units": 40,
                    "metal_bar_units": 12, "cloth_units": 8,
                    "thread_units": 3, "by_material": []})
        items = at.build_attention(state, StubDetector([]))
        moods = [i for i in items if i["kind"] == "strange_mood"]
        self.assertIn("Every demanded material is on hand.",
                      moods[0]["text"])

    def test_start_tick_gives_the_insanity_clock_line(self):
        state = _moody_state(tick=201000)
        det = StubDetector([], mood_started={1: 100800})
        items = at.build_attention(state, det)
        moods = [i for i in items if i["kind"] == "strange_mood"]
        self.assertIn("Mood started 125-04-01", moods[0]["text"])
        self.assertIn("insane after 50,000 ticks",
                      moods[0]["text"])

    def test_baseline_mood_has_no_start_tick(self):
        state = _moody_state()
        det = StubDetector([], mood_started={1: None})
        items = at.build_attention(state, det)
        moods = [i for i in items if i["kind"] == "strange_mood"]
        self.assertIn("already active when monitoring started",
                      moods[0]["text"])

    def test_fell_mood_names_the_murder(self):
        state = _moody_state(stage="at_workshop")
        state["units"]["citizens"][0]["mood_name"] = "Fell"
        state["units"]["citizens"][0]["job"] = {
            "type": "StrangeMoodFell", "id": 77,
            "pos": [10, 20, 130]}
        items = at.build_attention(state, StubDetector([]))
        moods = [i for i in items if i["kind"] == "strange_mood"]
        self.assertIn("Fell mood murders the nearest dwarf",
                      moods[0]["text"])


class TestBuildAttentionJustice(unittest.TestCase):
    """R2-16: justice attention items — crime P1, downgrade P1,
    mandate expiring P2, no sheriff P3, jail short P2."""

    def _crime(self, **over):
        crime = {"id": 1, "mode": 99, "criminal": 1, "victim": 2,
                 "flags": {"needs_trial": True, "sentenced": False},
                 "incident_id": 5, "witnesses": [{"witness_id": 2}]}
        crime.update(over)
        return crime

    def _justice_state(self, crimes=(), punishments=(), officers=None,
                       justice_active=False, buildings=None,
                       mandates=None):
        state = _state(citizens=_TWO_CITIZENS)
        state["justice"] = {
            "justice_active": justice_active,
            "crimes": list(crimes), "incidents": [],
            "punishments": list(punishments),
            "officers": officers or {},
            "guard": {"squad_count": 0}}
        state["buildings"] = {"list": buildings or []}
        if mandates is not None:
            state["mandates"] = mandates
        return state

    def test_no_justice_section_no_items(self):
        items = at.build_attention(_state(citizens=_TWO_CITIZENS),
                                   StubDetector([]))
        self.assertEqual(
            [i for i in items
             if i["kind"] in ("crime", "punishment_downgrade",
                              "mandate_expiring", "no_sheriff",
                              "jail_short")], [])

    def test_new_crime_is_p1_with_player_conviction(self):
        state = self._justice_state(crimes=[self._crime()])
        items = at.build_attention(state, StubDetector([]))
        crimes = [i for i in items if i["kind"] == "crime"]
        self.assertEqual(len(crimes), 1)
        self.assertEqual(crimes[0]["priority"], 1)
        self.assertEqual(crimes[0]["unit_id"], 1)
        self.assertIn("Case 1", crimes[0]["text"])
        self.assertIn("Awaiting player conviction", crimes[0]["text"])
        self.assertEqual(crimes[0]["briefing"]["kind"], "crime")

    def test_undiscovered_crime_not_awaiting_conviction(self):
        # Live 2026-12-12: discovered False, 0 witnesses — the
        # item surfaces the crime but must not claim a player
        # conviction is awaited for an unreported case.
        crime = self._crime(
            flags={"needs_trial": True, "sentenced": False,
                   "discovered": False},
            witnesses=[])
        state = self._justice_state(crimes=[crime])
        items = at.build_attention(state, StubDetector([]))
        crimes = [i for i in items if i["kind"] == "crime"]
        self.assertEqual(len(crimes), 1)
        self.assertIn("not yet discovered/reported",
                      crimes[0]["text"])
        self.assertNotIn("Awaiting player conviction",
                         crimes[0]["text"])

    def test_sentenced_crime_is_not_open(self):
        crime = self._crime(flags={"sentenced": True})
        state = self._justice_state(crimes=[crime])
        items = at.build_attention(state, StubDetector([]))
        self.assertEqual(
            [i for i in items if i["kind"] == "crime"], [])

    def test_punishment_downgrade_is_p1(self):
        chain = {"id": 7, "type": "Chain", "x1": 90, "y1": 90,
                 "x2": 90, "y2": 90, "z": 175}
        punishment = {"criminal": 1, "officer": 4, "beating": False,
                      "hammer_strikes": 0, "prison_counter": 1200,
                      "time_to_assign": 0, "chain": 7, "victims": [2]}
        state = self._justice_state(punishments=[punishment],
                                    buildings=[chain])
        items = at.build_attention(state, StubDetector([]))
        downs = [i for i in items
                 if i["kind"] == "punishment_downgrade"]
        self.assertEqual(len(downs), 1)
        self.assertEqual(downs[0]["priority"], 1)
        self.assertIn("downgrades to a beating", downs[0]["text"])
        self.assertEqual(downs[0]["briefing"]["kind"],
                         "punishment_downgrade")

    def test_mandate_expiring_is_p2(self):
        mandate = {"id": 3, "mode": "Make", "item_type": "CHAIR",
                   "amount_total": 2, "amount_remaining": 1,
                   "timeout_counter": 800, "timeout_limit": 1000,
                   "punishment": {"hammerstrikes": 0,
                                  "prison_time": 1}}
        state = self._justice_state(mandates=[mandate])
        items = at.build_attention(state, StubDetector([]))
        expiring = [i for i in items
                    if i["kind"] == "mandate_expiring"]
        self.assertEqual(len(expiring), 1)
        self.assertEqual(expiring[0]["priority"], 2)
        self.assertIn("CHAIR", expiring[0]["text"])
        self.assertIn("1 month(s) in prison", expiring[0]["text"])
        self.assertEqual(expiring[0]["briefing"]["kind"],
                         "mandate_expiring")

    def test_no_sheriff_is_p3_with_open_case(self):
        state = self._justice_state(crimes=[self._crime()])
        items = at.build_attention(state, StubDetector([]))
        missing = [i for i in items if i["kind"] == "no_sheriff"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["priority"], 3)
        self.assertIn("no sheriff", missing[0]["text"].lower())
        self.assertEqual(missing[0]["briefing"]["kind"], "no_sheriff")

    def test_sheriff_appointed_no_item(self):
        officers = {"LAW_ENFORCEMENT": [
            {"id": 6, "position_id": 6, "histfig_id": 100,
             "unit_id": 1, "name": "Urist McTest"}]}
        state = self._justice_state(crimes=[self._crime()],
                                    officers=officers)
        items = at.build_attention(state, StubDetector([]))
        self.assertEqual(
            [i for i in items if i["kind"] == "no_sheriff"], [])

    def test_jail_short_is_p2_when_justice_active(self):
        state = self._justice_state(justice_active=True)
        items = at.build_attention(state, StubDetector([]))
        short = [i for i in items if i["kind"] == "jail_short"]
        self.assertEqual(len(short), 1)
        self.assertEqual(short[0]["priority"], 2)
        self.assertIn("JAIL SHORT", short[0]["text"])
        self.assertEqual(short[0]["briefing"]["kind"], "jail_short")

    def test_jail_short_needs_active_justice(self):
        state = self._justice_state(justice_active=False)
        items = at.build_attention(state, StubDetector([]))
        self.assertEqual(
            [i for i in items if i["kind"] == "jail_short"], [])

    def test_malformed_justice_section_no_items(self):
        state = _state(citizens=_TWO_CITIZENS)
        state["justice"] = {"crimes": "nope"}
        items = at.build_attention(state, StubDetector([]))
        self.assertEqual(
            [i for i in items
             if i["kind"] in ("crime", "punishment_downgrade",
                              "mandate_expiring", "no_sheriff",
                              "jail_short")], [])


class TestAttentionIndustries(WikiFixtureMixin, unittest.TestCase):
    """R2-20: industry attention items (fuel_out P1, ore_out P2,
    industry_blocked P2, soap_out P3, alloy_choice P2)."""

    def setUp(self):
        super().setUp()

    def _ind_state(self, **over):
        state = {
            "status": {"year_tick": 200000, "year": 125},
            "units": {"citizens": [
                {"id": 1, "pos": [97, 97, 175]},
                {"id": 2, "pos": [96, 96, 175]}],
                      "hostiles": []},
            "buildings": {"list": [
                {"id": 13, "type": "Furnace",
                 "subtype": "WoodFurnace", "construction_stage": 3},
                {"id": 14, "type": "Furnace",
                 "subtype": "Smelter", "construction_stage": 3}]},
            "stocks": {"wood_units": 118, "fuel_units": 2,
                       "fuel_by_kind": {"charcoal": 2, "coke": 0},
                       "ash_units": 1, "anvil_units": 1,
                       "blocks_units": 0, "metal_bar_units": 0,
                       "by_material": [
                           {"type": "BOULDER",
                            "material": "GALENA", "units": 0}]},
            "jobs": {"list": []},
        }
        state.update(over)
        return state

    def _kinds(self, items):
        return [(i["kind"], i["priority"]) for i in items]

    def test_fuel_out_is_p1_with_queued_fuel_job(self):
        state = self._ind_state()
        state["stocks"]["fuel_units"] = 0
        state["stocks"]["fuel_by_kind"] = {"charcoal": 0, "coke": 0}
        state["jobs"] = {"list": [
            {"id": 241, "type": "SmeltOre", "status": "Active"}]}
        items = at.build_attention(state, StubDetector([]))
        found = [i for i in items if i["kind"] == "fuel_out"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["priority"], 1)
        self.assertIn("fuel", found[0]["text"])
        self.assertIsNotNone(found[0]["briefing"])
        self.assertIn("make_charcoal", found[0]["briefing"]["options"])

    def test_no_fuel_job_no_fuel_out(self):
        state = self._ind_state()
        state["stocks"]["fuel_units"] = 0
        state["stocks"]["fuel_by_kind"] = {"charcoal": 0, "coke": 0}
        items = at.build_attention(state, StubDetector([]))
        self.assertNotIn(
            "fuel_out", [i["kind"] for i in items])

    def test_alloy_choice_with_bars_and_fuel(self):
        state = self._ind_state()
        state["stocks"]["metal_bar_units"] = 3
        items = at.build_attention(state, StubDetector([]))
        found = [i for i in items if i["kind"] == "alloy_choice"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["priority"], 2)
        self.assertIsNotNone(found[0]["briefing"])

    def test_ore_out_for_idle_smelter(self):
        # Smelter present, ore unknown (no ore headline and no
        # ore row with units): the metal reason names ore.
        state = self._ind_state()
        items = at.build_attention(state, StubDetector([]))
        found = [i for i in items if i["kind"] == "ore_out"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["priority"], 2)
        self.assertIn("ore", found[0]["text"])


if __name__ == "__main__":
    unittest.main()

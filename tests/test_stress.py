"""Offline tests for the stress-first intervention (stress.py).

No game needed. The live case is the coordinator-verified state
of Erushtathtat 129-04-10: Logem Uzolònul (5073), stress level
99994, category 0 ("at breaking point"), labors BREWER /
HERBALIST / MINE / PLANT — his dig cancelled 9x with an EMPTY
reason (pick ruled out: STRESS verdict, not the pick).

Malformed-input rule (AGENTS.md): every function parsing
untrusted input gets a malformed-input table, and malformed
input must fail LOUDLY (TypeError/ValueError) — never silently
pass as a calm dwarf, an allowed dig, or a cleared block.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.stress import (  # noqa: E402
    breaking_dwarf_item,
    breaking_dwarf_items,
    classify,
    dig_allowed,
    dig_block_reason,
    is_stress_cause,
    rank_candidates,
    stress_band,
    stress_block_holds,
    stress_cause,
    stressed_dwarf_item,
)


def citizen(cid, category, level=0, idle=False, profession="Peasant",
            name=None, labors=None, pos=None, stress=None,
            mood=None, mood_name=None):
    """A snapshot citizen dict. ``stress`` overrides the stress
    dict outright (for malformed shapes); otherwise it is built
    from category/level. ``mood`` / ``mood_name`` carry the
    LP-21 mood when the citizen is insane."""
    c = {"id": cid, "name": name if name is not None else f"Dwarf{cid}",
         "idle": idle, "profession": profession}
    if labors is not None:
        c["labors"] = labors
    if pos is not None:
        c["pos"] = pos
    if stress is not None:
        c["stress"] = stress
    else:
        c["stress"] = {"level": level, "category": category}
    if mood is not None:
        c["mood"] = mood
    if mood_name is not None:
        c["mood_name"] = mood_name
    return c


# The live dwarf: Logem, category 0, level 99994, MINE holder.
LOGEM = lambda **kw: citizen(5073, 0, level=99994, name="Logem",
                             labors=["BREWER", "HERBALIST", "MINE",
                                     "PLANT"], **kw)


class TestClassify(unittest.TestCase):
    def test_all_categories_map(self):
        expected = {
            0: "at breaking point", 1: "highly stressed",
            2: "stressed", 3: "content", 4: "relaxed",
            5: "very relaxed", 6: "serene",
        }
        for category, words in expected.items():
            level, got, got_words = classify(
                citizen(1, category, level=12345))
            self.assertEqual((got, got_words), (category, words))
            self.assertEqual(level, 12345)

    def test_missing_category_fails_closed_to_breaking(self):
        level, category, words = classify(
            citizen(1, 3, stress={"level": 500}))
        self.assertEqual((category, words),
                         (0, "at breaking point"))
        self.assertEqual(level, 500)

    def test_none_category_fails_closed_to_breaking(self):
        _, category, words = classify(
            citizen(1, 3, stress={"level": 0, "category": None}))
        self.assertEqual((category, words), (0, "at breaking point"))

    def test_unknown_category_int_fails_closed_to_breaking(self):
        for unknown in (7, -1, 99):
            _, category, words = classify(citizen(1, unknown))
            self.assertEqual((category, words),
                             (0, "at breaking point"),
                             f"category {unknown}")

    def test_missing_level_is_none_not_an_error(self):
        level, category, _ = classify(
            citizen(1, 3, stress={"category": 3}))
        self.assertIsNone(level)
        self.assertEqual(category, 3)

    def test_malformed(self):
        bad = [
            ("non-dict citizen", "not a dict"),
            ("non-dict citizen", 42),
            ("non-dict citizen", None),
            ("missing stress dict", {"id": 1}),
            ("non-dict stress", citizen(1, 3, stress="high")),
            ("non-dict stress", {"id": 1, "stress": None}),
            ("non-int category", citizen(1, "1")),
            ("non-int category", citizen(1, 1.0)),
            ("bool category", citizen(1, True)),
            ("non-int level", citizen(1, 3, stress={
                "level": "high", "category": 3})),
            ("bool level", citizen(1, 3, stress={
                "level": True, "category": 3})),
        ]
        for label, value in bad:
            with self.assertRaises(TypeError, msg=label):
                classify(value)


class TestStressBand(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(stress_band(0), 0)
        self.assertEqual(stress_band(1), 1)
        for able in (2, 3, 4, 5, 6):
            self.assertEqual(stress_band(able), 2, f"category {able}")

    def test_unknown_fails_closed_to_breaking_band(self):
        for unknown in (None, "1", 1.0, True, 7, -1, {}, []):
            self.assertEqual(stress_band(unknown), 0,
                             f"{unknown!r}")


class TestRankCandidates(unittest.TestCase):
    def test_category_zero_excluded_entirely(self):
        ranked = rank_candidates([LOGEM(idle=True), citizen(2, 3)])
        self.assertEqual([c["id"] for c in ranked], [2])

    def test_category_one_sorts_after_category_two_plus(self):
        ranked = rank_candidates([citizen(1, 1, idle=True),
                                  citizen(2, 3, idle=False),
                                  citizen(3, 2, idle=False)])
        self.assertEqual([c["id"] for c in ranked], [2, 3, 1])

    def test_idle_first_applies_within_a_band_only(self):
        # A breaking idle dwarf loses to a busy content dwarf:
        # the band decides before idleness is even looked at.
        ranked = rank_candidates([LOGEM(idle=True),
                                  citizen(2, 3, idle=False)])
        self.assertEqual([c["id"] for c in ranked], [2])
        # And a highly stressed idle dwarf loses to a busy calm one.
        ranked = rank_candidates([citizen(1, 1, idle=True),
                                  citizen(2, 3, idle=False)])
        self.assertEqual([c["id"] for c in ranked], [2, 1])

    def test_idle_first_applies_within_a_band(self):
        ranked = rank_candidates([citizen(1, 3, idle=False),
                                  citizen(2, 3, idle=True)])
        self.assertEqual([c["id"] for c in ranked], [2, 1])

    def test_peasant_then_lowest_id_within_a_band(self):
        ranked = rank_candidates([
            citizen(9, 3, idle=True, profession="Carpenter"),
            citizen(5, 3, idle=True, profession="Peasant"),
            citizen(3, 3, idle=True, profession="Peasant"),
        ])
        self.assertEqual([c["id"] for c in ranked], [3, 5, 9])

    def test_returns_new_list_input_untouched(self):
        citizens = [citizen(2, 3), citizen(1, 1)]
        ranked = rank_candidates(citizens)
        self.assertIsNot(ranked, citizens)
        self.assertEqual([c["id"] for c in citizens], [2, 1])

    def test_insane_category_two_excluded(self):
        # VG-49's case: Raving (mood 6) with a stress record
        # calmer than breaking (level 50000, category 2) — the
        # category check alone would rank him; mood alone
        # decides, so he is excluded and the sane dwarf wins.
        raving = citizen(1, 2, level=50000, idle=True, mood=6,
                         mood_name="Raving")
        ranked = rank_candidates([raving, citizen(2, 3)])
        self.assertEqual([c["id"] for c in ranked], [2])

    def test_insane_only_list_empties(self):
        raving = citizen(1, 2, level=50000, idle=True, mood=6,
                         mood_name="Raving")
        self.assertEqual(rank_candidates([raving]), [])

    def test_insane_by_mood_name_only_excluded(self):
        # Melancholy by name only (no mood int on the record).
        mel = citizen(1, 3, mood_name="Melancholy")
        ranked = rank_candidates([mel, citizen(2, 3)])
        self.assertEqual([c["id"] for c in ranked], [2])

    def test_malformed_mood_reads_sane(self):
        # Fail open, the labor-toggle convention: an unreadable
        # mood never excludes a dwarf who might work, and never
        # raises.
        bad = [
            citizen(1, 3, mood=True),
            citizen(2, 3, mood=6.0),
            citizen(3, 3, mood="6"),
            citizen(4, 3, mood_name="raving"),  # lowercase
            citizen(5, 3, mood_name=6),
            dict(citizen(6, 3), mood=None, mood_name=None),
        ]
        ranked = rank_candidates(bad)
        self.assertEqual([c["id"] for c in ranked],
                         [1, 2, 3, 4, 5, 6])

    def test_baby_mood_is_not_insane(self):
        # Live gen2 334-05-23: babies carry mood 8 / "Baby" —
        # not an insane mood, so they rank by stress (the
        # planner's profession filter excludes them downstream,
        # not the ranker).
        baby = citizen(14162, 3, mood=8, mood_name="Baby")
        ranked = rank_candidates([baby, citizen(2, 3)])
        self.assertEqual([c["id"] for c in ranked], [2, 14162])

    def test_malformed(self):
        bad = [
            ("non-list citizens", "not a list"),
            ("non-list citizens", None),
            ("non-list citizens", {"id": 1}),
            ("non-dict citizen", ["not a dict"]),
            ("non-dict citizen", [None]),
            ("missing stress dict", [{"id": 1}]),
            ("non-int category", [citizen(1, "1")]),
            ("non-int id", [citizen("1", 3)]),
            ("bool id", [citizen(True, 3)]),
            ("missing id", [{"stress": {"level": 0, "category": 3}}]),
        ]
        for label, value in bad:
            with self.assertRaises(TypeError, msg=label):
                rank_candidates(value)


class TestDigAllowed(unittest.TestCase):
    def test_false_when_no_miner(self):
        self.assertFalse(dig_allowed([]))

    def test_false_when_all_holders_breaking_or_highly_stressed(self):
        self.assertFalse(dig_allowed([LOGEM(), citizen(2, 1)]))
        self.assertFalse(dig_allowed([citizen(2, 1)]))
        self.assertFalse(dig_allowed([citizen(2, 0)]))

    def test_true_when_any_holder_able(self):
        self.assertTrue(dig_allowed([LOGEM(), citizen(2, 2)]))
        self.assertTrue(dig_allowed([citizen(2, 3)]))
        self.assertTrue(dig_allowed([citizen(2, 1), citizen(3, 6)]))

    def test_insane_category_two_holder_does_not_count(self):
        # VG-49 fixture values (test_suspended_job.py: an
        # insane dwarf whose stress record reads calmer):
        # Raving, mood 6, stress level 50000 / category 2.
        # Category alone would call him able — the sanity
        # rule, not the category, excludes him.
        raving = citizen(5073, 2, level=50000, name="Logem",
                         labors=["MINE"], mood=6, mood_name="Raving")
        self.assertFalse(dig_allowed([raving]))

    def test_insane_category_three_holder_live_grounded(self):
        # Live-observed reachable state (track
        # insane-dig-allowed, scratch fort, E3c): Litast
        # Aknûnònul went Melancholy (mood 5) when his Fey
        # mood failed (workshop destroyed) at stress level
        # 3291, category 3 — the game did NOT spike stress
        # on mood failure, and he held that category for
        # five straight polls. NOTE: the level-50000 /
        # category-2 pair in the VG-49 fixture above is NOT
        # a reachable state — the live classifier reads
        # level 50000 as category 0 (E1 probe); this
        # Melancholy-at-3291 record is the reachable
        # insane-and-able one, and the sanity rule must
        # exclude it even at category 3.
        melancholy = citizen(1700, 3, level=3291, name="Litast",
                             labors=["MINE"], mood=5,
                             mood_name="Melancholy")
        self.assertFalse(dig_allowed([melancholy]))

    def test_insane_by_mood_name_only_does_not_count(self):
        # The mood name alone names it (no mood int on the
        # record) — same rule as planner._is_mood_insane.
        melancholy = citizen(5073, 2, level=50000, name="Logem",
                             labors=["MINE"], mood_name="Melancholy")
        self.assertFalse(dig_allowed([melancholy]))

    def test_insane_holder_plus_sane_able_counts(self):
        # The insane holder is skipped, the sane able holder
        # still counts — the fix excludes, it does not poison
        # the pool.
        raving = citizen(5073, 2, level=50000, name="Logem",
                         labors=["MINE"], mood=6, mood_name="Raving")
        self.assertTrue(dig_allowed([raving, citizen(2, 3)]))

    def test_malformed_mood_reads_sane(self):
        # A mood the LP-21 rule cannot read is sane (fail
        # open, never raise): a float id, a bool id, a
        # non-str name — the category still decides.
        for mood_kw in ({"mood": 6.0}, {"mood": True},
                        {"mood_name": 6}, {"mood_name": None}):
            miner = citizen(2, 2, name="Calm", labors=["MINE"],
                            **mood_kw)
            self.assertTrue(dig_allowed([miner]), f"{mood_kw!r}")

    def test_malformed(self):
        bad = [
            ("non-list miners", "not a list"),
            ("non-list miners", None),
            ("non-dict miner", ["not a dict"]),
            ("missing stress dict", [{"id": 1}]),
            ("non-int category", [citizen(1, "0")]),
        ]
        for label, value in bad:
            with self.assertRaises(TypeError, msg=label):
                dig_allowed(value)


class TestDigBlockReason(unittest.TestCase):
    def test_none_when_allowed(self):
        self.assertIsNone(dig_block_reason([citizen(2, 3)]))

    def test_names_worst_holder(self):
        reason = dig_block_reason([LOGEM(), citizen(2, 1)])
        self.assertEqual(
            reason,
            "no miner able to dig — Logem at breaking point "
            "(stress category 0); waiting on stress recovery "
            "or migrants")

    def test_worst_is_lowest_category_then_lowest_id(self):
        reason = dig_block_reason([citizen(9, 1, name="Nine"),
                                   citizen(5, 1, name="Five")])
        self.assertIn("Five highly stressed (stress category 1)",
                      reason)

    def test_no_holders(self):
        self.assertEqual(
            dig_block_reason([]),
            "no miner able to dig — no citizen holds MINE; "
            "waiting on stress recovery or migrants")

    def test_insane_worst_holder_named_not_categorised(self):
        # The only holder is insane at category 2: the reason
        # names the mood, never the stress category — "Content
        # (stress category 2)" would contradict the block.
        raving = citizen(5073, 2, level=50000, name="Logem",
                         labors=["MINE"], mood=6, mood_name="Raving")
        reason = dig_block_reason([raving])
        self.assertEqual(
            reason,
            "no miner able to dig — Logem is Raving (insane, "
            "takes no orders); waiting on a sane miner (labor "
            "toggle or migrants)")
        self.assertNotIn("stress category", reason)

    def test_live_grounded_melancholy_named_not_categorised(self):
        # Same live-observed record as
        # test_insane_category_three_holder_live_grounded
        # (Litast, Melancholy at level 3291 / category 3):
        # the reason names the mood, never the "Content
        # (stress category 3)" reading, which would
        # contradict the block.
        melancholy = citizen(1700, 3, level=3291, name="Litast",
                             labors=["MINE"], mood=5,
                             mood_name="Melancholy")
        reason = dig_block_reason([melancholy])
        self.assertEqual(
            reason,
            "no miner able to dig — Litast is Melancholy "
            "(insane, takes no orders); waiting on a sane "
            "miner (labor toggle or migrants)")
        self.assertNotIn("stress category", reason)

    def test_mood_name_only_insane_named(self):
        melancholy = citizen(5073, 2, level=50000, name="Logem",
                             labors=["MINE"],
                             mood_name="Melancholy")
        reason = dig_block_reason([melancholy])
        self.assertIn("Logem is Melancholy (insane", reason)

    def test_mood_id_only_insane_named(self):
        # No mood_name on the record: the mood id's name is
        # used (planner _insane_mood_label, same mapping).
        berserk = citizen(5073, 2, level=50000, name="Logem",
                          labors=["MINE"], mood=7)
        reason = dig_block_reason([berserk])
        self.assertIn("Logem is Berserk (insane", reason)

    def test_insane_holder_with_sane_breaking_worst_names_breaking(self):
        # Worst is still lowest category, then lowest id: the
        # sane breaking holder is named, not the insane
        # category-2 one — the insanity branch fires only
        # when the worst holder himself is insane.
        raving = citizen(5074, 2, level=50000, name="Urist",
                         labors=["MINE"], mood=6, mood_name="Raving")
        reason = dig_block_reason([raving, LOGEM()])
        self.assertIn("Logem at breaking point (stress category 0)",
                      reason)

    def test_malformed(self):
        with self.assertRaises(TypeError):
            dig_block_reason("not a list")
        with self.assertRaises(TypeError):
            dig_block_reason([citizen(1, "0")])


class TestStressCause(unittest.TestCase):
    def test_empty_reason_breaking_actor_is_stress_caused(self):
        self.assertEqual(
            stress_cause(LOGEM(), ""),
            "cancelled by Logem at breaking point "
            "(stress category 0)")

    def test_unknown_reason_variants(self):
        for reason in ("", None, "unknown cause", "  ",
                       "Unknown Cause"):
            self.assertEqual(
                stress_cause(citizen(2, 1, name="Urist"), reason),
                "cancelled by Urist highly stressed "
                "(stress category 1)",
                f"reason {reason!r}")

    def test_unnamed_actor_reads_as_a_dwarf(self):
        actor = {"id": 7, "stress": {"level": 0, "category": 0}}
        self.assertEqual(
            stress_cause(actor, ""),
            "cancelled by a dwarf at breaking point "
            "(stress category 0)")

    def test_known_reason_is_not_stress_caused(self):
        for reason in ("site not free", "no planned entrance",
                       "overlaps a building"):
            self.assertIsNone(stress_cause(LOGEM(), reason),
                              f"reason {reason!r}")

    def test_able_actor_is_not_stress_caused(self):
        for category in (2, 3, 6):
            self.assertIsNone(
                stress_cause(citizen(2, category), ""),
                f"category {category}")

    def test_no_actor_is_not_stress_caused(self):
        self.assertIsNone(stress_cause(None, ""))

    def test_malformed(self):
        bad = [
            ("non-dict actor", ("not a dict", "")),
            ("non-dict actor", (42, "")),
            ("non-str reason", (LOGEM(), 42)),
            ("non-str reason", (LOGEM(), ["empty"])),
            ("non-int category", (citizen(1, "0"), "")),
            ("missing stress dict", ({"id": 1}, "")),
        ]
        for label, (actor, reason) in bad:
            with self.assertRaises(TypeError, msg=label):
                stress_cause(actor, reason)


class TestIsStressCause(unittest.TestCase):
    def test_round_trip(self):
        self.assertTrue(is_stress_cause(stress_cause(LOGEM(), "")))
        self.assertTrue(is_stress_cause(
            stress_cause(citizen(2, 1, name="Urist"), None)))

    def test_not_stress_causes(self):
        for reason in ("site not free", "", None, 42,
                       "cancelled by Logem (stress category 2)",
                       "cancelled by Logem at breaking point",
                       "cancelled by Logem at breaking point "
                       "(stress category 0) extra"):
            self.assertFalse(is_stress_cause(reason),
                             f"reason {reason!r}")


class TestStressBlockHolds(unittest.TestCase):
    def setUp(self):
        self.reason = stress_cause(LOGEM(), "")

    def test_holds_while_all_candidates_stressed(self):
        self.assertTrue(stress_block_holds(
            self.reason, [LOGEM(), citizen(2, 1)]))

    def test_clears_when_one_reaches_able(self):
        self.assertFalse(stress_block_holds(
            self.reason, [LOGEM(), citizen(2, 2)]))

    def test_clears_when_acting_dwarf_recovers(self):
        recovered = LOGEM()
        recovered["stress"] = {"level": 1000, "category": 3}
        self.assertFalse(stress_block_holds(self.reason, [recovered]))

    def test_holds_when_no_citizens_left(self):
        self.assertTrue(stress_block_holds(self.reason, []))

    def test_candidates_subset_decides(self):
        # A calm dwarf who cannot take the action does not clear
        # the block; a calm candidate does.
        citizens = [LOGEM(), citizen(2, 3)]
        self.assertTrue(stress_block_holds(
            self.reason, citizens, candidates=[LOGEM()]))
        self.assertFalse(stress_block_holds(
            self.reason, citizens,
            candidates=[LOGEM(), citizen(2, 3)]))

    def test_non_stress_reason_raises_not_silent_hold(self):
        with self.assertRaises(ValueError):
            stress_block_holds("site not free", [LOGEM()])
        with self.assertRaises(ValueError):
            stress_block_holds("", [LOGEM()])
        with self.assertRaises(ValueError):
            stress_block_holds(None, [LOGEM()])

    def test_malformed(self):
        bad = [
            ("non-list citizens", ("not a list", None)),
            ("non-list citizens", (None, None)),
            ("non-dict citizen", (["not a dict"], None)),
            ("non-int category", ([citizen(1, "0")], None)),
            ("non-list candidates", ([LOGEM()], "not a list")),
        ]
        for label, (citizens, candidates) in bad:
            with self.assertRaises(TypeError, msg=label):
                stress_block_holds(self.reason, citizens, candidates)


class TestBreakingDwarfItem(unittest.TestCase):
    def test_category_zero_item(self):
        item = breaking_dwarf_item(LOGEM(pos=[29, 22, 180]))
        self.assertEqual(item, {
            "priority": 1,
            "kind": "breaking_dwarf",
            "text": ("Logem is at breaking point — no production "
                     "is proposed for them; what would unblock it "
                     "is stress recovery, a calmer dwarf, or "
                     "migrants."),
            "unit_id": 5073,
            "pos": [29, 22, 180],
            "at_baseline": False,
            "tick": None,
        })

    def test_not_breaking_is_none(self):
        for category in (1, 2, 3, 6):
            self.assertIsNone(
                breaking_dwarf_item(citizen(2, category)),
                f"category {category}")

    def test_name_fallback_and_bad_pos(self):
        actor = {"id": 7, "stress": {"level": 0, "category": 0},
                 "pos": "nowhere"}
        item = breaking_dwarf_item(actor)
        self.assertIn("#7 is at breaking point", item["text"])
        self.assertIsNone(item["pos"])
        self.assertEqual(item["unit_id"], 7)

    def test_items_plural(self):
        items = breaking_dwarf_items(
            [LOGEM(), citizen(2, 1), citizen(3, 0, name="Second")])
        self.assertEqual([i["unit_id"] for i in items], [5073, 3])
        self.assertEqual(breaking_dwarf_items([]), [])
        self.assertEqual(breaking_dwarf_items([citizen(2, 3)]), [])

    def test_malformed(self):
        with self.assertRaises(TypeError):
            breaking_dwarf_item("not a dict")
        with self.assertRaises(TypeError):
            breaking_dwarf_item({"id": 1})
        with self.assertRaises(TypeError):
            breaking_dwarf_items("not a list")
        with self.assertRaises(TypeError):
            breaking_dwarf_items([citizen(1, "0")])


class TestStressedDwarfItem(unittest.TestCase):
    """The early warning (breaking-dwarf-early-response): a
    sane highly stressed (category-1) dwarf with a deeply
    unmet need, one cutoff step from breaking. S2 live, Fikod
    Mistêmseng was highly stressed from the 2nd of Hematite
    and only tipped into raving on the 9th — a week with a
    visible signal and no item; by category 0 he was already
    raving and unreachable."""

    def _stressed(self, **over):
        c = citizen(5074, 1, name="Fikod", pos=[29, 22, 180])
        c["needs"] = [{"need": "Socialize", "level": 1,
                       "focus": -30000}]
        c.update(over)
        return c

    def test_category_one_item(self):
        item = stressed_dwarf_item(self._stressed())
        self.assertEqual(item, {
            "priority": 1,
            "kind": "stressed_dwarf",
            "text": ("Fikod is highly stressed — one step from "
                     "breaking point, with Socialize deeply "
                     "unmet (focus -30000). Act now, while he "
                     "is still sane: a raving dwarf takes no "
                     "orders."),
            "unit_id": 5074,
            "pos": [29, 22, 180],
            "at_baseline": False,
            "tick": None,
        })

    def test_not_highly_stressed_is_none(self):
        for category in (0, 2, 3, 6):
            c = self._stressed()
            c["stress"] = {"level": 0, "category": category}
            self.assertIsNone(stressed_dwarf_item(c),
                              f"category {category}")

    def test_insane_is_none(self):
        # Raving at category 1 takes no orders — the breaking
        # item owns that state, never this one.
        self.assertIsNone(stressed_dwarf_item(
            self._stressed(mood=6, mood_name="Raving")))

    def test_no_deep_need_is_none(self):
        shallow = self._stressed()
        shallow["needs"] = [{"need": "Socialize", "level": 1,
                             "focus": -5000}]
        self.assertIsNone(stressed_dwarf_item(shallow))
        none = self._stressed()
        del none["needs"]
        self.assertIsNone(stressed_dwarf_item(none))

    def test_worst_deep_need_named(self):
        c = self._stressed()
        c["needs"] = [{"need": "CraftObject", "level": 1,
                       "focus": -10000},
                      {"need": "Socialize", "level": 1,
                       "focus": -40000}]
        item = stressed_dwarf_item(c)
        self.assertIn("Socialize deeply unmet (focus -40000)",
                      item["text"])

    def test_interventions_appended(self):
        item = stressed_dwarf_item(self._stressed(),
                                   "Interventions: foo.")
        self.assertIn("Interventions: foo.", item["text"])

    def test_malformed(self):
        with self.assertRaises(TypeError):
            stressed_dwarf_item("not a dict")
        with self.assertRaises(TypeError):
            stressed_dwarf_item({"id": 1})


if __name__ == "__main__":
    unittest.main()

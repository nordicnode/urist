"""Offline tests for death re-diagnosis (death_rediag.py).

No game needed: a Store is plain SQLite. The four S2 rows in
``test_live_s2_four`` use the live-observed values read from a
copy of the S2 world.db (2026-12-05): unit ids, death ticks,
last-sample ticks, thirst/hunger counters, and moods. The two
sane hunger deaths are the control: they must come back
unchanged, and the world-history rows must never be candidates.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.death_rediag import (  # noqa: E402
    is_need_death, rediag_stale_deaths)
from dfagent_harness.store import Store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FORT = "gen2-region7-00332-01-15"

# (unit_id, death_tick, ref_tick, name, thirst, hunger, mood,
#  mood_name, old_cause, new_cause-or-None-when-unchanged)
S2_FOUR = [
    (13522, 135100519, 135097064, "Goden Zonurvad", 71545, 107825,
     6, "Raving",
     "died of thirst (thirst counter 71545, drinks at 20,000; "
     "no drink available)",
     "died of thirst while insane (raving; thirst 71545, drinks "
     "at 20,000 — would not drink; not a supply failure; lay a "
     "slab)"),
    (13527, 135312273, 135309142, "Mistêm Solozîton", 71869, 78602,
     5, "Melancholy",
     "died of thirst (thirst counter 71869, drinks at 20,000; "
     "no drink available)",
     "died of thirst while insane (melancholy; thirst 71869, "
     "drinks at 20,000 — would not drink; not a supply failure; "
     "lay a slab)"),
    (13992, 135411073, 135409688, "Avuz Konosanil", 73615, 124183,
     6, "Raving",
     "died of thirst (thirst counter 73615, drinks at 20,000; "
     "no drink available)",
     "died of thirst while insane (raving; thirst 73615, drinks "
     "at 20,000 — would not drink; not a supply failure; lay a "
     "slab)"),
    (14184, 135534464, 135533373, "Stukos Unollorbam", 73909, 114113,
     5, "Melancholy",
     "died of thirst (thirst counter 73909, drinks at 20,000; "
     "no drink available)",
     "died of thirst while insane (melancholy; thirst 73909, "
     "drinks at 20,000 — would not drink; not a supply failure; "
     "lay a slab)"),
]

S2_SANE = [
    (14162, 135450747, 135447216, "Kib Logemabras", 8534, 54214,
     "died of hunger (hunger counter 54214, eats at 40,000; "
     "no food available)"),
    (13940, 135452545, 135450827, "Kadol Ralzokun", 1044, 57924,
     "died of hunger (hunger counter 57924, eats at 40,000; "
     "no food available)"),
]


class TestDeathRediag(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "world.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _sample(self, uid, tick, thirst, hunger, mood=-1,
                mood_name="none", name=""):
        self.store.record_unit_history(
            tick, uid, thirst=thirst, hunger=hunger, mood=mood,
            mood_name=mood_name, name=name)

    def _death(self, uid, tick, cause, ref="", fort=FORT):
        self.store.record_death(tick, uid, cause, ref, fort=fort)

    def _seed_s2(self):
        for (uid, dtick, rtick, name, thirst, hunger, mood,
             mood_name, old, _new) in S2_FOUR:
            self._sample(uid, rtick, thirst, hunger, mood,
                         mood_name, name)
            self._death(uid, dtick, old, str(rtick))
        for (uid, dtick, rtick, name, thirst, hunger,
             old) in S2_SANE:
            self._sample(uid, rtick, thirst, hunger, name=name)
            self._death(uid, dtick, old, str(rtick))

    def test_live_s2_four_rewritten_exact(self):
        self._seed_s2()
        # Dry run first: the four rewrite, the two sane do not,
        # and nothing is written.
        dry = rediag_stale_deaths(self.store, apply=False)
        by_uid = {r.unit_id: r for r in dry}
        self.assertEqual(len(dry), 6)
        for (uid, _dt, rtick, _name, _t, _h, _m, _mn, old,
             new) in S2_FOUR:
            r = by_uid[uid]
            self.assertEqual(r.status, "rewritten")
            self.assertEqual(r.old_cause, old)
            self.assertEqual(r.new_cause, new)
            self.assertEqual(r.history_ref, str(rtick))
            self.assertEqual(r.fort, FORT)
            self.assertIn("while insane", r.new_cause)
            self.assertNotIn("no drink available", r.new_cause)
        for (uid, _dt, _rt, _name, _t, _h, old) in S2_SANE:
            r = by_uid[uid]
            self.assertEqual(r.status, "unchanged")
            self.assertEqual(r.old_cause, old)
            self.assertEqual(r.new_cause, old)
        before = {(d["unit_id"], d["tick"]): d["cause"]
                  for d in self.store.deaths()}
        self.assertTrue(all("no drink available" in c
                            or "no food available" in c
                            for c in before.values()))
        # Apply: the four rows change, refs and fort preserved.
        applied = rediag_stale_deaths(self.store, apply=True)
        self.assertEqual(
            sorted(r.unit_id for r in applied
                   if r.status == "rewritten"),
            [13522, 13527, 13992, 14184])
        after = {(d["unit_id"], d["tick"]): d
                 for d in self.store.deaths()}
        for (uid, dtick, rtick, _name, _t, _h, _m, _mn, _old,
             new) in S2_FOUR:
            self.assertEqual(after[(uid, dtick)]["cause"], new)
            self.assertEqual(after[(uid, dtick)]["history_ref"],
                             str(rtick))
            self.assertEqual(after[(uid, dtick)]["fort"], FORT)
        for (uid, dtick, _rt, _name, _t, _h,
             old) in S2_SANE:
            self.assertEqual(after[(uid, dtick)]["cause"], old)
        # Idempotent: a second apply rewrites nothing — the
        # rewritten causes no longer carry a need-death marker.
        again = rediag_stale_deaths(self.store, apply=True)
        self.assertEqual(
            [r for r in again if r.status == "rewritten"], [])
        self.assertEqual(len(again), 2)  # only the sane pair left

    def test_hunger_while_insane_rewritten(self):
        self._sample(42, 1200, thirst=1000, hunger=45000,
                     mood=5, mood_name="Melancholy")
        self._death(42, 1300,
                    "died of hunger (hunger counter 45000, eats "
                    "at 40,000; no food available)", "1200")
        (r,) = rediag_stale_deaths(self.store, apply=True)
        self.assertEqual(r.status, "rewritten")
        self.assertEqual(
            r.new_cause,
            "died of hunger while insane (melancholy; hunger "
            "45000, eats at 40,000 — would not eat; not a supply "
            "failure; lay a slab)")
        self.assertEqual(self.store.deaths()[0]["cause"],
                         r.new_cause)

    def test_is_need_death(self):
        self.assertTrue(is_need_death(
            "died of thirst (thirst counter 1; no drink "
            "available)"))
        self.assertTrue(is_need_death(
            "died of hunger (hunger counter 1; no food "
            "available)"))
        self.assertFalse(is_need_death(
            "died of thirst while insane (raving; thirst 1)"))
        self.assertFalse(is_need_death(
            "unknown — no history recorded for this dwarf"))
        self.assertFalse(is_need_death("died of wounds (2 "
                                        "wounds in the last "
                                        "sample)"))
        self.assertFalse(is_need_death(None))
        self.assertFalse(is_need_death(42))

    def test_world_history_and_combat_rows_untouched(self):
        # ~3,959 anonymous world-history rows plus combat deaths:
        # none is a need-death, so none is ever a candidate.
        for uid in (101, 102, 103):
            self._death(uid, 9000 + uid,
                        "unknown — no history recorded for this "
                        "dwarf", "")
        self._sample(201, 1200, thirst=1000, hunger=1000,
                     mood=-1)
        self._death(201, 1300, "died of wounds (2 wounds in the "
                     "last sample)", "1200")
        self._death(202, 1300, "slain by a goblin maceman", "")
        self.assertEqual(rediag_stale_deaths(self.store,
                                             apply=True), [])
        causes = {(d["unit_id"], d["cause"])
                  for d in self.store.deaths()}
        self.assertIn((201, "died of wounds (2 wounds in the "
                        "last sample)"), causes)
        self.assertIn((202, "slain by a goblin maceman"), causes)

    def test_held_when_history_gone(self):
        # A need-death whose samples were wiped (rewind-clear)
        # re-diagnoses to "unknown" — held, never clobbered.
        self._death(42, 1300,
                    "died of thirst (thirst counter 25000, "
                    "drinks at 20,000; no drink available)",
                    "1200")
        (r,) = rediag_stale_deaths(self.store, apply=True)
        self.assertEqual(r.status, "held")
        self.assertIn("unknown", r.new_cause)
        self.assertEqual(
            self.store.deaths()[0]["cause"],
            "died of thirst (thirst counter 25000, drinks at "
            "20,000; no drink available)")

    def test_cli_dry_run_then_apply(self):
        self._sample(13522, 135097064, thirst=71545,
                     hunger=107825, mood=6, mood_name="Raving",
                     name="Goden Zonurvad")
        self._death(13522, 135100519,
                    "died of thirst (thirst counter 71545, "
                    "drinks at 20,000; no drink available)",
                    "135097064")
        self.store.close()
        db = Path(self.tmp.name) / "world.db"
        script = ROOT / "scripts" / "rediag_deaths.py"
        dry = subprocess.run(
            [sys.executable, str(script), "--db", str(db)],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("DRY RUN", dry.stdout)
        self.assertIn("rewritten: 1", dry.stdout)
        self.assertIn("while insane (raving", dry.stdout)
        check = Store(db)
        try:
            self.assertIn("no drink available",
                          check.deaths()[0]["cause"])
        finally:
            check.close()
        applied = subprocess.run(
            [sys.executable, str(script), "--db", str(db),
             "--apply"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertIn("APPLY", applied.stdout)
        check = Store(db)
        try:
            self.assertIn("while insane (raving",
                          check.deaths()[0]["cause"])
            self.assertEqual(check.deaths()[0]["fort"], FORT)
        finally:
            check.close()
        missing = subprocess.run(
            [sys.executable, str(script), "--db",
             str(Path(self.tmp.name) / "nope.db")],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()

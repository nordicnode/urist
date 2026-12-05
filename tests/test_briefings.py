"""Tests for situation briefings (GOAL.md step 5, layer 5).

When an event fires, it carries a short briefing: what this is,
what usually matters, the options, and the cost of ignoring it.
The briefing text is static (curated from the DF wiki); the wiki
references are the top pages for the event kind, fetched once and
cached.
"""

import http.client
import json
import os
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions, attention, briefings  # noqa: E402
from dfagent_harness.events import EventBus  # noqa: E402
from dfagent_harness.server import create_server  # noqa: E402
from dfhack_rpc import DFHackClient, DFHackError  # noqa: E402
from wiki_fixture import WikiFixtureMixin  # noqa: E402

HOST = os.environ.get("DFH_TEST_HOST", "127.0.0.1")
PORT = int(os.environ.get("DFH_TEST_PORT", "5000"))
LIVE_DISABLED = os.environ.get("DFH_TEST_LIVE", "1") == "0"


def _game_is_up():
    if LIVE_DISABLED:
        return False
    try:
        with DFHackClient(HOST, PORT, timeout=3.0) as client:
            client.get_version()
    except DFHackError:
        return False
    return True


class TestBriefingsOffline(WikiFixtureMixin, unittest.TestCase):
    # Runs against the repo-local fixture dfq.py (see wiki_fixture.py),
    # not the external DF wiki export, so the offline suite is hermetic.
    def setUp(self):
        super().setUp()
        briefings.clear_wiki_cache()

    def test_known_kind_has_all_four_fields(self):
        b = briefings.brief_for("new_arrival")
        self.assertIsNotNone(b)
        for field in ("what", "matters", "options", "cost"):
            self.assertIn(field, b)
            self.assertGreater(len(b[field]), 20)
        self.assertEqual(b["kind"], "new_arrival")

    def test_wiki_refs_are_real_pages(self):
        b = briefings.brief_for("strange_mood")
        self.assertIn("wiki", b)
        self.assertGreater(len(b["wiki"]), 0)
        slugs = [w["slug"] for w in b["wiki"]]
        self.assertIn("strange-mood", slugs)

    def test_unknown_kind_is_none(self):
        self.assertIsNone(briefings.brief_for("snapshot"))
        self.assertIsNone(briefings.brief_for("bogus_kind"))

    def test_every_briefing_kind_is_covered(self):
        # The kinds the harness can surface must all have a briefing.
        for kind in ("new_arrival", "citizen_new", "hostile",
                     "invasion", "strange_mood", "caravan",
                     "unit_death", "low_drink", "low_food"):
            self.assertIsNotNone(briefings.brief_for(kind), kind)

    def test_unit_death_briefing_qualifies_supply_failure(self):
        # The unqualified claim ("One death from thirst means the
        # drink supply is failing") mislabels an insanity death
        # as a supply failure — the briefing must carry the
        # exception and point at the diagnosis/slab instead.
        b = briefings.brief_for("unit_death")
        self.assertNotIn(
            "One death from thirst means the drink supply is "
            "failing", b["matters"])
        self.assertIn("usually means the drink supply is failing",
                      b["matters"])
        self.assertIn("unless the dwarf was insane", b["matters"])
        self.assertIn("melancholy, raving, berserk", b["matters"])
        self.assertIn("read the cause in the death line before "
                      "brewing", b["matters"])
        self.assertIn("lay a slab for a dwarf who died insane",
                      b["options"])

    def test_no_briefing_names_a_query_route(self):
        # Audit finding #9: briefings render into the live
        # snapshot, where query actions are rejected — no
        # briefing may name a /v1/ route or tell the model to
        # query. The facts live in the prose itself.
        for kind, b in briefings.BRIEFINGS.items():
            for field in ("what", "matters", "options", "cost"):
                text = b.get(field) or ""
                self.assertNotIn("/v1/", text, kind)
                self.assertNotIn("query", text, kind)

    def test_low_drink_briefing_has_wiki_refs(self):
        # The low-drink briefing is the one the model faces every
        # run (drink is the fort's most common killer) — its wiki
        # refs must be real brewing pages, not empty. There is no
        # standalone "Brewing" page in the DF wiki; brewing is
        # covered on the Still page, so that is the expected slug.
        b = briefings.brief_for("low_drink")
        self.assertIsNotNone(b)
        self.assertGreater(len(b.get("wiki") or []), 0)
        slugs = [w["slug"] for w in b["wiki"]]
        self.assertIn("still", slugs)

    def test_hostile_and_invasion_promise_nothing(self):
        # R2-10 wiring (MILITARY.md phase 1): the briefings used to
        # promise "muster the military" and "seal the entrance" —
        # neither exists. The options now name only what the
        # harness can actually do today: watch, hold paused, log.
        # The seal half has since landed (lock_door), so the
        # invasion briefing names the real seal instead of
        # claiming none exists — but "muster the military" is
        # still a promise nothing can keep.
        hostile = briefings.brief_for("hostile")
        self.assertIn("Watch the hostile and keep work away",
                      hostile["options"])
        self.assertIn("no military to muster", hostile["options"])
        self.assertNotIn("Muster the military", hostile["options"])
        self.assertNotIn("seal the entrance", hostile["options"])
        invasion = briefings.brief_for("invasion")
        self.assertIn("Hold the game paused", invasion["options"])
        self.assertIn("locks the fort's doors", invasion["options"])
        self.assertIn("no military to muster", invasion["options"])
        self.assertNotIn("no entrance seal yet",
                         invasion["options"])
        self.assertNotIn("Seal the entrance immediately",
                         invasion["options"])
        self.assertNotIn("muster the military", invasion["options"])
        new_arrival = briefings.brief_for("new_arrival")
        self.assertIn("locks the fort's doors",
                      new_arrival["options"])
        self.assertNotIn("muster the military",
                         new_arrival["options"])
        cavern = briefings.brief_for("cavern_creature")
        self.assertIn("locks the fort's doors", cavern["options"])
        self.assertNotIn("muster the military", cavern["options"])

    def test_attention_arrival_carries_briefing(self):
        # build_attention attaches the briefing to arrival items.
        class FakeDetector:
            arrivals = [{
                "tick": 169650, "at_baseline": True,
                "data": {"kind": "visitor", "unit_id": 5490,
                         "race": "TROLL", "pos": [38, 176, 124],
                         "dist_nearest_citizen": 40},
            }]

        state = {"status": {"year_tick": 169650},
                 "units": {"citizens": [], "hostiles": []},
                 "stocks": {}}
        items = attention.build_attention(state, FakeDetector())
        arrivals = [i for i in items if i["kind"] == "new_arrival"]
        self.assertEqual(len(arrivals), 1)
        b = arrivals[0].get("briefing")
        self.assertIsNotNone(b)
        self.assertIn("what", b)
        self.assertIn("cost", b)


@unittest.skipUnless(_game_is_up(), "no live game on %s:%d" % (HOST, PORT))
class TestBriefingsLive(unittest.TestCase):
    """The briefing on a real attention item, served live."""

    @classmethod
    def setUpClass(cls):
        cls.client = DFHackClient(HOST, PORT, timeout=180.0)
        cls.client.connect()
        cls.was_paused = actions.get_paused(cls.client)
        if not cls.was_paused:
            actions.set_paused(cls.client, True)
        cls.bus = EventBus()
        from dfagent_harness import events as ev_mod
        cls.poller = ev_mod.EventPoller(cls.client, cls.bus,
                                        slow_interval=3600)
        cls.poller.poll_once()  # baseline: detector records arrivals
        cls.server = create_server(
            cls.bus, host="127.0.0.1", port=0, client=cls.client,
            poller=cls.poller)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(
            target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        if not cls.was_paused:
            actions.set_paused(cls.client, False)
        cls.client.close()

    def test_attention_items_carry_briefings(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                         timeout=60)
        conn.request("GET", "/v1/attention")
        resp = conn.getresponse()
        payload = json.loads(resp.read())
        conn.close()
        self.assertEqual(resp.status, 200)
        items = payload.get("items") or payload.get("attention") or []
        # The fort has baseline arrivals (wildlife/visitors), so
        # there should be arrival items, each with a briefing.
        arrivals = [i for i in items if i.get("kind") == "new_arrival"]
        self.assertGreater(len(arrivals), 0)
        for item in arrivals:
            b = item.get("briefing")
            self.assertIsNotNone(b, item)
            self.assertIn("what", b)
            self.assertIn("cost", b)


if __name__ == "__main__":
    unittest.main()

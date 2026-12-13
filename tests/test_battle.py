"""R2-30 battle play-by-play persistence.

Fixtures use live-observed shapes: military.assess_threat
output (hostiles id/race/pos/distance, tier none/far/near/
critical, citizen_count), shelter goal keys from planner
(threat:shelter_burrow/alert/stand_down, threat:seal:bldg_N),
Store death rows with ABSOLUTE ticks.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.battle import (
    BattleTracker, assemble_play_by_play, validate_battle_event)
from dfagent_harness.planner import Decision, Journal


def _assessment(hostiles, tier, citizens=7, nearest=None):
    return {"hostiles": hostiles, "tier": tier,
            "citizen_count": citizens,
            "nearest_distance": nearest,
            "hostile_count": len(hostiles)}


def _hostile(uid, dist, race="undead human", pos=(43, 0, 54)):
    return {"id": uid, "race": race, "pos": list(pos),
            "distance": dist}


class TestTracker:
    def test_spawn_tier_gone_clear_sequence(self):
        t = BattleTracker()
        assert t.observe(332, 1000, _assessment([], "none")) == []
        ev = t.observe(332, 303966, _assessment(
            [_hostile(1, 99), _hostile(2, 101)], "far",
            nearest=99))
        assert [e["kind"] for e in ev] == [
            "battle_spawn", "battle_spawn", "battle_tier"]
        assert ev[0]["race"] == "undead human"
        assert ev[0]["pos"] == [43, 0, 54]
        assert ev[2]["prev_tier"] == "none"
        assert ev[2]["tier"] == "far"
        # Same state again: change-only, nothing re-recorded.
        assert t.observe(332, 304000, _assessment(
            [_hostile(1, 98), _hostile(2, 100)], "far",
            nearest=98)) == []
        ev = t.observe(332, 310000, _assessment(
            [_hostile(1, 9)], "near", nearest=9))
        assert [e["kind"] for e in ev] == [
            "battle_hostile_gone", "battle_tier"]
        assert ev[0]["unit_id"] == 2
        ev = t.observe(332, 320000, _assessment([], "none"))
        assert [e["kind"] for e in ev] == [
            "battle_hostile_gone", "battle_tier", "battle_clear"]

    def test_fort_fall_once_and_tier_not_none_mid_siege(self):
        t = BattleTracker()
        t.observe(332, 100, _assessment(
            [_hostile(1, 3)], "critical", citizens=1, nearest=3))
        # assess_threat reads tier none with no citizens left.
        ev = t.observe(332, 200, _assessment(
            [_hostile(1, None)], "none", citizens=0))
        kinds = [e["kind"] for e in ev]
        assert kinds == ["battle_fort_fall"]
        assert ev[0]["tier"] == "critical"
        # Still fallen: no duplicate fall.
        assert t.observe(332, 300, _assessment(
            [_hostile(1, None)], "none", citizens=0)) == []

    def test_seed_restart_and_rewind(self):
        t = BattleTracker()
        events = t.observe(332, 1000, _assessment(
            [_hostile(1, 50)], "far", nearest=50))
        events += t.observe(332, 2000, _assessment(
            [_hostile(1, 10), _hostile(2, 12)], "near",
            nearest=10))
        # Restart mid-siege: seeded tracker re-spawns nothing.
        t2 = BattleTracker()
        t2.seed(events)
        assert t2.observe(332, 2100, _assessment(
            [_hostile(1, 9), _hostile(2, 11)], "near",
            nearest=9)) == []
        # Rewind to before hostile 2: it spawns again, and the
        # tier replays from far.
        t3 = BattleTracker()
        t3.seed(events, until=(332, 1500))
        ev = t3.observe(332, 1600, _assessment(
            [_hostile(1, 40), _hostile(2, 42)], "far",
            nearest=40))
        assert [e["kind"] for e in ev] == ["battle_spawn"]
        assert ev[0]["unit_id"] == 2

    @pytest.mark.parametrize("bad", [
        {"hostiles": "x", "tier": "far", "citizen_count": 7},
        {"hostiles": [], "tier": "spicy", "citizen_count": 7},
        {"hostiles": [{"id": "a"}], "tier": "far",
         "citizen_count": 7},
        {"hostiles": [{"id": 1, "pos": [1, 2]}], "tier": "far",
         "citizen_count": 7},
        "not-a-dict",
    ])
    def test_malformed_assessment_raises(self, bad):
        with pytest.raises((TypeError, ValueError)):
            BattleTracker().observe(332, 1, bad)


class TestJournalPersistence:
    def test_dedupe_and_replay_merge(self, tmp_path):
        journal = Journal(tmp_path / "journal.db")
        t = BattleTracker()
        events = t.observe(332, 303966, _assessment(
            [_hostile(1, 99), _hostile(2, 101), _hostile(3, 102)],
            "far", nearest=99))
        for ev in events:
            assert journal.log_battle_event(ev) is True
            # Deterministic key: re-write is a no-op.
            assert journal.log_battle_event(ev) is False
        assert len(journal.battle_events()) == len(events)
        journal.log_decision(
            Decision(1, "threat", "create the Shelter burrow",
                     "3 hostile(s) on the map", "create_burrow",
                     {}, goal_key="threat:shelter_burrow"),
            tick=304000, year=332, ok=True, fallback_reason="decider_rule")
        journal.log_decision(
            Decision(1, "needs", "brew", "low drink", "queue_job",
                     {}, goal_key="drink:brew"),
            tick=304100, year=332, ok=True, fallback_reason="decider_rule")
        deaths = [{"unit_id": 10, "name": "Urist",
                   "tick": 332 * 403200 + 310053,
                   "cause": "bled out"}]
        replay = journal.battle_play_by_play(
            deaths, until=(332, 320000))
        kinds = [e["kind"] for e in replay["entries"]]
        assert kinds.count("battle_spawn") == 3
        assert "battle_tier" in kinds
        assert "shelter_decision" in kinds
        assert "death" in kinds
        ticks = [e["tick"] for e in replay["entries"]]
        assert ticks == sorted(ticks)
        death = next(e for e in replay["entries"]
                     if e["kind"] == "death")
        assert (death["year"], death["tick"]) == (332, 310053)
        # Rewind bound: until before the death excludes it and
        # the shelter row, keeps the spawns.
        replay2 = journal.battle_play_by_play(
            deaths, until=(332, 303999))
        kinds2 = [e["kind"] for e in replay2["entries"]]
        assert "death" not in kinds2
        assert "shelter_decision" not in kinds2
        assert kinds2.count("battle_spawn") == 3

    def test_corrupt_row_skipped_not_guessed(self, tmp_path):
        journal = Journal(tmp_path / "journal.db")
        journal.log_event("battle_spawn", "{not json",
                          tick=5, year=332)
        journal.log_event("battle_spawn", '{"kind": "battle_spawn"}',
                          tick=6, year=332)
        assert journal.battle_events() == []

    def test_malformed_event_raises_at_write(self, tmp_path):
        journal = Journal(tmp_path / "journal.db")
        with pytest.raises((TypeError, ValueError)):
            journal.log_battle_event({"kind": "battle_spawn"})
        with pytest.raises((TypeError, ValueError)):
            validate_battle_event({
                "kind": "battle_tier", "tick": 1, "year": 332,
                "tier": "far", "hostile_count": 1,
                "key": "wrong"})


class TestDaemonWiring:
    def test_observe_battle_and_season_producer(self, tmp_path):
        from dfagent_harness.daemon import Daemon, DaemonConfig
        daemon = Daemon(config=DaemonConfig(), state_dir=tmp_path)
        try:
            state = {
                "status": {"year": 332, "year_tick": 303966,
                           "population": {"citizens": 7}},
                "units": {
                    "citizens": [{"id": 10, "pos": [105, 99, 55]}],
                    "hostiles": [
                        {"id": 1, "race": "HUMAN",
                         "pos": [43, 0, 54]},
                        {"id": 2, "race": "HUMAN",
                         "pos": [44, 0, 54]},
                        {"id": 3, "race": "HUMAN",
                         "pos": [45, 0, 54]}]}}
            written = daemon._observe_battle(state)
            assert written == 4  # 3 spawns + tier none->far
            # Re-observe same tick: dedupe, nothing new.
            assert daemon._observe_battle(state) == 0
            events = daemon._season_journal_events(
                302400, 403199, year=332)
            battle = [e for e in events if e["kind"] == "battle"]
            assert len(battle) == 4
            assert "battle_spawn" in battle[0]["detail"]
            # Wrong year: another season's battle, excluded.
            assert daemon._season_journal_events(
                302400, 403199, year=331) == []
            # Malformed clock records nothing.
            assert daemon._observe_battle({"status": {}}) == 0
        finally:
            daemon.journal.close()
            daemon.store.close()


class TestRoute:
    def test_battle_route_offline(self, tmp_path):
        import http.client
        import json
        import threading
        import types

        from dfagent_harness.events import EventBus
        from dfagent_harness.server import create_server
        journal = Journal(tmp_path / "journal.db")
        t = BattleTracker()
        for ev in t.observe(332, 303966, _assessment(
                [_hostile(1, 99)], "far", nearest=99)):
            journal.log_battle_event(ev)
        stub = types.SimpleNamespace(
            state_dir=tmp_path, journal=journal,
            store=types.SimpleNamespace(deaths=lambda: []),
            _battle_last_clock=(332, 310000),
            _season_dwarf_name=lambda uid: None)
        server = create_server(EventBus(), host="127.0.0.1",
                               port=0, daemon=stub)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever,
                                  daemon=True)
        thread.start()
        try:
            def _get(path):
                conn = http.client.HTTPConnection(
                    "127.0.0.1", port, timeout=5)
                conn.request("GET", path)
                resp = conn.getresponse()
                body = resp.read()
                conn.close()
                return resp.status, json.loads(body)
            status, data = _get("/v1/history?battle=1")
            assert status == 200
            assert data["count"] == 2  # spawn + tier
            status, data = _get("/v1/history?battle=1&year=999")
            assert status == 200 and data["count"] == 0
            for bad in ("/v1/history?battle=",
                        "/v1/history?battle=1&q=death",
                        "/v1/history?battle=1&limit=0"):
                status, _ = _get(bad)
                assert status == 400, bad
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            journal.close()


class TestAssemble:
    def test_skipped_and_limit(self):
        replay = assemble_play_by_play(
            [], [{"goal_key": "threat:shelter_alert",
                  "tick": None, "year": 332},
                 {"goal_key": "drink:brew", "tick": 1,
                  "year": 332}],
            [{"unit_id": 1, "tick": "x"}],
            limit=5)
        assert replay["entries"] == []
        assert replay["skipped"] == 2
        with pytest.raises((TypeError, ValueError)):
            assemble_play_by_play([], [], [], limit=0)


class TestSiegeUnsealed:
    """Daemon siege window: short advance while siege-scale
    hostiles are up and the shelter is not sealed."""

    def _state(self, door_forbidden=True, alert_up=True):
        return {
            "buildings": {"list": [
                {"id": 41, "type": "Door",
                 "center": [97, 96, 41],
                 "forbidden": door_forbidden}]},
            "burrows": {
                "burrows": [{"id": 0, "name": "Shelter",
                             "tiles": 9, "units": [],
                             "bbox": [98, 95, 41, 100, 97, 41]}],
                "alerts": [
                    {"id": 0, "name": "Inactive", "burrows": []},
                    {"id": 2, "name": "Shelter Alert",
                     "burrows": [0]}],
                "civ_alert_idx": 1 if alert_up else 0}}

    def test_sealed_siege_reads_clear(self):
        from dfagent_harness.daemon import _siege_unsealed
        assert not _siege_unsealed(self._state(), [1, 2, 3])

    def test_unlocked_door_or_alert_down_is_unsealed(self):
        from dfagent_harness.daemon import _siege_unsealed
        assert _siege_unsealed(
            self._state(door_forbidden=False), [1, 2, 3])
        assert _siege_unsealed(
            self._state(alert_up=False), [1, 2, 3])

    def test_no_door_and_small_counts(self):
        from dfagent_harness.daemon import _siege_unsealed
        state = self._state()
        state["buildings"]["list"] = []
        assert _siege_unsealed(state, [1, 2, 3])
        assert not _siege_unsealed(self._state(), [1, 2])
        assert not _siege_unsealed({}, "bogus")
        assert _siege_unsealed({}, [1, 2, 3])

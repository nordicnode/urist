"""Cross-tick derivation caches (tick-collect-latency ranked plan
items 1+2): _derive_sites and _derive_gather_box served across
planner ticks while the collect-derived invalidation key matches
and both TTLs (planner ticks + wall) hold.

Pinned here: hit (no re-probe, identical output, derivation stamps
not refreshed, mutation isolation), miss on every key part
(building count/move, areas, blocked sites; gather field levels /
building count / season), TTL expiry both ways, partial/failed
derivations never cached, malformed state/entry failing open to
recompute, and snapshot equivalence between a miss and a hit.
Gather-box-cost: the cache stores the shrub FIELD and rescores it
fresh against the jobbed set / centre / picked-out memory, so
those changes hit (no re-probe) with an updated box — the old
jobbed-set key missed every tick while gathering.
"""

import copy
import math
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.assembler import assemble  # noqa: E402
from dfagent_harness.daemon import (  # noqa: E402
    DERIVE_SITES_CACHE_MAX_AGE_S,
    DERIVE_SITES_CACHE_TICKS,
    GATHER_BOX_CACHE_MAX_AGE_S,
    GATHER_BOX_CACHE_TICKS,
    Daemon,
    DaemonConfig,
    _areas_fingerprint,
    _buildings_fingerprint,
    _derivation_cache_fresh,
    _gather_jobbed,
    _parse_shrub_field,
    _score_gather_field,
    _season_key,
)


class _JournalStub:
    def __init__(self):
        self.events = []

    def log_event(self, kind, detail, tick=None):
        self.events.append((kind, detail))

    def kinds(self):
        return [k for k, _ in self.events]


def _areas(surface_z=175):
    return {"surface_z": surface_z,
            "areas": [{"id": "area_0001", "kind": "surface",
                       "bbox": {"x0": 0, "y0": 0, "z0": surface_z,
                                "x1": 191, "y1": 191,
                                "z1": surface_z}}]}


def _daemon(tmp, ticks=10):
    daemon = Daemon(config=DaemonConfig(), state_dir=Path(tmp))
    daemon.journal = _JournalStub()
    daemon.planner = SimpleNamespace(ticks=ticks)
    daemon.server = mock.Mock()
    daemon.server.spatial_cache = {"areas": _areas()}
    daemon.client = mock.Mock()
    return daemon


def _close(daemon):
    daemon.store.close()


def _building(bid=7, x=93, y=105, z=175):
    return {"id": bid, "type": "Workshop", "subtype": "Carpenters",
            "x1": x, "y1": y, "x2": x + 2, "y2": y + 2, "z": z,
            "center": [x + 1, y + 1, z]}


def _sites_state(buildings=None, citizen=(94, 106, 175)):
    return {
        "buildings": {"list": buildings
                      if buildings is not None else [_building()]},
        "units": {"citizens": [{"id": 1, "pos": list(citizen)}]},
        "jobs": {"list": []},
    }


class _SitesProbe:
    """Counting placement.find_sites stand-in."""

    def __init__(self, deadline_kinds=(), fail_kinds=()):
        self.calls = []
        self.deadline_kinds = set(deadline_kinds)
        self.fail_kinds = set(fail_kinds)

    def __call__(self, client, kind, w, h, centre, z, from_pos,
                 limit=5, ctx=None, **kw):
        self.calls.append(kind)
        if kind in self.fail_kinds:
            raise RuntimeError("probe exploded")
        out = {"sites": [{"pos": [97, 96, z], "kind": kind,
                           "width": w, "height": h,
                           "reachable": True, "score": 80,
                           "why": "near centre"}],
               "blocked": []}
        if kind in self.deadline_kinds:
            out["deadline_hit"] = True
        return out


def _derive_sites(daemon, state, probe):
    daemon._derive_dig_site = lambda state: None
    with mock.patch("dfagent_harness.placement.find_sites",
                    side_effect=probe), \
            mock.patch(
                "dfagent_harness.placement.build_score_context",
                return_value=SimpleNamespace()):
        return daemon._derive_sites(state)


class DeriveSitesCacheTests(unittest.TestCase):
    def test_hit_skips_searches_and_returns_identical_sites(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            out1 = _derive_sites(daemon, _sites_state(), probe)
            calls_after_miss = len(probe.calls)
            self.assertGreater(calls_after_miss, 0)
            placement1 = copy.deepcopy(daemon._placement_cache)
            stamp1 = daemon._sites_cache_at
            self.assertGreater(stamp1, 0)
            # Citizens move between ticks (the from-point): that
            # alone must not invalidate.
            daemon.planner.ticks += 1
            out2 = _derive_sites(
                daemon, _sites_state(citizen=(60, 60, 175)), probe)
            self.assertEqual(len(probe.calls), calls_after_miss,
                             "hit must not re-run find_sites")
            self.assertEqual(out2, out1)
            self.assertEqual(daemon._placement_cache, placement1)
            self.assertEqual(daemon._sites_cache_at, stamp1,
                             "hit must not refresh the derivation "
                             "stamp (freshness must stay honest)")
            self.assertIn("derive_sites_cache", daemon.journal.kinds())
            self.assertEqual(daemon._placement_cache_at,
                             daemon._derive_sites_cache_entry[
                                 "placement_at"],
                             "placement stamp also stays at "
                             "derivation time")
            _close(daemon)

    def test_hit_is_mutation_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            out1 = _derive_sites(daemon, _sites_state(), probe)
            out1["workshop_sites"].append((1, 1, 1))
            daemon._placement_cache["workshop"].append(
                {"pos": [1, 1, 1]})
            daemon.planner.ticks += 1
            out2 = _derive_sites(daemon, _sites_state(), probe)
            self.assertNotIn((1, 1, 1), out2["workshop_sites"])
            self.assertNotIn({"pos": [1, 1, 1]},
                             daemon._placement_cache["workshop"])
            _close(daemon)

    def test_building_count_change_misses(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            _derive_sites(daemon, _sites_state(), probe)
            n = len(probe.calls)
            daemon.planner.ticks += 1
            _derive_sites(daemon, _sites_state(
                buildings=[_building(), _building(bid=8, x=100)]),
                probe)
            self.assertGreater(len(probe.calls), n)
            _close(daemon)

    def test_same_count_building_move_misses(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            _derive_sites(daemon, _sites_state(), probe)
            n = len(probe.calls)
            daemon.planner.ticks += 1
            _derive_sites(daemon, _sites_state(
                buildings=[_building(x=94)]), probe)
            self.assertGreater(len(probe.calls), n)
            _close(daemon)

    def test_blocked_site_record_misses(self):
        # A site that failed a build since the derivation must
        # not be re-served from cache.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            _derive_sites(daemon, _sites_state(), probe)
            n = len(probe.calls)
            daemon._blocked_sites.record(
                "workshop", 3, 3, (97, 96, 175), "site not free: x")
            daemon.planner.ticks += 1
            _derive_sites(daemon, _sites_state(), probe)
            self.assertGreater(len(probe.calls), n)
            _close(daemon)

    def test_areas_change_misses(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            _derive_sites(daemon, _sites_state(), probe)
            n = len(probe.calls)
            daemon.server.spatial_cache = {"areas": _areas(174)}
            daemon.planner.ticks += 1
            _derive_sites(daemon, _sites_state(), probe)
            self.assertGreater(len(probe.calls), n)
            _close(daemon)

    def test_planner_tick_ttl(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp, ticks=10)
            probe = _SitesProbe()
            _derive_sites(daemon, _sites_state(), probe)
            n = len(probe.calls)
            daemon.planner.ticks = 10 + DERIVE_SITES_CACHE_TICKS - 1
            _derive_sites(daemon, _sites_state(), probe)
            self.assertEqual(len(probe.calls), n,
                             "last TTL tick still hits")
            daemon.planner.ticks = 10 + DERIVE_SITES_CACHE_TICKS
            _derive_sites(daemon, _sites_state(), probe)
            self.assertGreater(len(probe.calls), n,
                               "TTL expiry re-derives")
            _close(daemon)

    def test_wall_ttl_and_future_stamp_miss(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            _derive_sites(daemon, _sites_state(), probe)
            n = len(probe.calls)
            daemon._derive_sites_cache_entry["at"] = (
                time.monotonic() - DERIVE_SITES_CACHE_MAX_AGE_S - 1)
            _derive_sites(daemon, _sites_state(), probe)
            self.assertGreater(len(probe.calls), n)
            n = len(probe.calls)
            daemon._derive_sites_cache_entry["at"] = (
                time.monotonic() + 60)
            _derive_sites(daemon, _sites_state(), probe)
            self.assertGreater(len(probe.calls), n,
                               "a future stamp is malformed: miss")
            _close(daemon)

    def test_partial_derivation_never_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe(deadline_kinds={"workshop"})
            out = _derive_sites(daemon, _sites_state(), probe)
            self.assertTrue(out.get("derive_partial"))
            self.assertIsNone(daemon._derive_sites_cache_entry)
            n = len(probe.calls)
            daemon.planner.ticks += 1
            _derive_sites(daemon, _sites_state(), probe)
            self.assertGreater(len(probe.calls), n)
            _close(daemon)

    def test_failed_search_never_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe(fail_kinds={"furniture"})
            out = _derive_sites(daemon, _sites_state(), probe)
            self.assertEqual(out["bed_sites"], [])
            self.assertIsNone(daemon._derive_sites_cache_entry)
            n = len(probe.calls)
            daemon.planner.ticks += 1
            _derive_sites(daemon, _sites_state(), probe)
            self.assertGreater(len(probe.calls), n)
            _close(daemon)

    def test_malformed_buildings_derive_uncached(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            state = _sites_state(buildings=[{"center": "bad"}])
            out = _derive_sites(daemon, state, probe)
            self.assertIsInstance(out, dict)
            self.assertIsNone(daemon._derive_sites_cache_entry)
            n = len(probe.calls)
            daemon.planner.ticks += 1
            _derive_sites(daemon, state, probe)
            self.assertGreater(len(probe.calls), n)
            _close(daemon)

    def test_malformed_cache_entry_fails_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            _derive_sites(daemon, _sites_state(), probe)
            good = daemon._derive_sites_cache_entry
            bad_entries = [
                "junk", 42, [], {},
                {**good, "at": "soon"},
                {**good, "at": math.nan},
                {**good, "planner_tick": "10"},
                {**good, "value": "junk"},
                {**good, "placement": []},
                {**good, "placement_at": None},
                {**good, "key": ("other",)},
            ]
            for bad in bad_entries:
                daemon._derive_sites_cache_entry = copy.deepcopy(bad) \
                    if isinstance(bad, dict) else bad
                n = len(probe.calls)
                out = _derive_sites(daemon, _sites_state(), probe)
                self.assertIsInstance(out, dict, repr(bad))
                self.assertGreater(len(probe.calls), n, repr(bad))
            _close(daemon)

    def test_get_placement_subtype_entry_survives_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _SitesProbe()
            _derive_sites(daemon, _sites_state(), probe)
            daemon._placement_cache["stockpile:refuse"] = [
                {"pos": [50, 50, 175]}]
            daemon.planner.ticks += 1
            _derive_sites(daemon, _sites_state(), probe)
            self.assertEqual(
                daemon._placement_cache.get("stockpile:refuse"),
                [{"pos": [50, 50, 175]}])
            _close(daemon)


def _shrub(x, y, z=175, marked=False, brewable=True, edible=False,
           dead=False):
    flags = ((1 if marked else 0) + (2 if brewable else 0)
             + (4 if edible else 0) + (8 if dead else 0))
    return f"{x},{y},{z},{flags};"


def _gather_state(jobs=(), citizen=(97, 97, 175), year_tick=361371):
    # status clock: live Zokunthob scratch values (year 1051,
    # year_tick 361371, winter) — the season is in the field key.
    return {"units": {"citizens": [{"id": 1, "pos": list(citizen)}]},
            "buildings": {"list": []},
            "jobs": {"list": list(jobs)},
            "status": {"year": 1051, "year_tick": year_tick}}


class _GatherProbe:
    def __init__(self, shrubs=None, ok=True, raises=False):
        self.shrubs = shrubs if shrubs is not None else [
            _shrub(100, 100), _shrub(101, 100), _shrub(100, 101)]
        self.ok = ok
        self.raises = raises
        self.calls = 0

    def __call__(self, client, name, params, **kw):
        self.calls += 1
        if self.raises:
            raise RuntimeError("probe exploded")
        assert name == "probe_shrubs.lua", name
        return {"ok": self.ok, "field": "".join(self.shrubs)}


def _derive_gather(daemon, state, probe):
    with mock.patch("dfagent_harness.actions._run_helper",
                    side_effect=probe):
        return daemon._derive_gather_box(state)


class GatherBoxCacheTests(unittest.TestCase):
    def test_hit_skips_probe_and_restores_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            box1 = _derive_gather(daemon, _gather_state(), probe)
            self.assertEqual(box1, (95, 95, 175, 105, 105, 175))
            self.assertEqual(daemon._gather_brewable_unmarked, 3)
            daemon._gather_brewable_unmarked = 999  # clobber
            daemon.planner.ticks += 1
            box2 = _derive_gather(daemon, _gather_state(), probe)
            self.assertEqual(probe.calls, 1, "hit must not re-probe")
            self.assertEqual(box2, box1)
            self.assertEqual(daemon._gather_brewable_unmarked, 3,
                             "hit rescores the field's count")
            diag = [d for k, d in daemon.journal.events
                    if k == "gather_box_diag"]
            self.assertEqual(len(diag), 2,
                             "one diag row per call, hit included")
            self.assertIn("cache_hit", diag[1])
            _close(daemon)

    def test_none_box_is_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe(shrubs=[_shrub(100, 100,
                                                marked=True)])
            self.assertIsNone(
                _derive_gather(daemon, _gather_state(), probe))
            self.assertEqual(daemon._gather_brewable_unmarked, 0)
            daemon.planner.ticks += 1
            self.assertIsNone(
                _derive_gather(daemon, _gather_state(), probe))
            self.assertEqual(probe.calls, 1,
                             "the tick warm-up re-ask is free")
            _close(daemon)

    def test_jobbed_set_change_rescores_without_reprobe(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            _derive_gather(daemon, _gather_state(), probe)
            daemon.planner.ticks += 1
            jobs = [{"id": 1, "type": "GatherPlants",
                     "pos": [100, 100, 175]},
                    {"id": 2, "type": "GatherPlants",
                     "pos": [101, 100, 175]},
                    {"id": 3, "type": "GatherPlants",
                     "pos": [100, 101, 175]}]
            box = _derive_gather(daemon, _gather_state(jobs=jobs),
                                 probe)
            self.assertEqual(probe.calls, 1,
                             "designating (jobs spawn) rescores "
                             "the cached field, no re-probe")
            self.assertIsNone(box, "all jobbed: no re-designation")
            self.assertEqual(daemon._gather_brewable_unmarked, 0)
            _close(daemon)

    def test_unrelated_job_change_still_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            _derive_gather(daemon, _gather_state(), probe)
            daemon.planner.ticks += 1
            jobs = [{"id": 1, "type": "FellTree",
                     "pos": [100, 100, 175]}]
            _derive_gather(daemon, _gather_state(jobs=jobs), probe)
            self.assertEqual(probe.calls, 1)
            _close(daemon)

    def test_picked_out_record_rescores_without_reprobe(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            box = _derive_gather(daemon, _gather_state(), probe)
            daemon._picked_out_areas.record(box)
            daemon.planner.ticks += 1
            box2 = _derive_gather(daemon, _gather_state(), probe)
            self.assertEqual(probe.calls, 1,
                             "picked-out is not in the field key")
            self.assertEqual(box2, box,
                             "the field proves the box; the stale "
                             "picked-out record is cleared")
            _close(daemon)

    def test_centre_change_rescores_without_reprobe(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            _derive_gather(daemon, _gather_state(), probe)
            daemon.planner.ticks += 1
            box = _derive_gather(
                daemon, _gather_state(citizen=(50, 50, 175)), probe)
            self.assertEqual(probe.calls, 1,
                             "centre is scoring input, not field")
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            _close(daemon)

    def test_season_change_misses(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            _derive_gather(daemon, _gather_state(), probe)
            daemon.planner.ticks += 1
            # Same season (winter): hit.
            _derive_gather(
                daemon, _gather_state(year_tick=361371 + 1200), probe)
            self.assertEqual(probe.calls, 1)
            # Season boundary (spring, year_tick 0 of next year
            # is a new season key): shrubs die/regrow, re-probe.
            state = _gather_state(year_tick=0)
            state["status"]["year"] = 1052
            _derive_gather(daemon, state, probe)
            self.assertEqual(probe.calls, 2, "season boundary")
            _close(daemon)

    def test_building_count_change_misses(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            _derive_gather(daemon, _gather_state(), probe)
            state = _gather_state()
            state["buildings"] = {"list": [_building()]}
            daemon.planner.ticks += 1
            _derive_gather(daemon, state, probe)
            self.assertEqual(probe.calls, 2)
            _close(daemon)

    def test_ttls_expire(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp, ticks=10)
            probe = _GatherProbe()
            _derive_gather(daemon, _gather_state(), probe)
            daemon.planner.ticks = 10 + GATHER_BOX_CACHE_TICKS - 1
            _derive_gather(daemon, _gather_state(), probe)
            self.assertEqual(probe.calls, 1)
            daemon.planner.ticks = 10 + GATHER_BOX_CACHE_TICKS
            _derive_gather(daemon, _gather_state(), probe)
            self.assertEqual(probe.calls, 2, "planner-tick TTL")
            daemon._gather_box_cache_entry["at"] = (
                time.monotonic() - GATHER_BOX_CACHE_MAX_AGE_S - 1)
            _derive_gather(daemon, _gather_state(), probe)
            self.assertEqual(probe.calls, 3, "wall TTL")
            _close(daemon)

    def test_failed_probe_never_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            for probe in (_GatherProbe(ok=False),
                          _GatherProbe(raises=True)):
                _derive_gather(daemon, _gather_state(), probe)
                self.assertIsNone(daemon._gather_box_cache_entry)
                daemon.planner.ticks += 1
                _derive_gather(daemon, _gather_state(), probe)
                self.assertEqual(probe.calls, 2)
            _close(daemon)

    def test_missing_or_malformed_jobs_still_cache_field(self):
        # The field does not depend on the jobs section (the
        # jobbed set is applied fresh per call), so a missing /
        # malformed jobs section derives fail-open AND the field
        # caches; the next call hits.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            for jobs_section in (None, "junk", {"list": "junk"}):
                state = _gather_state()
                if jobs_section is None:
                    del state["jobs"]
                else:
                    state["jobs"] = jobs_section
                box = _derive_gather(daemon, state, probe)
                self.assertEqual(box, (95, 95, 175, 105, 105, 175),
                                 "derivation still fails open")
            self.assertEqual(probe.calls, 1,
                             "field cached across malformed jobs")
            _close(daemon)

    def test_missing_status_derives_uncached(self):
        # Unknown season is not "same season": derive, never
        # cache, re-probe next call.
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            state = _gather_state()
            del state["status"]
            box = _derive_gather(daemon, state, probe)
            self.assertEqual(box, (95, 95, 175, 105, 105, 175))
            self.assertIsNone(daemon._gather_box_cache_entry)
            daemon.planner.ticks += 1
            _derive_gather(daemon, state, probe)
            self.assertEqual(probe.calls, 2)
            _close(daemon)

    def test_malformed_cache_entry_fails_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            probe = _GatherProbe()
            _derive_gather(daemon, _gather_state(), probe)
            good = daemon._gather_box_cache_entry
            bad_entries = [
                "junk", 42, [], {},
                {**good, "at": "soon"},
                {**good, "at": math.inf},
                {**good, "field": "100,100,175,2;"},
                {**good, "field": [(100, 100, 175)]},
                {**good, "field": [(100, 100, 175, 99)]},
                {**good, "field": [(100, 100, 999, 2)]},
                {**good, "field": [(True, 100, 175, 2)]},
                {**good, "field": None},
                {**good, "key": ("other",)},
            ]
            for bad in bad_entries:
                daemon._gather_box_cache_entry = copy.deepcopy(bad) \
                    if isinstance(bad, dict) else bad
                n = probe.calls
                box = _derive_gather(daemon, _gather_state(), probe)
                self.assertEqual(box, (95, 95, 175, 105, 105, 175),
                                 repr(bad))
                self.assertEqual(probe.calls, n + 1, repr(bad))
            _close(daemon)


class ShrubFieldTests(unittest.TestCase):
    """probe_shrubs compact field: parse, season key, scoring.

    Flag values are live-grounded (scratch Zokunthob copy,
    2026-12-12, tick 361371, z55: 3,449 shrubs; CABBAGE/LEEK
    edible-only, RYE/GRAPE/RASPBERRY brewable-only, WEED_RAT
    both, 579 dead, 31 marked)."""

    def test_parse_live_flag_combinations(self):
        field = _parse_shrub_field(
            "65,43,55,4;68,47,55,2;69,42,55,6;71,47,55,10;"
            "73,43,55,5;", [55])
        self.assertEqual(field, ((65, 43, 55, 4), (68, 47, 55, 2),
                                 (69, 42, 55, 6), (71, 47, 55, 10),
                                 (73, 43, 55, 5)))

    def test_parse_malformed_table(self):
        # Not a string: distrusted whole.
        for bad in (None, 42, [], {}, b"1,2,55,2;"):
            self.assertIsNone(_parse_shrub_field(bad, [55]),
                              repr(bad))
        # Malformed tokens skipped, valid ones kept.
        field = _parse_shrub_field(
            "junk;1,2,55;1,2,55,2,9;-1,2,55,2;192,2,55,2;"
            "1,2,54,2;1,2,55,16;1,2,55,-1;1.5,2,55,2;"
            " 1,2,55,2;10,10,55,2;", [55])
        self.assertEqual(field, ((10, 10, 55, 2),))
        self.assertEqual(_parse_shrub_field("", [55]), ())

    def test_season_key_table(self):
        self.assertEqual(
            _season_key({"status": {"year": 1051,
                                    "year_tick": 361371}}),
            (1051, 3))
        self.assertEqual(
            _season_key({"status": {"year": 1051, "year_tick": 0}}),
            (1051, 0))
        for bad in ({}, {"status": None}, {"status": "junk"},
                    {"status": {"year": "1051", "year_tick": 0}},
                    {"status": {"year": 1051, "year_tick": True}},
                    {"status": {"year": 1051, "year_tick": -1}},
                    {"status": {"year": 1051,
                                "year_tick": 403200}},
                    "junk", None):
            self.assertIsNone(_season_key(bad), repr(bad))

    def test_score_edible_cluster_beats_brewable(self):
        # Food-chain semantics preserved in the field scorer:
        # 6 edible-only (CABBAGE flags=4) beat 2 brewable-only
        # (RYE flags=2); dead (10) and marked (5) count nowhere.
        field = tuple(
            [(60, 38, 55, 2), (61, 38, 55, 2)]
            + [(100 + i, 100, 55, 4) for i in range(6)]
            + [(100, 101, 55, 10), (101, 101, 55, 5)])
        box, count, outcomes = _score_gather_field(
            field, [55], (97, 97), set())
        self.assertEqual(box, (95, 95, 55, 105, 105, 55))
        self.assertEqual(count, 2)
        self.assertIn("edible_unmarked=6", outcomes[0])
        self.assertIn("dead=1", outcomes[0])

    def test_score_prefix_counts_match_brute_force(self):
        # Deterministic pseudo-field (live shape: mixed flags,
        # two levels, jobbed tiles) — prefix-sum scoring must
        # pick the identical box/count as the anchors-x-pools
        # scan it replaced.
        field = []
        for i in range(600):
            x = (i * 37) % 192
            y = (i * 91) % 192
            z = 55 if i % 3 else 54
            flags = (2, 4, 6, 0, 10, 5)[i % 6]
            field.append((x, y, z, flags))
        field = tuple(field)
        jobbed = {(field[0][0], field[0][1], field[0][2]),
                  (10, 10, 55)}
        box, count, _ = _score_gather_field(
            field, [55, 54], (96, 96), jobbed)
        # Brute-force reference (the pre-fix algorithm).
        best = None
        brute_count = 0
        for z in (55, 54):
            brew = [(x, y) for x, y, fz, f in field
                    if fz == z and not f & 8 and not f & 1
                    and (x, y, z) not in jobbed and f & 2]
            edible = [(x, y) for x, y, fz, f in field
                      if fz == z and not f & 8 and not f & 1
                      and (x, y, z) not in jobbed and f & 4]
            unmarked = [(x, y) for x, y, fz, f in field
                        if fz == z and not f & 8 and not f & 1
                        and (x, y, z) not in jobbed]
            brute_count += len(brew)
            for ax, ay in set(brew) | set(edible):
                x0, y0 = max(0, ax - 5), max(0, ay - 5)
                x1, y1 = min(191, ax + 5), min(191, ay + 5)
                bn = sum(1 for x, y in brew
                         if x0 <= x <= x1 and y0 <= y <= y1)
                en = sum(1 for x, y in edible
                         if x0 <= x <= x1 and y0 <= y <= y1)
                tn = sum(1 for x, y in unmarked
                         if x0 <= x <= x1 and y0 <= y <= y1)
                d2 = (ax - 96) ** 2 + (ay - 96) ** 2
                key = (en + bn - (d2 ** 0.5) / 10.0, en, bn, tn,
                       -d2)
                if best is None or key > best[0]:
                    best = (key, (x0, y0, z, x1, y1, z))
        self.assertEqual(box, best[1])
        self.assertEqual(count, brute_count)


class SnapshotEquivalenceTests(unittest.TestCase):
    def test_snapshot_identical_on_miss_and_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            daemon = _daemon(tmp)
            state = _sites_state()
            state["status"] = {"year": 341, "year_tick": 1000,
                               "focus": "dwarfmode/Default"}
            state["stocks"] = {}
            sites_probe = _SitesProbe()
            gather_probe = _GatherProbe()
            sites1 = _derive_sites(daemon, state, sites_probe)
            placement1 = copy.deepcopy(daemon._placement_cache)
            box1 = _derive_gather(daemon, _gather_state(),
                                  gather_probe)
            count1 = daemon._gather_brewable_unmarked
            daemon.planner.ticks += 1
            sites2 = _derive_sites(daemon, state, sites_probe)
            box2 = _derive_gather(daemon, _gather_state(),
                                  gather_probe)
            self.assertEqual(gather_probe.calls, 1)
            snap1 = assemble(
                state, sites=sites1, placement=placement1,
                gather_box=box1, gather_brewable_unmarked=count1,
                diff_only=True, record_baselines=False)
            snap2 = assemble(
                state, sites=sites2,
                placement=copy.deepcopy(daemon._placement_cache),
                gather_box=box2,
                gather_brewable_unmarked=(
                    daemon._gather_brewable_unmarked),
                diff_only=True, record_baselines=False)
            self.assertEqual(snap2["text"], snap1["text"])
            self.assertIn("gather plants at [95, 95, 175, 105, "
                          "105, 175]", snap1["text"])
            _close(daemon)


class FingerprintHelperTests(unittest.TestCase):
    def test_buildings_fingerprint_malformed_table(self):
        bad = [None, "junk", {}, {"list": "junk"},
               {"list": ["junk"]},
               {"list": [{"center": [1, 2]}]},
               {"list": [{"center": [1, True, 3]}]},
               {"list": [{"id": "7"}]},
               {"list": [{"type": 7}]},
               {"list": [{"categories": "food"}]}]
        for state in bad:
            self.assertIsNone(_buildings_fingerprint(state),
                              repr(state))
        good = {"buildings": {"list": [_building()]}}
        self.assertIsNotNone(_buildings_fingerprint(good))
        # Order does not matter; count does.
        two = {"buildings": {"list": [_building(),
                                      _building(bid=8, x=100)]}}
        two_rev = {"buildings": {"list": [_building(bid=8, x=100),
                                          _building()]}}
        self.assertEqual(_buildings_fingerprint(two),
                         _buildings_fingerprint(two_rev))
        self.assertNotEqual(_buildings_fingerprint(good),
                            _buildings_fingerprint(two))

    def test_areas_fingerprint_malformed_table(self):
        bad = [None, "junk", {}, {"areas": "junk"},
               {"surface_z": "175", "areas": []},
               {"areas": ["junk"]},
               {"areas": [{"kind": "surface", "bbox": "junk"}]},
               {"areas": [{"kind": 7}]}]
        for areas in bad:
            self.assertIsNone(_areas_fingerprint(areas), repr(areas))
        self.assertIsNotNone(_areas_fingerprint(_areas()))

    def test_gather_jobbed_unknown_vs_empty(self):
        self.assertIsNone(_gather_jobbed({}))
        self.assertIsNone(_gather_jobbed({"jobs": {"list": "x"}}))
        self.assertEqual(_gather_jobbed({"jobs": {"list": []}}),
                         frozenset())
        jobs = [{"type": "GatherPlants", "pos": [1, 2, 3]},
                {"type": "GatherPlants", "pos": [1, 2]},
                {"type": "FellTree", "pos": [4, 5, 6]}, "junk"]
        self.assertEqual(
            _gather_jobbed({"jobs": {"list": jobs}}),
            frozenset({(1, 2, 3)}))

    def test_fresh_malformed_table(self):
        now = 1000.0
        entry = {"key": ("k",), "at": now - 10, "planner_tick": 10}
        fresh = lambda e, k=("k",), t=12: _derivation_cache_fresh(  # noqa: E731
            e, k, t, now, 5, 1800.0)
        self.assertTrue(fresh(entry))
        self.assertFalse(fresh(entry, k=None))
        self.assertFalse(fresh(None))
        self.assertFalse(fresh({**entry, "at": now + 1}))
        self.assertFalse(fresh({**entry, "at": math.nan}))
        self.assertFalse(fresh({**entry, "at": True}))
        self.assertFalse(fresh(entry, t=9),
                         "planner tick backwards: miss")
        self.assertFalse(fresh(entry, t=15), "tick TTL")
        self.assertFalse(fresh(entry, t=None),
                         "tick known on one side only: miss")
        self.assertTrue(fresh({**entry, "planner_tick": None},
                              t=None),
                        "both unknown: wall bound only")
        self.assertFalse(fresh({**entry, "planner_tick": None}))


if __name__ == "__main__":
    unittest.main()

"""Unit tests for the phase-3 minimal HTTP/SSE server (offline).

The server is exercised in-process on an ephemeral port with a
preloaded bus and no DFHack client (so /v1/state answers 503, which
is the honest answer with no game). No live game is needed.
"""

import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from dfagent_harness.decisions import (  # noqa: E402
    decisions_html_path, render_decisions_html)
from dfagent_harness.events import EventBus, make_event  # noqa: E402
from dfagent_harness.planner import Decision, Journal  # noqa: E402
from dfagent_harness.server import (  # noqa: E402
    _cursor_array, _req_float, _req_int, _req_seq, create_server)
from test_diary_feed import EXACT_0405_ENTRY  # noqa: E402


class TestServer(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()
        for i in range(3):
            self.bus.publish(make_event("report", "notice", {"n": i}))
        self.server = create_server(self.bus, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=5)
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, dict(resp.getheaders()), body

    def test_health_without_game(self):
        status, _headers, body = self._get("/v1/health")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        self.assertFalse(data["df_reachable"])
        # Identity (dfh-status-health): pid always, state_dir
        # None when no daemon object supplies one — never a
        # stringified fake.
        import os
        self.assertEqual(data["pid"], os.getpid())
        self.assertIsNone(data["state_dir"])

    def test_health_carries_daemon_state_dir_identity(self):
        import types
        with tempfile.TemporaryDirectory() as tmp:
            daemon = types.SimpleNamespace(state_dir=Path(tmp))
            server = create_server(self.bus, host="127.0.0.1",
                                   port=0, daemon=daemon)
            port = server.server_address[1]
            thread = threading.Thread(
                target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection(
                    "127.0.0.1", port, timeout=5)
                conn.request("GET", "/v1/health")
                resp = conn.getresponse()
                data = json.loads(resp.read())
                conn.close()
                self.assertEqual(resp.status, 200)
                self.assertEqual(data["state_dir"], tmp)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_state_without_game_is_503(self):
        status, _headers, body = self._get("/v1/state")
        self.assertEqual(status, 503)
        data = json.loads(body)
        self.assertEqual(data["error"]["code"], "GAME_NOT_RUNNING")
        self.assertIn("request_id", data)

    def test_unknown_endpoint_is_404(self):
        status, _headers, body = self._get("/v1/nope")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"]["code"], "NOT_FOUND")

    def test_history_route_returns_records(self):
        # GET /v1/history reads season records from the daemon
        # state dir — no game read. A stub daemon supplies the
        # state dir; filters narrow it; a malformed year is a 400.
        import types
        from dfagent_harness.history import (
            build_season_record, write_season_record)
        with tempfile.TemporaryDirectory() as tmp:
            record = build_season_record(
                125, "Spring", population_end=9,
                stocks_end={"drink": 60, "food": 90, "wood": 80})
            write_season_record(Path(tmp), record)
            stub = types.SimpleNamespace(state_dir=Path(tmp))
            server = create_server(self.bus, host="127.0.0.1", port=0,
                                   daemon=stub)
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
                status, data = _get("/v1/history")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 1)
                self.assertEqual(data["records"][0]["year"], 125)
                self.assertEqual(data["records"][0]["season"],
                                 "Spring")
                status, data = _get("/v1/history?season=Summer")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 0)
                status, data = _get("/v1/history?year=abc")
                self.assertEqual(status, 400)
                self.assertEqual(data["error"]["code"], "BAD_REQUEST")
                # Yearly rolling summary (R2-27): derived from the
                # season record above; bad values and per-season
                # filters against the aggregate are 400s.
                status, data = _get("/v1/history?summary=year")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 1)
                self.assertEqual(data["summaries"][0]["year"], 125)
                self.assertEqual(data["summaries"][0]["seasons"],
                                 ["Spring"])
                self.assertTrue(data["summaries"][0]["partial"])
                status, data = _get(
                    "/v1/history?summary=year&year=999")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 0)
                # General question retrieval (R2-27): q finds the
                # season by its summary vocabulary, evidence
                # attached; ambiguous combos are 400s.
                status, data = _get(
                    "/v1/history?q=when+did+citizens+drink")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 1)
                self.assertEqual(data["hits"][0]["year"], 125)
                self.assertEqual(data["hits"][0]["matched_terms"],
                                 ["citizen", "drink"])
                status, data = _get("/v1/history?q=siege")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 0)
                for bad in ("/v1/history?q=",
                            "/v1/history?q=when+did+it+happen",
                            "/v1/history?q=death&kind=death",
                            "/v1/history?q=death&dwarf=Urist",
                            "/v1/history?q=death&summary=year"):
                    status, data = _get(bad)
                    self.assertEqual(status, 400, bad)
                    self.assertEqual(data["error"]["code"],
                                     "BAD_REQUEST", bad)
                for bad in ("/v1/history?summary=month",
                            "/v1/history?summary=year&season=Spring",
                            "/v1/history?summary=year&kind=death",
                            "/v1/history?summary=year&dwarf=Urist",
                            "/v1/history?summary=year&limit=0"):
                    status, data = _get(bad)
                    self.assertEqual(status, 400, bad)
                    self.assertEqual(data["error"]["code"],
                                     "BAD_REQUEST", bad)
                # Causal links (R2-27): derived across records;
                # an eventless history links nothing, and q/summary
                # combined with causal are 400s.
                status, data = _get("/v1/history?causal=1")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 0)
                write_season_record(Path(tmp), build_season_record(
                    125, "Summer", events=[
                        {"kind": "distress", "tick": 110000,
                         "unit_id": 7, "dwarf": "Urist",
                         "detail": "thirst timer 31000 "
                                   "(drink trigger 20000)"},
                        {"kind": "death", "tick": 120000,
                         "unit_id": 7, "dwarf": "Urist",
                         "detail": "bled out"}]))
                status, data = _get("/v1/history?causal=1")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 1)
                self.assertEqual(data["links"][0]["relation"],
                                 "distress_preceded_death")
                status, data = _get(
                    "/v1/history?causal=1&kind=death&dwarf=7")
                self.assertEqual(status, 200)
                self.assertEqual(data["count"], 1)
                for bad in ("/v1/history?causal=",
                            "/v1/history?causal=yes",
                            "/v1/history?causal=1&q=death",
                            "/v1/history?causal=1&summary=year",
                            "/v1/history?causal=1&kind=party"):
                    status, data = _get(bad)
                    self.assertEqual(status, 400, bad)
                    self.assertEqual(data["error"]["code"],
                                     "BAD_REQUEST", bad)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_trading_route_returns_cache(self):
        # GET /v1/trading serves the daemon's trading cache — no
        # game read. A stub daemon supplies the cache; without one
        # (or without a cache) it is a 503, never a faked list.
        import types
        cache = {
            "buy": {"buy": [{"item": "flux stone", "want": 20,
                             "have": 0}],
                    "deferred": [], "summary": "buy list"},
            "sell": None,
            "sell_status": "unavailable: per-item value read",
            "depot": False,
            "depot_plan": {"buildable": True,
                           "site": {"pos": [40, 40, 175],
                                    "wagon_path_length": 37},
                           "material": {"stock": "stone_units"},
                           "summary": "buildable at (40, 40, 175)"},
            "depot_plan_status": "buildable at (40, 40, 175)",
            "caravan": None,
            "broker": None,
            "leader_available": True,
            "season": "Autumn",
            "next_caravan_race": "dwarf",
            "agreement_plan": {"requests": [], "warnings": [],
                               "summary": ""},
            "agreement_presentation": {
                "ready": True, "race": "dwarf", "requests": [],
                "warnings": [],
                "headline": "trade agreement with the dwarf "
                            "caravan: request nothing",
                "options": [{"option": "accept_plan",
                             "reason": "request nothing"}],
                "recommendation": "accept_plan",
                "summary": "agreement: request nothing"},
        }
        stub = types.SimpleNamespace(_trading_cache=cache)
        server = create_server(self.bus, host="127.0.0.1", port=0,
                               daemon=stub)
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
            status, data = _get("/v1/trading")
            self.assertEqual(status, 200)
            self.assertEqual(data["buy"]["buy"][0]["item"],
                             "flux stone")
            self.assertIsNone(data["sell"])
            self.assertIn("per-item value read",
                          data["sell_status"])
            self.assertFalse(data["depot"])
            self.assertTrue(data["depot_plan"]["buildable"])
            self.assertEqual(data["depot_plan"]["site"]["pos"],
                             [40, 40, 175])
            self.assertEqual(data["depot_plan_status"],
                             "buildable at (40, 40, 175)")
            self.assertEqual(data["next_caravan_race"], "dwarf")
            pres = data["agreement_presentation"]
            self.assertTrue(pres["ready"])
            self.assertIn("request nothing", pres["headline"])
            self.assertEqual(pres["options"][0]["option"],
                             "accept_plan")
            self.assertEqual(pres["recommendation"], "accept_plan")
            # No cache yet: a stub daemon without one is a 503.
            stub._trading_cache = None
            status, data = _get("/v1/trading")
            self.assertEqual(status, 503)
            self.assertEqual(data["error"]["code"],
                             "NO_TRADING_CACHE")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_trading_route_without_daemon_is_503(self):
        # The setUp server has no daemon: /v1/trading is a 503.
        status, _headers, body = self._get("/v1/trading")
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"]["code"],
                         "NO_DAEMON")

    def test_diary_route_returns_entries(self):
        # GET /v1/diary reads diary.md from the state dir — no
        # game read. This caught a real bug: the POST _diary(body)
        # shadowed the GET _diary() in the same class, so GET
        # /v1/diary raised TypeError and dropped the connection
        # (the live test_diary_route failed the same way). The
        # two are now _diary_read / _diary_write.
        status, _headers, body = self._get("/v1/diary")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertIn("entries", data)
        self.assertIn("count", data)
        self.assertEqual(data["count"], len(data["entries"]))

    def test_events_json_array(self):
        status, _headers, body = self._get("/v1/events?limit=2")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual([e["seq"] for e in data["events"]], [2, 3])
        self.assertEqual(data["latest_seq"], 3)

    def test_events_json_since(self):
        status, _headers, body = self._get("/v1/events?since=2")
        data = json.loads(body)
        self.assertEqual([e["seq"] for e in data["events"]], [3])

    def test_events_bad_since(self):
        status, _headers, body = self._get("/v1/events?since=banana")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"]["code"], "BAD_REQUEST")

    def test_daemon_control(self):
        status, _headers, body = self._get("/v1/control/daemon")
        data = json.loads(body)
        self.assertEqual(data["event_seq"], 3)
        self.assertEqual(data["events_buffered"], 3)

    def test_sse_replay_then_live(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=5)
        conn.request("GET", "/v1/events?since=2",
                     headers={"Accept": "text/event-stream"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertIn("text/event-stream",
                      resp.getheader("Content-Type"))

        def read_event():
            event_id, data = None, None
            while True:
                line = resp.readline().decode().strip()
                if line == "":
                    return event_id, data
                if line.startswith("id:"):
                    event_id = int(line[3:].strip())
                elif line.startswith("data:"):
                    data = json.loads(line[5:].strip())

        # Replay: only seq 3 (since=2).
        event_id, data = read_event()
        self.assertEqual(event_id, 3)
        self.assertEqual(data["data"], {"n": 2})
        # Live: publish after connecting; it must arrive with its seq.
        self.bus.publish(make_event("report", "notice", {"n": 3}))
        event_id, data = read_event()
        self.assertEqual(event_id, 4)
        self.assertEqual(data["data"], {"n": 3})
        conn.close()


if __name__ == "__main__":
    unittest.main()


# -- Table 11 step 9 (H10 + T3): input validation, cursor shape,
# percent-decoding, auth, health, SSE, cache stampede -------------


class _FakeDigDaemon:
    """Daemon stub carrying a derived dig site (stairs + surface_z)."""

    def __init__(self, dig_site=None):
        self._dig_site = dig_site
        self._placement_cache = None
        self._blocked_sites = None
        self._picked_out_areas = None


class TestDigGateRoute(unittest.TestCase):
    # GLM Tier 1 (reworked): the HTTP route is the model-facing
    # chokepoint — the gate runs here with daemon-owned inputs,
    # never from the body, and designate_dig itself takes only
    # box + mode. act() and check_dig_box are patched out, so no
    # game is touched; the tests pin exactly what the route
    # forwards and what the gate sees.

    def _ctx(self, dig_site):
        from dfagent_harness.server.context import ServerContext
        import threading
        return ServerContext(
            bus=EventBus(), client=object(), poller=None,
            daemon=_FakeDigDaemon(dig_site), token=None,
            rpc_lock=threading.RLock(), started=0.0,
            allow_raw_actions=False)

    def _dispatch(self, ctx, name, body, gate_ok=True,
                  gate_reason="this would open a new entrance "
                              "to the surface"):
        from dfagent_harness.server import routes_actions
        calls = []
        verdict = ({"ok": True} if gate_ok else
                   {"ok": False, "reason": gate_reason})
        with mock.patch.object(
                routes_actions, "act",
                side_effect=lambda c, n, **kw: calls.append(
                    (n, kw)) or {"ok": True, "action": n}), \
                mock.patch.object(
                    routes_actions, "check_dig_box",
                    return_value=verdict) as chk:
            out = routes_actions._dispatch_action(ctx, None, name, body)
        return calls, chk, out

    def test_dig_alias_is_gated_with_daemon_values(self):
        ctx = self._ctx({"stairs": [95, 96, 175], "surface_z": 55})
        calls, chk, _out = self._dispatch(ctx, "dig", {
            "box": [90, 90, 41, 92, 92, 41], "mode": "dig",
            "surface_z": 999, "allow_cavern": True,
            "allow_new_entrance": True, "entrance": [1, 1]})
        # The gate saw the daemon's values, never the body's.
        chk.assert_called_once()
        _args, _kwargs = chk.call_args
        self.assertEqual(_kwargs["surface_z"], 55)
        self.assertEqual(_kwargs["entrance"], (95, 96))
        self.assertFalse(_kwargs["allow_new_entrance"])
        self.assertFalse(_kwargs["allow_cavern"])
        # And act() got only box + mode: designate_dig takes no
        # gate inputs (its signature is what the catalog renders
        # and the decider's rewrite sniffs).
        self.assertEqual(len(calls), 1)
        name, kw = calls[0]
        self.assertEqual(name, "designate_dig")
        self.assertEqual(kw, {"box": (90, 90, 41, 92, 92, 41),
                              "mode": "dig"})

    def test_dig_alias_refusal_blocks_designation(self):
        ctx = self._ctx({"stairs": [95, 96, 175], "surface_z": 55})
        calls, chk, out = self._dispatch(
            ctx, "dig",
            {"box": [90, 90, 41, 92, 92, 41], "mode": "dig"},
            gate_ok=False)
        chk.assert_called_once()
        self.assertEqual(calls, [])
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_kind"], "precondition")
        self.assertIn("dig site refused", out["reason"])
        self.assertIn("new entrance", out["reason"])

    def test_both_direct_routes_refuse_tree_trunk(self):
        # Direct-route tree-dig gap (owed check, 2026-12-08):
        # check_dig_site refuses tree trunks (3b08468) and the
        # route gate (3c11731) must carry that refusal on BOTH
        # direct routes — the `dig` alias and the registry
        # `designate_dig` name — with the tree reason named and
        # act() never reached (zero designations).
        ctx = self._ctx({"stairs": [95, 96, 175], "surface_z": 55})
        tree_reason = ("tile (x90, y90, z55) is a tree trunk, "
                       "not stone — a dig designation on it "
                       "never becomes a Dig job (the game drops "
                       "it and queues a FellTree chop job "
                       "instead); chop it for wood with "
                       "designate_chop, or dig stone underground")
        for name in ("dig", "designate_dig"):
            calls, chk, out = self._dispatch(
                ctx, name,
                {"box": [90, 90, 55, 90, 90, 55], "mode": "dig"},
                gate_ok=False, gate_reason=tree_reason)
            chk.assert_called_once()
            self.assertEqual(calls, [], name)
            self.assertFalse(out["ok"], name)
            self.assertEqual(out["error_kind"], "precondition",
                             name)
            self.assertIn("tree trunk", out["reason"], name)
            self.assertIn("FellTree", out["reason"], name)

    def test_registry_designate_dig_no_box_uses_derived_site(self):
        # The snapshot's documented no-box form: the route maps
        # the daemon's derived site instead of handing a missing
        # box to act() (which TypeErrored as a transport failure
        # in both affordance Arms, 2026-12-05).
        ctx = self._ctx({"stairs": [95, 96, 175], "surface_z": 55})
        calls, chk, out = self._dispatch(ctx, "designate_dig", {})
        chk.assert_called_once()
        _args, _kwargs = chk.call_args
        self.assertEqual(_kwargs["entrance"], (95, 96))
        self.assertEqual(len(calls), 1)
        name, kw = calls[0]
        self.assertEqual(name, "designate_dig")
        self.assertEqual(kw["box"], [95, 96, 175, 95, 96, 175])
        self.assertEqual(kw["mode"], "down-stair")
        self.assertTrue(out["ok"])

    def test_registry_designate_dig_no_box_no_site_refuses(self):
        ctx = self._ctx(None)
        calls, chk, out = self._dispatch(ctx, "designate_dig", {})
        self.assertEqual(calls, [])
        chk.assert_not_called()
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_kind"], "precondition")
        self.assertIn("no derived dig site", out["reason"])

    def test_registry_designate_dig_no_box_malformed_site_refuses(self):
        ctx = self._ctx({"stairs": [95, 96]})
        calls, chk, out = self._dispatch(ctx, "designate_dig", {})
        self.assertEqual(calls, [])
        chk.assert_not_called()
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_kind"], "precondition")
        self.assertIn("derived dig site has no stairs", out["reason"])

    def test_registry_designate_dig_is_gated_and_stripped(self):
        ctx = self._ctx({"stairs": [95, 96, 175], "surface_z": 55})
        calls, chk, _out = self._dispatch(ctx, "designate_dig", {
            "box": [90, 90, 41, 92, 92, 41], "mode": "dig",
            "surface_z": 999, "allow_cavern": True,
            "enforce_gates": True, "entrance": [1, 1]})
        chk.assert_called_once()
        _args, _kwargs = chk.call_args
        self.assertEqual(_kwargs["surface_z"], 55)
        self.assertEqual(_kwargs["entrance"], (95, 96))
        self.assertEqual(len(calls), 1)
        name, kw = calls[0]
        self.assertEqual(name, "designate_dig")
        # Model gate values never reach act(): they would
        # TypeError-fail inside it as a transport failure.
        self.assertNotIn("surface_z", kw)
        self.assertNotIn("allow_cavern", kw)
        self.assertNotIn("allow_new_entrance", kw)
        self.assertNotIn("enforce_gates", kw)
        # The entrance override still rides along (act() pops it
        # for designate_dig — only dig_to_completion accepts it).
        self.assertEqual(kw["entrance"], (95, 96))

    def test_registry_dig_to_completion_strips_model_flags(self):
        ctx = self._ctx({"stairs": [95, 96, 175], "surface_z": 55})
        calls, chk, _out = self._dispatch(ctx, "dig_to_completion", {
            "box": [90, 90, 41, 92, 92, 41], "mode": "dig",
            "surface_z": 999, "allow_cavern": True,
            "allow_new_entrance": True, "entrance": [1, 1]})
        # dig_to_completion gates internally, so the route does
        # not run check_dig_box for it — it injects the daemon's
        # values into the action's own gate inputs instead.
        chk.assert_not_called()
        self.assertEqual(len(calls), 1)
        name, kw = calls[0]
        self.assertEqual(name, "dig_to_completion")
        self.assertEqual(kw["surface_z"], 55)
        self.assertEqual(kw["entrance"], (95, 96))
        self.assertFalse(kw["allow_cavern"])
        self.assertFalse(kw["allow_new_entrance"])
        self.assertNotIn("enforce_gates", kw)

    def test_surface_z_falls_back_to_areas_cache(self):
        ctx = self._ctx(None)
        ctx.spatial_cache["areas"] = {"surface_z": 61}
        calls, chk, _out = self._dispatch(ctx, "dig", {
            "box": [90, 90, 41, 92, 92, 41], "mode": "dig"})
        _args, _kwargs = chk.call_args
        self.assertEqual(_kwargs["surface_z"], 61)
        self.assertIsNone(_kwargs["entrance"])
        self.assertEqual(len(calls), 1)

    def test_surface_z_none_when_daemon_derived_nothing(self):
        ctx = self._ctx(None)
        calls, chk, _out = self._dispatch(ctx, "dig", {
            "box": [90, 90, 41, 92, 92, 41], "mode": "dig"})
        _args, _kwargs = chk.call_args
        self.assertIsNone(_kwargs["surface_z"])
        self.assertIsNone(_kwargs["entrance"])
        self.assertEqual(len(calls), 1)

    def test_clear_never_gates(self):
        # Undesignating opens nothing: the gate never runs for
        # mode clear, on either the alias or the registry name.
        ctx = self._ctx({"stairs": [95, 96, 175], "surface_z": 55})
        calls, chk, _out = self._dispatch(ctx, "undesignate", {
            "box": [90, 90, 41, 92, 92, 41]})
        chk.assert_not_called()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["mode"], "clear")
        calls, chk, _out = self._dispatch(ctx, "designate_dig", {
            "box": [90, 90, 41, 92, 92, 41], "mode": "clear"})
        chk.assert_not_called()
        self.assertEqual(len(calls), 1)


class TestCursorArray(unittest.TestCase):
    def test_object_shape_normalizes(self):
        self.assertEqual(_cursor_array({"1": 10, "2": 20, "3": 30}),
                         [10, 20, 30])

    def test_list_passes_through(self):
        self.assertEqual(_cursor_array([1, 2, 3]), [1, 2, 3])

    def test_short_list_pads(self):
        self.assertEqual(_cursor_array([1, 2]), [1, 2, None])

    def test_junk_is_nulls(self):
        self.assertEqual(_cursor_array(None), [None, None, None])
        self.assertEqual(_cursor_array({"x": 1}), [None, None, None])
        self.assertEqual(_cursor_array("abc"), [None, None, None])


class TestReqCoercions(unittest.TestCase):
    """Malformed-input table (malformed-input test rule): every
    bad shape the HTTP body coercions must reject with ValueError
    — never a TypeError escaping to 502 or a dropped connection."""

    def test_req_int(self):
        self.assertEqual(_req_int(5, "x"), 5)
        self.assertEqual(_req_int("42", "x"), 42)
        self.assertEqual(_req_int(5.0, "x"), 5)
        self.assertEqual(_req_int(None, "x", 7), 7)
        for bad in (None, True, "abc", 5.5, [1], {"a": 1}, ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    _req_int(bad, "x")

    def test_req_float(self):
        self.assertEqual(_req_float("1.5", "x"), 1.5)
        self.assertEqual(_req_float(2, "x"), 2.0)
        self.assertEqual(_req_float(None, "x", 3.0), 3.0)
        for bad in (None, True, "abc", [1], ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    _req_float(bad, "x")

    def test_req_seq(self):
        self.assertEqual(_req_seq([1, 2, 3], "pos", 3), (1, 2, 3))
        self.assertEqual(_req_seq(["4", "5", "6"], "pos", 3),
                         (4, 5, 6))
        for bad in (None, "abc", [1, 2], [1, 2, 3, 4], 5,
                    [1, "x", 3], (1, 2, None)):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    _req_seq(bad, "pos", 3)


class _HttpCase(unittest.TestCase):
    """A live in-process server on an ephemeral port."""

    def _start(self, **kwargs):
        self.bus = EventBus()
        self.server = create_server(self.bus, host="127.0.0.1", port=0,
                                    **kwargs)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=5)
        payload = json.dumps(body) if body is not None else None
        hdrs = dict(headers or {})
        if payload is not None:
            hdrs["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data


class _FakeCursorClient:
    """Serves a canned cursor payload; records the Lua it is asked
    to run, so the test can pin the dfh_arr() producer fix (H10)."""

    def __init__(self, cursor):
        self.cursor = cursor
        self.lua_calls: list[str] = []

    def run_lua_json(self, code, timeout=None):
        self.lua_calls.append(code)
        return {"ok": True, "cursor": self.cursor}

    def get_version(self):
        return {"df": "v0.47.05"}


class TestCursorEndpoint(_HttpCase):
    def test_old_object_shape_normalizes_to_array(self):
        # The live bug: GET /v1/cursor returned
        # {"cursor": {"1": -30000, "2": -30000, "3": -30000}}.
        self._start(client=_FakeCursorClient(
            {"1": -30000, "2": -30000, "3": -30000}))
        status, raw = self._req("GET", "/v1/cursor")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["cursor"],
                         [-30000, -30000, -30000])

    def test_array_shape_passes_through(self):
        self._start(client=_FakeCursorClient([1, 2, 3]))
        status, raw = self._req("GET", "/v1/cursor")
        self.assertEqual(json.loads(raw)["cursor"], [1, 2, 3])

    def test_lua_wraps_cursor_in_dfh_arr(self):
        client = _FakeCursorClient([1, 2, 3])
        self._start(client=client)
        self._req("GET", "/v1/cursor")
        self.assertTrue(client.lua_calls)
        self.assertIn("dfh_arr", client.lua_calls[0])

    def test_cursor_action_returns_array_evidence(self):
        client = _FakeCursorClient([4, 5, 6])
        self._start(client=client)
        status, raw = self._req("POST", "/v1/actions/cursor",
                                {"pos": [4, 5, 6]})
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertEqual(data["evidence"]["cursor"], [4, 5, 6])
        self.assertTrue(any("dfh_arr" in c for c in client.lua_calls))


class _ExplodingClient:
    """Any RPC call is a test failure: validation must reject the
    request before act() ever touches the client."""

    def __getattr__(self, name):
        raise AssertionError(f"client.{name} must not be called")


class TestActionValidation(_HttpCase):
    # Every coercion site in _dispatch_action, with a body that
    # must be 400 BAD_REQUEST. Live, POST /v1/actions/dig with
    # {"box": null} was a 502 RPC_ERROR; now it is a 400.
    BAD_CASES = [
        ("dig", {"box": None}),
        ("dig", {"box": [1, 2, 3, 4, 5]}),
        ("dig", {"box": [1, "x", 3, 4, 5, 6]}),
        ("dig", {"box": "abc"}),
        ("undesignate", {"box": None}),
        ("chop", {"box": None}),
        ("gather", {"box": [1, 2]}),
        ("build", {"kind": "Still", "pos": None}),
        ("build", {"kind": "Still", "pos": [1, 2]}),
        ("deconstruct", {"building_id": "x"}),
        ("deconstruct", {"building_id": None}),
        ("stockpile", {"box": [1, 2, 3]}),
        ("stockpile", {"pos": None}),
        ("stockpile", {"pos": [1, 2, 3], "width": "wide"}),
        ("zone", {"pos": None}),
        ("farm", {"x": "abc", "y": 1, "z": 1}),
        ("furniture", {"kind": "Bed", "pos": None}),
        ("order", {"job_type": "BrewDrink", "amount": "lots"}),
        ("order-remove", {"order_id": None}),
        ("queue-job", {"building_id": "x", "job": "BrewDrink"}),
        ("queue-job", {"building_id": 1, "job": "BrewDrink",
                       "count": "many"}),
        ("cursor", {"pos": None}),
        ("cursor", {"pos": [1, 2]}),
    ]

    def setUp(self):
        self._start(client=_ExplodingClient())

    def test_bad_bodies_are_400(self):
        for name, body in self.BAD_CASES:
            with self.subTest(action=name, body=body):
                status, raw = self._req(
                    "POST", f"/v1/actions/{name}", body)
                self.assertEqual(status, 400, raw)
                self.assertEqual(json.loads(raw)["error"]["code"],
                                 "BAD_REQUEST")



class _ScriptedTradeClient:
    """Queued act_trade.lua responses for the trade route test."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = 0

    def run_lua_json(self, code, timeout=None):
        self.calls += 1
        if not self.responses:
            raise AssertionError("unexpected helper call")
        return self.responses.pop(0)

    def call(self, method, msg, output_cls=None, **kwargs):
        # act() wraps actions in paused_read: the fort is paused.
        import types
        if method == "GetPauseState":
            return types.SimpleNamespace(Value=True), ""
        if method == "SetPauseState":
            return None, ""
        raise AssertionError(f"unexpected RPC {method}")


class TestTradeActionRoutes(_HttpCase):
    """POST /v1/actions/trade_* and appoint_noble over real HTTP:
    the registry route, typed-id coercion, and the actions' own
    refusals as envelopes (offline; scripted helper responses)."""

    def test_trade_and_appoint_routes(self):
        depot_dump = {
            "ok": True,
            "depots": [{"id": 10, "x": 112, "y": 101, "z": 175,
                        "center": [114, 103, 175], "accessible": 3,
                        "trader_requested": False,
                        "anyone_can_trade": False,
                        "times_used": None, "items": []}],
            "caravans": [{"id": 0, "entity": 12, "race": "Dwarven",
                          "civ_name": "The Mountainhomes",
                          "trade_state": "AtDepot",
                          "time_remaining": 36000,
                          "merchants": [{"unit_id": 5407,
                                         "name": "As",
                                         "at_depot": True}]}],
            "traders_at_depot": [5407]}
        screen = {
            "ok": True, "is_trade_screen": True,
            "focus": "tradegoods/Trading", "has_traders": True,
            "is_unloading": False, "depot_id": 10,
            "caravan_entity": 12, "trade_state": "AtDepot",
            "trader_name": "Urist", "broker_name": "As",
            "trade_reply": "Welcome", "has_offer": False,
            "in_right_pane": True,
            "broker": [{"id": 4717, "count": 1,
                        "selected": False}],
            "trader": [{"id": 9001, "count": 5,
                        "selected": False}],
            "counteroffer": []}
        client = _ScriptedTradeClient(
            # trade_request_trader: probe + write read-back
            depot_dump,
            {"ok": True, "depot_id": 10,
             "trader_requested": True, "anyone_can_trade": False},
            # trade_enter (typed bldg_10): probe + enter
            depot_dump, {"ok": True, "screen": screen},
            # trade_leave
            {"ok": True, "feeds": 1, "is_trade_screen": False,
             "focus": "dwarfmode/Default"})
        self._start(client=client)

        status, raw = self._req(
            "POST", "/v1/actions/trade_request_trader",
            {"broker_only": True})
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["action"], "trade_request_trader")

        status, raw = self._req(
            "POST", "/v1/actions/trade_enter",
            {"depot_id": "bldg_10"})
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertTrue(data["ok"], data)
        self.assertEqual(data["action"], "trade_enter")

        status, raw = self._req(
            "POST", "/v1/actions/trade_leave", {})
        self.assertEqual(status, 200, raw)
        self.assertTrue(json.loads(raw)["ok"])

        # Refusals are envelopes, not transport errors, and never
        # touch the client: unapproved confirm, float unit.
        calls = client.calls
        status, raw = self._req(
            "POST", "/v1/actions/trade_confirm",
            {"sell": [{"item_id": 4717}],
             "buy": [{"item_id": 9001}],
             "offer_approved": False})
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertFalse(data["ok"])
        self.assertIn("has not approved", data["reason"])

        status, raw = self._req(
            "POST", "/v1/actions/appoint_noble",
            {"noble": "manager", "unit": 15196.9,
             "display": ":77"})
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertFalse(data["ok"])
        self.assertIn("unit_<id>", data["reason"])
        self.assertEqual(client.calls, calls)


class _FakeJournal:
    def create_goal(self, name, expression, task, priority):
        return 7

    def get_goal(self, gid):
        return {"id": gid, "name": "x"}


class _FakeDaemon:
    def __init__(self, run_task=None):
        self.journal = _FakeJournal()
        self._run_task = run_task or (lambda name, **kw: {"ok": True})

    def run_task(self, name, wait=120, count=1, **kwargs):
        return self._run_task(name, wait=wait, count=count, **kwargs)

    def get_placement(self, kind, width, height, subtype=None):
        self.last_subtype = subtype
        self.last_width = width
        self.last_height = height
        return {"kind": kind, "width": width, "height": height,
                "sites": [{"x": 1, "y": 2, "z": 3, "score": 9}]}


class TestTaskGoalValidation(_HttpCase):
    def setUp(self):
        self.daemon = _FakeDaemon()
        self._start(daemon=self.daemon)

    def test_brew_bad_wait_is_400(self):
        # Live, this dropped the connection (curl 52) before the fix.
        status, raw = self._req("POST", "/v1/tasks/brew",
                                {"wait": "abc"})
        self.assertEqual(status, 400, raw)
        self.assertEqual(json.loads(raw)["error"]["code"],
                         "BAD_REQUEST")

    def test_brew_bad_count_season_building_are_400(self):
        for body in ({"count": "x"}, {"season": "autumn"},
                     {"building_id": "x"}):
            with self.subTest(body=body):
                status, raw = self._req("POST", "/v1/tasks/brew", body)
                self.assertEqual(status, 400, raw)

    def test_task_kwargs_forwarded_and_validated(self):
        # G6 audit: the catalog lists ore_token/product/
        # mat_token/item_subtype for smelt/weapon — the route
        # must forward them (typed) or those tasks can never
        # run over HTTP. Malformed values are 400, never 502.
        seen = {}
        self.daemon._run_task = (
            lambda name, **kw: seen.update(name=name, kw=kw)
            or {"ok": True})
        status, raw = self._req(
            "POST", "/v1/tasks/smelt_ore",
            {"count": 2, "ore_token": "GOLD", "product": "GOLD"})
        self.assertEqual(status, 200, raw)
        self.assertEqual(seen["name"], "smelt_ore")
        self.assertEqual(seen["kw"]["count"], 2)
        self.assertEqual(seen["kw"]["ore_token"], "GOLD")
        self.assertEqual(seen["kw"]["product"], "GOLD")
        for body in ({"ore_token": 7}, {"ore_token": "  "},
                     {"product": ["GOLD"]},
                     {"item_subtype": "sword"},
                     {"item_subtype": -1},
                     {"item_subtype": True}):
            with self.subTest(body=body):
                status, raw = self._req(
                    "POST", "/v1/tasks/make_weapon", body)
                self.assertEqual(status, 400, raw)

    def test_brew_ok_still_works(self):
        status, raw = self._req("POST", "/v1/tasks/brew", {"wait": 5})
        self.assertEqual(status, 200, raw)

    def test_goal_bad_priority_is_400(self):
        status, raw = self._req("POST", "/v1/goals", {
            "name": "x", "expression": "y", "task": "brew",
            "priority": "abc"})
        self.assertEqual(status, 400, raw)
        self.assertEqual(json.loads(raw)["error"]["code"],
                         "BAD_REQUEST")

    def test_handler_exception_is_502_not_dropped(self):
        # The last-resort net (T3 row 2): a handler bug must be a
        # JSON 502, never an empty reply.
        def _boom(name, **kwargs):
            raise RuntimeError("boom")

        self.daemon._run_task = _boom
        status, raw = self._req("POST", "/v1/tasks/brew", {"wait": 5})
        self.assertEqual(status, 502, raw)
        self.assertEqual(json.loads(raw)["error"]["code"], "RPC_ERROR")


class TestSitesRoute(_HttpCase):
    def setUp(self):
        self.daemon = _FakeDaemon()
        self._start(daemon=self.daemon)

    def test_sites_ok_returns_placement(self):
        # Regression: the split renamed the handler param to `h`,
        # which the height local then shadowed — the final _json
        # crashed and the route 502'd on every successful search.
        status, raw = self._req(
            "GET", "/v1/sites?kind=workshop&w=3&h=3")
        self.assertEqual(status, 200, raw)
        body = json.loads(raw)
        self.assertEqual(body["kind"], "workshop")
        self.assertEqual(body["width"], 3)
        self.assertEqual(body["height"], 3)
        self.assertIn("cost", body)
        self.assertIsInstance(body["cost"]["ms"], int)

    def test_sites_defaults_to_workshop(self):
        status, raw = self._req("GET", "/v1/sites")
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["kind"], "workshop")

    def test_sites_bad_kind_is_400(self):
        status, raw = self._req("GET", "/v1/sites?kind=nope")
        self.assertEqual(status, 400, raw)
        self.assertEqual(json.loads(raw)["error"]["code"],
                         "BAD_REQUEST")

    def test_sites_bad_size_is_400(self):
        for qs in ("w=0&h=3", "w=3&h=abc", "w=99&h=3", "w=3&h=0"):
            with self.subTest(qs=qs):
                status, raw = self._req(
                    "GET", f"/v1/sites?kind=workshop&{qs}")
                self.assertEqual(status, 400, raw)
                self.assertEqual(json.loads(raw)["error"]["code"],
                                 "BAD_REQUEST")

    def test_sites_subtype_passed_to_daemon(self):
        status, raw = self._req(
            "GET", "/v1/sites?kind=stockpile&subtype=refuse")
        self.assertEqual(status, 200, raw)
        self.assertEqual(self.daemon.last_subtype, "refuse")

    def test_sites_refuse_defaults_to_3x3(self):
        # A refuse stockpile needs open sky and a 5x5 open clearing
        # is scarce near a forested fort, so refuse defaults to 3x3
        # while a generic stockpile stays 5x5.
        status, raw = self._req(
            "GET", "/v1/sites?kind=stockpile&subtype=refuse")
        self.assertEqual(status, 200, raw)
        self.assertEqual((self.daemon.last_width,
                          self.daemon.last_height), (3, 3))
        status, raw = self._req("GET", "/v1/sites?kind=stockpile")
        self.assertEqual(status, 200, raw)
        self.assertEqual((self.daemon.last_width,
                          self.daemon.last_height), (5, 5))

    def test_sites_bad_subtype_is_400(self):
        status, raw = self._req(
            "GET", "/v1/sites?kind=stockpile&subtype=nope")
        self.assertEqual(status, 400, raw)
        self.assertEqual(json.loads(raw)["error"]["code"],
                         "BAD_REQUEST")

    def test_sites_no_subtype_is_none(self):
        status, raw = self._req("GET", "/v1/sites?kind=workshop")
        self.assertEqual(status, 200, raw)
        self.assertIsNone(self.daemon.last_subtype)


class TestSitesNoDaemon(_HttpCase):
    def setUp(self):
        self._start()

    def test_sites_no_daemon_is_503(self):
        status, raw = self._req("GET", "/v1/sites?kind=workshop")
        self.assertEqual(status, 503, raw)
        self.assertEqual(json.loads(raw)["error"]["code"],
                         "NO_DAEMON")


class _EmptyStore:
    """Store stand-in with nothing recorded: no trends, no deaths,
    no citizens — the feed built from it has no facts at all."""

    def trend_samples(self, metric):
        return []

    def deaths(self):
        return []

    def unit_ids(self):
        return []

    def unit_history(self, uid, limit=None):
        return []


class _EmptyJournal:
    def recent_decisions(self, limit=100):
        return []

    def recent_events(self, limit=100):
        return []


class TestDiaryWriteThinFeed(_HttpCase):
    """POST /v1/control/diary with a feed that has nothing in it
    (no stocks, no dwarves, no decisions) must be refused 503
    DIARY_FAILED "feed too thin" — the model must never be asked
    to write a day from nothing. The 04-05 retry wrote its entry
    from a feed the model then ignored; a feed with no facts at
    all is the pure-invention case, and the route refuses it
    before any model call is made."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        daemon = _FakeDaemon()
        daemon.store = _EmptyStore()
        daemon.journal = _EmptyJournal()
        daemon.state_dir = self._tmp.name
        self._start(daemon=daemon)

    def tearDown(self):
        super().tearDown()
        self._tmp.cleanup()

    def test_thin_feed_is_503(self):
        status, raw = self._req("POST", "/v1/control/diary",
                                {"day_start_tick": 100800,
                                 "year": 125,
                                 "fort_name": "Erushtathtat"})
        self.assertEqual(status, 503, raw)
        body = json.loads(raw)
        self.assertEqual(body["error"]["code"], "DIARY_FAILED")
        self.assertIn("feed too thin", body["error"]["message"])


class TestMemorySummaryFailures(_HttpCase):
    """GET /v1/memory/summary lists recent failures from journal
    decisions with ok False — including the SQLite int form.

    Live bug (2026-11-27, P0-3): the filter used ``is False``,
    but the journal stores ok as a SQLite int (0/1), and
    ``0 is False`` is False in Python, so the failures list was
    always empty and the re-grounding could never name a recent
    failure. The filter must match both the bool and the int
    forms; a decision with no ok at all is unknown, not a
    failure, and stays out.
    """

    class _Journal:
        def recent_decisions(self, limit=100):
            return [
                {"decision": "brew at the still",
                 "action": "task:brew", "ok": 1, "result": "ok"},
                {"decision": "make beds at the carpenter",
                 "action": "queue_job", "ok": 0,
                 "result": "transport failure"},
                {"decision": "dig down for stone",
                 "action": "dig_to_completion", "ok": False,
                 "result": "no path"},
                {"decision": "appoint a manager",
                 "action": "ui:appoint_noble",
                 "result": "no window"},
            ]

        def recent_events(self, limit=100):
            return []

    def setUp(self):
        daemon = _FakeDaemon()
        daemon.store = _EmptyStore()
        daemon.journal = self._Journal()
        self._start(daemon=daemon)

    def test_failures_include_int_zero_and_bool_false(self):
        status, raw = self._req("GET", "/v1/memory/summary")
        self.assertEqual(status, 200, raw)
        body = json.loads(raw)
        failures = body.get("failures") or []
        decisions = [f.get("decision") for f in failures]
        self.assertIn("make beds at the carpenter", decisions)
        self.assertIn("dig down for stone", decisions)
        self.assertNotIn("brew at the still", decisions)
        self.assertNotIn("appoint a manager", decisions)


class TestDiaryWriteRetryValidation(_HttpCase):
    """The retry path runs the IDENTICAL validation as the live
    path — no separate code path, no weaker check. The 04-05
    failure was a retry-path failure: the retry script posts its
    reconstructed body to this same endpoint, and the endpoint
    calls the same write_ai_entry (same _validate_ai_entry) the
    live driver posts to. This test posts the retry's actual body
    for run 063000 (verified against retry_diary.build_retry_body)
    with a stub model returning the exact 04-05 entry text, and
    asserts the route rejects it — 503 DIARY_FAILED, three model
    calls (validation rejected, retried with correction, gave
    up), nothing written. If the retry had its own weaker path,
    this test would see a 200."""

    # The retry's reconstructed body for logs/m1-20261127-063000.jsonl.
    RETRY_BODY = {
        "day_start_tick": 105600,
        "year": 125,
        "fort_name": "Erushtathtat",
        "decisions": [
            {"decision": "queue make_barrel x2 at building #7",
             "reason": "Empty barrels are the bottleneck.",
             "action": "queue_job", "ok": True, "result": None},
            {"decision": "queue brew x2 at building #8",
             "reason": "Use the 2 existing barrels.",
             "action": "queue_job", "ok": True, "result": None},
            {"decision": "queue make_bed x2 at building #7",
             "reason": "Two dwarves are very tired.",
             "action": "queue_job", "ok": True, "result": None},
            {"decision": "queue make_bed x3 at building #7",
             "reason": "Three citizens are exhausted.",
             "action": "queue_job", "ok": True, "result": None},
        ],
        "stocks_start": {"drink": 68, "food": 25, "wood": 122,
                         "stone": 0, "population": 7},
        "stocks_end": {"drink": 68, "food": 25, "wood": 121,
                       "stone": 0, "population": 7},
        "citizens": [],
        "citizens_start": [],
        "tick_start": 106696,
    }

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        daemon = _FakeDaemon()
        daemon.store = _EmptyStore()
        daemon.journal = _EmptyJournal()
        daemon.state_dir = self._tmp.name
        self._start(daemon=daemon)

    def tearDown(self):
        super().tearDown()
        self._tmp.cleanup()

    def test_retry_body_with_0405_entry_is_rejected(self):
        calls: list[list] = []

        class StubClient:
            def chat(self, messages):
                calls.append(list(messages))
                return EXACT_0405_ENTRY

        with mock.patch(
                "dfagent_harness.freeinference.FreeInferenceClient", StubClient):
            status, raw = self._req(
                "POST", "/v1/control/diary", self.RETRY_BODY)
        self.assertEqual(status, 503, raw)
        body = json.loads(raw)
        self.assertEqual(body["error"]["code"], "DIARY_FAILED")
        # The rejection now comes from the numbers check, not the
        # group check: the feed has no per-dwarf record (the
        # retry's store is empty), so the group check correctly
        # skips wound claims it cannot verify, and the numbers
        # check catches drink "39 from 33" against the run's 68.
        self.assertIn("drink 39", body["error"]["message"])
        self.assertIn("68", body["error"]["message"])
        # Rejected, retried with a correction, rejected again,
        # gave up after the third attempt — never written.
        self.assertEqual(len(calls), 3)
        retry = calls[1]
        self.assertTrue(any(
            m.get("role") == "user"
            and "rejected" in m.get("content", "")
            for m in retry))
        self.assertFalse(
            (Path(self._tmp.name) / "diary.md").exists())


class _OneWoundedStore(_EmptyStore):
    """One citizen, Olon, wounded in-day: the retry route's feed
    has a real dwarf, a real thread, and a real recent entry to
    carry to the model."""

    def unit_ids(self):
        return [101]

    def unit_history(self, uid, limit=None):
        return [{"tick": 105700, "unit_id": 101,
                 "name": "Olon Medtobalod", "profession": "Brewer",
                 "mood": -1, "mood_name": "none",
                 "stress_level": 40000, "stress_category": 3,
                 "needs": [], "wounds": [{"id": 1}],
                 "job": "Brewer", "relations": []}]


class TestDiaryWriteRetryFeedCarriesEntriesAndThreads(_HttpCase):
    """Audit R7 (route half): the retry route's feed reaches the
    model with the last entries and the day's threads — not just
    the rebuild's. The old retry path rebuilt the body from the
    run log alone, so the model never saw what yesterday's entry
    said or which threads were open."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        (Path(self._tmp.name) / "diary.md").write_text(
            "## 125-04-01 — First day\n\nOlon was thirsty all "
            "day, and the still was silent.\n")
        daemon = _FakeDaemon()
        daemon.store = _OneWoundedStore()
        daemon.journal = _EmptyJournal()
        daemon.state_dir = self._tmp.name
        self._start(daemon=daemon)

    def tearDown(self):
        super().tearDown()
        self._tmp.cleanup()

    def test_retry_prompt_carries_entry_and_thread(self):
        calls: list[list] = []

        class StubClient:
            def chat(self, messages):
                calls.append(list(messages))
                # Over the validator's 120-char minimum, and
                # naming no dwarf and no number, so the only
                # thing under test is what the prompt carried.
                return ("The still worked through the day and the "
                        "fort held together through the evening. "
                        "The dwarves kept at their work, and the "
                        "day passed without incident.")

        with mock.patch(
                "dfagent_harness.freeinference.FreeInferenceClient", StubClient):
            status, raw = self._req(
                "POST", "/v1/control/diary",
                TestDiaryWriteRetryValidation.RETRY_BODY)
        self.assertEqual(status, 200, raw)
        self.assertEqual(len(calls), 1)
        user = [m["content"] for m in calls[0]
                if m["role"] == "user"][0]
        # The previous entry reached the model (continuity).
        self.assertIn("Olon was thirsty all day", user)
        # The day's wounded thread reached it too.
        self.assertIn("Olon Medtobalod: wounded — 1 wound", user)
        # And the entry was written.
        self.assertIn("The still worked through the day",
                      (Path(self._tmp.name) / "diary.md").read_text())


class TestPercentDecoding(_HttpCase):
    def setUp(self):
        self._start()

    def test_unknown_endpoint_shows_decoded_path(self):
        # Live, GET /v1/area/Dug%20Space 404'd with
        # "no area 'Dug%20Space'" — the %20 was never decoded.
        status, raw = self._req("GET", "/v1/nope%20x")
        self.assertEqual(status, 404)
        self.assertIn("/v1/nope x",
                      json.loads(raw)["error"]["message"])


class TestAuth(_HttpCase):
    def setUp(self):
        self._start(token="s3cret")

    def test_health_needs_no_auth(self):
        status, _raw = self._req("GET", "/v1/health")
        self.assertEqual(status, 200)

    def test_missing_token_is_401(self):
        status, _raw = self._req("GET", "/v1/state")
        self.assertEqual(status, 401)

    def test_wrong_token_is_401(self):
        status, _raw = self._req(
            "GET", "/v1/state",
            headers={"Authorization": "Bearer nope"})
        self.assertEqual(status, 401)

    def test_right_token_passes_auth(self):
        status, _raw = self._req(
            "GET", "/v1/state",
            headers={"Authorization": "Bearer s3cret"})
        self.assertEqual(status, 503)  # no game, but auth passed


class _HealthClient:
    def __init__(self):
        self.version_calls = 0

    def get_version(self):
        self.version_calls += 1
        return {"df": "v0.47.05"}


class _StubPoller:
    def __init__(self):
        self.last_state = {"meta": {"version": {"df": "v0.47.05"}}}


class TestHealthBusy(_HttpCase):
    def setUp(self):
        self.client = _HealthClient()
        self.lock = threading.RLock()
        self._start(client=self.client, lock=self.lock,
                    poller=_StubPoller())

    def test_busy_lock_returns_200_with_busy_flag(self):
        self.lock.acquire()
        try:
            status, raw = self._req("GET", "/v1/health")
        finally:
            self.lock.release()
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertTrue(data["busy"])
        self.assertTrue(data["df_reachable"])
        self.assertEqual(self.client.version_calls, 0)

    def test_free_lock_reads_version(self):
        status, raw = self._req("GET", "/v1/health")
        data = json.loads(raw)
        self.assertFalse(data["busy"])
        self.assertTrue(data["df_reachable"])
        self.assertEqual(self.client.version_calls, 1)


class TestSseNoLoss(_HttpCase):
    def setUp(self):
        self._start()

    def test_events_published_after_connect_are_not_lost(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=5)
        conn.request("GET", "/v1/events?since=0",
                     headers={"Accept": "text/event-stream"})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)

        def read_event():
            event_id, data = None, None
            while True:
                line = resp.readline().decode().strip()
                if line == "":
                    return event_id, data
                if line.startswith("id:"):
                    event_id = int(line[3:].strip())
                elif line.startswith("data:"):
                    data = json.loads(line[5:].strip())

        # Publish after connecting: with subscribe-before-replay
        # every event lands in the replay or the live queue, never
        # in the gap between them — so all ten arrive exactly once.
        for i in range(10):
            self.bus.publish(make_event("report", "notice", {"n": i}))
        seen = []
        for _ in range(10):
            event_id, _data = read_event()
            seen.append(event_id)
        conn.close()
        self.assertEqual(seen, list(range(1, 11)))


def _canned_state():
    return {
        "status": {"year_tick": 1000},
        "buildings": {"list": []},
        "units": {"citizens": []},
        "map": {"size_tiles": [48, 48], "z_levels": 3},
    }


def _synthetic_scan():
    # 3x3x1, two open blocks — enough for derive_areas to run.
    def idx(bx, by, bz):
        return (bz * 3 + by) * 3 + bx
    return {
        "x_blocks": 3, "y_blocks": 3, "z_count": 1,
        "x_count": 48, "y_count": 48,
        "total_blocks": 9, "open_blocks": 2,
        "open": {idx(0, 0, 0), idx(1, 0, 0)},
        "up": set(), "down": set(),
        "scan_seconds": 0.0,
    }


class _StampedeClient:
    def call(self, method, req, resp_type):
        class _State:
            Value = True
        return _State(), ""

    def run_lua_json(self, code, timeout=None):
        raise AssertionError("run_lua_json must not be called")

    def get_version(self):
        return {"df": "v0.47.05"}


def _minimal_raw():
    return {
        "x_blocks": 3, "y_blocks": 3, "z_count": 1,
        "water_blocks": [], "magma_blocks": [], "mineral_blocks": [],
        "aquifer_by_z": [0], "aquifer_total": 0,
        "soil_by_z": [0], "stone_by_z": [0], "plants": [],
    }


class TestSpatialStampede(_HttpCase):
    def setUp(self):
        self._start(client=_StampedeClient())

    def test_concurrent_cold_areas_derive_once(self):
        scans = {"n": 0}

        def slow_scan(client):
            scans["n"] += 1
            time.sleep(0.3)
            return _synthetic_scan()

        results = []

        def hit():
            results.append(self._req("GET", "/v1/areas"))

        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
             mock.patch("dfagent_harness.spatial.scan_blocks",
                        side_effect=slow_scan):
            t1 = threading.Thread(target=hit)
            t2 = threading.Thread(target=hit)
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)
        self.assertEqual([s for s, _ in results], [200, 200])
        self.assertEqual(scans["n"], 1)

    def test_concurrent_cold_survey_runs_once(self):
        surveys = {"n": 0}

        def slow_survey(client, fort=(0, 0, 0)):
            surveys["n"] += 1
            time.sleep(0.3)
            return _minimal_raw()

        results = []

        def hit():
            results.append(self._req("GET", "/v1/survey"))

        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
             mock.patch("dfagent_harness.spatial.scan_blocks",
                        return_value=_synthetic_scan()), \
             mock.patch("dfagent_harness.survey.run_survey",
                        side_effect=slow_survey):
            t1 = threading.Thread(target=hit)
            t2 = threading.Thread(target=hit)
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)
        self.assertEqual([s for s, _ in results], [200, 200])
        self.assertEqual(surveys["n"], 1)

    def test_survey_uses_the_live_fort_centre(self):
        # The survey is measured from the buildings' centroid in
        # the live state, not the (97, 97, 175) embark default.
        captured = {}

        def cap_survey(client, fort):
            captured["fort"] = fort
            return _minimal_raw()

        state = {
            "status": {"year_tick": 1000},
            "buildings": {"list": [
                {"id": 1, "type": "Bed", "type_id": 0,
                 "x1": 0, "y1": 0, "x2": 0, "y2": 0, "z": 0,
                 "center": [10, 20, 0]},
                {"id": 2, "type": "Bed", "type_id": 0,
                 "x1": 1, "y1": 0, "x2": 1, "y2": 0, "z": 0,
                 "center": [30, 20, 0]}]},
            "units": {"citizens": []},
            "map": {"size_tiles": [48, 48], "z_levels": 3},
        }
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: state), \
             mock.patch("dfagent_harness.spatial.scan_blocks",
                        return_value=_synthetic_scan()), \
             mock.patch("dfagent_harness.survey.run_survey",
                        side_effect=cap_survey):
            status, raw = self._req("GET", "/v1/survey")
        self.assertEqual(status, 200)
        # Buildings' centroid: ((10 + 30) // 2, 20, 0).
        self.assertEqual(captured["fort"], (20, 20, 0))
        self.assertEqual(json.loads(raw)["fort_centre"], [20, 20, 0])


class TestFortCentreLandmarks(_HttpCase):
    """The 2026-12-04 follow-up to the survey fix: the overview's
    F landmark, the slice's F landmark, and the enriched area
    descriptions all read from the live fort centre, not the
    (97, 97, 175) embark-point default."""

    def setUp(self):
        self._start(client=_StampedeClient())

    def _live_state(self):
        # Two beds: the buildings' centroid is (20, 20, 0).
        return {
            "status": {"year_tick": 1000},
            "buildings": {"list": [
                {"id": 1, "type": "Bed", "type_id": 0,
                 "x1": 0, "y1": 0, "x2": 0, "y2": 0, "z": 0,
                 "center": [10, 20, 0]},
                {"id": 2, "type": "Bed", "type_id": 0,
                 "x1": 1, "y1": 0, "x2": 1, "y2": 0, "z": 0,
                 "center": [30, 20, 0]}]},
            "units": {"citizens": []},
            "map": {"size_tiles": [48, 48], "z_levels": 3},
        }

    def test_overview_f_landmark_uses_the_live_fort_centre(self):
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: self._live_state()), \
             mock.patch("dfagent_harness.spatial.scan_blocks",
                        return_value=_synthetic_scan()), \
             mock.patch("dfagent_harness.survey.run_survey",
                        return_value=_minimal_raw()):
            status, raw = self._req("GET", "/v1/overview")
        self.assertEqual(status, 200)
        out = json.loads(raw)
        self.assertEqual(out["fort"], [20, 20, 0])
        # F at x-block 1 (20 // 16), y-block 1 (20 // 16).
        self.assertIn("F", out["top_down"][1])

    def test_slice_landmark_uses_the_live_fort_centre(self):
        captured = {}

        def fake_render(client, x0, y0, z, x1, y1, layer="terrain",
                        allow_full=False, landmarks=None):
            captured["landmarks"] = landmarks
            return {"markers": []}

        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: self._live_state()), \
             mock.patch("dfagent_harness.spatial.scan_blocks",
                        return_value=_synthetic_scan()), \
             mock.patch("dfagent_harness.spatial.render_slice",
                        side_effect=fake_render):
            status, _ = self._req("GET", "/v1/areas")
            self.assertEqual(status, 200)
            status, _ = self._req(
                "GET", "/v1/slice?x0=0&y0=0&z=0&x1=47&y1=47")
        self.assertEqual(status, 200)
        self.assertEqual(captured["landmarks"],
                         [{"x": 20, "y": 20, "z": 0, "char": "F",
                           "what": "fort centre"}])
        # The slice legend names F the same way (not the embark
        # point, where the wagon stands).
        from dfagent_harness import spatial  # noqa: E402
        self.assertEqual(spatial.LEGEND["F"], "fort centre")

    def test_slice_landmark_falls_back_to_the_embark_point(self):
        # No areas derived yet: the slice landmark is the
        # embark-point default, as before.
        captured = {}

        def fake_render(client, x0, y0, z, x1, y1, layer="terrain",
                        allow_full=False, landmarks=None):
            captured["landmarks"] = landmarks
            return {"markers": []}

        with mock.patch("dfagent_harness.spatial.render_slice",
                        side_effect=fake_render):
            status, _ = self._req(
                "GET", "/v1/slice?x0=0&y0=0&z=0&x1=47&y1=47")
        self.assertEqual(status, 200)
        self.assertEqual(captured["landmarks"],
                         [{"x": 97, "y": 97, "z": 175, "char": "F",
                           "what": "fort centre"}])

    def test_enriched_descriptions_use_the_live_fort_centre(self):
        # The synthetic region spans x0..31, y0..15, z0..0, so
        # its middle (15, 7, 0) is 5 tiles west and 13 tiles
        # north of the live centre (20, 20, 0) — the embark
        # default would read 175 levels below instead.
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: self._live_state()), \
             mock.patch("dfagent_harness.spatial.scan_blocks",
                        return_value=_synthetic_scan()), \
             mock.patch("dfagent_harness.survey.run_survey",
                        return_value=_minimal_raw()):
            status, _ = self._req("GET", "/v1/survey")
            self.assertEqual(status, 200)
            status, raw = self._req("GET", "/v1/areas")
        self.assertEqual(status, 200)
        descs = [a["description"]
                 for a in json.loads(raw)["areas"]]
        self.assertTrue(any("5 tiles west and 13 tiles north" in d
                            for d in descs))
        self.assertFalse(any("175 levels below" in d for d in descs))

    def test_enriched_descriptions_fall_back_without_a_centre(self):
        # No buildings and no citizens: no live centre, so the
        # enriched descriptions fall back to the embark default.
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
             mock.patch("dfagent_harness.spatial.scan_blocks",
                        return_value=_synthetic_scan()), \
             mock.patch("dfagent_harness.survey.run_survey",
                        return_value=_minimal_raw()):
            status, _ = self._req("GET", "/v1/survey")
            self.assertEqual(status, 200)
            status, raw = self._req("GET", "/v1/areas")
        self.assertEqual(status, 200)
        descs = [a["description"]
                 for a in json.loads(raw)["areas"]]
        self.assertTrue(any("175 levels below" in d for d in descs))


class TestAreaSliceZ(_HttpCase):
    """GET /v1/area/:id slices the fort's main region at its
    top z on a fort with no surface area (the ground), not
    its bottom z (the floor); a dug area still takes the
    bottom z."""

    def _no_surface_state_and_scan(self):
        # S2 shape: one stockpile region over two z-levels
        # (blocks 0, 1, 9, 10) plus a separate dug region
        # (blocks 7, 8) below the surface level.
        def idx(bx, by, bz):
            return (bz * 3 + by) * 3 + bx
        scan = {
            "x_blocks": 3, "y_blocks": 3, "z_count": 2,
            "x_count": 48, "y_count": 48,
            "total_blocks": 18, "open_blocks": 6,
            "open": {idx(0, 0, 0), idx(1, 0, 0), idx(0, 0, 1),
                     idx(1, 0, 1), idx(1, 2, 0), idx(2, 2, 0)},
            "up": {idx(0, 0, 0)}, "down": set(),
            "scan_seconds": 0.0,
        }
        state = {
            "status": {"year_tick": 1000},
            "buildings": {"list": [
                {"id": 1, "type": "Stockpile", "type_id": 0,
                 "x1": 0, "y1": 0, "x2": 5, "y2": 5, "z": 1,
                 "center": [2, 2, 1]}]},
            "units": {"citizens": []},
            "map": {"size_tiles": [48, 48], "z_levels": 2},
        }
        return state, scan

    def test_main_region_slice_uses_top_z(self):
        state, scan = self._no_surface_state_and_scan()
        seen = {}

        def fake_slice(self, x0, y0, z, x1, y1, layer,
                       allow_full):
            seen.setdefault("zs", []).append(z)
            return {"z": z, "rows": []}

        class _Store:
            def earliest_unit_z(self):
                return None

        class _Daemon:
            def __init__(self):
                self.store = _Store()

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        return_value=state), \
                mock.patch("dfagent_harness.spatial.scan_blocks",
                           return_value=scan), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.server.context."
                           "ServerContext.get_slice", fake_slice):
            status, raw = self._req("GET", "/v1/area/area_0001")
            self.assertEqual(status, 200, raw)
            data = json.loads(raw)
            self.assertEqual(data["area"]["kind"], "stockpile")
            self.assertEqual(data["slice"]["z"], 1)
            # The dug area still slices at its bottom z.
            status, raw = self._req("GET", "/v1/area/area_0002")
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["slice"]["z"], 0)
        self.assertEqual(seen["zs"], [1, 0])


class TestSnapshotLoopWarnings(_HttpCase):
    """R2-1 intervention: GET /v1/snapshot (the route the model
    reads) must pass the planner's active loop blocks to the
    assembler, so the LOOP warning reaches the snapshot. The
    daemon's _record_snapshot already does; this route assembles
    fresh and dropped them (found live 2026-11-29: the bed was
    blocked, loop_blocked journalled, but the snapshot carried
    no LOOP item)."""

    def test_snapshot_passes_planner_loop_warnings(self):
        loops = [{"action": "build_furniture",
                  "goal_key": "production:bed",
                  "site": [94, 101, 175],
                  "reason": "site not free",
                  "suggestion": "Do not retry this action."}]

        class _Planner:
            def loop_warnings(self):
                return list(loops)

        class _Daemon:
            def __init__(self):
                self.planner = _Planner()
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured.get("loops"), loops)

    def test_snapshot_passes_gather_box_and_count(self):
        # Audit finding #8: GET /v1/snapshot (the route the
        # model reads) must pass the daemon's cached derived
        # gather box AND its unmarked-brewable count to the
        # assembler, so the Gather line names both. The route
        # passed the box but not the count, so the line always
        # read "(field count unknown)" even with 1199 shrubs
        # known (proven on scratch 2026-12-05).
        class _Planner:
            def loop_warnings(self):
                return []

        class _Daemon:
            def __init__(self):
                self.planner = _Planner()
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}
                self._gather_box = (92, 17, 50, 102, 27, 50)
                self._gather_brewable_unmarked = 1199

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured.get("gather_box"),
                         (92, 17, 50, 102, 27, 50))
        self.assertEqual(captured.get("gather_brewable_unmarked"),
                         1199)

    def test_snapshot_passes_planner_blocked_goals(self):
        # Decider-queued-backoff (2026-12-02): GET /v1/snapshot
        # (the route the model reads) must pass the planner's
        # backoff to the assembler, so the Blocked section
        # reaches the snapshot. The daemon's _record_snapshot
        # already does; this route assembles fresh and dropped
        # the loop blocks the same way before the fix.
        blocked = [{"goal_key": "queue_job:ab12cd34",
                    "action": "queue_job",
                    "kwargs": {"building_id": 9, "job": "cook",
                               "count": 3},
                    "retry_in_s": 42}]

        class _Planner:
            def loop_warnings(self):
                return []

            def deferred_queue(self):
                return []

            def blocked_goals(self):
                return list(blocked)

        class _Daemon:
            def __init__(self):
                self.planner = _Planner()
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured.get("blocked"), blocked)

    def test_snapshot_passes_diagnoser_stuck_jobs(self):
        # Stuck-job visibility (2026-12-02): GET /v1/snapshot
        # (the route the model reads) must pass the diagnoser's
        # currently-stuck jobs to the assembler, so the Stuck
        # jobs section reaches the snapshot. The daemon's
        # _record_snapshot already does; this route assembles
        # fresh and dropped the loop blocks the same way before
        # the fix. Fixture values are the live S1 ones: job
        # 3300 GatherPlants, not_taken, 9914 ticks pending.
        stuck = [{"job_id": 3300, "job_type": "GatherPlants",
                  "reaction": None, "cause": "not_taken",
                  "detail": "Job 3300 (GatherPlants) has sat "
                            "unassigned for 9914 ticks.",
                  "suggestion": "Check the site is reachable.",
                  "pending_ticks": 9914, "checks": []}]

        class _Planner:
            def loop_warnings(self):
                return []

            def deferred_queue(self):
                return []

            def blocked_goals(self):
                return []

        class _Diagnoser:
            def stuck_now(self):
                return list(stuck)

        class _Daemon:
            def __init__(self):
                self.planner = _Planner()
                self._suspended_jobs = _Diagnoser()
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured.get("stuck"), stuck)

    def test_snapshot_passes_suppression_registry(self):
        # Stuck-job part (b) v1: GET /v1/snapshot (the route the
        # model reads) must pass the daemon's suppression
        # registry to the assembler, so the Suppressed line
        # reaches the snapshot. The daemon's _record_snapshot
        # already does; this route assembled fresh and dropped
        # it. Fixture values are the live scratch ones: jobs
        # 15233 (GiveWater) and 15235 (RecoverWounded),
        # suppressed at tick 131180 after 6036 ticks, cause
        # unknown.
        suppressed = [{"job_id": 15233, "job_type": "GiveWater",
                       "reaction": None, "cause": "unknown",
                       "workshop": None, "building_id": None,
                       "first_suppressed_tick": 131180,
                       "pending_ticks_at_suppression": 6036},
                      {"job_id": 15235,
                       "job_type": "RecoverWounded",
                       "reaction": None, "cause": "unknown",
                       "workshop": None, "building_id": None,
                       "first_suppressed_tick": 131180,
                       "pending_ticks_at_suppression": 6036}]

        class _Planner:
            def loop_warnings(self):
                return []

            def deferred_queue(self):
                return []

            def blocked_goals(self):
                return []

        class _Daemon:
            def __init__(self):
                self.planner = _Planner()
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

            def suppressed_jobs_snapshot(self):
                return list(suppressed)

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured.get("suppressed"), suppressed)

    def test_snapshot_passes_flood_detection(self):
        # Flood wiring (R2-14): GET /v1/snapshot (the route the
        # model reads) must pass the daemon's latest flood
        # detection + response plan into the fresh state, so the
        # Flood section and the attention flood item reach the
        # snapshot. The daemon's _record_snapshot already does
        # (the tick state carries them); this route assembled
        # fresh from a new collect — which never runs the
        # slow-cadence water scan — so without the injection it
        # always rendered "Flood: no water scan yet" and the
        # model never saw the flood (found live on the scratch
        # fort: the tick's snapshot carried the danger flood
        # while GET /v1/snapshot did not, and the re-assembly
        # overwrote the tick's recorded flood section in the
        # Store). The fake detection is the live scratch one:
        # 27 tiles, danger, 1 dwarf in the water.
        detection = {
            "ok": True, "flood": True, "severity": "danger",
            "summary": ("water cluster 0: 27 tiles, max depth 2, "
                        "at (84, 84, z49); 1 dwarves in the water, "
                        "0 adjacent; 3 workshops flooded"),
            "clusters": [{"id": 0, "liquid": "water",
                          "tile_count": 27, "max_depth": 2,
                          "centroid": [84, 84, 49]}]}
        plan = {"steps": [
            {"task": "drain the flood", "executable": True}],
            "decisions_owed": [
                {"step": "isolate",
                 "reason": "no lever-link route"}]}

        class _Planner:
            def loop_warnings(self):
                return []

            def deferred_queue(self):
                return []

            def blocked_goals(self):
                return []

        class _Daemon:
            def __init__(self):
                self.planner = _Planner()
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}
                self._flood_detection = detection
                self._flood_plan = plan

            def suppressed_jobs_snapshot(self):
                return []

        captured_state = {}

        def fake_assemble(state, **kw):
            captured_state.update(state)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured_state.get("flood"), detection)
        self.assertEqual(captured_state.get("flood_plan"), plan)

    def test_snapshot_without_flood_detection_has_no_flood_key(self):
        # A daemon with no detection yet (before the first slow
        # scan) leaves the fresh state without a flood key, so
        # the section renders its no-scan-yet line — never a
        # guessed detection.
        class _Planner:
            def loop_warnings(self):
                return []

            def deferred_queue(self):
                return []

            def blocked_goals(self):
                return []

        class _Daemon:
            def __init__(self):
                self.planner = _Planner()
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}
                self._flood_detection = None
                self._flood_plan = None

            def suppressed_jobs_snapshot(self):
                return []

        captured_state = {}

        def fake_assemble(state, **kw):
            captured_state.update(state)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertNotIn("flood", captured_state)
        self.assertNotIn("flood_plan", captured_state)

    def test_snapshot_without_planner_has_no_loops(self):
        # A missing planner (before start) means no loop has been
        # detected: the route must still serve the snapshot, with
        # loops None, not fail.
        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertIsNone(captured.get("loops"))

    def test_snapshot_passes_trading_cache(self):
        # Depot wiring: GET /v1/snapshot (the route the model
        # reads) must pass the daemon's trading cache to the
        # assembler, so the Trade section — buy list, depot plan
        # and its refusals — reaches the snapshot. The daemon's
        # _record_snapshot already does; this route assembles
        # fresh and dropped it (found live 2026-11-29: the cache
        # carried a depot plan, the route rendered "Trade:
        # uncomputed").
        plan = {"buildable": True,
                "site": {"pos": [40, 40, 175],
                         "wagon_path_length": 37},
                "material": {"stock": "stone_units"},
                "summary": "buildable at (40, 40, 175)"}
        cache = {"buy": {"buy": [], "deferred": [], "summary": ""},
                 "sell": None, "sell_status": "unavailable",
                 "depot": False, "depot_plan": plan,
                 "depot_plan_status": "buildable at (40, 40, 175)",
                 "caravan": None, "broker": None,
                 "leader_available": False, "season": "Autumn",
                 "next_caravan_race": "dwarf", "agreement_plan": {}}

        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}
                self._trading_cache = cache

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured.get("trading"), cache)

    def test_snapshot_without_trading_cache_has_none(self):
        # No trading cache yet (before the first planner tick):
        # the route still serves the snapshot, with trading None.
        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertIsNone(captured.get("trading"))

    def test_snapshot_passes_decisions_and_events(self):
        # P1 (LLM live play): GET /v1/snapshot assembles fresh,
        # so like the trading cache it must pass the journal's
        # recent decisions and the bus's recent events itself —
        # the model reads via this route, and the daemon's tick
        # snapshot is not what the route serves. Journal rows
        # arrive newest-first; the route reverses them to
        # chronological, because _history renders the LAST two.
        newest_first = [
            {"decision": "build a farm plot", "ok": 0,
             "result": "failed: site not free"},
            {"decision": "queue brew x5", "ok": 1, "result": "ok"},
        ]
        bus_events = [{"type": "report", "severity": "notice",
                       "tick": 100,
                       "data": {"text": "It has started raining."}}]

        class _Journal:
            def recent_decisions(self, limit=100):
                return list(newest_first)

        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}
                self.journal = _Journal()
                self._recent_events = list(bus_events)

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured.get("decisions"),
                         list(reversed(newest_first)))
        self.assertEqual(captured.get("events"), bus_events)

    def test_snapshot_passes_model_events(self):
        # M3 + M4 (error surfacing): GET /v1/snapshot passes
        # the journal's recent daemon events to assemble, so
        # the route's snapshot carries the same REJECTED lines
        # and fallback notice the live decider gets. A journal
        # without recent_events (an old stub) degrades to None,
        # never a failed route — covered by
        # test_snapshot_passes_decisions_and_events, whose
        # _Journal has no recent_events method.
        journal_events = [
            {"at": 0.0, "tick": 1000,
             "kind": "model_action_rejected",
             "detail": "query: query actions are not available "
             "in live play"},
            {"at": 0.0, "tick": 1000, "kind": "model_failure",
             "detail": "network: boom"},
        ]

        class _Journal:
            def recent_decisions(self, limit=100):
                return []

            def recent_events(self, limit=100):
                return list(journal_events)

        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}
                self.journal = _Journal()
                self._recent_events = []

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured.get("model_events"),
                         journal_events)

    def test_snapshot_without_journal_has_no_decisions(self):
        # No journal yet (before start): the route still serves
        # the snapshot, with decisions/events None — the old
        # empty sections — not a failure.
        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

        captured = {}

        def fake_assemble(state, **kw):
            captured.update(kw)
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertIsNone(captured.get("decisions"))
        self.assertIsNone(captured.get("events"))

    def test_snapshot_attaches_cached_mood_probe(self):
        # R2-17: GET /v1/snapshot assembles fresh, so it never
        # sees the planner tick's state["moods"] — the route
        # must attach the daemon's cached probe result, or the
        # attention line never names the demanded materials.
        # The tick snapshot already does; this route dropped it
        # the same way it once dropped the loop blocks.
        probe = {"active": True, "dwarf_id": 1, "name": "Urist",
                 "mood": 0, "mood_name": "Fey",
                 "job_type": "StrangeMoodMason", "job_id": 77,
                 "job_pos": [-30000, -30000, -30000],
                 "claimed_workshop": None, "demands": []}

        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}
                self._moods_cache = dict(probe)

        captured = {}

        def fake_assemble(state, **kw):
            captured["state"] = state
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertEqual(captured["state"].get("moods"), probe)

    def test_snapshot_without_mood_cache_carries_no_moods(self):
        # No cache (no mood active): the route must not invent
        # a moods section — demands stay unknown.
        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

        captured = {}

        def fake_assemble(state, **kw):
            captured["state"] = state
            return {"text": "snap", "tokens": 1, "sections": {},
                    "wire_tokens": 1, "tick": 1000, "cuts": [],
                    "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        self.assertNotIn("moods", captured["state"])


class TestSnapshotCache(_HttpCase):
    """GET /v1/snapshot answers from the tick's cached snapshot
    (snapshot-endpoint-intermittent-failure, 2026-12-05): the
    fresh collect takes 30-40 s on a mature fort, so a 30 s
    client timed out on most attempts while the server was
    still working, with no server error. The daemon assembles
    the tick state a second time in the live=False wording and
    stashes it; the route serves that cache labelled
    (fresh=false, tick, age), and ?fresh=1 forces the old
    fresh-collect path."""

    def _cached_snap(self):
        return {"text": "cached snap", "tokens": 42,
                "sections": {"stocks": "Stocks: drink 490"},
                "wire_tokens": 42, "tick": 373028, "cuts": [],
                "suggestion": "Suggested action: run the brew task",
                "section_errors": [], "cost": {}}

    def _daemon_with_cache(self, snap, age_s=45.0):
        class _Daemon:
            def __init__(self):
                self._last_http_snapshot = {
                    "snap": snap, "tick": 373028,
                    "assembled_at": time.monotonic() - age_s}
                # The fresh path (?fresh=1) reads these; without
                # a store it would build the real default Store.
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}
        return _Daemon()

    def test_cached_snapshot_served_without_collect(self):
        # No RPC at all: any client call is a failure, and the
        # mocked collect is a second tripwire.
        snap = self._cached_snap()
        self._start(client=_ExplodingClient(),
                    daemon=self._daemon_with_cache(snap))
        with mock.patch(
                "dfagent_harness.observe.collect",
                side_effect=AssertionError("collect ran")):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertEqual(data["text"], "cached snap")
        self.assertFalse(data["fresh"])
        self.assertEqual(data["snapshot_tick"], 373028)
        self.assertGreaterEqual(data["snapshot_age_s"], 45)
        self.assertLess(data["snapshot_age_s"], 120)
        self.assertEqual(data["cost"]["ms"], 0)
        # Serving must not mutate the daemon's cached dict.
        self.assertNotIn("fresh", snap)
        self.assertNotIn("snapshot_age_s", snap)

    def test_cached_snapshot_age_label(self):
        # Age label within the stale bound (600 s,
        # snapshot-section-starvation): a 300 s-old cache is
        # still served, labelled with its real age. Past the
        # bound the route fresh-collects instead — pinned in
        # test_snapshot_section_starvation.py.
        snap = self._cached_snap()
        self._start(client=_ExplodingClient(),
                    daemon=self._daemon_with_cache(snap, age_s=300.0))
        status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertGreaterEqual(data["snapshot_age_s"], 290)
        self.assertLess(data["snapshot_age_s"], 360)

    def test_fresh_param_bypasses_cache(self):
        snap = self._cached_snap()
        daemon = self._daemon_with_cache(snap)

        def fake_assemble(state, **kw):
            return {"text": "fresh snap", "tokens": 1,
                    "sections": {}, "wire_tokens": 1, "tick": 1001,
                    "cuts": [], "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=daemon)
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot?fresh=1")
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertEqual(data["text"], "fresh snap")
        self.assertTrue(data["fresh"])

    def test_no_cache_falls_back_to_fresh(self):
        # A daemon without the cache attribute (before the first
        # tick) takes the old fresh path, labelled fresh.
        class _Daemon:
            def __init__(self):
                self.planner = None
                self.store = object()
                self._sites_cache = {"areas": []}
                self._sites_cache_at = time.monotonic()
                self._placement_cache = {"workshop": []}

        def fake_assemble(state, **kw):
            return {"text": "fresh snap", "tokens": 1,
                    "sections": {}, "wire_tokens": 1, "tick": 1001,
                    "cuts": [], "suggestion": "", "cost": {}}

        self._start(client=object(), daemon=_Daemon())
        with mock.patch("dfagent_harness.observe.collect",
                        side_effect=lambda *a, **k: _canned_state()), \
                mock.patch("dfagent_harness.read_safety.paused_read",
                           side_effect=lambda client, fn: fn()), \
                mock.patch("dfagent_harness.assembler.assemble",
                           side_effect=fake_assemble):
            status, raw = self._req("GET", "/v1/snapshot")
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertEqual(data["text"], "fresh snap")
        self.assertTrue(data["fresh"])


class TestDecisionsRoute(_HttpCase):
    """GET /v1/decisions (decision-log step 2) + GET
    /v1/decisions.html (step 3), against a real Journal in a tmp
    state dir. The route is a pure SQLite read on an HTTP thread
    while the Journal is locked (T2a); the test drives it through
    the live in-process server, not the handler function."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)
        self.journal = Journal(self.state_dir / "journal.db")
        d = Decision(1, "needs", "brew drink now", "drink 2u",
                     "queue_job", {"building_id": 10}, "drink:brew")
        self.ids = []
        self.ids.append(self.journal.log_decision(
            d, tick=100, year=125, ok=True, result="queued",
            status="executed", fallback_reason="decider_rule"))
        self.ids.append(self.journal.log_decision(
            Decision(2, "needs", "gather plants", "food 10u",
                     "queue_job", {}, "food:gather"),
            tick=200, year=125, ok=None,
            result="deferred: action cap reached (2 per tick)",
            status="deferred", fallback_reason="decider_rule"))
        self.ids.append(self.journal.log_decision(
            Decision(1, "threat", "flee", "hostile near", "pause",
                     {}, "threat:flee"),
            tick=300, year=125, ok=False, result="failed",
            status="failed", fallback_reason="decider_rule"))

        class _Daemon:
            pass

        daemon = _Daemon()
        daemon.journal = self.journal
        daemon.state_dir = self.state_dir
        self._start(daemon=daemon)

    def tearDown(self):
        super().tearDown()
        self.journal.close()
        self._tmp.cleanup()

    def test_journal_and_decisions_serve_detail(self):
        # M2 journal-evidence: a row logged with detail serves
        # it behind both /v1/journal and /v1/decisions, in full;
        # rows logged without detail read detail None.
        box = [70, 70, 108, 125, 125, 108]
        detail = {"box": box, "kind": "shrub", "mark": True,
                  "changed": 2,
                  "job_evidence": {"jobs": [
                      {"id": 1001, "type": "GatherPlants",
                       "pos": [70, 70, 108]},
                      {"id": 1002, "type": "GatherPlants",
                       "pos": [71, 70, 108]}]}}
        self.journal.log_decision(
            Decision(2, "needs", "gather plants", "food 10u",
                     "designate_gather", {"box": box},
                     "food:gather"),
            tick=72843, year=677, ok=True,
            result=("marked 2 shrub(s) in [70, 70, 108, 125, 125, "
                    "108]; 2 GatherPlants job(s) spawned"),
            status="executed", fallback_reason="decider_rule",
            detail=detail)
        for path in ("/v1/journal", "/v1/decisions"):
            status, raw = self._req("GET", path)
            self.assertEqual(status, 200, raw)
            rows = json.loads(raw)["decisions"]
            newest = rows[0]
            self.assertEqual(newest["detail"], detail)
            self.assertEqual(
                len(newest["detail"]["job_evidence"]["jobs"]), 2)
            old = [r for r in rows if r["id"] == self.ids[0]][0]
            self.assertIsNone(old["detail"])

    def test_no_params_returns_newest_first(self):
        status, raw = self._req("GET", "/v1/decisions")
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertEqual(data["count"], 3)
        self.assertEqual(data["total"], 3)
        self.assertEqual([r["id"] for r in data["decisions"]],
                         list(reversed(self.ids)))
        # Rows carry the step-1 fields the window renders.
        self.assertEqual(data["decisions"][0]["status"], "failed")
        self.assertEqual(data["decisions"][1]["status"], "deferred")

    def test_filters(self):
        status, raw = self._req(
            "GET", "/v1/decisions?domain=needs")
        self.assertEqual(status, 200, raw)
        data = json.loads(raw)
        self.assertEqual(data["total"], 2)
        self.assertEqual([r["id"] for r in data["decisions"]],
                         [self.ids[1], self.ids[0]])
        status, raw = self._req("GET", "/v1/decisions?ok=true")
        self.assertEqual([r["id"] for r in json.loads(raw)["decisions"]],
                         [self.ids[0]])
        status, raw = self._req("GET", "/v1/decisions?ok=0")
        self.assertEqual([r["id"] for r in json.loads(raw)["decisions"]],
                         [self.ids[2]])
        status, raw = self._req(
            "GET", "/v1/decisions?tick_start=150&tick_end=250")
        self.assertEqual([r["id"] for r in json.loads(raw)["decisions"]],
                         [self.ids[1]])
        status, raw = self._req("GET", "/v1/decisions?limit=2")
        data = json.loads(raw)
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["total"], 3)
        self.assertEqual([r["id"] for r in data["decisions"]],
                         [self.ids[2], self.ids[1]])
        # before_id pages older than a row id.
        status, raw = self._req(
            "GET", f"/v1/decisions?before_id={self.ids[1]}")
        self.assertEqual([r["id"] for r in json.loads(raw)["decisions"]],
                         [self.ids[0]])

    def test_malformed_inputs_are_400(self):
        # Non-int ticks, negative limits, unknown domains are
        # 400s, not 500s (design step 2 proof bar).
        bad = [
            "/v1/decisions?tick_start=abc",
            "/v1/decisions?tick_start=1.5",
            "/v1/decisions?tick_end=xyz",
            "/v1/decisions?tick_start=-1",
            "/v1/decisions?tick_end=-5",
            "/v1/decisions?tick_start=300&tick_end=100",
            "/v1/decisions?limit=abc",
            "/v1/decisions?limit=0",
            "/v1/decisions?limit=-1",
            "/v1/decisions?domain=bogus",
            "/v1/decisions?ok=maybe",
            "/v1/decisions?ok=2",
            "/v1/decisions?before_id=xyz",
            "/v1/decisions?before_id=-3",
        ]
        for path in bad:
            with self.subTest(path=path):
                status, raw = self._req("GET", path)
                self.assertEqual(status, 400, raw)
                self.assertEqual(json.loads(raw)["error"]["code"],
                                 "BAD_REQUEST")

    def test_limit_above_cap_clamps(self):
        status, raw = self._req("GET", "/v1/decisions?limit=5000")
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["count"], 3)

    def test_no_daemon_is_503(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self._start()
        status, raw = self._req("GET", "/v1/decisions")
        self.assertEqual(status, 503, raw)

    def test_decisions_html_serves_file(self):
        render_decisions_html(self.journal,
                              decisions_html_path(self.state_dir),
                              fort_name="Testfort")
        status, raw = self._req("GET", "/v1/decisions.html")
        self.assertEqual(status, 200, raw)
        self.assertIn(b"Decisions of Testfort", raw)
        self.assertIn(b"brew drink now", raw)

    def test_decisions_html_missing_is_404(self):
        status, raw = self._req("GET", "/v1/decisions.html")
        self.assertEqual(status, 404, raw)
        self.assertEqual(json.loads(raw)["error"]["code"], "NOT_FOUND")

    def test_spectator_html_serves_file(self):
        from dfagent_harness.spectator import (
            render_spectator_html, spectator_html_path)
        render_spectator_html(
            {"status": {"paused": True, "year": 125, "tick": 100,
                        "citizens": 2, "hostiles": [], "drink": 30,
                        "food": 99, "wood": 1069, "stone": 2},
             "attention": [], "events": [], "citizens": []},
            spectator_html_path(self.state_dir),
            fort_name="Testfort")
        status, raw = self._req("GET", "/v1/spectator.html")
        self.assertEqual(status, 200, raw)
        self.assertIn(b"Spectator", raw)
        self.assertIn(b"Testfort", raw)
        self.assertIn(b"decisions.html", raw)

    def test_spectator_html_missing_is_404(self):
        status, raw = self._req("GET", "/v1/spectator.html")
        self.assertEqual(status, 404, raw)
        self.assertEqual(json.loads(raw)["error"]["code"], "NOT_FOUND")


class TestIndustriesRoute(_HttpCase):
    """GET /v1/industries (R2-20): the chain_status output plus
    the headline numbers. Offline: 503 with no game; 200 with a
    mocked collect (the fixture is the live scratch fort,
    125-08-10)."""

    def _scratch_state(self):
        return {
            "status": {"date": "125-08-10", "year": 125},
            "stocks": {
                "wood_units": 118, "stone_units": 26,
                "fuel_units": 0,
                "fuel_by_kind": {"charcoal": 0, "coke": 0},
                "ash_units": 1, "anvil_units": 1, "blocks_units": 0,
                "metal_bar_units": 1, "leather_units": 0,
                "quern_units": 0, "millstone_units": 0,
                "by_material": [
                    {"type": "BOULDER", "material": "LIMESTONE",
                     "units": 6},
                    {"type": "BOULDER", "material": "MARBLE",
                     "units": 6},
                    {"type": "BAR", "material": "ASH", "units": 1},
                    {"type": "ROUGH", "material": "HONEY YELLOW BERYL",
                     "units": 10},
                ],
            },
            "buildings": {"list": [
                {"id": 13, "type": "Furnace", "subtype": "WoodFurnace",
                 "construction_stage": 3},
                {"id": 14, "type": "Furnace", "subtype": "Smelter",
                 "construction_stage": 3},
                {"id": 15, "type": "Workshop", "subtype": "Jewelers",
                 "construction_stage": 3},
            ]},
            "jobs": {"list": []},
        }

    def test_without_game_is_503(self):
        self._start()
        status, raw = self._req("GET", "/v1/industries")
        self.assertEqual(status, 503, raw)
        self.assertEqual(json.loads(raw)["error"]["code"],
                         "GAME_NOT_RUNNING")

    def test_with_mocked_collect_returns_chains(self):
        from dfagent_harness import read_safety
        state = self._scratch_state()
        self._start(client=object())
        with mock.patch.object(
                read_safety, "paused_read",
                return_value=state):
            status, raw = self._req("GET", "/v1/industries")
        self.assertEqual(status, 200, raw)
        body = json.loads(raw)
        self.assertTrue(body["available"])
        chains = body["chains"]
        self.assertTrue(chains["fuel"]["can_run"])
        self.assertTrue(chains["gems"]["can_run"])
        self.assertFalse(chains["metal"]["can_run"])
        headlines = body["headlines"]
        self.assertEqual(headlines["fuel_units"], 0)
        self.assertEqual(headlines["ash_units"], 1)
        self.assertEqual(headlines["anvil_units"], 1)
        self.assertEqual(headlines["wood_units"], 118)


class TestStatusFreshness(unittest.TestCase):
    """GLM Tier 2: GET /v1/status surfaces the poller's freshness
    so a caller can tell a fresh null from stale missing stocks."""

    class _CaptureHandler:
        def __init__(self):
            self.status = None
            self.body = b""
            self.wfile = self

        def send_response(self, code):
            self.status = code

        def send_header(self, key, value):
            pass

        def end_headers(self):
            pass

        def write(self, data):
            self.body += data

    def _state(self):
        return {
            "status": {"date": "125-06-02", "year": 125,
                       "year_tick": 72000, "paused": True,
                       "focus": "dwarfmode/Default",
                       "population": {"citizens": 10, "animals": 6},
                       "fort_name": "Erushtathtat"},
            "stocks": {"drink_units": 9, "food_units": 25,
                       "wood_units": 211, "stone_units": 500,
                       "seeds_units": 10, "barrels": 5},
            "units": {"citizens": [], "hostiles": [],
                      "total_active_units": 16},
            "buildings": {"summary": [], "list": []},
            "jobs": {"list": [], "manager_orders": []},
            "items": {"by_type": []},
        }

    def _ctx(self, poller):
        from dfagent_harness.server.context import ServerContext
        return ServerContext(
            bus=EventBus(), client=None, poller=poller, daemon=None,
            token=None, rpc_lock=threading.RLock(),
            started=time.time(), allow_raw_actions=False)

    def test_status_includes_freshness(self):
        import types
        from dfagent_harness.server.routes_health import status as route
        freshness = {"polled_at": time.time(), "age_s": 3.2,
                     "sections": {"status": 3.2, "units": 3.2,
                                  "jobs": 3.2, "reports": 3.2,
                                  "justice": 3.2, "stocks": 45.0,
                                  "mandates": 45.0},
                     "stocks": "fresh"}
        poller = types.SimpleNamespace(
            last_state=self._state(),
            freshness=lambda: freshness)
        handler = self._CaptureHandler()
        route(self._ctx(poller), handler, {}, "/v1/status", None)
        self.assertEqual(handler.status, 200)
        data = json.loads(handler.body)
        self.assertEqual(data["freshness"], freshness)
        self.assertEqual(data["drink"], 9)
        self.assertEqual(data["tick"], 72000)

    def test_freshness_none_without_poller(self):
        ctx = self._ctx(None)
        self.assertIsNone(ctx.get_freshness())

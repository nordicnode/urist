"""Offline tests for scripts/lp26_focus_watch.py (LP-26 relief
threshold watch on the scratch fort).

The parser takes untrusted input (the daemon's /v1/units JSON),
so it gets the malformed-input table. The HTTP fetch is tested
against a loopback server, never the game.
"""

import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

_SPEC = importlib.util.spec_from_file_location(
    "lp26_focus_watch",
    Path(__file__).resolve().parent.parent / "scripts"
    / "lp26_focus_watch.py")
fw = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fw)

GOOD_PAYLOAD = {
    "units": [
        {"id": 8169, "name": "A",
         "needs": [{"need": "CraftObject", "focus": -15150,
                    "level": 5},
                   {"need": "EatGoodMeal", "focus": -2000,
                    "level": 2}]},
        {"id": 8170, "name": "B",
         "needs": [{"need": "CraftObject", "focus": -9000,
                    "level": 1}]},
        {"id": 8171, "name": "C",
         "needs": [{"need": "EatGoodMeal", "focus": -6060,
                    "level": 3}]},
    ],
    "count": 3,
}


class TestParseUnitsPayload(unittest.TestCase):
    def test_good_payload(self):
        citizens = fw.parse_units_payload(GOOD_PAYLOAD)
        self.assertEqual(len(citizens), 3)
        self.assertEqual(citizens[0]["needs"],
                         [{"need": "CraftObject", "focus": -15150},
                          {"need": "EatGoodMeal", "focus": -2000}])

    def test_malformed_envelope_raises(self):
        # Malformed-input table: the envelope must be a dict
        # with a list "units", or the watch must fail loudly —
        # never silently report "no crossing".
        for bad in (None, [], "x", 42, {}, {"units": {}},
                    {"units": "x"}, {"units": None}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fw.parse_units_payload(bad)

    def test_malformed_records_are_skipped_not_fatal(self):
        payload = {"units": [
            None, "x", 42,
            {"id": 1, "name": "NoNeeds"},
            {"id": 2, "name": "BadNeeds", "needs": "x"},
            {"id": 3, "name": "Mixed", "needs": [
                {"need": "CraftObject", "focus": -100},
                {"need": "CraftObject", "focus": True},
                {"need": "CraftObject", "focus": 1.5},
                {"need": 7, "focus": -200},
                {"focus": -300},
                "junk",
                None,
            ]},
        ]}
        citizens = fw.parse_units_payload(payload)
        self.assertEqual([c["id"] for c in citizens], [1, 2, 3])
        self.assertEqual(citizens[0]["needs"], [])
        self.assertEqual(citizens[1]["needs"], [])
        self.assertEqual(citizens[2]["needs"],
                         [{"need": "CraftObject", "focus": -100}])

    def test_deepest_uses_worst_need_focus(self):
        citizens = fw.parse_units_payload(GOOD_PAYLOAD)
        focus, citizen = fw.worst_need_focus(
            citizens, "CraftObject")
        self.assertEqual((focus, citizen["id"]), (-15150, 8169))
        focus, _ = fw.worst_need_focus(citizens, "NoSuchNeed")
        self.assertIsNone(focus)


class TestResolveToken(unittest.TestCase):
    def test_explicit_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "token").write_text("file-token\n")
            with mock.patch.dict(os.environ,
                                 {"DFH_AGENT_TOKEN": "env-token"}):
                self.assertEqual(
                    fw.resolve_token(tmp, "explicit"), "explicit")

    def test_env_wins_over_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "token").write_text("file-token\n")
            with mock.patch.dict(os.environ,
                                 {"DFH_AGENT_TOKEN": "env-token"}):
                self.assertEqual(
                    fw.resolve_token(tmp), "env-token")

    def test_file_used_when_no_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "token").write_text("file-token\n")
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    fw.resolve_token(tmp), "file-token")

    def test_missing_and_empty_token_are_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertIsNone(fw.resolve_token(tmp))
                (Path(tmp) / "token").write_text("  \n")
                self.assertIsNone(fw.resolve_token(tmp))


class _Handler(BaseHTTPRequestHandler):
    payload = GOOD_PAYLOAD
    code = 200
    raw = None

    def do_GET(self):
        body = (self.raw if self.raw is not None
                else json.dumps(self.payload)).encode("utf-8")
        self.send_response(self.code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _serve(handler_cls=_Handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever,
                              daemon=True)
    thread.start()
    return server


class TestFetchUnits(unittest.TestCase):
    def test_success(self):
        server = _serve()
        try:
            url = (f"http://127.0.0.1:"
                   f"{server.server_address[1]}")
            data = fw.fetch_units(url, "tok")
            self.assertEqual(data["count"], 3)
        finally:
            server.shutdown()
            server.server_close()

    def test_http_error_raises(self):
        class H(_Handler):
            code = 401

        server = _serve(H)
        try:
            url = (f"http://127.0.0.1:"
                   f"{server.server_address[1]}")
            with self.assertRaises(RuntimeError):
                fw.fetch_units(url, "bad-token")
        finally:
            server.shutdown()
            server.server_close()

    def test_non_json_and_non_object_raise(self):
        for raw in ("not json", "[1, 2]", '"str"'):
            class H(_Handler):
                pass

            H.raw = raw
            server = _serve(H)
            try:
                url = (f"http://127.0.0.1:"
                       f"{server.server_address[1]}")
                with self.subTest(raw=raw):
                    with self.assertRaises(RuntimeError):
                        fw.fetch_units(url, None)
            finally:
                server.shutdown()
                server.server_close()
                H.raw = None

    def test_unreachable_raises(self):
        with self.assertRaises(RuntimeError):
            fw.fetch_units("http://127.0.0.1:1", None, timeout=1.0)


class TestSampleLine(unittest.TestCase):
    def test_line_names_deepest_and_all_citizens(self):
        citizens = fw.parse_units_payload(GOOD_PAYLOAD)
        line = fw.sample_line(citizens, "CraftObject")
        self.assertIn("CraftObject deepest -15150 (A)", line)
        self.assertIn("8169:-15150", line)
        self.assertIn("8170:-9000", line)
        self.assertIn("8171:-", line)

    def test_line_when_nobody_carries_the_need(self):
        citizens = fw.parse_units_payload(GOOD_PAYLOAD)
        line = fw.sample_line(citizens, "NoSuchNeed")
        self.assertIn("no citizen carries this need", line)


class TestMainOnce(unittest.TestCase):
    def test_once_crossed_returns_0(self):
        deep = {"units": [
            {"id": 8169, "name": "A",
             "needs": [{"need": "CraftObject", "focus": -20001}]}]}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(fw, "fetch_units",
                                   return_value=deep):
                rc = fw.main(["--once", "--state-dir", tmp,
                              "--url", "http://127.0.0.1:9"])
        self.assertEqual(rc, 0)

    def test_once_not_crossed_returns_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(fw, "fetch_units",
                                   return_value=GOOD_PAYLOAD):
                rc = fw.main(["--once", "--state-dir", tmp,
                              "--url", "http://127.0.0.1:9"])
        self.assertEqual(rc, 3)

    def test_repeated_failures_return_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(
                    fw, "fetch_units",
                    side_effect=RuntimeError("down")), \
                 mock.patch.object(fw.time, "sleep"):
                rc = fw.main(["--state-dir", tmp,
                              "--url", "http://127.0.0.1:9",
                              "--interval", "60"])
        self.assertEqual(rc, 1)

    def test_bad_interval_and_timeout_return_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = fw.main(["--state-dir", tmp,
                          "--url", "http://127.0.0.1:9",
                          "--interval", "0"])
            self.assertEqual(rc, 2)
            rc = fw.main(["--state-dir", tmp,
                          "--url", "http://127.0.0.1:9",
                          "--timeout", "-5"])
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()

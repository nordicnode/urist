"""Tests for wiki lookup as a runtime tool (GOAL.md step 5,
guidance layer 6).

The agent asks the harness for DF knowledge; the harness answers
from the local DF wiki export (FTS + semantic indexes via dfq.py).
Hybrid is the best default for vague questions; plain FTS search
is the fast fallback.
"""

import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dfagent_harness import actions, briefings, wiki  # noqa: E402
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


class TestWikiOffline(WikiFixtureMixin, unittest.TestCase):
    # Runs against the repo-local fixture dfq.py (see wiki_fixture.py),
    # not the external DF wiki export, so the offline suite is hermetic.
    def test_search_returns_the_alcohol_page(self):
        # FTS search is fast and needs no model load.
        result = wiki.wiki_search("how to brew alcohol", mode="search",
                                  limit=3)
        self.assertIn("results", result)
        self.assertGreater(len(result["results"]), 0)
        self.assertEqual(result["results"][0]["slug"], "alcohol")
        self.assertIn("brewing", result["results"][0]["snippet"].lower())

    def test_unknown_mode_is_a_value_error(self):
        with self.assertRaises(ValueError):
            wiki.wiki_search("brewing", mode="bogus")

    def test_hybrid_passes_persistent_model_cache(self):
        # Regression: FastEmbed defaults its model cache to
        # /tmp/fastembed_cache, which the VM wipes on every
        # replacement; the next hybrid call then 503s because the
        # daemon has no proxy vars to re-download the model
        # (observed live 2026-11-27). The subprocess env must pin
        # the cache to the home dir so it survives replacements.
        from unittest import mock
        fake = mock.Mock()
        fake.returncode = 0
        fake.stdout = json.dumps({"query": "brewing", "results": []})
        with mock.patch("dfagent_harness.wiki.subprocess.run",
                        return_value=fake) as run:
            wiki.wiki_search("brewing", mode="hybrid", limit=1)
        env = run.call_args.kwargs["env"]
        self.assertEqual(
            env["FASTEMBED_CACHE_PATH"],
            str(Path.home() / ".cache" / "fastembed"))
        self.assertEqual(env["NO_PROXY"], "localhost,127.0.0.1")

    def test_prefetch_maps_event_kinds(self):
        # A strange mood pre-fetches the strange-mood page.
        results = wiki.prefetch_for_event("strange_mood")
        self.assertGreater(len(results), 0)
        self.assertIn("strange", results[0]["title"].lower())
        # The kinds the attention system actually emits (2026-11-27):
        # low_drink / low_food are the fort's most common killers
        # and "hostile" is the briefing key for threat items — all
        # three returned [] before the mapping was added, so no wiki
        # context was ever pre-fetched for the events the model
        # faces every run.
        results = wiki.prefetch_for_event("low_drink")
        self.assertGreater(len(results), 0)
        self.assertIn("brew", " ".join(
            r.get("title", "") for r in results).lower())
        results = wiki.prefetch_for_event("low_food")
        self.assertGreater(len(results), 0)
        results = wiki.prefetch_for_event("hostile")
        self.assertGreater(len(results), 0)
        results = wiki.prefetch_for_event("threat")
        self.assertGreater(len(results), 0)
        # An unmapped kind returns nothing (no guess).
        self.assertEqual(wiki.prefetch_for_event("snapshot"), [])

    def test_page_dump(self):
        page = wiki.wiki_page("alcohol")
        self.assertEqual(page.get("slug"), "alcohol")
        self.assertGreater(len(page.get("text", "")), 1000)

    def test_title_mode_parses_real_dfq_plain_lines(self):
        # The real dfq.py title subcommand takes neither --limit
        # nor --json (argparse exits 2) and prints plain lines
        # `Alcohol  [alcohol]  (2,913 words)`. The harness used to
        # pass both flags, so title mode always 503'd against the
        # real export while the fixture (which accepted them)
        # hid it. The fixture now matches the real shape.
        result = wiki.wiki_search("alcohol", mode="title", limit=5)
        self.assertEqual(result["results"][0]["slug"], "alcohol")
        self.assertEqual(result["results"][0]["title"], "Alcohol")
        self.assertGreater(result["results"][0]["words"], 0)
        # No match is the wiki answering: empty results, no error
        # (real dfq prints `No page titled "...".`, rc 0).
        result = wiki.wiki_search("no-such-page-xyz", mode="title")
        self.assertEqual(result["results"], [])


class TestWikiUnavailable(unittest.TestCase):
    """The export is external (not in the repo): on a fresh
    machine pieces of it are absent. Every absence must be a
    named WikiUnavailableError — never a silent empty result, an
    unnamed OSError/TimeoutExpired escaping as a 502, or a hang.
    Shapes are grounded in the real dfq.py (missing-index and
    missing-vector-index stderr, title plain lines) observed
    against ~/workspace/df-wiki-export."""

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.missing_dir = Path(self._tmp.name) / "no-export"
        briefings.clear_wiki_cache()
        self.addCleanup(briefings.clear_wiki_cache)

    def _missing_export(self):
        return mock.patch.multiple(
            wiki, DFQ=self.missing_dir / "dfq.py",
            WIKI_DIR=self.missing_dir,
            VENV_PYTHON=self.missing_dir / "venv" / "bin" / "python")

    def test_missing_export_is_named_everywhere(self):
        with self._missing_export():
            for call in (
                    lambda: wiki.wiki_search("brewing",
                                             mode="search"),
                    lambda: wiki.wiki_search("brewing",
                                             mode="hybrid"),
                    lambda: wiki.wiki_page("alcohol"),
                    lambda: wiki.prefetch_for_event("low_drink")):
                with self.assertRaises(
                        wiki.WikiUnavailableError) as caught:
                    call()
                self.assertIn("wiki query tool not found",
                              str(caught.exception))
                self.assertIn("DFH_WIKI_DIR", str(caught.exception))
            # An unmapped kind still returns [] (no lookup made).
            self.assertEqual(wiki.prefetch_for_event("snapshot"), [])

    def test_missing_venv_python_is_named_not_oserror(self):
        # dfq.py present (fixture), venv absent: hybrid is the
        # route default, and this used to raise FileNotFoundError
        # past the route's 503 handler (502 RPC_ERROR) and crash
        # the briefing prefetch.
        from wiki_fixture import FIXTURE_DIR, FIXTURE_DFQ
        with mock.patch.multiple(
                wiki, DFQ=FIXTURE_DFQ, WIKI_DIR=FIXTURE_DIR,
                VENV_PYTHON=self.missing_dir / "venv" / "bin"
                / "python"):
            with self.assertRaises(
                    wiki.WikiUnavailableError) as caught:
                wiki.wiki_search("brewing", mode="hybrid")
            self.assertIn("venv python not found",
                          str(caught.exception))
            self.assertIn("mode=search works without it",
                          str(caught.exception))
            # FTS search needs no venv and still answers.
            result = wiki.wiki_search("brewing", mode="search",
                                      limit=1)
            self.assertTrue(result["results"])

    def test_timeout_is_named_not_a_hang_or_escape(self):
        # Patch DFQ/WIKI_DIR to the fixture: without it, a machine
        # with no wiki export (CI) raises "query tool not found"
        # before the mocked subprocess is reached.
        from wiki_fixture import FIXTURE_DIR, FIXTURE_DFQ
        with mock.patch.multiple(
                wiki, DFQ=FIXTURE_DFQ, WIKI_DIR=FIXTURE_DIR), \
                mock.patch(
                "dfagent_harness.wiki.subprocess.run",
                side_effect=subprocess.TimeoutExpired(
                    cmd="dfq.py", timeout=120)):
            with self.assertRaises(
                    wiki.WikiUnavailableError) as caught:
                wiki.wiki_search("brewing", mode="search")
            self.assertIn("timed out after 120s",
                          str(caught.exception))
            with self.assertRaises(wiki.WikiUnavailableError):
                wiki.prefetch_for_event("low_drink")

    def test_missing_or_malformed_index_is_named(self):
        # Real dfq.py stderr shapes: connect() exits 1 with
        # "No index found at .../df-wiki-index.db\nRun
        # build-df-index.py first."; a corrupt index dies with a
        # sqlite traceback. Both must surface, not empty results.
        for stderr in (
                "No index found at /x/df-wiki-index.db\n"
                "Run build-df-index.py first.",
                "sqlite3.DatabaseError: file is not a database"):
            fake = mock.Mock(returncode=1, stdout="",
                             stderr=stderr)
            from wiki_fixture import FIXTURE_DIR, FIXTURE_DFQ
            with mock.patch.multiple(
                    wiki, DFQ=FIXTURE_DFQ, WIKI_DIR=FIXTURE_DIR), \
                    mock.patch(
                    "dfagent_harness.wiki.subprocess.run",
                    return_value=fake):
                with self.assertRaises(
                        wiki.WikiUnavailableError) as caught:
                    wiki.wiki_search("brewing", mode="search")
                self.assertIn(stderr.splitlines()[0],
                              str(caught.exception))

    def test_malformed_output_shapes_are_named(self):
        # rc 0 but wrong shape used to pass through (or crash
        # prefetch with AttributeError / return a string as the
        # results list).
        for payload in ("[]", '{"query": "x"}',
                        '{"results": "nope"}',
                        '{"results": ["alcohol"]}', "not json"):
            fake = mock.Mock(returncode=0, stdout=payload,
                             stderr="")
            from wiki_fixture import FIXTURE_DIR, FIXTURE_DFQ
            with mock.patch.multiple(
                    wiki, DFQ=FIXTURE_DFQ, WIKI_DIR=FIXTURE_DIR), \
                    mock.patch(
                    "dfagent_harness.wiki.subprocess.run",
                    return_value=fake):
                with self.assertRaises(
                        wiki.WikiUnavailableError, msg=payload):
                    wiki.wiki_search("brewing", mode="search")
                with self.assertRaises(
                        wiki.WikiUnavailableError, msg=payload):
                    wiki.prefetch_for_event("low_drink")
        # Empty page text rc 0 is malformed, not an empty page.
        fake = mock.Mock(returncode=0, stdout="", stderr="")
        from wiki_fixture import FIXTURE_DIR, FIXTURE_DFQ
        with mock.patch.multiple(
                wiki, DFQ=FIXTURE_DFQ, WIKI_DIR=FIXTURE_DIR), \
                mock.patch("dfagent_harness.wiki.subprocess.run",
                        return_value=fake):
            with self.assertRaises(wiki.WikiUnavailableError):
                wiki.wiki_page("alcohol")

    def test_briefing_surfaces_unavailable_and_recovers(self):
        # Missing export: the briefing carries the verdict, not a
        # silent wiki: [] — and the failure is not cached as an
        # empty success, so the export appearing heals it (after
        # the failure TTL, simulated by expiring the entry).
        with self._missing_export():
            b = briefings.brief_for("low_drink")
            self.assertEqual(b["wiki"], [])
            self.assertIn("wiki query tool not found",
                          b["wiki_unavailable"])
        from wiki_fixture import FIXTURE_DIR, FIXTURE_DFQ
        with mock.patch.multiple(
                wiki, DFQ=FIXTURE_DFQ, WIKI_DIR=FIXTURE_DIR,
                VENV_PYTHON=Path(sys.executable)):
            # Within the TTL the verdict stands (no respawn storm).
            b = briefings.brief_for("low_drink")
            self.assertIn("wiki_unavailable", b)
            # Expire the failure entry: next brief retries and
            # the real refs land.
            expiry, message = briefings._wiki_unavailable[
                "low_drink"]
            briefings._wiki_unavailable["low_drink"] = (0.0,
                                                       message)
            b = briefings.brief_for("low_drink")
            self.assertNotIn("wiki_unavailable", b)
            self.assertTrue(b["wiki"])

    def test_assembler_renders_unavailable_line(self):
        from dfagent_harness.assembler import _briefing_lines
        lines = _briefing_lines({
            "what": "Drink is running out.", "wiki": [],
            "wiki_unavailable": "wiki query tool not found: /x"})
        self.assertTrue(any("Wiki: unavailable" in line
                            for line in lines), lines)
        # No verdict, no refs: no line (unmapped/no-match stays
        # quiet — only failures are announced).
        lines = _briefing_lines({"what": "x", "wiki": []})
        self.assertFalse(any("Wiki:" in line for line in lines))


class TestWikiRouteOffline(unittest.TestCase):
    """The daemon route, offline (no game read): absence is
    503 WIKI_UNAVAILABLE with the missing piece named; a present
    export answers 200. The server is in-process on port 0 —
    no scratch stack, never the live daemon."""

    def setUp(self):
        super().setUp()
        self.server = create_server(EventBus(), host="127.0.0.1",
                                    port=0, client=None)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                          timeout=30)
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read().decode()
        conn.close()
        return resp.status, json.loads(body)

    def test_missing_export_route_is_503_named(self):
        missing = Path(tempfile.gettempdir()) / "no-wiki-export-x"
        with mock.patch.multiple(
                wiki, DFQ=missing / "dfq.py", WIKI_DIR=missing,
                VENV_PYTHON=missing / "venv" / "bin" / "python"):
            for path in ("/v1/wiki?q=brewing&mode=search",
                         "/v1/wiki?q=brewing",  # hybrid default
                         "/v1/wiki/alcohol"):
                status, payload = self._get(path)
                self.assertEqual(status, 503, (path, payload))
                self.assertEqual(payload["error"]["code"],
                                 "WIKI_UNAVAILABLE")
                self.assertIn("not found",
                              payload["error"]["message"])

    def test_missing_venv_route_is_503_not_502(self):
        from wiki_fixture import FIXTURE_DIR, FIXTURE_DFQ
        with mock.patch.multiple(
                wiki, DFQ=FIXTURE_DFQ, WIKI_DIR=FIXTURE_DIR,
                VENV_PYTHON=Path("/no-wiki-export-x/venv/bin/"
                                 "python")):
            status, payload = self._get("/v1/wiki?q=brewing")
            self.assertEqual(status, 503, payload)
            self.assertEqual(payload["error"]["code"],
                             "WIKI_UNAVAILABLE")
            self.assertIn("venv python not found",
                          payload["error"]["message"])
            # Present export, FTS mode: unchanged 200 answer.
            status, payload = self._get(
                "/v1/wiki?q=brewing&mode=search&limit=1")
            self.assertEqual(status, 200, payload)
            self.assertTrue(payload["results"])


@unittest.skipUnless(_game_is_up(), "no live game on %s:%d" % (HOST, PORT))
class TestWikiLive(unittest.TestCase):
    """The wiki route, served live (no game read — the wiki is
    local data, so this only needs the server up)."""

    @classmethod
    def setUpClass(cls):
        cls.client = DFHackClient(HOST, PORT, timeout=180.0)
        cls.client.connect()
        cls.was_paused = actions.get_paused(cls.client)
        if not cls.was_paused:
            actions.set_paused(cls.client, True)
        cls.bus = EventBus()
        cls.server = create_server(
            cls.bus, host="127.0.0.1", port=0, client=cls.client)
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

    def _get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port,
                                         timeout=120)
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, body

    def test_wiki_route_hybrid(self):
        status, body = self._get(
            "/v1/wiki?q=how%20to%20brew%20alcohol&limit=3")
        self.assertEqual(status, 200, body[:200])
        payload = json.loads(body)
        self.assertGreater(len(payload["results"]), 0)
        self.assertEqual(payload["results"][0]["slug"], "alcohol")

    def test_wiki_route_search_mode(self):
        status, body = self._get(
            "/v1/wiki?q=brewing&mode=search&limit=2")
        self.assertEqual(status, 200, body[:200])
        payload = json.loads(body)
        self.assertGreater(len(payload["results"]), 0)

    def test_wiki_route_missing_q_is_400(self):
        status, body = self._get("/v1/wiki")
        self.assertEqual(status, 400)

    def test_wiki_route_bad_mode_is_400(self):
        status, body = self._get("/v1/wiki?q=brewing&mode=bogus")
        self.assertEqual(status, 400)

    def test_wiki_page_route(self):
        status, body = self._get("/v1/wiki/alcohol")
        self.assertEqual(status, 200, body[:200])
        payload = json.loads(body)
        self.assertEqual(payload.get("slug"), "alcohol")


class TestWikiDirConfig(unittest.TestCase):
    """DFH_WIKI_DIR (review step 10): the export location is
    configurable; the default stays the author's layout."""

    def test_env_override(self):
        import importlib
        from unittest import mock

        with mock.patch.dict(os.environ,
                             {"DFH_WIKI_DIR": "/tmp/elsewhere"}):
            importlib.reload(wiki)
        try:
            self.assertEqual(str(wiki.WIKI_DIR), "/tmp/elsewhere")
            self.assertEqual(str(wiki.DFQ), "/tmp/elsewhere/dfq.py")
            self.assertEqual(str(wiki.VENV_PYTHON),
                             "/tmp/elsewhere/venv/bin/python")
        finally:
            importlib.reload(wiki)

    def test_default_is_author_layout(self):
        import importlib
        from unittest import mock

        env = dict(os.environ)
        env.pop("DFH_WIKI_DIR", None)
        with mock.patch.dict(os.environ, env, clear=True):
            importlib.reload(wiki)
        try:
            self.assertEqual(
                str(wiki.WIKI_DIR),
                str(Path.home() / "workspace" / "df-wiki-export"))
        finally:
            importlib.reload(wiki)


if __name__ == "__main__":
    unittest.main()
